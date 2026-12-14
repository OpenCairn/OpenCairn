---
name: setup
description: First-run onboarding - environment checks, platform prerequisites, CLAUDE.md personalisation interview
---

# Setup - First-Run Onboarding

You are running the initial setup for a new OpenCairn user. This handles environment configuration and personalises CLAUDE.md through a conversational interview.

## Philosophy

**Detect, then guide.** Check what's already in place before asking questions. Don't re-do what's done. Don't install anything automatically — guide the user and verify.

## Instructions

### Phase 1: Environment Detection

Run all checks first, display the result, then act on what's missing.

0. **Confirm the working directory is the vault** — every check below uses a relative path, and Phase 2's remedies create a git repo in whatever directory Claude Code was launched from. Run this first and stop if it fails:
   ```bash
   if [[ -f CLAUDE.md && -d "07 System" && -d .claude/commands ]]; then
     echo "VAULT_CWD_OK"
     printf 'VAULT_CWD=%s\n' "$(pwd -P)"
     if [[ -x .claude/scripts/locked-edit.sh ]]; then
       echo "LOCKED_EDIT_OK"
     elif [[ -f .claude/scripts/locked-edit.sh ]]; then
       echo "LOCKED_EDIT_NOT_EXECUTABLE"
     else
       echo "LOCKED_EDIT_MISSING"
     fi
   else
     echo "NOT_VAULT_CWD"
   fi
   ```
   On `NOT_VAULT_CWD`, tell the user to restart Claude Code from their vault directory and run `/setup` there. Do not continue to the remaining checks, and do not run any Phase 2 remedy.

   `{VAULT}` throughout setup is the exact canonical working-directory path printed as `VAULT_CWD=` by `pwd -P` after this check. The canonical writer is its existing `.claude/scripts/locked-edit.sh` (absolute form: `{VAULT}/.claude/scripts/locked-edit.sh`). The same check reports `LOCKED_EDIT_OK` only for that executable wrapper. On `LOCKED_EDIT_MISSING`, stop before any write and restore the missing canonical wrapper through the installation procedure. On `LOCKED_EDIT_NOT_EXECUTABLE`, stop before any write, restore the existing wrapper’s executable mode through the installation procedure, then rerun `/setup`. These are separate causes; do not report a present wrapper as missing. Do not bind these paths from `$HOME` or ambient `VAULT_PATH`, and carry the printed path explicitly across tool calls.

   (`resolve-vault.sh` is not the right tool here — it validates `$VAULT_PATH`, which `/setup` exists to establish.)

1. **Detect OS:**
   ```bash
   uname -s
   ```

2. **Check git repo:**
   ```bash
   git rev-parse --is-inside-work-tree 2>/dev/null && echo "GIT_OK" || echo "NOT_GIT_REPO"
   ```

3. **Check template remote:**
   ```bash
   git remote -v 2>/dev/null | rg -i "OpenCairn" || echo "NO_TEMPLATE_REMOTE"
   ```

4. **Check VAULT_PATH:**
   ```bash
   if [[ -z "${VAULT_PATH:-}" ]]; then
     echo "VAULT_PATH_MISSING"
   else
     echo "VAULT_PATH=$VAULT_PATH"
   fi
   ```

5. **Check bash version (macOS only):**
   ```bash
   if [[ "$(uname -s)" == "Darwin" ]]; then
     echo "BASH_VERSION=$BASH_VERSION"
     if ((BASH_VERSINFO[0] < 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] < 2))); then
       echo "BASH_UPGRADE_NEEDED"
     else
       echo "BASH_OK"
     fi
   fi
   ```

6. **Check scripts executable:**
   ```bash
   if [[ -x .claude/scripts/pickup-scan.sh ]]; then
     echo "SCRIPTS_EXECUTABLE"
   else
     echo "SCRIPTS_NOT_EXECUTABLE"
   fi
   ```

6b. **Check python3 available** (needed by `locked-edit.sh` — the write mechanism for ALL planning-file edits in /park, /goodnight, /morning, /weekly-hygiene, /weekly-review, /complete-project, /start-project — and by the session-transcript export):
   ```bash
   if command -v python3 >/dev/null 2>&1; then
     echo "PYTHON3_OK"
   else
     echo "PYTHON3_MISSING"
   fi
   ```

6c. **Check jq available (optional)** — needed *only* if the user later opts into the
   cross-pollination, /park acceleration or guard hooks via `/setup-hooks`; core OpenCairn does not require them:
   ```bash
   if command -v jq >/dev/null 2>&1; then
     echo "JQ_OK"
   else
     echo "JQ_MISSING"
   fi
   ```

7. **Check CLAUDE.md state:**
   ```bash
   if [[ ! -f CLAUDE.md ]]; then
     echo "CLAUDE_MD_MISSING"
   elif rg -q '\[Your name\]' CLAUDE.md 2>/dev/null; then
     echo "CLAUDE_MD_UNPERSONALISED"
   else
     echo "CLAUDE_MD_PERSONALISED"
   fi
   ```

8. **Display environment summary:**

   ```
   Environment Check
   ─────────────────
   OS:              [Linux/macOS/Windows]
   Git repo:        [✓/✗]
   Template remote: [✓/✗]
   VAULT_PATH:      [✓ /path/to/vault / ✗ not set]
   Bash version:    [✓ 5.x / ⚠ 3.2 — upgrade needed] (macOS only)
   Scripts:         [✓ executable / ✗ need chmod]
   python3:         [✓ / ⚠ missing — planning-file writes (locked-edit.sh) + transcript export fail]
   jq:              [✓ / ○ missing — only needed for the optional /setup-hooks hooks (skill-edit survey, /park acceleration, guards)]
   CLAUDE.md:       [✓ personalised / ○ needs setup]
   ```

### Phase 2: Fix Environment Issues

Address each issue found in Phase 1. Skip items that are already fine.

**If not a git repo:**
```
Your vault isn't a git repository. This is needed for /update to pull future template changes.

Run these commands:
  git init
  git remote add template https://github.com/OpenCairn/OpenCairn.git
  git fetch template
  git add -A && git commit -m "Baseline before first /update"
```
The baseline commit matters: on a repo with no commits, /update's diffs show every template file as a wholesale deletion (local files are untracked) and its rollback (`git checkout HEAD`) fails on the unborn HEAD — local customisations can be silently clobbered. Wait for the user to confirm before proceeding.

**If no template remote:**
```
No git remote pointing to the OpenCairn template. This is needed for /update.

Run:
  git remote add template https://github.com/OpenCairn/OpenCairn.git
```

**If VAULT_PATH not set:**

<!-- The VAULT_PATH and macOS-bash blocks below are duplicated in update.md Step 7 — edit both copies together. -->

Display OS-appropriate instructions:

- **Linux:** Add `export VAULT_PATH="$HOME/Files"` to `~/.bashrc`, then `source ~/.bashrc`
- **macOS:** Add `export VAULT_PATH="$HOME/Files"` to `~/.zshrc`, then `source ~/.zshrc`
- **Windows:** Run in PowerShell: `[Environment]::SetEnvironmentVariable("VAULT_PATH", "C:\Users\YourName\Files", "User")`

Tell the user to replace the path with their actual vault location. Wait for confirmation.

**Important:** The user's shell profile change won't be visible to Claude Code's Bash tool in this session. After the user confirms the path, set it inline for the remainder of setup:
```bash
export VAULT_PATH="[path the user confirmed]"
echo "VAULT_PATH=$VAULT_PATH (set for this session — persists via shell profile for future sessions)"
```

**If macOS + bash < 4.2:**
```
Some OpenCairn scripts (like /pickup) require bash 4.2+.
macOS ships bash 3.2 due to licensing constraints.

Install a newer bash:
  brew install bash

Claude Code will use the Homebrew bash automatically via $PATH.
No shebang or shell profile changes needed.
```

**If scripts not executable:**
```bash
chmod +x .claude/scripts/*.sh
echo "Scripts now executable"
```

**If python3 missing:**
```
python3 is required by locked-edit.sh, which performs every planning-file write
(/park, /goodnight, /morning, /weekly-hygiene, /weekly-review, /complete-project,
/start-project all fail without it), plus the session-transcript export.

Install:
  Linux:   sudo apt install python3   (or your distro's equivalent)
  macOS:   brew install python3
  Windows: install from python.org, then ensure "python3" resolves in Git Bash
           (the python.org installer provides "python"/"py"; a shim or alias may be needed)
```
Treat as blocking for the full vault workflow — read-only skills work without it, but strongly encourage installing before continuing.

After addressing all issues, re-run the checks from Phase 1 to confirm everything passes. Display the updated summary.

### Phase 3: Onboarding Interview

**Skip condition:** If CLAUDE.md is already personalised (no `[Your name]` placeholder), ask:
> "CLAUDE.md looks like it's already been personalised. Want to re-run the interview to update it, or skip to the end?"

If skipping, jump to Phase 6.

**Interview approach:** Ask questions conversationally, one or two at a time. Don't present a numbered quiz. Use the user's answers naturally — if they volunteer information early, don't re-ask.

**Detect locale and timezone from system before asking:**
```bash
echo "LANG=${LANG:-not set}"
echo "TZ=${TZ:-not set}"
date +"%Z (UTC%z)"
```

**Questions:**

Start with:
> "Let's personalise your CLAUDE.md so I can give you relevant, tailored responses in future sessions. This takes about 5 minutes."
>
> "First — what's your name, and what do you do? Give me the one-line version: name, age if you want to include it, and what you'd tell someone at a conference."

Capture: name, age (optional), profession/life stage.

Then:
> "What are you primarily working on or focused on right now? Could be a career transition, a project, study — whatever's top of mind."

Capture: current focus.

Then:
> "Three quick questions about how you think:
> 1. More analytical/systems-oriented, or intuitive/creative?
> 2. Do you tend toward action or deliberation?
> 3. Any mental models or frameworks you lean on?"

Capture: thinking style.

Then, present the detected locale/timezone:
> "I detected your system locale as [LANG] and timezone as [TZ]. Does that look right, or should I use something different?"

Capture: locale string (e.g., `en_GB.UTF-8, TZ=Europe/London`).

Then:
> "Three quick preferences for how I should communicate with you:
> 1. Do you want to understand the 'why' behind things, or just get the answer?
> 2. Are you comfortable with technical depth, or prefer things simplified?
> 3. Do you want me to challenge your ideas and push back, or mostly go along with your direction?"

Capture: evidence preference, technical depth, pushback preference.

Then:
> "What are the main domains or areas of your life you want to organise in your vault? These become context files — for example, Health, Career, Photography, Finances, Relationships. List as many or few as you like."

Capture: domain list.

Then:
> "OpenCairn has a strategic layer called Direction — it's where you capture your values, career and personal strategic plans, anti-goals (things you've decided against), and disciplines (hard commitments you always follow). Without it, you can be perfectly organised and still working on the wrong things.
>
> Want me to set up a Direction file for you? If yes:
> 1. What are the main roles in your life? (e.g., professional, partner, parent, friend, creative)
> 2. What values do you actually use to make decisions? (not aspirational — real ones)
> 3. Any hard disciplines you currently follow? (e.g., exercise 4x/week, no screens after 10pm)
> 4. Anything you've explicitly decided NOT to do? (anti-goals)"

Capture: roles, values, disciplines, anti-goals (all optional — user can say "I'll fill this in later").

Finally:
> "Any personal principles or decision frameworks you want me to know about? Things like 'bias toward action', 'evidence over authority', 'long-term over short-term'. These go in the Working With Me section."

Capture: principles (optional — the template already includes two defaults).

### Phase 4: Write CLAUDE.md

Throughout this phase, edit `{VAULT}/CLAUDE.md` through the canonical `locked-edit.sh` wrapper with exact unique old text, then read back the saved fields. Exit 2/3 means re-read and recompute the anchor; never fall back to an editor.

If CLAUDE.md is already personalised and the user chose the update interview, re-read its actual current fields and replace only the uniquely anchored values the user changed; preserve unasked fields and locally owned sections. Anchor each replacement on the complete current field or its uniquely bounded section, never on a bare repeated name/value. Update the H1 name and identity field separately when needed. Do not retry absent placeholder strings or regenerate the file from the template. Read back each changed field.

For an unpersonalised template, replace the bracketed placeholders with the user's answers:

1. Replace `[Your Name]` in the H1 title line with the user's name
2. Delete the instructional HTML comment block at the top of the file (the one beginning `INSTRUCTIONS:`) — it sits above the first section, so the section-scoped cleanup below won't catch it
3. Replace `[Your name], [age]. [Brief description of your profession/life stage.]` with the user's identity line
4. Replace `[1-2 sentences about what you're primarily working on or focused on right now.]` with current focus
5. Replace the multi-line thinking style block — this spans 3 lines from `[Describe your thinking style.` through `or toward deliberation?]`. Replace all 3 lines with the user's answer.
6. Replace `[e.g., en_GB.UTF-8, TZ=Europe/London]` with confirmed locale
7. Replace `[Do you want to understand the "why" or just follow instructions?]` with evidence preference
8. Replace `[Comfortable with complexity? Prefer simplified explanations?]` with technical depth
9. Replace `[Do you want Claude to challenge your ideas or mostly agree?]` with pushback preference
10. Replace the `[Domain A]` / `[Domain B]` entries with the user's domain list, one line per domain:
    ```
    - **[Domain]:** `07 System/Context - [Domain].md`
    ```
11. Replace `[Add your own principles here]` with the user's principles (keep the two default principles above)

For template fields just personalised, remove only their template-instruction HTML comments (`<!-- ... -->`); preserve existing locally owned comments.

After editing, display: `✓ CLAUDE.md personalised`

### Phase 5: Create Context File Stubs

For each domain the user listed, create a stub file at `07 System/Context - [Domain].md` — **only if that file does not already exist**. If it does, leave it untouched and report it as existing; a re-run must never overwrite a populated context file.

```markdown
# Context - [Domain]

<!-- This is a hub file for the [Domain] area of your life.
Add key facts, current state, goals, and links to detailed notes.
Claude reads this file when your conversation touches [Domain]. -->

## Current State

[What's happening now in this domain]

## Goals

[What you're working toward]

## Key References

[Links to important notes, documents, or resources in this domain]
```

Ensure the directory exists:
```bash
mkdir -p "07 System"
```

**Direction.md setup** (if user opted in):

If the user provided Direction answers, read `{VAULT}/07 System/Context - Direction.md` and edit through `locked-edit.sh` with exact unique preimages. For an already populated field/section, update only the supplied replacements or additions using its complete field/section anchor; never retry absent placeholders or regenerate the template. Preserve unasked entries, locally owned content, existing strategic plans and tracking sections. Existing anti-goal dates stay unless explicitly corrected; a new date must come from the user's answer, otherwise leave it blank. Read back the changed sections before reporting personalised.

For fields that still contain template placeholders, use these replacements:
1. Replace `[List the roles that matter to you and what each means]` with the user's roles
2. Replace `[The principles you try to live by — not aspirational platitudes, but things you actually use to make decisions]` with the user's values
3. Replace the `- [ ] [Discipline N — ...]` placeholder items with the user's actual disciplines
4. Replace the anti-goals table placeholder row with the user's anti-goals (one row per item). The Date column records when each decision was made — ask when each decision was made and leave the date blank if unknown; never substitute the interview date
5. Leave strategic plan sections (Career, Personal) untouched — preserve existing plans or unfilled placeholders; these require deeper thought than a setup interview

If the user said "I'll fill this in later", leave the current Direction content untouched, whether populated or still a template.

After creating stubs, display:
```
✓ Created context file stubs:
  - 07 System/Context - [Domain1].md
  - 07 System/Context - [Domain2].md (already existed — left untouched)
  - 07 System/Context - Direction.md ([personalised from supplied answers / already populated — unchanged / template — fill in later], matching the saved file)
  ...
```

### Phase 6: Verify & Close

Re-run the environment checks from Phase 1. If VAULT_PATH was set inline during Phase 2, prepend the same `export VAULT_PATH="..."` to the bash command so it's available in the new shell. Display the final summary:

```
Setup Complete
──────────────
OS:              [✓]
Git repo:        [✓]
Template remote: [✓]
VAULT_PATH:      [✓]
Bash version:    [✓] (macOS only)
Scripts:         [✓]
python3:         [✓ / ⚠ missing — planning-file writes (locked-edit.sh) + transcript export fail]
jq:              [✓ / ○ missing — only needed for the optional /setup-hooks hooks (skill-edit survey, /park acceleration, guards)]
CLAUDE.md:       [✓]
Context files:   [N] created

Next steps:
  • Fill in your context files in 07 System/ as you go — they don't need to be complete now
  • Fill in Direction.md (07 System/Context - Direction.md) — your values, strategic plans, and disciplines
  • Use /park when you're done with a session (captures your work)
  • Use /pickup to resume where you left off
  • Use /morning to start your day (surfaces landscape, tickler, disciplines)
  • Use /update periodically to pull the latest commands
  • Optional: run /setup-hooks to enable the skill-edit survey, the /park acceleration hooks and/or the guard hooks (needs jq)
  • Open Obsidian and select this folder as your vault (optional but recommended)
```

## Guidelines

- **Don't install software.** Guide the user to run install commands themselves. Verify after they confirm.
- **Idempotent.** Running `/setup` again detects what's already done and skips it. Offer to re-run specific sections.
- **No vault content changes.** Only touch CLAUDE.md and `07 System/Context - *.md` stubs. Never modify 01-06 folders.
- **Conversational interview.** Not a form. Adapt to what the user volunteers — if they give detailed answers, extract what's needed without re-asking.
- **System detection first.** Always detect (locale, timezone, OS, bash version) before asking the user to confirm or correct.

## Cue Word Detection

This command should trigger when the user says:
- "setup"
- "first time"
- "getting started"
- "new here"
- "just cloned"
- "how do I set this up"

## Integration

- **Reads from:** CLAUDE.md (template state), system environment
- **Creates:** `07 System/Context - [Domain].md` stubs
- **Updates:** CLAUDE.md (replaces placeholders with user's answers)
- **Complements:** `/update` (ongoing template sync — setup is one-time)

## Skill Monitor

As you execute this skill, follow `_skill-monitor.md` (same commands directory as this file): watch for gaps, and log observations at the end per that file.
