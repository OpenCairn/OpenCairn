---
name: shop
description: Purchase decision support — clarify what the user actually needs and why via an interactive quiz, then research fresh candidates and recommend
---

# Shop — Purchase Guidance

Decision support for buying a thing: clarify the *why* first, sharpen the *what* through a structured quiz, then research current candidates and recommend. Works standalone — no vault required (vault context, if present, only informs questions).

**Args:** optionally the thing being considered (e.g. `$shop standing desk`), plus optional `--quick` — collapses the flow for low-stakes buys: skip Phase 1 probing, single quiz call (budget + hard requirements, always including compatibility/ecosystem — for spec-defined categories like cables and chargers, compatibility IS the purchase), lighter research (3-4 candidates, one solid source each). Default is always the full flow; the skill does not silently downgrade on its own judgement. Precedence: if an exact model is named alongside `--quick`, the fully-specified shortcut (Phase 1) governs the questioning; `--quick` then only trims research depth. If invoked bare, open with "What are you looking to buy?"

## 1. Frame — the why before the what

Before any specs, understand the job. Ask open questions, 1-2 at a time (not a questionnaire):

- What prompted this now? (something broke, new need, upgrade itch, saw a recommendation)
- What job will it actually do? Concrete usage scenarios, not abstract categories.
- What is it replacing, and what specifically is wrong with the incumbent? If the incumbent can be inspected (a device the session can query, a spec label or setting the user can read, an object they can measure), record its load-bearing specs (e.g. size, resolution, effective scaling, capacity) and judge candidates against that baseline in the §4 table, not against nominal category specs.
- What does success look like — three months in, what would make this a clearly good purchase?

**Fully-specified item shortcut:** if the user names an exact model ("$shop [brand] [model]"), don't run full probing — ask one sanity question ("what's the job, and what's it replacing?") to catch a wrong-category buy, plus only the missing load-bearing constraints a defensible comparison needs (budget ceiling, compatibility/ecosystem), then go straight to research/verification of that item against its nearest rivals.

**Comparison-question shortcut:** when the user names two or more exact items head-to-head ("any reason not to buy X over Y?"), skip the quiz: ask one job/sanity question, then research only the named items. Mention a materially better rival in one line only if the research surfaces one.

**Respect de-emphasis:** when the user signals a thread is settled ("that's fine", "not the point"), stop probing it — don't circle back from another angle.

**Challenge the category if the job suggests it.** The stated product may not be the right solution for the underlying need — a different category, a repair, borrowing/renting, or not buying at all can be the honest answer. Zoom out before optimising within the stated frame. If the frame survives, proceed.

## 2. Quiz — structured clarification (in conversation)

Once the why is clear, run the quiz conversationally. Up to 2 batches, ≤4 questions per batch, each batch a numbered list with concrete options; **skip anything Phase 1 already answered.** If loaded context (vault notes, earlier conversation) already records a prior decision on a question, state it as the working assumption ("you previously wanted X — still true?") rather than re-asking from scratch. Options must be concrete and mutually exclusive — if you can't name the category's real forks from knowledge, do a quick web search *first* so the quiz offers named sub-types, not vague tiers. Before offering an option that restricts the purchase channel (a specific retailer or marketplace), or a budget bracket in a niche category, run one availability search per offered channel at that bracket; say in the option text when a channel is thin ("few listings under <bracket>"), and don't offer a combination the searches showed to be empty.

**Shape batch:**
- **Sub-type fork** — the category's genuine variants, each mapped to a use-case ("X suits A; Y suits B")
- **Budget bracket** — 3 concrete brackets with what each realistically buys in this category
- **Timeline** — need it by a date vs happy to wait for the right one / a sale cycle
- **Usage intensity** — daily workhorse vs occasional; expected lifespan

**Constraints batch:**
- **Hard requirements** — a select-all-that-apply question collects the set; the conversational form can't capture order, so follow up with one line asking the user to rank their selections firmest → negotiable
- **Compatibility/ecosystem** — existing gear, platform, sizing, region/voltage/standards
- **Condition openness** — new only vs refurb/used acceptable
- **Deal-breakers** — anything that instantly disqualifies a candidate

## 3. Research — fresh and external

- **Comparative verdicts need fresh research.** Search the current market — models refresh, prices move, last year's "best X" is stale. Never recommend from memory alone.
- Check availability and pricing in the user's region (locale from AGENTS.md or ask).
- **Retailer pages scrape unreliably; treat the result as provisional.** Listings are script-rendered, bot-gated and region-switched. Fetch in the order `${CODEX_HOME:-$HOME/.codex}/skills/_shared-rules-content.md` §26 gives, with search-result snippets as the last resort (they lag the page). A rung hits only if its text carries that offer's price and stock; an empty shell, another region's storefront or an interstitial is not a hit, so move down. Stop at the first hit.
- **Confirm before "ruled out".** A scraped figure rules a candidate out on budget, stock or regional availability only once the fetched page confirms both: (a) the figure is the listing's main offer — the seller line and the variant are on the page (not a third-party seller, another variant or a bundle); (b) the page is the user's region — currency, domain and ship-to are on the page. A search snippet confirms neither. If either cannot be confirmed, keep the candidate in as unconfirmed, or ask the user to open the listing. This applies even where budget or availability is a hard requirement; only spec-based rule-outs are exempt.
- **Verify decision-bearing claims against primary sources** — manufacturer spec sheets and measured/tested reviews, not aggregator listicles or marketing copy. Note where a load-bearing claim is marketing-only. Judge an appearance or form-factor requirement (looks like X, size, finish, profile) from the listing's or manufacturer's product images viewed this run, not from spec text; if the images can't be viewed, mark that call `[unverified]` in the table.
- **Check whether a hard requirement is a platform behaviour, not a product differentiator.** Some stated requirements are governed by the user's phone/OS/ecosystem rather than the product itself. Verify the mechanism before filtering candidates on it — if it's platform-level, say so and stop using it as a filter.
- Generate 5-8 candidates → filter to 2-3 finalists against the ranked hard requirements, checking recent-review red flags.
- **High-stakes escalation:** for expensive or hard-to-reverse purchases, offer to run the research through a deep-research harness (multi-source fan-out with adversarial verification — e.g. a `deep-research` skill) instead of inline searching. Check such a skill is actually available in this install *before* offering it; if none is, offer a deeper inline pass instead (more sources, cross-checked claims). The user accepts or declines; don't escalate silently.

## 4. Recommend

- **Value gate first.** Every price, spec and measured figure about to appear below traces to a page fetched this run or to the user's words; cut or mark `[unverified]` anything recalled from memory. Print `Value check: N values traced, M unsourced (fixed)` above the table.
- Compact comparison table: price, the ranked requirements, key deltas. Keep prose reasoning outside the cells. One footnote under the table says prices and stock were scraped on {date of the run} and need checking at checkout; mark a figure individually only if it came from a search snippet or its region is in doubt.
- **One recommendation**, with reasoning tied explicitly back to the Phase 1 why (where Phase 1 ran; on `--quick`, tie it to the quiz answers instead).
- Explicit "Ruled out" lines for transparency, reserved for a candidate that fails a ranked hard requirement or a deal-breaker — a budget, stock or availability rule-out only after the Phase 3 confirmation; otherwise the line reads "unconfirmed", not "ruled out". A candidate merely weaker on a preference stays in the table or gets a "Weaker fit: <reason>" line.
- Verbatim source quotes for load-bearing facts (specs, measured results) — protects against quick-read errors.
- **"Don't buy" is a valid verdict.** If the incumbent is fine, a model refresh is imminent, or nothing justifies the price, say so.
- **"Buy later" needs a dated backstop.** A wait verdict (sale cycle, imminent refresh) with no trigger is a revisit that silently evaporates. On vault installs, offer to write one dated line ("revisit [item] — [trigger]") to `{VAULT}/01 Now/Tickler.md`; derive the date from the trigger event, and skip if the user declines. To find the vault, run:

  ```bash
  "${VAULT_PATH:?VAULT_PATH not set}/.claude/scripts/resolve-vault.sh"
  ```

  If it errors, or `VAULT_PATH` is unset, or `_shared-rules.md` isn't at `${CODEX_HOME:-$HOME/.codex}/skills/_shared-rules.md`, skip the tickler offer silently — don't abort the run and don't ask (this overrides `_shared-rules.md` §1's abort, since the offer is optional). On success, read `_shared-rules.md` from there and substitute the resolved path for `{VAULT}`. The Tickler is a shared planning file — write via the `_shared-rules.md` §5 locking mechanism, never a raw edit.
- If no candidate clears the bar: name which constraint failed and ask which to relax — budget → nice-to-haves → hard requirements last.

## 5. Handoff

- Purchase channel advice: direct vs marketplace, warranty implications, price-tracking if timing is flexible.
- The user executes the purchase.
- **Finish in-conversation.** Don't persist shortlists, carts, or prices to the vault — pricing rots in days and the notes become maintenance liability. Only write a vault note if the user asks, or the purchase is a major, revisitable decision — and then record the decision and reasoning, not the price table.

## Skill Monitor

As you execute this skill, follow `${CODEX_HOME:-$HOME/.codex}/skills/_skill-monitor.md`: watch for gaps, and log observations at the end per that file.
