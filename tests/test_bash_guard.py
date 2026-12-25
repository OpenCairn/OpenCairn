"""bash-guard.py: deny the shell mistakes it targets, warn on two more, pass look-alikes.

Positive fixtures are shaped like real past mistakes; negatives are the
legitimate commands they resemble. Commands are only passed to the hook as
JSON, never executed.
"""
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / '.claude/scripts/bash-guard.py'


def run_hook(command, tool='Bash', background=False):
    event = {'hook_event_name': 'PreToolUse', 'tool_name': tool,
             'tool_input': {'command': command, 'run_in_background': background}, 'cwd': '/tmp'}
    result = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), text=True,
                            capture_output=True, timeout=20)
    assert result.returncode == 0 and result.stderr == '', result.stderr
    return json.loads(result.stdout)['hookSpecificOutput'] if result.stdout else None


class BashGuard(unittest.TestCase):
    def denied(self, command, needle):
        out = run_hook(command)
        self.assertIsNotNone(out, command)
        self.assertEqual(out.get('permissionDecision'), 'deny', (command, out))
        self.assertIn(needle, out['permissionDecisionReason'])

    def warned(self, command, needle):
        out = run_hook(command)
        self.assertIsNotNone(out, command)
        self.assertNotIn('permissionDecision', out, command)
        self.assertIn(needle, out['additionalContext'])

    def passed(self, command):
        self.assertIsNone(run_hook(command), command)

    def test_inline_hash_is_denied(self):
        msg = 'Pass a literal hash'
        self.denied('L=scripts/locked-edit.sh; $L "$f" --replace-whole '
                    '"$(sha256sum "$f" | cut -d\' \' -f1)" < "$src" && cmp "$f" "$src"', msg)
        self.denied('for p in a.html b.css; do locked-edit.sh "$D/$p" --replace-whole '
                    '"$(sha256sum "$D/$p"|cut -d\' \' -f1)" < "$S/$p"; done', msg)
        self.denied('locked-edit.sh "$f" --replace-whole `shasum -a 256 "$f" | cut -c1-64` < new', msg)
        self.denied('locked-edit.sh "$src" --move "$dst" "$(sha256sum "$src" | cut -d\' \' -f1)"', msg)

    def test_literal_or_recorded_hash_passes(self):
        self.passed('locked-edit.sh "$f" --replace-whole '
                    '9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08 < staged')
        self.passed('locked-edit.sh "$f" --replace-whole MISSING < staged')
        self.passed('locked-edit.sh "$f" --replace-whole "$(cat "$S/recorded.sha256")" < staged')
        self.passed('h=$(sha256sum "$f" | cut -d\' \' -f1); echo "$h" > "$S/recorded.sha256"')

    def test_hash_held_in_a_variable_from_the_same_command_only_warns(self):
        note = 'computed earlier in this same command'
        self.warned('H=$(sha256sum "$f" | cut -d\' \' -f1); transform < "$f" > "$s"; '
                    'locked-edit.sh "$f" --replace-whole "$H" < "$s"', note)
        self.warned('export H="$(shasum -a 256 "$f" | cut -c1-64)" && '
                    'locked-edit.sh "$f" --replace-whole ${H} < "$s"', note)
        self.passed('H=$(cat "$S/recorded.sha256"); locked-edit.sh "$f" --replace-whole "$H" < "$s"')
        self.passed('H=$(sha256sum "$f"); H=abc; locked-edit.sh "$f" --replace-whole "$H" < "$s"')

    def test_whole_tree_staging_is_denied(self):
        msg = 'git add -- <path>'
        for command in ('cd repo && git add -A . && git commit -q -F - <<\'EOF\'\nmsg\nEOF',
                        'git add -A && git commit -m x', 'git add .', 'git add --all',
                        'git add -u && git rebase --continue', 'git commit -q -am "Fix the thing"',
                        'git -C repo commit --all -m x', 'git commit -m x -a', 'sudo git add -A'):
            self.denied(command, msg)

    def test_combined_shell_flags_holding_c_are_read(self):
        msg = 'git add -- <path>'
        self.denied("bash -lc 'cd repo && git add -A'", msg)
        self.denied("sh -ec 'git add .'", msg)
        self.passed("bash -l script.sh 'git add -A'")

    def test_option_clusters_ending_in_a_value_taking_letter(self):
        msg = 'git add -- <path>'
        self.denied("bash -euo pipefail -c 'git add -A'", msg)
        self.denied('sudo -nu root git add -A', msg)
        self.denied("ssh -tp 2222 host 'git add -A'", msg)
        self.passed('git add -An')
        self.denied('git commit -qam x', msg)
        self.passed('git commit -ma -- a.py')
        # The value of -u is not the pattern.
        self.passed("pgrep -fu root '[r]sync' >/dev/null")
        self.denied('pgrep -fu root rsync >/dev/null', 'matches its own shell')

    def test_staging_parser_gaps(self):
        msg = 'git add -- <path>'
        self.denied('git add . README.md', msg)
        self.denied('git add README.md :/', msg)
        self.passed('git commit -m "--all" -- a.py')
        self.passed('git commit --only -m -a -- a.py')
        # An apostrophe in a here-document inside $(...) once made the whole command unreadable.
        self.denied("git add -A && git commit -m \"$(cat <<'EOF'\nDon't sweep (others') work\nEOF\n)\"", msg)
        self.passed("git add -- a.py && git commit -m \"$(cat <<'EOF'\nDon't sweep\nEOF\n)\" -- a.py")

    def test_explicit_staging_passes(self):
        for command in ('git add -- a.py b.py', 'git add -A src/x', 'git add -A -- src/x',
                        'git add -u -- docs/a.md', 'git commit --only -m x -- a.py',
                        'git commit -m "mention -a and git add -A in the message"',
                        "git commit -F - <<'EOF'\nUse git add -A in a fresh repo\nEOF",
                        'git commit --amend --no-edit', 'git add -N .', 'git add -n .',
                        'echo "then run: git init && git add -A && git commit -m Baseline"'):
            self.passed(command)

    def test_self_matching_pgrep_is_denied(self):
        msg = 'matches its own shell'
        self.denied('while pgrep -f "rsync -a --partial model.gguf" >/dev/null; do sleep 20; done', msg)
        self.denied("until ! pgrep -f 'extract.sh .*test.pdf' >/dev/null; do sleep 3; done", msg)
        self.denied("timeout 15 bash -c 'until pgrep -f \"listen --port 9\" >/dev/null; do sleep 1; done'", msg)
        self.denied("ssh host 'pkill -f \"run_pilot.sh trials\"; systemctl --user stop x'", msg)
        self.denied("timeout 20 ssh -o BatchMode=yes host 'pgrep -f backup >/dev/null && echo ALIVE'", msg)

    def test_top_level_pkill_and_boolean_pgrep_are_denied(self):
        msg = 'matches its own shell'
        self.denied('pkill -f "server --port 8799"; sleep 1', msg)
        self.denied('pkill -f .', msg)
        self.denied("pkill -f '^.*worker'", msg)
        self.denied('pgrep -f "job.py" || echo gone', msg)
        self.denied('pgrep -f "job.py" && echo running', msg)
        self.denied('pgrep -f job.py >/dev/null; echo $?', msg)
        self.denied('pgrep -f job.py &>/dev/null', msg)
        self.denied('pgrep -qf job.py; echo $?', msg)
        self.denied('if pgrep -f "job.py"; then echo up; fi', msg)
        self.denied('if true; then :; elif pgrep -f job.py >/dev/null; then echo up; fi', msg)
        self.denied('[ "$(pgrep -f job.py)" ] && echo up', msg)
        self.denied('pid=$(pgrep -f job.py) && kill "$pid"', msg)
        # The bracket only helps while the plain text stays out of the command line.
        self.denied("pgrep -f '[r]sync -a' || rsync -a src dst", msg)

    def test_nested_pgrep_is_judged_by_the_shell_that_holds_it(self):
        msg = 'matches its own shell'
        # A lone remote command is exec'd: no shell on that host holds the pattern.
        self.passed("ssh host 'pgrep -f backup'")
        self.passed("ssh host 'pgrep -f backup >/dev/null'")
        self.passed("ssh host 'pkill -f \"run_pilot.sh trials\"'")
        self.denied("ssh host 'pgrep -f backup | head -1'", msg)
        self.denied("ssh host 'for i in 1 2; do pgrep -f backup; done'", msg)
        self.warned("ssh host 'pgrep -af backup; uptime'", 'pgrep -f')
        # bash -c runs locally, under the Bash tool's shell, which holds the pattern too.
        self.denied("bash -c 'pkill -f worker'", msg)
        self.denied("bash -c 'pgrep -f worker >/dev/null'", msg)
        self.denied("bash -c 'pgrep -f worker; echo done'", msg)
        self.warned("bash -c 'pgrep -f worker'", 'pgrep -f')
        # Without -a, pgrep prints bare PIDs, so grep -v pgrep filters nothing.
        self.denied('while pgrep -f worker | grep -v pgrep; do sleep 1; done', msg)
        self.denied("while pgrep -f '^.*worker' >/dev/null; do sleep 1; done", msg)
        self.passed('while pgrep -af worker | grep -v pgrep >/dev/null; do sleep 1; done')

    def test_safe_pgrep_forms_pass_and_others_warn(self):
        self.passed("while pgrep -f '[r]sync -a --partial' >/dev/null; do sleep 20; done")
        self.passed('while kill -0 "$pid" 2>/dev/null; do sleep 5; done')
        self.passed("ssh host 'pgrep -af \"worker\" | grep -v pgrep'")
        self.passed("ssh host 'pkill -f \"^/opt/venv/bin/python3 /opt/tool\"'")
        self.passed('pgrep -x rsync')
        self.warned('pgrep -f "job.py"', 'pgrep -f')
        self.warned('pgrep -af "job.py" 2>/dev/null; echo done', 'pgrep -f')
        self.warned('pgrep -f job.py 2>/dev/null', 'pgrep -f')
        self.warned('while true; do pgrep -f job.py; sleep 1; done', 'pgrep -f')
        self.passed("pkill -f '[s]erver --port 8799'; sleep 1")
        self.passed("pkill -f '^python3 server.py'")
        self.passed("pkill -x -f 'uv cache clean' 2>/dev/null; pgrep -xf 'uv cache clean' && echo up")
        self.passed("if pgrep -f '[j]ob.py' >/dev/null; then echo up; fi")
        self.passed("pgrep -af 'job.py' | grep -v pgrep")

    def test_pkill_signal_names_are_not_option_clusters(self):
        # -STOP ends in P and -TSTP too; read as a cluster, -P swallows the -f that follows.
        for signal in ('-STOP', '-TSTP', '-SIGSTOP', '-TERM', '-9'):
            self.denied(f'pkill {signal} -f "server --port 8799"', 'matches its own shell')
        self.passed('pkill -STOP -x worker')
        self.passed('pkill -P 4321 worker')

    def test_waiting_on_own_background_task_draws_a_note(self):
        note = 'reports by itself'
        out = '/tmp/claude-1000/project/session/tasks/b0abc123.output'
        self.warned(f'sleep 60; tail -5 {out}', note)
        self.warned(f'O={out}; for i in $(seq 50); do grep -q done $O && break; sleep 4; done; cat $O', note)
        self.warned(f"timeout 500 bash -c 'until [ -s {out} ]; do sleep 4; done'; cat {out}", note)
        self.warned(f'sleep 2m; cat {out}', note)

    def test_ordinary_reads_and_waits_draw_no_note(self):
        out = '/tmp/claude-1000/project/session/tasks/b0abc123.output'
        self.passed(f'cat {out}')
        self.passed(f'sleep 3; grep -o "http://127[^ ]*" {out} | head -1')
        self.passed('sleep 60; tail -5 build.log')
        self.passed('until [ -f done ]; do sleep 5; done')
        self.passed(f"ssh host 'sleep 60'; cat {out}")
        self.passed(f"cat > wait.sh <<'E'\nsleep 60; cat {out}\nE")
        self.assertIsNone(run_hook(f'until [ -s {out} ]; do sleep 5; done; next-step', background=True))

    def test_rg_escaped_pipe_warns_only_when_alternation_was_meant(self):
        note = 'literal pipe'
        self.warned('rg -n "2026-12-07\\|7 Dec" "Plan.md" | head -3', note)
        self.warned("b=$(rg -o -n 'generat\\(e\\|es\\|ed\\)' file)", note)
        self.passed("rg -n '^\\| col' table.md")
        self.passed("rg -n '\\[\\[Note\\|alias\\]\\]' notes.md")
        self.passed("rg -n 'one\\|two|three' file")
        self.passed("rg -F 'a\\|b' file")
        self.passed("grep -n 'a\\|b' file")
        self.passed("rg -o -r '$1' '^Brief path: (.*)$' \"$f\"")

    def test_non_bash_and_unreadable_input_pass(self):
        self.assertIsNone(run_hook('git add -A', tool='Write'))
        self.passed("echo 'unterminated && git add -A")


if __name__ == '__main__':
    unittest.main()
