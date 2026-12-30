#!/usr/bin/env python3
"""Mask likely secrets in search hits before they are saved or shown.

Usage: rg --null -n ... | park-mask-hits.py
       grep -n ... FILE | park-mask-hits.py --file FILE
       printf '%s' "$NEEDLE" | park-mask-hits.py --needle

Reads `path<NUL>line:text`, `path:line:text` or `path:text` records (`line:text`
with --file) and writes them back with
the same paths, line numbers, record count and CR bytes. Only text that looks like
a secret changes, to MARK. MARK carries no length or digest, because either helps
guess a short password. The same input always gives the same output, so two
searches still compare; a change inside a masked part does not show.

--needle prints nothing and exits 1 when the search text is itself a likely secret.

A Markdown table row is checked against its header, read from the named file under
the current folder. No file is ever changed.

This is a pattern check. It misses a secret with no label and no known shape, such
as ordinary words used as a password in a sentence, or one whose label sits on an
earlier line. It also masks some harmless text.
"""
from functools import lru_cache
import re
import sys

MARK = "[possible secret masked]"

# Files that exist to hold secrets: every hit's text is masked.
SECRET_FILE = re.compile(
    r"(?:^|/)(?:\.env(?:\.[^/]*)?|\.netrc|\.pgpass|\.npmrc|id_(?:rsa|dsa|ecdsa|ed25519)"
    r"|credentials(?:\.(?:json|ya?ml|ini|txt))?|[^/]*\.(?:pem|key|ppk|p8|kdbx|env)"
    r"|secrets?(?:\.[a-z0-9]+)?|(?:[^/]*[^a-z/])?(?:passwords?|passphrases?|seed[ _-]?phrases?"
    r"|(?:recovery|backup|2fa)[ _-]?(?:codes?|keys?))(?:\.[a-z0-9]+)?"
    r"|[^/]*(?:recovery|backup|2fa)[ _-]?codes?[^/]*\.(?:txt|csv|json))$", re.I)

SHAPES = [re.compile(p) for p in (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*",
    r"(?i:\b1PRK)[A-Za-z0-9-]{6,}",                                   # 1Password recovery code
    r"\bA3-[A-Z0-9]{6}-[A-Z0-9-]{10,}",                            # 1Password Secret Key
    r"\b(?:sk|pk|rk)[-_](?:[A-Za-z0-9]+[-_])*[A-Za-z0-9]{16,}[A-Za-z0-9_-]*",
    r"\b(?:gh[pousr]_|github_pat_|glpat-|xox[abeoprs]-|xai-|hf_|AIza|ya29\.|op[sv]_)[A-Za-z0-9_.-]{16,}",
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*",  # JWT
    r"\bAGE-SECRET-KEY-1[A-Z0-9]{20,}",
    r"(?<=://)[^\s/:@|]{0,200}:[^\s/@|]{1,200}(?=@)",                # user:password@host
    r"(?i)\bauthorization[\"'`]{0,2}\s{0,4}[:=]\s{0,4}[\"'`]?\S{1,20} [^\s\"'`]{4,}",
    r"\b[Bb]earer (?=[^\s]*[0-9])[A-Za-z0-9._~+/=-]{12,}",
)]
# Dash-grouped codes with letters and digits, for example AB12-CD34-EF56-GH78. UUIDs and Syncthing
# device IDs (eight groups of seven) are not secrets.
# In lower case most groups must mix letters and digits, so page addresses pass.
GROUPED = re.compile(r"(?<![A-Za-z0-9-])(?:[A-Z0-9]{4,8}(?:-[A-Z0-9]{4,8}){3,}|[a-z0-9]{4,8}(?:-[a-z0-9]{4,8}){3,})(?![A-Za-z0-9-])")
PUBLIC_ID = re.compile(r"[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}|[A-Z2-7]{7}(?:-[A-Z2-7]{7}){7}", re.I)
# A long mixed token standing alone on its line, bulleted or quoted. Hex digests are not matched.
ALONE = re.compile(r"(?P<lead>\s*(?:[-*>]\s+)*[`\"']?)(?P<token>[A-Za-z0-9+/_=-]{24,})(?P<tail>[`\"']?\s*)")

LABEL = (r"(?<![A-Za-z])(?:pass(?:word|wd|phrase|code)|pin(?:[ _-]?(?:code|number))?(?![a-z])(?=[^\r]{0,20}[0-9])|(?:client[ _-]?)?secret"
         r"|(?:api|private|access|secret|encryption|recovery|licen[cs]e)[ _-]?key|recovery[ _-]?phrase"
         r"|seed[ _-]?phrase|(?:recovery|backup|2fa|unlock)[ _-]?code|(?:auth|bearer|access|refresh|api)[ _-]?token)"
         r"s?(?![A-Za-z])")
# A reference or a blank is not a value.
VALUE = (r"(?P<value>(?!\[\[|\$\(|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?[\"']?\s*$|\{\{|<|op://|\|)[^\s|\r][^\r]*)")
LABELLED = re.compile(r"(?P<lead>" + LABEL + r"[*_`\"')\]]{0,4}(?: {0,2}\([^()\r]{0,80}\))?[*_`\"']{0,4}\s{0,40}"
                      r"[:=|][*_`\"' \t]{0,40}(?:\|[*_`\"' \t]{0,40})?)" + VALUE, re.I)
SENTENCE = re.compile(r"(?P<lead>" + LABEL + r" (?:is|was)(?: now)?:? [`\"'*]{0,3})(?P<value>(?=\S*[0-9])[^\s\r]{4,}[^\r]*)", re.I)
LABEL_CELL = re.compile(LABEL + r"[^|]*", re.I)
ONLY_LABEL = re.compile(r"[\s*_`]*" + LABEL + r"[\s*_`:]*", re.I)
CELL = re.compile(r"(?<!\\)\|")


def grouped(match):
    code = match[0]
    if PUBLIC_ID.fullmatch(code) or not re.search("[0-9]", code) or not re.search("[A-Za-z]", code):
        return code
    parts = code.split("-")
    mixed = sum(bool(re.search("[a-z]", p) and re.search("[0-9]", p)) for p in parts)
    return MARK if code == code.upper() or mixed * 2 > len(parts) else code


@lru_cache(maxsize=16)
def file_lines(path):
    try:
        with open(path, encoding="utf-8", errors="surrogateescape", newline="\n") as stream:
            return stream.read(4_000_000).split("\n")
    except (OSError, ValueError):
        return []


def mask_row(path, number, text):
    """Mask the cells of a table row that sit under a secret's column heading."""
    lines, top = file_lines(path), number - 1
    if not 0 < top < len(lines):
        return text
    while top > 0 and "|" in lines[top - 1]:
        top -= 1
    if top == number - 1:
        return text
    heads, cells = CELL.split(lines[top]), CELL.split(text)
    for index, head in enumerate(heads[:len(cells)]):
        cell = cells[index]
        # A cell that is itself a label ("Password" under "Secret") stays, so mask() finds its value.
        if LABEL_CELL.search(head) and not ONLY_LABEL.fullmatch(cell) and re.search(r"[^\s:-]", cell) and not cell.strip().startswith("[["):
            cells[index] = f" {MARK} "
    return "|".join(cells)


def mask(text):
    alone = ALONE.fullmatch(text)
    if alone:
        token = alone["token"]
        if all(re.search(p, token) for p in ("[a-z]", "[A-Z]", "[0-9]")):
            return alone["lead"] + MARK + alone["tail"]
    for shape in SHAPES:
        text = shape.sub(MARK, text)
    text = GROUPED.sub(grouped, text)
    for pattern in (LABELLED, SENTENCE):
        text = pattern.sub(lambda m: m["lead"] + MARK, text)
    return text


def mask_record(record, path=None):
    body, end = (record[:-1], "\n") if record.endswith("\n") else (record, "")
    number = 0
    if path is not None:
        match = re.match(r"([0-9]+):", body)
        number = int(match[1]) if match else 0
    elif match := re.match(r"([^\0]*)\0([0-9]+):", body) or re.match(r"(.+?):([0-9]+):", body):
        path, number = match[1], int(match[2])
    elif (match := re.match(r"([^\0]*)\0", body) or re.match(r"([^:]+):", body)) and SECRET_FILE.search(match[1]):
        path = match[1]
    else:
        match = None
    lead = match[0] if match else ""
    text = body[len(lead):]
    cr = "\r" if text.endswith("\r") else ""
    text = text.removesuffix("\r")
    if path and SECRET_FILE.search(path):
        return lead + MARK + cr + end
    if number and "|" in text:  # before anything can change the row's columns
        text = mask_row(path, number, text)
    return lead + mask(text) + cr + end


def main():
    if sys.argv[1:] == ["--needle"]:
        needle = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")
        if mask(needle) != needle:
            print("ERROR: the search text looks like a secret. Search for its label or file name instead.", file=sys.stderr)
            return 1
        return 0
    path = sys.argv[2] if len(sys.argv) == 3 and sys.argv[1] == "--file" else None
    if sys.argv[1:] and path is None:
        print(__doc__, file=sys.stderr)
        return 2
    for record in sys.stdin.buffer:
        sys.stdout.buffer.write(mask_record(record.decode("utf-8", "surrogateescape"), path).encode("utf-8", "surrogateescape"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
