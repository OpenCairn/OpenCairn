"""Synthetic bullet-normalisation checks for update-session-section.sh."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / '.claude/scripts/update-session-section.sh'
HEAD = '## Session 1 - Fixture\n\n### Summary\nDone\n\n'
TAIL = '\n### Pickup Context\nNone\n'


class UpdateSessionSectionBulletTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='section-fixture-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.log = self.root / 'log.md'
        self.env = {'PATH': os.defpath, 'HOME': str(self.root),
                    'VAULT_PATH': str(self.root),
                    'CLAUDE_CONFIG_DIR': str(self.root / 'config'),
                    'OPENCAIRN_SESSION_ID': 'synthetic-section'}

    def run_helper(self, before, incoming, section, *flags):
        self.log.write_text(before)
        result = subprocess.run(['bash', str(HELPER), str(self.log), '1', section, *flags],
                                input=incoming, text=True, capture_output=True,
                                env=self.env, cwd=self.root, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, '')
        return self.log.read_text()

    def test_file_list_rows_carry_exactly_one_bullet(self):
        shapes = ('A.md - changed', '- A.md - changed', '* A.md - changed',
                  '+ A.md - changed', '- - A.md - changed', '-\tA.md - changed')
        for section in ('Files Created', 'Files Updated', 'Files Deleted'):
            for existing in ('None\n', '', '- Z.md - original\n'):
                for flags in ((), ('--replace',)):
                    for shape in shapes:
                        with self.subTest(section=section, existing=existing,
                                          flags=flags, shape=shape):
                            before = HEAD + '### ' + section + '\n' + existing + TAIL
                            after = self.run_helper(before, shape + '\nB.md - later row\n',
                                                    section, *flags)
                            kept = existing if existing.startswith('- Z') and not flags else ''
                            self.assertEqual(after, HEAD + '### ' + section + '\n' + kept
                                             + '- A.md - changed\n- B.md - later row\n' + TAIL)

    def test_dash_led_filename_and_checkbox_rows_are_not_mangled(self):
        before = HEAD + '### Files Created\nNone\n' + TAIL
        after = self.run_helper(before, '-option.md - new\n- [x] B.md - done\n', 'Files Created')
        self.assertEqual(after, before.replace('None\n', '- -option.md - new\n- [x] B.md - done\n', 1))

    def test_none_placeholder_can_still_be_written(self):
        before = HEAD + '### Files Created\n- A.md - mistaken\n' + TAIL
        for placeholder in ('None', 'None.', 'None (nothing created)', 'None(nothing created)',
                            'None \u2014 nothing created', 'None\u2014nothing created',
                            'None - nothing created', '- None'):
            with self.subTest(placeholder=placeholder):
                after = self.run_helper(before, placeholder + '\n', 'Files Created', '--replace')
                self.assertEqual(after, HEAD + '### Files Created\n' + placeholder + '\n' + TAIL)

    def test_filename_beginning_with_none_is_a_row(self):
        before = HEAD + '### Files Updated\n- Z.md - original\n' + TAIL
        for row in ('Nonesuch Notes.md - changed', 'None.md - changed', 'Nonexistent/A.md',
                    'None-of-these.md - changed'):
            with self.subTest(row=row):
                after = self.run_helper(before, row + '\n', 'Files Updated', '--replace')
                self.assertEqual(after, HEAD + '### Files Updated\n- ' + row + '\n' + TAIL)

    def test_indented_lines_are_left_as_supplied(self):
        body = ('A.md - restructured:\n'
                '  - moved a section up\n'
                '    continued description line\n'
                '\t* tab-nested detail\n'
                '* B.md - star bullet\n'
                '  (also touched elsewhere)\n')
        written = ('- A.md - restructured:\n'
                   '  - moved a section up\n'
                   '    continued description line\n'
                   '\t* tab-nested detail\n'
                   '- B.md - star bullet\n'
                   '  (also touched elsewhere)\n')
        for section in ('Files Created', 'Files Updated', 'Files Deleted'):
            for existing in ('None\n', '- Z.md - original\n'):
                for flags in ((), ('--replace',)):
                    with self.subTest(section=section, existing=existing, flags=flags):
                        before = HEAD + '### ' + section + '\n' + existing + TAIL
                        after = self.run_helper(before, body, section, *flags)
                        kept = existing if existing.startswith('- Z') and not flags else ''
                        self.assertEqual(after, HEAD + '### ' + section + '\n' + kept
                                         + written + TAIL)

    def test_prose_sections_are_left_verbatim(self):
        before = HEAD + '### Files Created\nNone\n' + TAIL
        body = '\nFurther work: fixed the parser.\n  indented continuation\n* starred note\n'
        after = self.run_helper(before, body, 'Summary')
        self.assertEqual(after, before.replace('Done\n', 'Done\n' + body))
        pickup = '**For next session:** Continue\n  - nested detail\n'
        after = self.run_helper(before, pickup, 'Pickup Context', '--replace')
        self.assertEqual(after, before.replace('### Pickup Context\nNone\n',
                                               '### Pickup Context\n' + pickup + '\n'))

    def test_crlf_log_headings_match_exactly(self):
        before = HEAD + '### Files Updated\n- a.md - old\n' + TAIL
        for section, incoming, expected in (
                ('Summary', 'More.\n', before.replace('Done\n', 'Done\nMore.\n')),
                ('Files Updated', 'b.md - new\n', before.replace('- a.md - old\n', '- a.md - old\n- b.md - new\n')),
                ('Files Created', 'c.md - new\n', before.replace('### Pickup', '### Files Created\n- c.md - new\n\n### Pickup')),
                ('Pickup Context', 'Next.\n', before.replace('Context\nNone\n', 'Context\nNext.\n'))):
            with self.subTest(section=section):
                self.log.write_bytes(before.replace('\n', '\r\n').encode())
                result = subprocess.run(['bash', str(HELPER), str(self.log), '1', section],
                                        input=incoming, text=True, capture_output=True,
                                        env=self.env, cwd=self.root, timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.log.read_bytes().replace(b'\r\n', b'\n').decode(), expected)
        # Still exact: a longer heading is not the requested section.
        self.log.write_bytes((HEAD.replace('### Summary', '### Summary draft') + TAIL).replace('\n', '\r\n').encode())
        result = subprocess.run(['bash', str(HELPER), str(self.log), '1', 'Summary'], input='x\n',
                                text=True, capture_output=True, env=self.env, cwd=self.root, timeout=15)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Could not find '### Summary'", result.stdout)

    def test_locked_edit_separator_payload_is_refused_before_writing(self):
        before = HEAD + '### Files Updated\n- `a.md` - old\n' + TAIL
        for separator in ('========OPENCAIRN-LOCKED-EDIT-SEP========',
                          '  ====OPENCAIRN-LOCKED-EDIT-SEP======  '):
            for flags in ((), ('--replace',)):
                with self.subTest(separator=separator, flags=flags):
                    self.log.write_text(before)
                    result = subprocess.run(
                        ['bash', str(HELPER), str(self.log), '1', 'Files Updated', *flags],
                        input='- `a.md` - old\n' + separator + '\n- `a.md` - new\n',
                        text=True, capture_output=True, env=self.env, cwd=self.root, timeout=15)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn('stdin contains a locked-edit separator', result.stderr)
                    self.assertEqual(self.log.read_text(), before)
        # The token inside ordinary prose is not a separator line.
        after = self.run_helper(before, 'mentions OPENCAIRN-LOCKED-EDIT-SEP inline\n', 'Summary')
        self.assertIn('mentions OPENCAIRN-LOCKED-EDIT-SEP inline', after)


    def test_append_keeps_prose_that_merely_begins_with_none(self):
        for prose in ('None of the tests ran, but the fix landed.', 'Nonetheless it works.'):
            with self.subTest(prose=prose):
                before = HEAD.replace('Done', prose) + TAIL
                after = self.run_helper(before, 'More.\n', 'Summary')
                self.assertEqual(after, before.replace(prose, prose + '\nMore.'))
        before = HEAD + '### Files Created\nNone.md\n' + TAIL
        after = self.run_helper(before, 'A.md - new\n', 'Files Created')
        self.assertEqual(after, before.replace('None.md\n', 'None.md\n- A.md - new\n'))

    def test_append_still_replaces_a_none_placeholder(self):
        for placeholder in ('None', 'None.', 'None (nothing yet)', 'None(nothing yet)',
                            'None \u2014 nothing yet', 'None\u2014nothing yet'):
            for section in ('Summary', 'Files Created'):
                with self.subTest(placeholder=placeholder, section=section):
                    before = '## Session 1 - Fixture\n\n### ' + section + '\n' + placeholder + '\n' + TAIL
                    after = self.run_helper(before, '- A.md - new\n', section)
                    self.assertEqual(after, before.replace(placeholder + '\n', '- A.md - new\n', 1))
        before = HEAD + '### Files Created\nNone this session\n' + TAIL
        after = self.run_helper(before, 'A.md - new\n', 'Files Created')
        self.assertEqual(after, before.replace('None this session', '- A.md - new'))


if __name__ == '__main__':
    unittest.main()
