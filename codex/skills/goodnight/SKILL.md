---
name: goodnight
description: End-of-day close-out - accountability, route undone items, daily report
---

# Goodnight - End-of-Day Status Report

**Scoped rule loading:** `_shared-rules-planning.md` before task carry-forward/window maintenance; `_shared-rules-reviewer.md` before audit preparation; `_shared-rules-content.md` before provenance or structural operations. Read the applicable numbered sections at that point, from the same directory as the core `_shared-rules.md`; do not preload unrelated supplements.

You are running the user's end-of-day operational close-out. This is a technical/PM-focused review - think engineering standup for yourself, not therapy session.

## Philosophy

The goal is clean handoff to tomorrow-you:
- **Inventory** - what's the state of everything?
- **Accountability** - what got done?
- **Context** - what would tomorrow-you need to know to hit the ground running?

This is the complement to `$morning` - morning surfaces the landscape, goodnight closes the books.

## Instructions

**Write mechanism — applies to every step below.** All mutations of `This Week.md`, `Tickler.md`, and project/area hub files in this skill go through `locked-edit.sh`, never a raw edit (see `_shared-rules.md` §5 — incl. the `write-tickler.sh`-vs-`locked-edit.sh` split for Tickler and exit-code handling). For This Week.md day-section edits (item moves in Step 9), use `--replace` — NOT `--append`, which adds at EOF outside any day section. Step 10's collapses use `--show-section` then `--delete-section`.

### 0. Resolve Vault Path

Determine the vault base path. Run:

```bash
"${VAULT_PATH:?VAULT_PATH not set}/.claude/scripts/resolve-vault.sh"
"$VAULT_PATH/.claude/scripts/check-archive-layout.sh" --enforce "$VAULT_PATH"
```

If error, abort. Read `${CODEX_HOME:-$HOME/.codex}/skills/_shared-rules.md` and apply its rules throughout this skill. All code below uses `{VAULT}` as a placeholder — substitute the resolved vault path.

**Mode selection:** For a `$morning` catch-up invocation, continue at **Catch-up mode** below and return after it. For a deferred debrief invocation, run C3 and return. Otherwise continue with the nightly steps.

For the nightly flow, read **Caller contract**, **Evidence** and **Inventory** in the [shared close-out protocol](../_closeout.md) before Step 2’s reads and the first content edit. Retain pre-edit reads as they occur. Catch-up C1 initialises separately per date; C2/C3 remain caller-owned reconciliation/debrief steps. If review is unavailable, preserve any work already saved, name the blocker and return incomplete; do not run export/provenance or claim completion.

**Check / Missing ledger.** Collect close-out judgement calls and missing details silently. Never invent a missing value; omit it and retain its destination for the conditional completion lines. These lines do not replace the normal debrief, an unresolved user decision's task home or an incomplete-review verdict.

### 1. Check current date/time and concurrent sessions

```bash
date +"%A, %d %b %Y — %H:%M %Z"  # friendly display with time and timezone
date +"%Y-%m-%d"                   # for file paths and session timestamp
TODAY="$(date +%F)"
SESSION_DIR="{VAULT}/06 Archive/OpenCairn/Session Logs"
SESSION_LOG="$SESSION_DIR/$TODAY.md"
[ "$(dirname "$SESSION_LOG")" = "$SESSION_DIR" ] || { echo "ERROR: session log escaped current-log directory: $SESSION_LOG" >&2; exit 1; }
printf 'Session log path: %s\n' "$SESSION_LOG"
```

**Path invariant:** today's active log is directly under `Session Logs/`, never its `YYYY/` archival subfolder. Use the exact displayed path throughout this run. Shell variables do not persist between tool calls, so re-derive and assert `SESSION_LOG` inside each later session-log call rather than reconstructing it from an archived path.

**Concurrent session check:** Count active Claude Code instances plus other Codex instances (excluding this Codex process):

```bash
command -v pgrep >/dev/null || exit 0
ACTIVE_CLAUDE=$(pgrep -c -x claude || true)
ACTIVE_CODEX=$(pgrep -c -x codex || true)
OTHER_AGENTS=$(( ACTIVE_CLAUDE + ACTIVE_CODEX - 1 ))
[ "$OTHER_AGENTS" -lt 0 ] && OTHER_AGENTS=0
echo "Other active agent sessions: $OTHER_AGENTS"
```

If `pgrep` is unavailable (e.g. Git Bash on Windows), skip this check silently. If `OTHER_AGENTS > 0`, display a non-blocking notice and proceed:

```
ℹ N other active agent session(s). Concurrent writes are safe (locked per _shared-rules.md §5), and sessions parked after this point are caught by Step 14's post-write reconciliation. Parking them first keeps the daily report most coherent — say so now if you'd rather do that.
```

Do not block waiting for a reply — the reconciliation machinery (Steps 2 and 14) exists precisely so goodnight can proceed safely. Pause only if the user actually interjects.

### 2. Gather Today's Activity (auto)

Read and compile:
- **This Week.md:** Read `{VAULT}/01 Now/This Week.md` (if it exists and today falls within the date range) — find today's day section. Checked items (`[x]`) show closed state, unchecked (`[ ]`) show open state; their section location alone does not establish a completion date. This is the richest single source for what was planned vs what happened
- **Today's sessions:** Check `{VAULT}/06 Archive/OpenCairn/Session Logs/YYYY-MM-DD.md` for today's date
- **Project states:** Read the `03 Projects/` root docs directly (root = active; folder location is status)
- **Session outcomes:** Note what each session accomplished (for the Sessions list)
- **Candidate open loops:** Extract unchecked items (`- [ ]`) from today's day section in This Week.md, plus due items from Tickler.md. Session files are historical records — open loops were routed to SSOT at park time
- **Blockers:** Read `## Blockers` from the newest earlier daily report and apply Step 8's carry rule to it now, so Step 5 presents the list Step 8 will write

**Capture session-file baseline** (load-bearing for Step 14's post-write concurrent-session reconciliation — do NOT rely on remembering this later):

```bash
TODAY="$(date +%F)"
SESSION_DIR="{VAULT}/06 Archive/OpenCairn/Session Logs"
SESSION_LOG="$SESSION_DIR/$TODAY.md"
[ "$(dirname "$SESSION_LOG")" = "$SESSION_DIR" ] || { echo "ERROR: session log escaped current-log directory: $SESSION_LOG" >&2; exit 1; }
STEP2_NEXT=$("{VAULT}/.claude/scripts/next-session-number.sh" "$SESSION_LOG")
STEP2_LAST_N=$((STEP2_NEXT - 1))
echo "Step 2 baseline: $STEP2_LAST_N session(s) present (next would be $STEP2_NEXT)"
```

**⛔ CHECKPOINT:** Display the literal line `Step 2 baseline: N session(s) present (next would be M)` in your response. Step 14's reconciliation compares against this number — if it's not on the page, the comparison is being done from internal memory rather than observable state. Shell variables don't persist between shell calls; the displayed number is the source of truth for Step 14.

**Important:** Store the rest of the gathered data in working memory - it's a DRAFT inventory, not ground truth.

### 3. Pre-Verification Debrief (BEFORE presenting report)

**This step happens BEFORE presenting the status report.** The goal is to update your working model with reality before presenting outdated information.

**Calendar check.** Look for a calendar connector — among deferred or not-yet-loaded tools too — before concluding there is none. List the user's calendars and read the ones the user owns or can edit for the whole day being checked, passing the timezone `date` reports; read-only subscriptions (holidays, public feeds) carry events the user never committed to. Skip cancelled and declined events. An all-day event counts if it covers the day (`end.date` is exclusive). **⛔ Emit `Calendar: N events on [Day DD Mon], [start]–[end] [TZ], from [calendars read]`**, then the events as a numbered list with start times; N = 0 gets one re-read before it is reported. With no connector, or a read that fails, emit `Calendar: not read — [reason]` and ask without the list. The read is one-way: never create, change or delete events.

Run the calendar check for today, then ask (drop the calendar question when no events were listed):
> "Before I show today's report, let me check: which of the calendar items above did you actually do? Did you complete anything else outside parked agent sessions today? Any tasks from earlier sessions that are now done?"

Wait for response.

**Calendar answers:** a calendar event is not evidence it happened, so record only what the user answers. Hold the answered events for the daily report's `## Calendar` section (Step 8): `✓` for done, `✗` for not done, keeping any qualifier the user gave. Leave out events the user didn't address; don't ask about them again. A done event that is also an unchecked task in This Week.md or the Tickler goes through Step 4.

**If the user provides completions:**
1. Update your working memory (mark those items as completed in your draft)
2. **Update SSOT files immediately** (see Step 4) — This Week.md, Tickler, project files
3. Then proceed to Step 5 with the corrected data

**If the user says "no" or "nothing":** Proceed to Step 5 with original data. When events were listed, a bare "no" or "nothing" records no `✗`: leave them out under **Calendar answers** unless the user says none were done.

### 4. Update SSOT Files for Completed Loops

When the user reports a loop is complete, update the SSOT files (not session docs — those are historical records with plain bullets):

1. **Update This Week.md:** If This Week.md is current and the completed item appears as unchecked in today's day section, mark it `[x]` via `locked-edit.sh --replace` (never a raw edit — This Week.md is a shared planning file, see `_shared-rules.md` §5).
2. **Update Tickler.md:** If the completed item appears in Tickler, delete the line.
3. **Update project file:** If the item is scoped to a project, mark it complete in the project file.
4. **Confirm the update:** Display brief acknowledgement:
   ```
   ✓ Marked complete: "LOOP_TEXT" (in This Week.md / Tickler / Project)
   ```

**Why update immediately:** Prevents the same loop from appearing as open in future `$morning`, `$goodnight`, `$pickup`, or `$weekly-review` runs.

### 5. Present Status Report

**Now** display the report using your corrected working memory:

```
## Today's Report — [Day], [DD] [Mon] [YYYY] — [HH:MM TZ]

**Projects touched:** [list]
**Sessions:** [count]

### Sessions
1. [Topic] — [outcome]
2. [Topic] — [outcome]
...

### Blockers
- [The carried list from Step 2, earlier lines verbatim — not rebuilt from memory]
```

### 6. Mid-Flow Corrections

**If the user corrects you during the report** ("actually that's done", "I finished that earlier"):

1. **Acknowledge immediately:** "Got it, marking that complete."
2. **Update SSOT files** (same process as Step 4) — This Week.md, Tickler, project files
3. **Update your working memory** - do NOT re-read session files (you'll get stale data)
4. **Continue with corrected state** - don't re-display the whole report

**Critical:** Retain the user's correction as authoritative. Later required currency/coherence reads must reconcile against that correction, never revert it from an older session summary.

### 7. Additional Captures (brief, optional)

Ask:
> "Anything else not captured? New blockers, decisions made, or items to add?"

- If yes: add to inventory. Don't add to session files — captures route as follows:
  - Activity outside parked agent sessions (wander/exercise/social/admin/errands) → daily report's `## Outside-Agent` section
  - New blockers → daily report's `## Blockers` section
  - New decisions / actionable items → relevant SSOT (This Week.md day section, project file, or Tickler) — NOT the daily report (the daily report is archival; SSOT files surface in `$morning` and `$pickup`)
- If no: proceed

### 7b. Stranded Claude-internal work product (day-scope net)

`$park` Step 4 catches these per session; this step is the last net of the day, for sessions that ended without a park. Run `find ~/.claude/plans -type f -mtime -1` and Read each hit that hasn't already been migrated — a sub-agent's output (`*-agent-*.md`) is a separate document from its parent plan and gets its own verdict, per that step. Migrate standalone reference material to its semantic vault home; leave spent execution plans. If no parked session/action evidence attributes a plan, mark it `unattributed` and ask whether it was executed: in interactive mode ask now; in catch-up mode ask in the deferred debrief. Do not assume either spent or still needed.

Output: `✓ No stranded work product` or `🔧 Migrated N item(s): [paths]`.

### 8. Generate Daily Report

Run the **Completion check** below before copying any checkmarks. Create `{VAULT}/06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD.md` via §5 (`--replace-whole MISSING`). On resume or catch-up extend the existing report from a fresh snapshot. Never recapture a routed or collapsed day.

**Include the goodnight session itself as the last numbered entry in the Sessions list.** The goodnight session log entry is written later (Step 14), but the Daily Report is the user-facing day index and should enumerate every session — including the goodnight close-out itself. Plan the topic/outcome line at Step 8 to match the entry you'll write at Step 14 so the two stay in sync. The reorder constraint (Step 8 before Step 14) is non-negotiable because Step 14's `### Files Created` references the Daily Report path — the Daily Report must exist on disk first.

```markdown
# Daily Report - [Day], [Date]

## Today's Plan

[Include today's day section from This Week.md here (the `## [Day] [DD] [Mon]` heading and all items under it). Convert any `- [ ]` to plain `- ` bullets and only checks evidenced for this day to `- ✓` — the daily report is an archival record, not a task SSOT. Keep checkboxes on live task surfaces, not in this archival copy. If This Week.md doesn't exist or today falls outside the date range, omit this section.]

## Sessions
1. [Topic] — [outcome]
2. [Topic] — [outcome]
...
N. **Goodnight: [Brief Topic Summary]** — [one-line outcome matching the Step 14 session entry]

## Calendar
- ✓ [HH:MM or all-day] [Event title as on the calendar] [— user's qualifier, if any]
- ✗ [HH:MM or all-day] [Event title as on the calendar]
[Only events the user answered in Step 3 (C3 for a caught-up day). Omit section entirely if the calendar was not read, had no events, or no event was answered.]

## Outside-Agent
- [Off-Claude activity surfaced in Step 3 (pre-verification debrief) or Step 7 (additional captures) — wander/exercise/social/admin/errands done outside the assistant. Useful end-of-day signal that wouldn't otherwise be recorded anywhere. Omit section entirely if nothing to record.]

## Blockers
- [Item] — waiting on [what]

---
*Links:*
- Sessions: [[06 Archive/OpenCairn/Session Logs/YYYY-MM-DD]]
- Previous: [[06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD]] (yesterday if exists)
```

#### Completion check (nightly and catch-up)

Before capturing the plan, read **all** This Week day sections, including ticks under summaries, future dates and the year boundary. Inventory each real checked leaf by full action, links, parent, occurrence and scheduled date. Resolve dates against the window with `date -d`. Read the linked session's outcome and Next Steps/Pickup, including late sessions even if already indexed. Accept only explicit user confirmation of the occurrence and done day, a session establishing both, or note history (`git -C "{VAULT}" log -p -- "01 Now/This Week.md"`) showing that exact open→checked change on an unambiguous local day. A mention, stale open status, copied check, batch save spanning days, mtime, placement or tick alone cannot date it. Honour explicit corrections. Preserve pending conditions. Never merge recurrences by wording. Leave unresolved/conflicting cases in place and emit `Missing: [action, scheduled day] — [date or match unclear]`.

Set the cutoff to Step 1's day nightly, the iteration day in C1, yesterday in C2. Include earlier completions even outside C1's window. Leave later work alone (including this morning's). Keep mixed open blocks and carried progress intact per Step 9. Do not extract their ticks or treat progress as another completion. In a fresh report capture undated or carried checks as plain leaves with a continuation explaining their status, without a leading ✓. Credit only the evidenced day. Do not remove ordinary same-day ticks from a verbose plan before Step 10.

After saving the pre-routing report, reconcile each occurrence against **its done date's report**. This is the sole exception to a frozen plan. Reuse the same plan leaf (mark it ✓ if needed), otherwise insert one `- ✓` under `### Finished ahead of [planned day]` for early work or `### Finished` for a loose same-day outcome. Keep it inside the copied day before Sessions. A summary or session mention alone is not a counted leaf. Preserve all links and continuation text. Check for an existing occurrence even with different wording. Never rebuild a closed plan from This Week. If the destination, match or evidence is unsafe, retain the source and flag it.

For early or loose standalone ticks outside mixed blocks use the recipe below twice per occurrence. Stage a private scratch JSON file `DECISION` with ISO `done`, `planned`, `through` (cutoff), `proof` (user, session or history), `citation` (dated evidence including ISO done day), literal source `heading` and `tick`, and `week_sha`, `report_sha` (SHA-256 of reviewed bytes). Set `keep` to the plain schedule line retaining any fixed time and plan link, otherwise empty. Set `leaf` to the exact existing plan bullet after confirming identity and full details, or null for a new occurrence. On retry explicitly match a landed row as `leaf`. Never select a different recurrence to resolve a collision. For fenced files, multiline or complex matches use the same sequence with reviewed exact splices via §5 `--replace-whole` against each snapshot hash.

1. Run Step 10's counter on the original destination report and log. Set `PHASE=report` and run the recipe. Inspect the saved plan and verify exactly one correct closed leaf. Run Step 10's counter on that report and log and show the result. Check the closed delta (+1 for a new or newly closed leaf, zero on reuse) and total (+1 only for a new leaf). Stop on any mismatch.
2. For an already collapsed destination include `summary` as [old, new] full lines per Step 10, even if identical. Run the recipe with `PHASE=week`, the verified report's new hash and the **original** week hash. Recheck the evidence and log immediately before and after. For a verbose destination finish Step 10 after routing. Never strip context needed by open work. Apply §5 postchecks after each write.

<!-- BEGIN FINISHED TASKS -->
```bash
python3 - "${DECISION:?}" "${PHASE:?}" <<'PY'
from datetime import date
from hashlib import sha256
from pathlib import Path
import json, os, re, subprocess, sys

def require(ok, reason):
    if not ok:
        sys.exit("STOP: " + reason)

def snapshot(path, key):
    data = path.read_bytes()
    require(sha256(data).hexdigest() == d[key], "changed " + path.name)
    return data.decode("utf-8")

def unique(lines, value):
    require(value and lines.count(value) == 1, "missing or ambiguous line: " + value)
    return lines.index(value)

def section(lines, start):
    return next((i for i in range(start, len(lines))
                 if re.match(r"^ {0,3}#{1,2}(?:\s|$)|^---\s*$", lines[i])), len(lines))

def standalone(lines, pos):
    after = next((x for x in lines[pos+1:] if x.strip()), "")
    require(not after.startswith((" ", "\t")), "inspect continuation or children")

def matches(heading, day):
    return re.match(r"^## [^\w]*" + day.strftime("%a") + r"[a-z]* 0?" + str(day.day)
                    + day.strftime(" %b") + r"[a-z]*\b(?: " + str(day.year) + r"\b|(?! \d{4}\b))", heading)

def save(path, key, text):
    if snapshot(path, key) != text:
        subprocess.run([root/".claude/scripts/locked-edit.sh", path, "--replace-whole", d[key]],
                       input=text.encode(), check=True)
    require(path.read_bytes() == text.encode(), "verify " + path.name)

d = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
phase = sys.argv[2]
require(phase in ("report", "week"), "unknown phase")
done, planned, through = (date.fromisoformat(d[k]) for k in ("done", "planned", "through"))
require(d.get("proof") in ("user", "session", "history") and str(done) in d.get("citation", ""),
        "missing completion evidence")
require(done <= through, "leave later completion in place")
root = Path(os.environ["VAULT_PATH"]).resolve(strict=True)
week = root/"01 Now/This Week.md"
report = root/f"06 Archive/OpenCairn/Daily Reports/{done}.md"
w = snapshot(week, "week_sha").split("\n")
r = snapshot(report, "report_sha").split("\n")
require(not any(re.match(r"\s*(`{3,}|~{3,})", line) for line in w+r), "inspect fences manually")
require(matches(d["heading"], planned), "wrong scheduled day")
tick = d["tick"]
require(tick.startswith("- [x] ") and tick[6:].strip(), "expected standalone tick")
start = unique(w, d["heading"]) + 1
i = start + unique(w[start:section(w, start)], tick)
standalone(w, i)
plan = [j for j, line in enumerate(r) if re.fullmatch(r"## Today['’]s Plan\s*", line)]
require(len(plan) == 1, "ambiguous plan")
day = next(j for j in range(plan[0]+1, len(r)) if r[j].strip())
require(matches(r[day], done), "missing copied day")
end = section(r, day+1)
body = r[day+1:end]
row = "- ✓ " + tick[6:]
leaf = d["leaf"]
label = "### Finished"
if done < planned:
    label += " ahead of " + planned.strftime("%a %d %b %Y")
if leaf is not None:
    require(leaf.startswith("- ") and not leaf.startswith(("- [ ]", "- [x]")), "expected plan bullet")
    closed = leaf if leaf.startswith("- ✓ ") else "- ✓ " + leaf[2:]
    pos = unique(body, closed if phase == "week" else leaf)
    standalone(body, pos)
    body[pos] = closed
    unique(body, closed)
elif row in body:
    pos = unique(body, row)
    require(phase == "week" and pos == unique(body, label)+1, "verify existing occurrence as leaf")
    standalone(body, pos)
else:
    require("- " + tick[6:] not in body, "inspect existing occurrence")
    if label in body:
        pos = unique(body, label)
        standalone(body, pos)
        body.insert(pos+1, row)
    else:
        body.extend(([""] if body and body[-1] else []) + [label, row, ""])
r[day+1:end] = body
target = "\n".join(r)
if phase == "report":
    snapshot(week, "week_sha")
    save(report, "report_sha", target)
    snapshot(week, "week_sha")
    print("Verified report sha256:", sha256(target.encode()).hexdigest())
else:
    require(snapshot(report, "report_sha") == target, "completion absent from report")
    link = f"[[06 Archive/OpenCairn/Daily Reports/{done}|"
    if "summary" in d or any(link in line for line in w):
        require("summary" in d, "verify collapsed summary")
        old, new = d["summary"]
        require(link in old and link in new and "\n" not in new, "wrong summary")
        j = unique(w, old)
        require(j != i and new.count(link) == 1, "ambiguous summary")
        w[j] = new
    keep = d["keep"]
    require("\n" not in keep and not re.match(r"\s*- \[", keep), "expected plain schedule")
    w[i:i+1] = [keep] if keep else []
    save(week, "week_sha", "\n".join(w))
    snapshot(report, "report_sha")
PY
```
<!-- END FINISHED TASKS -->

On any conflict or failed readback stop that edit, retain both snapshots, re-read both files and re-evaluate the evidence. Never just refresh hashes. On restart scan again, reuse verified leaves, repair stale summaries from the report and finish only missing edits. If a concurrent change invalidated a landed edit, reconcile that exact occurrence under §5 before continuing. Never remove the source on an unverified write. If the source changed after the report landed, check for a competing successful transfer before reversing only an unsupported amendment.

**`## Blockers` is carried, not re-derived.** Start from the `## Blockers` list of the newest daily report dated before this one (by the date in its filename, never mtime) and copy each line byte-identical — a reworded blocker reads as a new one and loses its history. Delete a line only when this day's session log or the user shows it closed; add only blockers this day's session log or Step 7 surfaced. With no earlier report, build the list from those sources alone.

Ensure directory exists first:
```bash
mkdir -p "{VAULT}/06 Archive/OpenCairn/Daily Reports"
```

### 9. Route undone items from past day sections

**Completion check first.** Verify Step 8 for the source and destination before moving blocks, including when called by window maintenance. Keep unresolved ticks and separate recurrences in place. Carry mixed blocks intact with their progress. Defer collapse and trim for any unaccounted source, including a changed or newly arrived tick. Report the hold to the caller.

**Carry-forward entry point / source of truth.** Accept source day sections and a destination day from the caller. For nightly close-out, default to today’s and earlier verbose sections, with tomorrow as the destination. Catch-up callers supply the missed day’s section and today as the destination.

Before collapsing a source section, move its unfinished tasks intact into the destination day section of This Week.md. Their presence in the plan is already a commitment; priority, age, workload or lack of a deadline is not a reason to remove them.

Do not route these tasks to area/project backlogs, Working Memory, Tickler or Whimsy, and do not add a routine deferral-confirmation batch. If the same intact task is already in a future day, keep that scheduled copy and remove only the duplicate. Preserve explicit deadlines and full task blocks. A direct user instruction changing a particular task still takes precedence.

For a missing destination day, use only shared §9’s **Extend the window** subsection; do not invoke its trimming pass from this step. New captures use their capture rules; they do not change this carry-forward rule.

**Carry the whole block.** A section header (e.g. `### Morning (08:00–10:00)` or `**Sprint Tier 1:**`) and everything beneath it until the next section header form a block. If any `- [ ]` remains, copy the full text and context in order, preserving nesting, checkbox states (including `[x]` progress) and continuation links (planning §3). Never summarise or strip items.

**Preserve time context.** Adjust only wording that would change meaning on the destination day. Check each heading and line against its source day. Label time ranges and prefixes tied to that day as part of the original dated plan. Resolve relative dates (including deadlines) with `date -d` from that source date. Give past events their evidenced dates. If ambiguous, keep the exact wording with its source date. Never infer a new appointment or completion. Leave explicit dates, recurring times, code and existing anchors unchanged. Before collapse, verify one intact copy in the intended section with the original dates.

Preserve existing project/area links when moving items. If an item lacks a link, add one (`→ [[03 Projects/...]]` or `→ [[04 Areas/...]]`). No link for items with no project context.

Also check for sub-sections scoped to a future day. Move the entire sub-section to the appropriate future day before collapsing.

### 10. Collapse past day sections

Recheck Step 8's inventory against the live sections before collapse. For **each** affected done day, including previously closed days, read its saved plan and run the counter below with its own log. Name each outcome once, retain pending conditions and unrelated outcomes and update any heading or sentence tally. Merge into one summary with one report link, even for loose ticks below an existing summary. Don't collapse a summary again. Preserve scheduled plain lines. If a heading changes apply the locator rule below. Check the result against the report even on retry with no remaining source tick.

After routing, collapse eligible verbose sections for today and earlier days in This Week.md to a one-line summary + link:

```markdown
## [emoji] [Day] [Date] — [Theme] ✅
[One sentence: what happened, what didn't, key outcome.] [[06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD|Full report]]
```

**⛔ Inbound locators — capture before the rewrite, repoint after.** A collapse changes the heading text, so links to that day's section stop resolving — silently, because heading anchors sit outside the file-level link index that `obsidian unresolved` reads. For each day being collapsed, before writing the new heading, run this with `H` set to the old heading line as it stands in the file, minus its leading `## `:

```bash
H='OLD HEADING TEXT'
TW="{VAULT}/01 Now/This Week.md"
[ "$(rg -c -F -x -- "## $H" "$TW")" = 1 ] || { echo "STOP: \"## $H\" is not exactly one line of This Week.md" >&2; exit 1; }
(cd "{VAULT}" && rg --hidden --no-ignore -n -F -g '!**/06 Archive/**' -g '!**/07 System/.Provenance/**' -g '!**/.git/**' -g '!**/.obsidian*/**' -g '!**/node_modules/**' -- "$H" .)
```

`STOP` means the search did not run — fix `H`; it is never "nothing found". A run that worked always lists the heading line itself. `06 Archive` and `07 System/.Provenance` are excluded because both are frozen records (session logs, daily reports and attested snapshots keep the heading as it stood): never edit them. **Hits are candidates.** A locator is a line that links to this section — `[[…This Week#…]]`, or `[[#…]]` inside This Week.md only, since in any other note that form points at the note's own heading — or that names it in prose as a section of This Week. Never edit a line that merely mentions the date. After the collapse, repoint each locator with `locked-edit.sh --replace`, changing only the target (a link keeps its `|alias`): a reference to a task Step 9 carried forward targets the heading of the day that task is now under, copied from the file — which can be a future day, or one that already held a scheduled copy; first extract that destination day section and require the task's distinctive action text inside it (an existing heading alone is not proof); anything else, including a task now held in the Tickler, targets the day's daily report at file level (`[[06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD]]`) — never the collapsed heading, which the rolling window deletes within days, nor a `Tickler#<date>` heading, which shared §4 deletes when the item migrates. Emit `Inbound locators: [old heading] — [N] hits, [K] locators, [R] repointed, [L] left (not locators)`, where N = K + L and K = R; if K ≠ R, stop and name the locators not repointed. Each repointed file goes in the session entry's Files Updated.

**⛔ Any count in that heading is read, not estimated — run the commands and show their output before writing the line.** An eyeballed tally over a long day section of near-identical bullets is the recurring defect here, and it is a one-way one: once the section is collapsed, the heading is the only surviving claim in This Week and nothing in that file can falsify it. Fuzzing the number ("several", "many") does not fix this — it still requires a judgement at write time, and it discards the volume signal that is the only reason to state a number at all.

The counting unit is a **leaf planned bullet**, at any indentation: a parent/container with child bullets is not another item, and `✓` marks closed state. Mixed blocks keep their completed children as context. Include the Finished groups inside the captured plan. A historical ✓ alone is no evidence of another completion.

<!-- BEGIN COLLAPSE COUNTS -->
```bash
python3 - "$REPORT" "$SESSION_LOG" <<'PY'
from pathlib import Path
import re, sys
report, log = map(Path, sys.argv[1:])

def unfenced_lines(path):
    # Scan the whole file before interpreting headings or list indentation.
    lines = []
    fence = None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        marker = re.match(r"[ \t]*(`{3,}|~{3,})(.*)", line)
        if fence is not None:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
        elif marker and (marker[1][0] == "~" or "`" not in marker[2]):
            fence, opened = marker[1], number
        else:
            lines.append(line)
    if fence is not None:
        raise SystemExit(f"ERROR: ambiguous counts, unclosed code fence in {path} at line {opened}")
    return lines

def captured_day(lines):
    markers = [i for i, line in enumerate(lines) if re.fullmatch(r" {0,3}##\s+Today['’]s Plan\s*", line)]
    if not markers:  # Step 8 permits omitting the plan.
        return
    if len(markers) != 1:
        raise SystemExit("ERROR: ambiguous plan, duplicate Today's Plan headings")
    body = iter(lines[markers[0]+1:])
    # Only the copied day H2 belongs inside the plan (planning §9 allows emoji and a theme).
    day = next((line for line in body if line.strip()), "")
    if not re.match(r"^ {0,3}##\s+[^\w]*(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\s+\d{1,2}\s+"
                    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b", day):
        raise SystemExit("ERROR: ambiguous plan, expected copied day heading after Today's Plan")
    for line in body:
        if re.match(r"^ {0,3}#{1,2}(?:\s|$)", line) or line.rstrip() == "---":
            break
        yield line

groups = [[]]
for line in captured_day(unfenced_lines(report)):
    # Step 9 also recognises standalone bold labels as block boundaries.
    if re.match(r"^ {0,3}#{3,6}(?:\s|$)", line) or re.fullmatch(r"\*\*.+\*\*\s*", line):
        groups.append([])
    m = re.match(r"^([ \t]*)- (.*)$", line)
    if m: groups[-1].append((len(m.group(1).expandtabs(4)), m.group(2)))
leaves = [text for items in groups for i, (indent, text) in enumerate(items)
          if i+1 == len(items) or items[i+1][0] <= indent]
closed = sum(text.startswith("✓") for text in leaves)
heads = re.findall(r"^## Session ([0-9]+) - (.+)$", "\n".join(unfenced_lines(log)), re.M) if log.exists() else []
if len({n for n, _ in heads}) != len(heads): raise SystemExit("ERROR: duplicate session numbers")
closeout = ("Goodnight:", "Goodnight catch-up via /morning", "Goodnight catch-up via $morning")
sessions = sum(not topic.startswith(closeout) for _, topic in heads)
print(f"planned_leaf_items={len(leaves)} closed_leaf_items={closed} recorded_work_sessions={sessions}")
PY
```
<!-- END COLLAPSE COUNTS -->

Set `REPORT` and `SESSION_LOG` to this iteration's exact date paths. Count from the Daily Report's pre-routing Today's Plan, not the now-carried day section; its copied day heading is not the end of that block. The session count excludes the close-out entry consistently whether it already exists or not. If there are no planned leaf items, omit an `all closed` claim; otherwise state closed/total over these captured items. Re-derive these values whenever late sessions or verified completions refresh a collapsed summary.

Then phrase by the result:
- **M == 0** → no planned-item completion claim.
- **N == M, M > 0** → `All planned items closed across [S] recorded work sessions`. Drop the item total: `All` is the whole assertion, and the number adds nothing a reader acts on while still needing maintenance.
- **N < M** → `[N] of [M] closed`, naming what carried. Here the ratio *is* the signal, so both numbers stay.

A count that changes because the underlying fact changed (an item confirmed done after the fact) is a correct edit, not a defect — re-derive and rewrite. The defect is a number that was never read in the first place.

**⛔ Required output — emit the derived counts before writing the heading.** Format:

```
Collapse counts: [Day] [DD] [Mon] — items [N]/[M] (source: daily report Today's Plan) · sessions [S] (source: session log, close-out entry excluded) ✓
```

This is the load-bearing half. The instruction to count accurately has always been implicit, so what recurs is estimating without noticing — a collapse heading with no emitted count line beside it is the failure signature, and after the collapse nothing in This Week can contradict the number.

Sweep all past days, not just today. Earlier days may still be verbose if a previous `$goodnight` run predates this step or was interrupted. Exclude Step 9 holds from collapse and Step 11 trimming.

Nothing with `- [ ]` should remain in any collapsed section. If it does, something was missed in step 9 — route it before collapsing.

**Then collapse — last, once the locators are captured and any counts are derived and shown.** Two calls, so nothing you have not read is removed. Pass the day's current heading line exactly as it stands in the file:

```bash
TW="{VAULT}/01 Now/This Week.md"; LE="{VAULT}/.claude/scripts/locked-edit.sh"
"$LE" "$TW" --show-section '## OLD HEADING LINE'   # prints the section; stderr ends "Section sha256: <hash>"
cat << 'EOF' | "$LE" "$TW" --delete-section '## OLD HEADING LINE' <hash>
## [emoji] [Day] [Date] — [Theme] ✅
[One sentence.] [[06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD|Full report]]
EOF
```

Read what `--show-section` printed before the second call: a `- [ ]` in it means Step 9 missed an item, so route that item first and show the section again. If the checked leaves differ from the reconciled inventory, stop and repeat Step 8's check before collapsing. Exit 2 on `--delete-section` means the section changed after you read it (or a code fence in the file is never closed): nothing was written, so re-read and repeat the completion, routing and count checks before retrying.

### 11. Maintain rolling 7-day horizon

Run the This Week.md Rolling Window Maintenance procedure (see `_shared-rules-planning.md` Section 9). This ensures the file always extends 7 days ahead, preventing it from shrinking as days get collapsed.

### 12. Log Goodnight Session (deferred to Step 14)

The goodnight session entry is written at Step 14 via `write-session.sh --auto-number` — nothing is written at this step. (The step is kept as a stub so cross-references to Steps 13–18 stay stable.)

### 13. Concurrent-Session Detection (folded into Step 14)

Pre-write probing is superseded: the goodnight session's number is resolved atomically at write time in Step 14 via `--auto-number`, and Step 14's **post-write reconciliation** compares the assigned N against Step 2's displayed baseline — which detects every session added since Step 2, with no probe-to-write blind window and no cross-Bash-call shell-variable hazard (the old probe's `$SESSION_FILE` was never defined in its own block, so it silently false-passed). Proceed to Step 14.

### 14. Append Goodnight Session Entry

**Use the write-session script with `--auto-number`** — same as `$park`. This avoids the permission system corruption bug from inline flock commands AND resolves the session number atomically inside the file lock (eliminates collision against parallel $park or $morning catch-up invocations).

**Note on section structure:** The goodnight session log intentionally omits the `### Next Steps / Open Loops` section used in `$park` session entries. For goodnight specifically, the Pickup Context line below already names tomorrow's anchors (the entire purpose of goodnight is forward-routing), so the two sections would duplicate. Files Created and Files Updated are split per session-log convention — a freshly created Daily Report belongs under Created, not Updated.

**Body only — no `## Session N - …` heading.** The script prepends the heading inside the lock. (The script will reject stdin starting with a `## Session N` heading.)

```bash
TODAY="$(date +%F)"
SESSION_DIR="{VAULT}/06 Archive/OpenCairn/Session Logs"
SESSION_LOG="$SESSION_DIR/$TODAY.md"
[ "$(dirname "$SESSION_LOG")" = "$SESSION_DIR" ] || { echo "ERROR: session log escaped current-log directory: $SESSION_LOG" >&2; exit 1; }
cat << 'EOF' | "{VAULT}/.claude/scripts/write-session.sh" "$SESSION_LOG" --auto-number "Goodnight: [Brief Topic Summary]" "$(LC_TIME=C date +'%I:%M%p' | tr '[:upper:]' '[:lower:]')"
### Summary
[2-3 sentences covering what was reviewed/decided/updated during goodnight]

### Key Insights / Decisions
- [Any significant decisions made during close-out]

### Files Created
- `[Daily Report path]` - report created (use bare `None` if empty).

### Files Updated
- `[complete path]` - what changed (one path per row; bare `None` if empty).

### Files Deleted
- `[complete deleted path]` (deleted) - why removed (bare `None` if empty).

### Pickup Context
**For next session:** [One sentence for tomorrow morning]
**Project:** [owning project/area link, or None]
EOF
```

**Capture N from stdout.** The script's final line is `Session number assigned: N`. This N is the canonical source for downstream steps (Step 15 shared review, completion message in Step 18). Display it explicitly:

```
Session number assigned: N
```

**Post-write reconciliation (the concurrent-session check):** Compare the assigned N against `STEP2_LAST_N` — the baseline displayed at Step 2's checkpoint (use the literal value from the page, not internal memory). If `N − 1 > STEP2_LAST_N`, sessions `STEP2_LAST_N + 1` through `N − 1` were added by parallel instances since Step 2. For each: read its summary from the session file (in addition to Step 8's targeted evidence reads — read just the new session blocks, not the whole file), update your working memory, and patch the daily report's Sessions list (Step 8 output, already on disk) to include it — insert and renumber so the goodnight entry stays last. If one of them demonstrably closes a blocker, delete that line from the report's `## Blockers` (delete, never reword). Repeat Steps 8–10's completion check for late evidence and new ticks before review, even with no session delta. Display: `Reconciliation: baseline X, assigned N → M missed session(s) patched` (or `→ no missed sessions`).

**First session of the day** (no session file exists yet): no special flag needed — the same invocation lays down the `# Claude Session - DATE` header automatically when the file is absent/empty, assigns N=1, and writes atomically inside the lock.

### 14a. Update project docs

If a project's state materially changed today, update that project's doc in `03 Projects/` — rewrite its existing current-state/action content to match reality, preserving the document's structure, via `locked-edit.sh` (see `_shared-rules.md` §5). No change, no edit.

**Also propagate state changes disclosed during goodnight conversation, not just session-file outcomes.** State updates revealed in the Pre-Verification Debrief (Step 3) or Additional Captures (Step 7) are authoritative even when session logs don't yet reflect them. When the user discloses that a waited-on event has landed (a reply received, a decision made, an external action completed), rewrite the affected current-state/action content in the relevant project doc *and* any matching area hub in `04 Areas/`. A stale "awaiting X" line will mislead the next `$morning` or `$pickup` into expecting something that has already happened.

**Why this step is here (not at the end):** project-doc edits ahead of the audit means the audit's Layer 3 propagation check covers them, and provenance hashing in Step 17 captures the final state.

### 14b. Value check (SOURCE)

Before delegating the audit, run **`_shared-rules.md` §19** (already in context — Step 0 reads it in full) over every file this goodnight wrote: Daily Report, This Week.md, Tickler, project files, session entry. §19 is the single source of truth for what the check covers and for its required output line — read it there rather than working from any restatement, including one here.

### 15. Shared close-out review

**Enumerate identifiers IN MAIN SESSION (required checkpoint).** The enumeration discipline must stay in the main session — it's the load-bearing defence against silent miss-pattern. List every identifier as `old → new` pairs, plus any *new* named state introduced, before dispatching the sub-agent.

$goodnight's distinctive Layer 3 substrate (use as a checklist when enumerating):
- Completed-loop identifiers (text marked `[x]` in This Week.md, deleted from Tickler, or marked done in a project file via Step 4 / Step 6)
- Items moved between day sections in Step 9 (old day → new day)
- Day-section collapses in Step 10 (verbose section → one-liner; the outbound `[[…|Full report]]` link must resolve to a real file) and their inbound-locator repoints (old target → new target, per file)
- New day sections added by rolling-window maintenance in Step 11
- Project-doc Current Objective / Next Actions changes from Step 14a (especially propagation-from-debrief edits)
- NEW: today's daily report file at `06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD.md`
- NEW: the goodnight session entry itself at Session N in today's session log

```
Identifiers in scope:
- "old value" → "new value" (where: file path)
- NEW: "value" introduced (where: file path)
[OR (nil case, formatted as enumerated checklist, not bare assertion):]
- Completed-loop status flips: none
- Day-section moves (Step 9): none
- Day-section collapses (Step 10): none / Daily-report wikilink targets: none broken / Inbound-locator repoints: none
- Rolling-window day additions (Step 11): none
- Project-doc Current Objective/Next Actions changes: none
- New named state introduced (daily report, goodnight session entry): always at least these two — list them
- Commits pushed today (each hash is its own identifier — see the push-side rule below): none
→ All Layer 3 substrate enumerated; parent propagation and independent review follow.
```

**Commits pushed are their own identifier class** — enumerate each hash from the day's sessions and check the repository's hub per **`_shared-rules.md` §17** (already in context — Step 0 reads it in full). A pushed commit has no textual footprint in the vault, so no content grep reaches the hub that is supposed to record it.

**The nil case is not a free pass.** "Nothing changed" is a positive claim requiring the explicit checklist. **New state introduced is the most-missed category** — every $goodnight introduces at minimum a daily report file and a goodnight session entry, so a "nothing introduced" claim is always wrong by construction.

**Identifier count integrity check before despatch.**

Count the identifiers in your enumeration block. When you write the sub-agent brief in the shared review, embed the enumeration verbatim — do NOT re-construct from memory (typed-from-memory lists silently drop entries). Display:

```
Identifier count check: enumeration N → brief N ✓
```

If mismatch, regenerate the prompt from the enumeration block, not from memory.


**Goodnight acceptance checks:** verify each credited occurrence, evidence, unique report leaf, dated count, summary and remaining schedule against pre-state. Preserve the rest of the pre-routing plan in the Daily Report; carry unfinished tasks intact to the caller-selected day; retain inbound locator repairs; check report/session reconciliation, blocker carry and the rolling horizon. Trace the next Morning against This Week, Tickler and the hubs. The caller’s own report and Pickup Context must not describe completed close-out steps as pending. Read bounded semantic hubs in full and declare targeted coverage for large/reference artefacts.

**Record format:** retain `### Files Created` and `### Files Updated` with bare `None` when empty, plus `**Project:**` in Pickup Context. Use one complete concrete path per row, vault-relative inside the vault and absolute or `~`-prefixed outside. For an existing catch-up entry, reconcile these fields before verification; do not append a duplicate session.

**Prepare and verify:** execute **Inventory**, **Coverage** and **Quality inspection** in the [shared close-out protocol](../_closeout.md), now including every post-log project/report edit. Run the actual identifier searches against the relevant live vault surfaces and triage every hit under §12; use the caller’s retained pre-state for task moves/collapses. Preserve the enumeration, search scope, raw results and triage as the propagation result. After any repair, recheck affected identifiers before verification. Capture this parent-performed result only through the shared protocol's **Propagation receipts** before build: the final needle+mode enumeration plus the executed-search JSON (checked-empty sets included) whose `report` field holds the verbatim triage, with `--label "Goodnight propagation"` on its propagation capture. Make no separate prose propagation capture, and do not invent a sub-agent report. Capture the exact Goodnight acceptance checks above as `--kind record --source "goodnight caller contract" --label "Goodnight acceptance checks" --provenance primary` so the generated brief carries them.

Execute **Backfill and verification**, then **Independent review**. Use the assigned log/N from Step 14 (C1.e for catch-up). Backfill is unconditional, including a clean review with no findings. Only a completed clean review permits Step 16; every parent fix round repeats propagation as needed, backfill, verification and independent review. There is no audit-skill invocation and the reviewer has no remediation authority.

Display the verifier’s `RESULT:`, the reviewer’s report and the clean/incomplete verdict before proceeding. Keep all final report/session corrections before export and provenance.

The shared **Late bookkeeping boundary** applies to monitor/export/provenance outputs: retain their own receipts without retroactive Files rows or recursive review of mechanical packets. Substantive user/content changes during or after Step 15 require another scoped fix/review round before completion.

### 16. Export Session Transcripts

Export today's verbatim session transcripts to the vault. Claude Code auto-deletes JSONL session files after `cleanupPeriodDays` (30 by default) — this preserves them as searchable markdown. Takes <1 second. The exporter covers Claude Code sessions and Codex rollouts alike; a Codex session's heading is `### codex-<id13> (HH:MM)`, `<id13>` being the first 13 characters of its rollout filename's UUID.

```bash
python3 "{VAULT}/.claude/scripts/export-session-transcripts.py" "{VAULT}" --days 7 --all-projects
```

**Use `--all-projects` (cwd-independent).** The transcript file is date-canonical (one `YYYY-MM-DD.md` per day) and the script overwrites it wholesale. A single-project export (the old `cd <launch dir>` + cwd-keyed default) regenerates that file from only the launch project's sessions, silently dropping any same-day sessions from *other* project directories — so on a multi-project day Step 17 would then hash an incomplete transcript as if it were the final daily record. `--all-projects` sweeps every project and merges the day, so it's complete and cwd-independent (no `cd` needed; do NOT use `--fallback-any-project`).

**`--days 7`, not `--days 1` (boundary-day completeness).** The script dates each transcript file by JSONL **mtime**, then regenerates every date touched within the window. A narrow `--days 1` window regenerates *yesterday* (when a session ran late) from only the in-window subset of its sessions — a *partial* overwrite of a complete, possibly provenance-stamped file, which Step 17 would then hash. A 7-day window regenerates each touched day **completely**, so no partial clobber. Matches C1.h + `$weekly-hygiene`; re-exporting 7 days costs <1s.

**Re-export unconditionally, even if $park already exported today.** The script regenerates the whole day file in <1 second, and Step 17 hashes the transcript as *final* — a skip-if-exists here would OTS-stamp a file missing everything since the last park, unconditionally including this goodnight conversation itself.

Output goes to `{VAULT}/06 Archive/OpenCairn/.Session Transcripts/YYYY-MM-DD.md`. Report the count in the close message.

### 17. Process Provenance Flags

Check for provenance flag files created during today's sessions:
```bash
# Substitute the literal YYYY-MM-DD from Step 1 — do NOT re-derive the date here. A shell variable
# set in a prior shell call does not survive to this one (an empty expansion would glob ALL
# pending flags and stamp/delete the wrong days' artefacts), and an inline `date` re-derivation in a
# run that has crossed local midnight globs tomorrow's prefix, matches nothing, and strands the flag.
ls "{VAULT}/07 System/.Provenance/pending/YYYY-MM-DD"*.md 2>/dev/null
```

**⚠ Ordering dependency:** Steps 14-16 MUST complete before this step. The session log and transcript must be in their final state before hashing — if you hash then append, the hash is immediately invalid and the OTS stamp covers the wrong content. This is the single most common execution error in this skill. The audit step (15) and transcript export (16) both potentially modify the session log and transcript, so both must finish before provenance hashing.

If any flags exist, process each one:
1. Read the flag's tag and work product list. Compare any "Hashed Immediately" hash with current bytes; announce a changed work product and pass the old hash as `--supersedes`.
2. Use `$provenance` Step 5's `provenance-write.py attest` for every required target: each work product, the exported transcript, and the final session log. Bind the literal date from Step 1. The writer retains exact snapshots for all of them, stamps the staged bytes, and appends validated rows under the log's canonical lock. Never directly append log rows or rewrite earlier attestations.
3. Run Step 5's `provenance-finish.sh` for each flag. It holds the flag's canonical lock and validates same-tag rows, current digests, retained snapshots and any pending/confirmed proofs for **all** required targets before removing the flag. Any failure keeps it in `pending/` for `$weekly-hygiene`; report partial processing.

If no flags exist, skip silently. See `$provenance` for flag file format and full hashing instructions.

### 18. Close

```
✓ Report saved: 06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD.md
✓ Session logged: 06 Archive/OpenCairn/Session Logs/YYYY-MM-DD.md (Session N)
✓ Audit: clean pass [OR "🔧 Audit: N findings fixed and re-audited clean — see [paths]"]
✓ Transcripts exported: N sessions → 06 Archive/OpenCairn/.Session Transcripts/YYYY-MM-DD.md
✓ Provenance: N files hashed [OR "no flags"]
Check: [close-out judgement call — file or target]
Missing: [needed detail unavailable — where left out]
Goodnight.
```

**Check / Missing lines:** print only when a reasonable alternative to a close-out judgement would change the user's next action, or a needed detail was unavailable. Name the file/target; omit either heading entirely when it has no items, never write `none`. Apply the same lines to catch-up handoff and incomplete returns, without labelling an incomplete review complete. Choices fixed by the workflow are not judgement calls.

The nightly run ends here. Enter the following sections only through the mode selection after Step 0.

## Catch-up mode

Run Step 0 first. Use the caller’s verified current date as the destination date; if absent, read `date +%F`. Scan the recent dates in C1, reconcile their late sessions in C2, then return to the caller. Do not run the normal interactive close-out or close today’s section. C1 supplies the past-day overrides to the shared numbered steps; those steps remain authoritative for report format, carry-forward, collapse, audit, export and provenance.

Return the caught-up dates with their report paths, any incomplete audit/provenance work, and the dates awaiting C3’s debrief. Include conditional `Check:` / `Missing:` lines under the same completion rule. Keep this handoff in the calling session; completion evidence stays with the shared review artefacts, with no extra task tracker. The caller resumes its landscape before invoking C3. C2 also checks days whose close-out already existed.

### C1. Catch up missed close-outs

Scan backwards from yesterday up to 3 days (to catch multi-day gaps from travel/offline). For each day, in chronological order:

**Catch-up path invariant:** each of these recent days still writes directly to `Session Logs/YYYY-MM-DD.md`, not `Session Logs/YYYY/YYYY-MM-DD.md`. Derive the path from the loop's day value and assert its parent inside the write call; never reuse a year-subfolder path found while reading older history.

1. Check if a daily report exists: `{VAULT}/06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD.md`
2. Check if a session log exists: `{VAULT}/06 Archive/OpenCairn/Session Logs/YYYY-MM-DD.md`
3. If no session log or no sessions → skip silently (nothing to close out).
4. **Check completion, not just artefact presence.** Match the close-out entry by `^## Session [0-9]+ - Goodnight:` or either `Goodnight catch-up via /morning` / `Goodnight catch-up via $morning`. Skip C1 only when the report and entry exist **and** the shared protocol’s **Completion lookup** and **Completion evidence** establish an accepted clean review for this exact log/N. Pending provenance still goes through C1.h. A report plus entry with missing/incomplete review evidence resumes at step 5; retain its N. Never infer completion from the heading alone. Exception for a log date verified to predate the vault's documented evidence-retention rule: when report and entry exist, disclose `historical record — completion gate unverified` and continue to C2 without manufacturing a clean receipt or re-auditing solely for absent old evidence. New consequential evidence still gets its normal scoped follow-up.
5. Otherwise → **/goodnight was missed, or a previous catch-up did not finish.** Run a lightweight catch-up, skipping any sub-step whose artefact is already present and complete (do not duplicate an existing daily report — verify and extend it instead):

   a. Read **Caller contract**, **Evidence** and **Inventory** in the [shared close-out protocol](../_closeout.md) before C1.a for this date. Keep its generation through C1.g, including all retries. Read the day's session log and its day section in This Week.md. **Also sweep for stranded Claude-internal work product from that day** — `$park` Step 4's third check, day-scoped, since a day reaching catch-up is by definition a day no park or goodnight closed out. Bound the window with two explicit dates (`+1 day` inside `-newermt` is not portable; derive the upper bound with `date -d "<day> +1 day" +%F`):

      ```bash
      find ~/.claude/plans -maxdepth 1 -type f -newermt "<day>" ! -newermt "<next day>"
      ```

      Read each hit that hasn't already been migrated — a sub-agent's output (`*-agent-*.md`) is a separate document from its parent plan and gets its own verdict, per that step. Migrate standalone reference material to its semantic vault home and list what you migrated in C1.e's Files Created; leave spent execution plans. If no parked session/action evidence attributes a plan, mark it `unattributed` and ask in the deferred debrief whether it was executed; do not assume either spent or still needed.
   b. **Execute Step 8**, including its Completion check even on resume, for the caught-up date, using that date’s pre-routing day section and session log. Verify and extend an existing report instead of overwriting it. Use `Goodnight catch-up via $morning` as the close-out topic, matching C1.e. Step 8's Blockers carry rule holds here: the source is the report before the caught-up date and the evidence is that day's session log, never what is known today; an existing report's `## Blockers` is checked against that rule and corrected only where it departs from it. **Omit `## Calendar` and `## Outside-Agent` until C3 supplies the deferred debrief.**
   c. **Execute Step 9** with source = this caught-up day’s section and destination = today’s section in This Week.md. Read and execute that step; do not reproduce its routing logic here.
   d. **Collapse the day section** to a one-liner + daily report link — execute Step 10, **including its inbound-locator capture and repoint and its count-derivation rule**: any item or session count in the heading is read off the commands that step gives, never estimated, and the derived values are shown. Only collapse this iteration’s day, after C1.c has preserved its open tasks. Other days are handled by their own iteration; do not apply Step 10’s nightly default to uncaught days.
   e. **Reuse the existing close-out entry when resuming:** read its assigned N, reconcile its Summary, Files sections and Pickup Context with this catch-up’s actual work through `update-session-section.sh`; do not append a duplicate. If no entry exists, **log a catch-up session** to the day's session file via write-session.sh with `--auto-number` (resolves N atomically inside the file lock — eliminates collision against parallel $park or $goodnight invocations):

      ```bash
      CATCHUP_DAY="YYYY-MM-DD"  # replace with this loop iteration's actual day
      case "$CATCHUP_DAY" in [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) ;; *) echo "ERROR: unsubstituted/invalid catch-up day: $CATCHUP_DAY" >&2; exit 1 ;; esac
      SESSION_DIR="{VAULT}/06 Archive/OpenCairn/Session Logs"
      SESSION_LOG="$SESSION_DIR/$CATCHUP_DAY.md"
      [ "$(dirname "$SESSION_LOG")" = "$SESSION_DIR" ] || { echo "ERROR: catch-up log escaped current-log directory: $SESSION_LOG" >&2; exit 1; }
      cat << 'EOF' | "{VAULT}/.claude/scripts/write-session.sh" "$SESSION_LOG" --auto-number 'Goodnight catch-up via $morning' "$(LC_TIME=C date +'%I:%M%p' | tr '[:upper:]' '[:lower:]')"
      ### Summary
      [Brief summary of what was generated/routed]

      ### Files Created
      - `06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD.md` - report created

      ### Files Updated
      - `[complete path]` - item routing or inbound-locator repair (one path per row; bare `None` if empty)

      ### Pickup Context
      **For next session:** [pickup pointer for today]
      **Project:** [owning project/area link, or None]
      EOF
      ```

      Body only — no `## Session N` heading; the script prepends it. Capture the assigned N from the `Session number assigned: N` stdout line for the audit brief in C1.g.
   f. **Skip** (not part of catch-up): the debrief prompt — $morning invokes C3 for each caught-up day. (Provenance processing is **not** skipped — see C1.h, which runs after the audit.)
   g. **Execute Step 15** with the caught-up date’s report, the C1.e log/N, and only this date’s attributed close-out work. The enumeration includes C1’s task moves, collapse/locator repairs, report and session entry. Embed the pre-collapse reads and trace the next Morning’s landscape against the routed state. Run the same shared coverage, backfill, verification and read-only review loop as nightly Goodnight. A blocker returns this date as incomplete and leaves provenance pending; never display C1.i’s success message for it.
   h. **Process this day's provenance flag(s), if any.** Glob `{VAULT}/07 System/.Provenance/pending/` for files whose name begins with **this caught-up day's own date** (`YYYY-MM-DD` — the loop's current day, never today, and never an empty/unsubstituted date, which would match every pending flag and process the wrong days). `$provenance` writes one flag per tag, so a day may have **more than one** — process **each** matching flag. If none match, skip silently. A match means `$provenance` ran that day but `$goodnight` never processed it — process it now per `$goodnight` Step 17 (mechanism) and `$weekly-hygiene` Step 13a (past-day adaptation), with these specifics:
      - **Must run after C1.g completes — including final Files-list reconciliation and verification — never before.** Same strict ordering as $goodnight Steps 15→16→17: the audit can still modify the caught-up day's session log, and the hash must cover its final state. Hashing before the audit produces an immediately-invalid proof — the single most common provenance execution error.
      - **Export that day's transcript first, then confirm the file landed.** A missed-goodnight day may never have been exported (only $park and $goodnight export transcripts; the exporter covers Claude Code sessions and Codex rollouts alike). Run `python3 "{VAULT}/.claude/scripts/export-session-transcripts.py" "{VAULT}" --days 7 --all-projects` — `--all-projects` **unconditionally** (morning has no `cd` to the day's launch directory, and which project a past session launched from is unknowable during catch-up; the flag is cwd-independent), and `--days 7` because the script windows and dates each transcript file by the JSONL's **mtime**, not the logical session date — a tight window can miss or mis-date the boundary day, so clear it with margin. **Then verify `06 Archive/OpenCairn/.Session Transcripts/YYYY-MM-DD.md` exists for the caught-up date.** If it does not, do **not** hash a missing/empty file and do **not** delete the flag — hash what you can, leave the flag in `pending/` for `$weekly-hygiene`, and report it as partially processed.
      - **Attest every required target with the shared writer:** the listed work products (recompare immediate hashes; on change, use $provenance Step 5's superseding re-hash); that date's exported transcript; that date's final session log (`06 Archive/OpenCairn/Session Logs/YYYY-MM-DD.md`, after C1.e + C1.g). `provenance-write.py attest` retains their exact preimages, so later export/link-healing does not make proof recovery depend on source JSONL retention. `provenance-finish.sh` is the **sole flag-removal gate**: it validates every current digest, retained snapshot and required selected proof under the flag lock. Any failure leaves the flag pending for $weekly-hygiene; no direct log append, manual snapshot copy or row-only deletion check. See $provenance for the commands.
   i. Display:
      ```
      ⚠ $goodnight was not run for [Day DD Mon] — caught up:
      ✓ Daily report generated: 06 Archive/OpenCairn/Daily Reports/YYYY-MM-DD.md
      ✓ [N] undone items routed from [Day]'s section
      ✓ [Day] section collapsed
      ✓ Audit: clean pass [OR "🔧 Audit: N findings fixed and re-audited clean — see [paths]"]
      ✓ Provenance: N files hashed [OR "⚠ Provenance: partially hashed — flag retained for $weekly-hygiene" if a required target was missing; omit the line entirely if no flag existed]
      ```

### C2. Reconcile post-goodnight sessions

**Before any skip or session deduplication**, run Step 8's Completion check across This Week and Steps 9–10's verification and summary refresh for the affected dates. Include already closed days, even with no new session, no C1 work or all sessions already listed. Read late evidence before deciding what to append. Never close today. Report repairs and unresolved matches even when the session pass below has nothing to add. Its skips apply only to session processing.

For each date in C1’s lookback window that now has a daily report (whether from $goodnight or C1), check for late sessions:

1. Read the day's session log.
2. Find the goodnight session — match pattern `^## Session [0-9]+ - Goodnight:` (colon required to distinguish from sessions that happen to mention "goodnight" in their topic). Also match both `Goodnight catch-up via /morning` and `Goodnight catch-up via $morning` for catch-up sessions.
3. If no goodnight session found → skip.
4. Extract the goodnight session number. Check if any sessions exist with a higher number.
5. If no post-goodnight sessions → skip silently.
6. If post-goodnight sessions found:
   - Read each post-goodnight session block.
   - **Drop the ones already reconciled.** Read the daily report's `## Sessions` list and skip any late session whose number or topic already appears there. C2 re-runs over every day that has a report — a second $morning the same day, or tomorrow's pass over yesterday, hits the same sessions again, and the session-log test at step 4 stays true forever. If every candidate is already present, skip the session append and its note.
   - Add the remaining late session(s) *inside* the daily report's `## Sessions` section. Re-read from that heading through the next H1/H2 (or EOF), compose the complete old and replacement blocks, and apply one `locked-edit.sh --replace` call under §5. **Never use `--append`:** it writes at EOF, while `## Sessions` is followed by other sections, so the rows would land outside the list while still fooling a grep-based success check. Keep live tasks in their SSOT files. The Step 8 check accounts for evidenced completions in the report.
   - **`## Blockers`: delete a line that a late session demonstrably closes** — from this report and from any later report already carrying it — with `locked-edit.sh --replace`. Never reword a line; without that evidence leave the list alone. The next close-out carries from this list, so a closed blocker left here is carried indefinitely.
   - Keep `## Today's Plan` frozen except for Step 8's evidenced completion amendment. Leave `## Calendar` and `## Outside-Agent` unchanged.
   - Add a note at the end of the Sessions section naming only the sessions this pass appended: `*Sessions N–M added by $morning (ran after close-out)*`. If an earlier pass already left such a note, extend its range rather than adding a second one.
   - **Refresh the collapsed day's one-liner in This Week.md.** Re-run Step 10's counts from the current report/log, preserving the completion edits; late sessions invalidate a carried tally. $goodnight Step 10 collapsed the day to `## [emoji] [Day] [Date] — [Theme] ✅` + one sentence + report link. If the late sessions change what the day amounted to, extend that sentence to mention them; otherwise leave it alone. (Do not invent a new count where the summary has none.)
   - Display:
     ```
     ✓ Reconciled: [N] post-goodnight session(s) added to [Day DD Mon]'s daily report
       - Session M: [Topic] - [outcome]
     ✓ This Week.md collapsed-day summary extended (only if the late sessions changed the day's shape)
     ```

### C3. Complete a deferred catch-up debrief

Accept the caught-up dates and report paths returned by catch-up mode. When `$morning` reaches Open Space, run Step 3's **Calendar check** for each pending day, then ask (drop the calendar question when no events were listed):
> "Before we move on — for [Day DD]: which of the calendar items above did you do? Did you do anything else outside parked agent sessions? (exercise, errands, social, admin) It won't have been captured at close-out."

Wait for the answer. If an answer names no day and several caught-up dates are possible, clarify the day before writing. Record calendar answers under Step 3's **Calendar answers** rule, inserting or extending `## Calendar` in that date’s daily report after `## Sessions` (or `## Today's Plan` if no Sessions). For supplied activity, insert or extend `## Outside-Agent` after `## Calendar` (or `## Sessions`, or `## Today's Plan`). Both go before `## Blockers` (or the `---` links footer). Use a bounded `locked-edit.sh --replace`, preserve existing entries and avoid duplicates. Write before asking the next question and show the capture receipt. If the answer supplies no activity and answers no calendar item (a bare "no" answers none unless the user says none were done), leave the report unchanged. Return any other captures to `$morning` Step 5. If activity arrives later in the morning conversation, this same entry point accepts the answer without repeating the prompt.

## Guidelines

- **Technical, not emotional:** Focus on state and status, not feelings
- **Accountability:** Each session line should clearly state what was accomplished — the Sessions list is the record of what got done
- **Quick:** This should take 3-5 minutes unless there's a lot to capture
- **No guilt:** If it was a low-output day, just note the status honestly
- **Always resolve vault path first:** Step 0 confirms `VAULT_PATH` is set and points at a real directory. If it doesn't resolve, abort rather than silently fail.
- **File locking is mandatory — via the dedicated scripts** (`write-session.sh`, `update-session-section.sh`, `backfill-files-updated.sh`, `locked-edit.sh`), never inline `flock` and never a raw write on shared files (see `_shared-rules.md` §5).

### Working Memory Model (Critical — nightly interactive flow)

**Session files are inputs, not ground truth.** Once you read them in Step 2, work from your working memory for the rest of the command. This prevents the bug where:
1. the user says "that's done"
2. You acknowledge it
3. You re-read the session file (which still shows it open)
4. You present it as open again

**The flow:**
1. Read session files once (Step 2) - populate working memory
2. Ask about completions BEFORE presenting (Step 3) - update working memory AND files
3. Present from working memory (Step 5) - never re-read files mid-flow
4. Handle mid-flow corrections (Step 6) - update working memory AND files
5. Generate the daily report from working memory plus Step 8's completion evidence

**Do not re-import stale session conclusions after a user correction.** When the user marks something done you update the SSOT files (This Week.md, Tickler, project files — see Step 4) so future runs see correct state; session logs stay as the historical record, and Step 8's evidence reads and the shared review retain the correction.

## Triggers

This command should trigger when the user says:
- "goodnight"
- "end of day"
- "close out"
- "wrap up the day"
- "done for the day"

## Integration

- **Reads from:** This Week.md, today's agent session log, project docs, a calendar connector if one is available (the closed day's events, read-only)
- **Creates:** Daily Reports
- **Updates:** agent session log (adds goodnight session), This Week.md (marks completed items `[x]`, collapses today's section, carries undone items forward within This Week.md), Tickler.md (deletes completed items), Project docs (marks complete, Current Objective / Next Actions if needed)
- **Complements:** `$morning` (start of day), `$park` (end of session), `$afternoon` (mid-day)
- **Close-out:** shared read-only review at Step 15, also used by Park and C1 catch-up
- **Replaces:** the deprecated daily-review workflow
