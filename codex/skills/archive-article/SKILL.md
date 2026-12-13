---
name: archive-article
description: Archive an article or research paper into the vault as a structured reference note with synthesis, verified citations and existing-note links.
---

# Archive Article

Archive the article the user supplied as a useful reference note, matching its domain and the destination's conventions. Accept a URL, pasted text, or content already fetched in this session. This is synthesis, not a verbatim full-text archive; use `$archive-transcript` for published podcast/talk transcripts.

## Phase 0: Resolve the vault

```bash
"${VAULT_PATH:?VAULT_PATH not set}/.claude/scripts/resolve-vault.sh"
```

Stop on failure; never guess the vault path. Read [../_shared-rules.md](../_shared-rules.md) (core, including §§5 and 25), then [../_shared-rules-content.md](../_shared-rules-content.md) §§14, 15 and 26. Read the vault's search-routing document when available. All vault creates, edits and appends use `locked-edit.sh`; an editor or `apply_patch` is not a substitute. Supporting paths are relative to this skill directory, not the shell working directory.

## Phase 1: Gather the article

Source precedence: the user's explicit paste or correction for this archive → content already fetched this session → a fresh fetch. Reuse available content; do not scrape again just to repeat a completed step. Use other sources for metadata or cross-checking. If several articles are in play and the target is unclear, ask which one.

For a URL, follow the shared §26 fetch ladder:

1. Use §15's static extraction mechanics (`curl`, `python3` with `bs4`/`lxml`, `pandoc`) to preserve source text on disk. Its transcript word-count floor, transcript-heading split and speaker checks do **not** apply to articles. Judge whether the actual article body was extracted, including short articles.
2. If needed, use an available configured page-fetch connector. A quota/credit error means move to the next route, not retry or ask for a top-up.
3. Use Codex web tooling for discovery and available source text. If a result supplies only a summary or metadata, label that limitation; it cannot support verbatim body quotes.

For a description-only input (no URL, paste or fetched body), search the web for the primary article and fetch the best candidate by the ladder above. Put its title, venue, date and URL in the Phase 3 question so the user confirms the article and the destination together; write nothing until both are confirmed.

Keep the text used for the synthesis and quotation checks reachable in scratch files or tool results. If no usable body remains (including no credible candidate for a description), ask for pasted text or another link. Do not manufacture an article note from metadata alone.

For a multi-part series or a source too long for one pass, fetch every part and synthesise from the full text; the author's own summary or key-takeaway sections are a cross-check, not the synthesis basis. A chunked or sub-agent full read is fine, but its draft goes through the Phase 7 value and attribution trace.

## Phase 2: Identify the primary source

Look for a DOI, original-paper link, dataset, official document, author or original publication. Resolve a supplied DOI and verify its citation metadata. If discovery is needed, search the title and author through PubMed/publisher sources for academic work, or the original author/publisher for other material. Ask for an identifier only after the available automated routes fail.

Prefer citation metadata from PubMed or publisher metadata tags, then the publisher page; cross-check metadata extracted from a scraped body. Do not infer missing authors, dates, sample sizes or identifiers.

When the primary abstract or full text is reachable, read it and use it to verify the secondary report. Prefer the primary as the synthesis basis unless the user explicitly wants the secondary piece archived in its own right. Distinguish abstract-only access from full-text access. If only the secondary body is available, say so in the note; a primary citation does not turn a secondary summary into a primary-source reading. Keep the report's publication date separate from the primary's date.

## Phase 3: Choose a destination

Use the user's latest explicit destination that covers this article, including a decision made this session for the whole story or series. Approval for one article ends there. A matching author or venue can guide a proposal but never grants consent.

Do not ask again about a settled destination. Check that the folder exists. If the folder is missing, ask before creating it unless the user requested creation. Do not write the note until the destination is specified or confirmed.

Classify by the article's useful insight as well as its topic. If the destination is open, search the relevant `04 Areas/` surface for topic, author and domain terms and read promising notes to identify an existing cluster. A folder name alone does not establish its contents. Prefer an established home over inventing a taxonomy. If a new subfolder is needed, include it in the destination proposal.

**Ask only about unresolved choices.** If the destination is open, offer your recommended path alongside any fitting cluster alternative and ask the user to confirm or name a different location. Even with a settled destination, confirm a description-only article's identity and the series format (one note vs one per part) when applicable and still undecided. Combine pending questions and wait for the answer before writing.

Inspect 2–3 sibling notes where available, following their usual filename, frontmatter and section conventions. Use a takeaway filename for a practice-notes collection or an author/topic/venue filename where that is the existing convention. Do not ask again about low-stakes naming choices.

## Phase 4: Check for duplicates

Before writing, search the canonical URL and DOI, when available, as literal strings across the vault's Markdown notes. Run this before the location question when it can resolve both in one interaction. Bound by file type, not a hand-picked folder list:

```bash
rg -l -F --hidden --no-ignore -g '*.md' -g '!**/.git/**' \
  -- "<DOI_OR_CANONICAL_URL>" "$VAULT_PATH"
```

Run each identifier separately. Exit 1 means no matching Markdown note on that searched surface; another error means the search failed. Inspect every candidate before calling it a duplicate: a source mentioned in a reading list or project note is not an archived article. Search distinctive title terms in the intended folder and related clusters too, widening if needed.

An existing archive → ask update or skip unless already authorised. A mention-only hit → continue and report/link it where useful. Also check the destination filename for collisions. Do not overwrite an unrelated note.

## Phases 5–6: Compose, link and save

Compose the complete note, including verified links, before saving. Use this spine proportionately, adapting to the material and the folder's conventions:

```markdown
# {Title}

{One-sentence takeaway supported by the source.}

## Key Findings

- {Concrete findings; keep each number's measure qualifier, denominator and period.}

## Details

- **Source:** {Authors / institution / outlet}
- **Design / nature:** {Study design and sample, or type of piece}
- **Subject:** {What was studied or discussed}

## Application

{What the findings may change, with inference distinguished from source claims.}

## Limitations

{Relevant uncertainty, design limits or counterpoints.}

## Source

{Verified citation, DOI/URL and PMID where applicable.}
{Reported by: secondary citation, if used. State the actual synthesis basis.}
```

For clinical material, match the closest sibling convention, such as Study Details / Clinical Application / Limitations or Mechanism / Evidence / Practical / Safety. Include practical details only where the source supports them. For guidelines or consensus documents, use Key Recommendations or Guideline Summary rather than forcing study sections. For essays or news, use Key Points and relevant Caveats / Counterpoints. Omit inapplicable fields rather than filling them with guesses.

Shortlist useful related documents or entities, then verify each link target against the actual vault. Use the search-routing document's reliable filename/index route; if Obsidian is unavailable, enumerate filenames with `rg --files --hidden --no-ignore -g '*.md' -g '!**/.git/**' "$VAULT_PATH"` and confirm candidate paths. Tool errors are not proof a note is absent. Resolve ambiguous basenames with the full vault-relative path. Link only existing notes, at most once per meaningful term; plain text is valid when no verified target exists. If a sentence attributes content to a linked note (`[[X]] has prompts for…`), read or search that note for the attributed item before saving; with no hit, reduce it to a plain pointer or drop the attribution. Do not create speculative concept links.

Stage the final Markdown outside the vault and save it once by the §14 route. For a new note, after the collision check:

```bash
"${VAULT_PATH:?VAULT_PATH not set}/.claude/scripts/locked-edit.sh" "<DESTINATION>" --replace-whole MISSING < "<STAGED_NOTE>"
```

Exit 2 means the path exists and nothing was written: `cmp` the staged note against it — identical bytes are a duplicate run (report and stop), different bytes are a filename collision (agree another name). For an authorised update, read the existing note, rebuild the complete note in staging with unrelated content preserved, and save with `--replace-whole <sha256 of the existing file>`; on exit 2, re-read and rebuild. Do not bypass the lock. Check the exit code.

## Phase 7: Verify and report

Confirm `cmp "<STAGED_NOTE>" "<DESTINATION>"` exits 0; a fix anywhere in this phase rebuilds the staged note, re-saves it with `--replace-whole <sha256 of the saved file>` (exit 2: re-read and rebuild) and repeats this `cmp` and the checks. Then check the saved bytes, not just the draft, because a formatter can act after the save:

```bash
rg -n '["“”‘]' "<DESTINATION>"
rg -n '^ *>' "<DESTINATION>"
```

Trace every quoted phrase and blockquote to the actual source text. Include straight-single-quoted phrases in the manual review too; the pattern omits apostrophes deliberately. Strip inline code markup when comparing. If only a summary was available, use unquoted paraphrase; an exact citation title may still trace to verified metadata. A paraphrase is not a quotation. If a formatting hook changed a source-spelled token, restore the original spelling in the staged note and protect it per §14; do not reinterpret corruption as permission to paraphrase a quote.

Re-read the Source section and compare author, title, venue, date and identifier spellings with the citation metadata. Preserve source spelling in citations and quotes; the user's locale governs your own prose only. Verify written wikilink targets and URLs after saving.

Trace values and attributions against the retained source text — including a draft a sub-agent produced, which stays untraced until this passes. For every number, find its source line by literal search and confirm the measure qualifier matches (raw vs adjusted/excess, gross vs net, relative vs absolute, denominator, period); never join differently-qualified figures with "or"/"and" as alternatives. For every attribution to a part, chapter, speaker, section or linked note, confirm that location carries the claim.

Apply §19's clause trace to Bottom line, H1 and Application claims, including paraphrases. Compare each with its source and the note's Limitations/tables, retaining the source's hedge, modal, frequency, timeframe and scope words. Report `Scope check: C adapted clauses traced; R revised` only after completing the clause traces.

Report the saved file, its destination and any material source/access gaps. Include `Quote check: N quoted phrases, M block quotes, all traced`, `Value check: N values traced, M fixed` and the citation-check result only after performing those checks. Keep the note concise and descriptive; mark application inferences as inferences.

## Skill monitor

Follow [../_skill-monitor.md](../_skill-monitor.md) at completion.
