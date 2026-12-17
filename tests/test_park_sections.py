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


DAY = """# Engineering log
## Session 2 - API design
### Files Created
- `Build Tools/Plan - API.md` - add endpoints
- `Other/Plan - API.md` - separate component
- `Build Tools/Notes.md` - mentions `Build Tools/Plan - API.md`
- `Build Tools/Plan - API.md.bak` - backup
### Files Updated
- `~/Build Tools/generate.py` - support imports
```markdown
## Session 8 - example
### Files Deleted
- `Build Tools/Plan - API.md` - example
```
### Pickup Context
- `Build Tools/Plan - API.md` - revisit
## Session 10 - API tests
### Files Updated
- `Build Tools/Plan - API.md` - note test cases
- Build Tools/test api.py — add coverage
- `Build Tools/Plan - API.md`, `Other/Plan - API.md` - grouped
- `Build Tools/Plan - API.md` (remote) - off host
- `Build Tools/*.md` - glob
### Files Deleted
- `Build Tools/old api.py` - retire prototype
### Files Updated (example)
- `Build Tools/Plan - API.md` - invalid heading
## Session 20 - API migration
### Files Updated
- `Build Tools/Plan - API.md` - describe migration
### Files Deleted
- `Build Tools/old api.py` (deleted) - remove restored copy
## Appendix
### Files Created
- `Build Tools/Plan - API.md` - unrelated example
"""


class Lookup(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name).resolve()
        self.vault = self.home / "Project Vault"
        self.vault.mkdir()
        self.log = self.vault / "day log.md"
        self.log.write_bytes(DAY.replace("\n", "\r\n").encode())

    def lookup(self, path, *args, expected="", error=False):
        before = self.log.read_bytes() if self.log.exists() else None
        p = subprocess.run([sys.executable, SCRIPT, self.log, "--lookup", self.vault,
                            path, *args], env=dict(os.environ, HOME=str(self.home)),
                           capture_output=True, text=True)
        self.assertEqual(self.log.read_bytes() if self.log.exists() else None, before)
        self.assertEqual(p.returncode, 2 if error else int(not expected), p.stderr)
        self.assertEqual(p.stdout, expected)
        if error:
            self.assertIn("check log path and UTF-8 encoding", p.stderr)
        else:
            self.assertEqual(p.stderr, "")

    def test_shared_edit_and_continuation(self):
        path = "Build Tools/Plan - API.md"
        created = "Session 2\tFiles Created\tL4\n"
        updated = "Session 10\tFiles Updated\tL19\n"
        current = "Session 20\tFiles Updated\tL30\n"
        self.lookup(path, expected=created + updated + current)
        self.lookup(self.vault / path, "--exclude", "20", expected=created + updated)
        self.lookup(path, "--exclude", "2", expected=updated + current)
        self.lookup("Other/Plan - API.md", expected="Session 2\tFiles Created\tL5\n")
        self.lookup("Other/Plan - API.md", "--exclude", "2")

    def test_deleted_and_unquoted(self):
        path = "Build Tools/old api.py"
        self.assertFalse((self.vault / path).exists())
        self.lookup(path, expected="Session 10\tFiles Deleted\tL25\nSession 20\tFiles Deleted\tL32\n")
        self.lookup("Build Tools/test api.py", expected="Session 10\tFiles Updated\tL20\n")

    def test_external_paths(self):
        path = "Build Tools/generate.py"
        hit = "Session 2\tFiles Updated\tL9\n"
        self.lookup(self.home / path, expected=hit)
        self.lookup("~/" + path, expected=hit)
        self.lookup(path)
        self.log.write_text(DAY.replace("~/", str(self.home) + "/"))
        self.lookup("~/" + path, expected=hit)

    def test_miss_and_read_errors(self):
        for path in ("Plan - API.md", "Build Tools/plan - API.md", "Build Tools/*.md",
                     "Build Tools/Plan", "Elsewhere/Plan - API.md"):
            self.lookup(path)
        self.log.write_bytes(b"\xff")
        self.lookup("Plan - API.md", error=True)
        self.log.unlink()
        self.lookup("Plan - API.md", error=True)


if __name__ == "__main__":
    unittest.main()
