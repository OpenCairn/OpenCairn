"""panel-despatch.py: one frozen brief, a flat baseline, concurrent read-only seats, honest status."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / ".claude/scripts"

# A stand-in seat: records its arguments, directory and piped input, then prints a review.
FAKE_SEAT = """#!/bin/sh
name=$(basename "$0")
log="$FAKE_LOG/$name"
if [ "$1" = "--version" ]; then echo "$name 9.9.9"; exit 0; fi
if [ "$1" = "--list-sessions" ]; then echo "  7. earlier review [aaaa]"; echo "  8. this review [bbbb]"; exit 0; fi
printf '%s\\n' "$@" > "$log.args"
echo run >> "$log.calls"
pwd > "$log.cwd"
echo "$GEMINI_CLI_TRUST_WORKSPACE" > "$log.trust"
cat > "$log.stdin"
if [ "$name" = codex ]; then
  echo "model: test-model" >&2; echo "reasoning effort: xhigh" >&2
  echo "session id: 01234567-89ab-cdef-0123-456789abcdef" >&2
fi
[ -n "$FAKE_SLEEP" ] && [ "$name" = "$FAKE_SLEEP" ] && sleep 30
[ -n "$FAKE_EDIT" ] && [ "$name" = gemini ] && echo tampered >> "$FAKE_EDIT"
[ -n "$FAKE_FAIL" ] && [ "$name" = "$FAKE_FAIL" ] && { echo "auth failed" >&2; exit 5; }
echo "review from $name"
"""

# A stand-in for the Grok client's review call; packet preparation uses the real client.
FAKE_XAI = """import sys
if "--probe" in sys.argv:
    print("grok seat: unavailable"); sys.exit(1)
i = sys.argv.index("--panel-review")
assert "--prepared" in sys.argv and "--source" not in sys.argv
open(sys.argv[i + 1]).read()
print("review from grok")
"""


# A stand-in Antigravity CLI: quota from FAKE_WEEKLY/FAKE_5H, a JSON review, or a failure.
FAKE_AGY = """#!/usr/bin/env python3
import json, os, re, sys, time
log = os.path.join(os.environ["FAKE_LOG"], "agy")
args = sys.argv[1:]
if args == ["--version"]:
    print("1.5.30"); sys.exit(0)
if args[:1] == ["usage"]:
    form = os.environ.get("FAKE_USAGE", "json")
    weekly, five = float(os.environ.get("FAKE_WEEKLY", "0.75")), float(os.environ.get("FAKE_5H", "1"))
    text = (f"Gemini Models\\tWeekly Limit Remaining\\t{weekly * 100:.0f}%\\t2026-12-20T00:45:07Z\\n"
            f"Gemini Models\\tFive Hour Limit Remaining\\t{five * 100:.0f}%\\t2026-12-14T09:11:55Z\\n"
            "Claude and GPT models\\tWeekly Limit Remaining\\t100%\\t\\n")
    if form == "garbage":
        print("Signed out"); sys.exit(0)
    if form == "text":
        print(text, end=""); sys.exit(0)
    print(json.dumps({"status": "SUCCESS", "response": text, "command": {"data": {"groups": [
        {"name": "Gemini Models", "buckets": [{"window": "weekly", "remaining_fraction": weekly},
                                              {"window": "5h", "remaining_fraction": five}]},
        {"name": "Claude and GPT models", "buckets": [{"window": "weekly", "remaining_fraction": 1}]}]}}}))
    sys.exit(0)
open(log + ".args", "w").write("\\n".join(args) + "\\n")
open(log + ".calls", "a").write("run\\n")
open(log + ".cwd", "w").write(os.getcwd() + "\\n")
open(log + ".stdin", "w").write(sys.stdin.read())
prompt = next(a for a in args if a.startswith("--print="))
open(log + ".brief", "w").write(open(re.search(r"the file (\\S+)\\. Read", prompt).group(1)).read())
if os.environ.get("FAKE_AGY_SLEEP"):
    time.sleep(30)
if os.environ.get("FAKE_AGY_FAIL"):
    print("Error: weekly quota exhausted", file=sys.stderr); sys.exit(1)
result, code = {"conversation_id": "conv-0123", "status": "SUCCESS", "response": "review from agy\\n"}, 0
shape = os.environ.get("FAKE_AGY_SHAPE")
if shape == "denied":  # a read it could not ask about headless cut the turn short
    result.update(response="Starting review: the plan has", denied_actions=[{"action": "read_file"}])
elif shape == "empty":
    result.update(response="")
elif shape == "status":
    result.update(status="ERROR", response="partial")
elif shape == "error":
    result.update(response="partial", error="print timeout after 6s with the turn still in progress")
elif shape == "exit":
    result.update(response="half a review"); code = 2
print(json.dumps(result))
sys.exit(code)
"""


class PanelDespatch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.scripts = self.tmp / "scripts"
        self.scripts.mkdir()
        shutil.copy(SCRIPTS / "panel-despatch.py", self.scripts)
        shutil.copy(SCRIPTS / "xai_client.py", self.scripts)
        self.bin, self.log, self.home = self.tmp / "bin", self.tmp / "log", self.tmp / "home"
        self.scratch = self.tmp / "scratch"
        for d in (self.bin, self.log, self.home / ".codex", self.scratch):
            d.mkdir(parents=True)
        for name in ("gemini", "codex"):
            self._seat(name)
        # Only the tools the fakes call: a system directory on PATH could hold a real seat.
        for tool in ("basename", "cat", "sleep"):
            (self.bin / tool).symlink_to(shutil.which(tool))
        (self.bin / "python3").symlink_to(sys.executable)
        (self.home / ".codex/panel.config.toml").write_text('model = "test-model"\nmodel_reasoning_effort = "xhigh"\n')
        self.work = self.tmp / "work"
        (self.work / "docs/guides").mkdir(parents=True)
        self.target = self.work / "docs/guides/plan.md"
        self.target.write_text("the plan under review\n")
        self.other = self.work / "notes.md"
        self.other.write_text("supporting notes\n")
        self.brief = self.tmp / "raw-brief"
        self.brief.write_text("Review the plan. Disagree where warranted.\n")
        self.env = dict(os.environ, PATH=str(self.bin), HOME=str(self.home),
                        TMPDIR=str(self.scratch), FAKE_LOG=str(self.log))
        for key in ("CODEX_HOME", "FAKE_SLEEP", "FAKE_EDIT", "FAKE_FAIL", "PANEL_GEMINI_ROUTE", "PANEL_AGY_MODEL",
                    "PANEL_AGY_MIN_WEEKLY", "PANEL_AGY_MIN_5H"):
            self.env.pop(key, None)
        (self.home / ".gemini").mkdir()
        (self.home / ".gemini/settings.json").write_text('{"model": {"name": "gemini-test-pro"}}')

    def _seat(self, name):
        path = self.bin / name
        path.write_text(FAKE_SEAT)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def fake_agy(self):
        path = self.bin / "agy"
        path.write_text(FAKE_AGY)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def calls(self, name):
        path = self.log / f"{name}.calls"
        return path.read_text().splitlines() if path.exists() else []

    def route_of(self, run):
        return json.loads((run / "gemini.route").read_text())

    def run_script(self, *args, **env):
        return subprocess.run([sys.executable, str(self.scripts / "panel-despatch.py"), *map(str, args)],
                              capture_output=True, text=True, env=dict(self.env, **env))

    def prepare(self, *extra, seats="claude,gemini,codex", **env):
        out = self.run_script("prepare", "--brief", self.brief, "--target", self.target, "--root", self.work,
                              "--seats", seats, *extra, **env)
        self.assertEqual(0, out.returncode, out.stderr)
        self.prepared = out.stdout
        return Path(out.stdout.split("run directory: ", 1)[1].splitlines()[0])

    def fake_grok(self):
        (self.scripts / "xai_client.py").write_text(FAKE_XAI)

    def test_prepare_without_grok_freezes_raw_brief_and_flat_baseline(self):
        run = self.prepare()
        self.assertEqual(self.scratch, run.parent)  # TMPDIR is honoured
        self.assertEqual(self.brief.read_bytes(), (run / "brief.md").read_bytes())
        self.assertFalse((run / "packet.json").exists())
        self.assertIn('decision = "deny"', (run / "gemini-ro-policy.toml").read_text())
        self.assertEqual(["SHA256SUMS", "work_docs_guides_plan.md"], sorted(p.name for p in (run / "baseline").iterdir()))
        digest = hashlib.sha256(self.target.read_bytes()).hexdigest()
        self.assertEqual(f"{digest}  work_docs_guides_plan.md\n", (run / "baseline/SHA256SUMS").read_text())
        state = json.loads((run / "despatch.json").read_text())
        self.assertEqual(["claude", "gemini", "codex"], state["seats"])
        self.assertEqual(str(self.target), state["targets"][0]["path"])

    def test_prepare_with_grok_inlines_targets_and_sources_once(self):
        run = self.prepare("--source", self.other, seats="claude,grok")
        brief = (run / "brief.md").read_text()
        self.assertTrue(brief.startswith(self.brief.read_text()))
        self.assertEqual(1, brief.count("## Inlined source appendix"))
        self.assertIn("the plan under review", brief)
        self.assertIn("supporting notes", brief)
        receipt = json.loads((run / "packet.json").read_text())
        self.assertEqual([str(self.target), str(self.other)], [s["path"] for s in receipt["sources"]])
        self.assertEqual(["SHA256SUMS", "work_docs_guides_plan.md"], sorted(p.name for p in (run / "baseline").iterdir()))

    def test_failed_grok_preparation_creates_nothing(self):
        big = self.work / "big.md"
        big.write_bytes(b"x" * 400_001)
        out = self.run_script("prepare", "--brief", self.brief, "--target", self.target, "--source", big)
        self.assertEqual(2, out.returncode)
        self.assertIn("MAX_INLINE_BYTES", out.stderr)
        self.assertIn("reduced panel", out.stderr)
        self.assertEqual([], list(self.scratch.iterdir()))
        out = self.run_script("prepare", "--brief", self.brief)
        self.assertEqual(2, out.returncode)
        self.assertIn("Grok seat reads only inlined files", out.stderr)
        out = self.run_script("prepare", "--brief", self.brief, "--target", self.work / "docs")
        self.assertEqual(2, out.returncode)
        self.assertEqual([], list(self.scratch.iterdir()))

    def test_run_despatches_read_only_seats_with_the_frozen_brief(self):
        run = self.prepare("--source", self.other, "--root", self.home, seats="claude,gemini,codex,grok")
        self.fake_grok()
        out = self.run_script("run", run)
        self.assertEqual(0, out.returncode, out.stdout + out.stderr)
        brief = (run / "brief.md").read_text()
        for seat in ("gemini", "codex", "grok"):
            self.assertEqual(f"review from {seat}\n", (run / f"{seat}.out").read_text())
            self.assertEqual("0\n", (run / f"{seat}.exit").read_text())
            self.assertRegex((run / f"{seat}.time").read_text(), r"^\d+\n$")
        for seat in ("gemini", "codex"):
            self.assertEqual(brief, (self.log / f"{seat}.stdin").read_text())
            self.assertEqual(str(self.work), (self.log / f"{seat}.cwd").read_text().strip())
        gemini = (self.log / "gemini.args").read_text().splitlines()
        policy = gemini[gemini.index("--policy") + 1]
        self.assertTrue(policy.endswith(".toml") and Path(policy).is_file())
        self.assertEqual(str(self.home), gemini[gemini.index("--include-directories") + 1])
        self.assertEqual("true", (self.log / "gemini.trust").read_text().strip())
        self.assertEqual(["exec", "--sandbox", "read-only", "--skip-git-repo-check", "--profile", "panel", "-"],
                         (self.log / "codex.args").read_text().splitlines())
        self.assertIn("codex session: 01234567-89ab-cdef-0123-456789abcdef", out.stdout)
        self.assertIn("codex profile: ok", out.stdout)
        self.assertIn("8. this review", out.stdout)
        self.assertIn("claude  pending", out.stdout)
        self.assertIn(f"unchanged  {self.target}", out.stdout)

        again = self.run_script("run", run)
        self.assertEqual(2, again.returncode)
        self.assertIn("already despatched", again.stderr)

        self.assertEqual(3, self.run_script("status", run).returncode)  # the Claude seat is still owed
        (run / "claude.out").write_text("review from claude\n")
        status = self.run_script("status", run)
        self.assertEqual(0, status.returncode, status.stdout)
        self.assertIn("claude  returned", status.stdout)

    def test_failed_seat_and_changed_target_are_reported_not_absorbed(self):
        run = self.prepare()
        out = self.run_script("run", run, FAKE_FAIL="codex", FAKE_EDIT=str(self.target))
        self.assertEqual(3, out.returncode)
        self.assertRegex(out.stdout, r"codex\s+failed\s+exit 5, empty report \(\d+ s\): auth failed")
        self.assertRegex(out.stdout, r"gemini\s+returned")
        self.assertIn(f"CHANGED    {self.target}", out.stdout)
        self.assertEqual("the plan under review\n", (run / "baseline/work_docs_guides_plan.md").read_text())

    def test_fixture_path_cannot_reach_an_installed_seat(self):
        self.assertEqual([str(self.bin)], self.env["PATH"].split(os.pathsep))

    def test_missing_binary_and_profile_are_named(self):
        (self.bin / "gemini").unlink()
        (self.home / ".codex/panel.config.toml").unlink()
        run = self.prepare()
        out = self.run_script("run", run)
        self.assertEqual(3, out.returncode)
        self.assertRegex(out.stdout, r"gemini\s+failed\s+exit 127")
        self.assertNotIn("--profile", (self.log / "codex.args").read_text())
        self.assertIn("panel.config.toml missing, seat ran the interactive defaults", out.stdout)
        (self.home / ".codex/panel.config.toml").write_text('model = "other"\nmodel_reasoning_effort = "low"\n')
        run = self.prepare(seats="codex")
        out = self.run_script("run", run)
        self.assertIn("codex profile: MISCONFIGURED (ran test-model, xhigh; panel profile says other, low)", out.stdout)
        self.assertEqual(3, out.returncode)

    def test_timeout_stops_a_stuck_seat_and_records_it(self):
        run = self.prepare()
        start = time.monotonic()
        out = self.run_script("run", run, "--timeout", "1", FAKE_SLEEP="gemini")
        self.assertLess(time.monotonic() - start, 20)
        self.assertEqual(3, out.returncode)
        self.assertEqual("124\n", (run / "gemini.exit").read_text())
        self.assertRegex(out.stdout, r"gemini\s+failed\s+timed out")
        self.assertRegex(out.stdout, r"codex\s+returned")

    def test_target_named_like_the_manifest_keeps_its_own_copy(self):
        sums = self.work / "SHA256SUMS"
        sums.write_text("a target, not a manifest\n")
        out = self.run_script("prepare", "--brief", self.brief, "--target", sums, "--root", self.work,
                              "--seats", "claude,gemini")
        self.assertEqual(0, out.returncode, out.stderr)
        run = Path(out.stdout.split("run directory: ", 1)[1].splitlines()[0])
        self.assertEqual("a target, not a manifest\n", (run / "baseline/work_SHA256SUMS").read_text())
        self.assertIn("  work_SHA256SUMS\n", (run / "baseline/SHA256SUMS").read_text())

        status = self.run_script("status", run)
        self.assertRegex(status.stdout, r"gemini\s+missing\s+not despatched")
        (run / "gemini.out").write_text("half a review")
        status = self.run_script("status", run)
        self.assertEqual(3, status.returncode)
        self.assertRegex(status.stdout, r"gemini\s+running\s+no exit status yet")

    def test_default_root_is_the_working_directory_or_the_targets_common_directory(self):
        args = ("prepare", "--brief", self.brief, "--target", self.target, "--seats", "claude")
        inside = subprocess.run([sys.executable, str(self.scripts / "panel-despatch.py"), *map(str, args)],
                                capture_output=True, text=True, env=self.env, cwd=self.work)
        self.assertIn(f"start directory: {self.work}\n", inside.stdout)
        outside = self.run_script(*args)  # the test runner's directory does not hold the target
        run = Path(outside.stdout.split("run directory: ", 1)[1].splitlines()[0])
        self.assertIn(f"start directory: {self.target.parent}\n", outside.stdout)
        self.assertEqual(["SHA256SUMS", "guides_plan.md"], sorted(p.name for p in (run / "baseline").iterdir()))

    def test_script_is_executable_as_the_documents_invoke_it(self):
        self.assertTrue(os.access(SCRIPTS / "panel-despatch.py", os.X_OK))

    def test_probe_names_the_panel_to_announce(self):
        self.fake_grok()
        (self.bin / "codex").unlink()
        out = self.run_script("probe")
        self.assertEqual(0, out.returncode)
        self.assertIn("gemini: available (gemini 9.9.9)", out.stdout)
        self.assertIn("Codex, Grok unavailable. Panel: Claude + Gemini", out.stdout)
        self.assertIn("seats: claude,gemini", out.stdout)

    # --- Gemini seat route ------------------------------------------------------------------------------------------

    def test_agy_route_above_the_floors_runs_read_only_on_the_subscription(self):
        self.fake_agy()
        run = self.prepare("--root", self.home, seats="gemini")
        self.assertEqual("agy", self.route_of(run)["route"])
        self.assertEqual("gemini-4-neon-high(agy)\n", (run / "gemini.model").read_text())
        self.assertIn("gemini: agy subscription, gemini-4-neon-high (quota at prepare: weekly 75%, 5h 100%)",
                      self.prepared)
        out = self.run_script("run", run, "--timeout", "600")
        self.assertEqual(0, out.returncode, out.stdout + out.stderr)
        self.assertEqual("review from agy\n", (run / "gemini.out").read_text())
        self.assertEqual("conv-0123\n", (run / "gemini.sessions").read_text())
        self.assertIn("gemini conversation: conv-0123", out.stdout)
        self.assertFalse((self.log / "gemini.args").exists())  # the gemini CLI was not used
        args = (self.log / "agy.args").read_text().splitlines()
        for flag in ("--sandbox", "--disable-slash-commands"):
            self.assertIn(flag, args)
        self.assertNotIn("--dangerously-skip-permissions", args)
        self.assertEqual("gemini-4-neon-high", args[args.index("--model") + 1])
        self.assertEqual("600s", args[args.index("--print-timeout") + 1])
        self.assertEqual("json", args[args.index("--output-format") + 1])
        settings = json.loads(Path(args[args.index("--settings") + 1]).read_text())
        for rule in ("write_file(*)", "command(*)", "mcp(*)", "execute_url(*)", f"read_file({run})"):
            self.assertIn(rule, settings["permissions"]["deny"])
        added = [args[i + 1] for i, a in enumerate(args) if a == "--add-dir"]
        brief_dir = Path(self.route_of(run)["brief_dir"])
        self.assertEqual([str(brief_dir), str(self.home)], added)
        self.assertNotEqual(run, brief_dir.parent)  # the brief copy is outside the run directory
        self.assertNotIn(str(run), next(a for a in args if a.startswith("--print=")))
        self.assertIn(f"brief directory {brief_dir}", out.stdout)
        self.assertEqual((run / "brief.md").read_text(), (self.log / "agy.brief").read_text())
        self.assertEqual(str(self.work), (self.log / "agy.cwd").read_text().strip())
        self.assertEqual("", (self.log / "agy.stdin").read_text())
        self.assertIn("gemini: agy subscription, gemini-4-neon-high", out.stdout)
        self.assertIn(f"unchanged  {self.target}", out.stdout)
        status = self.run_script("status", run)
        self.assertEqual(0, status.returncode, status.stdout)
        self.assertRegex(status.stdout, r"gemini\s+returned")
        self.assertIn("gemini: agy subscription, gemini-4-neon-high", status.stdout)

    def test_api_route_below_either_floor(self):
        self.fake_agy()
        run = self.prepare(seats="gemini", FAKE_WEEKLY="0.18")
        self.assertEqual("api", self.route_of(run)["route"])
        self.assertEqual("gemini-test-pro\n", (run / "gemini.model").read_text())
        self.assertIn("gemini: gemini CLI, gemini-test-pro (agy skipped: weekly 18% < 25%)", self.prepared)
        run = self.prepare(seats="gemini", FAKE_5H="0.05")
        self.assertIn("(agy skipped: 5h 5% < 10%)", self.prepared)
        out = self.run_script("run", run)
        self.assertEqual(0, out.returncode, out.stdout + out.stderr)
        self.assertEqual("review from gemini\n", (run / "gemini.out").read_text())
        self.assertFalse((self.log / "agy.args").exists())
        self.assertIn("gemini: gemini CLI, gemini-test-pro (agy skipped: 5h 5% < 10%)", out.stdout)

    def test_floors_and_model_follow_the_environment(self):
        self.fake_agy()
        run = self.prepare(seats="gemini", FAKE_WEEKLY="0.18", PANEL_AGY_MIN_WEEKLY="15",
                           PANEL_AGY_MODEL="gemini-4-carbon-high")
        self.assertEqual({"route": "agy", "model": "gemini-4-carbon-high"},
                         {k: self.route_of(run)[k] for k in ("route", "model")})

    def test_a_floor_that_is_not_a_percentage_falls_back_to_its_default(self):
        self.fake_agy()
        for bad in ("lots", "nan", "inf", "150", "-1"):
            out = self.run_script("prepare", "--brief", self.brief, "--target", self.target, "--seats", "gemini",
                                  FAKE_WEEKLY="0.2", PANEL_AGY_MIN_WEEKLY=bad)
            self.assertEqual(0, out.returncode, out.stderr)
            self.assertIn(f"warning: PANEL_AGY_MIN_WEEKLY='{bad}' is not a percentage from 0 to 100; using 25",
                          out.stderr)
            self.assertIn("(agy skipped: weekly 20% < 25%)", out.stdout)

    def test_a_quota_equal_to_its_floor_clears_it(self):
        self.fake_agy()
        run = self.prepare(seats="gemini", FAKE_WEEKLY="0.29", PANEL_AGY_MIN_WEEKLY="29")  # 0.29 * 100 < 29 in floats
        self.assertEqual("agy", self.route_of(run)["route"])

    def test_api_route_when_agy_is_missing_or_its_usage_unreadable(self):
        run = self.prepare(seats="gemini")
        self.assertIn("gemini: gemini CLI, gemini-test-pro\n", self.prepared)  # no agy note for users without it
        self.assertEqual("gemini-test-pro\n", (run / "gemini.model").read_text())
        self.assertEqual("api", self.route_of(run)["route"])
        self.prepare(seats="gemini", PANEL_GEMINI_ROUTE="api")
        self.assertIn("gemini: gemini CLI, gemini-test-pro\n", self.prepared)
        self.fake_agy()
        run = self.prepare(seats="gemini", FAKE_USAGE="garbage")
        self.assertIn("(agy skipped: agy usage unreadable)", self.prepared)
        run = self.prepare(seats="gemini", FAKE_USAGE="text", FAKE_WEEKLY="0.5")  # the tab-separated form
        self.assertEqual({"weekly": 50.0, "5h": 100.0}, self.route_of(run)["quota"])

    def test_agy_only_machine_uses_agy_below_the_floors(self):
        self.fake_agy()
        (self.bin / "gemini").unlink()
        run = self.prepare(seats="gemini", FAKE_WEEKLY="0.1")
        self.assertEqual("agy", self.route_of(run)["route"])
        self.assertIn("gemini: agy subscription, gemini-4-neon-high (gemini CLI not on PATH; weekly 10% < 25%; "
                      "quota at prepare: weekly 10%, 5h 100%)", self.prepared)
        run = self.prepare(seats="gemini", FAKE_USAGE="garbage")
        self.assertEqual("agy", self.route_of(run)["route"])
        self.assertIn("(gemini CLI not on PATH; agy usage unreadable)", self.prepared)
        out = self.run_script("prepare", "--brief", self.brief, "--seats", "gemini", PANEL_GEMINI_ROUTE="api")
        self.assertEqual(2, out.returncode)
        self.assertIn("PANEL_GEMINI_ROUTE=api but gemini is not on PATH", out.stderr)

    def test_forced_routes(self):
        self.fake_agy()
        self.prepare(seats="gemini", PANEL_GEMINI_ROUTE="api")
        self.assertIn("gemini: gemini CLI, gemini-test-pro (agy skipped: PANEL_GEMINI_ROUTE=api)", self.prepared)
        run = self.prepare(seats="gemini", PANEL_GEMINI_ROUTE="agy", FAKE_WEEKLY="0.01")
        self.assertEqual("agy", self.route_of(run)["route"])
        self.assertIn("gemini: agy subscription, gemini-4-neon-high (forced; quota at prepare: weekly 1%", self.prepared)
        (self.bin / "agy").unlink()
        before = sorted(self.scratch.iterdir())
        for value in ("agy", "subscription"):
            out = self.run_script("prepare", "--brief", self.brief, "--seats", "gemini", PANEL_GEMINI_ROUTE=value)
            self.assertEqual(2, out.returncode)
            self.assertIn("PANEL_GEMINI_ROUTE", out.stderr)
        self.assertEqual(before, sorted(self.scratch.iterdir()))

    def test_agy_failure_falls_back_once_to_the_gemini_cli(self):
        self.fake_agy()
        run = self.prepare(seats="claude,gemini")
        out = self.run_script("run", run, FAKE_AGY_FAIL="1")
        self.assertEqual(0, out.returncode, out.stdout + out.stderr)
        self.assertEqual("review from gemini\n", (run / "gemini.out").read_text())
        self.assertEqual("1\n", (run / "gemini.agy.exit").read_text())
        self.assertIn("quota exhausted", (run / "gemini.agy.err").read_text())
        self.assertEqual("gemini-test-pro\n", (run / "gemini.model").read_text())
        why = "gemini: gemini CLI, gemini-test-pro (fell back after agy failed: exit 1; no JSON result: " \
              "Error: weekly quota exhausted)"
        self.assertIn(why, out.stdout)
        self.assertIn(why, self.run_script("status", run).stdout)
        self.assertIn("8. this review", out.stdout)  # the gemini CLI's session rows
        self.assertEqual(["run"], self.calls("gemini"))  # the fallback ran exactly once

    def assert_fell_back_from(self, shape, why, kept):
        self.fake_agy()
        run = self.prepare(seats="gemini")
        out = self.run_script("run", run, FAKE_AGY_SHAPE=shape)
        self.assertEqual(0, out.returncode, out.stdout + out.stderr)
        self.assertEqual("review from gemini\n", (run / "gemini.out").read_text())
        self.assertEqual(kept, (run / "gemini.agy.out").read_text() if kept else (run / "gemini.agy.out").exists())
        self.assertIn(f"(fell back after agy failed: {why})", out.stdout)
        self.assertEqual(["run"], self.calls("agy"))
        self.assertEqual(["run"], self.calls("gemini"))

    def test_a_turn_cut_short_by_a_denied_action_is_not_a_review(self):
        self.assert_fell_back_from("denied", "denied read_file", "Starting review: the plan has")

    def test_an_empty_response_is_not_a_review(self):
        self.assert_fell_back_from("empty", "empty response", False)

    def test_a_response_with_a_failing_exit_is_not_a_review(self):
        self.assert_fell_back_from("exit", "exit 2", "half a review")

    def test_a_response_with_an_error_status_or_field_is_not_a_review(self):
        self.assert_fell_back_from("status", "status ERROR", "partial")
        for name in ("agy", "gemini"):
            (self.log / f"{name}.calls").unlink()
        self.assert_fell_back_from("error", "error print timeout after 6s with the turn still in progress", "partial")

    def test_agy_timeout_is_recorded_without_a_fallback(self):
        self.fake_agy()
        run = self.prepare(seats="gemini")
        out = self.run_script("run", run, "--timeout", "1", FAKE_AGY_SLEEP="1")
        self.assertEqual(3, out.returncode)
        self.assertEqual("124\n", (run / "gemini.exit").read_text())
        self.assertRegex(out.stdout, r"gemini\s+failed\s+timed out")
        self.assertFalse((self.log / "gemini.args").exists())
        self.assertFalse((run / "gemini.agy.exit").exists())

    def assert_no_fallback(self, run, out, blocker, exit_code):
        self.assertEqual(3, out.returncode, out.stdout + out.stderr)
        self.assertEqual("agy", self.route_of(run)["route"])
        self.assertEqual(blocker, self.route_of(run)["no_fallback"])
        self.assertEqual(f"{exit_code}\n", (run / "gemini.exit").read_text())
        self.assertFalse((run / "gemini.agy.exit").exists())
        self.assertEqual([], self.calls("gemini"))
        self.assertIn(f"failed, no fallback: {blocker})", out.stdout)

    def test_a_stopped_run_does_not_fall_back(self):
        self.fake_agy()
        run = self.prepare(seats="gemini")
        proc = subprocess.Popen([sys.executable, str(self.scripts / "panel-despatch.py"), "run", str(run)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=dict(self.env, FAKE_AGY_SLEEP="1"))
        for _ in range(100):
            if (self.log / "agy.args").exists():
                break
            time.sleep(0.1)
        proc.terminate()
        stdout, stderr = proc.communicate(timeout=30)
        self.assert_no_fallback(run, subprocess.CompletedProcess([], proc.returncode, stdout, stderr),
                                "run was stopped", 124)

    def test_no_fallback_with_under_a_minute_left(self):
        self.fake_agy()
        run = self.prepare(seats="gemini")
        out = self.run_script("run", run, "--timeout", "30", FAKE_AGY_FAIL="1")
        self.assert_no_fallback(run, out, "under 60 s left", 1)
        self.assertRegex(out.stdout, r"gemini\s+failed\s+exit 1, empty report \(\d+ s\): panel-despatch: agy gave "
                                     r"no usable review \(exit 1; no JSON result: Error: weekly quota exhausted\)")

    def test_forced_agy_reports_its_failure_instead_of_paying_for_the_api(self):
        self.fake_agy()
        run = self.prepare(seats="gemini", PANEL_GEMINI_ROUTE="agy")
        out = self.run_script("run", run, FAKE_AGY_SHAPE="denied")
        self.assert_no_fallback(run, out, "PANEL_GEMINI_ROUTE=agy", 0)
        self.assertEqual("Starting review: the plan has", (run / "gemini.agy.out").read_text())
        self.assertFalse((run / "gemini.out").exists())
        self.assertRegex(self.run_script("status", run).stdout, r"gemini\s+failed\s+exit 0, empty report")

    def test_no_fallback_without_the_gemini_cli(self):
        self.fake_agy()
        (self.bin / "gemini").unlink()
        run = self.prepare(seats="gemini")
        self.assert_no_fallback(run, self.run_script("run", run, FAKE_AGY_FAIL="1"), "gemini CLI not on PATH", 1)

    def test_agy_that_cannot_start_falls_back_once(self):
        self.fake_agy()
        run = self.prepare(seats="gemini")
        (self.bin / "agy").chmod(0o644)
        out = self.run_script("run", run)
        self.assertEqual(0, out.returncode, out.stdout + out.stderr)
        self.assertEqual("review from gemini\n", (run / "gemini.out").read_text())
        self.assertEqual("127\n", (run / "gemini.agy.exit").read_text())
        self.assertIn("(fell back after agy failed: not started: could not start agy:", out.stdout)
        self.assertEqual(["run"], self.calls("gemini"))
        (self.log / "gemini.calls").unlink()
        (self.bin / "agy").chmod(0o755)
        run = self.prepare(seats="gemini")
        (self.bin / "agy").chmod(0o644)
        self.assert_no_fallback(run, self.run_script("run", run, "--timeout", "30"), "under 60 s left", 127)

    def test_probe_counts_agy_as_a_gemini_seat(self):
        self.fake_grok()
        self.fake_agy()
        (self.bin / "gemini").unlink()
        out = self.run_script("probe")
        self.assertIn("agy: available (1.5.30)", out.stdout)
        self.assertIn("seats: claude,gemini,codex", out.stdout)


if __name__ == "__main__":
    unittest.main()
