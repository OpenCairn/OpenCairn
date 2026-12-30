---
name: setup-hooks
description: Opt in to OpenCairn's optional Claude Code hooks (skill-edit cross-pollination survey, /park acceleration, guards that block known shell and vault-write mistakes)
argument-hint: "[skill-edit|park|guard|all] [--remove]"
---

# Setup Hooks — Opt Into Optional Hooks

You are wiring (or removing) OpenCairn's **optional** hooks into the user's Claude Code
settings. Hooks are opt-in: `/update` deliberately never touches `settings.json`, so this
command is the explicit, reversible way to enable them. Idempotent — safe to re-run.

Three independent hook sets, each wired and removed by its own script. `all` (the default)
applies to every set:

| Set | Scripts | What it costs |
|---|---|---|
| `skill-edit` | `wire-skill-edit-hook.sh` | one extra turn per skill-edit batch |
| `park` | `wire-park-hooks.sh` | one extra turn per parboil snapshot (1–2 per long session) |
| `guard` | `wire-guard-hooks.sh` | a refused tool call whenever a guarded mistake is attempted |

## What the skill-edit hook does

The marker and survey work together:
- `skill-edit-marker.sh` (PostToolUse on `Write|Edit`) — notes, per session, when a file
  under any `.claude/commands/` directory is edited. `locked-edit.sh` raises the same marker
  for the command files it edits, so skill files inside the vault still count when the
  `guard` set refuses `Edit` on them.
- `skill-edit-survey.sh` (Stop) — if a command file was edited this session, it blocks the
  stop **once** to inject a reminder: first a **placement check** on what was just written
  (durable procedure stays in the skill, volatile facts move out — this gate can reverse
  the edit), then consult `_shared-patterns.md` and survey sibling skills for transferable
  infrastructure, then log a one-line outcome to `cross-pollination.log` (which
  `/quarterly-hygiene` consumes). Trivial edits — typo, wording, one-liner — are carved out
  of the survey.

The reminder requests the literal prescribed check, its pass/fail observation,
and positive and negative scratch fixtures. It is a one-time model reminder,
not a mechanical test-receipt validator.

**Trade-off to state plainly before enabling:** when you edit a skill file, the hook adds
**one extra turn per edit batch** — a session with several separate rounds of skill edits
pays it several times. If you don't actively maintain a skill library, you probably don't
want it.

## What the park hooks do

The `park` set installs the ledger, experimental snapshot trigger and advisory startup checks. Model turns dominate Park wall time; the helpers themselves do not establish model-time savings:
- `harness-semantics-check.py` (SessionStart) — compares `claude --version` with locally recorded verification evidence and warns once on drift. The distribution has no verified-version manifest; absence is explicitly unverified, and a version observation never advances the baseline. See the sibling `harness-semantics-guide.md`.
- `park-preflight.py` (UserPromptSubmit) — collects clock, parent ledger and unchecked This Week/Tickler candidates only for explicit Park requests. It emits native `additionalContext`; missing surfaces stay unknown and final task dedup still runs at Step 7. See the sibling `park-preflight-guide.md`.
- `session-ledger.sh` (PostToolUse on `Write|Edit`) — records every file this session
  writes, keyed on the session id. Step 2a's enumeration becomes exact instead of
  reconstructed from mtimes, and §20 attribution comes free.
- `parboil-check.sh` (UserPromptSubmit and Stop) — **ships DISABLED**; wiring it is inert until you
  set `OPENCAIRN_PARBOIL_TOKENS` (try `150000`) in `settings.json`'s `env` block. Its payback
  is unproven — it consolidates park's work rather than removing it — so it is opt-in on top
  of the opt-in. Once enabled: when context passes that threshold and the session has written files, it asks for
  a shadow-park snapshot: the session narrative, changed-identifier enumeration and open
  loops, drafted from context already held. `/park` Step 0 adopts or patches it. Refires
  each further `OPENCAIRN_PARBOIL_INTERVAL_TOKENS` of growth, but only when the ledger has
  grown too.

Explicit park requests suppress snapshots while park is active. A Stop completion
message records the ledger-line count; snapshots stay suppressed until a new write
changes that count. A successful completion retires the saved-work draft; the next trigger creates a fresh snapshot. The post-park watermark is consumed only when that trigger fires. The Stop observer emits no context and does not block a stop.

The skill-edit and park sets use `mcp-write-ledger.sh` for resolved response paths from the named
Obsidian write, append, patch and replace tools. Unknown or unresolved responses
are not attributed; other writes still need the inventory backstop. The adapter
records an already-landed write; it does not enforce the vault lock or formatting. The hook subprocess needs `VAULT_PATH`; if its launch does not inherit the shell variable, supply the existing vault path in Claude Code’s settings `env` and verify the resolver there. A missing value leaves MCP writes unattributed.

**Trade-off to state plainly before enabling:** the ledger is free (shell only) and is the
part worth having. The parboil is the experimental half and is off unless its env var is
set — each snapshot is **one extra turn**, wasted entirely on a session that never parks.

## What the guard hooks do

Two `PreToolUse` checks that refuse a tool call before it runs, or in a few cases only warn, and
say what to do instead.
They exist because written rules alone did not stop these mistakes from recurring:

- `vault-lock-guard.py` (on `Edit`, `Write`, `MultiEdit`, `NotebookEdit`, `Bash` and the
  `mcp__obsidian__obsidian_*` tools) — the single owner of the vault write lock
  (`_shared-rules.md` §5). It refuses a write to a note inside `$VAULT_PATH` (`.md`,
  `.canvas`, `.base`, or for a shell command a folder holding one) that bypasses the locked
  writers: the editor tools; the Obsidian tools that write, delete, or change frontmatter or
  tags (their `get`/`list` operations pass); and shell writes — `>`/`>>`, `tee`, `sed -i`, `perl -i`,
  `truncate`, `cp`/`install`/`rsync`/`mv` into the vault, `mv` or `rm` of a vault note,
  `rsync --delete` or `--remove-source-files` and `find -delete`/`-exec rm` on a folder
  holding notes, and python code that writes a vault path. Writes to other files kept in the
  vault (site code, HTML, JSON, scripts, notebooks, build output, binaries) pass, from the
  editor tools and the shell alike, except that a shell command putting a recording, image, PDF,
  office document or archive straight into the vault (a copy, `adb pull`, redirection or python
  image save) gets a warning that does not block it. The refusal names the writer to use
  (`locked-edit.sh`, `locked-ingress.sh` for new files including binaries, `--move` for
  renames). The locked writers themselves, reads, git, and text that merely mentions a vault
  path pass. Without a usable `VAULT_PATH` it checks only the Obsidian tools.
- `bash-guard.py` (on `Bash`) refuses three shell mistakes: a `--replace-whole` (or
  `--move`/`--delete-section`) hash computed inside the argument itself
  (`--replace-whole "$(sha256sum …)"`), which defeats the stale-read check (a hash stored in
  a variable earlier in the same command only draws a note, since a scripted
  read-modify-write does that legitimately); whole-tree staging (`git add -A`/`--all`/`-u`/`.` without paths,
  `git commit -a`); and `pkill -f`/`pgrep -f` whose pattern matches the shell running it:
  any `pkill -f` whose pattern is neither bracketed (`'[r]sync'`) nor anchored to a process
  name (`'^rsync'`), and `pgrep -f` used as a yes/no test (a loop or `if` condition, `-q`,
  output to `/dev/null`, `&&`/`||`), which is then always true, or inside a `bash -c` string or a
  multi-command `ssh` string. It adds a one-line note, never a refusal, for other `pgrep -f` uses and for `rg` patterns written
  as `a\|b` (in ripgrep `\|` is a literal pipe), and for a foreground wait on a background
  task's output file, since the task reports by itself when it ends. Commands printed for the user to run
  themselves are not tool calls, so they are never checked.

**Trade-offs to state plainly before enabling:** the guards read commands with a small
shell parser, not a shell. They miss writes they cannot see (a script file that writes the
vault, `curl -o`, `xargs rm`, other interpreters), and they leave files other than notes
unguarded, although `_shared-rules.md` §5 still asks for the lock on those. A command the parser cannot read passes.
The guard set supports Linux and macOS only; on Windows, native Python does not read Git
Bash's `/c/...` paths as absolute, so vault paths would go unrecognised. The hook subprocess
needs `VAULT_PATH`, as for the MCP adapter above. If you already run your
own vault-lock hook, remove it after wiring this set: two owners of one rule drift apart.

## Steps

Resolve the installed `scripts/` directory beside this loaded commands tree. In each call substitute its absolute path for `<scripts-dir>`; `CLAUDE_CONFIG_DIR` selects settings/state only, not shipped scripts. Shell state does not carry between calls.

1. Wiring scripts own the `jq` prerequisite and its missing-tool error. The MCP adapter also requires Python 3: run `command -v python3` and stop with the OS-specific install hint if absent. Do not duplicate the scripts' `jq` preflight or claim dependencies passed without their results.

2. **Parse and validate `$ARGUMENTS` FIRST, then check only the selected set's scripts.**
   Accepted tokens are a set name (`skill-edit`, `park`, `guard`, `all`) and/or `--remove`, in
   either order, nothing else; absent set name means `all`. Anything else — stop, tell the user
   the usage is `/setup-hooks [skill-edit|park|guard|all] [--remove]`, and run nothing. Then check only
   the scripts the selected set needs — checking every shipped hook script would make `/setup-hooks park` fail
   because a *skill-edit* script is missing, which defeats the point of independent sets.
   Each wiring script also sources `lib-lock.sh` so every set serialises its
   shared `settings.json` mutation. They ship via `/update`; if absent, the user
   hasn't synced yet:
   ```bash
   # skill-edit set (run only if that set is selected)
   ls -1 "<scripts-dir>/skill-edit-marker.sh" \
         "<scripts-dir>/skill-edit-survey.sh" "<scripts-dir>/wire-skill-edit-hook.sh" \
         "<scripts-dir>/lib-lock.sh" "<scripts-dir>/mcp-write-ledger.sh" \
         "<scripts-dir>/resolve-vault.sh" 2>&1
   # park set (run only if that set is selected)
   ls -1 "<scripts-dir>/session-ledger.sh" \
         "<scripts-dir>/parboil-check.sh" "<scripts-dir>/wire-park-hooks.sh" \
         "<scripts-dir>/lib-lock.sh" "<scripts-dir>/mcp-write-ledger.sh" \
         "<scripts-dir>/resolve-vault.sh" "<scripts-dir>/park-preflight.py" \
         "<scripts-dir>/harness-semantics-check.py" 2>&1
   # guard set (run only if that set is selected)
   ls -1 "<scripts-dir>/vault-lock-guard.py" "<scripts-dir>/bash-guard.py" \
         "<scripts-dir>/guard_shell.py" "<scripts-dir>/wire-guard-hooks.sh" \
         "<scripts-dir>/lib-lock.sh" 2>&1
   ```
   If any are missing, instruct the user to run `/update` first, then re-run `/setup-hooks`.

3. **Apply.** Run the matching literal form(s) — one script per selected set (never splice
   the raw argument string into the command line). **Note the contract change:** a bare
   `--remove` used to remove the skill-edit hooks only; it now defaults to `all` and removes
   every set. Say so if the user runs it bare, and offer the targeted forms:
   ```bash
   # skill-edit set:  add / remove
   "<scripts-dir>/wire-skill-edit-hook.sh"
   "<scripts-dir>/wire-skill-edit-hook.sh" --remove
   # park set:        add / remove
   "<scripts-dir>/wire-park-hooks.sh"
   "<scripts-dir>/wire-park-hooks.sh" --remove
   # guard set:       add / remove
   "<scripts-dir>/wire-guard-hooks.sh"
   "<scripts-dir>/wire-guard-hooks.sh" --remove
   ```
   **When several sets are selected, keep the documented sequential order.** All the scripts
   take the same canonical `settings.json` lock across read → merge → atomic `mv`, so
   an accidental concurrent invocation waits instead of losing one set's hooks. Sequential
   execution avoids needless lock contention and keeps the output order deterministic.

   Read each script's result and apply Step 4; only a changed result carries a backup and saved hooks block.

4. **Confirm and report — branch on what each script actually printed**, per set. Report
   only what is in the output; never describe a backup or a `.hooks` block that wasn't
   printed.

   | Script output | Report |
   |---|---|
   | `Updated … Backup: …` plus a `.hooks` block | Show the user the `.hooks` block and the backup path. |
   | `No changes — hooks already in their target state (…)` | Say the settings already match the requested state; no backup was made and nothing changed. |
   | `No changes — no matching hooks for this installation or current config root.` | No matching owned entries remained in those explicit paths; this does not establish absence after an arbitrary config-root migration. |
   | `No settings file at … — nothing to remove.` | Say there were no hooks to remove. |
   | `Warning: VAULT_PATH is unset …` (guard set, alongside either result above) | Relay it: the vault checks stay off until `VAULT_PATH` is set in the settings `env` block. |
   | Non-zero exit (missing `jq`, usage error, unparseable existing settings, produced-invalid-JSON abort) | Settings are unchanged. Show the script's error line verbatim, state the remedy it implies, and stop — do not retry or hand-edit `settings.json`. |

   Whenever the end state is hooks-enabled: **don't assert when they start firing — say how
   to check.** Newly wired hooks may take effect for subsequent tool calls and prompt
   submissions in the *current* session rather than only in new ones, so tell the user to
   confirm by triggering one (edit a file, submit a prompt) and to start a new session only
   if it doesn't fire. They can disable a set any time with `/setup-hooks <set> --remove`.

## Caveats

- The survey reminder points at `_shared-patterns.md` resolved relative to the scripts
  directory (`scripts/../commands/`). This is correct for the standard layout where
  `commands/` and `scripts/` sit together under one `.claude/`. If a user keeps commands
  in a different location from the scripts, the reminder falls back to a generic phrasing.
- This command edits `settings.json` (user-level hooks), **not** `settings.local.json`
  (which Claude Code manages for permission grants). Do not redirect it.
