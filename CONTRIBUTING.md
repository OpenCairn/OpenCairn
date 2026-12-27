# Contributing to OpenCairn

## External Contributions

Issues and proposals are welcome. A pull request containing code, documentation or media will not be merged until every contributor has signed the [OpenCairn Contributor Licence Agreement](CONTRIBUTOR_LICENSE_AGREEMENT.md) and the project owner has confirmed acceptance.

The agreement leaves ownership with the contributor while granting the project the rights needed to distribute the contribution under OpenCairn's public licence and commercial or proprietary licences. Identify any third-party material before submitting it. Opening a pull request does not by itself grant additional rights or confirm acceptance of the agreement. The project owner records accepted agreements privately by GitHub username, agreement version and acceptance date; owner confirmation is separate from the contributor's pull-request attestation.

## Development Workflow

**Template repo:** `~/repos/OpenCairn/` ([GitHub](https://github.com/OpenCairn/OpenCairn))

**Architecture:** Two copies of commands/scripts, synced bidirectionally by `/sync-template`:

```
Template repo (~/repos/OpenCairn/)
   .claude/   <-->  Personal (~/.claude/commands/, ~/.claude/scripts/)
   codex/skills/  <-->  Personal (~/.codex/skills/)
   codex/AGENTS.md  -->  Personal install bootstrap only (never reverse-synced)
                    |
                 GitHub
```

`~/.claude/commands/` and `~/.claude/scripts/` contain **copies** (not symlinks) of the template files. `/sync-template` classifies each file as identical, diverged, template-only, or personal-only, and syncs per file with user confirmation for conflicts. Codex skill directories — including nested resources such as `agents/openai.yaml` — sync through the same run via their own lane. The repository's generic `codex/AGENTS.md` is an install bootstrap, not a reverse-sync source; a live `~/.codex/AGENTS.md` may contain private local instructions and must never be propagated into the repository. `.claude/agents/` holds subagent definitions (currently the read-only reviewer seat used by `/audit` and `/second-opinion`), copied by hand to `~/.claude/agents/` or loaded through the plugin manifest's `agents` entry.

The two trees are deliberately asymmetric: `.claude/` is a **live load path** — Claude Code reads `.claude/commands/` and executes `.claude/scripts/` in place when the repo is cloned as a vault, and the plugin manifest points at it — whereas `codex/` is a **distribution tree** that users copy out to `~/.codex/` (Codex CLI has no per-project skills convention). Don't rename `.claude/` for symmetry; the path is load-bearing.

### Edit → Test → Sync → Push

1. **Edit** commands in `~/repos/OpenCairn/.claude/commands/` (the template repo is the source of truth); edit Codex skills and their metadata/resources in `~/repos/OpenCairn/codex/skills/`
2. **Run** `/sync-template` to copy changes to `~/.claude/commands/` and `~/.codex/skills/` for testing; review generic `codex/AGENTS.md` changes manually
3. `/sync-template` handles the personal info check, commit, and push

### Check a behaviour change on behaviour

`tests/` covers scripts, not what an agent does with a skill. Before acknowledging a prose change meant to alter behaviour (a new rule, step or gate):

1. Pick one real task the change should affect and one it should not. Write each prompt as a user would, without mentioning the change or a test, and use ordinary directory names: agents that can tell they are being tested behave differently.
2. Run the old and the new skill on the same prompts in fresh sessions against fixture or scratch state, never inheriting the live session's id (`tests/session_isolation.py` shows which variables to clear).
3. Judge from the transcript and the files written, not the agent's summary: which files it opened, which commands it ran, where it stopped. When the result is a judgement call, have a reviewer from a different model family compare the outputs without knowing which is new.
4. Record the prompts, both transcript paths and the observation that differed. If old and new behave the same, the change has no observed effect yet; say so in the commit message instead of claiming one.

### Run the tests

Run the suite in parallel; `uv` supplies the packages without installing them:

```bash
PYTHONPATH=. uv run --no-project --with "pytest>=9,<10" --with "pytest-xdist>=3.8,<4" \
  --with "numpy==2.3.5" --with beautifulsoup4 --with lxml python -m pytest tests -q -n 8
```

Lower `-n` on a busy machine. Transcript-extraction tests are skipped without `pandoc` and `rg`.

### Personal-Only Commands

Some commands are personal and not part of the template (e.g. `ralph.md`, `sync-template.md`). These live only in `~/.claude/commands/` and `/sync-template` skips them.

### Personal add-ons

To change how a template skill behaves on your machine without editing it (an edited copy shows up as diverged on every sync), put your additions in `${XDG_CONFIG_HOME:-$HOME/.config}/opencairn/skill-addons/<skill>.md`. A skill that carries a **Personal add-on** line reads that file first and lets it override the skill's own text. Add-on files sit outside the synced trees, so they are never copied to the template or published. To make another skill support add-ons, add the same line to it and to its Codex rendering, with that skill's name in the path.

### Codex Rendering Integrity

`codex/render-map.json` records the Claude source and Codex rendering for every ported skill and shared support file. The files are deliberately rewritten for each harness rather than generated, so their recorded hashes are a review gate, not a claim that their text should match.

After editing a mapped source or rendering, review the pair and update the Codex file if needed. Then acknowledge only the pairs you reviewed:

```bash
python3 .github/scripts/validate_codex_renderings.py --acknowledge morning park
python3 .github/scripts/validate_codex_renderings.py --check
```

`--check` passes with exit 0 and a `validation passed` line. A missing file, unregistered rendering, invalid `SKILL.md` frontmatter, or changed hash exits 1 and names the affected pair. `/sync-template` runs the same check before pushing, and GitHub Actions runs it on pushes and pull requests. Never acknowledge a pair without reading its source and rendering.

### Shared-rule distribution

`_shared-rules.md` remains the core and installation marker. Its `_shared-rules-planning.md`, `_shared-rules-reviewer.md` and `_shared-rules-content.md` siblings contain the relocated sections; original section numbers remain valid through the core directory. Review and copy this set together in each harness. Copy supplements before core and dependent skills, then verify their hashes against the reviewed source. Never distribute a core file that points to absent supplements. Rule consumers load only the sections needed for their operation.

Codex's `update` and `migrate` adapters execute `{VAULT}/.claude/commands/update.md` and `{VAULT}/.claude/commands/migrate.md`. When those are separate from the home-directory command copies, include the actual runtime paths in deployment review and verification; checking only `~/.claude/commands/` does not verify the adapters' inputs. Reconcile unrelated local differences before replacing a runtime copy.

### Shared close-out dependency

Park and Goodnight read `_closeout.md` from their own harness support directory. Review and install the support file before either consumer, including vault-local Claude command copies. Codex Goodnight also uses the existing `park/scripts/park-review.py`; preserve that resource when installing the consumers. The protocol owns inventory, coverage, verification and the read-only review/fix loop; caller files own sequencing and day-specific work. Do not restore the retired batched preparation helper.

### No Personal Examples

All examples in template commands must be generic (e.g. "Workshop (3h)", "Dinner with Sam"). Never use contributor-specific details (project names, people, locations) that other users would need to change.

### Single Personalisation Point

Users configure one environment variable:

```bash
# Add to ~/.bashrc or ~/.zshrc
export VAULT_PATH=/path/to/your/obsidian/vault
```

All commands derive paths from `VAULT_PATH`. No other configuration needed.

### Pre-Commit Check

Before pushing, verify no personal information has leaked into the template:

```bash
cd ~/repos/OpenCairn
grep -rE -i "your_name|your_home_path|your_personal_details" \
  --include="*.md" --include="*.sh" --include="*.py" --include="*.json" \
  --include="*.yaml" --include="*.yml" --include="*.toml" | grep -v ".git/"
# Should return nothing
```

Substitute your own identifiers (name, home path, workplace, etc.) for the placeholders above.

`/sync-template` Phase 4 runs this automatically.

### Breaking Changes

OpenCairn has real external users. Prompt-level changes (command `.md` files) are soft — Claude adapts. Structural changes (directories, filenames, script arguments) are hard breaks and need migration guidance or a changelog entry. At minimum, flag breaking structural changes in commit messages.

## Commit Signing

All commits to this repository are signed with SSH keys. GitHub shows a "Verified" badge on each commit. `/update` checks whether the template commit is signed and emits an informational message if your local git isn't configured to verify signatures (not a security warning — the command still runs). Pinned mode (`/update --tag VERSION`) is stricter: it verifies the release tag's signature and **fails closed** — an unsigned, lightweight, or unverifiable tag aborts rather than continuing.

To enable local verification:

```bash
# 1. Create an allowed_signers file with the maintainer's public key
echo "harrisonaedwards@gmail.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAII2W2hHbB2SqhuxctJVhXBgEAOWI0SKJxp/WN96Gtibq harrison-signing-key" > ~/.ssh/allowed_signers

# 2. Tell git to use it
git config --global gpg.ssh.allowedSignersFile ~/.ssh/allowed_signers
```

After this, `/update` will show "Template commit is signed and verified" on each run.
