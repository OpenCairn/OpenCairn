from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / ".claude/scripts"
SCRIPT = SCRIPTS / "memory-index.py"


class Memory(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.folder = self.root/"memory"
        self.folder.mkdir()
        self.index = self.folder/"MEMORY.md"
        self.topic = self.folder/"note (a).md"
        self.topic.touch()
        self.link = "- [Title — " + "y"*150 + "](note%20(a).md) — "

    def check(self, text, code, *args):
        self.index.write_text(text)
        p = subprocess.run([sys.executable, SCRIPT,
                            self.folder, *args], text=True, capture_output=True)
        self.assertEqual(p.returncode, code, p.stderr)
        self.assertEqual(p.stdout, "")
        if not code:
            self.assertEqual(p.stderr, "")
        self.assertEqual(self.index.read_text(), text)
        return p.stderr

    def test_hook(self):
        self.check(self.link + "é"*120, 0)
        self.assertIn("121-character hook", self.check(self.link + "é"*121, 1))

    def test_graph(self):
        err = self.check("~~~\n" + self.link + "\n~~~\n- [bad](other.md)", 1)
        self.assertIn("ORPHAN note (a).md", err)
        self.assertIn("DANGLING other.md", err)
        self.check(self.link + "ok", 0)

    def test_thresholds(self):
        self.check(self.link + "\n"*149, 0)
        self.assertIn("150 lines", self.check(self.link + "\n"*150, 1))
        short = self.link + "\n" + "a"*(16999 - len(self.link.encode()) - 1)
        self.check(short, 0)
        self.assertIn("17000 bytes", self.check(short+"a", 1))
        self.assertIn("compact", self.check(short, 1, "--max-bytes", "16999"))

    def test_rewrite(self):
        old = self.root/"copy"
        old.write_text(self.link + "old")
        self.check(self.link + "new", 0, "--before", old)
        self.assertIn("multiplicity", self.check((self.link+"\n")*2, 1, "--before", old))
        self.assertIn("directory", self.check(self.link, 2, self.root/"missing"))


if __name__ == "__main__":
    unittest.main()
