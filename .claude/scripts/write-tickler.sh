#!/usr/bin/env bash
# Write item to Tickler.md under a date header with file locking
# Usage: write-tickler.sh <tickler-file> <date> <item>
#   date: Gregorian calendar date in YYYY-MM-DD format
#   item: The tickler item text (should include "- [ ] " prefix and any links)
#
# Examples:
#   "$VAULT_PATH/.claude/scripts/write-tickler.sh" "$VAULT_PATH/01 Now/Tickler.md" "2026-02-09" "- [ ] Task -> [[link]]"
#
# Behaviour:
#   - Creates file with template if missing
#   - Creates date header if missing (inserted in chronological order)
#   - Inserts one item immediately below the header, preserving existing permissions
#   - Ignores fenced examples and refuses to append inside an unclosed fence
#   - Refuses duplicate target headers or dates straddling the insertion out of order
#
# Platform: Linux, macOS, Windows (Git Bash). Uses flock where available, mkdir-based fallback otherwise.

set -euo pipefail

# --- Portable file locking (shared library) ---
source "$(dirname "$0")/lib-lock.sh"
source "$(dirname "$0")/lib-session.sh"

if [ $# -lt 3 ]; then
    echo "Usage: $0 <tickler-file> <date> <item>"
    echo "  date: YYYY-MM-DD format"
    echo "  item: Full item line including '- [ ] ' prefix"
    exit 1
fi

TICKLER_FILE="$1"
TARGET_DATE="$2"
ITEM="$3"

# Validate date format. Spell out the digits: a [0-9] range can match
# non-ASCII digits under some locales.
if ! [[ "$TARGET_DATE" =~ ^[0123456789]{4}-[0123456789]{2}-[0123456789]{2}$ ]]; then
    echo "Error: Date must be YYYY-MM-DD format, got: $TARGET_DATE"
    exit 1
fi

# Canonical per-file lock (shared convention) so a Tickler edit via this script
# and one via locked-edit.sh exclude each other. Was `.tickler-lock` — switched
# to _lock_path_for so all writers of Tickler.md agree on the lock name.
LOCK_FILE="$(_lock_path_for "$TICKLER_FILE")"
mkdir -p "$(dirname "$TICKLER_FILE")"

# Template for new Tickler file
read -r -d '' TEMPLATE << 'ENDTEMPLATE' || true
# Tickler

*Date-triggered reminders. Items surface in /morning and /pickup when their date arrives.*

---

## How to use

Add items under date headers (YYYY-MM-DD format). When date <= today, /morning and /pickup will surface them.

Once actioned, either:
- Delete the item (if done)
- Move to WIP (if it needs ongoing tracking)
- Reschedule (move to a future date header)
- Move to a planning document (if pulled into a weekly plan, project page, etc. — the planning document becomes SSOT, delete from Tickler)

**Overdue items:** If a date passes without action, the item keeps surfacing (with "overdue" warning). Either do it, reschedule it, or delete it — do not let stale ticklers accumulate.

Empty date sections can be deleted.

---

ENDTEMPLATE

# Acquire lock
_lock "$LOCK_FILE" 10 || { echo "Failed to acquire lock" >&2; exit 1; }

# Plan one byte-preserving splice under the lock. As in locked-edit.sh, use
# Python for both the splice and the same-filesystem atomic replacement.
if command -v python3 >/dev/null; then
    PYTHON_BIN=python3
elif command -v python >/dev/null; then
    PYTHON_BIN=python
else
    echo "write-tickler.sh requires Python 3 (python3 or python)" >&2
    exit 1
fi

"$PYTHON_BIN" - "$TICKLER_FILE" "$TARGET_DATE" "$ITEM" "$TEMPLATE" <<'PY'
import datetime
import os
import re
import stat
import sys
import tempfile

path, date, item, template = sys.argv[1:]
# The shell checks spelling. Validate only the requested date, before any note I/O.
try:
    datetime.date(*map(int, date.split("-")))
except ValueError:
    sys.exit(f"Error: Invalid calendar date: {date}")

target = date.encode("ascii")
if not item.strip() or "\n" in item or "\r" in item:
    sys.exit("Error: Expected one non-empty Tickler item line")


def insertion_slot(lines):
    dates = []
    seen_divider = False
    fence = None
    for i, raw in enumerate(lines):
        line = raw.rstrip(b"\r\n")
        marker = re.match(rb" {0,3}(`{3,}|~{3,})", line)
        if fence:
            # Only a run of the same character at least as long can close.
            if marker and marker[1].startswith(fence) and not line[marker.end():].strip(b" \t"):
                fence = None
            continue
        if marker:
            # Backtick fence info strings cannot contain backticks.
            if marker[1].startswith(b"~") or b"`" not in line[marker.end():]:
                fence = marker[1]
            continue

        # Keep bare-list dates unless a real divider identifies a preamble.
        if not seen_divider and line == b"---":
            dates.clear()
            seen_divider = True
        match = re.fullmatch(rb"## (\d{4}-\d{2}-\d{2})", line)
        if match:
            dates.append((i, match[1]))

    # The first equal or later heading is the only possible insertion
    # point. Every date after it must be strictly later than the target.
    if sum(day == target for _, day in dates) > 1:
        sys.exit(f"Error: Duplicate Tickler sections for {date}")
    slot, slot_date = next(((i, day) for i, day in dates if day >= target),
                           (len(lines), None))
    if any(i > slot and day <= target for i, day in dates):
        sys.exit(f"Error: Tickler sections out of order for {date}")
    if slot == len(lines) and fence:
        sys.exit("Error: Cannot append inside an unclosed Tickler code fence")
    return slot, slot_date


def insert(data):
    lines = data.splitlines(keepends=True)
    newline = b"\r\n" if data.partition(b"\n")[0].endswith(b"\r") else b"\n"
    slot, slot_date = insertion_slot(lines)
    bullet = os.fsencode(item) + newline
    if slot_date == target:
        if not lines[slot].endswith(b"\n"):
            lines[slot] += newline
        lines.insert(slot + 1, bullet)
    else:
        # Replace only the leading blank seam. Keep a blank after the
        # new section even at EOF, as required by the Tickler template.
        left = slot
        while left and not lines[left - 1].strip(b" \t\r\n"):
            left -= 1
        if left and not lines[left - 1].endswith(b"\n"):
            lines[left - 1] += newline
        lines[left:slot] = [newline, b"## " + target + newline, bullet, newline]
    return b"".join(lines)


try:
    try:
        with open(path, "rb") as source:
            mode = stat.S_IMODE(os.fstat(source.fileno()).st_mode)
            data = source.read()
    except FileNotFoundError:
        data = os.fsencode(template) + b"\n"
        mask = os.umask(0)
        os.umask(mask)
        mode = 0o666 & ~mask

    result = insert(data)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".tickler-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(result)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
except OSError as exc:
    sys.exit(f"Error: Tickler write failed: {exc}")
PY

_unlock

# Self-ledger the write. This script bypasses the Write|Edit tools, so their
# PostToolUse hook cannot see Tickler mutations. Use the same TSV shape as the
# hook and the other locked writers; a shell has no trustworthy agent id, so
# record "?" rather than claiming the main seat. Bookkeeping remains fail-open:
# a ledger failure must not turn a successfully installed reminder into an
# apparent write failure.
_WT_SID="$(_session_id)"
if [ -n "$_WT_SID" ]; then
    _LEDGER_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/.session-state"
    _LEDGER_PATH="$TICKLER_FILE"
    case "$_LEDGER_PATH" in /*) ;; *) _LEDGER_PATH="$PWD/$_LEDGER_PATH" ;; esac
    case "$_LEDGER_PATH" in
        "$_LEDGER_DIR"/*) ;;  # Never ledger the state files themselves.
        *)
            _LEDGER_PATH=${_LEDGER_PATH//$'\t'/ }; _LEDGER_PATH=${_LEDGER_PATH//$'\n'/ }
            { mkdir -p "$_LEDGER_DIR" &&
              printf '%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "write-tickler" \
                  "$_LEDGER_PATH" "?" \
                  >> "$_LEDGER_DIR/$_WT_SID.tsv"; } 2>/dev/null || true
            ;;
    esac
fi

echo "Tickler item added: $TARGET_DATE"
