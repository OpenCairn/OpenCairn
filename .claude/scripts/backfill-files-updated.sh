#!/usr/bin/env bash
# Backfill a Files section in a session log entry (Files Updated by default)
# Usage: backfill-files-updated.sh <session-file> <session-num> [--section "Files Created|Files Updated|Files Deleted"]
#   A missing selected Files section is inserted before Pickup Context.
#   Existing rows keep their section and description; this never rehomes a path.
#   File list is read from stdin, one "- path - description" per line
#   (the leading "- " is optional; every written row carries exactly one).
#   An indented line is a nested bullet or continuation of the row above: it is
#   written as supplied when that row is written and dropped when it is skipped.
#   A "None" placeholder line is not a row and is never written.
#
# If the session's "### Files Updated" section contains "None", replaces it.
# Otherwise appends after the last entry in that section.
#
# A path already in Files Created/Updated is skipped: its existing row and
# description stay, and the incoming row is printed, not written. Every run that
# reaches the dedup ends with a "<N> added, <M> skipped" line.
#
# Row paths: a backticked path (`path with - dashes.md` - description) is taken
# whole. An unquoted row is resolved by the longest left side, cut at " - "
# boundaries, that is a regular file on disk (relative to $VAULT_PATH when set);
# only when nothing on disk settles it does the extension-anchored split apply.
# A written row whose resolved path contains " - " is rewritten with the path in
# backticks, so later readers (park-verify.sh, a first-" - " splitter) never
# truncate it.
#
# Exit codes: 0 at least one row written (or empty/placeholder-only stdin) · 1 usage, lock or
# missing session/section · 3 nothing written because every row was skipped.
#
# Examples (use heredocs, not printf — printf interprets % as format specifiers):
#   cat << 'EOF' | "$VAULT_PATH/.claude/scripts/backfill-files-updated.sh" "/path/to/2026-03-12.md" 25
#   - 03 Projects/Website rebuild.md - Updated Current Objective and Next Actions
#   - 01 Now/This Week.md - Routed task to Thursday
#   EOF
#
# Platform: Linux, macOS, Windows (Git Bash). Uses flock where available, mkdir-based fallback otherwise.

set -euo pipefail

# --- Portable file locking (shared library) ---
source "$(dirname "$0")/lib-lock.sh"
source "$(dirname "$0")/lib-session.sh"

if [ $# -lt 2 ]; then
    echo "Usage: $0 <session-file> <session-num>"
    exit 1
fi

SESSION_FILE="$1"
SESSION_NUM="$2"
SECTION_NAME="Files Updated"
shift 2
if [ "$#" -gt 0 ]; then
    [ "$#" -eq 2 ] && [ "$1" = "--section" ] || { echo "Expected --section <Files section>" >&2; exit 1; }
    SECTION_NAME="$2"
fi
case "$SECTION_NAME" in
    'Files Created'|'Files Updated'|'Files Deleted') ;;
    *) echo "Unsupported Files section: $SECTION_NAME" >&2; exit 1 ;;
esac
[[ "$SESSION_NUM" =~ ^[1-9][0-9]*$ ]] || { echo "Session number must be a positive integer" >&2; exit 1; }

# Read before acquiring the lock, bounded against an orphaned heredoc writer.
FILE_LIST=""
_read_stdin_content FILE_LIST || exit $?

if [ -z "$FILE_LIST" ]; then
    echo "No file list provided on stdin"
    exit 0
fi

# Validate file exists
if [ ! -f "$SESSION_FILE" ]; then
    echo "Session file not found: $SESSION_FILE"
    exit 1
fi

# Derive lock file path
LOCK_DIR="$(dirname "$SESSION_FILE")"
LOCK_FILE="$LOCK_DIR/.lock"

# Acquire lock
_lock "$LOCK_FILE" 10 || { echo "Failed to acquire lock" >&2; exit 1; }

# A failed write must not reach the success message. The content is unset first:
# exported and oversized, it would make every later command fail to start too.
_write_failed() {
    unset _AWK_CONTENT _AWK_FILE_LIST
    rm -f "${SESSION_FILE}.tmp"
    echo "ERROR: could not write $SESSION_FILE; nothing was written" >&2
    exit 1
}

# Find session heading
_session_layout_is_clear "$SESSION_FILE" "$SESSION_NUM" || exit 1
SESSION_HEADING=$({ grep -n "^## Session ${SESSION_NUM} - " "$SESSION_FILE" || true; } | head -1 | cut -d: -f1)
if [ -z "$SESSION_HEADING" ]; then
    echo "Could not find Session ${SESSION_NUM} heading"
    _unlock
    exit 1
fi

# Find session block end (next session heading or EOF)
# One awk, not a pipe into head: on a huge log an early exit would SIGPIPE grep.
NEXT_HEADING=$(awk -v s="$SESSION_HEADING" 'NR > s && /^## Session / && !n { n = NR - s } END { if (n) print n }' "$SESSION_FILE")
if [ -n "$NEXT_HEADING" ]; then
    END_LINE=$((SESSION_HEADING + NEXT_HEADING - 1))
else
    END_LINE=$(awk 'END { print NR }' "$SESSION_FILE")
fi

# Find the exact selected heading within this session block. Missing Files
# sections may be created at Pickup Context only, never in a neighbouring entry.
FILES_UPDATED_LINE=$(sed -n "${SESSION_HEADING},${END_LINE}p" "$SESSION_FILE" | { grep -nxF -e "### $SECTION_NAME" -e "### $SECTION_NAME"$'\r' || true; } | head -1 | cut -d: -f1)
MISSING_SECTION=false
if [ -z "$FILES_UPDATED_LINE" ]; then
    PICKUP_LINE=$(sed -n "${SESSION_HEADING},${END_LINE}p" "$SESSION_FILE" | { grep -nxF -e '### Pickup Context' -e $'### Pickup Context\r' || true; } | head -1 | cut -d: -f1)
    if [ -z "$PICKUP_LINE" ]; then
        echo "Could not find '### ${SECTION_NAME}' or Pickup Context in Session ${SESSION_NUM}"
        _unlock
        exit 1
    fi
    MISSING_SECTION=true
    FILES_UPDATED_ABS=$((SESSION_HEADING + PICKUP_LINE - 1))
else
    FILES_UPDATED_ABS=$((SESSION_HEADING + FILES_UPDATED_LINE - 1))
fi

# Exclusive section end: next section heading within this session, or the
# first line after the session. awk counts an unterminated final record too.
SECTION_END=$(awk -v start="$FILES_UPDATED_ABS" -v end="$END_LINE" '
    NR > start && NR <= end && /^### / { print NR; found=1; exit }
    END { if (!found) print end + 1 }
' "$SESSION_FILE")

# Numeric predicates also make an empty section an empty range (unlike sed's
# reversed start,end range, which can still return the start line).
SECTION_CONTENT=""
if [ "$MISSING_SECTION" = "false" ]; then
    SECTION_CONTENT=$(awk -v start="$FILES_UPDATED_ABS" -v end="$SECTION_END" '
        NR > start && NR < end { sub(/\r$/, ""); print }
    ' "$SESSION_FILE")
fi

# --- Row normalisation -------------------------------------------------------
# A file row is written with exactly one leading "- ", whether the caller sent
# it bare, doubled, or under another list marker. A marker is "-", "*" or "+"
# followed by whitespace, so a dash-led filename keeps its dash.
_bullet_row() {
    local row="$1"
    while :; do
        case "$row" in
            [-*+][[:space:]]*) row="${row:1}"; row="${row#"${row%%[![:space:]]*}"}" ;;
            *) break ;;
        esac
    done
    [ -n "$row" ] || return 0
    printf -- '- %s' "$row"
}

# --- Path extraction ---------------------------------------------------------
# Backticks delimit a path atomically, including extensionless separator names.
# An unquoted row is settled by the disk first: the longest " - "-bounded left
# side (the whole row included) that is a regular file is the path, so neither
# "tools/check - release" nor "Note - with dash.md - changed foo.md" is cut at
# the wrong separator. A directory is not taken: it may merely prefix the name.
# An extensionless file is not taken either when a longer " - "-bounded
# candidate of the same row is file-shaped (has an extension): "tools/check"
# on disk must not claim the row "tools/check - release.md - note" whose file
# is gone. Mirrors park-verify.sh's truncation guard.
# Absent paths keep the legacy extension anchoring so "Context - Example.md"
# is not split at its filename separator. A paths-only row needs no delimiter.
_is_file_on_disk() {
    local p="$1"
    # shellcheck disable=SC2088  # a literal "~/" pattern, not a tilde to expand
    case "$p" in
        /*) ;;
        "~/"*) p="$HOME/${p#\~/}" ;;
        *) [ -n "${VAULT_PATH:-}" ] || return 1; p="${VAULT_PATH%/}/$p" ;;
    esac
    [ -f "$p" ]
}
_has_extension() { [[ "$1" =~ \.[A-Za-z0-9]{1,8}$ ]]; }
_longest_existing_prefix() {
    local cand="$1" longer_file_shaped=false
    while :; do
        if _is_file_on_disk "$cand"; then
            if ! _has_extension "$cand" && [ "$longer_file_shaped" = true ]; then return 1; fi
            printf '%s' "$cand"; return 0
        fi
        _has_extension "$cand" && longer_file_shaped=true
        case "$cand" in *" - "*) cand="${cand% - *}" ;; *) return 1 ;; esac
    done
}
_extract_path() {
    local line="$1" value p
    case "$line" in '- '*) value="${line#- }" ;; *) return 0 ;; esac
    if [[ "$value" == \`* ]]; then
        value="${value#\`}"
        [[ "$value" == *\`* ]] || return 0
        printf '%s' "${value%%\`*}"
        return
    fi
    if p=$(_longest_existing_prefix "$value"); then
        printf '%s' "$p"
        return
    fi
    p=$(printf '%s\n' "$line" | sed -n 's/^- \(.*\.[A-Za-z0-9]\{1,8\}\) - .*/\1/p')
    if [ -z "$p" ]; then
        if [[ "$value" =~ \.[A-Za-z0-9]{1,8}$ ]]; then
            p="$value"
        else
            p="${value%% - *}"
        fi
    fi
    printf '%s' "$p"
}

# Normalise for comparison: reduce an absolute or ~-relative path under
# $VAULT_PATH to its vault-relative form, so the same file written two ways
# compares equal. Only that exact root is stripped: another folder that shares
# the vault's name holds different files.
# The root's shell and resolved spellings count too: a symlinked vault, or VAULT_PATH
# set as C:\... in Git Bash, where rows say /c/...
VAULT_ROOTS=()
if [ -n "${VAULT_PATH:-}" ]; then
    VAULT_ROOTS=("${VAULT_PATH%/}")
    if VAULT_PWD=$(cd "$VAULT_PATH" 2>/dev/null && pwd -L); then
        VAULT_ROOTS+=("${VAULT_PWD%/}" "$(cd "$VAULT_PATH" && pwd -P)")
    fi
fi
_norm_path() {
    local p="$1" root
    # shellcheck disable=SC2088  # a literal "~/" pattern, not a tilde to expand
    case "$p" in "~/"*) p="$HOME/${p#\~/}" ;; esac
    for root in ${VAULT_ROOTS[@]+"${VAULT_ROOTS[@]}"}; do
        case "$p" in "$root"/*) p="${p#"$root"/}"; break ;; esac
    done
    printf '%s' "$p"
}

# Dedup: skip incoming lines whose path is already present.
# Seed the seen-set from entries already in the section, then add each accepted
# incoming path — so duplicates WITHIN a single batch are caught too, not just
# collisions against what was already written.
SEEN_PATHS=""
while IFS= read -r existing; do
    EXISTING_PATH=$(_extract_path "$existing")
    if [ -n "$EXISTING_PATH" ]; then
        SEEN_PATHS="${SEEN_PATHS}$(_norm_path "$EXISTING_PATH")
"
    fi
done <<< "$SECTION_CONTENT"

# Preserve existing Created/Updated ownership in every mode; no automatic
# transfer from one Files section to another is implied by --section.
CREATED_CONTENT=$(sed -n "${SESSION_HEADING},${END_LINE}p" "$SESSION_FILE" | awk -v selected="### $SECTION_NAME" '
    { sub(/\r$/, "") }
    /^### Files (Created|Updated)$/ { inside=($0 != selected); next }
    /^### / { inside=0 }
    inside { print }
')
while IFS= read -r existing; do
    EXISTING_PATH=$(_extract_path "$existing")
    if [ -n "$EXISTING_PATH" ]; then
        SEEN_PATHS="${SEEN_PATHS}$(_norm_path "$EXISTING_PATH")
"
    fi
done <<< "$CREATED_CONTENT"

DEDUPED_LIST=""
ADDED=0
SKIPPED=0
PLACEHOLDERS=0
PARENT_SKIPPED=false
while IFS= read -r line; do
    case "$line" in
        *[![:space:]]*) ;;
        *) continue ;;  # blank input line: not a row
    esac
    case "$line" in
        [[:space:]]*)
            # Nested bullet or continuation: it belongs to the row above.
            if [ "$PARENT_SKIPPED" = "true" ]; then
                printf '  incoming row not written: %s\n' "$line"
            else
                # With no row above it in this batch it is counted as a row.
                [ -n "$DEDUPED_LIST" ] || ADDED=$((ADDED + 1))
                DEDUPED_LIST="${DEDUPED_LIST:+$DEDUPED_LIST
}$line"
            fi
            continue
            ;;
    esac
    line=$(_bullet_row "$line")
    [ -n "$line" ] || continue  # a bare list marker: not a row
    PARENT_SKIPPED=false
    case "$line" in
        '- None'|'- None.'|'- None ('*)
            # The placeholder for an empty list is not a file row.
            PLACEHOLDERS=$((PLACEHOLDERS + 1))
            continue
            ;;
    esac
    FILE_PATH=$(_extract_path "$line")
    if [ -n "$FILE_PATH" ]; then
        NORM_PATH=$(_norm_path "$FILE_PATH")
        if printf '%s' "$SEEN_PATHS" | grep -qxF -- "$NORM_PATH"; then
            if [ "$SECTION_NAME" = "Files Updated" ]; then
                printf 'skipped (already listed in Created/Updated): %s\n' "$FILE_PATH"
            else
                printf 'skipped (already listed in a Files section): %s\n' "$FILE_PATH"
            fi
            printf '  incoming row not written: %s\n' "$line"
            SKIPPED=$((SKIPPED + 1))
            PARENT_SKIPPED=true
            continue  # already listed (or already accepted earlier in this batch)
        fi
        SEEN_PATHS="${SEEN_PATHS}${NORM_PATH}
"
        # A separator-bearing path settled by the disk is written in backticks
        # so no later reader has to settle it again.
        case "$FILE_PATH" in
            *" - "*)
                if [[ "$line" != '- `'* ]] && _is_file_on_disk "$FILE_PATH"; then
                    line="- \`${FILE_PATH}\`${line#"- $FILE_PATH"}"
                fi ;;
        esac
    fi
    DEDUPED_LIST="${DEDUPED_LIST:+$DEDUPED_LIST
}$line"
    ADDED=$((ADDED + 1))
done <<< "$FILE_LIST"

if [ -z "$DEDUPED_LIST" ] && [ "$SKIPPED" -eq 0 ] && [ "$PLACEHOLDERS" -gt 0 ]; then
    echo "Only a None placeholder on stdin, nothing to backfill"
    echo "0 added, 0 skipped"
    _unlock
    exit 0
fi

if [ -z "$DEDUPED_LIST" ]; then
    echo "All files already listed, nothing to backfill"
    echo "0 added, ${SKIPPED} skipped"
    _unlock
    exit 3
fi
FILE_LIST="$DEDUPED_LIST"

# Preserve original file permissions
ORIG_PERMS=$(stat -c '%a' "$SESSION_FILE" 2>/dev/null || stat -f '%Lp' "$SESSION_FILE" 2>/dev/null || echo "644")

# Rows take the line ending of the heading they are written under (or before).
EOL_CR=""
case "$(sed -n "${FILES_UPDATED_ABS}p" "$SESSION_FILE")" in
    *$'\r')
        EOL_CR=$'\r'
        NEWLINE=$'\n'
        FILE_LIST=${FILE_LIST//$EOL_CR/}
        FILE_LIST=${FILE_LIST//$NEWLINE/$EOL_CR$NEWLINE}$EOL_CR
        ;;
esac

# Placeholder "None" line: "None", "- None.", "- None (explanation)".
# Neither "None - work completed" nor a filename such as "None.md" is one.
# Uses [ \t] instead of \s for POSIX/macOS compatibility
NONE_RE="^-?[ 	]*None(\.?[ 	]*$|\.[ 	]|[ 	]*\(|—)"
if [ "$MISSING_SECTION" = "true" ]; then
    export _AWK_INSERT_BEFORE="$FILES_UPDATED_ABS" _AWK_HEADING="### $SECTION_NAME$EOL_CR" _AWK_FILE_LIST="$FILE_LIST" _AWK_BLANK="$EOL_CR"
    awk '
        NR == ENVIRON["_AWK_INSERT_BEFORE"]+0 {
            print ENVIRON["_AWK_HEADING"]; print ENVIRON["_AWK_FILE_LIST"]; print ENVIRON["_AWK_BLANK"]
        }
        { print }
    ' "$SESSION_FILE" > "${SESSION_FILE}.tmp" && mv "${SESSION_FILE}.tmp" "$SESSION_FILE" || _write_failed
    unset _AWK_INSERT_BEFORE _AWK_HEADING _AWK_FILE_LIST _AWK_BLANK
elif echo "$SECTION_CONTENT" | grep -qE "$NONE_RE"; then
    NONE_LINE=$(printf '%s\n' "$SECTION_CONTENT" | { grep -nE "$NONE_RE" || true; } | head -1 | cut -d: -f1)
    if [ -n "$NONE_LINE" ]; then
        NONE_ABS=$((FILES_UPDATED_ABS + NONE_LINE))
        # Replace the None line with the file list
        export _AWK_NONE_LINE="$NONE_ABS"
        export _AWK_FILE_LIST="$FILE_LIST"
        awk '
            NR == ENVIRON["_AWK_NONE_LINE"]+0 { print ENVIRON["_AWK_FILE_LIST"]; next }
            { print }
        ' "$SESSION_FILE" > "${SESSION_FILE}.tmp" && mv "${SESSION_FILE}.tmp" "$SESSION_FILE" || _write_failed
        unset _AWK_NONE_LINE _AWK_FILE_LIST
    fi
else
    # Append after the last file entry's whole block: its "- " line plus any
    # indented lines (nested bullets, continuations) directly beneath it.
    LAST_ENTRY=$(printf '%s\n' "$SECTION_CONTENT" | awk '
        /^- / { last = NR; open = 1; next }
        open && /^[ \t]+[^ \t]/ { last = NR; next }
        { open = 0 }
        END { if (last) print last }
    ')
    if [ -n "$LAST_ENTRY" ]; then
        INSERT_AFTER=$((FILES_UPDATED_ABS + LAST_ENTRY))
    else
        # No entries yet (empty section), insert after heading
        INSERT_AFTER=$FILES_UPDATED_ABS
    fi
    export _AWK_INSERT="$INSERT_AFTER"
    export _AWK_FILE_LIST="$FILE_LIST"
    awk '
        NR == ENVIRON["_AWK_INSERT"]+0 { print; print ENVIRON["_AWK_FILE_LIST"]; next }
        { print }
    ' "$SESSION_FILE" > "${SESSION_FILE}.tmp" && mv "${SESSION_FILE}.tmp" "$SESSION_FILE" || _write_failed
    unset _AWK_INSERT _AWK_FILE_LIST
fi

# Restore permissions
chmod "$ORIG_PERMS" "$SESSION_FILE"

_session_record_write "backfill-files-updated" "$SESSION_FILE"

_unlock

echo "${SECTION_NAME} backfilled for Session ${SESSION_NUM}"
echo "${ADDED} added, ${SKIPPED} skipped"
