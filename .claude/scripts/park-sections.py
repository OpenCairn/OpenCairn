#!/usr/bin/env python3
"""Check one Park session or look up a path in the day's Files rows."""
import argparse
from collections import defaultdict
from itertools import chain
from pathlib import Path
import re
import sys

STEPS = "Next Steps / Open Loops"
DELETED = "Files Deleted"
FILES = ("Files Created", "Files Updated", DELETED)
TITLES = ("Summary", "Key Insights / Decisions", STEPS, *FILES, "Pickup Context")


def prose(lines):
    fence = None
    for n, s in enumerate(lines, 1):
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{%d,}" % len(fence) + r"\s*", s):
                fence = None
        elif m := re.match(r" {0,3}(`{3,}|~{3,})", s):
            fence = m[1]
        else:
            yield n, s.rstrip()


def file_path(row, *, local=False):
    # Inspect the path field, never examples in the description.
    if row.startswith("`"):
        path, end, tail = row[1:].partition("`")
        if not end or re.match(r"\s*(?:,|\+|and\b|`)", tail):
            return None
        if local and not re.fullmatch(r"(?:\s+\(deleted\))?(?:\s+[-–—]\s+.*)?", tail, re.I):
            return None
    else:
        path = re.split(r"\s+[-–—]\s+", row, maxsplit=1)[0]
        if local:
            if path == "None" or path.lower().endswith(" (remote)"):
                return None
            path = re.sub(r"\s+\(deleted\)$", "", path, flags=re.I)
    if not path.strip() or re.search(
        r"[{}*]|\[[0-9a-zA-Z]-[0-9a-zA-Z]\]|"
        r"\.[a-zA-Z][\w-]*,\s*(?!\d{4}\b)[^ ,()]+\.[\w-]+|,\s*[~/`]|(?:^|/)[^/\s,]+,\s*[^/\s,]+,\s*[^/\s,]+$", path):
        return None
    return path


def sessions(text):
    number = None
    current = None
    for n, line in prose(text.splitlines()):
        if line.startswith(("# ", "## ")):
            if number is not None:
                yield number, sections
            m = re.match(r"^## Session (\d+)(?:\s|$)", line)
            number = int(m[1]) if m else None
            sections = defaultdict(list)
            current = None
        elif number is not None and line.startswith("### "):
            current = line[4:]
            sections[current].append([])
        elif current and line.strip():
            sections[current][-1].append((n, line.strip()))
    if number is not None:
        yield number, sections


def lint(text, number):
    selected = [sections for num, sections in sessions(text) if num == number]
    count = len(selected)
    if count != 1:
        yield f"select one unique ## Session {number} heading (found {count})"
        return
    sections = selected[0]
    for title in TITLES:
        blocks = sections[title]
        if not blocks and title == DELETED:
            continue
        if len(blocks) != 1 or not blocks[0]:
            yield f"provide exactly one non-empty ### {title} section"
            continue
        rows = blocks[0]
        for n, line in rows:
            if title == STEPS:
                if re.match(r"^(?:[-+*] |\d+[.)]\s+)?\s*\[[ xX]\](?:\s|$)", line):
                    yield f"L{n} replace the checkbox with a plain bullet in {title}"
            elif title.startswith("Files "):
                if line == "None" and len(rows) == 1:
                    continue
                if not line.startswith("- ") or not file_path(line[2:].strip()):
                    yield (f"L{n} list one concrete path per bullet in {title}. "
                           "Expand globs, braces and groups, or use bare None alone.")


def local_path(vault, path):
    # Compare names lexically. A deleted file need not exist, and following
    # symlinks could conflate a link edit with an edit to its target.
    if path.startswith("~/"):
        return Path.home() / path[2:]
    return vault / path


def lookup(text, vault, candidate, exclude):
    target = local_path(vault, candidate)
    for number, sections in sessions(text):
        if number == exclude:
            continue
        for title, blocks in sections.items():
            if title not in FILES:
                continue
            for n, line in chain.from_iterable(blocks):
                if not line.startswith("- "):
                    continue
                path = file_path(line[2:].strip(), local=True)
                if path and local_path(vault, path) == target:
                    yield f"Session {number}\t{title}\tL{n}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("number", type=int, nargs="?")
    mode.add_argument("--lookup", nargs=2, metavar=("VAULT", "PATH"),
                      help="list matching Files rows (exit 0), or exit 1 on a miss")
    parser.add_argument("--exclude", type=int, metavar="N", help="skip session N during lookup")
    args = parser.parse_args()
    if args.exclude is not None and not args.lookup:
        parser.error("--exclude requires --lookup")
    try:
        text = args.log.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        parser.error(f"check log path and UTF-8 encoding ({error})")
    if args.lookup:
        vault, candidate = args.lookup
        matches = list(lookup(text, Path(vault).absolute(), candidate, args.exclude))
        for match in matches:
            print(match)
        sys.exit(int(not matches))
    problems = list(lint(text, args.number))
    for problem in problems:
        print(f"{args.log} Session {args.number} — {problem}", file=sys.stderr)
    sys.exit(int(bool(problems)))
