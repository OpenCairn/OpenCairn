#!/usr/bin/env bash
# Wire (or remove) the guard hooks into the user's Claude Code settings.
# Invoked by the /setup-hooks command; safe to run directly.
#
#   vault-lock-guard.py  PreToolUse on editor, Bash and Obsidian MCP tools - denies
#                        note writes that bypass the locked writers; warns on
#                        media, document and archive copies that do
#   bash-guard.py        PreToolUse on Bash - denies inline CAS hashes, whole-tree
#                        staging and self-matching pgrep/pkill -f; warns on rg \|
#
# A sibling of wire-park-hooks.sh and wire-skill-edit-hook.sh rather than a
# generalisation of them: each hook set is opted into and removed independently.
# The guard refuses Edit on vault notes, skill command files included;
# locked-edit.sh raises the skill-edit marker for those itself.
#
# Why settings.json (NOT settings.local.json): settings.local.json is where
# Claude Code auto-writes permission grants - merging hooks there risks
# clobbering and is machine-local. User-level hooks belong in settings.json.
#
# Usage:
#   wire-guard-hooks.sh            # add the hooks (idempotent)
#   wire-guard-hooks.sh --remove   # remove them
#
# Honours CLAUDE_CONFIG_DIR (defaults to ~/.claude). Requires jq.
# Platform: Linux, macOS. Windows is untested and unsupported: native Windows
# Python does not read Git Bash's /c/... paths as absolute, so the vault guard
# could not place them.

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
# "|| true": a PreToolUse command that exits 2 blocks the tool call, and python
# exits 2 when the script is missing, so a moved or deleted install would refuse
# every Edit, Write and Bash call. A deny is JSON on stdout with exit 0, which
# "|| true" leaves alone; a missing or crashing script now fails open.
LEGACY_VAULT_CMD="python3 \"$SCRIPT_DIR/vault-lock-guard.py\""
LEGACY_BASH_CMD="python3 \"$SCRIPT_DIR/bash-guard.py\""
VAULT_CMD="$LEGACY_VAULT_CMD || true"
BASH_CMD="$LEGACY_BASH_CMD || true"
VAULT_MATCHER='^(Edit|Write|MultiEdit|NotebookEdit|Bash|mcp__obsidian__obsidian_.*)$'
BASH_MATCHER='^Bash$'

# Every hook-wiring script mutates the same settings file. Hold its canonical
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

STRIP_DEF='
    # Remove the command from every matcher block in the event, then drop any matcher
    # block left with an empty hooks array (inert — safe regardless of who created it).
    def strip($event; $cmd):
      if (.hooks[$event]? | type) == "array"
      then .hooks[$event] |= ( map(.hooks |= map(select(.command != $cmd)))
                               | map(select((.hooks | length) > 0)) )
      else . end;'

if [ "$MODE" = "add" ]; then
  jq --arg vault "$VAULT_CMD" --arg bash "$BASH_CMD" --arg vm "$VAULT_MATCHER" --arg bm "$BASH_MATCHER" \
     --arg lvault "$LEGACY_VAULT_CMD" --arg lbash "$LEGACY_BASH_CMD" "$STRIP_DEF"'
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
    # Earlier wiring lacked "|| true"; replace it rather than run both.
    strip("PreToolUse"; $lvault)
    | strip("PreToolUse"; $lbash)
    | add_hook("PreToolUse"; $vm; $vault; 10)
    | add_hook("PreToolUse"; $bm; $bash; 10)
  ' "$SETTINGS" > "$TMP"
else
  jq --arg vault "$VAULT_CMD" --arg bash "$BASH_CMD" \
     --arg lvault "$LEGACY_VAULT_CMD" --arg lbash "$LEGACY_BASH_CMD" "$STRIP_DEF"'
    strip("PreToolUse"; $vault)
    | strip("PreToolUse"; $bash)
    | strip("PreToolUse"; $lvault)
    | strip("PreToolUse"; $lbash)
  ' "$SETTINGS" > "$TMP"
fi

if ! jq -e . "$TMP" >/dev/null 2>&1; then
  echo "Error: produced invalid JSON; settings left unchanged." >&2
  exit 1
fi

# The vault guard reads VAULT_PATH from the hook's environment: the settings env
# block, else the environment Claude Code was started from. Without a usable
# value it checks only the Obsidian tools, so say so now rather than let the
# guard sit silently half-off.
warn_vault_path() {
  [ "$MODE" = "add" ] || return 0
  local raw
  raw=$(jq -r '.env.VAULT_PATH // empty' "$SETTINGS" 2>/dev/null || true)
  [ -n "$raw" ] || raw="${VAULT_PATH:-}"
  case "$raw" in "~"|"~/"*) raw="$HOME${raw#\~}" ;; esac
  case "$raw" in
    /*) [ -d "$raw" ] && return 0 ;;
  esac
  echo "Warning: VAULT_PATH is unset or not an existing absolute folder (${raw:-unset}), so the" \
       "vault part of the guard stays inactive and only Obsidian tool writes are refused." \
       "Set VAULT_PATH in the env block of $SETTINGS to enable it."
}

if [ "$(jq -S . "$SETTINGS")" = "$(jq -S . "$TMP")" ]; then
  warn_vault_path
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

warn_vault_path
echo "Updated $SETTINGS ($MODE). Backup: $BACKUP"
echo "--- hooks now: ---"
jq '.hooks' "$SETTINGS"
