"""Exercise the PostToolUse -> Stop contract using only synthetic path strings."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

try:
    from session_isolation import isolate_session
except ImportError:
    from tests.session_isolation import isolate_session


SCRIPTS = Path(__file__).resolve().parents[1] / ".claude/scripts"
COMMAND = "/toy/.claude/commands/foo.md"


class SkillEditPaths(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.config = self.root / "scratch config"
        self.config.mkdir()
        self.log = self.config / "cross-pollination.log"
        self.session("batch")

    def session(self, sid):
        self.sid = sid
        self.env = isolate_session(dict(os.environ, HOME=str(self.root)), self.config, sid)
        self.marker = self.config / ".session-state" / (sid + ".skilledit")

    def hook(self, name, **fields):
        return subprocess.run(
            ["bash", str(SCRIPTS / ("skill-edit-" + name + ".sh"))],
            input=json.dumps(dict(session_id=self.sid, **fields)), text=True,
            env=self.env, cwd=self.root, capture_output=True, check=True,
        )

    def rows(self):
        return self.log.read_bytes() if self.log.exists() else b""

    def edit(self, path, expected):
        before = self.rows()
        tool_input = {} if path is None else {"file_path": path}
        result = self.hook("marker", tool_input=tool_input)
        self.assertEqual((result.stdout, result.stderr), ("", ""))
        self.assertEqual(self.rows(), before)
        if expected is None:
            self.assertFalse(self.marker.exists())
        else:
            self.assertTrue(self.marker.is_file())
            self.assertEqual(self.marker.read_bytes(), expected)

    def stop(self, block):
        before = self.rows()
        result = self.hook("survey", stop_hook_active=False)
        self.assertFalse(self.marker.exists())
        if block:
            response = json.loads(result.stdout)
            self.assertEqual(response["decision"], "block")
            self.assertTrue(response["reason"])
            self.assertEqual(result.stderr, response["reason"] + "\n")
            after = self.rows()
            self.assertTrue(after.startswith(before))
            self.assertRegex(
                after[len(before):],
                rb"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\tfired\tsession="
                + self.sid.encode() + rb"\n\Z",
            )
        else:
            self.assertEqual((result.stdout, result.stderr), ("", ""))
            self.assertEqual(self.rows(), before)
        after = self.rows()
        repeat = self.hook("survey", stop_hook_active=False)
        self.assertEqual((repeat.stdout, repeat.stderr), ("", ""))
        self.assertEqual(self.rows(), after)

    def outcome(self, sid):
        with self.log.open("ab") as log:
            log.write(f"2000-01-01T00:00:00Z\toutcome\tsession={sid}\tnone=fixture\n".encode())

    def test_command_files(self):
        for i, path in enumerate([
            COMMAND, ".claude/commands/foo.md", "./.claude/commands/foo.md",
            "../toy folder/.claude/commands/nested/my command.md",
            "toy/.claude//commands/./nested/../foo.md",
            r"C:\toy\.claude\commands\foo.md",
            r"d:/toy folder\.claude/commands\nested\file name.md",
            r"\\server\shared folder\toy\.claude\commands\nested\foo.md",
            "//server/share/.claude/commands/foo.md",
            "/toy/$(touch sentinel)/.claude/commands/`touch sentinel` '*.md",
        ]):
            with self.subTest(path=path):
                self.session(f"command-{i}")
                self.edit(path, b"0\n")
                self.assertFalse((self.root / "sentinel").exists())
                self.stop(block=True)

    def test_irrelevant_paths(self):
        for i, path in enumerate([
            None, "", {}, [COMMAND], "/toy/not.claude/commands/foo.md",
            "x.claude/commands/foo.md", "/toy/.claude-old/commands/foo.md",
            "/toy/.claude/commands-old/foo.md", ".claude/mycommands/foo.md",
            ".claude/other/commands/foo.md", ".claude/commands/",
            ".claude/commands/.md", ".claude/commands/../foo.md",
            COMMAND + ".bak", COMMAND + "\n", COMMAND + "/", "x\0" + COMMAND,
            ".claude/commands/foo.txt", ".claude/commands/foo.MD",
            r"C:\toy\not.claude\commands\foo.md",
            r"\\host\share\.claude\commands-old\foo.md",
        ]):
            with self.subTest(path=path):
                self.session(f"irrelevant-{i}")
                self.edit(path, None)
                self.stop(block=False)
        self.assertFalse(self.log.exists())

    def test_backslashes_in_posix_filenames(self):
        for i, path in enumerate([
            r"/toy/name\.claude\commands\foo.md",
            r"toy\.claude/commands/foo.md", r".claude\commands\foo.md",
        ]):
            with self.subTest(path=path):
                self.session(f"posix-{i}")
                self.env["OSTYPE"] = "linux-gnu"
                self.edit(path, None)
                self.stop(block=False)

    def test_windows_relative_path(self):
        self.env["OSTYPE"] = "msys"
        self.edit(r".\toy\.claude\commands\foo.md", b"0\n")
        self.stop(block=True)

    def test_only_new_outcomes_for_this_session_count(self):
        self.outcome(self.sid)
        self.outcome(self.sid + "-other")
        self.edit(COMMAND, b"1\n")
        self.outcome(self.sid + "-other")
        self.edit("notes/foo.md", b"1\n")
        self.edit(".claude/commands/bar.md", b"1\n")
        self.stop(block=True)

    def test_surveyed_batch_keeps_first_baseline_then_reopens(self):
        self.edit(COMMAND, b"0\n")
        self.outcome(self.sid)
        self.edit(r"C:\toy\.claude\commands\bar.md", b"0\n")
        self.edit(COMMAND, b"0\n")
        self.stop(block=False)
        self.edit(COMMAND, b"1\n")
        self.stop(block=True)

    def test_active_stop_preserves_pending_batch(self):
        self.edit(COMMAND, b"0\n")
        result = self.hook("survey", stop_hook_active=True)
        self.assertEqual((result.stdout, result.stderr), ("", ""))
        self.assertEqual(self.marker.read_bytes(), b"0\n")
        self.assertFalse(self.log.exists())
        self.stop(block=True)


if __name__ == "__main__":
    unittest.main()
