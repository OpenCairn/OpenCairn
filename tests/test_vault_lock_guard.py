"""vault-lock-guard.py: deny vault writes that bypass the locked writers, pass look-alikes.

Positive fixtures are shaped like real past mistakes (raw shell edits of notes,
copies into the vault, python read-modify-write); negatives are the legitimate
commands they resemble. Commands are only ever passed to the hook as JSON,
never executed.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / '.claude/scripts/vault-lock-guard.py'
SCRIPTS = ROOT / '.claude/scripts'


class VaultLockGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.vault = self.base / 'My Vault'
        (self.vault / '01 Now').mkdir(parents=True)
        (self.vault / 'Notes').mkdir()
        self.outside = self.base / 'work'
        self.outside.mkdir()
        (self.base / 'alias').symlink_to(self.vault)
        self.env = dict(os.environ, VAULT_PATH=str(self.vault), HOME=str(self.base))

    def run_hook(self, tool, cwd=None, env=None, **tool_input):
        event = {'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': tool_input,
                 'cwd': str(cwd or self.outside)}
        result = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), text=True,
                                capture_output=True, env=env or self.env, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        return json.loads(result.stdout)['hookSpecificOutput'] if result.stdout else None

    def assertDenied(self, tool, *needles, **kw):
        out = self.run_hook(tool, **kw)
        self.assertIsNotNone(out, (tool, kw))
        self.assertEqual(out['hookEventName'], 'PreToolUse')
        self.assertEqual(out['permissionDecision'], 'deny')
        for needle in needles:
            self.assertIn(needle, out['permissionDecisionReason'])
        return out['permissionDecisionReason']

    def assertPassed(self, tool, **kw):
        self.assertIsNone(self.run_hook(tool, **kw), (tool, kw))

    def bash_denied(self, command, *needles, cwd=None):
        return self.assertDenied('Bash', *needles, command=command, cwd=cwd)

    def bash_passed(self, command, cwd=None):
        self.assertPassed('Bash', command=command, cwd=cwd)

    def bash_warned(self, command, cwd=None):
        out = self.run_hook('Bash', command=command, cwd=cwd)
        self.assertIsNotNone(out, command)
        self.assertNotIn('permissionDecision', out)
        self.assertIn('locked-ingress.sh', out['additionalContext'])

    # Imports: warned, never denied ----------------------------------------------------

    def test_direct_imports_are_warned(self):
        (self.outside / 'a.mp3').write_text('x')
        (self.outside / 'shots').mkdir()
        (self.outside / 'shots/one.png').write_text('x')
        for command in (
                'cp talk.m4a "$VAULT_PATH/Notes/"', 'mv export.zip "$VAULT_PATH/Notes/export.zip"',
                'cp *.mp3 "$VAULT_PATH/Notes/"', 'cp -r shots "$VAULT_PATH/Notes/"',
                'rsync -a talk.wav "$VAULT_PATH/Notes/"',
                'adb pull /sdcard/DCIM/IMG_1.jpg "$VAULT_PATH/Notes/"',
                'adb -s SERIAL pull -a /sdcard/DCIM "$VAULT_PATH/Notes"',
                'adb exec-out screencap -p > "$VAULT_PATH/Notes/s.png"',
                'python3 -c "plt.savefig(\'%s/Notes/plot.png\')"' % self.vault):
            with self.subTest(command=command):
                self.bash_warned(command)
        self.bash_warned('adb pull /sdcard/a.jpg', cwd=self.vault)

    def test_locked_imports_exports_and_built_files_stay_silent(self):
        (self.vault / 'Notes/a.png').write_text('x')
        for command in (
                '"%s/locked-ingress.sh" "$VAULT_PATH" talk.m4a "$VAULT_PATH/Notes/talk.m4a"' % SCRIPTS,
                'cp "$VAULT_PATH/Notes/a.png" /tmp/', 'adb pull /sdcard/a.jpg /tmp/',
                'adb push "$VAULT_PATH/Notes/a.png" /sdcard/',
                'mv "$VAULT_PATH/Notes/a.png" "$VAULT_PATH/Notes/b.png"',
                'cp app.js "$VAULT_PATH/Notes/app.js"', 'adb devices'):
            with self.subTest(command=command):
                self.bash_passed(command)

    def test_python_image_saves_beside_notes_are_warned_not_denied(self):
        notes = self.vault / 'Notes'
        (notes / 'a.md').write_text('x')
        for code in ("plt.savefig(os.path.join('%s', 'plot.png'))" % notes,
                     "img.save(Path('%s') / 'x.png')" % notes,
                     "out = Path('%s')\nimg.save(out / 'x.png')" % notes,
                     "plt.savefig(f'%s/{n}.png')" % notes,
                     "cv2.imwrite('%s/x.jpg', img)" % notes,
                     "img.save('%s/x.png')" % notes):
            with self.subTest(code=code):
                self.bash_warned("python3 - <<'EOF'\n%s\nEOF" % code)
        self.bash_passed("python3 - <<'EOF'\nmodel.save('%s/x.bin')\nEOF" % notes)
        self.bash_passed("python3 - <<'EOF'\nplt.savefig('/tmp/x.png')\nEOF")

    def test_a_note_in_the_same_command_is_still_denied(self):
        self.bash_denied('cp talk.m4a plan.md "$VAULT_PATH/Notes/"')

    # Editor and MCP tools -------------------------------------------------------------

    def test_editor_tools_into_the_vault_are_denied(self):
        self.assertDenied('Edit', 'locked-edit.sh', file_path=str(self.vault / '01 Now/Plan.md'))
        self.assertDenied('Write', file_path='../My Vault/Notes/new.md')
        self.assertDenied('MultiEdit', file_path=str(self.base / 'alias/Notes/a.md'))
        self.assertDenied('Write', file_path='$VAULT_PATH/Notes/new.md')
        self.assertDenied('Write', file_path=str(self.vault / 'Notes/board.canvas'))

    def test_editor_tools_on_vault_files_other_than_notes_pass(self):
        site = self.vault / 'Projects/site'
        site.mkdir(parents=True)
        (site / 'app.js').write_text('x')
        self.assertPassed('Edit', file_path=str(site / 'app.js'))
        self.assertPassed('Write', file_path=str(site / 'index.html'))
        self.assertPassed('MultiEdit', file_path=str(site / 'data.json'))
        self.assertPassed('NotebookEdit', notebook_path=str(self.vault / 'Notes/n.ipynb'))
        self.assertDenied('Edit', file_path=str(site / 'README.md'))

    def test_editor_tools_outside_the_vault_pass(self):
        self.assertPassed('Write', file_path=str(self.base / 'My Vault-backup/new.md'))
        self.assertPassed('Edit', file_path=str(self.vault / '../outside.md'))
        self.assertPassed('Write', file_path=str(self.outside / 'draft.md'))
        self.assertPassed('Read', file_path=str(self.vault / 'Notes/a.md'))

    def test_obsidian_tools_deny_writes_and_pass_reads(self):
        target = {'type': 'path', 'path': 'Notes/a.md'}
        for name in ('write_note', 'append_to_note', 'patch_note', 'replace_in_note'):
            self.assertDenied('mcp__obsidian__obsidian_' + name, 'Notes/a.md', target=target)
        self.assertDenied('mcp__obsidian__obsidian_delete_note', 'ask the user', target=target)
        fm = 'mcp__obsidian__obsidian_manage_frontmatter'
        self.assertDenied(fm, operation='set', key='status', value='done', target=target)
        self.assertDenied(fm, operation='delete', key='status', target=target)
        self.assertPassed(fm, operation='get', key='status', target=target)
        tags = 'mcp__obsidian__obsidian_manage_tags'
        self.assertDenied(tags, operation='add', tags=['x'], target=target)
        self.assertDenied(tags, operation='remove', tags=['x'], target=target)
        self.assertPassed(tags, operation='list', target=target)
        self.assertPassed('mcp__obsidian__obsidian_get_note', target=target)
        self.assertPassed('mcp__obsidian__obsidian_search_notes', query='x')
        self.assertPassed('mcp__other__obsidian_write_note', target=target)

    def test_without_a_vault_only_obsidian_writes_are_denied(self):
        for env in (dict(self.env, VAULT_PATH=''), dict(self.env, VAULT_PATH=str(self.base / 'missing'))):
            self.assertPassed('Write', env=env, file_path=str(self.vault / 'Notes/a.md'))
            self.assertPassed('Bash', env=env, command='echo x > "%s/Notes/a.md"' % self.vault)
            self.assertDenied('mcp__obsidian__obsidian_write_note', env=env,
                              target={'type': 'path', 'path': 'a.md'}, content='x')

    # Bash: denied -----------------------------------------------------------------------

    def test_redirection_and_tee_into_the_vault(self):
        self.bash_denied("cat > \"$VAULT_PATH/Notes/Summary.md\" <<'EOF'\n# Summary\nEOF", 'redirection >')
        self.bash_denied('echo "- [ ] call back" >> "%s/01 Now/Plan.md"' % self.vault, 'locked-edit.sh')
        self.bash_denied("printf '%s\\n' line | tee -a Notes/log.md", 'tee', cwd=self.vault)
        self.bash_denied('{ cat <<EOF\ntext\nEOF\n} > "$VAULT_PATH/Notes/page.md"')

    def test_in_place_editors_and_truncate(self):
        self.bash_denied('cd "$VAULT_PATH" && sed -i \'s/draft/sent/\' "Notes/Reply - draft.md"', 'sed -i')
        self.bash_denied("perl -0pi -e 's/a/b/' \"$VAULT_PATH/Notes/a.md\"", 'perl -i')
        self.bash_denied('truncate -s 0 "$VAULT_PATH/Notes/a.md"', 'truncate')

    def test_copies_moves_and_deletes(self):
        reason = self.bash_denied('cp /tmp/scan.md "$VAULT_PATH/Notes/"', 'cp', 'locked-ingress.sh')
        self.assertIn(str(SCRIPTS / 'locked-ingress.sh'), reason)
        drafts = self.outside / 'drafts'
        drafts.mkdir()
        (drafts / 'a.md').write_text('x')
        self.bash_denied('rsync -a "%s/" "$VAULT_PATH/Notes/drafts/"' % drafts, 'rsync')
        self.bash_denied('install -m 644 page.md "$VAULT_PATH/Notes/page.md"', 'install')
        self.bash_denied('mv ~/Downloads/paper.canvas "$VAULT_PATH/Notes/"', 'locked-ingress.sh')
        (self.vault / 'Notes/Old.md').write_text('x')
        self.bash_denied('rm -r "$VAULT_PATH/Notes"', 'rm')
        self.bash_denied('mv "Notes/Reply - draft.md" "Notes/Reply - sent.md"', '--move', cwd=self.vault)
        self.bash_denied('rm "$VAULT_PATH/Notes/Old note.md"', 'rm', 'ask the user')
        self.bash_denied('mv "$VAULT_PATH/Notes/a.md" /tmp/a.md', 'out of the vault')

    def test_folder_wipes_judge_the_folder_itself(self):
        travel = self.vault / '04 Areas/Travel'
        travel.mkdir(parents=True)
        (travel / 'Trip.md').write_text('x')
        empty = self.outside / 'empty'
        empty.mkdir()
        self.bash_denied('rsync -a --delete "%s/" "$VAULT_PATH/04 Areas/Travel/"' % empty, 'rsync --delete')
        self.bash_denied('rsync -a --delete-after "%s/" "$VAULT_PATH/04 Areas/Travel/"' % empty)
        self.bash_denied('rsync -t --delete "%s/" "$VAULT_PATH/04 Areas/Travel/"' % empty)
        self.bash_denied('rsync -a --remove-source-files "$VAULT_PATH/04 Areas/Travel/" /tmp/out/',
                         'remove-source-files')
        self.bash_denied('rsync -a --remove-source-files "$VAULT_PATH/04 Areas/Travel/" host:/srv/',
                         'remove-source-files')
        self.bash_denied('rm -rf "$VAULT_PATH/04 Areas/Travel/"*', 'rm')
        self.bash_denied('rm -f "$VAULT_PATH/04 Areas/"*/Trip.md', 'rm')
        self.bash_denied('shred -u "$VAULT_PATH/04 Areas/Travel/"T?ip*', 'shred')
        self.bash_denied('find "$VAULT_PATH/04 Areas" -type f -delete', 'find -delete')
        self.bash_denied('find . -name "*.md" -mtime +30 -delete', 'find -delete', cwd=travel)
        self.bash_denied("find \"$VAULT_PATH/04 Areas\" -name 'T*' -exec rm {} +", 'find -exec rm')
        self.bash_denied("find -L \"$VAULT_PATH\" -name '*.tmp' -o -name '*.md' -delete")

    def test_unquoted_globs_are_judged_by_what_they_match(self):
        (self.vault / 'Notes/a.txt').write_text('x')
        (self.vault / 'Notes/b.md').write_text('x')
        nested = self.vault / 'Projects/deep/er'
        nested.mkdir(parents=True)
        (nested / 'c.md').write_text('x')
        incoming = self.outside / 'incoming'
        incoming.mkdir()
        (incoming / 'a.txt').write_text('x')
        (incoming / 'd.md').write_text('x')

        self.bash_denied('mv "$VAULT_PATH/Notes/"* /tmp/x/', 'out of the vault', 'b.md')
        self.bash_denied('mv "$VAULT_PATH/Notes/a.txt" "$VAULT_PATH/Notes/"?.* /tmp/x/', 'b.md')
        self.bash_denied('mv "$VAULT_PATH/Notes/"[^a]* /tmp/x/', 'b.md')
        self.bash_denied('mv "$VAULT_PATH"/Pro*/* /tmp/x/', 'out of the vault')
        self.bash_denied('mv "$VAULT_PATH/Notes/"* "$VAULT_PATH/01 Now/"', '--move')
        self.bash_denied('cd "$VAULT_PATH/Notes" && mv * /tmp/x/', 'out of the vault')
        self.bash_denied('mv -t /tmp/x *', 'out of the vault', cwd=self.vault / 'Notes')
        self.bash_denied('rm *', 'rm', cwd=self.vault / 'Notes')
        self.bash_denied('mv "%s"/* /tmp/x/' % (self.base / 'alias/Notes'), 'out of the vault')
        self.bash_denied('rm -rf "%s"/*' % self.base, 'rm')
        self.bash_denied('mv "%s"/* "$VAULT_PATH/Notes/"' % incoming, 'locked-ingress.sh', 'd.md')
        for copy in ('cp', 'install -m 644', 'rsync -a', 'scp'):
            self.bash_denied('%s "%s"/* "$VAULT_PATH/Notes/"' % (copy, incoming), 'd.md')
        self.bash_denied('rsync -a --remove-source-files "$VAULT_PATH/Notes/"* host:/srv/',
                         'remove-source-files')
        # Nothing matches yet, but an earlier command could create the files.
        self.bash_denied('cp /tmp/none-here/*.md "$VAULT_PATH/Notes/"', 'cp')

    def test_globs_that_change_no_note_pass(self):
        (self.vault / 'Notes/a.txt').write_text('x')
        (self.vault / 'Notes/b.md').write_text('x')
        site = self.vault / 'Projects/site'
        (site / 'css').mkdir(parents=True)
        (site / 'app.js').write_text('x')
        build = self.outside / 'build'
        (build / 'docs').mkdir(parents=True)
        (build / 'index.html').write_text('x')
        (build / 'docs/readme.md').write_text('x')

        # Inside quotes or after a backslash a glob character is an ordinary one.
        for literal in ('"$VAULT_PATH/Notes/*"', "'%s/Notes/*'" % self.vault,
                        '"$VAULT_PATH/Notes/"\\*'):
            self.bash_passed('mv %s /tmp/x/' % literal)
            self.bash_passed('rm %s' % literal)
        self.bash_passed('mv "$VAULT_PATH/Notes/"*.txt /tmp/x/')
        self.bash_passed('mv "$VAULT_PATH/Notes/"*.none /tmp/x/')
        self.bash_passed('mv "$VAULT_PATH/Projects/site/"* /tmp/x/')
        self.bash_passed('cd "$VAULT_PATH/Projects/site" && mv * /tmp/x/')
        self.bash_passed('cp "$VAULT_PATH/Notes/"* /tmp/x/')
        self.bash_passed('cp "%s"/* "$VAULT_PATH/Projects/site/"' % build)  # no -r: skips docs/
        self.bash_passed('mv * /tmp/x/', cwd=build)
        self.bash_passed('rm -rf *', cwd=build)
        self.bash_passed('mv "%s"/* /tmp/x/' % build)
        self.bash_passed('mv "$UNSET_THING"/* /tmp/x/')
        self.bash_passed('rm -f "$VAULT_PATH/Notes/x.txt"$?')

    def test_glob_over_a_large_folder_stays_fast(self):
        big = self.vault / 'Projects/big'
        big.mkdir(parents=True)
        for i in range(20000):
            (big / ('%05d.dat' % i)).touch()
        started = time.monotonic()
        self.bash_passed('mv "$VAULT_PATH/Projects/big/"* /tmp/x/')
        self.assertLess(time.monotonic() - started, 5)

    def test_folder_operations_that_spare_notes_pass(self):
        site = self.vault / 'Projects/site'
        site.mkdir(parents=True)
        (site / 'app.js').write_text('x')
        (self.vault / 'Notes/a.md').write_text('x')
        self.bash_passed('rsync -a --delete build/ "$VAULT_PATH/Projects/site/"')
        self.bash_passed('rsync -an --delete /tmp/empty/ "$VAULT_PATH/Notes/"')
        self.bash_passed('rsync --dry-run -a --delete /tmp/empty/ "$VAULT_PATH/Notes/"')
        self.bash_passed('rsync -a --delete "$VAULT_PATH/Notes/" /tmp/backup/')
        self.bash_passed('rm -rf "$VAULT_PATH/Projects/site/"*')
        self.bash_passed('rm -f "$VAULT_PATH/Notes/"*.tmp')
        self.bash_passed("find \"$VAULT_PATH\" -name '*.tmp' -delete")
        self.bash_passed("find \"$VAULT_PATH\" -name .DS_Store -exec rm {} +")
        self.bash_passed('find "$VAULT_PATH" -type d -empty -delete')
        self.bash_passed('find "$VAULT_PATH/Projects/site" -delete')
        self.bash_passed('find "$VAULT_PATH/Notes" -name "*.md" -print')

    def test_python_writes(self):
        self.bash_denied("python3 - <<'EOF'\np = 'Notes/page.md'\ns = open(p).read()\n"
                         "open(p, 'w').write(s.replace('a', 'b'))\nEOF", 'python code', cwd=self.vault)
        self.bash_denied('python3 -c "from pathlib import Path; '
                         'Path(\'$VAULT_PATH/Notes/a.md\').write_text(\'x\')"', 'python code')
        self.bash_denied("python3 -I - <<'EOF'\nimport shutil\n"
                         "shutil.copy('/tmp/a.md', '%s/Notes/a.md')\nEOF" % self.vault)

    def test_python_rename_and_replace_judge_the_destination(self):
        for call in ("os.replace('/tmp/n.md', '%s/Notes/a.md')",
                     "os.rename('/tmp/staged', '%s/Notes/a.md')",
                     "os.replace(os.path.join('/tmp', 'n.md'), Path('%s/Notes/a.md'))"):
            self.bash_denied('python3 -c "import os; %s"' % (call % self.vault), 'python code')
        self.bash_denied("python3 - <<'EOF'\nimport os\np = 'Notes/a.md'\nos.replace(tmp, p)\nEOF",
                         'python code', cwd=self.vault)

        (self.vault / 'Notes/a.md').write_text('x')
        for call in ("os.replace('/tmp/n.md', '/tmp/a.md')",
                     "os.replace(os.path.join('/tmp', 'n.md'), '/tmp/a.md')",
                     "os.replace('/tmp/n.js', '$VAULT_PATH/Notes/app.js')",
                     "os.replace(tmp, os.path.join('$VAULT_PATH/Notes', 'app.js'))",
                     "os.replace(tmp, Path('$VAULT_PATH/Notes') / 'app.js')"):
            self.bash_passed('python3 -c "import os; %s"' % call, cwd=self.vault)

    def test_tracked_variables_directories_and_subshells(self):
        self.bash_denied('V="%s"; f="$V/Notes/a.md"; echo hi > "$f"' % self.vault)
        self.bash_denied('cp a.md b.md "$VAULT_PATH/Notes/"', 'cp')
        self.bash_denied('(cd "$VAULT_PATH/Notes" && echo x > a.md)')
        self.bash_denied('cd "$VAULT_PATH" && echo x > Notes/a.md')
        self.bash_denied("bash -c 'echo x >> \"$VAULT_PATH/Notes/a.md\"'")

    def test_subshell_cd_and_assignments_stay_in_the_subshell(self):
        self.bash_denied('cd "$VAULT_PATH"; here=$(cd /tmp && pwd); echo x > a.md')
        self.bash_passed('cd /tmp; here=$(cd "$VAULT_PATH" && pwd); echo x > out.md')
        self.bash_passed('cd /tmp; x=`cd "$VAULT_PATH"`; echo x > out.md')
        self.bash_passed("cd /tmp; bash -c 'cd \"$VAULT_PATH\"'; echo x > out.md")
        self.bash_denied("cd \"$VAULT_PATH\"; bash -c 'cd /tmp'; echo x > a.md")
        self.bash_passed('(D="$VAULT_PATH/Notes"); echo x > "$D/a.md"', cwd=self.outside)
        self.bash_passed('cat <(cd "$VAULT_PATH" && ls) > out.md', cwd=self.outside)

    def test_combined_shell_flags_holding_c_are_read(self):
        self.bash_denied("bash -lc 'echo x >> \"$VAULT_PATH/Notes/a.md\"'")
        self.bash_denied("sh -ec 'echo x >> \"$VAULT_PATH/Notes/a.md\"'")
        self.bash_denied("bash -o pipefail -c 'echo x >> \"$VAULT_PATH/Notes/a.md\"'")
        self.bash_passed("bash -l script.sh 'echo x >> \"$VAULT_PATH/Notes/a.md\"'")

    def test_option_clusters_ending_in_a_value_taking_letter(self):
        # bash and dash give each o in a cluster the next word and read on; zsh reads -o as
        # getopt does, so -opipefail carries its own value there.
        rm = 'rm "$VAULT_PATH/Notes/a.md"'
        self.bash_denied("bash -euo pipefail -c '%s'" % rm, 'rm')
        self.bash_denied("bash -oc pipefail '%s'" % rm, 'rm')
        self.bash_denied("bash +eo posix -c '%s'" % rm, 'rm')
        self.bash_denied("dash -euo noglob -c '%s'" % rm, 'rm')
        self.bash_denied("zsh -eopipefail -c '%s'" % rm, 'rm')
        self.bash_passed("bash -euo pipefail script.sh '%s'" % rm)
        # Wrappers the guard looks through.
        self.bash_denied('sudo -nu root ' + rm, 'rm')
        self.bash_denied('sudo -nuroot ' + rm, 'rm')
        self.bash_denied('sudo --user root ' + rm, 'rm')
        self.bash_denied('env -iu HOME ' + rm, 'rm')
        self.bash_denied('timeout -vk 5 10 ' + rm, 'rm')
        self.bash_denied('ls | xargs -tI {} ' + rm, 'rm')
        # Options of the command itself.
        self.bash_denied('cp -vt "$VAULT_PATH/Notes" /tmp/a.md', 'cp')
        self.bash_denied('cp -t"$VAULT_PATH/Notes" /tmp/a.md', 'cp')
        self.bash_passed('cp -vt /tmp/out "$VAULT_PATH/Notes/a.md"')
        self.bash_denied('python3 -Ic "from pathlib import Path; '
                         'Path(\'$VAULT_PATH/Notes/a.md\').write_text(\'x\')"', 'python code')

    def test_substitutions_the_closing_paren_search_used_to_miss(self):
        # A ) in a comment, a case pattern or $'...' does not close $(...).
        rm = 'rm "$VAULT_PATH/Notes/a.md"'
        self.bash_denied('echo "$( # )\n%s\n)"' % rm, 'rm')
        self.bash_denied('echo "$( # don\'t\n%s\n)"' % rm, 'rm')
        self.bash_denied('echo "$(case x in x) %s;; esac)"' % rm, 'rm')
        self.bash_denied('echo "$(case x in (x) echo;; y|z) %s;; esac)"' % rm, 'rm')
        self.bash_denied('echo "$(printf $\'\\\')\'; %s)"' % rm, 'rm')
        self.bash_passed('echo "$( # %s\n)"' % rm)
        self.bash_passed('echo "$(case x in a) echo case;; esac)" > /tmp/out.md')

    def test_commands_after_an_arithmetic_shift_are_still_read(self):
        write = 'echo x > "$VAULT_PATH/Notes/a.md"'
        self.bash_denied('(( x = 1 << 2 ))\n' + write)
        self.bash_denied('(( x = 1 <<\n2 ))\n' + write)
        self.bash_denied('if ((x<<=2)) then\n%s\nfi' % write)
        self.bash_denied('for ((i=1; i<9; i=i<<1)) do %s\ndone' % write)
        self.bash_denied('echo "$( ((x = 1 << 2))\n%s )"' % write)
        self.bash_denied('(( x = $(%s; echo 1) << 2 ))' % write)
        self.bash_denied('((cd /tmp; true); %s)' % write)
        self.bash_denied("((cat <<'EOF'\ntext\nEOF\n); %s)" % write)
        self.bash_passed("cat <<'EOF'\n(( x = 1 << 2 ))\n%s\nEOF" % write)

    def test_substitutions_inside_parameter_and_arithmetic_expansions(self):
        rm = 'rm "$VAULT_PATH/Notes/a.md"'
        self.bash_denied('echo ${x:-$(%s)}' % rm, 'rm')
        self.bash_denied('echo "${x:-"$(%s)"}"' % rm, 'rm')
        self.bash_denied('echo ${x:-"}"}; ' + rm, 'rm')
        self.bash_denied('echo ${x:-${y:-`%s`}}' % rm, 'rm')
        # $(( is arithmetic only when its inner ( closes with )); otherwise it opens a subshell.
        self.bash_denied('echo $((%s); true)' % rm, 'rm')
        self.bash_denied('echo $(( $(%s) ))' % rm, 'rm')
        self.bash_denied('echo "$(( $(%s) + 1 ))"' % rm, 'rm')
        self.bash_passed("echo ${x:-'}'} > /tmp/out.md")
        self.bash_passed('echo $(( (1) + 2 )) > /tmp/out.md')

    def test_parameter_expansion_forms_resolve_the_variable(self):
        self.bash_denied('sed -i s/a/b/ "${VAULT_PATH:?VAULT_PATH not set}/01 Now/This Week.md"', 'sed -i')
        self.bash_denied('echo x >> "${VAULT_PATH:-/nowhere}/Notes/a.md"')
        self.bash_denied('echo x >> "${VAULT_PATH-/nowhere}/Notes/a.md"')
        self.bash_denied('EMPTY=; echo x > "${EMPTY:=$VAULT_PATH}/Notes/a.md"')
        self.bash_denied('W=1; echo x > "${W:+$VAULT_PATH}/Notes/a.md"')
        self.bash_passed('echo x > "${UNSET_THING:-$VAULT_PATH}/Notes/a.md"')
        self.bash_passed('W=; echo x > "${W:+$VAULT_PATH}/Notes/a.md"')

    # Bash: passed -----------------------------------------------------------------------

    def test_locked_writers_pass(self):
        edit = '"%s"' % (SCRIPTS / 'locked-edit.sh')
        self.bash_passed(edit + " \"$VAULT_PATH/Notes/a.md\" --append <<'EOF'\nline\nEOF")
        self.bash_passed("printf '%s\\n%s\\n%s' old ========OPENCAIRN-LOCKED-EDIT-SEP======== new | "
                         + edit + ' "$VAULT_PATH/Notes/a.md" --replace')
        self.bash_passed(edit + ' "$VAULT_PATH/Notes/a.bin" --replace-whole abc123 < /tmp/staged.bin')
        self.bash_passed('"%s" "$VAULT_PATH" /tmp/scan.pdf "$VAULT_PATH/Notes/scan.pdf" --move'
                         % (SCRIPTS / 'locked-ingress.sh'))
        self.bash_passed("write-session.sh \"$VAULT_PATH\" <<'EOF'\nsummary\nEOF")
        self.bash_passed('python3 "%s" --record x' % (SCRIPTS / 'provenance-write.py'))

    def test_mentions_reads_and_outside_writes_pass(self):
        self.bash_passed('echo "moved $VAULT_PATH/Notes/a.md -> $VAULT_PATH/Notes/b.md"')
        self.bash_passed('rg -n "a > b" "$VAULT_PATH/Notes" | head')
        self.bash_passed('cp "$VAULT_PATH/Notes/a.md" /tmp/a.md')
        self.bash_passed('cat "$VAULT_PATH/Notes/a.md" > /tmp/out.txt 2>&1')
        self.bash_passed('sed -n 1,5p "$VAULT_PATH/Notes/a.md" >/dev/null')
        self.bash_passed('sed -i s/a/b/ notes.txt', cwd=self.outside)
        self.bash_passed('echo x > "%s/a.md"' % (self.base / 'My Vault-backup'))
        self.bash_passed('python3 -c "print(open(\'$VAULT_PATH/Notes/a.md\').read())"')
        self.bash_passed("python3 - <<'EOF'\ns = open('%s/Notes/a.md').read()\n"
                         "open('/tmp/copy.md', 'w').write(s)\nEOF" % self.vault)
        self.bash_passed("python3 - <<'EOF'\nt = '\\n'.join(lines)\nt = t.replace('a', 'b')\nEOF",
                         cwd=self.vault)

    def test_non_note_files_in_the_vault_pass(self):
        site = self.vault / 'Projects/site'
        site.mkdir(parents=True)
        (site / 'app.js').write_text('x')
        self.bash_warned('cp /tmp/scan.pdf "$VAULT_PATH/Notes/"')
        self.bash_passed('rsync -a build/ "$VAULT_PATH/Projects/site/public/"')
        self.bash_passed('cd "$VAULT_PATH/Projects/site" && npm run build > build.log 2>&1')
        self.bash_passed('sed -i s/a/b/ "$VAULT_PATH/Projects/site/app.js"')
        self.bash_passed("python3 - <<'EOF'\nopen('%s/Projects/site/index.html', 'w').write('x')\nEOF"
                         % self.vault)
        self.bash_passed('rm -r "$VAULT_PATH/Projects/site"')

    def test_git_and_its_internals_pass(self):
        self.bash_passed('git -C "$VAULT_PATH" add -- Notes/a.md && git -C "$VAULT_PATH" commit -m x')
        self.bash_passed('echo "*.tmp" >> "$VAULT_PATH/.git/info/exclude"')

    def test_lock_files_and_unknowable_paths_pass(self):
        self.bash_passed('rm -f "$VAULT_PATH/Notes/.a.md.lock"')
        self.bash_passed('cp a.md "$DEST/a.md"')
        self.bash_passed("echo 'unterminated > \"$VAULT_PATH/a.md\"")


if __name__ == '__main__':
    unittest.main()
