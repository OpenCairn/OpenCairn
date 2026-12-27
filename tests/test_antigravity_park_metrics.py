import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / ".claude/scripts/park-metrics.py"
spec = importlib.util.spec_from_file_location("antigravity_metrics", SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

SINCE = "2026-09-01T00:00:00Z"
SID = "11111111-2222-4333-8444-555555555555"
CHILD = "66666666-7777-4888-9999-000000000000"


def ask(time, body):
    return dict(source="USER_EXPLICIT", type="USER_INPUT", status="DONE", created_at=f"2026-09-26T{time}Z",
                content=f"<USER_REQUEST>\n{body}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n/park\n</ADDITIONAL_METADATA>")


def reply(time, content=None, calls=None, status="DONE", model="example-model"):
    event = dict(source="MODEL", type="PLANNER_RESPONSE", status=status, model=model, created_at=f"2026-09-26T{time}Z")
    if content:
        event["content"] = content
    if calls:
        event["tool_calls"] = calls
    return event


def system(time, text="notice"):
    return dict(source="SYSTEM", type="SYSTEM_MESSAGE", status="DONE", created_at=f"2026-09-26T{time}Z", content=text)


def result(time, status="DONE"):
    return dict(source="MODEL", type="GENERIC", status=status, created_at=f"2026-09-26T{time}Z", content="Parked.")


PARK = [
    ask("09:59:00", "Do some work"),
    reply("09:59:30", "Work done"),
    ask("10:00:00", "/park"),
    reply("10:00:10", calls=[
        {"name": "run_command", "args": {"CommandLine": "python3 park-review.py prepare --vault v"}},
        {"name": "read_file", "args": {"Path": "a.md"}}]),
    result("10:00:11", "ERROR"),
    result("10:00:12"),
    reply("10:05:00", "Waiting for the audit"),
    system("10:15:00"),
    reply("10:20:00", "Parked."),
    ask("11:00:00", "What next?"),
    reply("11:01:00", "Something else"),
]


def write(root, events, sid=SID, name="transcript_full.jsonl"):
    path = root / "brain" / sid / ".system_generated/logs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(dict(e, step_index=i)) + "\n" for i, e in enumerate(events)))
    return path


def run(tmp_path, *args, env=None):
    return subprocess.run([sys.executable, str(SCRIPT), "--state", str(tmp_path / "state"),
                           "--claude-root", str(tmp_path / "claude"), "--codex-root", str(tmp_path / "codex"),
                           "--antigravity-root", str(tmp_path / "agy"), *args],
                          capture_output=True, text=True, env={**os.environ, **(env or {})})


def test_park_is_timed_to_the_last_response_before_the_next_request(tmp_path):
    rows, errors = m.extract(write(tmp_path, PARK), "antigravity", SINCE)
    assert not errors and len(rows) == 1
    row = rows[0]
    assert (row["harness"], row["session_id"], row["mode"], row["status"]) == ("antigravity", SID, "full", "parked")
    assert row["wall_seconds"] == 1200
    assert (row["tool_calls"], row["tool_error_results"], row["prepare_calls"]) == (2, 1, 1)
    assert row["models"] == ["example-model"]


def test_front_end_wrapper_does_not_hide_the_request(tmp_path):
    wrapped = ("<t3_code_instructions>\nRead the <user_request> below.\n</t3_code_instructions>\n"
               "<user_request>\n/park --quick\n</user_request>\n<runtime_info>\nx\n</runtime_info>")
    rows, _ = m.extract(write(tmp_path, [ask("10:00:00", wrapped), reply("10:01:00", "Quick parked.")]),
                        "antigravity", SINCE)
    assert [(r["mode"], r["status"]) for r in rows] == [("quick-requested", "parked")]


def test_cancelled_response_and_mentions_are_not_completions(tmp_path):
    rows, _ = m.extract(write(tmp_path, [ask("10:00:00", "/park"), reply("10:01:00", "Parked.", status="CANCELED")]),
                        "antigravity", SINCE)
    assert [r["status"] for r in rows] == ["no_completion_observed"]
    rows, _ = m.extract(write(tmp_path, [ask("10:00:00", "How long did /park take?"), reply("10:01:00", "Parked.")]),
                        "antigravity", SINCE)
    assert rows == []


def test_subagent_conversation_is_not_a_run(tmp_path):
    path = write(tmp_path, [system("10:00:00", "/park"), ask("10:00:01", "/park"), reply("10:01:00", "Parked.")])
    assert m.extract(path, "antigravity", SINCE)[0] == []


def test_collect_report_summary_and_record(tmp_path):
    write(tmp_path / "agy", PARK)
    write(tmp_path / "agy", PARK, name="transcript.jsonl")  # shortened copy of the same conversation
    write(tmp_path / "agy", [system("10:00:00"), reply("10:01:00", "Parked.")], CHILD)
    collected = run(tmp_path, "collect", "--since", SINCE, "--require-harness", "antigravity")
    assert collected.returncode == 0, collected.stderr
    data = json.loads((tmp_path / "state/runs.json").read_text())
    assert data["sources_by_harness"] == {"claude": 0, "codex": 0, "antigravity": 2}
    assert len(data["runs"]) == 1
    assert "antigravity/full: 1 explicit parked responses; median 20.0 min" in run(tmp_path, "report").stdout
    assert "antigravity: n 1, median 20.0" in run(tmp_path, "summary", "--until", "2026-09-27").stdout
    for args, env in ((["--session-id", SID], {}), ([], {"ANTIGRAVITY_CONVERSATION_ID": SID})):
        recorded = run(tmp_path, "record", "--harness", "antigravity", *args, "--review-rounds", "1", env=env)
        assert recorded.returncode == 0, recorded.stderr
        assert json.loads(recorded.stdout)["run_id"] == data["runs"][0]["id"]


def test_record_refuses_an_unknown_or_missing_conversation(tmp_path):
    write(tmp_path / "agy", PARK)
    for sid in ([], ["--session-id", CHILD], ["--session-id", SID[:8]]):
        result = run(tmp_path, "record", "--harness", "antigravity", *sid, "--review-rounds", "1",
                     env={"ANTIGRAVITY_CONVERSATION_ID": ""})
        assert result.returncode == 1 and "No unique park run" in result.stderr


def test_required_antigravity_source_missing_fails(tmp_path):
    assert run(tmp_path, "collect", "--require-harness", "antigravity").returncode == 1
    assert json.loads((tmp_path / "state/runs.json").read_text())["missing_required_harnesses"] == ["antigravity"]


def test_claude_and_codex_figures_do_not_change_beside_antigravity(tmp_path):
    claude = tmp_path / "claude/projects/example/one.jsonl"
    codex = tmp_path / "codex/sessions/two.jsonl"
    for path in (claude, codex):
        path.parent.mkdir(parents=True)

    def at(time, **event):
        return json.dumps(dict(timestamp=f"2026-09-26T{time}Z", **event)) + "\n"

    claude.write_text(
        at("10:00:00", type="user", message={"content": "/park"})
        + at("10:12:00", type="assistant", message={"content": [{"type": "text", "text": "Parked."}],
                                                    "stop_reason": "end_turn"}))
    codex.write_text(
        at("10:00:00", type="session_meta", payload={"id": "two"})
        + at("10:00:00", type="event_msg", payload={"type": "user_message", "message": "$park"})
        + at("10:07:00", type="event_msg", payload={"type": "task_complete", "last_agent_message": "Parked."}))

    def figures():
        assert run(tmp_path, "collect", "--since", SINCE).returncode == 0
        runs = json.loads((tmp_path / "state/runs.json").read_text())["runs"]
        lines = run(tmp_path, "report").stdout.splitlines()
        cells = run(tmp_path, "summary", "--until", "2026-09-27").stdout
        return ([r for r in runs if r["harness"] != "antigravity"],
                [x for x in lines if x.startswith(("claude/", "codex/"))],
                [c.strip() for x in cells.splitlines() for c in x.split(" | ") if c.startswith(("claude:", "codex:"))])

    before = figures()
    assert [r["wall_seconds"] for r in before[0]] == [720, 420]
    assert len(before[1]) == len(before[2]) == 2
    write(tmp_path / "agy", PARK)
    assert figures() == before


def test_default_roots_cover_each_install(tmp_path, monkeypatch):
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    app, cli = tmp_path / ".gemini/antigravity", tmp_path / ".gemini/antigravity-cli"
    front_end = tmp_path / ".t3/userdata/providers/antigravity/0abc/antigravity-acp"
    paths = [write(root, PARK, sid) for root, sid in ((app, SID), (cli, CHILD), (front_end, SID))]
    found = m.sources(tmp_path / "none", tmp_path / "none", m.antigravity_roots())
    assert found == [("antigravity", p) for p in paths]


def other_harness_runs(root):
    claude, codex = root / "claude/projects/example/one.jsonl", root / "codex/sessions/two.jsonl"
    lines = {
        claude: [dict(type="user", message={"content": "/park"}),
                 dict(type="assistant", message={"content": [{"type": "text", "text": "Parked."}], "stop_reason": "end_turn"})],
        codex: [dict(type="event_msg", payload={"type": "user_message", "message": "$park"}),
                dict(type="event_msg", payload={"type": "task_complete", "last_agent_message": "Parked."})]}
    for path, events in lines.items():
        path.parent.mkdir(parents=True)
        path.write_text("".join(json.dumps(dict(e, timestamp=f"2026-09-26T10:0{i}:00Z")) + "\n" for i, e in enumerate(events)))


def other_harness_output(root):
    """Everything the collection and both reports say about Claude and Codex, as bytes."""
    collected = run(root, "collect", "--since", SINCE)
    assert "Runs: " in collected.stdout, collected.stderr  # written, not left over from an earlier collection
    data = json.loads((root / "state/runs.json").read_text())
    runs = [r for r in data["runs"] if r["harness"] != "antigravity"]
    report = [x for x in run(root, "report").stdout.splitlines() if "claude" in x.split("/")[0] or "codex" in x.split("/")[0]]
    report = [x for x in report if not x.startswith("Sources")]
    summary = [c.strip() for x in run(root, "summary", "--until", "2026-09-27").stdout.splitlines()
               for c in x.split(" | ") if c.startswith(("claude:", "codex:"))]
    assert len(runs) == len(summary) == 2 and len(report) == 4
    return json.dumps([runs, report, summary]).encode(), data, collected


BAD_EVENTS = {
    "user content list": dict(ask("10:00:00", "x"), content=[{"text": "/park"}]),
    "response content list": dict(reply("10:01:00"), content=[{"text": "Parked."}]),
    "tool call not an object": dict(reply("10:01:00"), tool_calls=["x", None]),
    "tool calls not a list": dict(reply("10:01:00"), tool_calls=7),
    "model not text": dict(reply("10:01:00", "Parked."), model=["x"]),
    "time not text": dict(reply("10:01:00", "Parked."), created_at=5),
    "time not a date": dict(ask("10:01:00", "/park"), created_at="yesterday"),
}


@pytest.mark.parametrize("bad", BAD_EVENTS)
def test_malformed_event_leaves_other_harness_output_identical(tmp_path, bad):
    other_harness_runs(tmp_path)
    before, _, _ = other_harness_output(tmp_path)
    path = write(tmp_path / "agy", [ask("10:00:00", "/park"), BAD_EVENTS[bad], reply("10:20:00", "Parked.")])
    after, data, collected = other_harness_output(tmp_path)
    assert after == before
    assert collected.returncode == 0
    assert [(e["path"], e["line"], e["kind"]) for e in data["errors"]] == [(str(path), 2, "invalid_line")]
    assert [r["parse_incomplete"] for r in data["runs"] if r["harness"] == "antigravity"] == [True]


def test_foreign_fields_in_an_event_are_ignored(tmp_path):
    events = [dict(e, payload=None, message=3) for e in PARK]
    rows, errors = m.extract(write(tmp_path, events), "antigravity", SINCE)
    assert not errors and [r["wall_seconds"] for r in rows] == [1200]


@pytest.mark.parametrize("content", ["[" * 200_000 + "\n", '{"type": ' + "9" * 5000 + "}\n", "[1]\n"])
def test_unparseable_transcript_is_reported_and_skipped(tmp_path, content):
    other_harness_runs(tmp_path)
    before, _, _ = other_harness_output(tmp_path)
    path = write(tmp_path / "agy", PARK, CHILD)
    path.write_text(content)
    write(tmp_path / "agy", PARK)
    after, data, collected = other_harness_output(tmp_path)
    assert after == before
    assert data["unreadable_sources"] == [str(path)] and collected.returncode == 1
    assert [r["session_id"] for r in data["runs"] if r["harness"] == "antigravity"] == [SID]


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="permissions do not bind this user")
@pytest.mark.parametrize("part", ["transcript", "logs", "brain"])
def test_unreadable_transcript_is_skipped_and_keeps_its_earlier_runs(tmp_path, part):
    other_harness_runs(tmp_path)
    path = write(tmp_path / "agy", PARK)
    before, first, _ = other_harness_output(tmp_path)
    path.write_text(path.read_text() + "\n")  # changed since it was last read
    target = {"transcript": path, "logs": path.parent, "brain": path.parents[3]}[part]
    target.chmod(0)
    try:
        after, data, collected = other_harness_output(tmp_path)
        recorded = run(tmp_path, "record", "--harness", "claude", "--session-id", "one", "--review-rounds", "1")
    finally:
        target.chmod(0o700)
    assert after == before
    assert "Permission denied" in collected.stderr + json.dumps(data["errors"])
    assert [r["id"] for r in data["runs"]] == [r["id"] for r in first["runs"]]
    assert recorded.returncode == 0, recorded.stderr


WATCH = """
import os, runpy, sys
home = os.environ["HOME"]
def listed(event, args):
    if event in ("os.listdir", "os.scandir") and str(args[0]).startswith(home):
        print("LISTED", args[0], file=sys.stderr)
sys.addaudithook(listed)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def test_only_commands_that_need_antigravity_transcripts_list_the_home_directory(tmp_path):
    home, state = tmp_path / "home", tmp_path / "state"
    write(home / ".t3/userdata/providers/antigravity/0abc/antigravity-acp", PARK)
    write(home / ".gemini/antigravity", PARK, CHILD)
    other_harness_runs(tmp_path)

    def command(*args):
        result = subprocess.run(
            [sys.executable, "-c", WATCH, str(SCRIPT), "--state", str(state), "--claude-root", str(tmp_path / "claude"),
             "--codex-root", str(tmp_path / "codex"), *args],
            capture_output=True, text=True, env={**os.environ, "HOME": str(home)})
        assert result.returncode == 0, result.stderr
        return "LISTED" in result.stderr

    assert command("collect", "--since", SINCE)
    runs = json.loads((state / "runs.json").read_text())["runs"]
    assert sorted(r["harness"] for r in runs) == ["antigravity", "antigravity", "claude", "codex"]
    assert command("record", "--harness", "antigravity", "--session-id", SID, "--review-rounds", "1")
    for args in (["summary"], ["report"], ["record", "--run-id", runs[0]["id"], "--review-rounds", "1"],
                 ["record", "--harness", "claude", "--session-id", "one", "--review-rounds", "1"],
                 ["record", "--harness", "codex", "--session-id", "two", "--review-rounds", "1"]):
        assert not command(*args), args
