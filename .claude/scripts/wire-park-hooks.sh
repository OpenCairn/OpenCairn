#!/usr/bin/env bash
# Wire (or remove) the /park acceleration hooks into the user's Claude Code
# settings. Invoked by the /setup-hooks command; safe to run directly.
#
#   harness-semantics-check.py SessionStart - advisory drift only
#   park-preflight.py UserPromptSubmit - read-only startup receipts
#   session-ledger.sh   PostToolUse on Write|Edit - exact per-session file ledger
#   parboil-check.sh    UserPromptSubmit + Stop   - trigger + completed-park watermark
#
# Deliberately a sibling of wire-skill-edit-hook.sh rather than a generalisation
# of it: the two hook sets are opted into independently, and the jq merge logic
# is the stable part while the wiring lines are the part that differs. Keeping
# them separate means enabling one cannot break the other.
#
# Why settings.json (NOT settings.local.json): settings.local.json is where
# Claude Code auto-writes permission grants - merging hooks there risks
# clobbering and is machine-local. User-level hooks belong in settings.json.
#
# Usage:
#   wire-park-hooks.sh            # add the hooks (idempotent)
#   wire-park-hooks.sh --remove   # remove them
#
# Honours CLAUDE_CONFIG_DIR (defaults to ~/.claude). Requires jq.
# Platform: Linux, macOS, Windows (Git Bash).

set -euo pipefail

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
source "$SCRIPT_DIR/lib-lock.sh"

if ! command -v jq >/dev/null 2>&1; then
  echo "Error: jq is required but not found." >&2
  echo "Install: Debian/Ubuntu 'sudo apt install jq' | macOS 'brew install jq' | Fedora 'sudo dnf install jq'" >&2
  exit 1
fi

MODE="add"
if [ "${1:-}" = "--remove" ]; then
  MODE="remove"
elif [ -n "${1:-}" ]; then
  echo "Usage: $0 [--remove]" >&2
  exit 1
fi

CONFIG_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
SETTINGS="$CONFIG_DIR/settings.json"
LEDGER_CMD="\"$SCRIPT_DIR/session-ledger.sh\""
PARBOIL_CMD="\"$SCRIPT_DIR/parboil-check.sh\""
MCP_CMD="\"$SCRIPT_DIR/mcp-write-ledger.sh\" --ledger"
SEMANTICS_CMD="python3 \"$SCRIPT_DIR/harness-semantics-check.py\""
PREFLIGHT_CMD="python3 \"$SCRIPT_DIR/park-preflight.py\""

# Narrow compatibility aliases: the old current-config commands only.
LEGACY_HOOKS=$(jq -cn --arg current_mcp "$MCP_CMD" --arg ledger "$CONFIG_DIR/scripts/session-ledger.sh" --arg parboil "$CONFIG_DIR/scripts/parboil-check.sh" --arg mcp "\"$CONFIG_DIR/scripts/mcp-write-ledger.sh\" --ledger" '[["PostToolUse",$ledger], ["UserPromptSubmit",$parboil], ["Stop",$parboil], ["PostToolUse",$mcp]] | map(select(.[1] != $current_mcp))')

# Both hook-wiring scripts mutate the same settings file. Hold its canonical
# lock across creation, read, merge, validation, backup and atomic replacement.
mkdir -p "$CONFIG_DIR"
_lock "$(_lock_path_for "$SETTINGS")" 10
TMP=""
cleanup() {
  [ -z "$TMP" ] || rm -f "$TMP"
  _unlock
}
trap cleanup EXIT

if [ ! -f "$SETTINGS" ]; then
  if [ "$MODE" = "remove" ]; then
    echo "No settings file at $SETTINGS — nothing to remove."
    exit 0
  fi
  echo '{}' > "$SETTINGS"
  chmod 600 "$SETTINGS"
fi

if ! jq -e . "$SETTINGS" >/dev/null 2>&1; then
  echo "Error: $SETTINGS is not valid JSON. Fix it before wiring hooks." >&2
  exit 1
fi

# Write through a symlinked settings.json (a dotfiles setup) instead of replacing the
# link. A loop, because older macOS has no readlink -f.
REAL_SETTINGS="$SETTINGS"
while [ -L "$REAL_SETTINGS" ]; do
  LINK=$(readlink "$REAL_SETTINGS")
  case "$LINK" in
    /*) REAL_SETTINGS="$LINK" ;;
    *) REAL_SETTINGS="$(dirname "$REAL_SETTINGS")/$LINK" ;;
  esac
done

TMP=$(mktemp "${REAL_SETTINGS}.tmp.XXXXXX")

if [ "$MODE" = "add" ]; then
  jq --arg ledger "$LEDGER_CMD" --arg parboil "$PARBOIL_CMD" --arg mcp "$MCP_CMD" --arg semantics "$SEMANTICS_CMD" --arg preflight "$PREFLIGHT_CMD" --argjson legacy "$LEGACY_HOOKS" '
    # Add {type,command,timeout} under .hooks[event] for the given matcher.
    # Idempotent: keyed on the command STRING, so a future timeout change does not
    # create a duplicate. Appends to an existing matcher block; creates one if absent.
    def add_hook($event; $matcher; $cmd; $timeout):
      .hooks //= {}
      | .hooks[$event] //= []
      | if any(.hooks[$event][]; .matcher == $matcher and any(.hooks[]?; .command == $cmd))
        then .
        elif any(.hooks[$event][]; .matcher == $matcher)
        then .hooks[$event] |= map(if .matcher == $matcher
              then .hooks += [{type:"command", command:$cmd, timeout:$timeout}] else . end)
        else .hooks[$event] += [{matcher:$matcher, hooks:[{type:"command", command:$cmd, timeout:$timeout}]}]
        end;
    def strip($event; $cmd):
      if (.hooks[$event]? | type) == "array"
      then .hooks[$event] |= ( map(.hooks |= map(select(.command != $cmd)))
                               | map(select((.hooks | length) > 0)) )
      else . end;
    reduce $legacy[] as $old (. ; strip($old[0]; $old[1]))
    | add_hook("PostToolUse"; "Write|Edit"; $ledger; 5)
    | add_hook("PostToolUse"; "^mcp__obsidian__obsidian_(write_note|append_to_note|patch_note|replace_in_note)$"; $mcp; 5)
    | add_hook("SessionStart"; "startup|resume|clear|compact"; $semantics; 10)
    | add_hook("UserPromptSubmit"; ".*"; $preflight; 20)
    | add_hook("UserPromptSubmit"; ".*"; $parboil; 10)
    | add_hook("Stop"; ".*"; $parboil; 10)
  ' "$SETTINGS" > "$TMP"
else
  jq --arg ledger "$LEDGER_CMD" --arg parboil "$PARBOIL_CMD" --arg mcp "$MCP_CMD" --arg semantics "$SEMANTICS_CMD" --arg preflight "$PREFLIGHT_CMD" --argjson legacy "$LEGACY_HOOKS" '
    # Remove the command from every matcher block in the event, then drop any matcher
    # block left with an empty hooks array (inert — safe regardless of who created it).
    def strip($event; $cmd):
      if (.hooks[$event]? | type) == "array"
      then .hooks[$event] |= ( map(.hooks |= map(select(.command != $cmd)))
                               | map(select((.hooks | length) > 0)) )
      else . end;
    reduce $legacy[] as $old (. ; strip($old[0]; $old[1]))
    | strip("PostToolUse"; $ledger)
    | strip("PostToolUse"; $mcp)
    | strip("SessionStart"; $semantics)
    | strip("UserPromptSubmit"; $preflight)
    | strip("UserPromptSubmit"; $parboil)
    | strip("Stop"; $parboil)
  ' "$SETTINGS" > "$TMP"
fi

if ! jq -e . "$TMP" >/dev/null 2>&1; then
  echo "Error: produced invalid JSON; settings left unchanged." >&2
  exit 1
fi

if [ "$(jq -S . "$SETTINGS")" = "$(jq -S . "$TMP")" ]; then
  if [ "$MODE" = "remove" ]; then
    echo "No changes — no matching hooks for this installation or current config root."
  else
    echo "No changes — hooks already in their target state ($MODE)."
  fi
  exit 0
fi

BACKUP="${SETTINGS}.bak-$(date +%Y%m%d-%H%M%S)"
cp -p "$SETTINGS" "$BACKUP"
chmod 600 "$TMP"
mv "$TMP" "$REAL_SETTINGS"
TMP=""

echo "Updated $SETTINGS ($MODE). Backup: $BACKUP"
echo "--- hooks now: ---"
jq '.hooks' "$SETTINGS"
