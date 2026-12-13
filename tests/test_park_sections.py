import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / ".claude/scripts"
SCRIPT = SCRIPTS / "park-sections.py"

BODY = """### Summary
Done.
### Key Insights / Decisions
None
### Next Steps / Open Loops
- See `- [ ]` for the format.
### Files Created
None
### Files Updated
- `04 Areas/A, B - C.md` - matched `*.md`
### Files Deleted
None
### Pickup Context
**For next session:** None — work completed
**Project:** None
"""
HEAD = "## Session 2 - Example\n"


class Sections(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name).resolve()/"today.md"

    def check_log(self, text, expected="", n=2):
        if text is not None:
            self.path.write_text(text)
        p = subprocess.run([sys.executable, SCRIPT,
                            self.path, str(n)], capture_output=True, text=True)
        self.assertEqual(p.returncode, int(bool(expected)), p.stderr)
        self.assertEqual(p.stdout, "")
        self.assertTrue(expected in p.stderr if expected else p.stderr == "", p.stderr)

    def test_scope(self):
        self.check_log("## Session 1 - Old\n" + HEAD + BODY + "## Session 20 - Other\n")
        self.check_log(HEAD + BODY + "~~~\n" + HEAD + BODY + "~~~\n")
        self.check_log(HEAD + BODY.replace("### Files Deleted\nNone\n", ""))
        self.check_log(HEAD + BODY + HEAD, "unique")
        self.check_log(HEAD + BODY, "unique", 3)

    def test_contract(self):
        for title in ("Key Insights / Decisions", "Next Steps / Open Loops"):
            self.check_log(HEAD + BODY.replace(title, "Oops"), title)
        for mark in ("- [ ]", "  * [x]", "- [X]"):
            self.check_log(HEAD + BODY.replace("- See", mark+" See"), "plain bullet")

    def test_rows(self):
        for name in ("Topic (X, 2026).md", "Day 12, 2016.txt", "A, B, C/file.py"):
            self.check_log(HEAD + BODY.replace("04 Areas/A, B - C.md", name))
        for bad in ["`a.md`, `b.md`", "dir/{a,b}.md", "`*.py`", "a.md, b.md",
                    "`~/x, y, z.md`", "`foo[1-3].md`"]:
            self.check_log(HEAD + BODY.replace("`04 Areas/A, B - C.md`", bad), "concrete path")

    def test_real_writer(self):
        writer = SCRIPTS / "write-session.sh"
        env = dict(PATH=os.environ["PATH"], HOME=str(self.path.parent),
                   TMPDIR=str(self.path.parent), VAULT_PATH=str(self.path.parent))
        for n, mark in [(1, "- [ ] See"), (2, "- See")]:
            p = subprocess.run(["bash", writer, self.path, "--auto-number",
                                "Example", "01:00pm"], input=BODY.replace("- See", mark),
                               env=env, capture_output=True, text=True, check=True)
            self.assertIn(f"Session number assigned: {n}", p.stdout)
        self.check_log(None, "plain bullet", 1)
        self.check_log(None)


if __name__ == "__main__":
    unittest.main()
