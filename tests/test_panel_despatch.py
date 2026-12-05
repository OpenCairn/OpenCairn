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
        (self.home / ".codex/panel.config.toml").write_text('model = "test-model"\nmodel_reasoning_effort = "xhigh"\n')
        self.work = self.tmp / "work"
        (self.work / "docs/guides").mkdir(parents=True)
        self.target = self.work / "docs/guides/plan.md"
        self.target.write_text("the plan under review\n")
        self.other = self.work / "notes.md"
        self.other.write_text("supporting notes\n")
        self.brief = self.tmp / "raw-brief"
        self.brief.write_text("Review the plan. Disagree where warranted.\n")
        self.env = dict(os.environ, PATH=f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin", HOME=str(self.home),
                        TMPDIR=str(self.scratch), FAKE_LOG=str(self.log))
        for key in ("CODEX_HOME", "FAKE_SLEEP", "FAKE_EDIT", "FAKE_FAIL"):
            self.env.pop(key, None)

    def _seat(self, name):
        path = self.bin / name
        path.write_text(FAKE_SEAT)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def run_script(self, *args, **env):
        return subprocess.run([sys.executable, str(self.scripts / "panel-despatch.py"), *map(str, args)],
                              capture_output=True, text=True, env=dict(self.env, **env))

    def prepare(self, *extra, seats="claude,gemini,codex"):
        out = self.run_script("prepare", "--brief", self.brief, "--target", self.target, "--root", self.work,
                              "--seats", seats, *extra)
        self.assertEqual(0, out.returncode, out.stderr)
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


if __name__ == "__main__":
    unittest.main()
