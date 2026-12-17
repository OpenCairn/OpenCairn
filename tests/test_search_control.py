"""Execute the Bash coverage example in both renderings of shared rule 25."""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
RULES = (ROOT / ".claude/commands/_shared-rules.md", ROOT / "codex/skills/_shared-rules.md")
HITS = ("visible.md", "ignored/hit.md", ".notes/hit.md", "two words.md",
        "line\nbreak.md", "nul.md")
MARKER = b"-marker[1].\n"


def example(path):
    section = path.read_text(encoding="utf-8").split("## 25. ", 1)[1].split("\n## ", 1)[0]
    block, = re.findall(r"^ *```bash\n(.*?)^ *``` *$", section, re.M | re.S)
    return textwrap.dedent(block)


@unittest.skipUnless(sys.platform.startswith("linux"), "Example targets Linux with GNU grep")
class SearchControlTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tree = self.root / "notes"
        self.tree.mkdir()

    def seed(self, names=HITS):
        (self.tree / ".ignore").write_text("ignored/\n")
        for name in names:
            path = self.tree / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes((b"before\0" if name == "nul.md" else b"") + MARKER)
        (self.tree / "other.txt").write_bytes(MARKER)
        (self.tree / "decoy.md").write_bytes(b"-marker1x\n-MARKER[1].\n")

    def check(self, script, status):
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-c", script], cwd=self.tree,
            env={"PATH": os.defpath, "TMPDIR": str(self.root)}, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, status, (result.stdout, result.stderr))
        return result

    def test_hit_sets(self):
        self.seed()
        expected = sorted(b"./" + name.encode() + b"\0" for name in HITS)
        weak_hits = [hit for hit in expected if hit != b"./ignored/hit.md\0"]
        # Record both inputs before the example's EXIT trap removes them.
        observe = """
            grep() { echo 'bare grep' >&2; return 2; }
            cmp() { cp "$1" ../sweep && cp "$2" ../control && command cmp "$@"; }
        """
        for path in RULES:
            block = example(path)
            self.assertIn("--no-ignore", block)
            for weak in (True, False):
                with self.subTest(path=path, weak=weak):
                    for side in ("sweep", "control"):
                        (self.root / side).unlink(missing_ok=True)
                    script = block.replace("--no-ignore", "") if weak else block
                    self.check(observe + script, 1 if weak else 0)
                    sweep = (self.root / "sweep").read_bytes()
                    control = (self.root / "control").read_bytes()
                    self.assertEqual(sweep, b"".join(weak_hits if weak else expected))
                    self.assertEqual(control, b"".join(expected))

    def test_failed_commands(self):
        self.seed()
        # Fail after producing matching bytes. Leave the known-path check intact.
        bad_control = """
            function /usr/bin/grep {
                command /usr/bin/grep "$@" || return
                [[ "$1" == -zFx ]] || return 2
            }
        """
        for path in RULES:
            block = example(path)
            for command, fault in (
                ("sweep", 'rg() { command rg "$@"; return 2; }'),
                ("control", bad_control),
                ("partial control", r"""function /usr/bin/grep { printf './visible.md\0'; return 2; }"""),
                ("sort", 'sort() { command sort "$@"; return 2; }'),
                ("compare", 'cmp() { return 2; }'),
            ):
                with self.subTest(path=path, command=command):
                    self.check(fault + "\n" + block, 2)

    def test_missing_positive(self):
        for path in RULES:
            with self.subTest(path=path, case="empty"):
                self.check(example(path), 2)
        # A newline fragment must never satisfy the known path check.
        self.seed(["visible.md\nextra.md"])
        for path in RULES:
            with self.subTest(path=path, case="wrong path"):
                self.check(example(path), 2)

    def test_unreadable(self):
        self.seed()
        blocked = self.tree / "blocked.md"
        blocked.write_bytes(MARKER)
        blocked.chmod(0)
        if os.access(blocked, os.R_OK):
            self.skipTest("This account can read mode 000 files")
        for path in RULES:
            with self.subTest(path=path):
                self.assertIn(b"blocked.md", self.check(example(path), 2).stderr)
