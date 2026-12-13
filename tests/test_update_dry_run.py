"""Execute local updater comparisons and model the order of its prose decisions."""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


UPDATE = Path(__file__).resolve().parents[1] / ".claude/commands/update.md"
DOC = UPDATE.read_text(encoding="utf-8")


def step(number):
    return DOC.split(f"### Step {number}: ", 1)[1].split("\n### ", 1)[0]


def bash(section, prefix):
    blocks = re.findall(r"^```bash\n(.*?)^```$", section, re.M | re.S)
    block, = [b for b in blocks if b.startswith(prefix)]
    return block


def snapshot(root):
    # Includes Git refs, index and objects, the live tree and the existing receipt.
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class UpdateDryRunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "vault"
        live = self.root / "codex-home"
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.root), CODEX_HOME=str(live),
                        TMPDIR=str(self.root), XDG_CACHE_HOME=str(self.root / "cache"),
                        VAULT_PATH=str(self.repo), LC_ALL="C", GIT_CONFIG_NOSYSTEM="1",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0",
                        GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_COUNT="2",
                        GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=os.devnull,
                        GIT_CONFIG_KEY_1="commit.gpgSign", GIT_CONFIG_VALUE_1="false",
                        GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="test@example.invalid",
                        GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="test@example.invalid")
        skills = self.repo / "codex/skills"
        (skills / "demo").mkdir(parents=True)
        (skills / "demo/SKILL.md").write_bytes(b"current\n")
        (skills / "_shared-rules.md").write_bytes(b"core\n")
        self.shell("git init -q && git add codex && git commit -qm base")
        (skills / "new").mkdir()
        (skills / "new/SKILL.md").write_bytes(b"addition\n")
        self.shell("git add codex && git commit -qm target")
        self.target = self.shell("git rev-parse HEAD").strip()
        (live / "skills/demo").mkdir(parents=True)
        (live / "skills/demo/SKILL.md").write_bytes(b"stale\n")
        (live / "skills/new").mkdir()
        (live / "skills/new/SKILL.md").write_bytes(b"addition\n")
        self.marker = live / "skills/_shared-rules.md"
        (live / "opencairn-install-manifest.json").write_bytes(b'{"schema_version":1,"files":{}}\n')

    def shell(self, script, expected=0):
        result = subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=self.repo,
                                env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, expected, script + "\n" + result.stderr)
        return result.stdout

    def route(self, flags):
        current, preview, live = step(4), step(5), step("6b")
        stat = bash(current, "# Compare working tree")
        if self.shell(stat.replace("$REF", self.target)):
            names = bash(preview, "# Files that differ")
            inventory = bash(preview, "# Local command/script files")
            stop = preview.index("If `--dry-run`: Stop here")
            self.assertLess(preview.index(names), stop)
            self.assertLess(preview.index(inventory), stop)
            self.assertEqual(self.shell(names.replace("$REF", self.target)),
                             "codex/skills/new/SKILL.md\n")
            self.assertEqual(self.shell(inventory.replace("$REF", self.target) +
                                        'printf "%s" "$NEW_FILES"'), "codex/skills/new/SKILL.md")
            return "preview" if "--dry-run" in flags else "review"

        # Interpret the first applicable instruction in the no-differences branch.
        # A missing or late stop therefore exposes the actual marker and HEAD listing.
        branch = current.split("If no differences:", 1)[1]
        guard = ("If the diff is empty and `--dry-run` is set, stop here, even with `--force`. "
                 "Do not check the live marker, enter Step 6b, copy live files or write the install manifest.")
        self.assertIn("Already up to date.", branch)
        for line in branch.splitlines():
            if line == guard and "--dry-run" in flags:
                return "dry stop"
            if line.startswith("If the live Codex install marker exists"):
                self.assertIn("continue to Step 6b", line)
                self.assertIn("Otherwise stop here.", line)
                marker = line.split("`")[1]
                if self.shell(f'if {marker}; then echo installed; fi') != "installed\n":
                    return "no marker"
                listing = re.search(r"`(git ls-tree -r --name-only HEAD -- codex/skills/)`", live)[1]
                self.assertIn("codex/skills/demo/SKILL.md", self.shell(listing).splitlines())
                self.shell(bash(live, "diff -q ").replace("<file>", "demo/SKILL.md"), expected=1)
                return "stale candidate"
        self.fail("Missing Step 4 marker handoff")

    def check_route(self, flags, expected):
        before = snapshot(self.root)
        observed = self.route(flags)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(observed, expected)

    def test_current_dry_run_stops_before_marker(self):
        self.check_previews("dry stop")

    def test_changed_dry_run_previews_addition(self):
        self.shell("git checkout -q --detach HEAD^")
        self.check_previews("preview")

    def check_previews(self, expected):
        for marker in (False, True):
            if marker:
                self.marker.write_bytes(b"core\n")
            for flags in (("--dry-run",), ("--dry-run", "--force")):
                with self.subTest(marker=marker, flags=flags):
                    self.check_route(flags, expected)

    def test_current_without_marker_stops(self):
        self.check_route((), "no marker")

    def test_current_with_marker_finds_stale_skill(self):
        self.marker.write_bytes(b"core\n")
        self.check_route((), "stale candidate")


if __name__ == "__main__":
    unittest.main()
