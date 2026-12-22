# Global instructions — OpenCairn on Codex

## Vault location

The Obsidian vault is at `$VAULT_PATH` (normally `$HOME/Files`). Before vault work, confirm it resolves:

```bash
"$VAULT_PATH/.claude/scripts/resolve-vault.sh"
```

If that errors, stop and report — do not guess a path.

## Artifact prerequisites

Before an artifact authoring operation, read the selected skill’s actual runtime requirements. Diagnose missing plumbing with `$VAULT_PATH/.claude/scripts/artifact-runtime-preflight.py` and its companion guide: select only the required profile and honour permitted fallbacks. Inspect authoring and binary-ingress results separately. Marker presence and a successful import do not certify marker invocation, artifact QA or whole-skill support.

## Vault writes take the lock

This vault runs concurrent agent sessions. Use the canonical locked writers for all changes under `$VAULT_PATH`. Follow §5 of `_shared-rules.md` in the installed skills directory for creation, binary or directory ingress and dedicated session writers. Stop on a missing required writer. For existing text use the wrapper. Never bypass the lock with direct file writes, `sed -i`, `tee`, `apply_patch` or editor tools.

```bash
"$VAULT_PATH/.claude/scripts/locked-edit.sh" <file> --append        # append to an existing file
"$VAULT_PATH/.claude/scripts/locked-edit.sh" <file> --replace      # stdin: OLD text, separator line, NEW text; OLD must match exactly once
"$VAULT_PATH/.claude/scripts/locked-edit.sh" <file> --replace-all  # same stdin shape; replaces every occurrence
```

The separator line for the `--replace` modes is exactly:

```
========OPENCAIRN-LOCKED-EDIT-SEP========
```

Matching is literal, never regex. Exit codes: 0 ok · 1 usage/lock error · 2 OLD not found · 3 OLD ambiguous. On 2 or 3, re-read the file and retry with a unique OLD — never fall back to a direct write.

Reads need no lock.
