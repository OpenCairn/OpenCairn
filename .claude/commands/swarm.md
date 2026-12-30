---
name: swarm
description: Coordinate parallel agents for a requested outcome with independent parts, such as research, coding or document review, then verify the combined result yourself.
---

# Swarm

Use the user's goal, constraints and success checks to organise the work. An explicit invocation of this skill by the user authorises delegation for that job; it does not require a poor split. In other cases, delegate only when the request or governing instructions authorise it. Carry the same scope and permissions through every assignment. If invoked without a job, take it from the conversation; if there is none, ask what the job is and wait.

## Plan the work

Read enough of the governing instructions and source material to split the job. Identify the deliverable, where it belongs (with no requested destination, report in chat), and what evidence will show it works. Make routine choices from context. Ask for a decision only when it changes the outcome or requires authority you lack.

Choose independent work that benefits from parallel execution. Split research by separable questions or sources, implementation by owned files, and review by independent checks. Keep dependent steps in order: settle a shared interface first, then parallelise the files that depend on it. Work directly if a split would add handoffs without improving the result, and say so and why. If the Agent tool is unavailable, say so and do the work directly.

Unless the user set other limits: at most four concurrent workers, workers do not delegate further, and one retry per assignment. Before dispatch, show the split: each worker's outcome, owned paths or sources, and model if you set one.

## Delegate

- Each worker is an Agent tool call. Give it its outcome, authoritative inputs, relevant user decisions, ownership, permitted actions and acceptance checks. Omit `subagent_type` for a fresh agent, which knows only its prompt, so the brief must stand alone; use `subagent_type: "fork"` only when the work depends on this conversation. For review that needs only file reads (no shell or web), use the installed `read-only-reviewer` agent type where available; otherwise restrictions in the prompt are instructional only. Set `model` only where the user allowed model choice.
- Launch independent workers as several Agent calls in one message. Use `run_in_background: true` when you have other work meanwhile; record each returned agent ID.
- Ownership: concurrent writers get disjoint paths, and a shared file goes to one writer at a time. Before dispatch, record the tree's state: in a git repository its uncommitted changes, otherwise a listing of the owned paths with hashes. In a shared working tree, workers edit only their owned paths and run no git index operations, installs or tree-wide formatters; the coordinator runs those, and the full checks, after collection.
- Use `isolation: "worktree"` (git repositories only) when workers must build or test independently. A worktree may start from the repository's default branch rather than your current revision, so give the worker the intended base commit and any uncommitted inputs as a patch. Before editing, it resets its worktree branch to that base, applies the patch and commits it as an inputs commit (with no uncommitted inputs, the base commit stands in for it); it commits its own work on top and returns its worktree path, branch and the inputs commit. Check the base yourself, take the diff after the inputs commit, apply that to your checkout, then remove the worktree and branch, or report what remains.
- Give each worker its own fresh temporary directory (`mktemp -d`, exported as `TMPDIR`) for test files, results and caches; a separate worktree does not separate `/tmp`. Reject a result written to a shared path or naming another worker's tests.
- Inside an OpenCairn vault, every write to a vault file goes through the vault's locking scripts (`_shared-rules.md` §5). Keep those writes with the coordinator, or put that rule, the script path and the parent session ID in the worker's brief.
- Ask each worker to return what it did; each factual claim with a verbatim quote and its path or URL; each check with its command and output; and anything incomplete.

## Collect and verify

- A foreground Agent call is complete when its result carries the worker's final report; a worker launched in, or moved to, the background is complete when its completion notification arrives. Never infer completion from elapsed time or partial output, and never predict a pending worker's result.
- Follow up on a material gap with `SendMessage` and the worker's ID while independent work continues; if `SendMessage` is deferred, load it first with ToolSearch `select:SendMessage`. Keep retries within the limits and reconcile uncertain writes, by diffing the owned paths, before retrying.
- A worker's report is not evidence on its own. At collection, before you run installs, formatters or the full checks, check changed files against ownership: per worker from each worktree's diff after its inputs commit; in a shared tree, the net change since the pre-dispatch record must fall within the writers' owned paths. Then open the source for every claim the answer turns on and run the combined acceptance checks yourself. Label anything you did not re-check as worker-reported.
- Report every planned assignment as closed or incomplete (say "none incomplete" when so), citing for each closed one the source you opened or the check you ran. Close only what your checks support.

## Existing workflows

If the project's instructions name a workflow for this kind of work, such as a delivery runbook for a ticket queue, that workflow governs and this skill covers only what it leaves open. Unattended running is outside this skill: before leaving work unattended, agree the stop time, usage ceiling and permitted writes with the user.
