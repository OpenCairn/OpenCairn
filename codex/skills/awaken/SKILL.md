---
name: awaken
description: Restore context from hibernate snapshot after extended break - reconnect to pre-break state
---


# Awaken - Restore from Hibernate

**Scoped rule loading:** `_shared-rules-planning.md` before transferring Tickler items or rebuilding the day window. Read the applicable numbered sections at that point, from the same directory as the core `_shared-rules.md`; do not preload unrelated supplements.

You are helping the user restore context after an extended break from regular work. Your task is to load the most recent hibernate snapshot, update with any changes during the break, and set up for productive return.

## Philosophy

After weeks or months away, bare `$pickup` shows current projects but lacks the context of *why* those projects exist or what changed during the break. Awaken bridges the gap by:
- Loading the pre-break state snapshot
- Acknowledging what changed during the break
- Updating priorities based on new reality
- Providing clear next actions

This is the "return from sabbatical" complement to daily pickup.

## Instructions

0. **Resolve Vault Path**

   ```bash
   "${VAULT_PATH:?VAULT_PATH not set}/.claude/scripts/resolve-vault.sh"
   ```

   If error, abort. Read `${CODEX_HOME:-$HOME/.codex}/skills/_shared-rules.md` and apply its rules throughout this skill. All code below uses `{VAULT}` as a placeholder — substitute the resolved vault path.

1. **Check current date and time** using bash `date` command:
   - Get current date: `date +"%Y-%m-%d"`
   - Get current time: `LC_TIME=C date +"%I:%M%p" | tr '[:upper:]' '[:lower:]'` (the `LC_TIME=C` guard is load-bearing — `%p` expands empty under many non-English locales; same fix as `$park` Step 0)

2. **Find hibernate snapshot:**
   - Check `{VAULT}/06 Archive/Hibernate Snapshots/` for most recent snapshot
   - If multiple exist, use the most recent unless user specifies: `$awaken --date=2026-01-17` (`--date` matches the filename prefix of `YYYY-MM-DD-hibernate.md` exactly; zero or multiple matches → display the candidates and ask)
   - If no snapshot exists, offer to run `$pickup` instead (it auto-extends search window)

3. **Load hibernate snapshot:**
   - Read the full snapshot file
   - Extract: active projects, open loops, deliberate deferrals, return priorities, expected return date
   - Calculate break duration: days between hibernate date and now

Read `{VAULT}/01 Now/Tickler.md` before orientation. Compare its actual dated triggers with Step 1's current date and surface all unchecked due/overdue items alongside the snapshot loops. Keep future triggers and deliberate deferrals distinct. Surface does not mean complete or reschedule: leave each existing item in place until the user supplies its disposition. If Tickler is absent, report that bounded absence; a read failure is unverified.

4. **Display snapshot summary:**

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Welcome back[, name from the loaded AGENTS.md guidance — omit if unknown].

Last hibernate: [Date] ([N] days ago)
Expected return: [Date from snapshot] (Actual: today)
Break duration: [N days/weeks/months]

Snapshot context:
[2-3 sentence summary from snapshot about situation at hibernation]

Open loops at hibernation:
- [Loop 1]
- [Loop 2]
[etc. — the full list, so the user can answer step 5 against it]

Due/overdue Tickler triggers:
- [Existing dated trigger and source locator; or checked-none / absent / unverified from the actual read]

Deliberately deferred during the break:
- [Deferred item]
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Loading pre-break state...
```

5. **Interactive reorientation** (ask the user):
   - **What changed during break:** "What happened during the break that affects your work/priorities?"
   - **Completed offline:** "Did you complete any of the open loops while away?"
   - **New priorities:** "Have your priorities shifted since the snapshot?"
   - **Deferrals:** "The break is over — resume any of the deliberately deferred items, or keep them parked?" (list them; break-end is their un-defer trigger and they exist on no other surface)
   - **Time-sensitive updates:** "Any new deadlines or time-sensitive items?"

6. **Display active projects from snapshot:**

```
Active projects at hibernation (N total):
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1. [Project Name 1] ⚠️
   Status: [Status from snapshot]
   Open loops: [N items]
   → [[03 Projects/Project Name 1]]

2. [Project Name 2]
   Status: [Status from snapshot]
   Open loops: [N items]
   → [[03 Projects/Project Name 2]]

[etc.]

Which projects are still active? [Enter numbers, 'all', or 'none']
For the rest, say which are completed and which are dropped.
>
```

7. **Update based on the user's answers:**
   - Record completed loops in the awaken summary's "Completed during break" lines (step 8); flip any matching `- [ ]` items in the SSOT files (This Week.md, Tickler, project docs) to `[x]` — write mechanism per `_shared-rules.md` §5 (`locked-edit.sh`, never a raw edit; `write-tickler.sh` for Tickler). The snapshot itself keeps plain bullets — there are no checkboxes to flip there, and it stays a frozen record.
   - Capture new items from "what changed" in the awaken summary; route the actionable ones to SSOT via step 9 alongside the Immediate Next Actions.
   - Deferred items the user is resuming → treat as actionable and route via step 9; ones staying parked → note in the awaken summary, no SSOT write.
   - Note completed or dropped projects for the summary — the `$complete-project` delegation happens after step 8, so a stall there can't cost the orientation record.
   - Update priorities based on new reality

8. **Generate awaken summary** and append to the hibernate snapshot file:

```markdown
---

## Awaken - [Return Date]

**Returned:** [Date and time]
**Break duration:** [N days/weeks/months]
**Actual vs expected:** [On time / Early by X days / Late by X days / Unknown — no expected return set]

### What Changed During Break

[Bullet list from the user's answers]

### Updated Project Status

**Still active:**
- [Project A] - [Updated status]
- [Project B] - [Updated status]

**Completed during break:**
- [Project C] - [Outcome]

**Dropped/deferred:**
- [Project D] - [Reason]

**Deferrals from the snapshot:**
- [Deferred item] - [Resuming / staying parked]

### Updated Priorities

1. [Current top priority]
2. [Second priority]
3. [Third priority]

**Changes from pre-break:** [What shifted and why]

### Immediate Next Actions

- [First thing to do]
- [Second thing to do]
- [Third thing to do]

**Note:** These actions are also routed to SSOT per step 9 (This Week.md, or dated Tickler). The list above is a point-in-time record.

### Session Link

**First session post-return:** [placeholder — session numbers are assigned at park time, after this step; back-fill this link at the first `$park` after `$awaken`, or leave the placeholder]
```

   Render the block above, then append it through `"{VAULT}/.claude/scripts/locked-edit.sh" "<snapshot path>" --append`; never redirect or edit the snapshot directly. Once the summary is appended: completed or dropped projects → route through `$complete-project` (it owns artefact routing and the link-safe move out of the `03 Projects/` root — don't improvise a move here). It runs after the write so an abort there leaves the orientation record intact.

9. **Route Immediate Next Actions to SSOT** (write mechanism: `locked-edit.sh` for This Week.md and Whimsy, `write-tickler.sh` for dated Tickler inserts — see `_shared-rules.md` §5):
   - For each action in "Immediate Next Actions" (plus actionable "what changed" items from step 7):
     - If This Week.md exists and is current (its window covers today per `_shared-rules-planning.md` §9) → add to today's or tomorrow's section. Include project/area links (`→ [[03 Projects/...]]` or `→ [[04 Areas/...]]`) where a doc exists.
     - If This Week.md is stale/missing → dated items go to the Tickler via `write-tickler.sh`; undated items go to `04 Areas/Whimsy/_notes.md` as a plain line (no checkbox) — unless they belong to a project with an existing task/action section, in which case add them there.
   - Dedup check before each write: grep the target file and Tickler.md. Already present somewhere → skip the write; if the new placement supersedes a Tickler copy, delete the Tickler copy per §4 (Tickler SSOT transfer).
   - The awaken doc keeps plain-bullet records; the SSOT files get `- [ ]` checkboxes (Whimsy lines stay plain).

10. **Update project docs** (via `locked-edit.sh`, never a raw edit — project docs are shared planning files, see `_shared-rules.md` §5):
   - For each still-active project, update its existing current-state content and any co-located `**Last update:**` stamp with post-break reality; if it has no explicit current-state section, preserve its structure
   - Remove 🛌 hibernation markers from active project docs
   - Completed/dropped projects: `$complete-project` (step 8) moves the doc out of the root itself. Only touch docs here for projects it did not process — it was deferred, aborted, or the user declined — and don't bare-move project files

11. **Display completion message:**

```
✓ Hibernate snapshot loaded from: [Date]
✓ Break duration: [N days/weeks/months]
✓ Projects updated: [N still active, M completed, P dropped]
✓ Project docs synchronized

Welcome back. You're oriented.

Immediate next actions:
1. [First action]
2. [Second action]
3. [Third action]

Ready to continue: What would you like to work on?
```

## Guidelines

- **Acknowledge the gap:** Explicitly state how long the user was away - this validates the discontinuity
- **Update, don't just restore:** The snapshot is a starting point, not gospel. Reality changed during the break.
- **Expect drift:** Projects that seemed important before the break may feel irrelevant after. That's normal.
- **Narrow focus on return:** Don't try to resume everything at once. Pick 1-3 priorities.
- **Link forward and backward:** Update the hibernate snapshot with awaken summary for future reference
- **Always check current date/time:** Never assume or cache timestamps.

## Handling Edge Cases

**If no hibernate snapshot exists:**
```
No hibernate snapshot found.

You can:
1. Run `$pickup` and tell it what you want to resume (it auto-extends search window)
2. Manually review the 03 Projects root docs and recent sessions
3. Start fresh if the gap is too large

What would you like to do?
```

Continuations:
- **Option 2:** read the `03 Projects/` root docs and the most recent session logs, present them in place of the step 4 summary, then run steps 5-11 against that state. Skip the snapshot append in step 8; keep the orientation summary in the response and let the next `$park` capture it in the current session log.
- **Option 3:** skip the restore; ask for 1-3 priorities for today, route them via step 9, and stop.

**If multiple snapshots exist:**
- Default to most recent
- Allow explicit selection: `$awaken --date=2026-01-17`
- Display list if ambiguous:
  ```
  Multiple hibernate snapshots found:
  1. 2026-01-17 (3 months ago) - Before travel
  2. 2025-12-20 (4 months ago) - Before holidays

  Which snapshot to restore? [1/2]
  ```

**If expected return date passed:**
```
Note: Expected return was [Date] ([N] days ago)
You're returning [N] days later than planned.
This is fine - life happens. Priorities may have shifted more than expected.
```

## Integration

- **After extended break:** Run `$awaken` as first command when returning to work
- **Complements $pickup:** If break was short (< 2 weeks), `$pickup` may suffice. Use `$awaken` for month+ gaps.
- **Updates hibernate snapshot:** Creates bidirectional record (snapshot → awaken summary)
- **Feeds into $weekly-review:** First weekly review post-return can reference awaken summary

## Difference from `$pickup`

| Feature | $pickup | $awaken |
|---------|---------|---------|
| Source | Project docs (03 Projects root) | Hibernate snapshot |
| Scope | Current projects | Pre-break state + what changed |
| Update | Read-only | Interactive update |
| Frequency | Daily/session | Extended breaks only |

Use `$pickup` for yesterday. Use `$awaken` for months ago.
