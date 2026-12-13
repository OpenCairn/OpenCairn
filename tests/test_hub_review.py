import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / ".claude/scripts"
SCRIPT = SCRIPTS / "hub-review.py"


class Hubs(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.policy = self.root/"07 System/Vault Organisation Principles.md"
        self.policy.parent.mkdir()
        self.policy.write_text("**Active project cap: 1**\n**Hub review window: 2**")
        self.reports = self.root/"06 Archive/OpenCairn/Hygiene Reports"
        self.reports.mkdir(parents=True)
        self.hub = self.root/"03 Projects/Test (A)+.md"
        self.hub.parent.mkdir()
        for folder in ("Cold", "Backlog"):
            (self.hub.parent/folder).mkdir()
            (self.hub.parent/folder/"Other.md").touch()

    def invoke(self, expected, *args, vault=True):
        before = self.hub.read_bytes()
        env = dict(os.environ, VAULT_PATH=str(self.root))
        p = subprocess.run([sys.executable, SCRIPT, *([self.root] if vault else []),
                            "--today", "2026-12-12", *args],
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, expected, p.stderr)
        self.assertEqual(self.hub.read_bytes(), before)
        if not expected and not args:
            self.assertEqual((p.stdout, p.stderr), ("", ""))
        return p

    def test_window_and_cap(self):
        self.hub.write_text("---\nlast_reviewed: '2026-12-10' # read\n---")
        self.invoke(0)
        self.hub.write_text("---\nlast_reviewed: 2026-12-09\n---")
        (self.hub.parent/"Second.md").touch()
        p = self.invoke(1, "--report")
        self.assertIn("3 days ago — FLAG", p.stdout)
        self.assertIn("2 docs checked", p.stdout)
        self.assertIn("exceed cap 1", p.stderr)

    def test_first_flag_and_repeat(self):
        self.hub.write_text("# Heading\nlast_reviewed: 2026-12-12")
        (self.reports/"2026-W52.md").write_text("- Test (A)+: never reviewed — FLAG")
        (self.reports/"2026-W44.md").write_text("- Other Test (A)+: never reviewed — FLAG")
        first = self.invoke(1, "--report")
        self.assertIn("never reviewed — FLAG", first.stdout)
        self.assertIn("Re-read", first.stderr)
        (self.reports/"2026-W49.md").write_text(first.stdout)
        self.invoke(0)
        self.assertIn("already reported", self.invoke(0, "--report").stdout)

    def test_errors(self):
        for body in ["2026-12-13", "2026-02-30", "bad", "2026-12-01\nlast_reviewed: 2026-12-02"]:
            self.hub.write_text("---\nlast_reviewed: " + body + "\n---")
            self.assertIn("CHECK FAILED", self.invoke(2).stderr)
        self.hub.write_text("---\nlast_reviewed: 2026-12-01")
        self.assertIn("close", self.invoke(2).stderr)

    def test_first_run_without_reports(self):
        self.hub.write_text("---\nlast_reviewed: 2026-12-11\n---")
        self.reports.rmdir()
        self.invoke(0)
        self.reports.symlink_to(self.root/"missing")
        self.assertIn("CHECK FAILED", self.invoke(2).stderr)

    def test_vault_from_environment(self):
        self.hub.write_text("---\nlast_reviewed: 2026-12-11\n---")
        self.assertIn("1 docs checked", self.invoke(0, "--report", vault=False).stdout)
        p = subprocess.run([sys.executable, SCRIPT], capture_output=True, text=True,
                           env={k: v for k, v in os.environ.items() if k != "VAULT_PATH"})
        self.assertEqual(p.returncode, 2)
        self.assertIn("VAULT_PATH", p.stderr)

    def test_fallback(self):
        self.hub.write_text("---\nlast_reviewed: 2026-12-11\n---")
        self.policy.write_text("**Hub review window: unknown**\n")
        p = self.invoke(0, "--report")
        self.assertIn("default 14", p.stderr)
        self.assertIn("default 5", p.stderr)
        self.policy.unlink()
        self.assertIn("CHECK FAILED", self.invoke(2).stderr)


if __name__ == "__main__":
    unittest.main()
