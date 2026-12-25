"""Synthetic backfill regressions; no live state or non-standard imports."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / '.claude/scripts/backfill-files-updated.sh'

class BackfillBodyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='backfill-fixture-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.log = self.root / 'log.md'
        self.env = {'PATH': os.defpath, 'HOME': str(self.root),
                    'VAULT_PATH': str(self.root),
                    'CLAUDE_CONFIG_DIR': str(self.root / 'config'),
                    'OPENCAIRN_SESSION_ID': 'synthetic-backfill'}

    def run_helper(self, before, incoming, session='1'):
        self.log.write_text(before)
        self.log.chmod(0o640)
        result = subprocess.run(['bash', str(HELPER), str(self.log), session],
                                input=incoming, text=True, capture_output=True,
                                env=self.env, cwd=self.root, timeout=15)
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o640)
        self.assertEqual(result.stderr, '')
        return result, self.log.read_text()

    def assert_skipped(self, before, incoming, path):
        result, after = self.run_helper(before, incoming)
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertEqual(after, before)
        self.assertIn('skipped (already listed in Created/Updated): ' + path, result.stdout)
        self.assertIn('  incoming row not written: ' + incoming.rstrip('\n'), result.stdout)
        self.assertIn('All files already listed, nothing to backfill', result.stdout)
        self.assertTrue(result.stdout.endswith('0 added, 1 skipped\n'), result.stdout)

    def run_crlf(self, before, incoming):
        self.log.write_bytes(before.replace('\n', '\r\n').encode())
        result = subprocess.run(['bash', str(HELPER), str(self.log), '1'],
                                input=incoming, text=True, capture_output=True,
                                env=self.env, cwd=self.root, timeout=15)
        return result, self.log.read_bytes().replace(b'\r\n', b'\n').decode()

    def test_crlf_log_headings_match_exactly(self):
        before = ('## Session 1 - Fixture\n### Files Created\n- A.md - made\n\n'
                  '### Files Updated\n- B.md - original\n\n### Pickup Context\nNone\n')
        result, after = self.run_crlf(before, '- C.md - incoming\n')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(after, before.replace('- B.md - original\n', '- B.md - original\n- C.md - incoming\n'))
        result, after = self.run_crlf(before, '- A.md - incoming\n')
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(after, before)
        # Still exact: a longer heading is not the selected section.
        draft = before.replace('### Files Updated\n', '### Files Updated draft\n')
        result, after = self.run_crlf(draft, '- C.md - incoming\n')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(after, draft.replace('### Pickup Context',
                                              '### Files Updated\n- C.md - incoming\n\n### Pickup Context'))

    def test_final_existing_row_is_deduplicated(self):
        prefix = '## Session 1 - Fixture\n### Files Updated\n- A.md - original\n- B.md - original'
        for suffix in ('', '\n', '\n### Notes\nKeep\n', '\n\n### Notes\nKeep\n'):
            with self.subTest(suffix=suffix):
                self.assert_skipped(prefix + suffix, '- B.md - incoming\n', 'B.md')

    def test_fresh_row_appends_after_final_existing_row(self):
        prefix = '## Session 1 - Fixture\n### Files Updated\n- A.md - original\n- B.md - original'
        for suffix in ('', '\n', '\n### Notes\nKeep\n', '\n\n### Notes\nKeep\n'):
            with self.subTest(suffix=suffix):
                result, after = self.run_helper(prefix + suffix, '- C.md - incoming\n')
                self.assertEqual(result.returncode, 0)
                expected = prefix + '\n- C.md - incoming\n' + suffix.removeprefix('\n')
                self.assertEqual(after, expected)

    def test_following_session_does_not_seed_dedup(self):
        before = ('## Session 1 - Fixture\n### Files Updated\nNone\n'
                  '## Session 2 - Other\n- A.md - other\n- B.md - other\n### Summary\nKeep\n')
        result, after = self.run_helper(before, '- A.md - incoming\n')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(after, before.replace('None\n', '- A.md - incoming\n'))
        self.assertNotIn('skipped (', result.stdout)
        self.assertTrue(result.stdout.endswith('1 added, 0 skipped\n'), result.stdout)

    def test_append_stays_in_target_session(self):
        before = ('## Session 1 - Fixture\n### Files Updated\n- Z.md - current\n'
                  '## Session 2 - Other\n- A.md - other\n- B.md - other\n### Summary\nKeep\n')
        result, after = self.run_helper(before, '- C.md - incoming\n')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(after, before.replace('- Z.md - current\n', '- Z.md - current\n- C.md - incoming\n'))

    def test_empty_section_never_captures_next_heading(self):
        for tail in ('', '\n', '\n### Notes\nKeep\n', '\n## Session 2 - Other\n### Notes\nKeep\n'):
            with self.subTest(tail=tail):
                before = '## Session 1 - Fixture\n### Files Updated' + tail
                result, after = self.run_helper(before, '- C.md - incoming\n')
                self.assertEqual(result.returncode, 0)
                self.assertEqual(after, '## Session 1 - Fixture\n### Files Updated\n- C.md - incoming\n' + tail.removeprefix('\n'))

    def test_paths_only_and_backticks_dedup_across_spellings(self):
        for path in ('alpha.md', '-option.md', 'Notes/Context - Example.md', 'tools/check', 'tools/check - release'):
            rows = ['- `' + path + '`', '- `' + path + '` - changed - detail']
            if path != 'tools/check - release':
                rows.extend(['- ' + path, '- ' + path + ' - changed - detail'])
            for existing in rows:
                for incoming in rows:
                    with self.subTest(path=path, existing=existing, incoming=incoming):
                        before = '## Session 1 - Fixture\n### Files Updated\n' + existing + '\n\n### Notes\nKeep\n'
                        self.assert_skipped(before, incoming + '\n', path)

    def test_created_exclusion_and_normalized_paths_remain(self):
        before = ('## Session 1 - Fixture\n### Files Created\n- `Notes/Context - Example.md`\n'
                  '### Files Updated\nNone\n\n### Notes\nKeep\n')
        incoming = '- ' + str(self.root / 'Notes/Context - Example.md') + ' - later edit\n'
        self.assert_skipped(before, incoming, str(self.root / 'Notes/Context - Example.md'))

    def test_batch_dedup_and_literal_leading_bullets(self):
        before = '## Session 1 - Fixture\n### Files Updated\nNone\n\n### Notes\nKeep\n'
        first = '- Notes/Context - Example.md - 100% done - literal \\n and \\t'
        result, after = self.run_helper(before, first + '\n- `Notes/Context - Example.md`\n- tools/check\n')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(after, before.replace('None', first + '\n- tools/check'))
        self.assertTrue(result.stdout.endswith('2 added, 1 skipped\n'), result.stdout)
        self.assertIn('skipped (already listed in Created/Updated): Notes/Context - Example.md', result.stdout)

    def test_unrecognised_body_is_kept_as_a_bulleted_row(self):
        before = '## Session 1 - Fixture\n### Files Updated\nNone\n\n### Notes\nKeep\n'
        incoming = 'Preserved prose\n- `unterminated path\n'
        result, after = self.run_helper(before, incoming)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(after, before.replace('None\n', '- ' + incoming))

    def test_every_written_row_carries_exactly_one_bullet(self):
        shapes = ('A.md - changed', '- A.md - changed', '* A.md - changed',
                  '+ A.md - changed', '- - A.md - changed', '-\tA.md - changed')
        sections = ('None\n', '- None\n', '', '- Z.md - original\n')
        for existing in sections:
            for shape in shapes:
                with self.subTest(existing=existing, shape=shape):
                    before = ('## Session 1 - Fixture\n### Files Updated\n' + existing
                              + '\n### Notes\nKeep\n')
                    result, after = self.run_helper(before, shape + '\nB.md - later row\n')
                    self.assertEqual(result.returncode, 0, result.stdout)
                    kept = existing if existing.startswith('- Z') else ''
                    self.assertEqual(after, '## Session 1 - Fixture\n### Files Updated\n' + kept
                                     + '- A.md - changed\n- B.md - later row\n\n### Notes\nKeep\n')
                    self.assertTrue(result.stdout.endswith('2 added, 0 skipped\n'), result.stdout)

    def test_unbulleted_row_is_deduplicated_against_listed_path(self):
        before = '## Session 1 - Fixture\n### Files Updated\n- A.md - original\n\n### Notes\nKeep\n'
        for shape in ('A.md - incoming', '* A.md - incoming'):
            with self.subTest(shape=shape):
                result, after = self.run_helper(before, shape + '\n')
                self.assertEqual(result.returncode, 3, result.stdout)
                self.assertEqual(after, before)
                self.assertIn('  incoming row not written: - A.md - incoming', result.stdout)
                self.assertTrue(result.stdout.endswith('0 added, 1 skipped\n'), result.stdout)

    def test_dash_led_filename_and_blank_lines_are_not_mangled(self):
        before = '## Session 1 - Fixture\n### Files Updated\nNone\n\n### Notes\nKeep\n'
        result, after = self.run_helper(before, '-option.md - changed\n\n   \n- [x] B.md - done\n')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(after, before.replace('None\n', '- -option.md - changed\n- [x] B.md - done\n'))
        self.assertTrue(result.stdout.endswith('2 added, 0 skipped\n'), result.stdout)

    def test_indented_lines_are_left_as_supplied_and_not_counted(self):
        before = '## Session 1 - Fixture\n### Files Updated\nNone\n\n### Notes\nKeep\n'
        incoming = ('A.md - restructured:\n  - moved a section up\n    continued line\n'
                    '\t* tab-nested detail\n* B.md - changed\n')
        result, after = self.run_helper(before, incoming)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(after, before.replace(
            'None\n', '- A.md - restructured:\n  - moved a section up\n    continued line\n'
                      '\t* tab-nested detail\n- B.md - changed\n'))
        self.assertTrue(result.stdout.endswith('2 added, 0 skipped\n'), result.stdout)

    def test_indented_lines_under_a_skipped_row_are_not_written(self):
        before = '## Session 1 - Fixture\n### Files Updated\n- A.md - original\n\n### Notes\nKeep\n'
        result, after = self.run_helper(before, 'A.md - incoming\n  - nested detail\n')
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertEqual(after, before)
        self.assertIn('  incoming row not written:   - nested detail', result.stdout)
        self.assertTrue(result.stdout.endswith('0 added, 1 skipped\n'), result.stdout)
        result, after = self.run_helper(
            before, 'A.md - incoming\n  - nested detail\nB.md - new\n  - kept detail\n')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(after, before.replace(
            '- A.md - original\n', '- A.md - original\n- B.md - new\n  - kept detail\n'))
        self.assertTrue(result.stdout.endswith('1 added, 1 skipped\n'), result.stdout)

    def test_second_backfill_lands_after_the_last_rows_nested_detail(self):
        before = '## Session 1 - Fixture\n### Files Updated\nNone\n\n### Notes\nKeep\n'
        first = '- A.md - restructured:\n  - moved a section up\n\tcontinued line\n'
        result, after = self.run_helper(before, first)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(after, before.replace('None\n', first))
        result, after = self.run_helper(after, '- B.md - changed\n')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(after, before.replace('None\n', first + '- B.md - changed\n'))
        self.assertTrue(result.stdout.endswith('1 added, 0 skipped\n'), result.stdout)

    def test_placeholder_input_line_is_not_written_as_a_row(self):
        for existing in ('None\n', '- Z.md - original\n'):
            for placeholder in ('None', '- None', 'None.', 'None (nothing updated)'):
                with self.subTest(existing=existing, placeholder=placeholder):
                    before = ('## Session 1 - Fixture\n### Files Updated\n' + existing
                              + '\n### Notes\nKeep\n')
                    result, after = self.run_helper(before, placeholder + '\n')
                    self.assertEqual(result.returncode, 0, result.stdout)
                    self.assertEqual(after, before)
                    self.assertTrue(result.stdout.endswith('0 added, 0 skipped\n'), result.stdout)
                    result, after = self.run_helper(before, placeholder + '\nB.md - changed\n')
                    self.assertEqual(result.returncode, 0, result.stdout)
                    kept = existing if existing.startswith('- Z') else ''
                    self.assertEqual(after, '## Session 1 - Fixture\n### Files Updated\n' + kept
                                     + '- B.md - changed\n\n### Notes\nKeep\n')
                    self.assertTrue(result.stdout.endswith('1 added, 0 skipped\n'), result.stdout)

    def test_placeholder_with_only_skipped_rows_still_exits_three(self):
        before = '## Session 1 - Fixture\n### Files Updated\n- A.md - original\n\n### Notes\nKeep\n'
        result, after = self.run_helper(before, 'None\nA.md - incoming\n')
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertEqual(after, before)
        self.assertTrue(result.stdout.endswith('0 added, 1 skipped\n'), result.stdout)

    def test_filename_beginning_with_none_is_still_a_row(self):
        before = '## Session 1 - Fixture\n### Files Updated\n- Z.md - original\n\n### Notes\nKeep\n'
        result, after = self.run_helper(before, 'None.md - changed\nNonesuch Notes.md - changed\n')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(after, before.replace(
            '- Z.md - original\n',
            '- Z.md - original\n- None.md - changed\n- Nonesuch Notes.md - changed\n'))
        self.assertTrue(result.stdout.endswith('2 added, 0 skipped\n'), result.stdout)

    def test_row_whose_filename_begins_with_none_is_not_a_placeholder(self):
        for row in ('- Nonessential spending.md - updated', '- None.md - updated'):
            with self.subTest(row=row):
                before = '## Session 1 - Fixture\n### Files Updated\n' + row + '\n\n### Notes\nKeep\n'
                result, after = self.run_helper(before, '- A.md - new\n')
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(after, before.replace(row + '\n', row + '\n- A.md - new\n'))
        for placeholder in ('None', '- None.', '- None (nothing yet)', 'None\u2014nothing yet'):
            with self.subTest(placeholder=placeholder):
                before = '## Session 1 - Fixture\n### Files Updated\n' + placeholder + '\n\n### Notes\nKeep\n'
                result, after = self.run_helper(before, '- A.md - new\n')
                self.assertEqual(after, before.replace(placeholder, '- A.md - new'))

    def test_only_the_exact_vault_root_is_stripped_when_comparing_paths(self):
        vault = self.root / 'Vault'
        self.env['VAULT_PATH'] = str(vault)
        before = '## Session 1 - Fixture\n### Files Updated\n- README.md - original\n\n### Notes\nKeep\n'
        for other in (str(self.root / 'repos/Vault/README.md'), '04 Areas/Vault/README.md',
                      '~/repos/Vault/README.md'):
            with self.subTest(other=other):
                result, after = self.run_helper(before, '- ' + other + ' - edited\n')
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertIn('- ' + other + ' - edited\n', after)
        for same in (str(vault / 'README.md'), '~/Vault/README.md'):
            with self.subTest(same=same):
                self.assert_skipped(before, '- ' + same + ' - edited\n', same)

    def test_a_symlinked_vault_root_compares_equal_to_its_target(self):
        real, link = self.root / 'Vault', self.root / 'link'
        real.mkdir()
        link.symlink_to(real)
        before = '## Session 1 - Fixture\n### Files Updated\n- README.md - original\n\n### Notes\nKeep\n'
        for root, row in ((link, real), (link, link), (real, real)):
            with self.subTest(root=root.name, row=row.name):
                self.env['VAULT_PATH'] = str(root)
                same = str(row / 'README.md')
                self.assert_skipped(before, '- ' + same + ' - edited\n', same)

    def test_crlf_paths_only_row_is_deduplicated(self):
        for section in ('Files Updated', 'Files Created'):
            with self.subTest(section=section):
                before = ('## Session 1 - Fixture\n### ' + section + '\n- A.md\n\n'
                          '### Pickup Context\nKeep\n')
                result, after = self.run_crlf(before, '- A.md\n')
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                self.assertEqual(after, before)

    def test_rows_inserted_into_a_crlf_log_end_in_crlf(self):
        for body in ('### Files Updated\n- B.md - x\n\n', '### Files Updated\nNone\n\n', ''):
            with self.subTest(body=body):
                before = '## Session 1 - Fixture\n' + body + '### Pickup Context\nKeep\n'
                result, _ = self.run_crlf(before, '- C.md\n- D.md\n')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                raw = self.log.read_bytes()
                self.assertIn(b'- C.md\r\n- D.md\r\n', raw)
                self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'), raw)
                self.assertNotIn(b'\r\r', raw)

    def test_missing_session_fails_without_mutation(self):
        before = '## Session 1 - Fixture\n### Files Updated\nNone\n'
        result, after = self.run_helper(before, '- A.md\n', '999')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(after, before)
        self.assertIn('Could not find Session 999 heading', result.stdout)

    def test_empty_input_remains_successful_noop(self):
        before = '## Session 1 - Fixture\n### Files Updated\nNone\n'
        result, after = self.run_helper(before, '')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(after, before)
        self.assertIn('No file list provided on stdin', result.stdout)

    def on_disk(self, path):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('fixture\n')

    def test_separator_bearing_path_on_disk_is_deduplicated_by_longest_existing_prefix(self):
        # Rows whose unquoted path contains " - " and exists on disk: the first
        # or extension-anchored split truncates it; the disk settles it.
        for path in ('Note - with dash.md', 'tools/check - release', 'A.md'):
            self.on_disk(path)
        cases = (('Note - with dash.md', '- Note - with dash.md - original', '- Note - with dash.md - again'),
                 ('tools/check - release', '- tools/check - release - original', '- tools/check - release - again'),
                 ('tools/check - release', '- `tools/check - release` - original', '- tools/check - release - again'),
                 ('tools/check - release', '- tools/check - release - original', '- `tools/check - release` - again'),
                 ('A.md', '- A.md - original', '- A.md - changed foo.md - and more'))
        for path, existing, incoming in cases:
            with self.subTest(path=path, existing=existing, incoming=incoming):
                before = '## Session 1 - Fixture\n### Files Updated\n' + existing + '\n\n### Notes\nKeep\n'
                self.assert_skipped(before, incoming + '\n', path)

    def test_separator_bearing_path_on_disk_is_backticked_when_written(self):
        for path in ('Note - with dash.md', 'tools/check - release'):
            self.on_disk(path)
        before = '## Session 1 - Fixture\n### Files Updated\nNone\n\n### Notes\nKeep\n'
        incoming = ('- Note - with dash.md - restructured\n  - nested detail\n'
                    '- tools/check - release\n- `tools/check - release` - already quoted\n'
                    '- Absent - draft.md - not on disk\n- plain.md - changed\n')
        result, after = self.run_helper(before, incoming)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(after, before.replace(
            'None\n',
            '- `Note - with dash.md` - restructured\n  - nested detail\n'
            '- `tools/check - release`\n'
            '- Absent - draft.md - not on disk\n- plain.md - changed\n'))
        self.assertTrue(result.stdout.endswith('4 added, 1 skipped\n'), result.stdout)

    def test_extensionless_file_does_not_claim_a_longer_file_shaped_row(self):
        # "tools/check" exists; "tools/check - release.md" is gone. The row is
        # the longer, file-shaped name, not a truncation at the existing prefix.
        self.on_disk('tools/check')
        before = '## Session 1 - Fixture\n### Files Updated\n- tools/check - original\n\n### Notes\nKeep\n'
        result, after = self.run_helper(before, '- tools/check - release.md - note\n')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(after, before.replace(
            '- tools/check - original\n', '- tools/check - original\n- tools/check - release.md - note\n'))
        self.assertTrue(result.stdout.endswith('1 added, 0 skipped\n'), result.stdout)
        # The same row listed already is still a duplicate of itself.
        before = '## Session 1 - Fixture\n### Files Updated\n- tools/check - release.md - original\n\n### Notes\nKeep\n'
        self.assert_skipped(before, '- tools/check - release.md - note\n', 'tools/check - release.md')
        # Control: a row naming the extensionless file itself still resolves to it.
        before = '## Session 1 - Fixture\n### Files Updated\n- tools/check - original\n\n### Notes\nKeep\n'
        self.assert_skipped(before, '- tools/check - again\n', 'tools/check')

    def test_directory_prefix_does_not_claim_a_separator_bearing_row(self):
        (self.root / 'docs').mkdir()
        before = '## Session 1 - Fixture\n### Files Updated\n- docs - notes.md - original\n\n### Notes\nKeep\n'
        result, after = self.run_helper(before, '- docs - notes.md - again\n')
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertIn('skipped (already listed in Created/Updated): docs - notes.md', result.stdout)

if __name__ == '__main__':
    unittest.main()
