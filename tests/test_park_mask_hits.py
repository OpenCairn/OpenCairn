"""Secrets are masked before a park search saves or shows them. Every secret here is made up."""
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from tests.test_closeout_snippets import PARKS, ROOT, recipe, run_bash

SCRIPT = ROOT/'.claude/scripts/park-mask-hits.py'
spec = importlib.util.spec_from_file_location('park_mask_hits', SCRIPT)
hits = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hits)
MARK = hits.MARK


def run(data, *args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], input=data, capture_output=True, timeout=10)


class MaskTests(unittest.TestCase):
    def test_secrets_are_masked(self):
        for text, secret in (
                ('1PRK-AB12-CD34-EF56-GH78', 'AB12'), ('the code 1PRKAB12CD34 is old', 'AB12'),
                ('AB12-CD34-EF56-GH78-JK90', 'CD34'), ('Password: hunter2', 'hunter2'),
                ('- **Password:** correct horse battery', 'horse'), ('DB_PASSWORD=hunter2', 'hunter2'),
                ('| Wi-Fi password | hunter2 |', 'hunter2'), ('my password is hunter2, ok', 'hunter2'),
                ('PIN: 4821', '4821'), ('"api_key": "abc123"', 'abc123'), ('Passphrase (NAS): four plain words', 'plain'),
                ('ghp_' + 'a1B2' * 9, 'a1B2'), ('sk-proj-' + 'a1B2' * 9, 'a1B2'),
                ('https://me:hunter2@host/x', 'hunter2'), ('- `' + 'aB3/' * 10 + '`', 'aB3'),
                ('Authorization: Bearer DemoTicket123', 'DemoTicket'), ('password: $5Demo!', 'Demo'),
                ('redis://:Example7!@localhost', 'Example7'), ('api_key     = "Demo7!"', 'Demo7'),
                ('| Password: | Example7! |', 'Example7'), ('Passphrase is demo1 green forest', 'forest'),
                ('1prk-ab12-cd34-ef56-gh78', 'ab12'), ('ab12-cd34-ef56-gh78', 'cd34'),
                ('-----BEGIN OPENSSH PRIVATE KEY-----', 'OPENSSH')):
            with self.subTest(text=text):
                masked = hits.mask(text)
                self.assertIn(MARK, masked)
                self.assertNotIn(secret, masked)

    def test_ordinary_text_is_unchanged(self):
        for text in ('commit cf269deb2824e2039a9185983b76a2845ab7e3c5', '550E8400-E29B-41D4-A716-446655440000',
                     '-'.join(['ABCDEF2'] * 8), 'Password: [[Home Kit]]', 'export API_KEY=$KEY', 'password: op://a/b',
                     'the password is stored in 1Password', 'Pins: 3 cafes near the hotel', 'pin: the cafe',
                     'AI token use rose', 'replace the recovery code in January', 'QF15 BNE-LAX 2026-12-21',
                     'https://docs.example.com/d/1aB2cD3eF4gH5iJ6kL7mN8oP9qR0/edit', 'secretary: Anna', 'this-week-2026-plan-list', 'password: ${KEY}', ''):
            with self.subTest(text=text):
                self.assertEqual(hits.mask(text), text)

    def test_files_that_hold_secrets_are_masked_whole(self):
        for name in ('./a/1Password recovery code.txt', './.env', './x/id_ed25519', './Backup codes.md', './s/secrets.yaml',
                     './k.pem', './Backup-codes-example.txt', './Wi-Fi passwords.md'):
            self.assertEqual(hits.mask_record(f'{name}\x003:plain words\n'), f'{name}\x003:{MARK}\n', name)
        for name in ('./Five Secrets.md', './Password manager move.md', './Credentialing.md', './key.md'):
            self.assertIn('plain words', hits.mask_record(f'{name}\x003:plain words\n'), name)

    def test_records_without_line_numbers_still_use_the_file_name(self):
        for record in ('./.env:ATLAS_VALUE=plain', './.env\0ATLAS_VALUE=plain'):
            self.assertNotIn('plain', hits.mask_record(record))
        self.assertEqual(hits.mask_record('./note.md:plain words'), './note.md:plain words')

    def test_a_table_cell_is_masked_from_its_column_heading(self):
        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp)/'note.md'
            note.write_text('intro\n\n| Site | Password | Notes |\n|---|---|---|\n| Atlas | plainword | old |\n')
            row = hits.mask_record(f'{note}\x005:| Atlas | plainword | old |\n')
            self.assertEqual(row, f'{note}\x005:| Atlas | {MARK} | old |\n')
            rule = f'{note}\x004:|---|---|---|\n'
            self.assertEqual(hits.mask_record(rule), rule)
            note.write_text('| Secret | Value |\n|---|---|\n| Password | Example7! |\n')
            hits.file_lines.cache_clear()
            wide = Path(tmp)/'wide.md'
            wide.write_text('| URL | Username | Password |\n|---|---|---|\n|https://atlas.example:8443|alex@example.org|plainword|\n')
            self.assertEqual(hits.mask_record(f'{wide}\x003:|https://atlas.example:8443|alex@example.org|plainword|\n'),
                             f'{wide}\x003:|https://atlas.example:8443|alex@example.org| {MARK} |\n')
            self.assertNotIn('Example7', hits.mask_record(f'{note}\x003:| Password | Example7! |\n'))
            note.write_text('intro\n\n| Site | Password | Notes |\n|---|---|---|\n| Atlas | plainword | old |\n')
            result = run(b'5:| Atlas | plainword | old |\n', '--file', str(note))
            self.assertEqual(result.stdout.decode(), f'5:| Atlas | {MARK} | old |\n')

    def test_final_check_does_not_reprint_a_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'01 Now').mkdir()
            week = root/'01 Now/This Week.md'
            week.write_bytes(b'- [ ] Check [[Atlas|portal]], password: Example7!, renew Atlas\n'
                             b'- [ ] Atlas \x931PRK-AB12-CD34\x94\n')
            (root/'01 Now/Tickler.md').write_text('# Tickler\n')
            log = root/'log.md'
            log.write_text('## Session 1 - Fixture\n### Summary\nDone.\n### Files Created\nNone\n### Files Updated\nNone\n'
                           '### Pickup Context\n**For next session:** None\n**Project:** None\n')
            result = subprocess.run([str(ROOT/'.claude/scripts/park-verify.sh'), str(root), str(log), '1', '--ident', 'Atlas'],
                                    env={**os.environ, 'LC_ALL': 'C'},
                                    text=True, capture_output=True, timeout=60)
            self.assertIn("ident 'Atlas' has unchecked matches", result.stdout)
            self.assertIn(MARK, result.stdout)
            self.assertNotIn('Example7', result.stdout + result.stderr)
            self.assertNotIn('AB12', result.stdout + result.stderr)
            self.assertIn('\\x93', result.stdout)

    def test_framing_bytes_and_repeat_runs_survive(self):
        data = (b'./a\x001:PIN: 4821\r\n./b:c\x002:caf\xe9 \xff\n./d.md:7:password: x1\n'
                b'./e\x003:' + b'x' * 1_000_000 + b'\nbinary file matches\n./f\x009:last')
        first = run(data)
        self.assertEqual(first.returncode, 0, first.stderr)
        mark = MARK.encode()
        self.assertEqual(first.stdout, data.replace(b'4821', mark).replace(b'x1\n', mark + b'\n'))
        self.assertEqual(run(data).stdout, first.stdout)
        self.assertEqual(run(first.stdout).stdout, first.stdout)

    def test_needle_check_never_echoes(self):
        bad = run(b'1PRK-AB12-CD34', '--needle')
        self.assertEqual((bad.returncode, bad.stdout), (1, b''))
        self.assertNotIn(b'AB12', bad.stderr)
        self.assertEqual(run(b'1PRK', '--needle').returncode, 0)
        self.assertEqual(run(b'', '--wrong').returncode, 2)


class SearchBlockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = self.root/'vault/04 Areas'
        folder.mkdir(parents=True)
        (folder/'1Password recovery code.txt').write_text('1PRK-AB12-CD34-EF56\nJK90-LM12-NP34-QR56\n')
        (folder/'note.md').write_text('Delete the file with the 1PRK token\n')

    def search(self, script, tag, needle):
        return run_bash(script, self.root, NEEDLE=needle, MATCH_MODE='fixed',
                        RAW_OUT=str(self.root/f'{tag}.out'), RAW_ERR=str(self.root/f'{tag}.err'))

    def saved(self):
        return b''.join(p.read_bytes() for p in self.root.iterdir() if p.is_file())

    def test_a_prefix_search_never_saves_or_prints_the_code(self):
        for number, park in enumerate(PARKS):
            with self.subTest(park=park):
                result = self.search(recipe(park, 'LIVE SEARCH'), f'r{number}', '1PRK')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn(b'AB12', self.saved() + (result.stdout + result.stderr).encode())
                out = (self.root/f'r{number}.out').read_text()
                self.assertIn(f'1Password recovery code.txt\x001:{MARK}\n', out)
                self.assertIn('note.md\x001:Delete the file with the 1PRK token\n', out)

    def test_a_secret_needle_or_broken_filter_saves_nothing(self):
        script = recipe(PARKS[0], 'LIVE SEARCH')
        refused = self.search(script, 'needle', '1PRK-AB12-CD34')
        self.assertEqual(refused.returncode, 2)
        self.assertNotIn('AB12', refused.stdout + refused.stderr)
        self.assertEqual(self.saved(), b'')
        missing = self.search(script.replace('park-mask-hits.py', 'absent.py'), 'absent', '1PRK')
        self.assertEqual(missing.returncode, 2)
        self.assertIn('unmasked', missing.stderr)
        self.assertEqual(self.saved(), b'')
        broken = self.search(script.replace('| python3 "$MASK" >&3', '| python3 -c "raise SystemExit(1)" >&3'), 'broken', '1PRK')
        self.assertEqual(broken.returncode, 2)
        self.assertIn('masking failed', broken.stderr)
        self.assertNotIn(b'AB12', self.saved())

    def test_the_other_searches_mask_and_keep_their_status(self):
        for park in PARKS:
            text = park.read_text(encoding='utf-8')
            commands = [c for c in re.findall(r'`(\(set -o pipefail; rg [^`]+)`', text) if 'park-mask-hits' in c]
            self.assertEqual(len(commands), 3, park)
            for command in commands[1:2]:
                self.search(recipe(park, 'LIVE SEARCH'), f'setup-{park.parent.name}', 'absent')  # installs the filter
                for needle, status in (('1PRK', 0), ('no-such-name', 1)):
                    done = subprocess.run(['bash', '-c', command.replace('{VAULT}', str(self.root/'vault'))
                                           .replace('<distinctive name>', needle)],
                                          cwd=self.root/'vault', text=True, capture_output=True, timeout=20)
                    self.assertEqual(done.returncode, status, done.stderr)
                    self.assertNotIn('AB12', done.stdout)

    def test_a_failed_search_keeps_its_own_status(self):
        script = recipe(PARKS[0], 'LIVE SEARCH').replace('--max-filesize 2M', '--max-filesize nonsense')
        result = self.search(script, 'bad', '1PRK')
        self.assertEqual(result.returncode, 2)
        self.assertIn('exit_status: 2', result.stdout)


if __name__ == '__main__':
    unittest.main()
