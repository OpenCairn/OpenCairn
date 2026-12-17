"""Run Morning's documented conflict and weather blocks offline in both harnesses."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RENDERS = (ROOT / '.claude/commands/morning.md', ROOT / 'codex/skills/morning/SKILL.md')
BASH = shutil.which('bash')


def block(render, marker):
    blocks = re.findall(r'^```bash\n(.*?)^```', render.read_text(encoding='utf-8'), re.M | re.S)
    script, = (script for script in blocks if marker in script)
    return script


class ConflictTests(unittest.TestCase):
    def test_order(self):
        for render in RENDERS:
            with self.subTest(render=render):
                text = render.read_text(encoding='utf-8')
                steps = ['resolve-vault.sh', 'check-archive-layout.sh', block(render, 'sync-conflict-'),
                         'execute its **Catch-up mode**', '**Maintain the window', block(render, 'open-meteo'),
                         '**Active projects (read the root)']
                offsets = [text.index(step) for step in steps]
                self.assertEqual(offsets, sorted(offsets))

    def test_scan(self):
        copies = ['01 Now/This Week.sync-conflict-20280101-010101-ABC1234.md',
                  '06 Archive/Build (cOnFlIcTeD CoPy node 2028-01-01).md',
                  '03 Projects/Orphan.sync-conflict-20280101-020202-DEF5678.txt']
        controls = ['01 Now/This Week.md', '01 Now/.This Week (Conflicted copy node).md.lock', '06 Archive/Build.md', '.trash/old.sync-conflict-1.md',
                    '06 Archive/.stversions/Build (Conflicted copy node).md',
                    '.git/objects/cache.sync-conflict-2', '01 Now/regular.md']
        for render in RENDERS:
            with self.subTest(render=render), tempfile.TemporaryDirectory() as tmp:
                vault = Path(tmp) / 'Build notes'
                script = block(render, 'sync-conflict-').replace('{VAULT}', str(vault))

                def scan():
                    return subprocess.run([BASH, '-c', script], cwd=tmp, text=True,
                                          capture_output=True, timeout=10)

                def snapshot():
                    return {p.relative_to(vault): p.read_bytes() for p in vault.rglob('*') if p.is_file()}

                missing = scan()
                self.assertEqual(missing.returncode, 1)
                self.assertIn('Sync conflict scan incomplete', missing.stderr)
                self.assertIn(str(vault), missing.stderr)
                for new, expected in [(controls, []), (copies, copies)]:
                    for name in new:
                        path = vault / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(name.encode() + b'\r\n')
                    before = snapshot()
                    result = scan()
                    self.assertEqual((result.returncode, result.stderr), (0, ''))
                    self.assertCountEqual(result.stdout.splitlines(), [str(vault / p) for p in expected])
                    self.assertEqual(snapshot(), before)


# Record invalid calls separately so a broken invocation cannot pass as a silent timeout.
CURL = r'''#!/usr/bin/env python3
import json, os, sys
from urllib.parse import parse_qs, urlsplit

url = urlsplit(sys.argv[-1])
stage = {'geocoding-api.open-meteo.com/v1/search': 'geo',
         'api.open-meteo.com/v1/forecast': 'forecast'}.get(url.netloc + url.path)
args = ['-q', '-sf', '--connect-timeout', '3', '--max-time', '8']
if sys.argv[1:-1] != args or url.scheme != 'https' or not stage:
    stage = 'INVALID'
with open('calls', 'a') as log:
    print(json.dumps([stage, parse_qs(url.query)]), file=log)
if stage == 'INVALID':
    sys.exit(2)
print(os.environ[stage])
if stage == os.environ['timeout']:
    sys.exit(28)  # even a valid-looking body must be discarded
'''

CURRENT = 'temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation'
DAILY = 'temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code'
GEO = '{"results":[{"latitude":0,"longitude":0}]}'
FORECAST = {'current': dict.fromkeys(CURRENT.split(','), 0),
            'daily': {key: [0] * 7 for key in DAILY.split(',')}}
FORECAST['daily']['time'] = [f'2028-01-0{i}' for i in range(1, 8)]


class WeatherTests(unittest.TestCase):
    def check_weather(self, stages, *, update=False, timeout='', geo=GEO, forecast=json.dumps(FORECAST), known=False):
        for render in RENDERS:
            with self.subTest(render=render, timeout=timeout, known=known), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'python3').symlink_to(sys.executable)
                curl = root / 'curl'
                curl.write_text(CURL)
                curl.chmod(0o755)
                # No real curl on PATH. Use an existing banner as a spy for the prose write step.
                banner = root / 'banner'
                banner.write_bytes(b'previous forecast\n')
                env = dict(os.environ, PATH=tmp, geo=geo, forecast=forecast, timeout=timeout)
                script = block(render, 'open-meteo').replace("'CITY' 'TZ'", "'Build & Test' 'Etc/UTC'")
                if known:
                    script = script.replace("'celsius' '' ''", "'fahrenheit' '1' '-2'")
                probe = 'weather=$(\n' + script + """)
if [[ -n "$weather" ]]; then printf '%s' "$weather" > banner; fi
echo ACTIVE_PROJECTS
"""
                result = subprocess.run([BASH, '-eu', '-c', probe], env=env, cwd=tmp, text=True,
                                        capture_output=True, timeout=10)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, 'ACTIVE_PROJECTS\n', ''))
                calls = [json.loads(line) for line in (root / 'calls').read_text().splitlines()]
                self.assertEqual([stage for stage, query in calls], stages)
                for stage, query in calls:
                    expected = {'name': 'Build & Test', 'count': '1'}
                    if stage == 'forecast':
                        expected = dict(latitude='1' if known else '0', longitude='-2' if known else '0',
                                        daily=DAILY, current=CURRENT, timezone='Etc/UTC', forecast_days='7')
                        if known:
                            expected['temperature_unit'] = 'fahrenheit'
                    self.assertEqual(query, {k: [v] for k, v in expected.items()})
                if update:
                    self.assertEqual(json.loads(banner.read_bytes()), FORECAST)
                else:
                    self.assertEqual(banner.read_bytes(), b'previous forecast\n')

    def test_timeouts(self):
        self.check_weather(['geo'], timeout='geo')
        self.check_weather(['geo', 'forecast'], timeout='forecast')

    def test_incomplete_responses(self):
        self.check_weather(['geo'], geo='{"results":[]}')
        short = json.loads(json.dumps(FORECAST))
        short['daily']['weather_code'].pop()
        missing = dict(FORECAST, current=dict(FORECAST['current'], wind_speed_10m=None))
        for body in ('', '{', '{}', json.dumps(short), json.dumps(missing)):
            with self.subTest(body=body):
                self.check_weather(['geo', 'forecast'], forecast=body)

    def test_success(self):
        self.check_weather(['geo', 'forecast'], update=True)
        self.check_weather(['forecast'], known=True, update=True)


if __name__ == '__main__':
    unittest.main()
