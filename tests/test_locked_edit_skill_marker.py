"""locked-edit.sh raises the skill-edit survey marker for skill command files.

The marker hook (skill-edit-marker.sh) watches the Write|Edit tools, which the
vault guard refuses for notes, so a vault skill file edited through
locked-edit.sh must raise the same marker itself.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

try:
    from session_isolation import isolate_session
except ImportError:
    from tests.session_isolation import isolate_session

SCRIPT = Path(__file__).parents[1] / ".claude/scripts/locked-edit.sh"


class SkillEditMarkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.vault = self.root / "vault"
        self.config = self.root / "config"
        self.env = isolate_session(os.environ.copy(), self.config, "skill-marker-test")
        self.env["VAULT_PATH"] = str(self.vault)
        self.marker = self.config / ".session-state/skill-marker-test.skilledit"

    def append(self, target):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# Skill\n", encoding="utf-8")
        result = subprocess.run(["bash", str(SCRIPT), str(target), "--append"], input="step\n",
                                capture_output=True, text=True, env=self.env, cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_skill_command_file_raises_the_marker(self):
        self.append(self.vault / ".claude/commands/park.md")
        self.assertEqual(self.marker.read_text().strip(), "0")

    def test_other_notes_leave_no_marker(self):
        self.append(self.vault / "01 Now/Plan.md")
        self.append(self.vault / ".claude/commands/notes.txt")
        self.assertFalse(self.marker.exists())

    def test_no_session_leaves_no_marker(self):
        for name in ("OPENCAIRN_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID"):
            self.env.pop(name, None)
        self.append(self.vault / ".claude/commands/park.md")
        self.assertFalse(list((self.config / ".session-state").glob("*.skilledit"))
                         if (self.config / ".session-state").exists() else [])


if __name__ == "__main__":
    unittest.main()
