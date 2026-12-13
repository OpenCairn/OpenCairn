#!/usr/bin/env python3
"""Read-only active cap and hub review checks for weekly hygiene."""
import argparse
from datetime import date
import os
from pathlib import Path
import re
import sys


def policy(text, label, default, short):
    prefix = "**" + label + ":"
    rows = [s.strip()[len(prefix):] for s in text.splitlines() if s.strip().startswith(prefix)]
    if len(rows) > 1:
        raise ValueError(f"resolve duplicate {label} lines in Vault Organisation Principles.md")
    match = re.match(r"\s*(\d+)\b", rows[0]) if rows else None
    if match:
        return int(match[1])
    print(f"{short} line unreadable — using default {default}", file=sys.stderr)
    return default


def stamp(path):
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise ValueError("close the opening frontmatter with ---") from None
    keys = [s for s in lines[1:end] if re.match(r"^last_reviewed\s*:", s)]
    if not keys:
        return None
    if len(keys) != 1:
        raise ValueError("remove duplicate last_reviewed keys")
    match = re.fullmatch(r"""[ \t]*(["']?)(\d{4}-\d\d-\d\d)\1[ \t]*(?:#.*)?""",
                         keys[0].split(":", 1)[1])
    if match:
        try:
            return date.fromisoformat(match[2])
        except ValueError:
            pass
    raise ValueError("use a valid YYYY-MM-DD for last_reviewed")


def markdown(folder):
    return sorted(p for p in folder.iterdir()
                  if p.suffix == ".md" and not p.name.startswith(".") and p.is_file())


def run(root, today, report):
    text = (root/"07 System/Vault Organisation Principles.md").read_text(encoding="utf-8")
    cap = policy(text, "Active project cap", 5, "cap")
    window = policy(text, "Hub review window", 14, "window")
    files = markdown(root/"03 Projects")
    history = root/"06 Archive/OpenCairn/Hygiene Reports"
    try:
        reports = markdown(history)
    except FileNotFoundError:
        # A first run has no reports yet; a dangling link is a read failure.
        if history.is_symlink():
            raise
        reports = []
    seen = set()
    for path in reports:
        if re.fullmatch(r"\d{4}-W\d{2}", path.stem) and path.stem > today.strftime("%G-W%V"):
            continue
        for row in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*(?:[>*|-]\s+)*(.*?): never reviewed(?:$| — FLAG| \(already reported\))", row)
            if m:
                seen.add(m[1])
    flagged = len(files) > cap
    errors = 0
    if report:
        print(f"Root docs: {len(files)}, active project cap: {cap}, hub review window: {window} days")
    if flagged:
        print(f"{len(files)} active projects exceed cap {cap}. Review which to move to Cold/.",
              file=sys.stderr)
    for path in files:
        try:
            reviewed = stamp(path)
            if reviewed is None:
                due = path.stem not in seen
                message = "never reviewed" + (" — FLAG" if due else " (already reported) — not re-flagged")
            else:
                age = (today - reviewed).days
                if age < 0:
                    raise ValueError("correct future last_reviewed using the actual review date")
                due = age > window
                message = f"last_reviewed {reviewed}, {age} days ago — " + ("FLAG" if due else "ok")
            if report:
                print(f"{path.stem}: {message}")
            if due:
                flagged = True
                print(f"{path.stem} — {message}. Re-read the hub before recording a review.",
                      file=sys.stderr)
        except (ValueError, OSError) as error:
            errors += 1
            print(f"{path.stem} review-age CHECK FAILED — {error}", file=sys.stderr)
    if report:
        print(f"Hub review age: {len(files)} docs checked; {errors} check failures")
    return 2 if errors else int(flagged)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vault", type=Path, nargs="?", default=os.environ.get("VAULT_PATH") or None,
                        help="vault root (default: $VAULT_PATH)")
    parser.add_argument("--today", type=date.fromisoformat, default=date.today())
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.vault is None:
        parser.error("pass the vault path or set VAULT_PATH")
    try:
        sys.exit(run(args.vault, args.today, args.report))
    except (OSError, ValueError) as error:
        parser.error(f"CHECK FAILED — check vault, policy and report paths ({error})")
