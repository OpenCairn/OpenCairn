"""Exercise the actual Step 13a commands in both weekly hygiene renderings."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WEEKLY = ('.claude/commands/weekly-hygiene.md', 'codex/skills/weekly-hygiene/SKILL.md')


def tree_hash(root):
    entries = [(str(p.relative_to(root)), p.stat().st_mode, p.stat().st_mtime_ns,
                hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
               for p in sorted(root.rglob('*'))]
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()


class PendingFlagsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name).resolve() / 'Example Vault'
        self.pending = self.vault / '07 System/.Provenance/pending'
        scripts = self.vault / '.claude/scripts'
        scripts.mkdir(parents=True)
        shutil.copy(ROOT / '.claude/scripts/provenance-pending.py', scripts)

    def flag(self, day, tag, *, recorded=None):
        self.pending.mkdir(parents=True, exist_ok=True)
        path = self.pending / f'{day}-{tag}.md'
        path.write_text(f'---\ndate: {recorded or day}\ntag: {tag}\n---\n\n'
                        '## Work Products\n- 03 Projects/Example.md\n\n## Hashed Immediately\n')
        return path

    def check_selection(self, review, earlier=(), same_day=(), held=None, directory='present',
                        error=None):
        expected = {'review_date': review, 'directory': directory,
                    'earlier': sorted(map(str, earlier)), 'same_day': sorted(map(str, same_day)),
                    'held': {str(p): reason for p, reason in (held or {}).items()}}
        for source in WEEKLY:
            with self.subTest(source=source, review=review):
                text = (ROOT / source).read_text(encoding='utf-8')
                section = text.split('**13a.')[1].split('**13b.')[0]
                block, = re.findall(r'```bash\n(.*?)```', section, re.S)
                command = block.replace('{VAULT}', str(self.vault))
                command = command.replace('<local review date YYYY-MM-DD>', review)
                before = tree_hash(self.vault)
                result = subprocess.run(['bash', '-c', command], text=True,
                                        capture_output=True, timeout=10)
                self.assertEqual(tree_hash(self.vault), before)
                if error:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, '')
                    self.assertIn(error, result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, '')
                    self.assertEqual(json.loads(result.stdout), expected)

    def test_year_boundary_multiple_tags_and_inverted_mtimes(self):
        old = [self.flag('2024-12-31', tag) for tag in ('alpha', 'beta-0123456789abcdef')]
        today = [self.flag('2025-01-01', tag) for tag in ('gamma', 'delta')]
        future = self.flag('2025-01-02', 'epsilon')
        for path in old:
            os.utime(path, (2000000000, 2000000000))
        for path in today + [future]:
            os.utime(path, (1000000000, 1000000000))
        self.check_selection('2025-01-01', old, today, {future: 'future date'})

    def test_leap_day_moves_from_pending_to_earlier(self):
        control = self.flag('2024-02-28', 'control')
        leap = self.flag('2024-02-29', 'leap')
        march = self.flag('2024-03-01', 'march')
        self.check_selection('2024-02-29', [control], [leap], {march: 'future date'})
        self.check_selection('2024-03-01', [control, leap], [march])

    def test_bad_flags_do_not_hide_an_older_control(self):
        control = self.flag('2023-01-01', 'control')
        unreadable = self.flag('2023-01-01', 'bad-encoding')
        unreadable.write_bytes(b'\xff')
        missing = self.flag('2023-01-01', 'missing')
        missing.write_text('---\ntag: Missing\n---\ndate: 2023-01-01\n## Work Products\n')
        conflict = self.flag('2023-01-01', 'conflict', recorded='2023-01-02')
        self.check_selection('2024-03-01', [control], held={
            unreadable: 'unreadable flag',
            missing: 'missing or duplicate frontmatter date',
            conflict: 'frontmatter date 2023-01-02 conflicts with filename date 2023-01-01',
            self.flag('2023-02-29', 'invalid'): 'invalid filename date (expected YYYY-MM-DD)',
            self.flag('2023-01-01', 'invalid', recorded='2023-02-29'):
                'invalid frontmatter date (expected YYYY-MM-DD)',
            self.flag('2023-01-01', 'duplicate', recorded='2023-01-01\ndate: 2023-01-02'):
                'missing or duplicate frontmatter date',
            self.flag('2023-1-1', 'short'): 'malformed flag filename',
        })

    def test_malformed_flags_are_held_even_with_valid_dates(self):
        control = self.flag('2024-01-01', 'control')
        broken = self.pending / '2024-01-01-broken.md'
        broken.write_text('date: 2024-01-01\n')
        empty = self.pending / '2024-01-01-empty.md'
        empty.write_text('---\ndate: 2024-01-01\ntag:  \n---\n## Work Products\n')
        incomplete = self.pending / '2024-01-01-incomplete.md'
        incomplete.write_text('---\ndate: 2024-01-01\ntag: Incomplete\n---\n')
        directory = self.pending / '2024-01-01-directory.md'
        directory.mkdir()
        self.check_selection('2024-01-02', [control], held={
            broken: 'missing or malformed frontmatter',
            empty: 'missing, duplicate or invalid tag',
            incomplete: 'missing or malformed Work Products section',
            directory: 'not a regular flag file',
        })

    def test_missing_then_empty_directory(self):
        self.check_selection('2024-03-01', directory='missing')
        self.pending.mkdir(parents=True)
        self.check_selection('2024-03-01')
        (self.pending / 'notes.txt').touch()
        (self.pending / '.editing.md').touch()
        self.check_selection('2024-03-01')

    def test_invalid_review_date_never_selects(self):
        self.flag('2022-01-01', 'old')
        for review in ('2023-02-29', '20240101', ''):
            self.check_selection(review, error='invalid review date (expected YYYY-MM-DD)')


if __name__ == '__main__':
    unittest.main()
