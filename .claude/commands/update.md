---
name: update
description: Update OpenCairn commands and scripts from the template repository
argument-hint: "[--dry-run] [--force] [--tag VERSION]"
---

# Update - OpenCairn Template Sync

You are updating the user's OpenCairn commands and scripts from the upstream template repository. The ordinary update apply changes **infrastructure only** (commands, scripts, and the `codex/` rendering). A required, consent-gated `/migrate` handoff may separately modify vault content before `/update` resumes; CLAUDE.md is never touched.

**Universal user route:** run `/update`; if it asks for `/migrate`, complete that migration and run `/update` again. Both commands are idempotent. The current updater performs the migration handoff and resumes automatically where the installed version permits; v0.8.0 must still make its first explicit handoff because it predates this bridge.

**Two modes.** By default `/update` tracks the template's main branch (latest, possibly unreleased). Pass `--tag VERSION` to instead pin to a specific signed release and verify its tag signature before applying anything — the supply-chain-cautious path. The two modes differ only in *what* you compare against (Step 3b/3c); replacement review and apply (Steps 4–6) are identical.

## What Gets Updated

| Category | Path | Action |
|----------|------|--------|
| Commands | `.claude/commands/` (whole tree, including subdirectories) | Per-file review (accept/skip) |
| Scripts | `.claude/scripts/` (whole tree, any extension) | Per-file review (accept/skip) |
| Agents | `.claude/agents/` (subagent definitions) | Per-file review (accept/skip) |
| Codex rendering | `codex/` (AGENTS.md + skills tree) | Per-file review (accept/skip); accepted skills offered to the resolved live Codex install (Step 6b) |
| CLAUDE.md | `CLAUDE.md` | **Never touched** |
| Vault content | `01-07 folders` | **Never touched** |
| Settings | `.claude/settings*` | **Never touched** |

## Git Command Constraint

Do not use `git show ref:path` (colon syntax) — Windows Git Bash mangles the colon. Use `git diff` to compare and `git checkout` to restore. All commands in this skill already use cross-platform forms; this constraint prevents improvisation with colon syntax during execution.

## Shell Variables Do Not Persist

Each Bash call runs in a fresh shell, so a variable assigned in one fenced block is **empty** in the next. `$REMOTE`, `$BRANCH`, `$REF`, `$TARGET`, `$VERSION`, `$ASF`, `$LOCAL_FILES` and `$TEMPLATE_FILES` below are notation for values *you* resolve and then **substitute literally** into every later command — never carry them across blocks as shell state. An empty ref is not a harmless no-op: `git checkout -- <path>` silently discards the working tree against the index.

Where a block assigns a variable and consumes it, keep the assignment and its consumers in that **same** block. Where a value is needed in a later step, write the resolved literal (e.g. `origin/main`, `refs/tags/v1.2.3`) into the command you run.

## Live Installs Come Only From a Commit

Every copy into the live Codex root (Step 3d adapters, Step 6b) installs bytes from this checkout's working tree, which no commit may contain. Immediately before the first live copy of a run, run the install-source gate:

```bash
# opencairn: install-source-gate
DIRTY=$(git status --porcelain --untracked-files=all -- codex/)
if [ -n "$DIRTY" ]; then
  echo "✗ Refusing to install: this checkout has uncommitted changes under codex/:"
  printf '%s\n' "$DIRTY" | sed 's/^/    /'
  echo "  Live files are installed only from a commit; these bytes match none."
  echo "  To install your changes, commit them, then re-run /update:"
  echo "    git add -- <paths>"
  echo "    git commit -- <paths>"
  echo "  To install the committed versions instead, set the changes aside, then re-run /update:"
  echo "    git stash push --include-untracked -- codex/"
  exit 27
fi
echo "INSTALL_SOURCE_CLEAN $(git rev-parse HEAD)"
```

Exit 27 stops all live copying for this run. Neither `--force` nor any other flag bypasses it; only the user's own commit or stash clears it. Untracked files count as dirty: an untracked file under `codex/` is exactly the uncommitted content this gate exists to keep out of the live install. Paths outside `codex/` are not install sources and never trip it.

After the copies, record every candidate whose live copy is now identical (copied this run or already identical), as paths relative to `codex/skills/`, with the immutable target commit from Step 3c substituted:

```bash
# opencairn: install-manifest
TEMPLATE_COMMIT="<the immutable target commit>"
python3 - "${CODEX_HOME:-$HOME/.codex}" "$TEMPLATE_COMMIT" <installed-file-1> <installed-file-2> ... <<'PY'
import datetime, hashlib, json, os, subprocess, sys, tempfile
root, template, files = sys.argv[1], sys.argv[2], sys.argv[3:]
def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()
head = git("rev-parse", "--verify", "HEAD^{commit}")
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
entries, bad = {}, []
for rel in files:
    repo_path, live = "codex/skills/" + rel, os.path.join(root, "skills", rel)
    tree = git("ls-tree", "HEAD", "--", repo_path).split()
    if len(tree) < 3 or tree[1] != "blob" or os.path.islink(live) or not os.path.isfile(live) \
            or git("hash-object", "--path=" + repo_path, "--", live) != tree[2]:
        bad.append(rel)
        continue
    with open(live, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    entries[rel] = {"sha256": digest, "git_blob": tree[2], "source_commit": head,
                    "template_commit": template, "installed_at": now}
if bad:
    print("✗ Live copy does not match HEAD; manifest not written:", *bad, sep="\n    ")
    sys.exit(28)
path = os.path.join(root, "opencairn-install-manifest.json")
data = {"schema_version": 1, "files": {}}
if os.path.exists(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
data["files"].update(entries)
data["updated_at"] = now
fd, tmp = tempfile.mkstemp(dir=root, prefix=".opencairn-install-manifest.")
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    json.dump(data, fh, indent=2, sort_keys=True)
    fh.write("\n")
os.replace(tmp, path)
print(f"✓ Recorded {len(entries)} live file(s) from {head} in {path}")
PY
```

The manifest (`opencairn-install-manifest.json` in the Codex root, outside `skills/`) keeps one entry per live file: its SHA-256, Git blob, the checkout commit it was installed from (`source_commit`) and the template target (`template_commit`). Entries for files not named in this run are kept. Exit 28 means a live copy no longer matches the committed source (a concurrent edit between gate and copy); report the listed paths and stop rather than recording them.

## Instructions

### Step 0: Bind the update to the resolved vault checkout

```bash
"${VAULT_PATH:?VAULT_PATH not set}/.claude/scripts/resolve-vault.sh"
cd "$VAULT_PATH"
test "$(git rev-parse --show-toplevel 2>/dev/null)" = "$(pwd -P)"
```

Abort if resolution, `cd`, or the exact-root check fails. Every relative path and git command below is scoped to this checkout; never run the updater against the caller's previous working directory.

Because the `cd` above does not persist into a later Bash call, prepend `cd "$VAULT_PATH" || exit 1` to every subsequent fenced Bash block in the same call that executes that block. Treat any block that omits this runtime prefix as notation, not as permission to run it in the caller's directory.

### Step 1: Verify Git Repository

```bash
git rev-parse --is-inside-work-tree 2>/dev/null && echo "GIT_OK" || echo "NOT_GIT_REPO"
```

If not a git repo, abort:
```
✗ This vault isn't a git repository. /update requires git.

If you copied files instead of cloning, you can fix this:
  cd /path/to/your/vault
  git init
  git remote add template https://github.com/OpenCairn/OpenCairn.git
  git fetch template
  git add -A && git commit -m "Baseline before first /update"
Then run /update again.
```

**Also check for an unborn HEAD** (repo initialised but no commits yet — e.g. the user ran `git init` without a baseline commit):
```bash
git rev-parse --verify HEAD >/dev/null 2>&1 && echo "HEAD_OK" || echo "NO_COMMITS_YET"
```
If `NO_COMMITS_YET`, abort and instruct: `git add -A && git commit -m "Baseline before first /update"`, then re-run. Without a baseline commit, every local file is untracked and the Step 4–6 comparison cannot distinguish local customisation from a missing template file.

### Step 1b: Guard the staged surface

Before fetching, enumerate every staged path with `git diff --cached --name-only`. If any staged path is outside `.claude/commands/`, `.claude/scripts/`, `.claude/agents/`, or `codex/`, abort: the updater must not combine another session's staged work with its own commit. If managed paths are staged, do not write or unstage anything. Remember the exact list as a possible interrupted update and continue through the read-only fetch, signature decision, and immutable-target resolution only; the resume check immediately after Step 3c decides whether it is safe to proceed.

### Step 1c: Old-Format Vault Check

The template's task system changed in Aug 2026 (project docs as SSOT; Tasks.md and Works in Progress removed). Updating an old-format vault would ship skills that ignore surfaces the vault still relies on. Check:

This check deliberately precedes the archive recovery bundle. The supported upgrade sequence is two-stage: pre-revamp users first run the task-system `/migrate` already installed with v0.8.0, then rerun `/update`; post-revamp users pass this check and proceed directly to the journalled `06 Archive/Claude` → `06 Archive/OpenCairn` migration. Do not replace the installed task migrator before it has carried a pre-revamp vault through that first stage.

```bash
# Primary marks — either file alone is enough
if [ -e "01 Now/Tasks.md" ] || [ -e "01 Now/Works in Progress.md" ]; then echo OLD_FORMAT; else echo FORMAT_OK; fi

# Secondary probe — root project docs carrying **Status:** without bucket: frontmatter
# rg, not grep, deliberately (-L → --files-without-match, -Z → --null)
rg --files-without-match --null '^bucket:' "03 Projects/"*.md 2>/dev/null | xargs -r0 rg -l '^\*\*Status:\*\*' | head -3

# Migration decisions on record — read before judging
cat "07 System/Migration Record.md" 2>/dev/null
```

If the secondary probe returns any file, print `SCHEMA_DRIFT` and treat it as `OLD_FORMAT`.

If `OLD_FORMAT` — and the Migration Record doesn't record those components as `never` — inspect the installed `.claude/commands/migrate.md` before deciding the route:

- If it does not contain `archive-bundle-v3`, abort normally: this is the intact v0.8.0 path, so the user must run that installed task migrator before any current recovery files replace it.
- If it contains `archive-bundle-v3`, the task migrator has already been replaced during a partial update. Under `--dry-run`, report the required task/archive migration and stop without invoking it. Otherwise remember `PRE_REVAMP_HANDOFF` and continue through fetch, signature checks, and Step 3d selected-ref validation. Step 3d repairs an incomplete local bundle if needed, then invokes the current migrator only after proving the requested update target is also v3-compatible.

Normal abort text:
```
✗ This vault uses the pre-2026-08 task format (Tasks.md / Works in Progress present,
  or project docs carry **Status:** without bucket: frontmatter).
  Run /migrate first — it converts the vault component-by-component with your consent,
  then /update proceeds normally. Migration decisions are recorded in
  07 System/Migration Record.md: components recorded `never` (intentional divergence)
  unblock /update; `later` deferrals keep the gate.
```

### Step 2: Determine Template Remote

```bash
# Check all remotes
git remote -v
```

Determine the correct remote name:
1. If any remote URL contains `OpenCairn` → use that remote name (usually `origin` for direct clones, or `template` if added separately)
2. If no remote points to the template → add it:
   ```bash
   git remote add template https://github.com/OpenCairn/OpenCairn.git
   ```
   Then use `template`

Note the remote name — it appears below as `$REMOTE`, and you substitute the literal name into each command you run (see *Shell Variables Do Not Persist*).

### Step 3: Fetch Latest and Detect Branch

```bash
git fetch $REMOTE 2>&1
```

If fetch fails:
- **Network error:** "✗ Couldn't reach GitHub. Check your internet connection."
- **Auth error:** "✗ Repository access denied. The template may have moved — check the template repo URL."
- Abort in all failure cases.

**After fetching**, determine the default branch:
```bash
# Check which branch exists on the remote (fetch must complete first)
git rev-parse --verify $REMOTE/main 2>/dev/null && echo "BRANCH=main" || {
  git rev-parse --verify $REMOTE/master 2>/dev/null && echo "BRANCH=master" || echo "BRANCH_NOT_FOUND"
}
```

If neither `main` nor `master` exists, abort:
```
✗ Couldn't find main or master branch on remote. The template repo may have changed — check the template repo URL.
```

Note the branch name — like `$REMOTE`, substitute it literally below.

### Step 3b: Resolve the comparison ref (`$REF`)

Every diff and checkout from here on targets a single ref, written below as `$REF` and substituted literally into each command you run. This is the **only** thing `--tag` changes — *what* you compare against, never *how* files are applied (Step 6's replacement review is identical in both modes).

**Default — branch-follow:** `$REF` is `<remote>/<branch>` — the two names resolved in Steps 2 and 3, e.g. `origin/main`.

**If `--tag VERSION` was passed** — pin to a specific signed release instead of tracking the branch. Resolve the version the user passed **against the remote**: a bare `git rev-parse --verify` only proves a *local* tag exists, so a stale or locally-created tag named like a release would pass. Run the checks as one block, substituting the literal remote and version:
```bash
VERSION="<the value passed to --tag>"; REMOTE="<the remote resolved in Step 2>"
git ls-remote --exit-code --tags "$REMOTE" "refs/tags/$VERSION" >/dev/null 2>&1 \
  || { echo "✗ Tag $VERSION not found on $REMOTE — check https://github.com/OpenCairn/OpenCairn/releases"; exit 1; }
git fetch -f "$REMOTE" "refs/tags/$VERSION:refs/tags/$VERSION" 2>&1 \
  || { echo "✗ Failed to fetch refs/tags/$VERSION from $REMOTE"; exit 1; }   # -f overwrites any stale local tag
```
`$REF` is then `refs/tags/<VERSION>` — substitute that literal below.

### Step 3c: Verify `$REF` is signed

Verification differs by mode. **Branch-follow warns and continues** — an early adopter on a pre-signing commit shouldn't be locked out. **A `--tag` pin fails closed** — you explicitly asked for a verified release, so an unverifiable one aborts.

#### Pinned mode (`--tag`) — fail closed

Classify on **structured signals** — object type, verify exit code, config state — not on scraped stderr text (git's messages vary by version and locale, and don't reliably contain the config key name). `--force` is **not** consulted here: a requested pin that can't be verified aborts, full stop (matching `CONTRIBUTING.md`'s "unverifiable aborts").

Run this as one block, with the literal ref and version substituted in:

```bash
REF="refs/tags/<VERSION>"; VERSION="<VERSION>"; REMOTE="<the remote resolved in Step 2>"
git verify-tag "$REF" >/dev/null 2>&1; TAG_RC=$?
OBJTYPE=$(git cat-file -t "$REF" 2>/dev/null)
ASF=$(git config --get gpg.ssh.allowedSignersFile)

if [ "$OBJTYPE" != tag ]; then                          # lightweight tag → HARD ABORT (can't carry a signature)
  echo "✗ $VERSION is a lightweight tag (a pre-signing release), not a verifiable signed release."
  echo "  Tag object types are not monotonic, so pick from the tags that actually verify here:"
  git fetch -q -f --tags "$REMOTE"
  for T in $(git tag --sort=-v:refname | head -20); do
    [ "$(git cat-file -t "refs/tags/$T" 2>/dev/null)" = tag ] \
      && git verify-tag "refs/tags/$T" >/dev/null 2>&1 && echo "    $T"
  done
  echo "  (an empty list means signature verification isn't configured here — see CONTRIBUTING.md#commit-signing)"
  exit 1
elif [ "$TAG_RC" -eq 0 ]; then                          # good signature → proceed
  echo "✓ Release tag $VERSION is signed and verified"
elif [ -z "$ASF" ] || [ ! -r "$ASF" ]; then            # verifier not configured → STOP (config gap, not tamper)
  echo "✗ Signature verification isn't configured here (gpg.ssh.allowedSignersFile unset or unreadable),"
  echo "  so $VERSION can't be verified. Set it up once, then re-run:"
  echo "  https://github.com/OpenCairn/OpenCairn/blob/main/CONTRIBUTING.md#commit-signing"; exit 1
else                                                    # tag object, verifier configured, still bad → HARD ABORT
  echo "✗ $VERSION is not a verified signed release (unsigned, or signature invalid/tampered). Aborting."; exit 1
fi
```
Object-type is tested first because a lightweight tag can never carry a signature, so it must abort regardless of verifier config — and `git cat-file -t` is deterministic where stderr text is not. The config gap **stops** rather than continuing (the inversion from branch-follow): you *asked* for a verified pin, so an unverifiable one is a hard stop, and the fix is a one-time setup, not a `--force`.

**Commit-signing check** (the tag proves the maintainer published this release; it does not prove the tagged commit itself meets the commit-signing policy):
```bash
TAG_COMMIT=$(git rev-parse "$REF^{commit}")
git verify-commit "$TAG_COMMIT" >/dev/null 2>&1 \
  && echo "✓ Tagged commit $TAG_COMMIT is also signed" \
  || echo "⚠ Tag is signed but commit $TAG_COMMIT is not individually signed — proceeding on the tag's authority."
```
The tag signature is the release authority, so a missing commit signature **warns but continues**; only the tag verification above aborts.

#### Branch-follow mode (default, `$REF` = `$REMOTE/$BRANCH`) — warn and continue

Before applying any changes, verify the template commit is signed:

```bash
VERIFY_OUTPUT=$(git verify-commit "$REF" 2>&1)
```

**If verification succeeds** (exit code 0), display:
```
✓ Template commit is signed and verified
```
Continue to Step 4.

**If verification fails** (exit code non-zero), distinguish a missing-config gap from a real signature problem via the **config itself**, not the error text (git's stderr doesn't reliably contain the config key name):

```bash
ASF=$(git config --get gpg.ssh.allowedSignersFile)
```

**If `$ASF` is empty or unreadable** (`[ -z "$ASF" ] || [ ! -r "$ASF" ]`) — the user hasn't configured signature verification locally. This is a config gap, not a security problem. Display:
```
ℹ Signature verification is not configured on your machine.
  The template commit may be signed, but your git can't check it.

  To enable verification, see: https://github.com/OpenCairn/OpenCairn/blob/main/CONTRIBUTING.md#commit-signing

  Continuing without signature check.
```
Continue to Step 4 (no user prompt needed — this is informational, not a security warning).

**Otherwise** — the commit is genuinely unsigned or the signature is invalid. Display:
```
⚠ WARNING: Template commit at $REF is NOT signed.

  This could mean:
  - The repository maintainer pushed without signing (ask them to fix it)
  - The repository has been compromised

  Commit: $(git rev-parse --short $REF)
  Author: $(git log -1 --format='%an <%ae>' $REF)
  Date:   $(git log -1 --format='%ci' $REF)

  Do you want to continue anyway? (y/n)
```

If the user chooses **n**, abort. If **y**, continue with a warning banner prepended to all subsequent output:
```
⚠ UNVERIFIED — applying unsigned template commit
```

**Why warn instead of hard-block:** Early adopters pulling older (pre-signing) commits would be locked out. Once all historical commits are superseded by signed ones, this can be tightened to a hard block.

#### Freeze the verified target

After the applicable signature decision, resolve the selected ref once:

```bash
TARGET=$(git rev-parse "$REF^{commit}")
test -n "$TARGET" && git cat-file -e "$TARGET^{commit}"
```

Record the resulting full commit ID. From Step 3d onward, every `$REF` shown below means that **literal immutable commit ID**, not the mutable branch or tag name. Use it for every tree listing, grep, diff, checkout, hash, commit message, and completion receipt. If the named branch advances during the update, this run remains bound to the reviewed commit.

If Step 1b found staged managed paths, classify them now. Require the staged set to contain no path outside the managed trees and require each staged path to be a regular file (never a symlink or other type). Then:

- If both index and worktree bytes/modes for every staged path equal the immutable target, show the staged path list and offer to commit this interrupted accepted replacement. On approval, commit those already-staged paths as one update, then restart the updater from Step 0 so recovery and the vault gate run normally; on refusal, abort without changing the index.
- If staged bytes differ from the immutable target, show `git diff --cached` for the exact paths and identify them as a possible accepted replacement from an earlier target. Only explicit approval may commit those staged bytes as-is. Require the worktree to equal the index first; if approved, commit and restart the updater from Step 0; if it differs or approval is declined, abort without checkout, restore, or unstage.

Because startup rejects every staged path outside the managed set, the approved resume commit cannot sweep in unrelated staged content. Never restore staged work from `HEAD`.

### Step 3d: Recover the Migration Bundle, Then Gate

Fetching and signature verification are read-only and may run against an old vault. The only infrastructure allowed to apply before the gate is this backwards-compatible `archive-bundle-v3` recovery bundle:

```text
.claude/commands/update.md
.claude/commands/migrate.md
.claude/scripts/check-archive-layout.sh
.claude/scripts/archive-namespace-migration.py
.claude/scripts/locked-edit.sh
.claude/scripts/lib-lock.sh
.claude/scripts/lib-session.sh
codex/skills/update/SKILL.md
codex/skills/migrate/SKILL.md
```

This exception repairs a partial first transition: the old per-file updater may have accepted the new updater while skipping one of its paired helpers or Codex adapters. It must not strand `/update` permanently.

Before trusting either the local bundle or an update/downgrade target, require the selected `$REF` to contain all nine exact paths as regular Git blobs with mode `100644` or `100755`, and the `archive-bundle-v3` marker in every one. Run `git ls-tree -r $REF -- <the-nine-literal-paths>` plus `git grep -l 'archive-bundle-v3' $REF -- <the-nine-literal-paths>`; each must identify all nine paths. Reject symlink mode `120000` or any unexpected object/mode. Abort before migration or apply if any check fails. This validation is unconditional, including when the installed bundle is already complete and when `--tag` selects an older release. Increment the bundle revision whenever a future closure change is not backwards-compatible.

Then test the installed bundle:

```bash
for file in \
  .claude/commands/update.md \
  .claude/commands/migrate.md \
  .claude/scripts/check-archive-layout.sh \
  .claude/scripts/archive-namespace-migration.py \
  .claude/scripts/locked-edit.sh \
  .claude/scripts/lib-lock.sh \
  .claude/scripts/lib-session.sh \
  codex/skills/update/SKILL.md \
  codex/skills/migrate/SKILL.md; do
  rg -q 'archive-bundle-v3' "$file" || exit 1
done
test -x .claude/scripts/check-archive-layout.sh
test -x .claude/scripts/archive-namespace-migration.py
```

Treat any failed line as an incomplete or mixed-version bundle. The shared marker mechanically binds the nine files to one compatible recovery protocol; helper presence alone is insufficient. This full write-engine closure is required for both pre-revamp installations (which lack `lib-session.sh`) and post-revamp mixed bundles. If the bundle is incomplete:

1. Show `git diff $REF -- <the-nine-literal-paths>` as one atomic review. If `--dry-run` was passed, report that this recovery bundle is required and stop without writing.
2. Require every target member to be a regular Git blob. Capture each local path's full working-tree preimage identity: `MISSING`, or regular-file type, executable mode, and SHA-256 of the bytes. Reject symlinks and unexpected types. Show the exact nine-file diff and ask once: `Install the nine-file OpenCairn migration recovery bundle? (y/n)`. This review is mandatory even under `--force`; force never authorises overwriting an existing differing recovery file. A refusal aborts without changing any file. Do not offer independent accept/skip choices inside this paired bundle.
3. Immediately before checkout, capture the same nine identities again and require byte-for-byte equality with the reviewed snapshot. A missing file becoming present, a type or mode change, or a hash change is a concurrent edit: abort before writing and restart review. Then apply exactly the nine literal paths together with `git checkout $REF -- <the-nine-literal-paths>`. Do not touch any other file. Assert the executable helpers remain executable, every path contains `archive-bundle-v3`, and all nine working-tree files now match `$REF`.
4. Commit only those nine paths with `git commit --only -m "Install OpenCairn migration recovery bundle ($(git rev-parse --short $REF))" -- <the-nine-literal-paths>`. If the commit fails, report whether the nine files are nevertheless present and matching; never claim the recovery commit landed without checking it.

If recovery was declined or could not be verified, stop with the exact nine paths above. This is the manual recovery surface; do not merely tell the user to rerun the same blocked updater.

Before invoking the shell gate, compare `.claude/scripts/check-archive-layout.sh`, `.claude/scripts/archive-namespace-migration.py`, and `.claude/commands/migrate.md` with the immutable target on every run. If any differs, review the three as one all-or-nothing archive-core unit before the gate: show their combined exact diff, require target regular blobs, reject local symlinks/unexpected types, capture and recheck `MISSING` or regular-file/Git-mode/content-hash identities, require explicit approval even under `--force`, and then check out all three together. Verify the three target matches, then commit only those literal paths as the archive-core recovery unit; if verification or commit fails, leave the reviewed paths visible/staged and stop for the startup resume route. If the unit is declined, stop before the gate; a new helper paired with an old gate or migrator is not a supported partial update.

With the unit identical to the immutable target, probe the installed helper directly with the exact new capability command:

```bash
python3 .claude/scripts/archive-namespace-migration.py gate --status "$VAULT_PATH"
```

Require exactly the three documented `ARCHIVE_LAYOUT`, `ACTIONABLE_LEGACY_FILES`, and `MIGRATION_JOURNAL_PHASE` lines. A missing command, non-zero status, malformed output, symlinked archive-core member, or helper that does not produce this contract is an archive-core compatibility failure—not a vault-layout result. Stop with `archive-core-mismatch`; never enter migration through a mismatched core.

Before the vault gate, recover the live Codex adapters when a Codex install exists. Resolve the live root as `${CODEX_HOME:-$HOME/.codex}`. For each of `update/SKILL.md` and `migrate/SKILL.md`, compare the repository file with the live counterpart and show a unified diff when missing or different. Under `--dry-run`, report the required copies but do not write them. Otherwise run the install-source gate (*Live Installs Come Only From a Commit*), then ask before copying and record the manifest afterwards; `--force` does not bypass this outward-copy review. If the user declines `migrate/SKILL.md`, the gate may still block and must report that exact missing live recovery path rather than telling them to invoke an unavailable `$migrate`.

If Step 1c set `PRE_REVAMP_HANDOFF`, read the verified/recovered `.claude/commands/migrate.md` in full and execute it now. The migrator performs the legacy task-system migration first and, once its live re-check passes, continues directly into the archive namespace migration. When it completes, re-run the archive gate below and resume this update. If the user defers a blocking component or migration verification fails, stop without entering ordinary update apply.

With the complete local bundle present, run:

```bash
"$VAULT_PATH/.claude/scripts/check-archive-layout.sh" --status "$VAULT_PATH"
```

Interpret `ARCHIVE_LAYOUT` from the helper output:

- `new-only` or `empty-clean` → proceed.
- `old-only`, `new-with-legacy-locators`, `empty-with-legacy-locators`, or `pending-verification` → before Step 4, transition directly into the current `.claude/commands/migrate.md` procedure. Under `--dry-run`, report the required migration and stop without writing. Otherwise read the migrator in full, execute it, then rerun this gate. Resume Step 4 only when the gate reports `new-only` or `empty-clean`:

```
→ A required OpenCairn vault migration is pending.
  Continuing through /migrate now; /update will resume after verification.
```

- `split` → abort before Step 4:

```text
✗ Both 06 Archive/Claude and 06 Archive/OpenCairn contain state.
  Run /migrate for explicit split-archive reconciliation; /update will not merge them.
```

- `legacy-symlink-alias`, `legacy-symlink-unsafe`, `new-symlink-unsafe`, `legacy-path-unsafe`, or `new-path-unsafe` → abort before Step 4. `/migrate` must inspect the unexpected path without traversing or replacing it.
- `complete-journal-topology-mismatch` or `complete-ledger-topology-mismatch` → abort with exit-state 25. Completion evidence contradicts the physical archive roots; do not recreate or move either root automatically.
- `archive-core-mismatch` → abort with exit-state 26 and use the exact nine-file helper-first bridge above. Do not run the stale gate again before repairing its paired helper.
- `indeterminate` or any unknown/malformed output → abort. An unreadable migration journal or malformed three-line helper contract is never evidence that the vault is compatible.

Do not infer completion from `07 System/Migration Record.md`; the live helper output is the gate. For an otherwise clean layout, an absent journal is a fresh-install state and a `complete` journal passes; any other journal phase yields `pending-verification`. Recovery modifies only the nine infrastructure files above plus any separately approved live Codex adapter copies, never vault content, so `/update`'s infrastructure-only contract remains intact.

#### Temporary migration-bridge retirement

The Step 1c mixed-state route and Step 3d nine-file recovery closure are temporary compatibility infrastructure. Review them on **2026-11-16**. The date is a maintainer review trigger, never an automatic user-facing expiry: retire the bridge only in a release that explicitly advances OpenCairn's minimum supported update source beyond v0.8.0 and the pre-archive-namespace revisions. That release must retain a documented manual recovery path for older clones. Until those support conditions are met, keep the bridge and its regression tests intact.

### Step 4: Compare Working Tree Against Template

Compare the user's **actual files on disc** (not committed state) against the template:

```bash
# Compare working tree against template (catches uncommitted local changes too)
git diff --stat $REF -- .claude/commands/ .claude/scripts/ .claude/agents/ codex/
```

If no differences:
```
✓ Already up to date. Commands and scripts match the latest template.
```

If the diff is empty and `--dry-run` is set, stop here, even with `--force`. Do not check the live marker, enter Step 6b, copy live files or write the install manifest.

If the live Codex install marker exists (`[ -f "${CODEX_HOME:-$HOME/.codex}/skills/_shared-rules.md" ]`), do **not** stop: skip repository apply/commit and continue to Step 6b with every file committed at `HEAD` under `codex/skills/` as the live-sync candidate set. This is the bootstrap and drift-recovery path for a Codex user whose checkout is current but the live skills are stale. Otherwise stop here.

### Step 5: Preview Changes

Categorise what changed by comparing the working tree against the template:

```bash
# Files that differ between working tree and template
git diff $REF --name-only -- .claude/commands/ .claude/scripts/ .claude/agents/ codex/
```

Detect files that exist locally but NOT in the template (may be deprecated or user-created), and files in the template but not locally (new commands/scripts). Run this as one block — `comm` needs `LC_ALL=C sort` on both sides, or it aborts with "not in sorted order" under a UTF-8 locale, and both inventories must cover the **whole tree** (subdirectories and any extension), not a top-level glob:
```bash
# Local command/script files: tracked + untracked-but-not-ignored, across both trees
LOCAL_FILES=$( { git ls-files -- .claude/commands/ .claude/scripts/ .claude/agents/ codex/;
                 git ls-files --others --exclude-standard -- .claude/commands/ .claude/scripts/ .claude/agents/ codex/; } \
               | LC_ALL=C sort -u)

# Template command/script files
TEMPLATE_FILES=$(git ls-tree -r --name-only $REF -- .claude/commands/ .claude/scripts/ .claude/agents/ codex/ | LC_ALL=C sort)

# Files in local but not in template
REMOVED_CANDIDATES=$(comm -23 <(echo "$LOCAL_FILES") <(echo "$TEMPLATE_FILES"))

# Files in template but not local
NEW_FILES=$(comm -13 <(echo "$LOCAL_FILES") <(echo "$TEMPLATE_FILES"))
```

Display a clear summary:
```
Template update available:

  Updated:  park.md, pickup.md, morning.md (+3 more)
  New:      update.md, weekly.md

  Total: N files changed
```

**If removed candidates were detected**, display them separately with a warning:
```
  ⚠ These local files don't exist in the template:
    .claude/commands/daily-review.md
    .claude/commands/my-custom-thing.md

  These may be deprecated template files OR your own custom commands.
  They will NOT be auto-deleted. Review and remove manually if unwanted.
```

If `--dry-run`: Stop here and display:
```
Dry run complete. Run /update to apply these changes.
```

### Step 6: Per-File Review and Apply

For each changed file, show a short diff and let the user decide. This prevents template updates from overwriting local improvements.

Build an **accepted-files list** without writing anything. The review phase and apply phase are separate: a crash during review leaves the tree untouched, and a resumed run restarts from the candidate inventory instead of guessing which immediate checkouts landed.

`--force` may auto-accept files that are absent locally (pure additions). It does not bypass review for an existing path whose bytes, type, or executable mode differ, and it never performs a directory-root checkout.

Iterate over each changed existing file:

First remove the archive-core unit from the per-file candidate list. If any of `.claude/scripts/check-archive-layout.sh`, `.claude/scripts/archive-namespace-migration.py`, or `.claude/commands/migrate.md` differs, show one combined exact replacement diff and accept or skip all three as a unit. An absent member may be added automatically only when the other existing members are already identical; otherwise explicit unit approval is required, including under `--force`.

**Shared-rule dependency unit:** when the selected ref contains `_shared-rules-planning.md`, treat `_shared-rules.md` and its planning, reviewer and content siblings as one accepted-or-skipped set in each harness tree. Require every member at the selected ref. Review existing differences together; `--force` does not bypass that review. Copy accepted supplements before core. Before applying a dependent command/skill, verify that every shared-rule file it references will exist in the resulting installation; if its required set was skipped and is absent, hold that consumer and report the dependency. Preserve unrelated accepted files. Older refs without the split retain the ordinary per-file path.

**Close-out dependency:** if an accepted Park or Goodnight references `_closeout.md`, include the same target revision’s support file in that harness’s accepted set and install it before the consumer (both repository and Step 6b live copies). Codex consumers also require `park/scripts/park-review.py` and its existing shared helper dependencies. If a required file is absent or its conflicting update is declined, hold the dependent consumer; an installed `_shared-rules.md` marker does not satisfy this dependency.

Get the list of files that differ, **intersected with what the template actually contains** — a bare `git diff --name-only` also lists committed local-only files, which then hit an impossible `git checkout` (no such path in the template):
```bash
comm -12 \
  <(git diff $REF --name-only -- .claude/commands/ .claude/scripts/ .claude/agents/ codex/ | LC_ALL=C sort) \
  <(git ls-tree -r --name-only $REF -- .claude/commands/ .claude/scripts/ .claude/agents/ codex/ | LC_ALL=C sort)
```
(`LC_ALL=C` on both sides is required — `comm` aborts with "not in sorted order" against a UTF-8 collation.)

For each file in this list:

1. **Show a compact diff** (the template version vs local version):
   ```bash
   git diff $REF -- <file>
   ```

2. **Show a one-line summary** describing the change direction and size, e.g.:
   ```
   audit.md — template adds 2 lines (local 103 → template 105)
   ```

3. **Ask the user:** "Accept template version? (y/n/d)"
   - **y** — accept: checkout the template version of this file
   - **n** — skip: keep the local version unchanged
   - **d** — show full diff again (re-display, then re-ask)

4. **If accepted**, add the literal path to the accepted-files list; do not check it out yet.

5. **If skipped**, note it for the summary. Move to the next file.

**New files** (absent locally at review time) may be accepted automatically, including under `--force`; add them to the accepted-files list without writing.

For every accepted path, first require the immutable target entry to be a regular Git blob with mode `100644` or `100755`. Record the reviewed local preimage identity: `MISSING`, or regular-file type, Git executable mode, and content SHA-256. Reject a symlink or any unexpected local type; never hash its target and continue. Immediately before apply, recalculate every identity. If any differs, abort before checkout and restart the affected review. Only after the entire accepted set passes this compare-and-swap check, apply each literal file from the immutable `$REF` commit. Never use directory roots:

```bash
git checkout $REF -- <accepted-file-1> <accepted-file-2> ...
```

After a crash or interrupted run, recompute the target diff and restart review. Files already equal to `$REF` naturally drop out; never restore them to a historical `HEAD` merely to recreate a previous staging state.

**After all files are processed**, commit everything that was accepted:
```bash
# Restore executable mode only for accepted template scripts whose target Git mode is executable.
# Name each literal accepted script; never chmod a glob, skipped file, or local-only script.
chmod +x <accepted-executable-script-1> <accepted-executable-script-2> ... 2>/dev/null

# Commit with template version hash for traceability.
# Name every accepted file explicitly — NOT the directory roots. `--only` scopes
# against the index, not against what this run touched, so a directory-root commit
# would sweep in files the user skipped and a concurrent session's in-flight edits.
# See `_shared-rules.md` §21.
git commit --only -m "Update OpenCairn commands from template ($(git rev-parse --short $REF))" \
  -- <accepted-file-1> <accepted-file-2> ...
```

**Assert only the files you accepted left the index** — not that the tree, or even the two directories, are globally clean. Under concurrent sessions other files being dirty is expected and is not your business:
```bash
git status --short -- <accepted-file-1> <accepted-file-2> ...   # expect empty
```

If nothing was accepted (user skipped everything), don't commit. Display:
```
No updates applied — all files skipped.
```

If the commit fails (nothing to commit), that's fine — files are already updated in the working tree.

### Step 6b: Offer Accepted Codex Files to the Live Codex Install

The repo's `codex/` tree is a distribution copy — Codex CLI reads `${CODEX_HOME:-$HOME/.codex}/skills/`, not the repo — so an in-repo update alone leaves the live install stale. Run this step when the live marker exists and either candidate condition holds:

1. This run accepted or auto-applied at least one `codex/skills/` file in Step 6. Candidate set = those accepted/new skill files.
2. Step 4 found the repository already current and continued for live drift recovery. Candidate set = every file committed at `HEAD` under `codex/skills/` (`git ls-tree -r --name-only HEAD -- codex/skills/`), never a filesystem listing.

Run the install-source gate (*Live Installs Come Only From a Commit*) before the first copy; exit 27 ends Step 6b with the repository results still reported. After the copies, run the manifest block over every candidate whose live copy now matches.

The marker is `[ -f "${CODEX_HOME:-$HOME/.codex}/skills/_shared-rules.md" ]`; its absence means the user has not installed the Codex rendering, so skip silently.

Apply Step 6's shared-rule dependency unit to this live copy too: include the complete support set when any accepted consumer needs a missing supplement, review its differing files together, copy supplements before core/consumers, and hold consumers whose required set is declined. The installed core marker alone does not establish that supplements are present.

For each candidate `codex/skills/` file, compare the live counterpart at `${CODEX_HOME:-$HOME/.codex}/skills/<same relative path>`:

```bash
diff -q "codex/skills/<file>" "${CODEX_HOME:-$HOME/.codex}/skills/<file>" 2>/dev/null
```

- **Identical** → nothing to do.
- **Missing or differing** → reject a symlink or unexpected live-file type; show `diff -u "${CODEX_HOME:-$HOME/.codex}/skills/<file>" "codex/skills/<file>"` (a difference may be the user's own customisation, not just staleness) and ask before copying to the resolved Codex root. Record `MISSING`, or regular-file mode plus content SHA-256, before review. Immediately before an accepted copy, recalculate that identity and abort if missing/present, type, mode, or hash changed. `--force` never bypasses this check. On a clean recheck: `mkdir -p` the parent, then copy. On skip: note it for the summary.

**`codex/AGENTS.md` is never auto-copied.** The install instructions *append* it to any existing `~/.codex/AGENTS.md`, so the live file may legitimately carry the user's own content on top. If the repo copy changed this run and differs from the live file, display instead:

```
ℹ codex/AGENTS.md changed in this update. Your ~/.codex/AGENTS.md may contain your
  own additions, so it was not touched. Review and merge manually:
    diff ~/.codex/AGENTS.md codex/AGENTS.md
```

These copies live **outside the git tree** — there is no VCS to recover an overwrite from. That is why every differing file shows its diff before copying, and why `--force` does **not** extend here: the outward copy always reviews per file.

### Step 7: Post-Update Checks

<!-- The VAULT_PATH and macOS-bash blocks below are duplicated in setup.md Phase 1/2 — edit both copies together. -->

**Check VAULT_PATH:**
```bash
if [[ -z "${VAULT_PATH:-}" ]]; then
  echo "VAULT_PATH_MISSING"
else
  echo "VAULT_PATH=$VAULT_PATH"
fi
```

**Detect OS for appropriate instructions:**
```bash
uname -s
```

If VAULT_PATH is not set, display OS-appropriate instructions:

**Linux (uname returns "Linux"):**
```
⚠ VAULT_PATH is not set in your shell profile.

Updated commands require VAULT_PATH to know where your vault is.
Add this line to your ~/.bashrc:

  export VAULT_PATH="$HOME/Files"

Replace "$HOME/Files" with your actual vault path if different.
Then restart your terminal or run: source ~/.bashrc
```

**macOS (uname returns "Darwin"):**
```
⚠ VAULT_PATH is not set in your shell profile.

Updated commands require VAULT_PATH to know where your vault is.
Add this line to your ~/.zshrc:

  export VAULT_PATH="$HOME/Files"

Replace "$HOME/Files" with your actual vault path if different.
Then restart your terminal or run: source ~/.zshrc
```

**Windows (uname returns MINGW*, MSYS*, or CYGWIN*, or $OS is "Windows_NT"):**
```
⚠ VAULT_PATH is not set.

Updated commands require VAULT_PATH to know where your vault is.
Run this in PowerShell (one-time):

  [Environment]::SetEnvironmentVariable("VAULT_PATH", "C:\Users\YourName\Files", "User")

Replace the path with your actual vault location.
Then restart your terminal.
```

**Check bash version (macOS only):**

On macOS, check whether bash meets the minimum version required by OpenCairn scripts:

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

If `BASH_UPGRADE_NEEDED`, display:
```
⚠ Bash 4.2+ is required for some OpenCairn scripts (e.g. /pickup).
  Your current bash: [version]

  Install a newer bash via Homebrew:

    brew install bash

  After installing, Claude Code will use the Homebrew bash automatically
  (it resolves via $PATH). No shebang or shell profile changes needed.
```

### Step 8: Display Completion

```bash
# Get hash for display
git rev-parse --short $REF
```

```
✓ OpenCairn commands updated (template <hash>)

  Accepted: N files (park.md, pickup.md, morning.md)
  Skipped:  M files (audit.md)
  New:      K files (weekly.md)
  Codex:    J files copied to the resolved live skills root (omit this line if Step 6b didn't run)
  Your CLAUDE.md and vault content were not touched.

  📋 Release notes: https://github.com/OpenCairn/OpenCairn/releases
     Some updates change file paths or vault structure.
     Check the latest release notes for any manual migration steps.

  Restart the current harness before running another OpenCairn workflow.
  Files already loaded in this session do not change retroactively.
```

## Error Recovery

Do not restore files automatically from a historical `HEAD`: that can erase local edits made after the review snapshot. Before apply, a failure leaves the tree untouched. After apply, inspect the accepted literal paths against the immutable target and current index, report exactly which files match the target and whether the scoped commit exists, then resume by rerunning the updater. Already-matching files fall out of the next diff; skipped and concurrently edited files remain untouched. Any deliberate rollback is a separate, reviewed user decision with an exact diff.

## Guidelines

- **Safe by design:** Only `.claude/commands/`, `.claude/scripts/`, `.claude/agents/`, and `codex/` are ever modified in the repo. All other files are outside the checkout path. Writes to the resolved Codex home (Step 6b) happen only for an existing install, per file, after showing the diff — and never touch its `AGENTS.md`.
- **Per-file review:** Each changed existing file is shown with its diff before applying. Users can skip files they've customised locally. `--force` auto-accepts only true additions; it never bypasses review or the preimage compare-and-swap guard for an overwrite.
- **Custom commands are preserved:** Only files that exist in the template are updated. User-created custom commands are never modified or deleted.
- **Removed template files are flagged, not deleted:** If the template removes a command, `/update` warns you but won't auto-delete — because it can't distinguish "template file that was removed" from "your custom command that was never in the template." Review the warning and delete manually if appropriate.
- **Scripts are cross-platform:** All template scripts use portable locking (flock on Linux, mkdir-based on macOS/Windows) and portable date handling. Updates won't break OS-specific functionality.
- **Version-tracked:** Each update commit includes the template hash (e.g., `a3f8c2d`) for debugging and rollback.
- **Safe to re-run:** Running `/update` twice in a row never double-applies anything. It only shows "Already up to date" if nothing still differs — a second run re-offers any files you skipped, plus any local-only commands or scripts, because neither leaves a record that would suppress them.
- **Offline-safe:** Fails cleanly if GitHub is unreachable. No partial updates.
- **No force push:** This never pushes anything. It only fetches and applies locally.
- **Pinned releases (`--tag VERSION`):** pin to a specific signed release instead of tracking the branch, and verify its tag signature before applying. Unlike branch-follow (which warns and continues), pinned mode **fails closed** — an unsigned, lightweight, or unverifiable tag aborts. Replacement review and apply are otherwise identical; `--tag` only changes what you diff against.

## Skill Monitor

As you execute this skill, follow `_skill-monitor.md` (same commands directory as this file): watch for gaps, and log observations at the end per that file.
