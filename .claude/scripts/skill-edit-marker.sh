#!/usr/bin/env bash
# PostToolUse (Write|Edit) hook: flag when a skill command file is edited, so the
# Stop hook (skill-edit-survey.sh) can prompt a cross-pollination survey before the
# turn ends. The marker is per-session so concurrent sessions don't interfere.
#
# Matches markdown files in any .claude/commands dir — a personal install
# (~/.claude/commands) or the template repo's working copy. Emits nothing to Claude.
#
# Platform: Linux, macOS, Windows (Git Bash). Requires jq.

# Keep the path in jq. Only Windows roots or a Windows shell make backslashes
# separators: on POSIX they can be ordinary characters in a filename.
SID=$(jq -er --arg os "$OSTYPE" '
  def command_file:
    strings
    | select(endswith(".md") and index("\u0000") == null)
    | if test("^[A-Za-z]:[/\\\\]") or startswith("\\\\") or ($os | test("^(msys|cygwin)"))
      then split("\\") | join("/") else . end
    # Resolve dot components lexically so commands/../other.md cannot match.
    | reduce split("/")[] as $part ([];
        if $part == "" or $part == "." then .
        elif $part == ".." then .[:-1]
        else . + [$part] end)
    | .[-1] != ".md" and index([".claude", "commands"]) != null;

  select(.tool_input.file_path | command_file)
  | .session_id // "nosession"
' 2>/dev/null) || exit 0

# The marker lives in .session-state, not a system temp dir: it survives a
# reboot with the rest of the session state, and the session-ledger's 14-day
# sweep prunes orphans from crashed sessions for free.
CONFIG_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
STATE_DIR="$CONFIG_DIR/.session-state"
MARKER="$STATE_DIR/${SID}.skilledit"
# The marker carries the count of THIS session's `outcome` log lines at the
# moment the batch opened. skill-edit-survey.sh fires unless the count has
# risen since — i.e. unless the model already surveyed this batch.
#
# Only the FIRST edit of a batch sets it; later edits in the same open batch
# must not move the baseline, or a survey already done would look outstanding.
# Capturing it here rather than at fire time means the value is created with
# the batch itself, so it cannot drift or be lost independently of the marker.
if [ ! -f "$MARKER" ]; then
  mkdir -p "$STATE_DIR" 2>/dev/null || exit 0
  LOG="$CONFIG_DIR/cross-pollination.log"
  awk -F'\t' -v s="session=${SID}" \
    '$2=="outcome" && $3==s {n++} END{print n+0}' "$LOG" 2>/dev/null > "$MARKER" \
    || echo 0 > "$MARKER" 2>/dev/null
fi

exit 0
