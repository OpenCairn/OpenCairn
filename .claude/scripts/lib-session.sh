#!/usr/bin/env bash
# Harness-neutral session id resolution.
# Source this from scripts that write or read per-session state (the ledger,
# parboil snapshots). Provides _session_id(): prints the current session's id,
# or nothing when no harness identifies one.
#
# Usage:
#   source "$(dirname "$0")/lib-session.sh"
#   SID="$(_session_id)"
#   [ -n "$SID" ] || ...fall back / fail open...
#
# Resolution order (first non-empty wins):
#   1. OPENCAIRN_SESSION_ID   - explicit override; the escape hatch for any
#                               harness that exports no session id of its own
#   2. CLAUDE_CODE_SESSION_ID - Claude Code (set in every Bash tool call)
#   3. CODEX_THREAD_ID        - Codex CLI (exported into its shell commands;
#                               verified codex-cli 0.147.0)
#   4. ANTIGRAVITY_CONVERSATION_ID - Antigravity (set in the shell commands it
#                               runs; names the calling conversation)
#
# Why CLAUDE_CODE_SESSION_ID outranks CODEX_THREAD_ID: a Codex seat despatched
# from inside a Claude Code session inherits the parent's CLAUDE_CODE_SESSION_ID
# alongside its own CODEX_THREAD_ID, and a despatched seat's writes belong in
# the despatching session's ledger — the same convention as sub-agents, whose
# writes ledger under the parent's session id. ANTIGRAVITY_CONVERSATION_ID comes
# last for the same reason, so its presence never changes a Claude or Codex id.
#
# Platform: Linux, macOS, Windows (Git Bash).
# Migration recovery compatibility: archive-bundle-v3.

_session_id() {
    printf '%s' "${OPENCAIRN_SESSION_ID:-${CLAUDE_CODE_SESSION_ID:-${CODEX_THREAD_ID:-${ANTIGRAVITY_CONVERSATION_ID:-}}}}"
}

# Print a log with every line inside a fenced code block blanked, so a quoted
# heading is not taken for a real one and line numbers still match the file.
# A fence closes only on its own marker, at least as long, with nothing after it.
# When a fence is left open (at the end, or where another opens inside it) the
# file is printed as it is: hiding real headings would let a section replacement
# run on into the next session.
_mask_fences() {
    awk '
        { line[NR] = $0; sub(/\r$/, "") }
        /^ ? ? ?(```|~~~)/ {
            sub(/^ */, "")
            match($0, /^`+|^~+/)
            run = substr($0, 1, RLENGTH)
            info = substr($0, RLENGTH + 1)
            opener = (run ~ /^~/ || info !~ /`/)
            if (!fence) {
                if (opener) fence = run
            } else if (index(run, fence) == 1) {
                if (info ~ /^[ \t]*$/) fence = ""
                else if (opener) leaked = 1
            }
            next
        }
        fence { hidden[NR] = 1 }
        END {
            if (fence) leaked = 1
            for (i = 1; i <= NR; i++) print (hidden[i] && !leaked) ? "" : line[i]
        }
    ' "$1"
}

# Highest session number in a log. Quoted headings do not count, except one in the
# writer's own form (with its time) that is next in sequence: open fences may be hiding a
# real session, and a skipped number is harmless where a repeated one is not.
_last_session_number() {
    { _mask_fences "$1"; echo "<<raw>>"; cat "$1"; } | awk '
        $0 == "<<raw>>" && !raw { raw = 1; next }
        /^## Session [0-9]+/ {
            split($0, word, " "); n = word[3] + 0
            if (!raw) { if (n > last) last = n }
            else if (n == last + 1 && /\([0-9][0-9]?:[0-9][0-9] ?[AaPp]?[Mm]?\)[ \t\r]*$/) last = n
        }
        END { print last + 0 }'
}

# Succeed when session $2 of log $1 has the same headings whether or not fenced code
# blocks are read as text. Otherwise a quoted heading, or a pair of fences left open,
# makes its boundaries a guess, and a section replacement could delete real text.
_session_layout_is_clear() {
    local layout='
        /^## Session / { inside = (index($0, "## Session " n " - ") == 1); if (inside) seen = 1; if (seen) print NR }
        inside && /^### / { print NR }'
    [ "$(awk -v n="$2" "$layout" "$1")" = "$(_mask_fences "$1" | awk -v n="$2" "$layout")" ] && return 0
    echo "Session $2: a code block in this log quotes a heading or was left open, so section boundaries are unclear; nothing was written. Close the block, or indent the quoted headings by four spaces, then retry." >&2
    return 1
}

# Writer identity is separate from the ledger's parent session. Explicit
# metadata wins; otherwise Codex supplies the actual writer thread id. Claude
# shell calls without agent metadata remain unknown, never inferred as main.
_session_agent_id() {
    local agent="${OPENCAIRN_AGENT_ID:-}"
    if [ -z "$agent" ] && [ -n "${CODEX_THREAD_ID:-}" ]; then
        agent="codex:$CODEX_THREAD_ID"
    fi
    printf '%s' "${agent:-?}" | LC_ALL=C tr '[:cntrl:]' ' '
}

# Short, fail-open self-ledger for successful sanctioned script writes.
# The caller holds its existing target lock; this adds no lock or write policy.
_session_record_write() {
    local sid state target
    sid="$(_session_id)"
    [ -n "$sid" ] || return 0
    state="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/.session-state"
    target="$2"
    case "$target" in /*) ;; *) target="$PWD/$target" ;; esac
    target=$(printf '%s' "$target" | LC_ALL=C tr '[:cntrl:]' ' ')
    { mkdir -p "$state" &&
      printf '%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$1" "$target" "$(_session_agent_id)" \
          >> "$state/$sid.tsv"; } 2>/dev/null || true
}
