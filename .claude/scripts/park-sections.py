#!/usr/bin/env python3
"""Check just the assigned /park session, without rewriting any log."""
import argparse
from collections import defaultdict
from pathlib import Path
import re
import sys

STEPS = "Next Steps / Open Loops"
DELETED = "Files Deleted"
TITLES = ("Summary", "Key Insights / Decisions", STEPS, "Files Created",
          "Files Updated", DELETED, "Pickup Context")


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


def grouped(row):
    # Inspect the path field, never examples in the description.
    if row.startswith("`"):
        path, end, tail = row[1:].partition("`")
        if not end or re.match(r"\s*(?:,|\+|and\b|`)", tail):
            return True
    else:
        path = re.split(r"\s+[-–—]\s+", row, maxsplit=1)[0]
    return (not path.strip() or bool(re.search(
        r"[{}*]|\[[0-9a-zA-Z]-[0-9a-zA-Z]\]|"
        r"\.[a-zA-Z][\w-]*,\s*(?!\d{4}\b)[^ ,()]+\.[\w-]+|,\s*[~/`]|(?:^|/)[^/\s,]+,\s*[^/\s,]+,\s*[^/\s,]+$", path)))


def lint(text, number):
    selected = False
    count = 0
    sections = defaultdict(list)
    current = None
    for n, line in prose(text.splitlines()):
        if m := re.match(r"^## Session (\d+)(?:\s|$)", line):
            selected = int(m[1]) == number
            count += selected
            current = None
        elif selected and line.startswith("### "):
            current = line[4:]
            sections[current].append([])
        elif selected and current and line.strip():
            sections[current][-1].append((n, line.strip()))
    if count != 1:
        yield f"select one unique ## Session {number} heading (found {count})"
        return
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
                if not line.startswith("- ") or grouped(line[2:].strip()):
                    yield (f"L{n} list one concrete path per bullet in {title}. "
                           "Expand globs, braces and groups, or use bare None alone.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("number", type=int)
    args = parser.parse_args()
    try:
        problems = list(lint(args.log.read_text(encoding="utf-8"), args.number))
    except (OSError, UnicodeError) as error:
        parser.error(f"check log path and UTF-8 encoding ({error})")
    for problem in problems:
        print(f"{args.log} Session {args.number} — {problem}", file=sys.stderr)
    sys.exit(int(bool(problems)))
