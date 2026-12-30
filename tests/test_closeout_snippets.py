"""Run the closeout prompt's actual shell recipes on isolated inputs."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).parents[1]
CLOSEOUTS = (ROOT / '.claude/commands/_closeout.md', ROOT / 'codex/skills/_closeout.md')
PARKS = (ROOT / '.claude/commands/park.md', ROOT / 'codex/skills/park/SKILL.md')
GOODNIGHTS = (ROOT / '.claude/commands/goodnight.md', ROOT / 'codex/skills/goodnight/SKILL.md')
PARK_REVIEW = ROOT / 'codex/skills/park/scripts/park-review.py'
# Formats whose header guarantees binary content; the live search skips them by extension.
MEDIA_EXTENSIONS = (
    'png jpg jpeg webp gif heic heif bmp ico tif tiff avif psd xcf '  # images
    'arw cr2 cr3 nef dng raf orf rw2 '                                # camera raws
    'mp4 mov mkv webm avi m4v mp3 m4a wav ogg flac opus aac '         # video, audio
    'woff woff2 ttf otf eot zip gz tgz bz2 xz 7z rar zst tar '        # fonts, archives
    'docx xlsx pptx odt ods odg ots').split()                         # zip-based office files
# Extensions that can hold searchable text and must stay in the walk.
SEARCHED_EXTENSIONS = ('pdf', 'doc', 'raw', 'json', 'md', 'txt', 'unknownext')


def recipe(path: Path, marker: str) -> str:
    text = path.read_text(encoding='utf-8')
    match = re.search(r'<!-- BEGIN ' + marker + r' -->\s*```bash\n(.*?)\n```\s*<!-- END ' + marker + r' -->', text, re.S)
    if match is None:
        raise AssertionError(f'{path}: missing executable {marker} recipe')
    return match.group(1)


def run_bash(script: str, root: Path, **values: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.pop('VAULT', None)  # Recipes must bind the resolved vault within their own call.
    # Session-scoped state stays inside the fixture, never the real config directory.
    env['CLAUDE_CONFIG_DIR'] = str(root/'config'); env['OPENCAIRN_SESSION_ID'] = 'snippet-fixture'
    env.update(values)
    lib = root/'vault/.claude/scripts/lib-session.sh'
    if 'lib-session.sh' in script and not lib.exists():
        lib.parent.mkdir(parents=True, exist_ok=True)
        lib.write_bytes((ROOT/'.claude/scripts/lib-session.sh').read_bytes())
    if 'park-mask-hits.py' in script:
        mask = root/'vault/.claude/scripts/park-mask-hits.py'
        mask.parent.mkdir(parents=True, exist_ok=True)
        mask.write_bytes((ROOT/'.claude/scripts/park-mask-hits.py').read_bytes())
    env['TMPDIR'] = str(root)
    return subprocess.run(['bash', '-c', script.replace('{VAULT}', str(root/'vault'))], cwd=root, env=env, text=True, capture_output=True, timeout=20)


SECTION_REFERENCE = re.compile(
    r'((?:\*\*[^*]+\*\*(?:,\s*|\s+and\s+)?)+)\s+in the \[shared close-out protocol\]'
    r"|shared protocol(?:’|')s ((?:\*\*[^*]+\*\*(?:,\s*|\s+and\s+)?)+)")


class CloseoutSnippetTests(unittest.TestCase):
    def test_caller_section_references_resolve_in_sibling_closeout(self):
        for caller in (*PARKS, *GOODNIGHTS):
            closeout = CLOSEOUTS[0] if caller.parent.name == 'commands' else CLOSEOUTS[1]
            with self.subTest(caller=caller):
                headings = set(re.findall(r'^#{2,3} (.+?)\s*$', closeout.read_text(encoding='utf-8'), re.M))
                cited = set()
                for match in SECTION_REFERENCE.finditer(caller.read_text(encoding='utf-8')):
                    cited.update(re.findall(r'\*\*([^*]+)\*\*', match.group(1) or match.group(2)))
                self.assertIn('Inventory', cited, 'reference pattern must still match the caller prose')
                self.assertEqual(sorted(cited - headings), [])

    def test_codex_goodnight_propagation_is_one_structured_capture(self):
        step = re.search(r'^\*\*Prepare and verify:\*\*.*$', GOODNIGHTS[1].read_text(encoding='utf-8'), re.M).group(0)
        self.assertIn("shared protocol's **Propagation receipts**", step)
        self.assertNotIn('capture --kind propagation', step, 'a second prose capture would supersede the receipts')
        labels = re.findall(r'--label "([^"]+)"', step)
        propagation_label = next(label for label in labels if 'propagation' in label.lower())
        acceptance_args = shlex.split(re.search(r'`(--kind [^`]*goodnight caller contract[^`]*)`', step).group(1))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); vault = root/'vault'; vault.mkdir()
            env = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(root), 'VAULT_PATH': str(vault),
                   'CLAUDE_CONFIG_DIR': str(root/'config'), 'OPENCAIRN_SESSION_ID': 'goodnight-fixture'}

            def review(*args, body=None):
                result = subprocess.run([sys.executable, str(PARK_REVIEW), *map(str, args)], env=env,
                                        input=body, text=True, capture_output=True, timeout=60)
                return result

            def ok(*args, body=None):
                result = review(*args, body=body)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result

            ok('begin-run')
            note, log = vault/'note.md', vault/'log.md'
            note.write_text('Fixture subject retained.\n')
            log.write_text('## Session 1 - Goodnight: Fixture\n\n### Summary\nClosed the day.\n\n'
                           '### Files Created\nNone\n\n'
                           f'### Files Updated\n- `{note}` - routed task\n- `{log}` - record\n\n'
                           '### Pickup Context\n**For next session:** None.\n**Project:** None\n')
            for path in (note, log):
                ok('classify', '--vault', vault, '--path', path, '--semantic', '--reason', 'fixture close-out')
            # The order the Codex Goodnight step prescribes: search, receipts, acceptance checks, verify, build.
            argv = ['rg', '--hidden', '--no-ignore', '-n', '-F', '-i', '--', 'Fixture subject', '.']
            searched = subprocess.run(argv, cwd=vault, capture_output=True, timeout=20)
            self.assertEqual(searched.returncode, 0, searched.stderr)
            out, err = root/'search.out', root/'search.err'
            out.write_bytes(searched.stdout); err.write_bytes(searched.stderr)
            ok('capture', '--kind', 'enumeration', '--label', 'Final needles',
               body=json.dumps({'needles': [{'needle': 'Fixture subject', 'match_mode': 'phrase'}]}))
            ok('capture', '--kind', 'propagation', '--label', propagation_label, body=json.dumps({
                'report': 'Fixture subject: one live hit, current.', 'searches': [{
                    'needle': 'Fixture subject', 'match_mode': 'phrase', 'exit_status': searched.returncode,
                    'command': shlex.join(argv), 'cwd': str(vault),
                    'stdout_file': str(out), 'stderr_file': str(err)}]}))
            ok('capture', *acceptance_args, body='Carry unfinished tasks intact.\n')
            ok('run-verifier', '--', sys.executable, '-c', "print('RESULT: PASS')")
            build = ('build', '--vault', vault, '--session-log', log, '--number', '1', '--check-dependencies')
            self.assertIn('Reviewer brief:', ok(*build).stdout)
            # Control: the superseded prose capture becomes the latest receipt and fails the coverage gate.
            ok('capture', '--kind', 'propagation', '--label', propagation_label, body='Prose-only result.\n')
            stale = review(*build)
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn('no structured executed-search set', stale.stderr)

    def test_claude_saved_report_is_the_lookup_candidate_its_prose_names(self):
        source = CLOSEOUTS[0]
        text = source.read_text(encoding='utf-8')
        lookup = text.split('### Completion lookup', 1)[1]
        self.assertIn("this harness's current record, not a legacy one", lookup)
        self.assertNotIn('lists legacy saved reports', lookup)
        self.assertNotIn('known accepted log/N in these same stores returns `ACCEPTED`', lookup)
        saving = re.search(r'^After the final clean report.*$', text, re.M).group(0)
        header = re.findall(r'`([A-Z][A-Za-z0-9 -]+: <[^>]+>|Close-out accepted: clean)`', saving)
        self.assertEqual(len(header), 5, header)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); config = root/'config'; log = root/'day.md'
            log.write_text('## Session 1 - Fixture\n')
            brief = config/'.session-state/fixture.closeout/day-1-brief.md'
            brief.parent.mkdir(parents=True); brief.write_text('Reviewed brief\n')
            values = {'Session log': str(log), 'Session number': '1', 'Brief path': str(brief),
                      'Brief SHA-256': hashlib.sha256(brief.read_bytes()).hexdigest()}
            lines = [line if '<' not in line else line.split(':', 1)[0] + ': ' + values[line.split(':', 1)[0]]
                     for line in header]
            report = brief.with_name('day-1-report.md')
            report.write_text('\n'.join(lines) + '\nRESULT: PASS\nTerminal state: clean\n')
            env = dict(CLAUDE_CONFIG_DIR=str(config), SESSION_LOG=str(log))
            found = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env, N='1')
            self.assertEqual(found.returncode, 0, found.stderr)
            self.assertEqual(found.stdout.splitlines(), ['NO_ACCEPTED_RECEIPT', f'LEGACY_CANDIDATE\t{report}'])
            wrong = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env, N='2')
            self.assertEqual(wrong.stdout.splitlines(), ['NO_ACCEPTED_RECEIPT'])

    def test_session_extraction_stops_at_concurrent_entry_and_keeps_complete_paths(self):
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                log = root / 'day.md'
                # Terminal entry intentionally has no final newline. N=1 must not match N=10.
                log.write_text('## Session 1 - Assigned\n### Summary\nOwn work\n'
                               '### Files Created\n- `04 Areas/Context - fixture.md` - purpose\n'
                               '### Files Updated\n- `/tmp/tool` (remote) - remote fixture\n'
                               '### Files Deleted\n- `04 Areas/Old - fixture.md` (deleted) - removal\n'
                               '### Pickup Context\n**Project:** None\n'
                               '## Session 10 - Concurrent\n### Summary\nForeign work\n'
                               '### Files Updated\n- `04 Areas/Foreign.md` - foreign', encoding='utf-8')
                suffix = '\nprintf "BLOCK=%s\\nPATHS=%s\\n" "$SESSION_BLOCK" "$SESSION_PATHS"'
                result = run_bash(recipe(source, 'SESSION EXTRACT') + suffix, root, SESSION_LOG=str(log), N='1')
                self.assertEqual(result.returncode, 0, result.stderr)
                fields = dict(line.split('=', 1) for line in result.stdout.splitlines() if not line.startswith('SESSION_'))
                self.assertNotIn('Foreign work', Path(fields['BLOCK']).read_text())
                self.assertEqual(Path(fields['PATHS']).read_text().splitlines(),
                                 ['04 Areas/Context - fixture.md', '/tmp/tool', '04 Areas/Old - fixture.md'])
                last = run_bash(recipe(source, 'SESSION EXTRACT') + suffix, root, SESSION_LOG=str(log), N='10')
                self.assertEqual(last.returncode, 0, last.stderr)
                final = dict(line.split('=', 1) for line in last.stdout.splitlines() if not line.startswith('SESSION_'))
                self.assertIn('Foreign work', Path(final['BLOCK']).read_text())
                self.assertNotIn('Own work', Path(final['BLOCK']).read_text())

    def test_fenced_headings_and_rows_are_literal_in_extraction_and_verification(self):
        for source in CLOSEOUTS:
            for fence, newline in [('```', '\n'), ('~~~~', '\r\n')]:
                with self.subTest(source=source, fence=fence), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    vault = root/'vault'
                    vault.mkdir()
                    log = vault/'day.md'
                    (vault/'real.md').write_text('edited\n')
                    first = ('## Session 1 - Assigned\n### Summary\nQuoted\n'
                             f'  {fence}markdown\n```text\n## Session 8 - example\n'
                             '### Files Updated\n- `decoy.md` - example\n## Session 1 - example\n'
                             f'   {fence}{fence[0]}\t\nStill here.\n'
                             '### Files Created\nNone\n### Files Updated\n'
                             '~~~~\n~~~\n- `hidden.md` - sample\n### Pickup Context\n~~~~\n'
                             '- `real.md` - edit\n### Pickup Context\n**Project:** None\n')
                    second = '## Session 2 - Later\n### Files Updated\n- `other.md` - other'
                    script = recipe(source, 'SESSION EXTRACT')
                    for name in ('real.md', 'revised.md'):
                        entry = first.replace('real.md', name).replace('\n', newline).encode()
                        log.write_bytes(entry + second.replace('\n', newline).encode())
                        result = run_bash(script, root, SESSION_LOG=str(log), N='1')
                        self.assertEqual(result.returncode, 0, result.stderr)
                        out = dict(line.split('=', 1) for line in result.stdout.splitlines())
                        self.assertEqual(Path(out['SESSION_BLOCK']).read_bytes(), entry)
                        self.assertEqual(Path(out['SESSION_PATHS']).read_text(), name + '\n')
                        if name == 'real.md':
                            verify = subprocess.run([str(ROOT/'.claude/scripts/park-verify.sh'),
                                                     str(vault), str(log), '1', '--touched', name],
                                                    text=True, capture_output=True, timeout=60)
                            self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
                            self.assertIn('RESULT: PASS', verify.stdout)
                    absent = run_bash(script, root, SESSION_LOG=str(log), N='8')
                    self.assertNotEqual(absent.returncode, 0)
                    self.assertIn('absent or duplicated', absent.stderr)

    def test_broken_fence_rerun_clears_both_outputs(self):
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                log = root/'day.md'
                script = recipe(source, 'SESSION EXTRACT')
                good = '## Session 1 - A\n### Files Updated\n- `real.md` - edit\n'
                for broken in ('````markdown\n```', '~~~\n```', '```md`\n```', '~~~\n~~~ trailing'):
                    log.write_text(good)
                    result = run_bash(script, root, SESSION_LOG=str(log), N='1')
                    self.assertEqual(result.returncode, 0, result.stderr)
                    outputs = dict(line.split('=', 1) for line in result.stdout.splitlines())
                    self.assertEqual(sorted(outputs), ['SESSION_BLOCK', 'SESSION_PATHS'])
                    self.assertTrue(all(Path(path).is_file() for path in outputs.values()))
                    log.write_text(good + broken + '\n## Session 2 - Later\n')
                    failed = run_bash(script, root, SESSION_LOG=str(log), N='1')
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertIn('fence', failed.stderr)
                    for path in outputs.values():
                        self.assertFalse(Path(path).exists())

    def test_session_extraction_skips_none_placeholder_rows(self):
        suffix = '\nprintf "PATHS=%s\\n" "$SESSION_PATHS"'
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); vault = root/'vault'; vault.mkdir(); log = vault/'day.md'
                (vault/'a.md').write_text('edited\n')
                # Placeholder forms the verifier or backfill writer reads as an empty list.
                log.write_text('## Session 1 - Fixture\n### Summary\nx\n### Files Created\n- None\n'
                               '### Files Updated\n- `a.md` - edit\n- none\n- None.\n'
                               '- None (nothing else)\n### Files Deleted\n- None - nothing removed\n'
                               '### Pickup Context\n**Project:** None\n', encoding='utf-8')
                result = run_bash(recipe(source, 'SESSION EXTRACT') + suffix, root, SESSION_LOG=str(log), N='1')
                self.assertEqual(result.returncode, 0, result.stderr)
                paths = [l.split('=', 1)[1] for l in result.stdout.splitlines() if l.startswith('PATHS=')]
                self.assertEqual(Path(paths[0]).read_text().splitlines(), ['a.md'])
                # Negative controls: real paths that merely begin with the word stay rows.
                log.write_text('## Session 1 - Fixture\n### Files Created\n- None (draft).md - real\n'
                               '- Nonesuch.md - real\n- `None` - explicit backticked path\n', encoding='utf-8')
                kept = run_bash(recipe(source, 'SESSION EXTRACT') + suffix, root, SESSION_LOG=str(log), N='1')
                self.assertEqual(kept.returncode, 0, kept.stderr)
                paths = [l.split('=', 1)[1] for l in kept.stdout.splitlines() if l.startswith('PATHS=')]
                self.assertEqual(Path(paths[0]).read_text().splitlines(),
                                 ['None (draft).md', 'Nonesuch.md', 'None'])

    def test_extracted_touched_list_passes_verifier_with_none_files_section(self):
        # End to end with the real verifier: `- None` must not become `--touched None`.
        suffix = '\nprintf "PATHS=%s\\n" "$SESSION_PATHS"'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); vault = root/'vault'; vault.mkdir(); log = vault/'day.md'
            (vault/'a.md').write_text('edited\n')
            log.write_text('## Session 1 - Fixture\n### Summary\nx\n### Key Insights\nx\n'
                           '### Files Created\n- None\n### Files Updated\n- `a.md` - edit\n'
                           '### Pickup Context\n**Project:** None\n', encoding='utf-8')
            for source in CLOSEOUTS:
                with self.subTest(source=source):
                    result = run_bash(recipe(source, 'SESSION EXTRACT') + suffix, root, SESSION_LOG=str(log), N='1')
                    self.assertEqual(result.returncode, 0, result.stderr)
                    paths = next(l[6:] for l in result.stdout.splitlines() if l.startswith('PATHS='))
                    args = [arg for p in Path(paths).read_text().splitlines() for arg in ('--touched', p)]
                    self.assertEqual(args, ['--touched', 'a.md'])
                    verify = subprocess.run([str(ROOT/'.claude/scripts/park-verify.sh'), str(vault), str(log), '1', *args],
                                            env=dict(os.environ, HOME=str(root)), stdin=subprocess.DEVNULL,
                                            text=True, capture_output=True, timeout=60)
                    self.assertNotIn('FAIL', verify.stdout)
                    self.assertIn('RESULT: PASS', verify.stdout)

    def test_session_extraction_outputs_survive_separate_shell_calls(self):
        # Each Bash/Codex tool call is a fresh shell: producer and consumers run in separate bash -c.
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); vault = root/'vault'; scripts = vault/'.claude/scripts'; scripts.mkdir(parents=True)
                (scripts/'lib-session.sh').write_bytes((ROOT/'.claude/scripts/lib-session.sh').read_bytes())
                stub = scripts/'park-verify.sh'
                stub.write_text('#!/usr/bin/env bash\necho STUB_RAN\nprintf "ARG=%s\\n" "$@"\n'); stub.chmod(0o755)
                wrapper = root/'park-review.py'
                wrapper.write_text('import subprocess, sys\nsys.exit(subprocess.call(sys.argv[sys.argv.index("--")+1:]))\n')
                log = vault/'day.md'
                log.write_text('## Session 1 - Fixture\n### Summary\nAll three items closed.\n'
                               '### Files Created\n- None\n### Files Updated\n- `a.md` - edit\n- `b - c.md` - edit\n'
                               '### Pickup Context\n**Project:** None\n', encoding='utf-8')
                env = dict(CLAUDE_CONFIG_DIR=str(root/'config'), OPENCAIRN_SESSION_ID='split-fixture')
                produced = run_bash(recipe(source, 'SESSION EXTRACT'), root, **env, SESSION_LOG=str(log), N='1')
                self.assertEqual(produced.returncode, 0, produced.stderr)
                printed = dict(l.split('=', 1) for l in produced.stdout.splitlines() if l.startswith('SESSION_'))
                self.assertEqual(sorted(printed), ['SESSION_BLOCK', 'SESSION_PATHS'], produced.stdout)
                state = root/'config/.session-state/split-fixture.closeout'
                for path in printed.values():
                    self.assertTrue(Path(path).is_file())
                    self.assertTrue(Path(path).is_relative_to(state), path)
                # Deterministic: a rerun after a fix rewrites the same files.
                again = run_bash(recipe(source, 'SESSION EXTRACT'), root, **env, SESSION_LOG=str(log), N='1')
                self.assertEqual(dict(l.split('=', 1) for l in again.stdout.splitlines() if l.startswith('SESSION_')), printed)
                # Verifier consumer in its own call, with no variable inherited from the producer.
                template = recipe(source, 'VERIFY')
                placeholder = '"<SESSION_PATHS path printed by Assigned-session extraction>"'
                self.assertIn(placeholder, template)
                consumer = re.sub(r'^\s*--ident .*$', lambda _: '  --ident "fixture" \\', template, flags=re.M)
                consumer = consumer.replace('"<session log>" N', f'"{log}" 1')
                fresh = dict(CLAUDE_CONFIG_DIR=str(root/'config'), PARK_REVIEW=str(wrapper))
                verified = run_bash(consumer.replace(placeholder, shlex.quote(printed['SESSION_PATHS'])), root, **fresh)
                self.assertEqual(verified.returncode, 0, verified.stderr)
                args = [l[4:] for l in verified.stdout.splitlines() if l.startswith('ARG=')]
                self.assertEqual(args[-4:], ['--touched', 'a.md', '--touched', 'b - c.md'])
                # Control: a missing path list stops before the verifier runs with no --touched.
                missing = run_bash(consumer.replace(placeholder, shlex.quote(str(root/'absent.txt'))), root, **fresh)
                self.assertNotEqual(missing.returncode, 0)
                self.assertNotIn('STUB_RAN', missing.stdout)
                # Final evidence check consumer: the durability scan reads the retained block in its own call.
                scanned = run_bash(recipe(source, 'DURABILITY SCAN'), root, SCAN_INPUT=printed['SESSION_BLOCK'])
                self.assertEqual(scanned.returncode, 0, scanned.stderr)
                self.assertIn('All three items closed', scanned.stdout)
                self.assertNotIn('Concurrent', Path(printed['SESSION_BLOCK']).read_text())

    def test_session_extraction_refuses_absent_duplicate_and_malformed_rows(self):
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); log = root/'day.md'
                for body, number in [('## Session 10 - Other\n', '1'),
                                     ('## Session 1 - A\n## Session 1 - B\n', '1'),
                                     ('## Session 1 - A\n### Files Updated\n- `unterminated - bad\n', '1')]:
                    log.write_text(body)
                    result = run_bash(recipe(source, 'SESSION EXTRACT') + '\necho MUST_NOT_RUN', root,
                                      SESSION_LOG=str(log), N=number)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn('MUST_NOT_RUN', result.stdout)
                    self.assertIn('ERROR:', result.stderr)

    def test_failed_session_extraction_rerun_leaves_no_output(self):
        # A malformed row fails after the block file is written; neither output may survive the failure.
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); log = root/'day.md'
                log.write_text('## Session 1 - A\n### Files Updated\n- `a.md` - edit\n')
                produced = run_bash(recipe(source, 'SESSION EXTRACT'), root, SESSION_LOG=str(log), N='1')
                self.assertEqual(produced.returncode, 0, produced.stderr)
                printed = dict(l.split('=', 1) for l in produced.stdout.splitlines() if l.startswith('SESSION_'))
                self.assertEqual(sorted(printed), ['SESSION_BLOCK', 'SESSION_PATHS'])
                for path in printed.values():
                    self.assertTrue(Path(path).is_file(), path)  # control: the instrument sees produced outputs
                log.write_text('## Session 1 - A\n### Files Updated\n- `unterminated - bad\n')
                failed = run_bash(recipe(source, 'SESSION EXTRACT'), root, SESSION_LOG=str(log), N='1')
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn('malformed backticked Files row', failed.stderr)
                for path in printed.values():
                    self.assertFalse(Path(path).exists(), path)

    def test_live_search_reaches_ignored_hidden_text_without_short_substring_flood(self):
        for source in PARKS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); vault = root/'vault'; vault.mkdir()
                (vault/'.gitignore').write_text('*\n!*.md\n!*/\n')
                for name, text in [('04 Areas/driver.py', 'UPS group\n'),
                                   ('04 Areas/.hidden/config.toml', 'UPS\n'),
                                   ('04 Areas/noise.txt', 'BACKUPS\n'),
                                   ('06 Archive/frozen.md', 'UPS\n'),
                                   ('04 Areas/photo.xmp', 'UPS\n')]:
                    path = vault/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text)
                out, err = root/'raw.out', root/'raw.err'
                result = run_bash(recipe(source, 'LIVE SEARCH'), root, NEEDLE='UPS',
                                  MATCH_MODE='word', RAW_OUT=str(out), RAW_ERR=str(err))
                self.assertEqual(result.returncode, 0, result.stderr)
                hits = out.read_text().splitlines()
                self.assertEqual(len(hits), 2)
                self.assertTrue(any('.hidden/config.toml' in line for line in hits))
                self.assertTrue(any('driver.py' in line for line in hits))
                self.assertNotIn('BACKUPS', out.read_text())
                self.assertIn('exit_status: 0', result.stdout)
                # H in the seat's report is this printed count of the raw stdout, not a hand count.
                self.assertIn(f'records: {len(hits)}\n', result.stdout)
                # A reused receipt path is an error, not silent truncation/overwrite.
                reused = run_bash(recipe(source, 'LIVE SEARCH'), root, NEEDLE='UPS',
                                  MATCH_MODE='word', RAW_OUT=str(out), RAW_ERR=str(err))
                self.assertEqual(reused.returncode, 2)
                self.assertEqual(len(out.read_text().splitlines()), 2)
                miss = run_bash(recipe(source, 'LIVE SEARCH'), root, NEEDLE='absent-subject',
                                MATCH_MODE='fixed', RAW_OUT=str(root/'miss.out'), RAW_ERR=str(root/'miss.err'))
                self.assertEqual(miss.returncode, 0, miss.stderr)
                self.assertIn('exit_status: 1', miss.stdout)
                self.assertIn('records: 0\n', miss.stdout)
                self.assertEqual((root/'miss.out').read_bytes(), b'')
                # Dangling symlinks still occupy receipt names; neither the link nor its target is overwritten.
                for occupied in ('stdout', 'stderr'):
                    link = root/f'dangling-{occupied}'
                    target = root/f'absent-{occupied}'
                    link.symlink_to(target)
                    raw_out = link if occupied == 'stdout' else root/'fresh.out'
                    raw_err = link if occupied == 'stderr' else root/'fresh.err'
                    blocked = run_bash(recipe(source, 'LIVE SEARCH'), root, NEEDLE='UPS', MATCH_MODE='word',
                                       RAW_OUT=str(raw_out), RAW_ERR=str(raw_err))
                    self.assertEqual(blocked.returncode, 2)
                    self.assertIn('ERROR: receipt path already exists', blocked.stderr)
                    self.assertTrue(link.is_symlink())
                    self.assertFalse(target.exists())

    def test_receipts_never_open_in_search_tree(self):
        for source in PARKS:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                vault = root / 'vault'
                vault.mkdir()
                (root / 'alias').symlink_to(vault)
                for bad in ('relative', vault/'direct', root/'alias/out', root/'vault/../vault/out'):
                    for stream in ('RAW_OUT', 'RAW_ERR'):
                        paths = dict(RAW_OUT=root/'out', RAW_ERR=root/'err')
                        paths[stream] = bad
                        result = run_bash(recipe(source, 'LIVE SEARCH'), root,
                                          NEEDLE='needle', MATCH_MODE='fixed', **paths)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertEqual([p.name for p in vault.iterdir()], ['.claude'])  # the installed filter only
                        self.assertFalse((root/'out').exists())
                        self.assertFalse((root/'err').exists())

    def test_inline_closeout_scans_ignore_user_search_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / 'ripgreprc'
            config.write_text('--invert-match\n')
            env = {**os.environ, 'RIPGREP_CONFIG_PATH': str(config)}
            for source in CLOSEOUTS:
                scans = re.findall(r"`(rg [^`]+)`", source.read_text(encoding='utf-8'))
                for marker, hit in [('pending', 'Pending approval'), ('last updated', 'Last updated yesterday')]:
                    with self.subTest(source=source, scan=marker):
                        command, = [scan for scan in scans if marker in scan.lower()]
                        path = root / 'edited note.md'
                        path.write_text('Unrelated text\n' + hit + '\n')
                        argv = shlex.split(command)
                        if '<doc>' in argv:
                            argv[argv.index('<doc>')] = str(path)
                        else:
                            argv.append(str(path))
                        result = subprocess.run(argv, env=env, text=True, capture_output=True, timeout=5)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout.splitlines(), ['2:' + hit])

    def test_live_search_ignores_user_ripgrep_config(self):
        for source in PARKS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); vault = root/'vault'
                note = vault/'04 Areas/note.md'; note.parent.mkdir(parents=True)
                note.write_text('a long line naming the subject phrase in full\n')
                config = root/'ripgreprc'
                config.write_text('--max-columns=5\n--glob=!**/04 Areas/**\n')
                out, err = root/'raw.out', root/'raw.err'
                result = run_bash(recipe(source, 'LIVE SEARCH'), root, NEEDLE='subject phrase',
                                  MATCH_MODE='phrase', RAW_OUT=str(out), RAW_ERR=str(err),
                                  RIPGREP_CONFIG_PATH=str(config))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('exit_status: 0', result.stdout)
                self.assertEqual(out.read_text(),
                                 './04 Areas/note.md\x001:a long line naming the subject phrase in full\n')
                self.assertIn('records: 1\n', result.stdout)

    def test_live_search_excludes_media_by_extension_in_any_case(self):
        for source in PARKS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); vault = root/'vault'
                # Plain-text bytes under a media name: only the extension rule can exclude them.
                for name, text in [('04 Areas/note.md', 'subject phrase\n'),
                                   ('04 Areas/SCAN.PNG', 'subject phrase\nmedia-only marker\n'),
                                   ('04 Areas/report.pdf', 'subject phrase\n'),
                                   ('06 Archive/frozen.md', 'subject phrase\n')]:
                    path = vault/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text)
                for ext in MEDIA_EXTENSIONS:
                    (vault/f'04 Areas/lower.{ext}').write_text('extension probe\n')
                    (vault/f'04 Areas/UPPER.{ext.upper()}').write_text('extension probe\n')
                for ext in SEARCHED_EXTENSIONS:
                    (vault/f'04 Areas/kept.{ext}').write_text('extension probe\n')
                    (vault/f'04 Areas/ALSO.{ext.upper()}').write_text('extension probe\n')
                (vault/'04 Areas/png').write_text('extension probe\n')  # a name, not an extension
                # Control: without the block's exclusions the media-named file is ordinary searchable text.
                control = subprocess.run(['rg', '--no-config', '-c', '-F', '--', 'subject phrase', '04 Areas/SCAN.PNG'],
                                         cwd=vault, text=True, capture_output=True, timeout=20)
                self.assertEqual((control.returncode, control.stdout), (0, '1\n'))

                def search(needle, tag):
                    out = root/f'{tag}.out'
                    result = run_bash(recipe(source, 'LIVE SEARCH'), root, NEEDLE=needle, MATCH_MODE='phrase',
                                      RAW_OUT=str(out), RAW_ERR=str(root/f'{tag}.err'))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    return result.stdout, sorted(out.read_text().splitlines())

                printed, hits = search('subject phrase', 'text')
                self.assertEqual(hits, ['./04 Areas/note.md\x001:subject phrase', './04 Areas/report.pdf\x001:subject phrase'])
                self.assertIn('exit_status: 0', printed)
                printed, hits = search('media-only marker', 'media')
                self.assertEqual(hits, [])
                self.assertIn('exit_status: 1', printed)
                self.assertIn('records: 0\n', printed)
                printed, hits = search('extension probe', 'probe')
                kept = [f'kept.{ext}' for ext in SEARCHED_EXTENSIONS] + [f'ALSO.{ext.upper()}' for ext in SEARCHED_EXTENSIONS]
                self.assertEqual(hits, sorted(f'./04 Areas/{name}\x001:extension probe' for name in (*kept, 'png')))
                # Negative conclusions stay scoped: the boundary text names the extension rule.
                boundary = re.search(r'^\*\*Search boundary:\*\*.*$', source.read_text(encoding='utf-8'), re.M).group(0)
                self.assertIn('by extension in any letter case', boundary)
                self.assertIn('PDF and unlisted extensions stay included', boundary)

    def test_live_search_receipt_records_feed_the_verifier_final_search_check(self):
        # Claude lane only: the Codex lane checks final searches through its structured captures.
        source = PARKS[0]
        step8 = source.read_text(encoding='utf-8').split('### 8. Backfill + mechanical verification', 1)[1].split('\n### 9.', 1)[0]
        self.assertIn('`SEARCH_PHASE=final`', step8)
        self.assertIn('`--search-receipts <dir>`', step8)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); vault = root/'vault'; receipts = root/'receipts'; receipts.mkdir()
            for name, text in [('01 Now/This Week.md', '# This Week\n'), ('01 Now/Tickler.md', '# Tickler\n'),
                               ('04 Areas/note.md', 'the old value is still written here\n')]:
                path = vault/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text)
            log = root/'log.md'
            log.write_text('## Session 1 - Fixture\n### Summary\nDone.\n### Files Created\nNone\n### Files Updated\nNone\n'
                           '### Pickup Context\n**For next session:** None\n**Project:** None\n')

            def search(tag, needle, mode, **phase):
                result = run_bash(recipe(source, 'LIVE SEARCH'), root, NEEDLE=needle, MATCH_MODE=mode,
                                  RAW_OUT=str(receipts/f'{tag}.out'), RAW_ERR=str(receipts/f'{tag}.err'), **phase)
                self.assertEqual(result.returncode, 0, result.stderr)
                side = (receipts/f'{tag}.out.receipt').read_text()
                for stream, suffix in [('stdout', 'out'), ('stderr', 'err')]:
                    raw = (receipts/f'{tag}.{suffix}').read_bytes()
                    self.assertIn(f'{stream}_sha256: {hashlib.sha256(raw).hexdigest()}\n', side)
                self.assertRegex(side, r'\nscope_sha256: [0-9a-f]{64}\ncommand_sha256: [0-9a-f]{64}\n')
                return ''.join(line for line in side.splitlines(keepends=True)
                               if line.startswith(('phase:', 'match_mode:', 'exit_status:', 'needle:')))

            def verifier():
                result = subprocess.run([str(ROOT/'.claude/scripts/park-verify.sh'), str(vault), str(log), '1',
                                         '--search-receipts', str(receipts)], text=True, capture_output=True, timeout=60)
                return result.returncode, [line for line in result.stdout.splitlines() if ' searches: ' in line]

            self.assertEqual(search('hit-1', 'old value', 'phrase'),
                             'phase: initial\nmatch_mode: phrase\nexit_status: 0\nneedle: old value\n')
            self.assertEqual(search('miss-1', 'absent: name', 'word'),
                             'phase: initial\nmatch_mode: word\nexit_status: 1\nneedle: absent: name\n')
            self.assertEqual(verifier(), (1, [
                'FAIL searches: no final receipt with exit status 0 or 1 for needle "absent: name" [word]',
                'FAIL searches: no final receipt with exit status 0 or 1 for needle "old value" [phrase]']))
            self.assertEqual(search('hit-2', 'old value', 'phrase', SEARCH_PHASE='final'),
                             'phase: final\nmatch_mode: phrase\nexit_status: 0\nneedle: old value\n')
            self.assertEqual(verifier(), (1, [
                'FAIL searches: no final receipt with exit status 0 or 1 for needle "absent: name" [word]']))
            search('miss-2', 'absent: name', 'word', SEARCH_PHASE='final')
            self.assertEqual(verifier(), (0, ['PASS searches: 2 searched needle(s) each have a final receipt']))

    def test_new_entity_searches_take_the_live_search_media_exclusion(self):
        # The inline new-entity commands name the block's media glob instead of repeating it.
        for source in PARKS:
            text = source.read_text(encoding='utf-8')
            self.assertIn("each new-entity search adds the LIVE SEARCH block's media `--iglob`", text)
            globs = re.findall(r"--iglob ('[^']+')", recipe(source, 'LIVE SEARCH'))
            self.assertEqual(len(globs), 1, f'{source}: the media exclusion must stay one copyable argument')
            command = re.search(r"pipefail; (rg [^`]*'<distinctive name>' \.) \|", text).group(1)
            argv = shlex.split(command.replace("'<distinctive name>'", "'Subject Phrase'"))
            argv[argv.index('--'):argv.index('--')] = ['--iglob', *shlex.split(globs[0])]
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                vault = Path(tmp)/'vault'
                for name in ('04 Areas/note.md', '04 Areas/SCAN.PNG', '06 Archive/report.pdf'):
                    path = vault/name; path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text('An earlier mention of the subject phrase.\n')
                result = subprocess.run(argv, cwd=vault, stdin=subprocess.DEVNULL, text=True,
                                        capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(sorted(line.split(':', 1)[0] for line in result.stdout.splitlines()),
                                 ['./04 Areas/note.md', './06 Archive/report.pdf'])

    def test_new_entity_searches_ignore_user_ripgrep_config(self):
        # The pre-log new-entity commands are inline prose; run them as written under a hostile config.
        for source in PARKS:
            text = source.read_text(encoding='utf-8')
            commands = {
                'name': (re.search(r"pipefail; (rg [^`]*'<distinctive name>' \.) \|", text), "'<distinctive name>'", "'Subject Phrase'"),
                'variant': (re.search(r"pipefail; (rg [^`]*'word\[-_ \]\?word' \.) \|", text), "'word[-_ ]?word'", "'subject[-_ ]?phrase'"),
            }
            for label, (match, placeholder, needle) in commands.items():
                with self.subTest(source=source, command=label), tempfile.TemporaryDirectory() as tmp:
                    self.assertIsNotNone(match, f'{source}: {label} command not found')
                    root = Path(tmp); vault = root/'vault'
                    note = vault/'04 Areas/note.md'; note.parent.mkdir(parents=True)
                    note.write_text('An earlier mention of the subject phrase.\n')
                    config = root/'ripgreprc'; config.write_text('--glob=!**/04 Areas/**\n')
                    env = {**os.environ, 'RIPGREP_CONFIG_PATH': str(config)}
                    argv = shlex.split(match.group(1).replace(placeholder, needle))
                    result = subprocess.run(argv, cwd=vault, env=env, stdin=subprocess.DEVNULL,
                                            text=True, capture_output=True, timeout=20)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn('note.md', result.stdout)
                    # Control: the config really hides the hit from a config-reading search.
                    plain = subprocess.run(['rg', '-i', '-F', '--', 'subject phrase'], cwd=vault, env=env,
                                           stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=20)
                    self.assertNotEqual(plain.returncode, 0); self.assertNotIn('note.md', plain.stdout)

    def test_codex_startup_preflight_writes_raw_receipt_and_prints_bounded_summary(self):
        skill = PARKS[1].read_text(encoding='utf-8')
        command = re.search(r'`(python3 "\{VAULT\}/\.claude/scripts/park-preflight\.py" --manual[^`]*)`', skill)
        self.assertIsNotNone(command, 'Codex startup bundle must name the preflight command')
        self.assertIn('--receipt', command.group(1))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); vault = root/'vault'; config = root/'config'; home = root/'home'
            (vault/'.claude/scripts').mkdir(parents=True); home.mkdir()
            for name in ('resolve-vault.sh', 'session-ledger.sh', 'lib-session.sh'):
                (vault/'.claude/scripts'/name).write_bytes((ROOT/'.claude/scripts'/name).read_bytes())
            (vault/'01 Now').mkdir()
            (vault/'01 Now/This Week.md').write_text('# Week\n' + ''.join(f'- [ ] task {i} {"x" * 40}\n' for i in range(3000)))
            (vault/'01 Now/Tickler.md').write_text('# Tickler\n- [ ] one\n')
            (config/'.session-state').mkdir(parents=True)
            (config/'.session-state/root-id.tsv').write_text('2026-01-01T00:00:00Z\tWrite\t/fixture/note.md\tmain\n')
            env = os.environ.copy()
            for name in ('OPENCAIRN_SESSION_ID', 'CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'ANTIGRAVITY_CONVERSATION_ID'):
                env.pop(name, None)
            env.update(HOME=str(home), VAULT_PATH=str(vault), CLAUDE_CONFIG_DIR=str(config))
            receipt = root/'preflight.json'
            argv = [sys.executable, str(ROOT/'.claude/scripts/park-preflight.py'), '--manual',
                    '--session-id', 'root-id', '--cwd', str(root), '--timeout', '8', '--receipt', str(receipt)]
            result = subprocess.run(argv, env=env, text=True, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            raw = receipt.read_bytes()
            self.assertGreater(len(raw), 100_000)
            self.assertLess(len(result.stdout.encode()), 2048)
            summary = json.loads(result.stdout)
            self.assertEqual(summary['receipt_sha256'], hashlib.sha256(raw).hexdigest())
            self.assertEqual(summary['receipt_bytes'], len(raw))
            bundle = json.loads(raw)
            self.assertEqual(bundle['kind'], 'park-preflight')
            self.assertEqual(len(bundle['task_candidates'][0]['receipt']['stdout'].splitlines()), 3000)
            self.assertEqual(summary['vault']['state'], 'checked')
            self.assertEqual(summary['ledger']['state'], 'checked_nonempty')
            self.assertEqual([item['records'] for item in summary['task_candidates']], [3000, 1])
            self.assertEqual(summary['task_candidates'][0]['sha256'],
                             hashlib.sha256((vault/'01 Now/This Week.md').read_bytes()).hexdigest())
            self.assertNotIn('task 2999', result.stdout)
            # The saved receipt still revalidates like a stdout bundle.
            check = subprocess.run([sys.executable, str(ROOT/'.claude/scripts/park-preflight.py'),
                                    '--revalidate', str(receipt)], env=env, text=True, capture_output=True, timeout=60)
            self.assertTrue(json.loads(check.stdout)['source_hashes_match'], check.stdout)
            # An existing receipt path, including a dangling symlink, is refused and left untouched.
            again = subprocess.run(argv, env=env, text=True, capture_output=True, timeout=60)
            self.assertEqual(again.returncode, 2)
            self.assertEqual(receipt.read_bytes(), raw)
            link = root/'dangling.json'; link.symlink_to(root/'absent.json')
            blocked = subprocess.run(argv[:-1] + [str(link)], env=env, text=True, capture_output=True, timeout=60)
            self.assertEqual(blocked.returncode, 2)
            self.assertFalse((root/'absent.json').exists())
            inside = subprocess.run(argv[:-1] + [str(vault/'preflight.json')], env=env, text=True,
                                    capture_output=True, timeout=60)
            self.assertEqual(inside.returncode, 2)
            self.assertFalse((vault/'preflight.json').exists())

    def test_oversized_ignored_source_uses_separate_supplemental_receipt(self):
        for source in PARKS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); vault = root/'vault'; vault.mkdir()
                subprocess.run(['git', 'init', '-q', str(vault)], check=True, capture_output=True)
                (vault/'.gitignore').write_text('*.py\n')
                small, large = vault/'small.py', vault/'large.py'
                small.write_text('subject phrase\n')
                with large.open('wb') as handle:
                    handle.write(b'padding\n' * (3 * 1024 * 1024 // 8))
                    handle.write(b'subject phrase\n')
                ignored = subprocess.run(['git', '-C', str(vault), 'check-ignore', '-q', str(large)])
                self.assertEqual(ignored.returncode, 0)
                self.assertGreater(large.stat().st_size, 2 * 1024 * 1024)
                out, err = root/'primary.out', root/'primary.err'
                primary = run_bash(recipe(source, 'LIVE SEARCH'), root, NEEDLE='subject phrase',
                                   MATCH_MODE='phrase', RAW_OUT=str(out), RAW_ERR=str(err))
                self.assertEqual(primary.returncode, 0, primary.stderr)
                self.assertEqual(out.read_text(), './small.py\x001:subject phrase\n')
                supplemental_out, supplemental_err = root/'supplemental.out', root/'supplemental.err'
                command = ['rg', '--hidden', '--no-ignore', '-n', '-F', '-i', '--', 'subject phrase', str(large)]
                supplemental = subprocess.run(command, cwd=vault, text=True, capture_output=True, timeout=20)
                supplemental_out.write_text(supplemental.stdout); supplemental_err.write_text(supplemental.stderr)
                self.assertEqual(supplemental.returncode, 0, supplemental.stderr)
                self.assertIn('subject phrase', supplemental_out.read_text())
                self.assertEqual(len(supplemental_out.read_text().splitlines()), 1)
                # The additional raw streams stay separate from the required default receipt.
                self.assertEqual(out.read_text(), './small.py\x001:subject phrase\n')
                self.assertEqual(supplemental_err.read_bytes(), b'')

    def collapse_counts(self, source, body, sessions=''):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report, log = root/'report.md', root/'day.md'
            report.write_text(body, encoding='utf-8')
            log.write_text(sessions, encoding='utf-8')
            return run_bash(recipe(source, 'COLLAPSE COUNTS'), root, REPORT=str(report), SESSION_LOG=str(log))

    def test_collapse_counts_across_carries(self):
        # Step 9 is prose. These are hand-worked This Week snapshots, not agent output.
        fixtures = ROOT / 'tests/fixtures/goodnight'
        original = (fixtures / 'source.md').read_text(encoding='utf-8')
        title, triage, day, *future = original.split('\n## ')
        self.assertEqual(day.splitlines()[0], 'Mon 28 Feb 2028')
        scheduled = future[-1]
        self.assertEqual(day.split('\n\n')[-1], scheduled.split('\n\n')[-1])
        # Freeze only 28 Feb, before routing. Reproduce and Archive are closed.
        # Empty input, QA, demo, build and sign-off are open. Review and Submit are parents.
        plan = "## Today's Plan\n\n## " + day.replace('- [ ] ', '- ').replace('- [x] ', '- ✓ ')
        self.assertEqual(plan.count('- Check empty input'), 1)

        # Both carries must match the original blocks except for source-day anchors.
        moved = triage.split('\n\n', 1)[1] + '\n' + day.split('\n\n', 1)[1].split('### Sign-off')[0]
        for old, new in (
            ('failed yesterday', 'failed on 2028-02-26'),
            ('Morning (08:00', 'Morning (original plan 2028-02-28, 08:00'),
            ('08:15 Review', '(original plan 2028-02-28, 08:15) Review'),
            ('by tomorrow', 'by 2028-02-29'),
            ('“11:30?” with QA', '“11:30?” with QA (from 2028-02-28)'),
        ):
            self.assertEqual(moved.count(old), 1)
            moved = moved.replace(old, new)

        # Empty the source sections and keep the scheduled copy on 3 Mar.
        headings = [section.splitlines()[0] + '\n' for section in (triage, day, *future[:-1])]
        empty = '\n## '.join([title, *headings, scheduled])
        destinations = {'2028-02-29': 'Tue 29 Feb 2028', '2028-03-01': 'Wed 01 Mar 2028',
                        '2028-03-02': 'Thu 02 Mar 2028'}
        paths = (('Goodnight: Parser', '2028-02-29', '2028-03-01'),
                 ('Goodnight catch-up via /morning', '2028-03-01', '2028-03-02'),
                 ('Goodnight catch-up via $morning', '2028-03-01', '2028-03-02'))
        for source in GOODNIGHTS:
            script = recipe(source, 'COLLAPSE COUNTS')
            for topic, first, second in paths:
                with self.subTest(source=source, topic=topic), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    week = root / 'This Week.md'
                    report, log = root / 'report.md', root / 'day.md'
                    sessions = f'## Sessions\n1. Parser\n2. **{topic}**\n'
                    week.write_text(original, encoding='utf-8')
                    report.write_text(plan + sessions, encoding='utf-8')
                    log.write_text(f'## Session 1 - Parser\n## Session 2 - {topic}\n', encoding='utf-8')

                    def check(stage, closed=2, work=1):
                        result = run_bash(script, root, REPORT=str(report), SESSION_LOG=str(log))
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout.strip(), f'planned_leaf_items=7 closed_leaf_items={closed} '
                                         f'recorded_work_sessions={work}', stage)

                    check('before')
                    for target in (first, second):
                        week.write_bytes((fixtures / f'{target}.md').read_bytes())
                        heading = '## ' + destinations[target] + '\n'
                        self.assertEqual(empty.count(heading), 1)
                        expected = empty.replace(heading, heading + '\n' + moved.rstrip() + '\n')
                        self.assertEqual(week.read_text(encoding='utf-8'), expected)
                        self.assertEqual(report.read_text(encoding='utf-8'), plan + sessions)
                        check(target)

                    # A report extension before Sessions must not enlarge the captured plan.
                    tail = '## Calendar\n- ✓ Build review\n## Outside-Agent\n- Walk\n' + sessions
                    report.write_text(plan + tail, encoding='utf-8')
                    check('later headings')
                    with log.open('a', encoding='utf-8') as stream:
                        stream.write('## Session 3 - Profile parser\n')
                    check('late session', work=2)
                    changed = plan.replace('- Check empty input', '- ✓ Check empty input')
                    report.write_text(changed + tail, encoding='utf-8')
                    check('captured leaf closed', closed=3, work=2)

    def test_collapse_counts_respect_bold_block_boundary(self):
        # Step 9 also accepts standalone bold section labels. An indented new
        # group must not turn the last leaf of the previous block into a parent.
        plan = ("## Today's Plan\n## Mon 28 Feb 2028\n- Check with QA\n\n"
                "**Release prep:**\n  - ✓ Prepare demo\n  - Inspect build\n")
        for source in GOODNIGHTS:
            with self.subTest(source=source):
                result = self.collapse_counts(source, plan)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(),
                                 'planned_leaf_items=3 closed_leaf_items=1 recorded_work_sessions=0')

    def test_collapse_counts_stay_inside_captured_day(self):
        plan = ("# Daily Report - Friday, 6 March 2026\n\n## Today's Plan\n\n## Fri 6 Mar\n"
                "- ✓ Compile parser\n- Test parser\n")
        blockers = "## Blockers\n- ✓ Restore build cache\n"
        for source in GOODNIGHTS:
            for topic in ('Goodnight: Parser', 'Goodnight catch-up via /morning', 'Goodnight catch-up via $morning'):
                log = f'## Session 1 - Compile parser\n## Session 2 - {topic}\n'
                late = log + '## Session 3 - Profile parser\n'
                sessions = f"## Sessions\n1. Compile parser\n2. **{topic}** — Review build\n"
                if topic.startswith('Goodnight:'):
                    sessions += "## Calendar\n- ✓ Demo CLI\n## Outside-Agent\n- Review API\n"
                for case, body, entries, closed, work in (
                    ('original', plan + sessions, log, 1, 1),
                    ('blockers', plan + blockers + sessions, log, 1, 1),
                    ('late session', plan + blockers + sessions, late, 1, 2),
                    ('confirmed closure', plan.replace('- Test', '- ✓ Test') + blockers + sessions, late, 2, 2),
                ):
                    with self.subTest(source=source, topic=topic, case=case):
                        result = self.collapse_counts(source, body, entries)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout.strip(),
                                         f'planned_leaf_items=2 closed_leaf_items={closed} recorded_work_sessions={work}')

    def test_collapse_counts_groups_and_reports_without_sessions(self):
        header = "## Today’s Plan\n## 💻 Fri 6 Mar — Parser\n"
        # A carried ✓ is closed in the snapshot. The report supplies no completion date.
        groups = ("### Morning\n- Parser\n  - Lexer\n    - ✓ Tokenise input\n    - Handle escapes\n"
                  "- ✓ Build CLI\n### Afternoon\n  - Tests\n    - Add fixtures\n    - ✓ Run suite\n")
        for source in GOODNIGHTS:
            for tail in ('', '## Calendar\n- ✓ Run demo\n', '## Outside-Agent\n- Review API\n',
                         '## Blockers\n- ✓ Fix CI\n', '## Build notes\n- ✓ Cache build\n',
                         '# Appendix\n- ✓ Fix CI\n', '---\n*Links:*\n- Sessions: [[Build log]]\n'):
                with self.subTest(source=source, tail=tail):
                    result = self.collapse_counts(source, header + groups + tail)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(),
                                     'planned_leaf_items=5 closed_leaf_items=3 recorded_work_sessions=0')

    def test_collapse_counts_empty_or_omitted_plan(self):
        for source in GOODNIGHTS:
            for plan in ('', "## Today's Plan\n## Fri 6 Mar\n"):
                with self.subTest(source=source, plan=plan):
                    body = plan + "## Sessions\n- ✓ Deploy parser\n"
                    empty = self.collapse_counts(source, body)
                    self.assertEqual(empty.returncode, 0, empty.stderr)
                    self.assertEqual(empty.stdout.strip(),
                                     'planned_leaf_items=0 closed_leaf_items=0 recorded_work_sessions=0')

    def test_collapse_counts_ignore_fenced_examples(self):
        plan = ("## Today's Plan\n## Sunday 13 December\n- ✓ real\n"
                "~~~\n- example\n## Fake\n~~~\n- [ ] open\n- [ ] also open\n")
        log = '## Session 1 - work\n~~~\n## Session 2 - sample\n~~~\n'
        for source in GOODNIGHTS:
            with self.subTest(source=source):
                result = self.collapse_counts(source, plan, log)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout,
                                 'planned_leaf_items=3 closed_leaf_items=1 recorded_work_sessions=1\n')

    def test_collapse_counts_filter_before_plan_and_session_lookup(self):
        marker = "## Today's Plan\n"
        sample = "```markdown\n## Today’s Plan\n## Fri 6 Mar\n- ✓ sample\n```\n"
        plan = marker + sample + '## Fri 6 Mar\n- real\n'
        log = ('## Session 1 - work\n  ```text\n## Session 1 - example\n  ```\n'
               '## Session 2 - review\n## Session 3 - Goodnight: Build\n')
        for source in GOODNIGHTS:
            for report, planned in ((sample, 0), (sample + plan + sample, 1)):
                with self.subTest(source=source, planned=planned):
                    result = self.collapse_counts(source, report, log)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, f'planned_leaf_items={planned} closed_leaf_items=0 '
                                     'recorded_work_sessions=2\n')

    def test_collapse_counts_preserve_structure_across_fences(self):
        for source in GOODNIGHTS:
            for char, other in (('`', '~'), ('~', '`')):
                # Neither a shorter run, a different marker nor trailing text closes the block.
                block = (f'    {char * 4}md\n{char * 3}\n{other * 4}\n{char * 4} text\n'
                         '### Example\n**Example**\n    - ✓ sample\n---\n# Fake end\n'
                         f'## Session 1 - sample\n    {char * 5}  \n')
                plan = ("## Today's Plan\n## Fri 6 Mar\n- parent\n" + block +
                        "  - ✓ child\n- real\n" + block + "### Group\n  - open\n")
                log = '## Session 1 - work\n' + block + '## Session 2 - review\n'
                for boundary in ('# Appendix', '## Calendar', '---'):
                    with self.subTest(source=source, char=char, boundary=boundary):
                        result = self.collapse_counts(source, plan + boundary + '\n- ✓ later\n', log)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout,
                                         'planned_leaf_items=3 closed_leaf_items=1 recorded_work_sessions=2\n')

    def test_collapse_counts_refuse_unclosed_fences(self):
        plan = "## Today's Plan\n## Fri 6 Mar\n- real\n## Sessions\n"
        log = '## Session 1 - work\n'
        for source in GOODNIGHTS:
            for report, entries in ((plan + '~~~\n## Today’s Plan\n', log),
                                    ('```md\n' + plan, log),
                                    (plan, log + '  ````\n## Session 2 - sample\n```\n')):
                with self.subTest(source=source, report=report, entries=entries):
                    result = self.collapse_counts(source, report, entries)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('unclosed', result.stderr)
                    self.assertEqual(result.stdout, '')

    def test_collapse_counts_refuse_duplicate_session_numbers(self):
        for source in GOODNIGHTS:
            with self.subTest(source=source):
                body = "## Today's Plan\n## Fri 6 Mar\n- Test parser\n## Sessions\n"
                invalid = self.collapse_counts(source, body, '## Session 1 - Build\n## Session 1 - Test\n')
                self.assertNotEqual(invalid.returncode, 0)
                self.assertIn('ERROR: duplicate session numbers', invalid.stderr)
                self.assertEqual(invalid.stdout, '')

    def test_collapse_counts_refuse_ambiguous_plan(self):
        marker = "## Today's Plan\n"
        plan = marker + "## Fri 6 Mar\n- Test parser\n"
        for source in GOODNIGHTS:
            for body in (plan + "## Sessions\n## Today’s Plan\n## Fri 6 Mar\n- ✓ Build CLI\n",
                         marker + "## Build notes\n- ✓ Build CLI\n",
                         marker + "- ✓ Build CLI\n## Blockers\n- Restore CI\n"):
                with self.subTest(source=source, body=body):
                    result = self.collapse_counts(source, body)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('ERROR: ambiguous', result.stderr)
                    self.assertEqual(result.stdout, '')

    def test_durable_parent_search_checks_only_candidate_hubs(self):
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                quality = source.read_text(encoding='utf-8').split('\n## Quality inspection\n')[1].split('\n## ')[0]
                rule = next(line for line in quality.splitlines() if 'A durable new doc' in line)
                commands = re.findall(r'`(rg [^`]+)`', rule)
                self.assertEqual(len(commands), 1)
                self.assertIn('explicit exclusion', rule)
                self.assertIn('Before ruling out a parent', rule)
                self.assertRegex(rule, r'Inspect each hit.*ownership.*before proposing')
                self.assertIn('Exit 1', rule)
                self.assertIn('incomplete', rule)

                area = Path('04 Areas/Workshop')
                folder = area/'Guides'
                index, other = area/'_index.md', area/'Workshop map.md'
                (Path(tmp)/folder).mkdir(parents=True)
                (Path(tmp)/folder/'New guide.md').write_text('# New guide\n')
                (Path(tmp)/folder/'Setup.md').write_text('# Setup\n')
                sibling = f'[[{folder}/Setup]]'
                decoy = f'Example path: {folder}/'
                (Path(tmp)/index).write_text(f'# Guides\n{sibling}\n[[{folder} old/Setup]]\n')
                (Path(tmp)/other).write_text(f'# Examples\n{decoy}\n')
                (Path(tmp)/area/'ordinary.md').write_text(sibling)

                def search(destination, *hubs):
                    return subprocess.run(['bash', '-c', 'folder=$1; shift; hubs=("$@"); ' + commands[0],
                                          'search', destination, *hubs], cwd=tmp, input='', text=True,
                                          capture_output=True, timeout=20)

                single = search(folder, index)
                self.assertEqual((single.returncode, single.stdout), (0, f'{index}:2:{sibling}\n'))
                hits = search(folder, index, other)
                self.assertEqual(hits.returncode, 0, hits.stderr)
                self.assertCountEqual(hits.stdout.splitlines(), [f'{index}:2:{sibling}', f'{other}:2:{decoy}'])
                miss = search(area/'Guide[s]', index, other)
                self.assertEqual((miss.returncode, miss.stdout, miss.stderr), (1, '', ''))
                error = search(folder, index, area/'missing.md')
                self.assertEqual(error.returncode, 2)
                self.assertIn('missing.md', error.stderr)
                self.assertIn(sibling, error.stdout)

    def test_durable_prose_candidates_on_authored_spans(self):
        candidates = (
            'support ends unless renewed.', 'route closes if delayed.', 'wait until confirmed.',
            'Recovery path (UnTeStEd).', 'Escalate if unanswered.', 'Approval: pending.',
            'Fallback not yet tested.', 'The exception wasn’t discussed.',
            'Contingent on approval.', 'Awaiting sign-off.', 'It depends on consent.',
            'Proceed regardless of the vote.', 'Reopen if no reply arrives.',
            'Date to be confirmed.', 'Restore to be tested.', 'Not raised in the session.',
            'Not discussed.', 'Not mentioned.', "It wasn't raised.", "It wasn't mentioned.",
            'route closes if unanswered.',
            # Review and keep these: a frozen quote and technical uses of "until".
            '2026-01-14 — “Approval pending.”', 'Use the shell keyword `until`.', 'Read until EOF.',
        )
        stable = 'The archive stores signed copies.\nThe spending limit is fixed.\nUse untilDate if needed.\n'
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                steps = [line for line in source.read_text(encoding='utf-8').splitlines()
                         if line.startswith('**Before saving durable prose:**')]
                self.assertEqual(len(steps), 1)
                self.assertIn('over the authored spans', steps[0])
                commands = re.findall(r'`(rg [^`]+)`', steps[0])
                self.assertEqual(len(commands), 1)
                argv = shlex.split(commands[0])
                # Allow only the inline search with one positional pattern, never shell code or paths.
                self.assertEqual(argv[:-1], ['rg', '--no-config', '-n', '-i'])
                self.assertFalse(argv[-1].startswith('-'))
                (Path(tmp)/'unrelated.md').write_text('Foreign approval pending.\n')

                def scan(body, *paths):
                    return subprocess.run([*argv, *paths], cwd=tmp, input=body, encoding='utf-8',
                                          capture_output=True, timeout=20)

                hits = scan('\n'.join(candidates) + '\n' + stable)
                self.assertEqual(hits.returncode, 0, hits.stderr)
                expected = [f'{n}:{line}' for n, line in enumerate(candidates, 1)]
                self.assertCountEqual(hits.stdout.splitlines(), expected)
                empty = scan(stable)
                self.assertEqual((empty.returncode, empty.stdout, empty.stderr), (1, '', ''))
                missing = scan('', '--', 'missing.md')
                self.assertEqual(missing.returncode, 2)
                self.assertIn('missing.md', missing.stderr)

    def test_durability_scan_has_distinct_candidate_and_empty_observations(self):
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); span = root/'span.md'
                span.write_text('All three items are pending; the latter goes tomorrow.\n')
                positive = run_bash(recipe(source, 'DURABILITY SCAN'), root, SCAN_INPUT=str(span))
                self.assertEqual(positive.returncode, 0, positive.stderr)
                self.assertIn('1:All three items', positive.stdout)
                self.assertIn('Durability scan: 0', positive.stdout)
                span.write_text('Stable action with an absolute destination.\n')
                negative = run_bash(recipe(source, 'DURABILITY SCAN'), root, SCAN_INPUT=str(span))
                self.assertEqual(negative.returncode, 0, negative.stderr)
                self.assertIn('Durability scan: 1', negative.stdout)
                failed = run_bash(recipe(source, 'DURABILITY SCAN'), root, SCAN_INPUT=str(root/'missing'))
                self.assertEqual(failed.returncode, 2)
                self.assertIn('missing', failed.stderr)
                self.assertNotIn('Durability scan:', failed.stdout)

    def test_durability_scan_at_edit_boundaries(self):
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                span = root/'final span.md'
                scan = recipe(source, 'DURABILITY SCAN')

                def check(text, *hits):
                    with self.subTest(span=text):
                        span.write_text(text, encoding='utf-8')
                        result = run_bash(scan, root, SCAN_INPUT=str(span))
                        self.assertEqual((result.returncode, result.stderr), (0, ''))
                        *lines, status = result.stdout.splitlines()
                        self.assertEqual(lines, list(hits))
                        self.assertTrue(status.startswith(f'Durability scan: {0 if hits else 1} '), status)

                # Caller retains one surviving unit on each available side of the edit.
                rows = ['| Old | Tomorrow |', '| A | Same assertion |', '| B | Signed |',
                        '| C | Same assertion |', '| D | The latter. |']
                rows[2] = '| B | Encrypted |'
                check(rows[2])
                check('\n'.join(rows[1:4]), '1:| A | Same assertion |', '3:| C | Same assertion |')
                del rows[2]
                check('\n'.join(rows[1:3]), '1:| A | Same assertion |', '2:| C | Same assertion |')

                # Insert inside a paragraph. Keep sentence boundaries even on a single line.
                paragraph = 'Tomorrow. The primary moved east. The backup went the other way. Yesterday.'
                insertion = 'The mirror stayed put.'
                final = paragraph.replace('The backup', insertion + ' The backup')
                check(insertion)
                check(final[final.index('The primary'):final.index(' Yesterday')],
                      '1:The primary moved east. The mirror stayed put. The backup went the other way.')

                check('Choose local.\nThe latter.', '2:The latter.')  # start of file
                check('The latter.\nEnd of list.', '1:The latter.')  # end of file
                check('Use the same cable.\nExport signed.\nChoose the same size.')
                check('Friday 12 June 2026.\nUse the same format.')
                check('SAME  assertion.\nThe backup went the other way.',
                      '1:SAME  assertion.', '2:The backup went the other way.')
                check('Archive label changed.\n> “The backup went the other way.”',
                      '2:> “The backup went the other way.”')  # triage and preserve
                check('All three items.\nTomorrow.\nFriday at noon.\nSee line 7.',
                      '1:All three items.', '2:Tomorrow.', '3:Friday at noon.', '4:See line 7.')

    def test_completion_retention_copies_verified_bytes_and_refuses_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); vault = root/'vault'; scripts = vault/'.claude/scripts'; scripts.mkdir(parents=True)
            (scripts/'lib-session.sh').write_bytes((ROOT/'.claude/scripts/lib-session.sh').read_bytes())
            config = root/'config'; log = root/'day.md'; log.write_text('## Session 1 - Example\n')
            brief = root/'brief.snapshot'; brief.write_bytes(b'reviewed brief\n')
            manifest = root/'manifest.snapshot'
            bd = hashlib.sha256(brief.read_bytes()).hexdigest()
            manifest.write_text(json.dumps({'session_log':str(log), 'session_number':1, 'run_generation':'fixture', 'brief_sha256':bd, 'schema':3, 'completion_binding':1}))
            report = f'Evidence-bearing clean report\nCOMPLETE {bd}\nTerminal state: clean\n'
            r = {'schema':3,'kind':'completion','completion':True,'completion_binding':1,
                 'status':'clean','session_log':str(log),'session_number':1,'run_generation':'fixture',
                 'report':report,'report_sha256':hashlib.sha256(report.encode()).hexdigest(),
                 'brief_snapshot':str(brief),'brief_sha256':bd,'manifest_snapshot':str(manifest),
                 'manifest_sha256':hashlib.sha256(manifest.read_bytes()).hexdigest()}
            receipt = root/'audit-fixture.json'; receipt.write_text(json.dumps(r))
            env = dict(CLAUDE_CONFIG_DIR=str(config), OPENCAIRN_SESSION_ID='snippet-fixture',
                       SESSION_LOG=str(log), N='1', ACCEPTED_RECEIPT=str(receipt))
            source = ROOT/'codex/skills/_closeout.md'
            result = run_bash(recipe(source, 'COMPLETION RETENTION'), root, **env)
            self.assertEqual(result.returncode, 0, result.stderr)
            bundles = list((config/'.session-state').glob('*.closeout/**/audit-receipt.json'))
            self.assertEqual(len(bundles), 1)
            bundle = bundles[0].parent
            self.assertEqual(bundles[0].read_bytes(), receipt.read_bytes())
            self.assertEqual((bundle/'review-report.md').read_text(), report)
            # Bundle snapshots remain usable after the original native scratch is removed.
            brief.unlink(); manifest.unlink()
            lookup = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env)
            self.assertIn('ACCEPTED\t', lookup.stdout)
            # Collision cannot silently rewrite a retained accepted report.
            (bundle/'review-report.md').write_text('different retained bytes')
            brief.write_bytes(b'reviewed brief\n'); manifest.write_text(json.dumps({'session_log':str(log), 'session_number':1, 'run_generation':'fixture', 'brief_sha256':bd, 'schema':3, 'completion_binding':1}))
            collision = run_bash(recipe(source, 'COMPLETION RETENTION'), root, **env)
            self.assertNotEqual(collision.returncode, 0)
            self.assertIn('ERROR: retained evidence collision', collision.stderr)
            self.assertEqual((bundle/'review-report.md').read_text(), 'different retained bytes')

    def test_completion_lookup_binds_subject_generation_and_report_hash(self):
        for source in CLOSEOUTS:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); config = root/'config'; state = config/'.session-state'
                run = state/'fixture.park-review/runs/generation'; run.mkdir(parents=True)
                receipts = state/'.park-audit-receipts'; receipts.mkdir()
                log = root/'day.md'; log.write_text('## Session 1 - Fixture\n')
                brief = run/'brief.snapshot'; brief.write_bytes(b'Exact reviewed brief\n')
                bd = hashlib.sha256(brief.read_bytes()).hexdigest()
                manifest = {'session_log':str(log), 'session_number':1, 'run_generation':'generation', 'brief_sha256':bd, 'schema':3, 'completion_binding':1}
                mp = run/'manifest.snapshot'; mp.write_text(json.dumps(manifest))
                (run/'review-brief-manifest.json').write_text(json.dumps(manifest))
                report = f'Fixture evidence\nCOMPLETE {bd}\nTerminal state: clean\n'
                receipt = {'schema':3, 'kind':'completion', 'completion':True, 'completion_binding':1,
                           'run_generation':'generation', 'status':'clean', 'report':report,
                           'session_log':str(log), 'session_number':1,
                           'brief_snapshot':str(brief), 'brief_sha256':bd,
                           'manifest_snapshot':str(mp), 'manifest_sha256':hashlib.sha256(mp.read_bytes()).hexdigest(),
                           'report_sha256':hashlib.sha256(report.encode()).hexdigest()}
                rp = receipts/'audit.json'; rp.write_text(json.dumps(receipt))
                env = dict(CLAUDE_CONFIG_DIR=str(config), SESSION_LOG=str(log), N='1')
                good = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env)
                self.assertEqual(good.returncode, 0, good.stderr)
                self.assertIn('ACCEPTED\t', good.stdout)
                # The accepted immutable manifest survives a newer mutable generation manifest.
                (run/'review-brief-manifest.json').write_text(json.dumps(dict(manifest, session_number=2)))
                still = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env)
                self.assertIn('ACCEPTED\t', still.stdout)
                # A same-generation source-only import is not a completion receipt.
                rp.write_text(json.dumps(dict(receipt, kind='source-attestation', completion=False)))
                standalone = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env)
                self.assertIn('NO_ACCEPTED_RECEIPT', standalone.stdout)
                self.assertNotIn('ACCEPTED\t', standalone.stdout)
                rp.write_text(json.dumps(dict(receipt, completion_binding=True)))
                malformed_binding = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env)
                self.assertIn('NO_ACCEPTED_RECEIPT', malformed_binding.stdout)
                rp.write_text(json.dumps(receipt))
                # Explicit legacy-review imports retain a manual path, not an automatic completion.
                rp.write_text(json.dumps(dict(receipt, kind='legacy-review', completion=False)))
                historical = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env)
                self.assertIn('LEGACY_CANDIDATE\t', historical.stdout)
                self.assertNotIn('ACCEPTED\t', historical.stdout)
                rp.write_text(json.dumps(receipt))
                # A well-formed non-object receipt is ignored without breaking the lookup.
                (receipts/'malformed.json').write_text('[]')
                wrong = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **dict(env, N='2'))
                self.assertIn('NO_ACCEPTED_RECEIPT', wrong.stdout)
                self.assertNotIn('ACCEPTED\t', wrong.stdout)
                receipt['report'] = receipt['report'].replace('Fixture evidence', 'Tampered evidence')
                rp.write_text(json.dumps(receipt))
                bad = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env)
                self.assertIn('NO_ACCEPTED_RECEIPT', bad.stdout)
                legacy = state/'legacy.closeout/report.md'; legacy.parent.mkdir()
                legacy.write_text(f'Session log: {log}\nSession number: 1\nClose-out accepted: clean\nTerminal state: clean\n')
                candidate = run_bash(recipe(source, 'COMPLETION LOOKUP'), root, **env)
                self.assertIn('LEGACY_CANDIDATE\t', candidate.stdout)
                self.assertNotIn('ACCEPTED\t', candidate.stdout)


class SearchComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.note = self.root/'vault/a:12:b'
        self.note.parent.mkdir()
        self.note.write_bytes(b'Cable:3:old\r\nCable:4:stay\n')
        self.script = recipe(PARKS[0], 'LIVE SEARCH')
        self.assertEqual(self.script, recipe(PARKS[1], 'LIVE SEARCH'))

    def search(self, tag, phase='final', needle='Cable', mode='fixed', root=None, script=None):
        out, err = self.root/f'{tag}.out', self.root/f'{tag}.err'
        result = run_bash(script or self.script, root or self.root, NEEDLE=needle, MATCH_MODE=mode,
                          RAW_OUT=str(out), RAW_ERR=str(err), SEARCH_PHASE=phase)
        self.assertEqual(result.returncode, 0, result.stderr)
        return out, err, Path(str(out) + '.receipt')

    def compare(self, before, after, expected):
        snapshot = {p: p.read_bytes() for p in (*before, *after) if p.exists()}
        result = subprocess.run([sys.executable, str(ROOT/'.claude/scripts/park-search-compare.py'),
                                 *before[:2], *after[:2]], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        if expected == 2:
            self.assertIn('inconclusive', result.stderr)
            self.assertEqual(result.stdout, '')
        self.assertEqual(snapshot, {p: p.read_bytes() for p in (*before, *after) if p.exists()})
        return result.stdout

    def test_order_duplicates_and_framing(self):
        initial = self.search('initial', 'initial')
        with initial[0].open('rb') as stream:
            a, b = stream
        self.assertEqual(a, b'./a:12:b\x001:Cable:3:old\r\n')

        def fixture(tag, data, phase=b'final'):
            # Separate synthetic captures for orders, duplicates and malformed bytes.
            out, err, side = (self.root/(tag + suffix) for suffix in ('.out', '.err', '.out.receipt'))
            out.write_bytes(data)
            err.write_bytes(b'')
            header = initial[2].read_bytes().replace(b'phase: initial', b'phase: ' + phase)
            header = re.sub(rb'stdout_sha256: \w+', b'stdout_sha256: ' + hashlib.sha256(data).hexdigest().encode(), header)
            side.write_bytes(header.replace(b'records: 2', b'records: %d' % data.count(b'\n')))
            return out, err, side

        self.assertIn('equal: 2', self.compare(initial, fixture('reverse', b + a), 0))
        extra = fixture('duplicate', a + b + a, b'initial')
        self.assertIn("removed 1x b'./a:12:b':1", self.compare(extra, self.search('single'), 1))
        for i, data in enumerate((a[:-1], a.replace(b'\0', b':'), b'', b'binary file matches\n')):
            self.compare(initial, fixture(f'bad{i}', data), 2)

    def test_edits_and_ambiguous_paths(self):
        initial = self.search('initial', 'initial')
        self.note.write_bytes(b'Cable:3:old\nCable:4:stay\n')
        change = self.compare(initial, self.search('removed-cr'), 1)
        self.assertIn(r"removed 1x b'./a:12:b':1 b'Cable:3:old\r'", change)
        self.assertIn("added 1x b'./a:12:b':1 b'Cable:3:old'", change)
        original = self.search('before-move', 'initial')
        other = self.note.rename(self.note.with_name('other'))
        self.compare(original, self.search('renamed'), 1)
        prefix = b'Cable' + b'x' * 1_000_000
        other.write_bytes(prefix + b'A\n')
        long_hit = self.search('long', 'initial')
        other.write_bytes(prefix + b'B\n')
        result = self.compare(long_hit, self.search('late'), 1)
        self.assertIn('sha256=', result)
        self.assertLess(len(result), 1024)
        other.rename(other.with_name('line\nbreak'))
        self.compare(initial, self.search('lf'), 2)

    def test_no_match_and_parameters(self):
        initial = self.search('initial', 'initial', needle='absent')
        final = self.search('final', needle='absent')
        for out, err, side in (initial, final):
            self.assertEqual((out.read_bytes(), err.read_bytes()), (b'', b''))
            self.assertIn(b'exit_status: 1\n', side.read_bytes())
        self.assertIn('equal: 0', self.compare(initial, final, 0))
        self.compare(initial, self.search('case', needle='Absent'), 2)
        self.compare(initial, self.search('mode', needle='absent', mode='phrase'), 2)
        self.compare(initial, self.search('scope', needle='absent', script=self.script.replace('2M)', '1M)')), 2)
        other = self.root/'other'
        (other/'vault').mkdir(parents=True)
        self.compare(initial, self.search('cwd', needle='absent', root=other), 2)
        self.compare(initial, initial, 2)
        self.compare(initial, (final[0], initial[1], final[2]), 2)

    def test_command_digest_ignores_only_the_needle(self):
        def digest(tag, **kwargs):
            return re.search(rb'command_sha256: (\w+)', self.search(tag, **kwargs)[2].read_bytes())[1]
        first = digest('initial', phase='initial')
        self.assertEqual(first, digest('capitals', needle='cABLE'))
        (self.root/'vault/sub').mkdir()
        changes = {'folder': ('"$NEEDLE" .)', '"$NEEDLE" ./sub)'), 'parent': ('"$NEEDLE" .)', '"$NEEDLE" ..)'),
                   'exclusion': ("      -g '!*.lock'", "      -g '!sub/**' -g '!*.lock'"),
                   'lifted': (" -g '!*.csv'", ''), 'size': ('2M)', '1M)'), 'cwd': ('cd "$VAULT"', 'cd "$VAULT/sub"')}
        for tag, (old, new) in changes.items():
            with self.subTest(change=tag):
                self.assertEqual(self.script.count(old), 1)
                self.assertNotEqual(first, digest(tag, script=self.script.replace(old, new)))
        self.assertNotEqual(first, digest('word', mode='word'))

    def test_incomplete_or_failed_evidence(self):
        initial = self.search('initial', 'initial')
        for i in range(3):
            missing = self.search(f'missing{i}')
            missing[i].unlink()
            self.compare(initial, missing, 2)
        for tag, index, damage in (
                ('truncated', 0, lambda data: data.split(b'\n')[0] + b'\n'),
                ('tampered', 0, lambda data: data.replace(b'old', b'new')),
                ('stderr', 1, lambda data: b'error\n'),
                ('failed', 2, lambda data: data.replace(b'exit_status: 0', b'exit_status: 2')),
                ('false-miss', 2, lambda data: data.replace(b'exit_status: 0', b'exit_status: 1')),
                ('bad-count', 2, lambda data: data.replace(b'records: 2', b'records: 1')),
                ('partial', 2, lambda data: data[:-1])):
            with self.subTest(tag=tag):
                final = self.search(tag)
                file = final[index]
                file.write_bytes(damage(file.read_bytes()))
                self.compare(initial, final, 2)
        occupied = self.root/'fresh.out.receipt'
        occupied.write_bytes(b'original')
        result = run_bash(self.script, self.root, NEEDLE='Cable', MATCH_MODE='fixed',
                          RAW_OUT=str(self.root/'fresh.out'), RAW_ERR=str(self.root/'fresh.err'))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(occupied.read_bytes(), b'original')


if __name__ == '__main__':
    unittest.main()
