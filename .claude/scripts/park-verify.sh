#!/usr/bin/env bash
# park-verify.sh - mechanical post-park verification for /park
#
# Usage: park-verify.sh <vault> <session-log> <N> [--ident STR]... [--touched PATH]...
#                       [--search-receipts DIR]... [--conflict-checked PATH]...
#   --ident    a distinctive substring per item/identifier the session completed
#              (matched fixed-string, case-insensitive, against unchecked "- [ ]" lines).
#              Must be distinctive: a bare number under ~4 digits matches digit runs
#              inside phone numbers, order IDs and amounts, burying real hits in noise.
#              A doc name, a common word or a link target is not distinctive either:
#              it matches every open item that mentions or links that doc. Prefer
#              the completed item's own wording.
#   --touched  each file the session+park created or edited (repeatable). A
#              value that is not a path on disk but is a Files row's own text
#              ("[[Note]]", or an existing "path <sep> description") is resolved
#              the way that row is
#   --reference PATH SHA256  preserved external reference, hash-bound by the
#              review wrapper; still checked for Files-list coverage
#   --nonlocal PATH  explicitly classified remote/secret-bearing artefact;
#              retain Files-list coverage but never inspect/print its contents
#   --search-receipts DIR  directory (searched recursively, repeatable) holding
#              only this park's LIVE SEARCH receipts; enables the searches check
#   --conflict-checked PATH  a sync conflicted copy already compared with its live
#              file (repeatable); the conflicts check then reports it as INFO
#
# Paths (<session-log> and --touched) may be absolute, ~-prefixed, or relative to
# <vault> - all three are normalised on entry.
#
# Deterministic checks only - judgement stays with the caller:
#   numbering   session-log headings carry no duplicate session numbers;
#               exactly one "## Session N" heading exists
#   sections    Session N block has every required full-tier heading, with
#               exactly one "### Pickup Context"
#   project     block's "**Project:**" line exists (printed for caller comparison)
#   separator   no stranded locked-edit delimiter LINE in planning files, the
#               session log, or any touched file (the padded "====SEP====" form;
#               prose that merely names the token is not a leak)
#   lint        touched .md files: joined list items ("x- [ ]"), 3+ consecutive
#               blanks; exempts `- [ ]` in code spans and "==- [ ]==" highlights
#   closure     per --ident: unchecked "- [ ]" matches in This Week.md, Tickler.md,
#               and touched 03 Projects / 04 Areas files -> REVIEW (caller flips
#               genuinely-completed items, surfaces adjacent-open ones). An
#               ident that occurs nowhere in those files (checked or not) is
#               "N/A closure", not PASS: the grep had nothing to judge, which
#               usually means the ident is misspelt or names nothing tracked.
#               The RESULT line carries the N/A count. Other cases: (caller flips
#               genuinely-completed items, surfaces adjacent-open ones). Each
#               hit is labelled: [text] plain wording, [link] the visible name of
#               an unaliased wikilink. Hits only in a hidden link target (aliased
#               target, folder prefix, URL) or starting mid-word are listed as
#               [link-target] / [word-part] but do not raise REVIEW. Mid-word
#               means the preceding character is the same kind as the ident's
#               first (letter after letter, digit after digit); a digit ident
#               after letters, or the reverse, counts as [text]
#   touched     each --touched path exists, unless a Files Deleted row (or a
#               row annotated "(deleted)") accounts for it, --nonlocal or a
#               "(remote)" annotation classifies it, it lies under a
#               PARK_VERIFY_REMOTE_PREFIXES entry (one naming a subtree of the
#               vault or a path outside it; a prefix covering the vault root
#               exempts nothing under the vault, as at the content-read gate),
#               or it is an off-host form ("host:/path", "C:\path", a URL)
#               that names nothing local.
#               Existing paths that must not be read (see the content-read
#               gate: remote mount, over-size, binary) print
#               "PASS touched: existence-only (<reason>): <path>" and are
#               skipped by the separator and lint checks; such a 03 Projects /
#               04 Areas file is also left out of the closure greps, announced
#               as "INFO closure: existence-only target not grepped: <path>"
#               (not a verdict; not counted)
#   backfill    each touched path matches a Files Created / Files Updated /
#               Files Deleted row by complete resolved path. Case-sensitive:
#               a row spelled in another case matches only when one row path
#               and one touched path fold together and are not two files on
#               disk. Row forms and the bare-wikilink rule are documented at
#               the coverage helper. Reverse coverage reports rows no --touched
#               path matched; off-host forms and Files Deleted rows whose path
#               is gone name nothing local to lint and are counted, not
#               compared. REVIEW also for a row that cannot be tied to one
#               file: a bare [[Note]] shared by several vault files, or an
#               unquoted row matched only through a truncated prefix.
#               A row annotated "(deleted)" or "(remote)" (the token anywhere
#               after the path, in any Files list) whose path is not on disk
#               is neither a REVIEW nor a FAIL: it prints
#               "INFO backfill: row annotated (deleted|remote) not compared: <path>"
#   conflicts   a sync conflicted copy beside the session log or a --touched file
#               ("name.sync-conflict-<YYYYMMDD>-<HHMMSS>[-<device>].ext", "name
#               (Conflicted copy ...).ext" or "name (<who>'s conflicted copy
#               ...).ext", the last two in any capitals) is a FAIL: sync may
#               have dropped the session's edit from the live file. It is INFO, not FAIL, when --conflict-checked
#               names it, or when both the date in its name and its modification
#               date are over 7 days before the log's date (today if the log's
#               name has none). A copy without a date in its name is never old.
#               Nonlocal, reference and remote paths are not looked at
#   searches    only with --search-receipts: the LIVE SEARCH block writes a
#               "<RAW_OUT>.receipt" beside each raw output. This presence check
#               also requires each successful initial scope digest in a usable final:
#               a digest cannot tell a wider search from a narrower one, so only a
#               repeat of the same command counts. The digest covers the needle, so
#               a final typed in other capitals counts when command_sha256 (folder
#               and command without the needle) is equal in both receipts. Without
#               that field on both sides it does not count.
#               Any number of final receipts may stand side by side.
#               Step 8 uses park-search-compare.py for content.
#               Every (needle, match mode)
#               recorded under the given directories needs a receipt with
#               phase "final", exit status 0 or 1 and its raw output still
#               present. A needle searched before the final pass and not
#               re-run, a missing directory, a directory without receipts and
#               a malformed receipt are each FAIL. Needles compare
#               case-insensitively, as the search does. The check cannot see a
#               needle that was never searched: enumeration stays with the caller.
#               Beside each raw output it writes a bounded "<RAW_OUT>.readable.txt"
#               for reviewers who cannot open the raw bytes, and names it on an
#               "INFO readable copy" line. Raw outputs and receipts never change
#
# Output: "PASS|FAIL|REVIEW|INFO|N/A <check>: <detail>" lines, then "RESULT: PASS|REVIEW|FAIL".
# INFO lines are informational and never affect the verdict.
# Exit 1 if any FAIL, else 0 (REVIEW lines need caller triage but are not failures).
set -euo pipefail

usage() { echo "Usage: $0 <vault> <session-log> <N> [--ident STR]... [--touched PATH]... [--search-receipts DIR]... [--conflict-checked PATH]..." >&2; exit 1; }
[ $# -ge 3 ] || usage
VAULT="$1"; LOG="$2"; N="$3"; shift 3
MASK_HITS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/park-mask-hits.py"
case "$N" in ''|*[!0-9]*) usage ;; esac

# --- path normalisation ------------------------------------------------------
# Every downstream check keys off the same paths, and all of them used to assume
# an absolute argument. A relative path (the natural form to paste, since it is
# what the session log itself uses) fell through the needle builder's non-vault
# branch to an unmatchable "./01 Now/This Week.md" -> false FAIL backfill; the
# SAME path also missed the lint branch's "$VAULT"/* guard, so zero files were
# linted and the check still printed PASS. One root cause, two symptoms, the
# silent PASS being the dangerous half. Resolve relative args here, once, so no
# check downstream has to care again.
VAULT="${VAULT%/}"
norm_path() {
    # Strip any leading "./" FIRST. Joining it produces "$VAULT/./x", whose
    # vault-relative needle is "./x" — the same unmatchable form this function
    # exists to eliminate, reintroduced by the one path spelling the pre-fix
    # failure output actually printed (and so the one an operator is most
    # likely to paste straight back in).
    set -- "${1#./}"
    case "$1" in
        /*)    printf '%s\n' "$1" ;;
        "~/"*) printf '%s\n' "$HOME/${1#\~/}" ;;
        *)     printf '%s\n' "$VAULT/$1" ;;
    esac
}
LOG="$(norm_path "$LOG")"
[ -f "$LOG" ] || { echo "ERROR: session log not found: $LOG" >&2; exit 1; }

IDENTS=(); TOUCHED=(); REFERENCES=(); REFERENCE_HASHES=(); NONLOCAL=(); SEARCH_DIRS=(); CONFLICTS_CHECKED=()
while [ $# -gt 0 ]; do
    case "$1" in
        --ident)   [ $# -ge 2 ] || usage; IDENTS+=("$2"); shift 2 ;;
        --touched) [ $# -ge 2 ] || usage; TOUCHED+=("$(norm_path "$2")"); shift 2 ;;
        --reference) [ $# -ge 3 ] || usage; REFERENCES+=("$(norm_path "$2")"); REFERENCE_HASHES+=("$3"); shift 3 ;;
        --nonlocal) [ $# -ge 2 ] || usage; NONLOCAL+=("$(norm_path "$2")"); shift 2 ;;
        --search-receipts) [ $# -ge 2 ] || usage; SEARCH_DIRS+=("$(norm_path "$2")"); shift 2 ;;
        --conflict-checked) [ $# -ge 2 ] || usage; CONFLICTS_CHECKED+=("$(norm_path "$2")"); shift 2 ;;
        *) usage ;;
    esac
done

# Repeated spellings normalised above identify one touched path, not extra files.
if [ "${#TOUCHED[@]}" -gt 0 ]; then
    mapfile -t TOUCHED < <(printf '%s\n' "${TOUCHED[@]}" | awk '!seen[$0]++')
fi

FAILS=0; REVIEWS=0; NAS=0
pass()   { echo "PASS $1: $2"; }
fail()   { echo "FAIL $1: $2"; FAILS=$((FAILS+1)); }
review() { echo "REVIEW $1: $2"; REVIEWS=$((REVIEWS+1)); }
na()     { echo "N/A $1: $2"; NAS=$((NAS+1)); }

is_nonlocal() {
    local candidate
    for candidate in "${NONLOCAL[@]:-}"; do
        [ "$candidate" = "$1" ] && return 0
    done
    return 1
}
for excluded in "${NONLOCAL[@]:-}"; do
    [ -n "$excluded" ] || continue
    declared=false
    for candidate in "${TOUCHED[@]:-}"; do
        [ "$candidate" = "$excluded" ] && declared=true
    done
    if [ "$excluded" = "$LOG" ] || [ "$declared" != true ]; then
        fail nonlocal "exemption must name a touched artefact other than the session log: $excluded"
        echo "RESULT: FAIL ($FAILS fail, $REVIEWS review)"
        exit 1
    fi
    pass nonlocal "content checks excluded; audit via supplied evidence: $excluded"
done
for reference in "${REFERENCES[@]:-}"; do
    if [ -n "$reference" ] && is_nonlocal "$reference"; then
        fail nonlocal "artefact cannot be both reference and nonlocal: $reference"
        echo "RESULT: FAIL ($FAILS fail, $REVIEWS review)"
        exit 1
    fi
done

# Reference bytes are evidence, not editable output. Validate their identity
# before exempting quoted source markers; never exempt live vault content.
VALID_REFERENCES=()
for i in "${!REFERENCES[@]}"; do
    ref="${REFERENCES[$i]}"
    if ! grep -qxF -- "$ref" <<< "$(printf '%s\n' "${TOUCHED[@]}")"; then
        fail reference "reference is not in --touched: $ref"
        continue
    fi
    if python3 -c 'import hashlib,re,sys; from pathlib import Path; p=Path(sys.argv[1]); v=Path(sys.argv[2]).resolve(); expected=sys.argv[3]; ok = re.fullmatch(r"[0-9a-f]{64}",expected) and p.is_file() and not p.is_symlink() and not p.resolve().is_relative_to(v) and hashlib.sha256(p.read_bytes()).hexdigest()==expected; sys.exit(0 if ok else 1)' "$ref" "$VAULT" "${REFERENCE_HASHES[$i]}" 2>/dev/null; then
        VALID_REFERENCES+=("$ref")
    else
        fail reference "external reference hash/path check failed: $ref"
    fi
done

# --- numbering ---------------------------------------------------------------
# Inspect only structural lines. Keep the empty-Files path independent of Python.
if ! STRUCTURE=$(awk '
    { sub(/\r$/, "") }
    /^ ? ? ?(```|~~~)/ {
        sub(/^ */, "")
        match($0, /^`+|^~+/)
        run = substr($0, 1, RLENGTH)
        info = substr($0, RLENGTH + 1)
        if (!fence) {
            if (run ~ /^`/ && info ~ /`/) exit 1
            fence = run
        } else if (index(run, fence) == 1 && info ~ /^[ \t]*$/) {
            fence = ""
        }
        next
    }
    fence { next }
    /^## Session / {
        if ($0 !~ /^## Session [0-9]+([ \t]|$)/) exit 1
        number = $3
        sub(/^0+/, "", number)
        print "## Session " (number == "" ? "0" : number)
        next
    }
    { print }
    END { if (fence) exit 1 }
' "$LOG"); then
    fail numbering "malformed session heading or Markdown fence in log"
    echo "RESULT: FAIL ($FAILS fail, $REVIEWS review)"
    exit 1
fi
N=$(sed 's/^0*//;s/^$/0/' <<< "$N")
DUPES=$(awk '/^## Session / {print $3}' <<< "$STRUCTURE" | sort | uniq -d)
if [ -n "$DUPES" ]; then
    fail numbering "duplicate session number(s) in log: $(echo "$DUPES" | tr '\n' ' ')"
else
    pass numbering "no duplicate session numbers"
fi
COUNT_N=$(grep -cFx "## Session $N" <<< "$STRUCTURE" || true)
if [ "$COUNT_N" -ne 1 ]; then
    fail numbering "expected exactly one '## Session $N' heading, found $COUNT_N"
fi

# --- extract Session N block -------------------------------------------------
BLOCK=$(awk -v n="$N" '/^## Session / {p=($0 == "## Session " n); next} p' <<< "$STRUCTURE")

# --- sections ----------------------------------------------------------------
# Feed the captured block directly. With `pipefail`, `printf | grep -q` reports
# failure when grep finds an early match and closes a block larger than the pipe
# buffer, because printf then exits on SIGPIPE.
if ! grep -q '^### Summary' <<< "$BLOCK"; then
    fail sections "Session $N has no '### Summary'"
else
    pass sections "Summary present"
fi
for SEC in "### Files Created" "### Files Updated"; do
    if ! grep -q "^$SEC" <<< "$BLOCK"; then
        fail sections "Session $N has no '$SEC' (backfill contract)"
    else
        pass sections "${SEC#\#\#\# } present"
    fi
done
PC=$(printf '%s\n' "$BLOCK" | grep -c '^### Pickup Context' || true)
if [ "$PC" -ne 1 ]; then
    fail sections "Session $N has $PC '### Pickup Context' sections (need exactly 1)"
else
    pass sections "Pickup Context present exactly once"
fi

# --- project line ------------------------------------------------------------
PROJ=$(printf '%s\n' "$BLOCK" | grep '^\*\*Project:\*\*' | tail -1 || true)
if [ -n "$PROJ" ]; then
    pass project "$PROJ"
else
    fail project "Session $N has no '**Project:**' line in Pickup Context"
fi

# --- Files-list coverage: computed here, reported under "backfill" below ------
# Row parsing, path identity and both coverage directions run in one python3
# process, so every path on either side is canonicalised by the same mechanism
# (os.path.realpath: no dependence on GNU `realpath -m`, missing paths allowed)
# and compared as a COMPLETE, case-sensitive resolved path. A substring test
# accepts a truncated --touched value ("docs/Plan" for "docs/Plan - draft.md")
# against the full row, and nothing downstream notices: every content check
# silently skips a path that is not a file.
#
# It runs before the content checks because a "[[Note]]" string passed as
# --touched is replaced by the file it resolves to, so that file is linted.
#
# Row forms (bullets "-", "*", "+"; a trailing CR is dropped):
#   `path` ...          exact; nothing outside the backticks is read
#   [[folder/Note]]     resolved by path (".md" optional)
#   [[Note]]            the ONE vault file of that name (".git" is the only
#                       directory not searched; directory symlinks are
#                       followed, each real directory once). Several -> REVIEW,
#                       covers nothing. None, or any bare link under Files
#                       Deleted -> the deleted-note case: covers the one absent
#                       in-vault --touched path with that basename, and never a
#                       surviving note of the same name
#   [label](path "t")   the link destination; an optional title and <angle>
#                       brackets are not part of it
#   **path** ...        the emphasised text
#   path <sep> text     <sep> is " - ", an em or en dash with spaces, ": " or
#                       " (". The longest left side that is an existing regular
#                       file wins, so a filename containing a separator is not
#                       truncated and a directory that merely prefixes the
#                       filename is not taken for it; nor is an extensionless
#                       file that prefixes a longer file-shaped name.
# An absent unquoted row cannot always be split mechanically. Every " - "
# boundary remains a candidate, but an extensionless prefix before a longer
# file-shaped candidate is not coverage ("docs/Plan" against "docs/Plan - draft.md",
# with or without a trailing description). Two different --touched paths that
# only an unsplittable row accounts for also raise REVIEW and neither is covered.
# Backticks settle filenames that are otherwise indistinguishable from descriptions.
IFS= read -r -d '' COVERAGE_PY <<'PY' || true
import os
import re
import sys
from urllib.parse import unquote


def slash(path):
    # Native Windows Python under Git Bash receives C:/... arguments and returns
    # backslashed real paths; compare everything in forward-slash form. No-op on POSIX.
    return path.replace("\\", "/") if os.sep == "\\" else path


def realpath(path):
    return slash(os.path.realpath(path))


vault, log, number = sys.argv[1:4]
vault, log = slash(vault), slash(log)
home = slash(os.environ.get("HOME", ""))
touched_args, nonlocal_args = [], set()
rest = sys.argv[4:]
for flag, value in zip(rest[0::2], rest[1::2]):
    if flag == "--touched":
        touched_args.append(slash(value))
    else:
        nonlocal_args.add(value)
block = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")

OFFHOST = re.compile(r"^(?![A-Za-z]:/)[A-Za-z0-9._-]+:/|(^|\s)[A-Za-z]:\\")
EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,10}$")
MDTITLE = re.compile(r"""^(.*?)\s+("[^"]*"|'[^']*'|\([^()]*\))$""")
OTHER_SEPARATORS = (" \u2014 ", " \u2013 ", ": ", " (")
# "(deleted)" / "(remote)" after the path: the row names something that is not
# on this host's disk, or should not be read from it. See the content-read gate.
# The annotation sits immediately before the " - " description separator or
# at the end of the row; the same word inside a description is not one.
ANNOTATION = re.compile(r"\s*\((deleted|remote)\)(?= - |$)", re.IGNORECASE)
root = realpath(vault)
out = []
row_text = {}   # canonical "path <sep> description" spelling -> the row's file


def norm(path):
    """Mirror of the shell norm_path: absolute, ~-prefixed or vault-relative."""
    path = slash(path)
    if path.startswith("./"):
        path = path[2:]
    if path.startswith("/") or re.match(r"[A-Za-z]:/", path):
        return path
    if path.startswith("~/"):
        return home + "/" + path[2:]
    return vault + "/" + path


def canon(path):
    return realpath(norm(path))


# Same filter as the shell: strip the trailing slash first and skip an empty
# result, so a prefix of "/" is dropped rather than matching every absolute path.
REMOTE_PREFIXES = [p for p in (slash(p).rstrip("/") for p in
                   os.environ.get("PARK_VERIFY_REMOTE_PREFIXES", "").split(":")) if p]


def remote_prefixed(path):
    """Same rule as the shell content_skip_reason: a prefix covering the vault
    root says the vault is remote, not that a vault path it does not find is
    off-host; only a prefix naming a subtree inside the vault, or a path
    outside it, makes an absent path "not compared"."""
    path = norm(path)
    under_vault = path == vault or path.startswith(vault + "/")
    for p in REMOTE_PREFIXES:
        if under_vault and (vault == p or vault.startswith(p + "/")):
            continue
        if path == p or path.startswith(p + "/"):
            return True
    return False


def is_file(path):
    return os.path.isfile(norm(path))


def on_disk(path):
    return os.path.lexists(norm(path))


def stem(path):
    name = os.path.basename(path)
    return name[:-3] if name.endswith(".md") else name


def in_vault(key):
    return key.startswith(root + "/")


def show_touched(path):
    if path.startswith(vault + "/"):
        return path[len(vault) + 1:]
    if home and path.startswith(home + "/"):
        return "~/" + path[len(home) + 1:]
    return path


def truncation(candidate, candidates):
    """True when `candidate` may be a cut-off form of a longer, file-shaped one."""
    return not EXTENSION.search(candidate) and any(
        len(c) > len(candidate) and EXTENSION.search(c) for c in candidates)


def unquoted(value):
    """Candidate paths for an unquoted row -> (candidates, display, resolved)."""
    legacy, other = [], []
    for index in range(1, len(value)):
        if value.startswith(" - ", index):
            legacy.append(value[:index])
        elif value.startswith(OTHER_SEPARATORS, index):
            other.append(value[:index])
    ordered = sorted(dict.fromkeys([value] + legacy + other), key=len, reverse=True)
    for candidate in ordered:
        if is_file(candidate):
            if truncation(candidate, ordered):
                break   # an extensionless file that prefixes a file-shaped name
            # The row's text cut at a later boundary (path plus some or all of
            # the description) is how a caller that splits rows differently
            # names this file; a cut that is itself file-shaped is not assumed
            # to be one. Live consumer: parse_file_lines in
            # codex/skills/park/scripts/park-review.py splits only on " - " and
            # passes the whole row text as --touched. Not dead code.
            for longer in ordered:
                if len(longer) > len(candidate) and not EXTENSION.search(longer):
                    row_text.setdefault(canon(longer), candidate)
            return [candidate], candidate, True
    if on_disk(value):
        return [value], value, True
    # Nothing here is a file. The old first-separator rule cannot tell filename
    # from description, so keep every " - " boundary; another separator counts
    # only where its left side exists or ends in a file extension.
    kept = [value] + legacy + [c for c in other if on_disk(c) or EXTENSION.search(c)]
    kept = list(dict.fromkeys(kept))
    return kept, min(kept, key=len), False


def markdown_link(value):
    """Destinations a `[label](destination "title")` row may name, best first."""
    opening = re.match(r"\[[^\]]*\]\(", value)
    if not opening:
        return []
    depth, quote, end = 1, "", -1
    for index in range(opening.end(), len(value)):
        char = value[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'" and value[index - 1].isspace():
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if not depth:
                end = index
                break
    if end < 0:
        return []
    body = value[opening.end():end].strip()
    titled = MDTITLE.match(body)
    if body.startswith("<") and ">" in body:
        destinations = [body[1:body.index(">")]]
    elif titled:
        # The whole body is tried first on disk: a destination may itself end
        # in "(...)". Absent, the part before the title is the destination.
        destinations = [titled.group(1).strip()]
        if is_file(body):
            return [body]
    else:
        destinations = [body]
    destinations = [d for d in dict.fromkeys(destinations + [unquote(d) for d in destinations]) if d]
    hit = next((d for d in destinations if is_file(d)), None)
    return [hit] if hit else destinations


def wiki_target(text):
    return text.split("|")[0].split("#")[0].strip()


def wiki_paths(target):
    options = [target] if target.endswith(".md") else [target + ".md", target]
    hit = next((o for o in options if is_file(o)), None)
    return [hit] if hit else options


rows, touched, bare_names = [], [], set()


def add_row(section, raw, show, candidates, multi=False, bare=None, note=None):
    rows.append({"sec": "D" if note == "deleted" else section, "raw": raw, "show": show,
                 "cands": candidates, "keys": [canon(c) for c in candidates], "multi": multi,
                 "bare": bare, "note": note, "hits": None, "skip": False})


section = ""
for line in block.split("\n"):
    line = line.rstrip("\r")
    if line.startswith("### Files Created"):
        section = "C"
        continue
    if line.startswith("### Files Updated"):
        section = "U"
        continue
    if line.startswith("### Files Deleted"):
        section = "D"
        continue
    if line.startswith("### "):
        section = ""
    if not section:
        continue
    row = line.strip()
    if row[:2] not in ("- ", "* ", "+ "):
        continue
    value = row[2:].strip()
    if not value or value.lower() == "none":
        continue
    # An annotation is read outside a backticked path and removed before parsing.
    note = None
    quoted_end = value.find("`", 1) if value.startswith("`") else -1
    wiki_end = value.find("]]") if value.startswith("[[") else -1
    if quoted_end > 0:
        # Backticked path: the annotation must follow the closing backtick directly.
        annotated = ANNOTATION.match(value, quoted_end + 1)
    elif wiki_end > 0:
        annotated = ANNOTATION.match(value, wiki_end + 2)
    else:
        # Unquoted path: the row-final form always counts; a mid-row candidate
        # counts only when its prefix reads as the path itself (no " - "
        # separator, on disk as written, or ending in a file extension, since an
        # annotated path is often absent). Otherwise it sits inside the description.
        annotated = next((m for m in ANNOTATION.finditer(value)
                          if m.end() == len(value)
                          or " - " not in value[:m.start()]
                          or on_disk(value[:m.start()].strip())
                          or re.search(r"\.[A-Za-z0-9]{1,10}$", value[:m.start()].strip())), None)
    if annotated:
        note = annotated.group(1).lower()
        value = (value[:annotated.start()] + value[annotated.end():]).strip()
    if value.startswith("[["):
        end = value.find("]]")
        if end < 0:
            out.append("REVIEW backfill: unterminated wiki Files path: " + row)
            continue
        target = wiki_target(value[2:end])
        if not target:
            out.append("REVIEW backfill: wiki Files row names no file; write the vault-relative path instead: " + row)
        elif "/" in target:
            add_row(section, row, target, wiki_paths(target), note=note)
        else:
            name = target[:-3] if target.endswith(".md") else target
            bare_names.add(name)
            add_row(section, row, target, [], bare=name, note=note)
        continue
    if value.startswith("`"):
        end = value.find("`", 1)
        if end < 0:
            out.append("REVIEW backfill: unterminated quoted Files path: " + row)
        else:
            add_row(section, row, value[1:end], [value[1:end]], note=note)
        continue
    candidates, show, resolved = unquoted(value)
    if not resolved:
        link = markdown_link(value)
        closing = value.find("**", 2) if value.startswith("**") else -1
        if link:
            candidates, show, resolved = link, link[0], True
        elif closing > 2:
            candidates, show, resolved = unquoted(value[2:closing] + value[closing + 2:])
    if show.lower() == "none":
        continue
    add_row(section, row, show, candidates, multi=not resolved and len(candidates) > 1, note=note)

for index, path in enumerate(touched_args):
    entry = {"path": path, "show": show_touched(path), "keys": [canon(path)],
             "exists": os.path.exists(path), "bare": None, "ambiguous": None,
             "skip": path == log}
    touched.append(entry)
    relative = entry["keys"][0][len(root) + 1:] if in_vault(entry["keys"][0]) else ""
    link = re.fullmatch(r"\[\[([^\]]+)\]\]", relative)
    if entry["exists"]:
        continue
    # Not a path on disk but a row's own text, path plus description: it
    # stands for the file that row resolves to.
    if entry["keys"][0] in row_text and path not in nonlocal_args:
        target = row_text[entry["keys"][0]]
        entry["keys"], entry["exists"] = [canon(target)], True
        out.append("T\t%d\t%s" % (index, norm(target)))
        continue
    if not link:
        continue
    # A wikilink string is what a Files row holds, not a path; resolve it the
    # way the row is resolved.
    target = wiki_target(link.group(1))
    if "/" in target:
        options = wiki_paths(target)
        entry["keys"] = [canon(o) for o in options]
        entry["exists"] = len(options) == 1 and is_file(options[0])
        if entry["exists"] and path not in nonlocal_args:
            out.append("T\t%d\t%s" % (index, norm(options[0])))
    elif target:
        entry["bare"] = target[:-3] if target.endswith(".md") else target
        entry["keys"] = []
        bare_names.add(entry["bare"])

# One walk of the vault, and only when a bare wikilink has to be resolved.
named, folded, within = {}, {}, {}   # within: real path -> its spelling inside the vault
if bare_names:
    wanted = {name.casefold() for name in bare_names}
    # Directory symlinks are followed: a note beneath one is in the vault as
    # far as a wikilink is concerned. Each real directory is entered once,
    # which both ends a symlink cycle and stops one directory reached by two
    # names from counting as two notes.
    entered = {root}
    for directory, subdirs, files in os.walk(root, followlinks=True):
        keep = []
        for name in subdirs:
            real = realpath(os.path.join(directory, name))
            if name != ".git" and real not in entered:
                entered.add(real)
                keep.append(name)
        subdirs[:] = keep
        for name in files:
            key = name[:-3] if name.endswith(".md") else name
            if key.casefold() in wanted:
                spelled = slash(os.path.join(directory, name))
                real = realpath(spelled)
                within.setdefault(real, spelled[len(root) + 1:])
                named.setdefault(key, set()).add(real)
                folded.setdefault(key.casefold(), set()).add(real)


def vault_files(name):
    return sorted(named.get(name) or folded.get(name.casefold()) or ())


def vault_relative(real):
    return within.get(real) or (real[len(root) + 1:] if in_vault(real) else real)


# A bare wikilink under Files Deleted names a note that is gone. Notes of that
# name still in the vault are other notes: the row is not resolved to them, and
# a "[[Note]]" --touched value that repeats the row is not either.
deleted_names = {row["bare"] for row in rows if row["sec"] == "D" and row["bare"] is not None}
for row in rows:
    if row["bare"] is None or row["sec"] == "D":
        continue
    hits = vault_files(row["bare"])
    if len(hits) == 1:
        row["keys"], row["show"], row["hits"] = hits, vault_relative(hits[0]), hits
        row["bare"] = None
    elif hits:
        row["skip"] = True
        out.append("REVIEW backfill: ambiguous wikilink Files row '%s': %d vault files are named '%s' (%s); write the full vault-relative path instead"
                   % (row["raw"], len(hits), row["bare"], "; ".join(vault_relative(h) for h in hits[:4])))
ambiguous_touched = []
for index, entry in enumerate(touched):
    if entry["bare"] is None or entry["bare"] in deleted_names:
        continue
    hits = vault_files(entry["bare"])
    if len(hits) == 1:
        entry["keys"], entry["exists"], entry["bare"] = hits, True, None
        if entry["path"] not in nonlocal_args:
            out.append("T\t%d\t%s" % (index, norm(vault_relative(hits[0]))))
    elif hits:
        entry["ambiguous"] = hits
        ambiguous_touched.append("%s (%s)" % (entry["show"], "; ".join(vault_relative(h) for h in hits[:4])))

# --- matching ----------------------------------------------------------------
covers = {index: set() for index in range(len(touched))}   # touched -> rows
covered = {index: set() for index in range(len(rows))}     # row -> touched
via = {}


def link_up(row_index, touched_index, candidate=None):
    covers[touched_index].add(row_index)
    covered[row_index].add(touched_index)
    if candidate is not None:
        via.setdefault((row_index, touched_index), candidate)


live = [i for i, entry in enumerate(touched) if not entry["skip"] and not entry["ambiguous"]]
by_key = {}
for index in live:
    for key in touched[index]["keys"]:
        by_key.setdefault(key, []).append(index)

# 1. The same resolved path.
for row_index, row in enumerate(rows):
    if row["skip"]:
        continue
    for position, key in enumerate(row["keys"]):
        for index in by_key.get(key, ()):
            link_up(row_index, index, row["cands"][position] if row["cands"] else None)


def same(a, b):
    return a == b


def same_folded(a, b):
    return a.casefold() == b.casefold()


# 2. A bare wikilink naming no vault file: the deleted note. It stands for one
#    absent path inside the vault with that basename, never for several.
for row_index, row in enumerate(rows):
    if row["skip"] or row["bare"] is None:
        continue
    for equal in (same, same_folded):
        hits = [i for i in live if (
            touched[i]["bare"] is not None and equal(touched[i]["bare"], row["bare"])
        ) or (
            touched[i]["bare"] is None and not touched[i]["exists"]
            and any(in_vault(k) and equal(stem(k), row["bare"]) for k in touched[i]["keys"])
        )]
        if hits:
            break
    if len(hits) == 1:
        link_up(row_index, hits[0])
    elif hits:
        row["skip"] = True
        out.append("REVIEW backfill: ambiguous wikilink Files row '%s': %d --touched paths share that name (%s); write the full vault-relative path instead"
                   % (row["raw"], len(hits), "; ".join(touched[i]["show"] for i in hits[:4])))
for index in live:
    entry = touched[index]
    if entry["bare"] is None or covers[index]:
        continue
    hits = [r for r, row in enumerate(rows) if not row["skip"] and row["bare"] is None
            and not any(on_disk(c) for c in row["cands"])
            and any(in_vault(k) and stem(k) == entry["bare"] for k in row["keys"])]
    if len(hits) == 1:
        link_up(hits[0], index)

# 3. A home path written without "~/": the row is a relative path of three or
#    more components that names nothing in the vault and is the tail of exactly
#    one --touched path under $HOME outside the vault.
#    A path some other row already covers is not claimed again: the longest
#    tail is tried first, and the shorter row stays uncovered.
tails = []
for row_index, row in enumerate(rows):
    if row["skip"]:
        continue
    for candidate in row["cands"]:
        tail = candidate[2:] if candidate.startswith("./") else candidate
        if tail.startswith(("/", "~/")) or tail.count("/") < 2 or on_disk(candidate):
            continue
        tails.append((-len(tail), row_index, tail))
for _, row_index, tail in sorted(tails):
    hits = [i for i in live if home and touched[i]["path"].startswith(home + "/")
            and not any(in_vault(k) for k in touched[i]["keys"])
            and touched[i]["path"].endswith("/" + tail)]
    if len(hits) == 1 and not covers[hits[0]] - {row_index}:
        link_up(row_index, hits[0])

# 4. Case. Keys are case-sensitive, so two files differing only in case never
#    cover each other. A row spelled in a different case from its file still
#    matches when the pairing is unambiguous: exactly one row path and exactly
#    one --touched path fold to the same string, and they are not two distinct
#    files on disk.
row_fold, touched_fold = {}, {}
for row in rows:
    if not row["skip"]:
        for key in row["keys"]:
            row_fold.setdefault(key.casefold(), set()).add(key)
for index in live:
    for key in touched[index]["keys"]:
        touched_fold.setdefault(key.casefold(), set()).add(key)


def distinct_files(a, b):
    if not (os.path.lexists(a) and os.path.lexists(b)):
        return False
    try:
        return not os.path.samefile(a, b)
    except OSError:
        return True


for index in live:
    if covers[index]:
        continue
    for key in touched[index]["keys"]:
        row_keys = row_fold.get(key.casefold(), set())
        if len(row_keys) != 1 or len(touched_fold[key.casefold()]) != 1:
            continue
        row_key = next(iter(row_keys))
        if row_key == key or distinct_files(row_key, key):
            continue
        for row_index, row in enumerate(rows):
            if not row["skip"] and row_key in row["keys"]:
                link_up(row_index, index)

# An unsplittable row names ONE file, whichever of its candidates that is. When
# two different --touched paths rely on it alone, at least one of them is not
# that file, and nothing here can say which: neither is covered. A path that
# another row also covers does not rely on this one (two rows for one file, one
# of them carrying a parenthetical, is an ordinary log shape).
for row_index, row in enumerate(rows):
    if row["skip"] or not row["multi"]:
        continue
    sole = sorted(i for i in covered[row_index] if covers[i] == {row_index})
    distinct = {frozenset(touched[i]["keys"]) for i in sole}
    if len(distinct) < 2:
        continue
    out.append("REVIEW backfill: Files row '%s' matched %d different --touched paths (%s) and names only one file; write the row's path in backticks; not counted for any of them"
               % (row["raw"], len(distinct), "; ".join(touched[i]["show"] for i in sole)))
    for index in sole:
        covers[index].discard(row_index)
        covered[row_index].discard(index)
        via.pop((row_index, index), None)
    row["skip"] = True

# Reject an unsplittable row's extensionless prefix of a longer file-shaped name.
for (row_index, index), candidate in sorted(via.items()):
    row = rows[row_index]
    # Absent targets cannot be linted, so a Deleted row must not excuse a
    # truncated argument merely because it shares the start of the full path.
    # Existing files and complete file-shaped arguments retain coverage.
    if not row["multi"] or is_file(candidate) or EXTENSION.search(candidate):
        continue
    longer = [c for c in row["cands"] if c.startswith(candidate + " - ")
              and EXTENSION.search(c)]
    if on_disk(candidate):
        # Preserve directory rows with a file-shaped description, while still
        # warning when the next segment completes a filename before more text.
        full = max(row["cands"], key=len)
        longer = [c for c in longer if " - " not in c[len(candidate) + 3:]
                  and full.startswith(c + " - ")]
    if longer:
        if not on_disk(candidate):
            covers[index].discard(row_index)
            covered[row_index].discard(index)
        out.append("REVIEW backfill: Files row '%s' matched --touched '%s' only through the prefix '%s', but the row may name '%s'; write the row's path in backticks"
                   % (row["raw"], touched[index]["show"], candidate, min(longer, key=len)))

# --- report --------------------------------------------------------------------
if ambiguous_touched:
    out.append("FAIL touched: wikilink passed to --touched names several vault files; pass the full path instead: "
               + "; ".join(ambiguous_touched) + "; ")
absent = missing = ""
for index, entry in enumerate(touched):
    if entry["ambiguous"]:
        missing += entry["show"] + "; "
    if entry["skip"] or entry["ambiguous"]:
        continue
    if not covers[index]:
        missing += entry["show"] + "; "
    # A target that is not on disk was never linted or separator-scanned. Only a
    # Files Deleted row (or a "(deleted)" annotation), an explicit --nonlocal or
    # "(remote)" classification, a configured remote prefix, or an off-host
    # form (which names nothing on this machine) explains that.
    excused = any(rows[r]["sec"] == "D" or rows[r]["note"] == "remote" for r in covers[index])
    if (not entry["exists"] and entry["path"] not in nonlocal_args
            and not OFFHOST.search(entry["show"]) and not remote_prefixed(entry["path"])
            and not excused):
        absent += entry["show"] + "; "
    # On disk but covered by a "(remote)" row: the shell checks existence only.
    if entry["exists"] and any(rows[r]["note"] == "remote" for r in covers[index]):
        out.append("X\t%d" % index)
if absent:
    out.append("FAIL touched: path(s) do not exist and are not recorded under Files Deleted (truncated or mistyped? a path on another host or a glob needs --nonlocal): " + absent)
if missing:
    out.append("FAIL backfill: touched but absent from Session %s Files lists (a row must begin with the complete path; backtick a path the row does not end at): %s"
               % (number, missing))
else:
    # Scoped to the ARGUMENTS, not to the session. "all N touched files recorded"
    # read as a coverage statement about the run and was written up as one, off a
    # --touched list narrower than the log's own Files list. The check can only
    # ever speak for what it was handed; the reverse-coverage REVIEW below is what
    # speaks for the rest.
    out.append("PASS backfill: all %d path(s) PASSED TO --touched are recorded in Files lists (says nothing about paths not passed)"
               % len(touched))

# Reverse coverage: does the log list files --touched never saw? Two kinds of
# row name nothing local to lint and are counted, not compared: an off-host form
# ("host:/path", "C:\path"), and a Files Deleted row whose path is gone. A
# Deleted row whose path is still on disk is compared like any other.
log_key = realpath(log)
uncovered, off_host, deleted_absent = "", 0, 0
for row_index, row in enumerate(rows):
    if row["skip"] or norm(row["show"]) == log or log_key in row["keys"]:
        continue   # the log may list itself; it is checked separately
    # A regular file on disk is present whatever the description looks like;
    # only a directory or other non-file prefix of a file-shaped name is not
    # taken as the row's own path.
    present = bool(row["hits"]) or any(
        on_disk(c) and (is_file(c) or not (row["multi"] and truncation(c, row["cands"])))
        for c in row["cands"])
    if not present and row["note"] is not None:
        out.append("INFO backfill: row annotated (%s) not compared: %s" % (row["note"], row["show"]))
    elif not present and (OFFHOST.search(row["show"]) or remote_prefixed(row["show"])):
        off_host += 1
    elif not present and row["sec"] == "D":
        deleted_absent += 1
    elif not covered[row_index]:
        uncovered += row["show"] + "; "
if uncovered:
    out.append("REVIEW backfill: Files lists name path(s) not passed to --touched, so no lint/separator check ran on them: " + uncovered)
else:
    notes = []
    if off_host:
        notes.append("%d off-host path form(s) not compared" % off_host)
    if deleted_absent:
        notes.append("%d absent Files Deleted row(s) not compared" % deleted_absent)
    out.append("PASS backfill: --touched covers every path the Session %s Files lists name%s"
               % (number, " (" + "; ".join(notes) + ")" if notes else ""))

for line in out:
    if not line.startswith(("T\t", "X\t")):
        line = "O\t" + line
    sys.stdout.buffer.write((line + "\n").encode("utf-8", "surrogateescape"))
PY
COVERAGE_ARGS=()
for t in "${TOUCHED[@]:-}"; do [ -n "$t" ] && COVERAGE_ARGS+=(--touched "$t"); done
for t in "${NONLOCAL[@]:-}"; do [ -n "$t" ] && COVERAGE_ARGS+=(--nonlocal "$t"); done
# With no --touched path and no Files row there is nothing to compare, and the
# verdict does not depend on python3. Otherwise a missing or broken helper must
# not read as "nothing to report".
FILE_ROWS=$(awk '
    /^### Files (Created|Updated|Deleted)/{s=1;next} /^### /{s=0} !s{next}
    {sub(/\r$/,""); sub(/^[[:space:]]+/,""); sub(/[[:space:]]+$/,"")}
    /^[-*+] / && tolower(substr($0,3)) !~ /^[[:space:]]*none$/ {n++}
    END{print n+0}' <<< "$BLOCK")
if [ "${#COVERAGE_ARGS[@]}" -eq 0 ] && [ "$FILE_ROWS" -eq 0 ]; then
    COVERAGE=$'O\tPASS backfill: all 0 path(s) PASSED TO --touched are recorded in Files lists (says nothing about paths not passed)\n'"O"$'\t'"PASS backfill: --touched covers every path the Session $N Files lists name"
elif ! COVERAGE=$(python3 -c "$COVERAGE_PY" "$VAULT" "$LOG" "$N" ${COVERAGE_ARGS[@]+"${COVERAGE_ARGS[@]}"} <<< "$BLOCK"); then
    fail backfill "Files-list coverage helper failed (python3 required); nothing was compared"
    echo "RESULT: FAIL ($FAILS fail, $REVIEWS review)"
    exit 1
fi
COVERAGE_LINES=()
ROW_REMOTE=()   # touched paths a "(remote)" Files row covers: existence only
while IFS= read -r line; do
    case "$line" in
        T$'\t'*) line="${line#T$'\t'}"; TOUCHED[${line%%$'\t'*}]="${line#*$'\t'}" ;;
        X$'\t'*) ROW_REMOTE+=("${TOUCHED[${line#X$'\t'}]}") ;;
        O$'\t'*) COVERAGE_LINES+=("${line#O$'\t'}") ;;
    esac
done <<< "$COVERAGE"
if [ "${#TOUCHED[@]}" -gt 0 ]; then
    mapfile -t TOUCHED < <(printf '%s\n' "${TOUCHED[@]}" | awk '!seen[$0]++')
fi

# --- content-read gate -------------------------------------------------------
# The separator scan and the lint read a touched file end to end. On a multi-GB
# binary, a disk image or a network mount that is a hang, and it proves nothing:
# both markers are text artefacts of locked-edit.sh and Markdown lists. Such a
# path is checked for existence only and announced as
#   "PASS touched: existence-only (<reason>): <path>"
# The session log itself is always read. Reasons, in the order tested:
#   row annotated (remote)      a Files row covering the path carries "(remote)"
#   remote prefix: <p>          the path is under an entry of the colon-separated
#                               PARK_VERIFY_REMOTE_PREFIXES (for mounts the
#                               filesystem probe cannot name, or must not touch)
#   remote mount: <type>        `stat -c %T -f` (GNU) or `findmnt -T` reports a
#                               network or FUSE filesystem; a path on a host
#                               without either tool is not classified this way
# Neither remote reason applies to a path under the vault when the vault itself
# is what is remote: a prefix covering the vault root, or the vault root's own
# mount (same filesystem type and the same device id from `stat -c %d` (GNU) /
# `stat -f %d` (BSD), or the same `findmnt -T` mount target). The planning
# files are what these checks exist for, and the script reads them regardless;
# a prefix naming a subtree inside the vault, or a separately mounted subtree
# of the same type, still applies. When no probe can name the mount on either
# side, the type comparison alone decides, as it did before the identity probe
# existed. The size and NUL tests always do.
#   size <n> bytes exceeds <m>  larger than PARK_VERIFY_MAX_CONTENT_BYTES (an
#                               environment tunable; default 2 MiB: no planning
#                               doc or session log approaches it; exports and
#                               images routinely exceed it)
#   binary content              a NUL byte within the first 8 KiB
PARK_VERIFY_MAX_CONTENT_BYTES="${PARK_VERIFY_MAX_CONTENT_BYTES:-2097152}"
REMOTE_FS_TYPES='cifs smb smb2 smb3 smbfs nfs nfs4 afs 9p ceph davfs fuse fuseblk sshfs'
declare -A CONTENT_SKIP=()
bounded() { if command -v timeout >/dev/null 2>&1; then timeout 10 "$@"; else "$@"; fi; }
# GNU stat accepts its flags in either order; `-c` is written first so a BSD or
# macOS stat, whose `-f` takes the format string, rejects it as an illegal option
# with empty output instead of printing the literal "-c" as a filesystem type.
# The answer must also look like one type name (letters, digits, "._/-", no
# spaces); anything else is treated as no answer and findmnt is tried.
fs_type() {
    local type
    type=$(bounded stat -c %T -f -- "$1" 2>/dev/null || true)
    [[ $type =~ ^[A-Za-z0-9._/-]+$ ]] && [ "$type" != "-c" ] || type=""
    [ -n "$type" ] || type=$(bounded findmnt -n -o FSTYPE -T "$1" 2>/dev/null || true)
    [[ $type =~ ^[A-Za-z0-9._/-]+$ ]] || type=""
    printf '%s' "$type"
}
# Which mount a path is on: "dev:<id>" from stat (GNU `-c %d`, then BSD
# `-f %d`; a BSD stat rejects `-c`, a GNU stat never reaches `-f`), else
# "mount:<target>" from findmnt, else empty when neither tool answers.
mount_id() {
    local id
    # -L: compare the targets of symlinks, as the filesystem-type probe does; a
    # symlinked vault root otherwise reports its link's device, not its mount's.
    id=$(bounded stat -L -c %d -- "$1" 2>/dev/null || true)
    [[ $id =~ ^[0-9]+$ ]] || id=$(bounded stat -L -f %d -- "$1" 2>/dev/null || true)
    if [[ $id =~ ^[0-9]+$ ]]; then printf 'dev:%s' "$id"; return 0; fi
    id=$(bounded findmnt -n -o TARGET -T "$1" 2>/dev/null || true)
    case "$id" in /*) printf 'mount:%s' "$id" ;; esac
}
under_vault() { case "$1" in "$VAULT"/*) return 0 ;; *) return 1 ;; esac; }
# The three functions below answer through a global: called in $(...), a cached
# answer would be lost with the subshell.
VAULT_FS_TYPE=""; VAULT_FS_TYPE_SET=false
vault_fs_type() {
    if [ "$VAULT_FS_TYPE_SET" != true ]; then VAULT_FS_TYPE=$(fs_type "$VAULT"); VAULT_FS_TYPE_SET=true; fi
}
VAULT_MOUNT_ID=""; VAULT_MOUNT_ID_SET=false
vault_mount_id() {
    if [ "$VAULT_MOUNT_ID_SET" != true ]; then VAULT_MOUNT_ID=$(mount_id "$VAULT"); VAULT_MOUNT_ID_SET=true; fi
}
# The vault root's own mount: same type, and the same mount identity when both
# sides can be probed.
on_vault_mount() {
    local type="$1" path="$2" path_id
    vault_fs_type
    [ "$type" = "$VAULT_FS_TYPE" ] || return 1
    vault_mount_id; path_id=$(mount_id "$path")
    [ -z "$VAULT_MOUNT_ID" ] || [ -z "$path_id" ] || [ "$VAULT_MOUNT_ID" = "$path_id" ]
}
SKIP_REASON=""
content_skip_reason() {
    local t="$1" reason="" prefix type size nul prefixes=()
    if [ -n "${CONTENT_SKIP[$t]+x}" ]; then SKIP_REASON="${CONTENT_SKIP[$t]}"; return 0; fi
    for prefix in "${ROW_REMOTE[@]:-}"; do
        [ -n "$prefix" ] && [ "$prefix" = "$t" ] && reason="row annotated (remote)"
    done
    if [ -z "$reason" ] && [ -n "${PARK_VERIFY_REMOTE_PREFIXES:-}" ]; then
        IFS=':' read -r -a prefixes <<< "$PARK_VERIFY_REMOTE_PREFIXES"
        for prefix in "${prefixes[@]}"; do
            prefix="${prefix%/}"
            [ -n "$prefix" ] || continue
            # A prefix covering the vault root says the vault is remote, not the path.
            if under_vault "$t"; then
                case "$VAULT" in "$prefix"|"$prefix"/*) continue ;; esac
            fi
            case "$t" in "$prefix"|"$prefix"/*) reason="remote prefix: $prefix"; break ;; esac
        done
    fi
    if [ -z "$reason" ]; then
        type=$(fs_type "$t")
        case " $REMOTE_FS_TYPES " in
            *" ${type%%.*} "*)
                if [ -n "$type" ]; then
                    # The vault's own mount: its files are read regardless.
                    if under_vault "$t" && on_vault_mount "$type" "$t"; then :; else reason="remote mount: $type"; fi
                fi ;;
        esac
    fi
    if [ -z "$reason" ]; then
        size=$(stat -c %s -- "$t" 2>/dev/null || stat -f %z -- "$t" 2>/dev/null || echo 0)
        [ "$((size))" -gt "$PARK_VERIFY_MAX_CONTENT_BYTES" ] \
            && reason="size $size bytes exceeds $PARK_VERIFY_MAX_CONTENT_BYTES"
    fi
    if [ -z "$reason" ]; then
        nul=$(head -c 8192 -- "$t" 2>/dev/null | tr -dc '\000' | wc -c)
        [ "$((nul))" -gt 0 ] && reason="binary content"
    fi
    CONTENT_SKIP[$t]="$reason"
    SKIP_REASON="$reason"
}
is_reference() {
    [ "${#VALID_REFERENCES[@]}" -gt 0 ] && grep -qxF -- "$1" <<< "$(printf '%s\n' "${VALID_REFERENCES[@]}")"
}
show_path() {
    case "$1" in
        "$VAULT"/*) printf '%s' "${1#"$VAULT"/}" ;;
        "$HOME"/*)  printf '~/%s' "${1#"$HOME"/}" ;;
        *)          printf '%s' "$1" ;;
    esac
}
for t in "${TOUCHED[@]:-}"; do
    [ -n "$t" ] && [ "$t" != "$LOG" ] && [ -f "$t" ] || continue
    is_nonlocal "$t" && continue
    is_reference "$t" && continue
    content_skip_reason "$t" || true   # keeps a failed probe from ending the run under set -e
    [ -n "$SKIP_REASON" ] && pass touched "existence-only ($SKIP_REASON): $(show_path "$t")"
done

# --- sync conflicted copies --------------------------------------------------
CONFLICT_TARGETS=("$LOG")
for t in "${TOUCHED[@]:-}"; do
    [ -n "$t" ] && [ "$t" != "$LOG" ] || continue
    is_nonlocal "$t" && continue
    is_reference "$t" && continue
    # A pipe or device is never a synced note, and reading one can block.
    if [ -e "$t" ] && [ ! -f "$t" ]; then continue; fi
    content_skip_reason "$t" || true
    case "$SKIP_REASON" in remote\ *|"row annotated (remote)") continue ;; esac
    CONFLICT_TARGETS+=("$t")
done
# With no candidate name beside any target there is nothing to compare, and the
# verdict does not depend on python3. A symlinked target or a folder that cannot
# be listed goes to the full check.
CONFLICT_CANDIDATES=0
declare -A CONFLICT_FOLDERS=()
for t in "${CONFLICT_TARGETS[@]}"; do
    if [ -L "$t" ]; then CONFLICT_CANDIDATES=1; break; fi
    folder=$(dirname -- "$t")
    [ -d "$folder" ] && [ -z "${CONFLICT_FOLDERS[$folder]+x}" ] || continue
    CONFLICT_FOLDERS[$folder]=1
    # The C locale keeps the match bytewise, so an undecodable name cannot hide a copy;
    # -H looks inside a folder that is itself a symlink.
    if ! hit=$(LC_ALL=C find -H "$folder" -maxdepth 1 \( -name '*.sync-conflict-*' -o -iname '*conflicted copy*' \) -print -quit 2>/dev/null) || [ -n "$hit" ]; then
        CONFLICT_CANDIDATES=1
        break
    fi
done
if [ "$CONFLICT_CANDIDATES" -eq 0 ]; then
    pass conflicts "no new sync conflicted copy beside the session log or a touched file"
elif CONFLICT_LINES=$(python3 -c 'import os, re, sys
from datetime import date, datetime, timedelta
# Only the forms sync tools write. Every name matched here must also match the shell filter above.
SYNCTHING = re.compile(r"(.+)(\.sync-conflict-\d{8}-\d{6}(?:-[A-Z0-9]+)?)((?:\..*)?)", re.S | re.A)
TEXT = r"(?:[^()]|\([^()]*\))*"   # may hold one level of brackets, as in "phone (2)"
OBSIDIAN = re.compile(r"(.+) (\((?:" + TEXT + "[\x27\u2019]s? )?conflicted copy(?: " + TEXT + r")?\))((?:\.[^()]*)?)",
                      re.S | re.I | re.A)
DAY = re.compile(r"(20\d\d)-?(\d\d)-?(\d\d)")

def split(name):
    # Live name and conflict marker(s); a copy of a copy leads back to the same live file.
    markers = ""
    while m := SYNCTHING.fullmatch(name) or OBSIDIAN.fullmatch(name):
        name, markers = m[1] + m[3], markers + m[2]
    return name, markers

def same_file(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False

def days(text):
    for m in DAY.finditer(text):
        try:
            yield date(*map(int, m.groups()))
        except ValueError:
            pass

count = int(sys.argv[1])
checked = {os.path.realpath(p) for p in sys.argv[2:2 + count]}
targets = sys.argv[2 + count:]
cutoff = min(days(os.path.basename(targets[0])), default=date.today()) - timedelta(days=7)
lines, seen, folders = [], set(), {}
paths = targets + [os.path.realpath(t) for t in targets if os.path.islink(t)]
real_folders = {folder: os.path.realpath(folder) for folder in {os.path.dirname(p) for p in paths}}
for path in paths:
    folder, name = os.path.split(path)
    folders.setdefault(real_folders[folder], (folder, {}))[1].setdefault(name, path)
for folder, live_names in folders.values():
    try:
        entries = sorted(os.listdir(folder))
    except (FileNotFoundError, NotADirectoryError):
        continue
    except OSError as exc:
        lines.append("REVIEW conflicts: cannot list %s: %s" % (folder, exc.strerror))
        continue
    for entry in entries:
        base, markers = split(entry)
        if not markers:
            continue
        if base not in live_names:
            # Another spelling of a touched file, as on a filesystem that ignores letter case.
            base = next((n for n in live_names if same_file(os.path.join(folder, base), os.path.join(folder, n))), None)
            if base is None:
                continue
        live, copy = live_names[base], os.path.join(folder, entry)
        real = os.path.realpath(copy)
        if real in seen or not os.path.isfile(copy):
            continue
        seen.add(real)
        stamps = list(days(markers))
        written = datetime.fromtimestamp(os.stat(copy).st_mtime).date()
        if real in checked:
            lines.append("INFO conflicts: copy already compared: " + copy)
        elif stamps and max(*stamps, written) < cutoff:
            lines.append("INFO conflicts: copy older than this session, not counted: " + copy)
        else:
            lines.append("FAIL conflicts: possible lost edit in %s: compare it with the live file %s and restore "
                         "anything missing, then rerun with --conflict-checked and that path" % (copy, live))
if all(line.startswith("INFO ") for line in lines):
    lines.append("PASS conflicts: no new sync conflicted copy beside the session log or a touched file")
sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8", "backslashreplace"))' \
    "${#CONFLICTS_CHECKED[@]}" ${CONFLICTS_CHECKED[@]+"${CONFLICTS_CHECKED[@]}"} "${CONFLICT_TARGETS[@]}"); then
    while IFS= read -r line; do
        echo "$line"
        case "$line" in
            FAIL\ *)   FAILS=$((FAILS+1)) ;;
            REVIEW\ *) REVIEWS=$((REVIEWS+1)) ;;
        esac
    done <<< "$CONFLICT_LINES"
else
    fail conflicts "check could not run"
fi

# --- separator tokens --------------------------------------------------------
SEP_TARGETS=("$LOG" "$VAULT/01 Now/This Week.md" "$VAULT/01 Now/Tickler.md")
for t in "${TOUCHED[@]:-}"; do [ -n "$t" ] && SEP_TARGETS+=("$t"); done
mapfile -t SEP_TARGETS < <(printf '%s\n' "${SEP_TARGETS[@]}" | awk '!seen[$0]++')
SEP_HITS=""
SEP_SCANNED=0
SEP_SKIPPED=0
for t in "${SEP_TARGETS[@]}"; do
    if is_nonlocal "$t"; then
        SEP_SKIPPED=$((SEP_SKIPPED + 1))
        continue
    fi
    if is_reference "$t"; then
        SEP_SKIPPED=$((SEP_SKIPPED + 1))
        continue
    fi
    if [ ! -f "$t" ]; then
        SEP_SKIPPED=$((SEP_SKIPPED + 1))
        continue
    fi
    if [ "$t" != "$LOG" ] && content_skip_reason "$t" && [ -n "$SKIP_REASON" ]; then
        SEP_SKIPPED=$((SEP_SKIPPED + 1))   # existence-only: announced above
        continue
    fi
    # Skill/command/script files legitimately QUOTE the separator token (park.md
    # documents the post-locked-edit grep; locked-edit.sh defines it). Same
    # carve-out the lint check below makes, and for the same reason: a file that
    # documents a marker is not a file that leaked one. locked-edit.sh only ever
    # writes planning files, so harness instruction/skill/command surfaces cannot
    # carry a real leak.
    case "$t" in
        */06\ Archive/OpenCairn/.Session\ Transcripts/*.md) SEP_SKIPPED=$((SEP_SKIPPED + 1)); continue ;; # verbatim transcript exports preserve source shell snippets
        */06\ Archive/OpenCairn/Panel\ Runs/*) SEP_SKIPPED=$((SEP_SKIPPED + 1)); continue ;; # immutable panel evidence preserves quoted source markers
        */07\ System/.Provenance/*.snapshot.*) SEP_SKIPPED=$((SEP_SKIPPED + 1)); continue ;; # immutable provenance snapshots preserve exact source bytes
        */.claude/*|*/.codex/AGENTS.md|*/.codex/skills/*|*/codex/AGENTS.md|*/codex/skills/*) SEP_SKIPPED=$((SEP_SKIPPED + 1)); continue ;;
    esac
    SEP_SCANNED=$((SEP_SCANNED + 1))
    # Match the leaked ARTEFACT, not the token. What locked-edit.sh can strand in
    # a file is its padded stdin delimiter alone on a line; a vault doc that
    # merely names the token in prose (this repo's own monitor log does, in the
    # very observations reporting this check's false FAILs) never produces one.
    # Anchoring here is what makes those hits unresolvable-by-construction, since
    # "fixing" them would mean editing an earlier session's record.
    h=$(grep -nE '^[[:space:]]*={4,}OPENCAIRN-LOCKED-EDIT-SEP={4,}[[:space:]]*$' "$t" 2>/dev/null | head -3 || true)
    [ -n "$h" ] && SEP_HITS="$SEP_HITS$t: $h; "
done
if [ -n "$SEP_HITS" ]; then
    fail separator "leftover locked-edit separator token(s): $SEP_HITS"
else
    pass separator "no leftover separator tokens ($SEP_SCANNED scanned, $SEP_SKIPPED skipped)"
fi

# --- lint on touched .md files ----------------------------------------------
# The PASS line counts touched .md files actually linted against those present
# but skipped (non-local, existence-only, carve-outs, outside the vault), so a
# clean run whose planning files were all skipped is visible as such.
LINT_HITS=""
LINT_SCANNED=0
LINT_SKIPPED=0
for t in "${TOUCHED[@]:-}"; do
    [ -n "$t" ] || continue
    case "$t" in *.md) ;; *) continue ;; esac
    if is_nonlocal "$t"; then LINT_SKIPPED=$((LINT_SKIPPED + 1)); continue; fi
    [ -f "$t" ] || continue
    if [ "$t" != "$LOG" ] && content_skip_reason "$t" && [ -n "$SKIP_REASON" ]; then   # existence-only
        LINT_SKIPPED=$((LINT_SKIPPED + 1)); continue
    fi
    case "$t" in                                      # skill/command/script files carry quoted checkbox templates - never lint them, in or out of the vault
        */06\ Archive/OpenCairn/.Session\ Transcripts/*.md) LINT_SKIPPED=$((LINT_SKIPPED + 1)); continue ;; # verbatim exports retain source formatting by design
        */07\ System/.Provenance/*.snapshot.*) LINT_SKIPPED=$((LINT_SKIPPED + 1)); continue ;; # immutable provenance snapshots retain exact source formatting
        */.claude/*|*/.codex/AGENTS.md|*/.codex/skills/*|*/codex/AGENTS.md|*/codex/skills/*) LINT_SKIPPED=$((LINT_SKIPPED + 1)); continue ;;
    esac
    case "$t" in "$VAULT"/*) ;; *) LINT_SKIPPED=$((LINT_SKIPPED + 1)); continue ;; esac   # lint vault content files only
    LINT_SCANNED=$((LINT_SCANNED + 1))
    # A real joined list is "textrun- [ ] next item". Two preceding characters are
    # never that: a backtick (prose quoting `- [ ]`, common in corrections entries
    # and skill-monitor observations whose whole subject IS checkbox syntax) and
    # "=" (Obsidian's highlight form, "==- [ ] item=="). Both were
    # flagged repeatedly against content the session never touched, and neither
    # can be "fixed" without corrupting the file.
    j=$({ grep -nE '[^[:space:]=`]- \[[ x]\]' "$t" || true; } | head -3 | python3 "$MASK_HITS" --file "$t" || echo '(line hidden: secret masking failed)')
    [ -n "$j" ] && LINT_HITS="$LINT_HITS$t joined-list: $j; "
    b=$(awk 'NF{n=0;next}{n++} n==3{print FNR": 3+ blank lines"; exit}' "$t" || true)
    [ -n "$b" ] && LINT_HITS="$LINT_HITS$t $b; "
done
if [ -n "$LINT_HITS" ]; then
    fail lint "$LINT_HITS"
else
    pass lint "touched .md files clean ($LINT_SCANNED linted, $LINT_SKIPPED skipped)"
fi

# --- closure greps per ident -------------------------------------------------
# Fixed-string ident match first (no regex injection), then unchecked-checkbox filter.
# Python slices Unicode code points; cut -c can split UTF-8 bytes even in a UTF-8 locale.
# The planning files are targets by default; touched hubs join them. Every
# candidate, default or touched, passes the content-read gate (see above): one
# under it is announced once and left out of the targets, so the "(N checked)"
# count is the number of files actually grepped. The INFO line is neither a
# pass nor a verdict.
CLOSURE_CANDIDATES=("$VAULT/01 Now/This Week.md" "$VAULT/01 Now/Tickler.md")
for t in "${TOUCHED[@]:-}"; do
    case "$t" in *"03 Projects/"*|*"04 Areas/"*) CLOSURE_CANDIDATES+=("$t") ;; esac
done
mapfile -t CLOSURE_CANDIDATES < <(printf '%s\n' "${CLOSURE_CANDIDATES[@]}" | awk '!seen[$0]++')
CLOSURE_TARGETS=()
for t in "${CLOSURE_CANDIDATES[@]}"; do
    [ -n "$t" ] && [ -f "$t" ] || continue
    is_nonlocal "$t" && continue
    if [ "$t" != "$LOG" ] && content_skip_reason "$t" && [ -n "$SKIP_REASON" ]; then
        [ "${#IDENTS[@]}" -gt 0 ] && echo "INFO closure: existence-only target not grepped: $(show_path "$t")"
        continue
    fi
    CLOSURE_TARGETS+=("$t")
done
for ident in "${IDENTS[@]:-}"; do
    [ -n "$ident" ] || continue
    HITS=""
    SOFT=""
    PRESENT=false
    for t in "${CLOSURE_TARGETS[@]:-}"; do
        is_nonlocal "$t" && continue
        [ -f "$t" ] || continue
        # Presence first, on any line: an ident found nowhere must not fall
        # through the unchecked-line filter into the same PASS as a real pass.
        grep -q -i -F -- "$ident" "$t" && PRESENT=true
        h=$(grep -n -i -F -- "$ident" "$t" | grep -E '^[0-9]+:[[:space:]]*-[[:space:]]*\[ \]' || true)
        [ -n "$h" ] || continue
        # Classify where the ident sits, then excerpt. A line takes its strongest
        # occurrence; one the classifier cannot locate stays "text".
        # A missing or broken encoder must not erase a real unchecked match.
        # Classify the real line, then mask likely secrets: this report reaches transcripts and briefs.
        if ! h=$(printf '%s\n' "$h" | python3 -c 'import re, runpy, sys
ident, source, script = sys.argv[1:]
mask_record = runpy.run_path(script)["mask_record"]
pattern = re.compile(re.escape(ident), re.IGNORECASE)
rank = {"word-part": 0, "link-target": 1, "link": 2, "text": 3}
def word_char(c):
    return c.isascii() and c.isalnum()
for raw in sys.stdin.buffer:
    line = raw.decode("utf-8", errors="surrogateescape").rstrip("\n")
    body = line.partition(":")[2]
    kinds = ["text"] * len(body)
    for m in re.finditer(r"\[\[([^\]]*)\]\]", body):
        a, b = m.span(1)
        bar = m.group(1).find("|")
        cut = a + bar + 1 if bar >= 0 else a + m.group(1).rfind("/") + 1
        kinds[a:cut] = ["link-target"] * (cut - a)
        if bar < 0:
            kinds[cut:b] = ["link"] * (b - cut)
    for m in re.finditer(r"\]\(([^)]*)\)", body):
        a, b = m.span(1)
        kinds[a:b] = ["link-target"] * (b - a)
    best = None
    for m in pattern.finditer(body):
        a, b = m.span()
        # Mid-word only when the match continues a run of its own kind: a
        # letter after a letter, a digit after a digit. A digit ident after
        # letters ("INV" + "20417") is a complete token and stays countable.
        if (a and word_char(body[a - 1]) and word_char(ident[0])
                and body[a - 1].isdigit() == ident[0].isdigit()):
            kind = "word-part"
        else:
            kind = max(set(kinds[a:b]), key=rank.get)
        if best is None or rank[kind] > rank[best]:
            best = kind
    shown = mask_record(line, source).encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")[:100]
    sys.stdout.buffer.write(((best or "text") + "\t" + shown + "\n").encode("utf-8"))' "$ident" "$t" "$MASK_HITS"); then
            fail closure "UTF-8 excerpt conversion or secret masking failed for $t"
            echo "RESULT: FAIL ($FAILS fail, $REVIEWS review)"
            exit 1
        fi
        hard=""; soft=""
        while IFS=$'\t' read -r kind excerpt; do
            case "$kind" in
                text|link) hard="$hard[$kind] $excerpt " ;;
                *)         soft="$soft[$kind] $excerpt " ;;
            esac
        done <<< "$h"
        [ -n "$hard" ] && HITS="$HITS$t -> $hard; "
        [ -n "$soft" ] && SOFT="$SOFT$t -> $soft; "
    done
    [ -n "$SOFT" ] && SOFT=" not counted (hidden link target or mid-word): $SOFT"
    if [ "$PRESENT" != true ]; then
        na closure "ident '$ident' absent from every planning file (${#CLOSURE_TARGETS[@]} checked)"
    elif [ -n "$HITS" ]; then
        review closure "ident '$ident' has unchecked matches: $HITS$SOFT"
    elif [ -n "$SOFT" ]; then
        pass closure "ident '$ident': no unchecked [ ] text or link match in ${#CLOSURE_TARGETS[@]} planning file(s);$SOFT"
    else
        pass closure "ident '$ident': no unchecked [ ] match in ${#CLOSURE_TARGETS[@]} planning file(s)"
    fi
done
[ "${#IDENTS[@]}" -eq 0 ] && pass closure "no idents supplied (nothing completed to grep)"

# --- backfill coverage -------------------------------------------------------
# Computed by the coverage helper above; printed here to keep the report order.
for line in ${COVERAGE_LINES[@]+"${COVERAGE_LINES[@]}"}; do
    echo "$line"
    case "$line" in
        FAIL\ *)   FAILS=$((FAILS+1)) ;;
        REVIEW\ *) REVIEWS=$((REVIEWS+1)) ;;
    esac
done

# --- final search receipts ---------------------------------------------------
# Opt-in. A helper that cannot run is a FAIL, never a silent pass.
if [ "${#SEARCH_DIRS[@]}" -gt 0 ]; then
    if SEARCH_LINES=$(python3 -c 'import json, re, sys
from pathlib import Path
SUFFIX = ".receipt"
LEGACY = {"phase", "match_mode", "exit_status"}
EXTENDED = LEGACY | {"scope_sha256", "stdout_sha256", "stderr_sha256", "records"}
CURRENT = EXTENDED | {"command_sha256"}

def parse_header(head):
    # Each header value is a single token. Content integrity belongs to park-search-compare.py.
    fields = {}
    for line in head.split("\n"):
        key, sep, value = line.partition(": ")
        if not sep or key in fields or not re.fullmatch(r"[^\s:\0]+", value):
            return None
        fields[key] = value
    return fields if fields.keys() in (LEGACY, EXTENDED, CURRENT) else None

needles, problems = {}, []
initial, final = {}, {}
for arg in sys.argv[1:]:
    root = Path(arg)
    if not root.is_dir():
        problems.append("receipt directory not found: " + arg)
        continue
    found = sorted(p for p in root.rglob("*" + SUFFIX) if p.is_file())
    if not found:
        problems.append("no search receipts under " + arg)
    for path in found:
        # The needle is the last field and runs to the end of the record.
        head, sep, needle = path.read_bytes().decode("utf-8", "backslashreplace").partition("\nneedle: ")
        fields = parse_header(head)
        needle = needle[:-1] if needle.endswith("\n") else needle
        if not sep or not needle or fields is None:
            problems.append("malformed search receipt: " + str(path))
            continue
        usable = (fields["phase"] == "final" and fields["exit_status"] in ("0", "1")
                  and Path(str(path)[:-len(SUFFIX)]).is_file())
        key = (needle.casefold(), fields["match_mode"])
        entry = needles.setdefault(key, [needle, False])
        if "scope_sha256" in fields:
            scope, command = fields["scope_sha256"], fields.get("command_sha256")
            if not all(re.fullmatch(r"[0-9a-f]{64}", d) for d in (scope, command) if d is not None):
                problems.append("malformed search scope: " + str(path))
            elif usable:
                final.setdefault(key, []).append((scope, needle, command))
            elif fields["phase"] == "initial" and fields["exit_status"] in ("0", "1"):
                initial.setdefault((key, scope), []).append((needle, command))
        entry[1] = entry[1] or usable
lines = ["FAIL searches: " + problem for problem in problems]
lines += ["FAIL searches: no final receipt with exit status 0 or 1 for needle %s [%s]"
          % (json.dumps(needle, ensure_ascii=False), mode)
          for (_, mode), (needle, usable) in sorted(needles.items()) if not usable]
ASCII_LOWER = {c: c + 32 for c in range(65, 91)}
for (key, scope), searches in sorted(initial.items()):
    finals = final.get(key, [])
    if not needles[key][1] or any(scope == other for other, _, _ in finals):
        continue
    for needle, command in searches:
        # ASCII capitals only: lower() and casefold() equate strings the search keeps apart.
        if command and any(command == other and needle.translate(ASCII_LOWER) == typed.translate(ASCII_LOWER)
                           for _, typed, other in finals):
            continue
        lines.append("FAIL searches: no usable final with scope %s for needle %s [%s]; "
                     "repeat the first search unchanged, capitals included"
                     % (scope, json.dumps(needle, ensure_ascii=False), key[1]))
if not lines:
    lines = ["PASS searches: %d searched needle(s) each have a final receipt" % len(needles)]
sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8", "backslashreplace"))' "${SEARCH_DIRS[@]}"); then
        while IFS= read -r line; do
            echo "$line"
            case "$line" in FAIL\ *) FAILS=$((FAILS+1)) ;; esac
        done <<< "$SEARCH_LINES"
    else
        fail searches "receipt check could not run"
    fi
    if COPY_LINES=$(python3 "$(dirname "${BASH_SOURCE[0]}")/park-search-compare.py" --readable "${SEARCH_DIRS[@]}"); then
        while IFS= read -r line; do
            [ -n "$line" ] && echo "$line"
            case "$line" in REVIEW\ *) REVIEWS=$((REVIEWS+1)) ;; esac
        done <<< "$COPY_LINES"
        # A companion that prints nothing wrote no copy; say so.
        [ -n "$COPY_LINES" ] || review "readable copy" "park-search-compare.py reported none"
    else
        review "readable copy" "park-search-compare.py could not write them"
    fi
fi

# --- result ------------------------------------------------------------------
# The N/A count rides on the RESULT line so an all-N/A closure run is visible.
NA_NOTE=""; [ "$NAS" -gt 0 ] && NA_NOTE=", $NAS N/A"
if [ "$FAILS" -gt 0 ]; then
    echo "RESULT: FAIL ($FAILS fail, $REVIEWS review$NA_NOTE)"
    exit 1
elif [ "$REVIEWS" -gt 0 ]; then
    echo "RESULT: REVIEW ($REVIEWS item(s) need caller triage$NA_NOTE)"
elif [ "$NAS" -gt 0 ]; then
    echo "RESULT: PASS ($NAS N/A)"
else
    echo "RESULT: PASS"
fi
exit 0
