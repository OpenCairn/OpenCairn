"""Exercise the weekly review against isolated local histories. No model or live vault needed."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime

try:
    from session_isolation import isolate_session
except ImportError:
    from tests.session_isolation import isolate_session

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / '.claude/scripts/weekly-retro.py'
SID = '01234567-1111-2222-3333-abcdef123456'
STAMP = '2026-03-08T14:01:00Z'  # March 9 local, first current day


class WeeklyRetro(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = isolate_session(dict(os.environ, HOME=tmp.name, HYGIENE_TZ='Etc/GMT-10', TZ='UTC'),
                                   self.home / '.claude', 'fixture')
        self.codex = Path(self.env['CODEX_HOME'])

    def scan(self, *args):
        return subprocess.run([sys.executable, '-B', str(SCRIPT), '--until', '2026-03-15', *args],
                              env=self.env, cwd=self.home, capture_output=True, text=True,
                              check=True).stdout

    def claude(self, rows):
        path = Path(self.env['CLAUDE_CONFIG_DIR']) / 'projects' / 'workspace' / (SID + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(dict({'sessionId': SID, 'timestamp': STAMP}, **r)) + '\n'
                                for r in rows))
        os.utime(path, (0, 0))
        return path

    def test_claude_identity_dates_queued_and_rerun(self):
        query = dict(type='user', message={'content': 'we done?'})
        queued = dict(type='attachment', attachment=dict(type='queued_command', commandMode='prompt',
                                                          prompt='No, private-text'))
        file = self.claude([dict(query, timestamp='2026-03-08T13:59:00Z'), queued, queued,
                            dict(query, isMeta=True), dict(query, isSidechain=True),
                            dict(query, entrypoint='sdk-cli'), dict(query, origin={'kind':'agent'}),
                            dict(query, timestamp='2026-03-15T14:00:00Z')])
        before = file.read_bytes()
        out = self.scan()
        self.assertEqual(out, self.scan())
        self.assertEqual(before, file.read_bytes())
        self.assertIn('Sessions 1 -> 1', out)
        self.assertIn('correction: 0 -> 1 2026-03-09 ' + SID + ':2', out)
        self.assertNotIn('  completion:', out)
        self.assertNotIn('private-text', out)
        self.assertIn('Codex: missing', out)

    def test_claude_repetition_requires_distinct_calls_in_one_turn(self):
        msg = dict(type='user', message={'content':'read a file'})
        call = dict(type='assistant', message={'content':[
            dict(type='tool_use', name='Bash', input={'command':'secret-value'})]})
        self.claude([msg, call, call, msg, dict(call, uuid='1'), dict(call, uuid='1'), call])
        self.assertNotIn('  repeated-command:', self.scan())
        self.claude([msg, call, call, call])
        out = self.scan()
        self.assertIn('repeated-command: 0 -> 1', out)
        self.assertNotIn('secret-value', out)

    def test_codex_interactive_only_and_broken_neighbour(self):
        self.codex.mkdir(exist_ok=True, parents=True)
        with sqlite3.connect(self.codex / 'state_5.sqlite') as db:
            db.execute('create table threads (id,source)')
            db.executemany('insert into threads values (?,?)', [(SID, 'vscode'), ('worker', 'exec')])
        with sqlite3.connect(self.codex / 'thread_history_1.sqlite') as db:
            db.execute('create table thread_items (thread_id,created_at_ms,rollout_ordinal,item_type,item_json)')
            t = datetime.fromisoformat(STAMP.replace('Z','+00:00')).timestamp()*1000
            for sid in [SID, 'worker']:
                for idx, text in enumerate(['Do this','we done?','we done?',None,None,None]):
                    kind = 'userMessage' if text else 'commandExecution'
                    payload = {'content':[{'type':'text','text':text}]} if text else {'command':'touch forbidden'}
                    db.execute('insert into thread_items values (?,?,?,?,?)',
                               (sid, t, idx, kind, json.dumps(payload)))
        path = self.home / '.gemini/antigravity-cli/conversation_summaries.db'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'not sqlite')
        out = self.scan()
        self.assertIn('completion: 0 -> 1 2026-03-09 ' + SID + ':1', out)
        self.assertIn('repeated-command: 0 -> 1', out)
        self.assertIn('Antigravity-CLI: partial', out)
        self.assertFalse((self.home / 'forbidden').exists())
        self.assertNotIn('touch forbidden', out)

    def test_antigravity_index_multibyte_and_gaps(self):
        path = self.home / '.gemini/antigravity/conversation_summaries.db'
        path.parent.mkdir(parents=True)
        with sqlite3.connect(path) as db:
            db.execute('create table conversation_summaries (conversation_id,last_user_input_time,parent_conversation_id,source)')
            db.execute('create table conversations_fts (conversation_id,chunk_index,user_body,user_step_byte_offsets)')
            db.executemany("insert into conversation_summaries values (?,?,'','')",[(SID,STAMP),('missing',STAMP)])
            db.execute('insert into conversations_fts values (?,0,?,?)', (SID,'étude\nwe done?',b'[[0,0],[7,7]]'))
        out = self.scan()
        self.assertIn('1 unindexed', out)
        self.assertIn('completion: 0 -> 1 2026-03-09 ' + SID + ':7', out)
        self.assertNotIn('étude', out)
        self.assertNotIn(SID, self.scan('--examples','0'))

    def test_both_harnesses_run_even_with_empty_log(self):
        for skill in ['.claude/commands/weekly-hygiene.md','codex/skills/weekly-hygiene/SKILL.md']:
            text = (ROOT / skill).read_text()
            monitor = text.split('15. **Skill-Monitor Log Processing**')[1].split('16. **Write Hygiene Report**')[0]
            self.assertLess(monitor.index('weekly-retro.py'), monitor.index('Log missing or empty'))
            self.assertIn('Transcript failure scan (optional', monitor)
            self.assertIn('Never auto-apply', monitor)
            self.assertIn('- Fix follow-up:', text)


if __name__ == '__main__':
    unittest.main()
