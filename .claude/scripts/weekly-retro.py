#!/usr/bin/env python3
"""Read local interactive history. Emit leads for Step 15, never message or command text."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import sqlite3
from zoneinfo import ZoneInfo

# Use the same queued-message and text conventions as the transcript export.
export = runpy.run_path(str(Path(__file__).with_name("export-session-transcripts.py")))

# Short replies are leads, including follow-ups that may be perfectly reasonable.
PATTERNS = {
    "completion": r"^(?:are )?we done[?! .]*$|^now what[?! .]*$",
    "clarity": r"\b(?:eli ?(?:5|20)|plain english|i.m lost|what do you mean|i don.t understand)\b",
    "handoff": r"\b(?:you do it|do it yourself|why (?:are you asking|can.t you)|just do it)\b",
    "delivery": r"\b(?:clipboard|copy (?:it|that) for me|open (?:it|that|the file))\b",
    "verification": r"\b(?:did you (?:actually )?(?:check|verify|read|test)|you (?:guessed|made that up)|check again)\b",
    "correction": r"^(?:no[, .!]|wrong\b|that.s (?:wrong|not)|you (?:missed|forgot)|i (?:already |specifically )?(?:said|asked|told you))",
}


def local_time(value, zone):
    return datetime.fromtimestamp(value, zone) if zone else datetime.fromtimestamp(value)


def epoch(stamp):
    return datetime.fromisoformat(stamp.replace('Z', '+00:00')).timestamp()


def readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True))


class Review:
    def __init__(self, until, zone):
        self.zone = zone
        self.split = until - timedelta(days=6)
        self.start = self.split - timedelta(days=7)
        self.end = until + timedelta(days=1)
        self.lo, self.hi = (datetime.combine(d, datetime.min.time(), zone).timestamp()
                            for d in (self.start, self.end))
        self.coverage = {}
        self.hits = defaultdict(dict)
        self.windows = defaultdict(set)
        self.turns = Counter()
        self.commands = defaultdict(Counter)

    def observe(self, source, sid, stamp, pos, kind, text):
        if not self.lo <= stamp < self.hi or not text:
            return
        day = local_time(stamp, self.zone).date()
        period = 'current' if day >= self.split else 'prior'
        key = (source, sid)
        self.windows[source, period].add(sid)
        labels = []
        if kind == 'command':
            # Repetition in a turn can also be polling, verification or expected iteration.
            digest = hashlib.sha256(text.encode()).digest()
            self.commands[key][digest] += 1
            if self.commands[key][digest] == 3:
                labels.append('repeated-command')
        else:
            self.turns[key] += 1
            if self.turns[key] > 1 and len(text) <= 500:
                labels = [name for name, pattern in PATTERNS.items()
                          if re.search(pattern, text.strip(), re.I)]
        for label in labels:
            # Evidence is a source-native locator. Never print untrusted text or file paths.
            if isinstance(pos, int) and re.fullmatch(r'[0-9a-fA-F-]{16,64}', sid):
                ref = f'{sid}:{pos}'
            else:
                ref = 'unrecognised session id'
            self.hits[source, period, label].setdefault(sid, (day.isoformat(), ref))

    def next_turn(self, key):
        self.commands.pop(key, None)

    def claude(self, root, source):
        files = sorted((root / 'projects').glob('*/*.jsonl'))
        if not files:
            return 'missing'
        bad = 0
        dates = [(self.start + timedelta(days=i)).isoformat().encode() for i in range(-1, 15)]
        nearby = re.compile(b'|'.join(dates))
        for path in files:
            sid = path.stem
            seen = set()
            with path.open('rb') as stream:
                for line, raw in enumerate(stream, 1):
                    # Fast prefilter on the recorded date, allowing for UTC/local day boundaries.
                    # Parse timestamps to decide inclusion. Never substitute the file's mtime.
                    if b'"timestamp"' not in raw or not nearby.search(raw):
                        continue
                    try:
                        item = json.loads(raw)
                        if (not item.get('timestamp') or item.get('isSidechain') or item.get('isMeta')
                                or item.get('isCompactSummary') or item.get('sessionId') != sid
                                or item.get('entrypoint') == 'sdk-cli'):
                            continue
                        ts = epoch(item['timestamp'])
                        if not self.lo <= ts < self.hi:
                            continue
                        uid = item.get('uuid')
                        if uid and uid in seen:
                            continue
                        if uid:
                            seen.add(uid)
                        content = (item.get('message') or {}).get('content', [])
                        prompt = export['queued_user_prompt'](item)
                        if item.get('type') == 'user' and (item.get('origin') or {}).get('kind', 'human') == 'human':
                            prompt = export['extract_text_from_content'](content).strip()
                        if prompt and not prompt.startswith(('<', '[Request interrupted', 'This session is being continued')):
                            self.next_turn((source, sid))
                            self.observe(source, sid, ts, line, 'user', prompt)
                        if item.get('type') == 'assistant' and isinstance(content, list):
                            for block in content:
                                if block.get('type') == 'tool_use' and block.get('name') == 'Bash':
                                    self.observe(source, sid, ts, line, 'command', block['input']['command'])
                    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
                        bad += 1
            self.next_turn((source, sid))
        return f'partial: {bad} malformed lines near window' if bad else 'main JSONL, line numbers'

    def codex(self, root, source):
        state, history = root / 'state_5.sqlite', root / 'thread_history_1.sqlite'
        if not (history.is_file() and state.is_file()):
            return 'missing local thread databases'
        with readonly(state) as db:
            db.execute('ATTACH DATABASE ? AS history', (history.resolve().as_uri() + '?mode=ro',))
            # Exclude exec jobs, subagents and non-interactive system messages.
            sql = """SELECT i.thread_id, i.created_at_ms, i.rollout_ordinal, i.item_type,
                CASE WHEN i.item_type='commandExecution' THEN json_extract(i.item_json,'$.command')
                ELSE json_extract(i.item_json,'$.content') END
                FROM history.thread_items i JOIN threads t ON t.id=i.thread_id
                WHERE t.source IN ('vscode','cli') AND i.created_at_ms>=? AND i.created_at_ms<?
                  AND i.item_type IN ('commandExecution','userMessage')
                ORDER BY i.thread_id, i.rollout_ordinal"""
            for sid, stamp, pos, kind, data in db.execute(sql, (self.lo * 1000, self.hi * 1000)):
                if kind == 'userMessage':
                    self.next_turn((source, sid))
                    text = export['extract_text_from_content'](json.loads(data)).strip()
                    self.observe(source, sid, stamp / 1000, pos, 'user', text)
                else:
                    self.observe(source, sid, stamp / 1000, pos, 'command', data)
        self.commands.clear()
        return 'interactive thread history, rollout ordinals'

    def antigravity(self, root, source):
        # The search index timestamps conversations, not individual messages.
        path = root / 'conversation_summaries.db'
        if not path.is_file():
            return 'missing index'
        gaps = 0
        with readonly(path) as db:
            sql = """SELECT conversation_id,last_user_input_time FROM conversation_summaries
                     WHERE parent_conversation_id='' AND source!='CORTEX_TRAJECTORY_SOURCE_CLI'
                     ORDER BY conversation_id"""
            for sid, stamp in db.execute(sql):
                if stamp.startswith('0001-'):
                    continue
                ts = epoch(stamp)
                if not self.lo <= ts < self.hi:
                    continue
                query = """SELECT user_body,user_step_byte_offsets FROM conversations_fts
                           WHERE conversation_id=? AND chunk_index>=0 ORDER BY chunk_index"""
                seen = set()
                for body, offsets in db.execute(query, (sid,)):
                    if not body:
                        continue
                    raw = body.encode()
                    bounds = json.loads(offsets)
                    for (step, start), (_, stop) in zip(bounds, bounds[1:] + [[None, len(raw)]]):
                        if not isinstance(step, int) or not 0 <= start <= stop <= len(raw):
                            raise ValueError('invalid step bounds')
                        if step in seen:
                            continue
                        seen.add(step)
                        self.observe(source, sid, ts, step, 'user', raw[start:stop].decode().strip())
                if not seen:
                    gaps += 1
        return f'index only, last input date, step numbers, {gaps} unindexed'

    def scan(self, home):
        for source, method, root in [
            ('Claude', self.claude, Path(os.environ.get('CLAUDE_CONFIG_DIR') or home / '.claude')),
            ('Codex', self.codex, Path(os.environ.get('CODEX_HOME') or home / '.codex')),
            ('Antigravity', self.antigravity, home / '.gemini/antigravity'),
            ('Antigravity-CLI', self.antigravity, home / '.gemini/antigravity-cli'),
        ]:
            try:
                status = method(root, source)
            except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
                status = f'partial: {type(exc).__name__}'
            self.coverage[source] = status

    def report(self, limit):
        print(f'Prior {self.start} to {self.split} (exclusive), current {self.split} to {self.end} (exclusive)')
        print('Distinct sessions prior -> current. Leads only. No output text or commands.')
        for source, status in self.coverage.items():
            print(f'{source}: {status}. Sessions {len(self.windows[source,"prior"])} -> {len(self.windows[source,"current"])}')
            for label in [*PATTERNS, 'repeated-command']:
                prior, now = (self.hits[source, p, label] for p in ('prior', 'current'))
                if now or prior:
                    refs = sorted(now.values(), reverse=True)
                    print(f'  {label}: {len(prior)} -> {len(now)}', *[f'{d} {ref}' for d, ref in refs[:limit]])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--until', type=date.fromisoformat, help='last local date, inclusive')
    parser.add_argument('--examples', type=int, default=3, help='current session pointers per signal')
    args = parser.parse_args()
    zone = ZoneInfo(os.environ['HYGIENE_TZ']) if os.environ.get('HYGIENE_TZ') else None
    review = Review(args.until or datetime.now(zone).date(), zone)
    review.scan(Path.home())
    review.report(args.examples)
