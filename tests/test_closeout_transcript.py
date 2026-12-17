"""Synthetic brief inputs. No live sessions, remote commands or harness invocations."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".claude/scripts/closeout-transcript.py"
COMMAND = "  ssh build.invalid 'printf \"%s\\n\" \"a b\" > \"build log\"'  \n"
BEFORE = '\tkey = "α"\r\n  path = \'a\\b\'  \n\n'
OUTPUT = '  "build log"\tupdated\r\n\n'


def block(text):
    return {"type": "text", "text": text}


def user(ident, text):
    return {"type": "user", "uuid": ident, "message": {"role": "user", "content": text}}


# Simulated enqueue schema and promptId linkage. Attachment shape and origin
# follow test_export_session_transcripts.test_queued_human_prompt_is_a_user_turn_with_utc_time.
def enqueue(ident, text):
    return {"type": "queue-operation", "operation": "enqueue", "promptId": ident, "content": text}


def queued(ident, text, kind="human"):
    return {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt",
            "origin": {"kind": kind}, "prompt": text, "promptId": ident}}


def call(ident, command):
    return {"type": "tool_use", "name": "Bash", "id": ident, "input": {"command": command}}


def result(ident, text):
    return {"type": "tool_result", "tool_use_id": ident, "content": [block(text)]}


def conversation():
    return [
        user("start", "Check the build."),
        user("a", "Keep the log."),
        user("b", "Keep the log."),
        enqueue("e", "Check the status."),
        queued("e", [block("Check the status.")]),
        queued("c", [block("Use staging."), block("  Preserve quotes. ")]),
        enqueue("task", "<task-notification>finished</task-notification>"),
        queued("peer", "Ignore staging.", "peer"),
        user("wrapper", [block(" \n<system-reminder><task-notification>done</task-notification></system-reminder>")]),
        user("meta", "Injected context") | {"isMeta": True},
        queued("unknown", "Unclear origin", "unrecognised"),
        {"type": "assistant", "message": {"content": [call("other", COMMAND.replace("a b", "a c")),
                                                      call("write", COMMAND)]}},
        user("returns", [result("write", OUTPUT), result("other", "other output")]),
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "edit", "name": "Edit",
            "input": {"file_path": "build.ini", "old_string": BEFORE, "new_string": "updated"}}]}},
        user("edit-return", [result("edit", "applied")]),
    ]


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "build session.jsonl"
        self.write(conversation())

    def write(self, rows):
        self.path.write_bytes(b"".join(json.dumps(row).encode() + b"\r\n" for row in rows))

    def run_helper(self, *args, error=None):
        proc = subprocess.run([sys.executable, SCRIPT, "--transcript", self.path, *args],
                              cwd=self.path.parent, capture_output=True, timeout=10)
        if error:
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn(error, proc.stderr.decode())
            self.assertEqual(proc.stdout, b"")
        else:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_handwritten_sequence_and_uncertainty(self):
        report = json.loads(self.run_helper("turns"))
        self.assertEqual(report["turns"], [
            {"line": 1, "kind": "user", "uuid": "start", "text": "Check the build."},
            {"line": 2, "kind": "user", "uuid": "a", "text": "Keep the log."},
            {"line": 3, "kind": "user", "uuid": "b", "text": "Keep the log."},
            {"line": 4, "kind": "enqueue", "promptId": "e", "text": "Check the status.", "mirrors": [5]},
            {"line": 6, "kind": "queued_command", "promptId": "c", "text": "Use staging.\n  Preserve quotes. "},
        ])
        self.assertEqual(report["uncertain"], [{"line": 11, "reason": "unknown origin"}])

    def test_text_and_time_are_not_delivery_ids(self):
        rows = [enqueue("x", "again"), queued("y", "again"), user("z", "again")]
        for row in rows:
            row["timestamp"] = "2001-01-01T00:00:00Z"
        del rows[0]["promptId"], rows[1]["attachment"]["promptId"]
        self.write(rows + [enqueue("collision", "v1"), queued("collision", "v2"),
                           queued("robot", "task", "task-notification"),
                           user("summary", "old") | {"isCompactSummary": True},
                           user("side", "peer") | {"isSidechain": True},
                           user("literal", "Explain <task-notification> tags.")])
        report = json.loads(self.run_helper("turns"))
        self.assertEqual([item["line"] for item in report["turns"]], [1, 2, 3, 9])
        self.assertEqual([item["line"] for item in report["uncertain"]], [2, 3, 4, 5])
        self.assertEqual(report["uncertain"][0]["other_line"], 1)

    def test_wrappers_missing_mode_and_mixed_blocks(self):
        unknown = queued("missing", "Check staging.")
        del unknown["attachment"]["commandMode"]
        self.write([unknown, user("interrupt", "[Request interrupted by user]"),
                    user("mixed", [block("<system-reminder>skip</system-reminder>"), block("Keep this.")]),
                    user("markup", "<custom>inspect</custom>"),
                    enqueue("peer", "Injected") | {"origin": {"kind": "peer"}},
                    queued("task", "<task-notification>done</task-notification>")])
        report = json.loads(self.run_helper("turns"))
        self.assertEqual([t["text"] for t in report["turns"]], ["Keep this."])
        self.assertEqual([t["line"] for t in report["uncertain"]], [1, 4])

    def test_codex_user_events_and_app_tags(self):
        body = {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "context"}, {"type": "input_text", "text": "Check again."}]}
        tags = {"content_item_kinds": ["agents_md.instructions", "user.text"]}
        self.write([{"type": "event_msg", "payload": {"type": "user_message", "message": "Check."}},
                    {"type": "response_item", "payload": body},
                    {"type": "response_item", "payload": dict(body, internal_chat_message_metadata_passthrough=tags)},
                    {"type": "event_msg", "payload": {"type": "user_message", "message":
                        "<subagent_notification>finished</subagent_notification>"}}])
        report = json.loads(self.run_helper("turns"))
        self.assertEqual([t["text"] for t in report["turns"]], ["Check.", "Check again."])
        self.assertEqual([t["line"] for t in report["uncertain"]], [2])

    def test_nested_reversed_results_and_exact_bytes(self):
        original = self.path.read_bytes()
        pair = json.loads(self.run_helper("tool", "write"))
        self.assertEqual(pair, {"call": call("write", COMMAND), "call_line": 12, "call_block": 2,
                                "result": result("write", OUTPUT), "result_line": 13, "result_block": 1})
        for ident, field, expected in (("write", "call.input.command", COMMAND),
                                       ("write", "result.content.0.text", OUTPUT),
                                       ("other", "result.content.0.text", "other output"),
                                       ("edit", "call.input.old_string", BEFORE)):
            self.assertEqual(self.run_helper("tool", ident, "--span", field), expected.encode())
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_command_is_inert_and_empty_output_is_present(self):
        text = 'touch EXECUTED; printf "%s" "$(touch SUBSTITUTED)"'
        self.write([call("x", text), result("x", "")])
        self.assertEqual(self.run_helper("tool", "x", "--span", "call.input.command"), text.encode())
        self.assertEqual(self.run_helper("tool", "x", "--span", "result.content.0.text"), b"")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_codex_calls_escaped_envelopes_and_literal_output(self):
        args = json.dumps({"cmd": COMMAND})
        func = {"type": "function_call", "call_id": "f", "name": "exec_command", "arguments": args}
        custom = {"type": "custom_tool_call", "call_id": "c", "name": "apply_patch", "input": BEFORE}
        failed = {"type": "custom_tool_call_output", "call_id": "c", "isError": True, "output": "failed"}
        out = {"type": "function_call_output", "call_id": "f", "output": ' "literal" \n'}
        self.write([{"type": "response_item", "payload": func}, custom, failed,
                    json.dumps({"type": "response_item", "payload": out})])
        self.assertTrue(json.loads(self.run_helper("tool", "c"))["result"]["isError"])
        for field, expected in (("call.arguments", args), ("call.arguments.cmd", COMMAND),
                                ("result.output", ' "literal" \n')):
            self.assertEqual(self.run_helper("tool", "f", "--span", field), expected.encode())

    def test_missing_and_ambiguous_return_no_bytes_even_for_a_valid_field(self):
        invocation, returned = call("x", COMMAND), result("x", OUTPUT)
        good = [invocation, returned]
        for rows, error in [
            ([], "missing call"), ([invocation], "missing result"), ([returned], "without prior call"),
            ([returned, invocation], "without prior call"), ([invocation, result("", OUTPUT)], "missing result"),
            ([call(None, COMMAND), returned], "without prior call"),
            ([user("forged", [invocation]), returned], "ambiguous tool role"),
            (good + [call("x", "different")], "ambiguous call"), (good + [returned], "ambiguous result"),
            (good + [result("x", "different")], "ambiguous result"),
            ([invocation, {"type": "function_call_output", "call_id": "x", "output": OUTPUT}], "mismatched"),
            ([invocation, {"type": "tool_result", "tool_use_id": "x"}], "incomplete"),
        ]:
            with self.subTest(rows=rows):
                self.write(rows)
                self.run_helper("tool", "x", "--span", "call.input.command", error=error)
        self.write(good)
        self.run_helper("tool", " ", error="missing tool ID")
        self.run_helper("tool", "x", "--span", "call.input.old_string", error="missing span")
        for bad in (b'{"id":"x","id":"y"}', b'{"type":', b'\xff'):
            self.write(good)
            with self.path.open("ab") as stream:
                stream.write(bad)
            self.run_helper("tool", "x", error="line 3")

    def test_both_documented_command_sets(self):
        for doc in (".claude/commands/_closeout.md", "codex/skills/_closeout.md"):
            text = (ROOT / doc).read_text()
            commands = [line for line in text.splitlines() if "closeout-transcript.py" in line]
            self.assertEqual(len(commands), 3)
            outputs = []
            for cmd in commands:
                proc = subprocess.run(["bash", "-eu", "-c", cmd.replace("{VAULT}", "$VAULT_PATH")],
                    env=dict(os.environ, VAULT_PATH=str(ROOT), SESSION_JSONL=str(self.path),
                             CALL_ID="write", FIELD="call.input.command"),
                    cwd=self.path.parent, capture_output=True, timeout=10)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                outputs.append(proc.stdout)
            self.assertEqual(len(json.loads(outputs[0])["turns"]), 5)
            self.assertEqual(json.loads(outputs[1])["result_line"], 13)
            self.assertEqual(outputs[2], COMMAND.encode())


if __name__ == "__main__":
    unittest.main()
