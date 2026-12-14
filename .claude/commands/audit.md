---
name: audit
description: Rigorous six-layer evaluation (Layers 0-5) of any implementation (code, config, plans, processes, systems) — by a cross-model panel by default, gracefully downgrading to whatever models are available, or a single model on request.
---

# Audit - Rigorous Implementation Review

**Shared rules:** read `_shared-rules.md` (core) and `_shared-rules-reviewer.md` §§10, 16 and 23 from this command's installation directory before preparing the review. `<scripts>` below is the `scripts/` directory beside it. Other supplements load only when their operation is needed, per the core directory.

You are auditing an implementation. This applies to anything with logic and structure: code, infrastructure, configurations, plans, processes, decision frameworks, workflows.

## Philosophy

**Zoom out before zooming in.** Most review effort goes to implementation details (Layer 4), but Layers 0-3 are higher leverage and get skipped by default. A perfectly implemented wrong approach is still wrong — and a perfectly solved wrong problem is worse.

**Resolve material findings, then close.** Verify the necessary fixes against the requested outcome. A useful audit can close with declared limitations and future qualification gates; it does not require eliminating every possible residual.

**Many eyes, uncorrelated.** By default the audit runs as a cross-model panel — Claude, Gemini, Codex, and Grok each run the full six-layer audit independently, then you synthesise. Different model families have different blind spots; agreement is signal and disagreement is more signal. A single reviewer is faster and fine for routine checks (`--claude`), but for anything hard to reverse, the panel is worth four passes.

## Completion boundary

- **Name the decision before reviewing:** the requested use, its acceptance criteria and what would actually block it. Carry these into the reviewer brief. Reviewer suggestions do not silently become new requirements.
- **Triage before editing:** put findings into **must-fix** (an evidenced failure of an in-scope criterion), **optional hardening**, or **future qualification**. Only must-fix findings enter remediation. An explicitly owned, fail-closed future pilot is a condition, not a defect merely because it has not run.
- **Make the smallest correction.** An audit of a plan does not authorise building its future harness, services or general validation framework just to eliminate uncertainty. Report a separate implementation boundary unless that work was already requested. Preserve existing authorisation; do not add approval questions for routine choices or declared limitations.
- **Default to one review, one cohesive fix batch and one focused verification.** Reuse unchanged conclusions; do not restart discovery across the whole system. Another cycle requires a reproduced remaining failure of the original criterion or a regression introduced by the fixes. Before continuing, state the criterion, failing observation and bounded next check. Speculative edge cases, reviewer disagreement alone and a desire for a zero-residual report do not qualify.
- **Stop at useful readiness.** Close when material findings affecting the requested use are resolved, stating any conditions and unrun gates. Report optional residuals without implementing them or creating task sprawl. Respect the user's time/round limit across retries; without another stated budget, bound fix verification to five minutes and stop after it unless the concrete-blocker exception above applies. If a material blocker or unreviewed fix remains, say so; do not label it clean or imply the user accepted its risk.

## Reviewers and model selection

**Default (no flag): panel.** Run all available reviewers — a fresh Claude agent + Gemini + Codex + Grok — each performing Phase 2 independently, then synthesise per Phase 3. Graceful degradation is the rule: probe availability first and run with whoever's present. The first three read from source; Grok is an API seat that reviews inlined sources (see `_shared-rules-reviewer.md` §10) — it is a full seat with a different evidence standard, not a lesser one.

**Flags** (parse from `$ARGUMENTS`):
- *(no model flag)* → panel of all available models, always. The panel is the unconditional default — no auto-downgrade on low-stakes, small-surface, or easily-reversed targets. The only route to a single reviewer is an explicit flag (`--claude` / `--gemini` / `--codex` / `--grok`).
- `--claude` → single Claude reviewer only.
- `--gemini` → single Gemini reviewer only.
- `--codex` → single Codex reviewer only.
- `--grok` → single Grok reviewer only.
- Flags combine to force an explicit subset — `--gemini --codex` runs those two, no Claude.

**Availability probe (do this in Phase 1, before despatch).** Run `"<scripts>/panel-despatch.py" probe` and announce the panel line it prints, so an unavailable seat degrades the panel up front rather than failing mid-run. If a model was explicitly requested by flag but its CLI is missing, stop with a one-line install hint rather than silently dropping it. If no external CLI is available and no flag forced one, fall back to a single-Claude audit and **say so** — `"No external model CLIs found — running single-Claude audit."` CLI absence doesn't affect the Agent tool, so that fallback is still a *fresh* Agent seat; inline is reserved for the case where the Agent also fails to spawn (see next). If the fresh Claude Agent (the Claude seat) fails to spawn: when the audit target was produced **in this same session**, drop the Claude seat and run the remaining panel — the running instance is exactly the reviewer the fresh-agent requirement disqualifies (it has already normalised its own choices), and substituting it while tagging findings `[Claude]` launders bias as independence. For targets *not* produced this session, fall back to an inline pass for that seat, tag its findings `[Claude-inline]`, and say so — the announced panel covered availability, not spawn success.

**Execution shape per reviewer:**
- **Claude seat in panel mode** = a *fresh* Agent (`subagent_type: read-only-reviewer` — the harness-enforced read-only agent definition; mechanism and fallback in `_shared-rules-reviewer.md` §10), pinned `model: fable`, `effort: xhigh` (a judgment seat whose depth must not float with the despatching session; pin and fallback rule in §10 seat tiering), independent of this conversation — important when auditing work produced in this same session (the running instance has already normalised its own choices).
- **`--claude` single mode** = the running instance audits inline (cheapest, the classic single-pass audit). When the target was produced in this session, despatch one fresh Agent seat as above instead: the running instance has already normalised its own choices.
- **Gemini / Codex / Grok seats** = despatched together by `panel-despatch.py run`, per `_shared-rules-reviewer.md` §10.
  - **The seats are not equally able to verify** — a seat denied shell cannot check any claim locally, which changes both how you brief it and how much its unique findings weigh. §10 carries the mechanism and the remedy.
  - **Grok has no filesystem access.** It reviews the files inlined into the brief at `prepare`, and its evidence standard is that inlined-source manifest rather than a read-list. Preparation over the inline size cap fails closed — resolve the complete input or announce the reduced panel rather than truncating.

The panel despatch, attribution tags, and no-vote-counting tiebreak are `/second-opinion`'s machinery — this skill reuses it rather than reinventing it (see the *Parallel cross-model panel despatch* pattern in `_shared-patterns.md`). Read `second-opinion.md` if you need the full despatch mechanics.

## Unattended runs

Applies only when the caller states the audit runs inside an unattended run or names its run contract; an interactive audit ignores this section. The contract overrides the defaults below. Read the contract file the caller names (or the run directory's `contract.json` / `contract.md`) in Phase 1 and announce the limits in the panel line. `<run state dir>` is the state directory the contract or caller names, else `$OPENCAIRN_RUN_STATE/<run-id>/`, default `~/.local/state/opencairn-runs/<run-id>/`.

- **`review_rounds`** caps panel rounds, re-audits included. At the cap the loop in Phase 4 stops whatever the findings. If fixes landed after the last reviewed round, the terminal state is **after-fixes candidate, unreviewed**; otherwise the open findings are reported as residuals. No field: cap at 1 and say so.
- **`extra_paid_budget`** (or a paid-spend field under the contract's usage limits) gates seats billed per call, such as Grok via the xAI API. Zero or absent: skip those seats (leave them out of `--seats`) and announce `Grok skipped: paid budget 0`. Otherwise read each round's cost from the Grok seat's `.err` line and stop paid seats before the next call could pass the budget.
- **Scratch stays in the run's state.** Create the directory first, then write every raw brief and follow-up with `TMPDIR="<run state dir>" mktemp …` and run `panel-despatch.py prepare` under the same `TMPDIR`, so nothing is left in `/tmp`.
- **No questions.** A fix that needs a user decision ends in **blocked**, recorded for the morning; so does a Phase 1 step that would ask (no target named, a target too large to read in full). An origin the records do not hold goes into brief field (i) as unknown.

## Instructions

### Phase 1: Identify and Scope the Target

1. **Parse `$ARGUMENTS`** for the target and any model flags (above). Resolve the reviewer set and run the availability probe; announce the resolved panel.
2. **If the user specified what to audit**, load it. **If not**, ask: "What should I audit?" — don't guess.
3. **If the target is too large to read in full** (a whole repo, a multi-file system, a complex process), ask the user to narrow scope or state which parts to prioritise. An audit that silently skips things is worse than a scoped audit that's honest about its boundaries. In panel mode, scope it in the shared brief so every reviewer covers the same ground.
4. **Read the full implementation within scope** before forming opinions. No drive-by observations. In panel mode, each reviewer reads from source — the brief gives the path and is flagged as supplementary, possibly-biassed context, not a substitute for reading.
5. **Gather the problem's origin and intent** for brief field (i) below: pull the requester's words from the session or its records; if none are held and the requester is reachable, ask once — a one-line answer is enough. Only after that may the brief declare the origin genuinely unknown. Without this step every seat is forced to audit the frame as given, and Layer 0 cannot catch the drift it exists for.

### Phase 2: Six-Layer Audit

This is the protocol every reviewer runs. An inline `--claude` audit runs it directly. Every despatched seat needs a brief, whether the panel, a single `--gemini`/`--codex`/`--grok` or a fresh Claude seat: write the raw brief once to a unique scratch file (`mktemp -t audit-brief.XXXXXX`) and follow §10's probe → prepare → despatch → collect sequence. `prepare` freezes it into `<run-dir>/brief.md`, the only input any seat receives. The substantive payload is identical across seats; transport wrappers may differ without adding instructions.

Every panel brief must begin with this exact block. It is a role boundary, not supplementary context:

```markdown
## Reviewer-seat execution boundary

You are one leaf reviewer inside an already-running review panel. Execute this brief directly and return the requested review. Do not activate or follow any audit, second-opinion, reviewer, or orchestration skill as a workflow; if one is itself in scope, inspect it only as target material. Do not dispatch another reviewer or create another panel. Do not edit files.
```

The brief must contain:

- **(a) Target:** its path and what it is.
- **(b) Scope:** what is in, what is out.
- **(c) Supplementary-context disclaimer:** "read from source first; this summary is possibly biassed, not a substitute".
- **(d) The six-layer protocol body below.** You may tailor each layer's per-type bullets to the target type (a doc target doesn't need "run the tests"), provided the tailored body is identical across all seats.
- **(e) Output format:** findings by layer, an explicit "clean" per empty layer, each finding tagged must-fix, optional hardening or future qualification against the brief's readiness criteria, and the evidence attestation each seat owes per `_shared-rules-reviewer.md` §23. Paste §23's attestation table into the brief body verbatim: the reviewer's workspace is the target, not this directory, so a pointer is an instruction it cannot follow. §23's receipt enforcement and spot-check-before-promoting rule are yours to run, not the reviewer's.
- **(f) Candour directive:** "no hedging on what you checked; label what you could not check as unverified; disagree where warranted; no sycophancy". Without it a fresh reviewer defaults to politely confirming the brief's framing, and a seat without shell asserts what it could only guess.
- **(g) A per-layer findings cap** (e.g. max 4). Uncapped lists invite padding.
- **(h) Out-of-band evidence:** every source the target's claims rest on that a reviewer cannot reach from the target itself, embedded verbatim under an established-fact heading, per `_shared-rules-reviewer.md` §16. An omitted source produces a false positive in *every* seat, and Phase 3 then reads that convergence as corroboration. Mind §16's size cap: seats have differing context windows, so an uncapped dump can truncate silently in one of them.
- **(i) Problem origin and intent:** where the stated problem came from and what the requester is ultimately after, quoted in their own words where the session has them. Quote the request, not the session's gloss on it; prefer the earliest capture; label a second-hand paraphrase as such. Layer 0 audits the frame against this field, so a brief without it forces every seat to adopt the frame unexamined or invent an intent. If the session genuinely doesn't hold the origin (after Phase 1 step 5's gather-and-ask), the brief says so rather than supplying a plausible reconstruction.
- **The Completion boundary:** the original readiness criteria, the must-fix versus optional/future-gate distinction, and the limit on scope expansion.

`second-opinion.md` Phase 1 step 4 has the worked field list this borrows from.

**Pre-flight, before `prepare`:** run §10's shell-denied-seat pre-flight — if any seat lacks shell and the audit turns on something a shell would settle, check it yourself now and embed the output under (h). Then open every source the target *cites* but the session never read, per **§16** — that gap is closed by opening the source, never by disclosing it in the brief, which merely aims all seats at the same hole and turns their agreement into an artefact of your own omission. Name every file under review as a `--target` at `prepare`: its baseline copy, taken from the working tree, is what the integrity check diffs and restores against, and it travels with the archived run so a later coder can judge findings against the bytes reviewed. Pass `--root` the repository or vault root the brief sends reviewers to search: Gemini reads only inside its roots.

**Despatch (single message, concurrent calls), per §10:** the Claude seat through the Agent tool (`subagent_type: read-only-reviewer`, `model: fable`, `effort: xhigh`) with the one-line prompt `prepare` prints, which points the seat at `<run-dir>/brief.md`, and `panel-despatch.py run "<run-dir>"` through Bash with `timeout: 1500000` passed as a **Bash-tool argument**, not a shell flag — the default 120s is far shorter than a review and the runner won't intuit it from prose alone. If the harness moves the call to the background, wait for it to finish before collecting. Print the run directory in visible text; the seat files there, not this transcript, are the per-seat record the run leaves behind. When the Agent returns, write its final message verbatim to `<run-dir>/claude.out` with the Write tool.

Surface each reviewer's session handle in visible text — the Agent id, and the Codex session id and Gemini session rows (or agy conversation id) that `run` prints — because a Phase 4 panel re-audit resumes from them. Grok has no session handle: a re-audit replays it from the sources listed in `<run-dir>/packet.json`.

**Integrity check (rules in `second-opinion.md` Phase 2A step 6).** After the panel returns and before Phase 3, run `panel-despatch.py status "<run-dir>"`: it lists every seat as returned, failed, running, missing or pending and re-hashes each target against the baseline. Restore a change a reviewer reports making from the baseline copy (never `git checkout -- <file>`, which also discards pre-existing working-tree edits), leave an unattributed change in place and surface its diff for the user, and compare any "proposes text that already exists" finding against the baseline copy, not the working tree.

Work through these layers in order. Each layer can invalidate everything below it, so don't skip ahead.

#### Layer 0: Is this the right problem?

Step outside the problem statement before accepting it. Every layer below operates *inside* the frame the target was built against; this layer audits the frame itself. A problem statement is usually a translation of someone's underlying goal — made in a conversation, a ticket, a summary, an earlier session — and translations drift. Within-frame rigour cannot catch a mistranslation.

- Restate the requester's underlying goal in your own words, independent of how the target frames it. What outcome are they actually after?
- Is the stated problem a faithful rendering of that goal, or a proxy? Try to name a concrete way the target could succeed on its own terms and still leave the requester without what they wanted — finding one is a Layer 0 finding; an honest failed attempt to find one is the clean-pass evidence.
- Is there a different problem that serves the goal better — including doing nothing, or dissolving the constraint instead of satisfying it?
- If the brief is silent on origin/intent where a requester plainly exists, that omission is itself a Layer 0 finding — against the brief, not the target. If the brief declares the origin genuinely unknowable (found code, no identifiable requester), record the status note "intent unstated; frame audited as given" and proceed — a status, not a finding, and no bar to a clean pass.

A confirmed Layer 0 finding means the work may be aimed at the wrong target. The remedy is to take it back to the requester for a reframe — never to quietly re-scope and continue. Still work the remaining layers, tagging their findings "moot unless reframed", but spend no fix-cycles on them until the reframe lands.

#### Layer 1: Is the approach right?

Before examining how it's built, ask whether it *should* be built this way. (Layer 0 asked whether this is the right problem; this layer asks whether it's the right solution to it.)

- Does this solve the stated problem fully and directly, or only a narrower proxy of it? (Whether the stated problem is the right one was Layer 0's question — don't re-litigate it here.)
- Are there simpler approaches that weren't considered?
- Does the architecture match the constraints (scale, maintainability, who will operate it)?
- Is there unnecessary complexity? (Premature abstraction, over-engineering, speculative features)

#### Layer 2: What's the operating environment?

The implementation doesn't exist in isolation. What surrounds it matters.

- For code: runtime, dependencies, network paths, resource contention, competing workloads
- For plans: who executes, what resources exist, what's the timeline, what else is in flight
- For processes: who are the actors, what are their incentives, where does friction live
- For config: what reads this, what else touches these settings, what's the failure mode
- For docs/prompts/specs: who executes them, with what tools, at what point — and which environment facts they assert that could drift or differ across machines
- Treat tool/version observations embedded in a dated brief as gate-time measurements. Re-probe when the current value matters; report drift only where a durable claim or decision still depends on the old value.

#### Layer 3: What existing state needs to migrate or integrate?

Change always meets existing reality. What's already there?

- What does this replace or modify? What breaks if the old thing disappears?
- Are there consumers/dependents that expect the current interface/format/behaviour?
- Is there data, state, or configuration that needs to carry forward?
- For plans/processes: what habits, expectations, or workflows does this disrupt?
- For content edits (docs, notes, config values): grep **case-insensitively (`-i`)** for changed identifiers across the wider repository, then apply `_shared-rules.md` §12 in full — grep-target selection (changed value vs decision anchor), hit triage (stale cross-reference / current-state confirmation / live locator / historical record / different context; ambiguous → report, don't edit), bare-anchor sweeps for content that moved out of a document, and when to prefer structural queries over text grep all live there. Stale cross-references are the most common Layer 3 miss in non-code edits.

#### Layer 4: Is the implementation correct?

Now zoom in. Evaluate the actual work product.

- For code: logic errors, edge cases, error handling, security (OWASP top 10), naming, readability
- For plans: gaps in sequencing, missing dependencies, unrealistic assumptions, unowned tasks
- For processes: missing steps, ambiguous responsibilities, no feedback loops, single points of failure
- For config: typos, wrong values, missing entries, inconsistencies with documentation
- For docs/prompts/specs: contradictions between sections, instructions an executor could reasonably misread, stale claims about tools/flags/paths/versions, inconsistency with its own stated rules

#### Layer 5: Does it actually work?

Theory vs. reality. Can you verify it runs?

- For code: run it, run tests, check for obvious runtime failures
- For plans: pick one concrete scenario and trace through every step — narrate what happens, what each actor does, where they get the information they need. Does it hold up?
- For processes: simulate the first real execution the same way — who does what, in what order, with what inputs? Where does someone get stuck or confused?
- For config: validate syntax, check that referenced paths/services exist
- For docs/prompts/specs: trace one concrete execution of the document's instructions — where does the executor stall, guess, or improvise past the letter of the text? Executor friction is evidence; cheaply testable claims (cited sections, flags, paths) get tested
- For recursive artefact sets: enumerate recursively and return a positive-control count plus an expected member from the same run. A zero-result check with no positive control establishes nothing about the set.

### Phase 3: Report Findings

1. **State the audit scope and the panel composition** at the top of the report — what was audited, any boundaries (e.g., "Auditing `src/auth/` only, not the calling code"), and which reviewers ran, with the Gemini route from `status`'s `gemini:` line (e.g., "Panel: Claude + Gemini (agy subscription, gemini-4-neon-high); Codex unavailable"), and the run directory holding the seat files (`<seat>.out` per seat that ran).

2. **Present findings by layer**, not as a flat list. Layer orders the report because a finding at a lower-numbered layer can moot everything beneath it: "wrong problem" (Layer 0) comes before "wrong approach" (Layer 1), which comes before implementation bugs (Layer 4).

3. **In panel mode, tag every finding with attribution and tiebreak disagreements.** Name the reviewers who raised each finding — `[Claude]`, `[Gemini]`, `[Codex]`, `[Grok]`, combinations, or `[All]`. Then, within each layer:
   - **Confirmed (multi-reviewer):** higher confidence, but correlated agreement is weak evidence, not ground truth — two models can share a blind spot.
   - **Disputed:** reviewers split → investigate, pick a side, say *why*. Don't hedge, don't average, don't count votes.
   - **Uniquely flagged:** one reviewer only → judge on merit (real issue → promote; idiosyncrasy → drop with a reason). Verify a unique find before acting on it — a confident single-reviewer claim is a hypothesis, not a fact.
   - **Weigh by evidence class, not by seat** — command run > quoted primary > secondary > unattested, and evidence class outranks seat count. → `_shared-rules-reviewer.md` §23.

4. **For each finding, state:**
   - What's wrong (specific, no hedging)
   - Why it matters (consequence if left unfixed)
   - Suggested fix (concrete, not "consider improving")
   - Its triage class per the Completion boundary: must-fix, optional hardening or future qualification. You assign it; a seat's own tag is input.

5. **If no findings at a layer**, say so explicitly. "Layer 3: No migration concerns — this is net-new with no existing dependents." (In panel mode, silence from a reviewer is not endorsement — only an explicit "no findings here" counts.)

### Phase 4: Fix and Re-audit

1. **Fix the must-fix batch only where the request authorises edits.** It does when the request asks for fixes, or when the target is this session's own work. A bare "audit X" of anything else (someone else's work, published or shared material, a target this session did not produce) is report-only: the audit ends at Phase 3 — present findings, then still run item 6 below so the run is recorded.
   - **Deletion discipline — surface, don't delete, content you can't attribute.** You may *delete* content only when you can attribute its creation to the change under audit. Content you cannot attribute — a bare line, an orphan, a stray value you're *inferring* is a "leak" — must be **surfaced as a finding, not removed**, especially in shared planning/state files (a weekly plan, a rendered dashboard, a tickler) where users park deliberate scratch notes (a number to grab later, a clipboard value). A bare unfamiliar token is as likely an intentional note as a leak and you cannot reliably tell them apart, so default to reporting it. Mirrors *don't auto-revert changes you didn't make*: getting it right by luck doesn't make auto-deletion correct. (Applies to delegated audits too: `park.md` Step 9's sub-agent is briefed to read this rule.)
2. **Verify the fix batch against the original acceptance criteria.** Re-read modified files and affected callers, checking Layers 0–5 where the changes could invalidate a conclusion. Reuse unchanged evidence and framing; do not turn verification into a new open-ended audit. Apply the Completion boundary before another cycle.
3. **⛔ Re-audit requires re-reading.** A re-audit pass must include at least one Read tool call on modified files. "Clean pass" without a preceding Read is a fabricated claim, not a verified result. Small, obvious fixes are the most dangerous — false confidence skips verification. This is transcript-checkable only for the orchestrating instance (its own Read calls are visible); a delegated reviewer's reads are not, so in panel re-audit require each reviewer to **state in its output what it re-read**.
4. **Fix verification is normally one focused read-only seat, bounded to five minutes or the remaining user budget.** For mechanical fixes that is the running instance re-reading per item 3; the fresh-seat rule for this session's own work governs the initial review, not this check. Resume the panel only where "does the fix land?" is itself a judgement call that needs the other families; this does not change the initial panel default. To resume, choose the next unused round N per `second-opinion.md` Phase 2B step 2 before writing any follow-up packet or seat file (N=2 only when no later round is occupied), then follow Phase 2B with a narrow follow-up — "you flagged X; the author did Y; does it resolve your concern?". Take the resume commands from there, not from memory. That N runs through the packet, baseline (`<run-dir>/baseline-rN/`; `baseline/` stays round 1's), seat files, synthesis, tags and record command; repeated re-audits and intervening cross-examinations each take another unused N. Grok has no session to resume and is replayed, tagged `[Grok rN, fresh-with-replay]`.
5. **Conclude after focused verification; do not wait for zero residuals.** Terminal states: **clean for the stated use** (no unresolved material finding; name the checked scope), **conditional readiness** (the reviewed approach is sound but named future gates must pass before use), **blocked** (a known criterion still fails or the repair needs work outside this task), **unverified** (required verification did not finish), **accepted residual risk** (only when the user actually accepted the named risk), or **unresolved disagreement** (a consequential split remains after one cross-check). Report optional hardening separately without treating it as a blocker or consent request. In an unattended run the contract's `review_rounds` ends the loop (see *Unattended runs*). A fix made after the last check remains explicitly unreviewed.

6. **Record the run** once the terminal state is reported, panel mode only, whatever the seat count. For the round being recorded, use N=1 for the initial panel or the N selected at despatch for a follow-up. Write the Phase 3 synthesis and this terminal-state report to `<run-dir>/synthesis.md` for N=1 or `<run-dir>/synthesis-rN.md` for N>1 with the Write tool (the coder needs the dispositions, and the script warns when it is missing). Resolve the vault (`resolve-vault.sh`, §1) and gate the archive layout — `"{VAULT}/.claude/scripts/check-archive-layout.sh" --enforce "{VAULT}"`; on error record without `--archive` and say so: the ledger line is still indexed with the run directory as evidence, the directory is not archived, since it would land in a pre-migration archive — then:
   ```bash
   "{VAULT}/.claude/scripts/panel-run-record.sh" "<run dir>" --skill audit --round <N> --target "<what was audited>" --claude-agent <the Claude seat's Agent id, when that seat ran> --vault "{VAULT}" --archive
   ```
   The script derives despatched and returned seats, model ids (the Claude seat's from its own transcript), wall seconds and Grok cost from the seat files (never type them), copies the run directory to `06 Archive/OpenCairn/Panel Runs/` and appends one index line to `07 System/Panel Seat Ledger.md` under lock. It records no findings: the archived seat files, baseline and synthesis are the evidence if the seat question is ever reopened, and they are coded then by a reader that is not the despatching session (a synthesis under-credits seats). Record each panel re-audit with its selected `--round <N>` and matching `-rN` seat files; never reset an occupied round to 2 or renumber it at recording. No vault resolvable (target outside any vault): run it without `--archive`, quote the printed line and the run directory, and say the line was not recorded and the evidence not archived. Single-reviewer runs (`--claude` etc.) write no line; a degraded panel still records, with `returned:` carrying what came back.

## Guidelines

- **Initial review: panel by default, single model only by explicit flag.** The panel is the unconditional default because uncorrelated reviewers catch what one misses — never auto-downgrade based on stakes or surface size. If the user wants a quicker single-reviewer pass, they say `--claude` (one reviewer: inline, or a fresh Agent seat for this session's own work); absent that flag, run the full initial panel even for a small target. Fix verification follows Phase 4’s bounded seat selection.
- **Graceful degradation, loudly.** Always announce the resolved panel and never silently drop a reviewer. A one-reviewer run is a single opinion, not a panel, and the synthesis must say so.
- **Identical brief payload across the panel.** Any framing asymmetry between reviewers defeats the cross-model signal. Write the Phase 2 brief once and send the same payload to each — the transport wrappers differ (Agent prompt vs CLI `-p` string), so aim for semantic equivalence, not byte equality.
- **Cross-model, not cross-instance.** One Claude + one Gemini + one Codex + one Grok. Two Claudes correlate; non-correlated error modes are the whole point.
- **Specificity over breadth:** Five specific findings beat twenty vague observations.
- **No hedging on what you checked:** "This will fail when X" not "This might potentially have issues with X." A claim you could not check is labelled unverified, neither softened nor asserted.
- **Layer orders, triage decides:** the layer says how much a finding can invalidate beneath it — a lone reviewer's Layer 0 finding outranks every seat agreeing on a Layer 4 nit. The triage class says whether it must be fixed: a Layer 4 defect that loses data is must-fix, and a Layer 1 "a simpler approach existed" may be optional.
- **The tiebreak is the work.** You're not chairing a committee or counting votes — investigate disagreements and decide. A panel that mechanically applies every suggestion is a slower single pass.
- **Don't pad:** If the implementation is solid, say so. "Clean pass" is a valid audit result.
- **Scope to what was asked:** Audit the target, not the surrounding codebase. Flag adjacent concerns briefly if they're blocking, but don't expand scope without asking.
- **Earn the clean pass:** Layer 0-3 findings are uncomfortable but high-value — they mean the problem or the approach itself may be wrong. A clean pass at these layers must be earned by articulating *why* the frame and the approach are right, not assumed by jumping to implementation details. Layer 0's clean pass is the easiest to fake: "the problem is as stated" is adoption, not validation — the pass is earned by restating the goal and showing the stated problem serves it.
