#!/usr/bin/env python3
"""Read-only lint for one or more Claude project memory directories."""
import argparse
from collections import Counter
from pathlib import Path
import re
import sys
from urllib.parse import unquote

# Flat local Markdown topics. Include spaces and balanced parentheses in filenames.
LINK = re.compile(r"(?<!!)\[([^\n]*?)\]\((<?(?:[^()\n]|\([^()\n]*\))+?>?)\)")


def entries(text):
    fence = None
    for n, line in enumerate(text.splitlines(), 1):
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{%d,}" % len(fence) + r"\s*", line):
                fence = None
        elif m := re.match(r" {0,3}(`{3,}|~{3,})", line):
            fence = m[1]
        else:
            for match in LINK.finditer(line):
                target = unquote(match[2].strip("<>").split("#", 1)[0])
                if not target.endswith(".md") or "://" in target:
                    continue
                hook = re.match(r"^\s+—\s+(.*)", line[match.end():])
                # The link scan may start at an earlier checkbox or tag.
                title = re.sub(r"^(?:[^\[\]]*\]\s*\[)+", "", match[1])
                yield n, target.removeprefix("./"), len(hook[1].strip()) if hook else 0, len(title.strip())


def check(folder, limit, before):
    data = (folder / "MEMORY.md").read_bytes()
    text = data.decode("utf-8")
    lines = len(text.splitlines())
    topics = {p.name for p in folder.iterdir()
              if p.name != "MEMORY.md" and p.suffix == ".md" and p.is_file()}
    issues = []
    over_budget = lines >= 150 or len(data) >= limit
    if over_budget:
        issues.append(f"compact the index ({lines} lines, {len(data)} bytes). "
                      f"Aim below 150 lines and {limit} bytes. Preserve live links.")
    links = Counter()
    ranked = []
    long_hook = False
    for n, target, length, title in entries(text):
        ranked.append((length + title, n))
        links[target] += 1
        if target not in topics:
            issues.append(f"L{n} DANGLING {target} — correct the local link or drop the stale entry.")
        if length > 120:
            long_hook = True
            issues.append(f"L{n} shorten the {length}-character hook to 120 or fewer.")
    if over_budget and ranked and not long_hook:
        ranked.sort(key=lambda item: -item[0])
        issues[0] += " Largest title + hook characters: " + ", ".join(
            f"L{line}={size}" for size, line in ranked[:5])
    for name in sorted(topics - links.keys()):
        issues.append(f"ORPHAN {name} — index the topic if still live, otherwise review for removal.")
    if before:
        previous = Counter(name for _, name, _, _ in entries(before.read_text(encoding="utf-8")))
        if previous != links:
            issues.append("compaction changed link targets or multiplicity. Restore the original entries.")
    return issues, f"{lines} lines, {len(data)} bytes, {links.total()} links, {len(topics)} topics"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--max-bytes", type=int, default=17000)
    parser.add_argument("--before", type=Path, help="pre-compaction copy outside the memory directory")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.max_bytes <= 0 or (args.before and len(args.folders) != 1):
        parser.error("use a positive byte threshold and one directory with --before")
    status = 0
    for folder in args.folders:
        try:
            issues, counts = check(folder, args.max_bytes, args.before)
            for item in issues:
                print(f"{folder}/MEMORY.md — {item}", file=sys.stderr)
            if issues:
                status = max(status, 1)
            if args.report:
                print(f"{folder} — {counts}, {len(issues)} findings")
        except (OSError, UnicodeError) as error:
            print(f"Check the memory directory and UTF-8 index ({error})", file=sys.stderr)
            status = 2
    sys.exit(status)
