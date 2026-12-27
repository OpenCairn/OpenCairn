#!/usr/bin/env python3
"""Export Claude Code and Codex CLI session JSONL files to readable markdown transcripts.

Extracts user messages and assistant text/tool-input content from JSONL session
files, including user messages queued while a turn was running (Claude Code
`queued_command` attachments, labelled "User, queued mid-turn"). Message times
are UTC and say so; session header times are UTC too. Skips tool results
(file contents, grep output, web scrapes) which are bulk noise. Produces one markdown file per day in the vault archive.
Days rewritten mask Luhn-valid payment numbers (13–19 digits) and matching
numeric fragments (6+ digits) in message bodies. This can mask unrelated IDs.
It does not scrub raw sessions, untouched days, backups or arbitrary secrets.

Sources: ~/.claude/projects/**/*.jsonl (Claude Code) and, when present,
~/.codex/sessions/**/*.jsonl (Codex CLI rollouts). Codex sessions are slugged
`codex-<id13>` and their assistant turns labelled **Codex**; in cwd-scoped mode
they are filtered to rollouts whose recorded cwd matches, mirroring the
per-project scoping of the Claude source. Codex `spawn_agent` payloads are
encrypted at rest in the rollout — only the task name is exportable.

Usage:
    export-session-transcripts.py <vault_path> [--days N] [--all-projects]
        [--verify-session HARNESS:SESSION_ID]

Options:
    --days N       Export sessions modified in the last N days (default: 7)
    --all-projects Export every Claude Code project and Codex rollout
    --verify-session claude:<session UUID> | codex:<rollout UUID>
                   After writing, read back the day file this source was
                   exported to and print one receipt line naming the file and
                   the exact heading; exit non-zero unless that section holds
                   this source's exact rendered body (a differing retained
                   body is reported as identity inconclusive);
                   exit 3 if the file changed after the write (rerun)
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections import defaultdict


def find_session_dir(allow_fallback=False):
    """Resolve the JSONL session directory for the current working directory.

    Returns (session_dir, encoded). session_dir is None when the cwd-encoded
    directory doesn't exist and fallback is disabled — the caller must then fail
    closed rather than export an arbitrary project's transcripts.
    """
    claude_dir = Path.home() / ".claude" / "projects"
    # The directory name is the CWD path with every non-alphanumeric replaced by -
    # e.g., /home/user -> -home-user
    cwd = os.getcwd()
    encoded = re.sub(r"[^A-Za-z0-9]", "-", cwd)
    session_dir = claude_dir / encoded
    if session_dir.exists():
        return session_dir, encoded

    # Fallback is OFF by default: returning an arbitrary project's transcripts here
    # silently exports the WRONG project, which /goodnight then hashes as provenance.
    # Only an explicit --fallback-any-project opts into that risk.
    if allow_fallback and claude_dir.is_dir():
        for d in sorted(claude_dir.iterdir()):
            if d.is_dir() and list(d.glob("*.jsonl")):
                return d, encoded
    return None, encoded


def all_session_dirs():
    """Every project dir containing JSONL — for the cross-project backstop sweep."""
    claude_dir = Path.home() / ".claude" / "projects"
    if not claude_dir.is_dir():
        return []
    return [d for d in sorted(claude_dir.iterdir()) if d.is_dir() and list(d.glob("*.jsonl"))]


def extract_text_from_content(content):
    """Extract readable text from a message content field."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    texts.append(block["text"])
                elif block.get("type") == "image":
                    texts.append("[image]")
        return "\n".join(texts)
    return ""


def extract_tool_inputs(content):
    """Extract tool use inputs that contain substantive written content."""
    if not isinstance(content, list):
        return []
    inputs = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        name = block.get("name", "")
        inp = block.get("input", {})

        # Write/Edit tool inputs contain content Claude wrote
        if name == "Write":
            path = inp.get("file_path", "unknown")
            content_text = inp.get("content", "")
            if len(content_text) > 2000:
                # Truncate very long file writes to keep transcripts manageable
                content_text = content_text[:2000] + f"\n[... {len(content_text)} chars total]"
            inputs.append(f"[Write → {path}]\n{content_text}")
        elif name == "Edit":
            path = inp.get("file_path", "unknown")
            old = inp.get("old_string", "")
            new = inp.get("new_string", "")
            if len(old) > 500:
                old = old[:500] + "..."
            if len(new) > 500:
                new = new[:500] + "..."
            inputs.append(f"[Edit → {path}]\n- {old}\n+ {new}")
        elif name == "Agent":
            prompt = inp.get("prompt", "")
            desc = inp.get("description", "")
            if len(prompt) > 300:
                prompt = prompt[:300] + "..."
            inputs.append(f"[Agent: {desc}]\n{prompt}")

    return inputs


def codex_session_files():
    """Codex CLI rollout files, or [] when Codex isn't installed/used."""
    codex_dir = Path.home() / ".codex" / "sessions"
    if not codex_dir.is_dir():
        return []
    return sorted(codex_dir.rglob("rollout-*.jsonl"), key=lambda p: p.stat().st_mtime)


def codex_meta(jsonl_path):
    """(session_id, cwd) from a rollout's session_meta line, or (None, None)."""
    try:
        with open(jsonl_path) as f:
            for line in f:
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if data.get("type") == "session_meta":
                    p = data.get("payload", {})
                    return p.get("session_id") or p.get("id"), p.get("cwd")
                break  # session_meta is the first line; don't scan the file
    except (OSError, IOError):
        pass
    return None, None


def _codex_block_text(content):
    """Join text out of a Codex message content list (input_text/output_text/text)."""
    if isinstance(content, str):
        return content
    texts = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                texts.append(block["text"])
    return "\n".join(texts)


def parse_codex_session(jsonl_path):
    """Parse a Codex rollout into (role, text, ts) tuples.

    User turns come from event_msg/user_message in CLI rollouts, or explicitly
    tagged user.text response items in current app rollouts. Untagged user
    response items and context/skill injections are excluded. Assistant text
    comes from response_item messages;
    tool calls (exec / apply_patch / collaboration.*) are rendered truncated,
    matching the Claude source's Write/Edit/Agent treatment. Tool outputs,
    reasoning, and token/world-state bookkeeping are skipped as bulk noise.
    """
    messages = []
    try:
        with open(jsonl_path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = data.get("timestamp", "")
                dtype = data.get("type")
                payload = data.get("payload", {}) or {}
                ptype = payload.get("type")

                if dtype == "event_msg" and ptype == "user_message":
                    text = payload.get("message")
                    if isinstance(text, str) and text.strip():
                        messages.append(("user", text.strip(), ts))
                elif dtype == "response_item" and ptype == "message":
                    role = payload.get("role")
                    if role == "assistant":
                        text = _codex_block_text(payload.get("content"))
                        if text.strip():
                            messages.append(("codex", text.strip(), ts))
                    elif role == "user":
                        # Current app rollouts tag actual user input explicitly;
                        # context and selected-skill injections have other kinds.
                        metadata = payload.get("internal_chat_message_metadata_passthrough") or {}
                        kinds = metadata.get("content_item_kinds", [])
                        content = payload.get("content", [])
                        if isinstance(content, list):
                            text = _codex_block_text([
                                block for block, kind in zip(content, kinds)
                                if kind == "user.text"
                            ])
                            if text.strip():
                                messages.append(("user", text.strip(), ts))
                elif dtype == "response_item" and ptype in ("function_call", "custom_tool_call"):
                    name = payload.get("name", "?")
                    args = payload.get("arguments") or payload.get("input") or ""
                    if not isinstance(args, str):
                        args = json.dumps(args)
                    if name == "spawn_agent":
                        # message payload is encrypted at rest — render the task name only
                        m = re.search(r'"task_name"\s*:\s*"([^"]*)"', args)
                        rendered = f"[spawn_agent: {m.group(1) if m else '?'}]"
                    else:
                        if len(args) > 2000:
                            args = args[:2000] + f"\n[... {len(args)} chars total]"
                        rendered = f"[{name}]\n{args}"
                    messages.append(("codex", rendered, ts))
    except (OSError, IOError) as e:
        print(f"Warning: Could not read {jsonl_path}: {e}", file=sys.stderr)
    return messages


def queued_user_prompt(data):
    """Text of a human message queued mid-turn, or None.

    Claude Code records a message typed while a turn is running as an
    `attachment` of type `queued_command`, not as a `user` record. Only
    human-origin prompts are user turns: task notifications, peer-session
    messages and coordinator messages to subagents share the attachment type.
    """
    if data.get("type") != "attachment":
        return None
    att = data.get("attachment") or {}
    if att.get("type") != "queued_command" or att.get("commandMode") != "prompt":
        return None
    if (att.get("origin") or {}).get("kind", "human") != "human":
        return None
    text = extract_text_from_content(att.get("prompt", ""))
    return text.strip() or None


def parse_session(jsonl_path):
    """Parse a JSONL session file into a list of (role, text, timestamp) tuples."""
    messages = []
    try:
        with open(jsonl_path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue

                msg_type = data.get("type")
                queued = queued_user_prompt(data)
                if queued:
                    ts = data.get("timestamp") or (data.get("attachment") or {}).get("timestamp", "")
                    messages.append(("user_queued", queued, ts))
                    continue
                if msg_type not in ("user", "assistant"):
                    continue

                message = data.get("message", {})
                content = message.get("content", "")
                timestamp = data.get("timestamp", "")

                if msg_type == "user":
                    text = extract_text_from_content(content)
                    if text.strip():
                        messages.append(("user", text.strip(), timestamp))
                elif msg_type == "assistant":
                    text = extract_text_from_content(content)
                    tool_inputs = extract_tool_inputs(content)
                    combined = []
                    if text.strip():
                        combined.append(text.strip())
                    for ti in tool_inputs:
                        combined.append(ti)
                    if combined:
                        messages.append(("assistant", "\n\n".join(combined), timestamp))
    except (OSError, IOError) as e:
        print(f"Warning: Could not read {jsonl_path}: {e}", file=sys.stderr)
    return messages


def get_session_slug(jsonl_path):
    """Try to extract session slug from the first few lines."""
    try:
        with open(jsonl_path) as f:
            for line in f:
                try:
                    data = json.loads(line)
                    slug = data.get("slug")
                    if slug:
                        return slug
                except json.JSONDecodeError:
                    continue
    except (OSError, IOError):
        pass
    return jsonl_path.stem[:8]


def utc_hhmm(ts):
    """HH:MM in UTC for a session header; "unknown" when ts does not parse."""
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return "unknown"
    if dt.tzinfo is None:  # harness timestamps are UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%H:%M")


def format_session(messages, slug, session_start):
    """Format a parsed session into markdown."""
    if not messages:
        return ""

    lines = [f"### {slug} ({session_start})\n"]
    for role, text, ts in messages:
        time_str = ""
        if ts:
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                if dt.tzinfo is None:  # harness timestamps are UTC
                    dt = dt.replace(tzinfo=timezone.utc)
                time_str = f" ({dt.astimezone(timezone.utc).strftime('%H:%M')} UTC)"
            except (ValueError, AttributeError):
                pass

        label = {
            "user": "User",
            "user_queued": "User, queued mid-turn",
            "codex": "Codex",
        }.get(role, "Claude")
        lines.append(f"**{label}{time_str}:**\n{text}\n")

    return "\n".join(lines)


SESSION_HDR = re.compile(r'^### (\S+) \((\d{2}:\d{2}|unknown)\)\s*\n')
SEPARATOR = "\n---\n\n"


# A writer separator is `SEPARATOR` immediately followed by the next session's
# header (same grammar as SESSION_HDR) or by end of file. A separator followed
# by anything else is body text.
SESSION_BOUNDARY = re.compile(
    re.escape(SEPARATOR) + r"(?=### \S+ \((?:\d{2}:\d{2}|unknown)\)\s*\n|\s*\Z)"
)


def parse_exported_text(text):
    """Split exported transcript text into {(slug, start): body}.

    Inverse of format_session() + the day-file writer.

    Splits only on a `SEPARATOR` that is directly followed by a session header
    or end of file (SESSION_BOUNDARY), never on header lines alone and never on
    a separator that merely occurs inside a body. Transcript bodies routinely
    contain `---` (horizontal rules, quoted day files), and a message that ends
    in `---` places a body separator right before the writer's own; splitting
    on every separator fused the next session into that body and dropped it as
    a session. A body quoting `---` followed by a header-shaped line at column 0
    can still split; that pre-dates this parser.

    Preserve body suffixes: a real Write-tool payload can end in the same
    horizontal-rule bytes as old writer residue. Repair residue only during
    merging when a fresh source body proves the retained prefix unchanged.

    Keyed on (slug, start) rather than slug alone. Claude Code reuses a slug
    across a parent/child session split, so two genuinely distinct sessions can
    share one — keying on slug silently collapses them and drops a session.
    """
    out = {}
    for chunk in SESSION_BOUNDARY.split(text):
        m = SESSION_HDR.match(chunk)
        if not m:
            continue  # file preamble, or the empty tail after the final separator
        key = (m.group(1), m.group(2))
        body = chunk[m.end():].rstrip()
        if key not in out or len(body) > len(out[key]):
            out[key] = body
    return out


def read_exported_snapshot(md_path):
    """Read one exact day-file snapshot as (parsed sessions, CAS token).

    Parsing and hashing the same byte read matters: hashing a second read could
    approve an overwrite based on stale parsed content if another exporter wrote
    between the two reads. Errors other than a missing target fail closed.
    """
    try:
        raw = md_path.read_bytes()
    except FileNotFoundError:
        return {}, "MISSING"
    text = raw.decode("utf-8", errors="replace")
    return parse_exported_text(text), hashlib.sha256(raw).hexdigest()


def render_day_file(date_str, merged):
    """Render one canonical day file from a merged session mapping."""
    content = f"# Session Transcripts — {date_str}\n\n"
    content += "Auto-exported from `~/.claude/projects/` and `~/.codex/sessions/` JSONL files. Times are UTC.\n\n---\n\n"
    for (slug, start_time), body in sorted(merged.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        content += f"### {slug} ({start_time})\n{body}\n---\n\n"
    return content


def session_identity(slug, start_time):
    """Codex filename slugs name one rollout; Claude slugs can name splits."""
    return (slug, None) if slug.startswith("codex-") else (slug, start_time)


def source_backed_body(existing, incoming):
    """Repair only separator suffixes beyond a complete matching source body."""
    previous, current = existing.strip(), incoming.strip()
    if current and previous.startswith(current):
        suffix = previous[len(current):]
        if suffix and re.fullmatch(r"(?:\n+---\n*)+", suffix):
            return incoming
    return existing


# A copy may use spaces or hyphens, and another message may quote just
# a search fragment. Try whole groups so an adjacent date can't hide a card.
_NUMBER_CHAIN = re.compile(r'(?<![0-9])[0-9]+(?:[ \t\u00a0\u202f-][0-9]+)*')


def numeric_spans(text, minimum):
    for chain in _NUMBER_CHAIN.finditer(text):
        if len(chain[0]) < minimum:
            continue
        groups = list(re.finditer('[0-9]+', chain[0]))
        for i, first in enumerate(groups):
            digits = ''
            for j in range(i, len(groups)):
                digits += groups[j][0]
                if len(digits) > 19:
                    break
                if len(digits) >= minimum:
                    yield chain.start() + first.start(), chain.start() + groups[j].end(), digits


def card_numbers(text):
    for _, _, digits in numeric_spans(text, 13):
        total = 0
        for i, digit in enumerate(reversed(digits)):
            value = int(digit) * (2 if i % 2 else 1)
            total += value - 9 if value > 9 else value
        if total % 10 == 0:
            yield digits


def mask_cards(text, numbers):
    """Mask full numbers and matching fragments, coalescing overlapping spans."""
    if not numbers:
        return text
    chunks, end = [], 0
    for start, stop, digits in numeric_spans(text, 6):
        if stop <= end or not any(digits in number for number in numbers):
            continue
        if start >= end:
            chunks.extend((text[end:start], '[card]'))
        end = stop
    return ''.join([*chunks, text[end:]])


def write_day_locked(output_file, date_str, sessions, locked_edit, attempts=5, capture=None):
    """Merge and atomically replace one day file under its canonical lock.

    locked-edit's whole-file mode compares the snapshot hash while holding the
    lock. Exit 2 means a concurrent exporter won after our read, so re-read,
    re-merge, and retry instead of clobbering its sessions.

    `capture` (a dict, for --verify-session) receives the installed attempt's
    merged mapping and exact content bytes.
    """
    incoming_keys = {session_identity(slug, start_time) for start_time, slug, _body in sessions}

    for attempt in range(attempts):
        merged, expected = read_exported_snapshot(output_file)
        # Discover sensitive spans before dropping any copy, including on CAS retries.
        numbers = {n for slug, start in merged for n in card_numbers(merged[slug, start])}
        numbers.update(n for _, _, body in sessions for n in card_numbers(body))
        on_disk_keys = {session_identity(slug, start) for slug, start in merged}

        for start_time, slug, body in sessions:
            key = (slug, start_time)
            identity = session_identity(slug, start_time)
            prior_keys = [old for old in merged if session_identity(*old) == identity]
            retained = [source_backed_body(merged[old], body) for old in prior_keys]
            # Prompt recovery can move a Codex header to an earlier minute.
            # Coalesce that rollout without weakening Claude split preservation
            # or replacing a richer retained body with a shortened source.
            richest = max([body, *retained], key=len)
            for old in prior_keys:
                del merged[old]
            merged[key] = richest

        # Keep source identity comparisons on originals. Only masked bytes may reach the writer.
        safe = {key: mask_cards(body, numbers) for key, body in merged.items()}
        content = render_day_file(date_str, safe).encode("utf-8")
        result = subprocess.run(
            ["bash", str(locked_edit), str(output_file), "--replace-whole", expected],
            input=content,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if result.returncode == 0:
            if capture is not None:
                capture["merged"], capture["content"] = merged, content
            return len(on_disk_keys - incoming_keys)
        if result.returncode == 2 and attempt + 1 < attempts:
            continue

        detail = result.stderr.decode("utf-8", errors="replace").strip()
        if not detail:
            detail = f"locked-edit.sh exited {result.returncode}"
        raise RuntimeError(f"could not install {output_file}: {detail}")

    raise RuntimeError(f"could not install {output_file}: concurrent updates did not settle")


def verify_session_arg(value):
    """Parse HARNESS:SESSION_ID for --verify-session."""
    harness, _, sid = value.partition(":")
    if harness not in ("claude", "codex") or not sid or "/" in sid:
        raise argparse.ArgumentTypeError(
            f"expected claude:<session UUID> or codex:<rollout UUID>, got {value!r}"
        )
    return harness, sid


def body_is_source_slot(stored, produced):
    """True when the merged slot holds exactly this source's rendered body.

    Only writer whitespace (leading/trailing) is normalised. A longer or
    different retained body under the same heading carries no provenance: it
    may be this session's older export or a pruned different source.
    """
    produced = produced.strip()
    return bool(produced) and stored.strip() == produced


def finish_verify(label, heading, day_file, written):
    """Receipt when the day file still holds the exact bytes this run wrote.

    Returns 0 (receipt printed) or 3 (inconclusive: the file changed after the
    write, so the verified slot may no longer be what is on disk).
    """
    try:
        on_disk = day_file.read_bytes()
    except OSError:
        on_disk = None
    if on_disk != written:
        print(
            f"Error: export not verified for {label}: inconclusive: day file changed after "
            f"write (concurrent update?) — rerun: {day_file}",
            file=sys.stderr,
        )
        return 3
    print(f"Export verified: {label} | {day_file} | {heading}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vault_path", type=Path)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--all-projects", action="store_true")
    parser.add_argument("--fallback-any-project", action="store_true")
    parser.add_argument("--verify-session", type=verify_session_arg, metavar="HARNESS:SESSION_ID")
    args = parser.parse_args()
    verify = args.verify_session
    verified = None  # (date_str, slug, start_time, body) once the verified source is queued
    queued_sources = []  # (source path, date_str, slug, start_time, body) per queued session

    vault_path = args.vault_path
    locked_edit = Path(__file__).with_name("locked-edit.sh")
    migration_helper = Path(__file__).with_name("archive-namespace-migration.py")
    if not locked_edit.is_file():
        print(f"Error: locking wrapper not found beside exporter: {locked_edit}", file=sys.stderr)
        sys.exit(1)
    if not migration_helper.is_file():
        print(f"Error: archive helper not found beside exporter: {migration_helper}", file=sys.stderr)
        sys.exit(1)
    archive = subprocess.run(
        [sys.executable, str(migration_helper), "archive-root", "--write", str(vault_path)],
        text=True,
        capture_output=True,
        check=False,
    )
    archive_root = archive.stdout.strip()
    if archive.returncode != 0 or archive_root not in {
        "06 Archive/Claude",
        "06 Archive/OpenCairn",
    }:
        detail = archive.stderr.strip() or "archive helper returned an invalid root"
        print(f"Error: {detail}", file=sys.stderr)
        sys.exit(1)
    days = args.days
    all_projects = args.all_projects
    allow_fallback = args.fallback_any_project
    codex_files = codex_session_files()

    if all_projects:
        scan_dirs = all_session_dirs()
        if not scan_dirs and not codex_files:
            print("Error: no session JSONL under ~/.claude/projects/ or ~/.codex/sessions/", file=sys.stderr)
            sys.exit(1)
        print(
            f"Session sources: {len(scan_dirs)} Claude project(s), "
            f"{len(codex_files)} Codex rollout(s) (--all-projects sweep)"
        )
    else:
        session_dir, encoded = find_session_dir(allow_fallback=allow_fallback)
        if not session_dir:
            has_scoped_codex = any(codex_meta(path)[1] == os.getcwd() for path in codex_files)
            if not has_scoped_codex:
                print(f"Error: no session source for this cwd. Expected ~/.claude/projects/{encoded}", file=sys.stderr)
                print("  cwd may have drifted, or this project has no sessions. Re-run from the session's", file=sys.stderr)
                print("  launch directory, or pass --all-projects (backstop) / --fallback-any-project (may be wrong).", file=sys.stderr)
                sys.exit(1)
            print(f"Session source: Codex rollouts for {os.getcwd()}")
            scan_dirs = []
        else:
            print(f"Session directory: {session_dir}")  # attestation — confirm this is the expected project
            scan_dirs = [session_dir]

    # Dot-prefixed so Obsidian's metadata indexer ignores this tree: verbatim
    # transcripts are the bulk of vault markdown and a full-vault cold index of
    # them overflows Electron/V8's ~4GB heap cap (renderer OOM crash-loop). They
    # stay on disk (still synced, provenance-hashable), just unindexed. Whether
    # they are also version-controlled is a per-vault .gitignore decision — do not
    # assume git is available as a recovery path; the merge below is the guarantee.
    output_dir = vault_path / archive_root / ".Session Transcripts"

    cutoff = datetime.now() - timedelta(days=days)
    cutoff_ts = cutoff.timestamp()

    # Group sessions by date
    sessions_by_date = defaultdict(list)
    jsonl_files = sorted(
        (p for d in scan_dirs for p in d.glob("*.jsonl")),
        key=lambda p: p.stat().st_mtime,
    )

    exported = 0
    skipped = 0

    for jsonl_path in jsonl_files:
        if jsonl_path.stat().st_mtime < cutoff_ts:
            continue

        mtime = datetime.fromtimestamp(jsonl_path.stat().st_mtime)
        date_str = mtime.strftime("%Y-%m-%d")

        messages = parse_session(jsonl_path)
        if not messages:
            skipped += 1
            continue

        slug = get_session_slug(jsonl_path)

        # Get session start time
        first_ts = messages[0][2] if messages else ""
        start_time = utc_hhmm(first_ts)

        formatted = format_session(messages, slug, start_time)
        if formatted:
            # Body only — the header is re-emitted by the writer, so that merging
            # with an existing file compares like with like.
            body = formatted.split("\n", 1)[1] if "\n" in formatted else ""
            sessions_by_date[date_str].append((start_time, slug, body))
            exported += 1
            queued_sources.append((jsonl_path, date_str, slug, start_time, body))
            if verify == ("claude", jsonl_path.stem):
                verified = (jsonl_path, date_str, slug, start_time, body)

    # Codex CLI rollouts — same mtime window; cwd-scoped unless --all-projects,
    # mirroring the Claude source's per-project scoping.
    codex_exported = 0
    for jsonl_path in codex_files:
        if jsonl_path.stat().st_mtime < cutoff_ts:
            continue
        sid, sess_cwd = codex_meta(jsonl_path)
        if not all_projects and sess_cwd != os.getcwd():
            continue
        mtime = datetime.fromtimestamp(jsonl_path.stat().st_mtime)
        date_str = mtime.strftime("%Y-%m-%d")

        messages = parse_codex_session(jsonl_path)
        if not messages:
            skipped += 1
            continue

        # Slug from the FILENAME's uuid, not session_meta: a spawned sub-agent's
        # rollout records the PARENT's session_id in its meta, so meta-based
        # slugs collapse parent and sub-agent into one key and can silently
        # merge their transcripts. The filename uuid is unique per rollout.
        # 13 chars spans uuidv7's time prefix + next group: ids minted seconds
        # apart (a parent and its spawned sub-agent) share the first 8 chars.
        slug = f"codex-{jsonl_path.stem[-36:][:13]}"
        first_ts = messages[0][2]
        start_time = utc_hhmm(first_ts)

        formatted = format_session(messages, slug, start_time)
        if formatted:
            body = formatted.split("\n", 1)[1] if "\n" in formatted else ""
            sessions_by_date[date_str].append((start_time, slug, body))
            codex_exported += 1
            queued_sources.append((jsonl_path, date_str, slug, start_time, body))
            if verify == ("codex", jsonl_path.stem[-36:]):
                verified = (jsonl_path, date_str, slug, start_time, body)
    exported += codex_exported

    # Write one file per date — MERGE, never replace.
    #
    # The JSONL source is auto-deleted after 30 days, so a day file is often the
    # only surviving copy of a session. A wholesale rewrite therefore destroys
    # data whenever this run sees fewer sessions than a previous run did — which
    # happens for any number of upstream reasons (a session's mtime drifting to a
    # later date, the --days window sliding past it, a partial project scan).
    # Rather than diagnose every such cause, the writer is append-only: sessions
    # already on disk are carried forward, and an incoming copy replaces one on
    # disk only when it is longer (a session that grew since the last export).
    files_written = 0
    carried_total = 0
    written = {}  # verify mode: merged slot and bytes installed for the verified day
    for date_str, sessions in sorted(sessions_by_date.items()):
        output_file = output_dir / f"{date_str}.md"
        try:
            # Count carry-forwards from the snapshot that actually won the
            # compare-and-swap, not from a stale failed attempt.
            capture = written if verified and verified[1] == date_str else None
            carried_total += write_day_locked(
                output_file, date_str, sessions, locked_edit, capture=capture
            )
        except (OSError, RuntimeError) as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        files_written += 1

    # Summary to stdout for the hygiene report
    print(f"Sessions exported: {exported} ({codex_exported} Codex)")
    print("Export counts JSONL source files, not parked session-log entries.")
    print(f"Sessions skipped (empty): {skipped}")
    print(f"Transcript files written: {files_written}")
    if carried_total:
        print(f"Sessions carried forward from existing files: {carried_total}")
    for date_str in sorted(sessions_by_date.keys()):
        count = len(sessions_by_date[date_str])
        print(f"  {date_str}: {count} sessions")

    if verify:
        harness, sid = verify
        label = f"{harness}:{sid}"
        if verified is None:
            if harness == "claude":
                sources = [p for d in scan_dirs for p in d.glob("*.jsonl") if p.stem == sid]
            else:
                sources = [p for p in codex_files if p.stem[-36:] == sid]
            if not sources:
                reason = "source not found among the scanned session files"
            elif sources[0].stat().st_mtime < cutoff_ts:
                reason = f"source is outside the --days {days} window"
            elif harness == "codex" and not all_projects and codex_meta(sources[0])[1] != os.getcwd():
                reason = "source is outside this cwd's scope"
            else:
                reason = "source has no exportable messages"
            print(f"Error: export not verified for {label}: {reason}", file=sys.stderr)
            sys.exit(1)
        source, date_str, slug, start_time, body = verified
        heading = f"### {slug} ({start_time})"
        day_file = output_dir / f"{date_str}.md"
        identity = session_identity(slug, start_time)
        conflicts = [
            str(path) for path, other_date, other_slug, other_start, other_body in queued_sources
            if path != source and other_date == date_str
            and session_identity(other_slug, other_start) == identity
            and other_body.strip() != body.strip()
        ]
        if conflicts:
            print(
                f"Error: export not verified for {label}: ambiguous, {heading!r} in {day_file} "
                f"is shared with a different source: {', '.join(conflicts)}",
                file=sys.stderr,
            )
            sys.exit(1)
        if not body_is_source_slot(written["merged"].get((slug, start_time), ""), body):
            print(
                f"Error: export not verified for {label}: identity inconclusive: {heading!r} in "
                f"{day_file} holds a different retained body (kept on disk unchanged); "
                "no provenance ties it to this source",
                file=sys.stderr,
            )
            sys.exit(1)
        status = finish_verify(label, heading, day_file, written["content"])
        if status:
            sys.exit(status)


if __name__ == "__main__":
    main()
