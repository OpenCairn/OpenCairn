#!/usr/bin/env python3
"""Compare two LIVE SEARCH captures offline. Exit 0 equal, 1 changed, 2 inconclusive.

Use the original stdout/stderr files and their capture-time .receipt sidecars.
The first capture is the initial search or an earlier final one, the second a final.
Hits are compared as whole path, line and text records in any order.
The sidecars are trusted observations, not signatures or proof of enumeration.
Legacy colon-only output, LF in paths and non-line output are unsupported.

Each compared raw output also gets a bounded UTF-8 "<raw output>.readable.txt"
for readers that cannot open NUL-separated or very long lines. Evidence stays in
the raw files. "--readable DIR..." instead writes that copy for every raw output
with a receipt under DIR and prints park-verify.sh report lines.
"""
import argparse
from collections import Counter
from hashlib import sha256
import os
from pathlib import Path
import re
import sys
import tempfile


RECEIPT = re.compile(
    rb"phase: (initial|final)\nmatch_mode: (fixed|phrase|word)\nexit_status: ([01])\n"
    rb"scope_sha256: ([a-f0-9]{64})\n(?:command_sha256: [a-f0-9]{64}\n)?stdout_sha256: ([a-f0-9]{64})\n"
    rb"stderr_sha256: ([a-f0-9]{64})\nrecords: ([0-9]+)\nneedle: ([^\n\0]+)\n"
)
COPY_MARK = "# Readable copy of a raw search output"
COPY_LINE, COPY_BYTES = 400, 200_000
CONTROL = re.compile("[\0-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")


def readable(raw):
    """Write the bounded text copy beside raw and return its path."""
    copy = Path(str(raw) + ".readable.txt")
    if copy.is_symlink() or copy.exists():
        with copy.open("rb") as stream:
            if copy.is_symlink() or stream.read(len(COPY_MARK)) != COPY_MARK.encode():
                raise OSError(f"{copy} exists and is not a readable copy")
    digest, body, room, hidden = sha256(), [], COPY_BYTES - 1000, 0
    with raw.open("rb") as stream:
        for record in stream:
            digest.update(record)
            if hidden:
                hidden += 1
                continue
            text = record.removesuffix(b"\n").replace(b"\0", b"\t").decode("utf-8", "backslashreplace")
            line = CONTROL.sub(lambda m: f"\\x{ord(m[0]):02x}", text[:COPY_LINE])[:COPY_LINE]
            if len(text) > COPY_LINE:
                line += f" [line cut: {len(text)} characters in all]"
            line = (line + "\n").encode()
            room -= len(line)
            if room < 0:
                hidden = 1
            else:
                body.append(line)
    head = (f"{COPY_MARK} (sha256 {digest.hexdigest()}): path, tab, line:text. "
            f"Lines cut at {COPY_LINE} characters, control bytes shown as \\x.\n")
    tail = f"[{hidden} more lines]\n" if hidden else ""
    handle, temporary = tempfile.mkstemp(dir=copy.parent, prefix=".readable-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(head.encode() + b"".join(body) + tail.encode())
        os.replace(temporary, copy)
    except OSError:
        os.unlink(temporary)
        raise
    return copy


def readable_directories(names):
    raws = {Path(str(path)[:-len(".receipt")]) for name in names for path in Path(name).rglob("*.receipt")}
    for raw in sorted(raw for raw in raws if raw.is_file()):
        try:
            print(f"INFO readable copy: {readable(raw)}")
        except OSError as exc:
            print(f"REVIEW readable copy: none for {raw}: {exc}")
    return 0


def load(out, err, *phases):
    sidecar = Path(str(out) + ".receipt")
    for path in (out, err, sidecar):
        if not path.is_file():
            raise ValueError(f"missing regular file {path!r}")
    match = RECEIPT.fullmatch(sidecar.read_bytes())
    if not match or match[1] not in phases:
        raise ValueError(f"invalid, failed or wrong-phase receipt {sidecar!r}")
    _, mode, status, scope, out_hash, err_hash, count, needle = match.groups()
    with err.open("rb") as diagnostics:
        if diagnostics.read(1) or err_hash != sha256(b"").hexdigest().encode():
            raise ValueError(f"stderr must be empty for {out!r}")

    hits = Counter()
    digest = sha256()
    with out.open("rb") as stream:
        for number, record in enumerate(stream, 1):
            if not re.fullmatch(rb"\./[^\0\n]+\0[1-9][0-9]*:[^\0\n]*\n", record):
                raise ValueError(f"unsupported or partial record {number} in {out!r}")
            digest.update(record)
            hits[record] += 1
    if digest.hexdigest().encode() != out_hash or sum(hits.values()) != int(count):
        raise ValueError(f"stdout digest or record count mismatch for {out!r}")
    if bool(hits) != (status == b"0"):
        raise ValueError(f"exit status disagrees with hits in {out!r}")
    return (scope, needle, mode), hits


def report(label, delta):
    for record, copies in sorted(delta.items()):
        path, tail = record[:-1].split(b"\0")
        line, text = tail.split(b":", 1)
        preview = repr(text) if len(text) <= 160 else (
            f"{text[:96]!r} ... {text[-64:]!r} ({len(text)} bytes, sha256={sha256(text).hexdigest()})")
        print(f"{label} {copies}x {path!r}:{line.decode()} {preview}")


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if sys.argv[1:2] == ["--readable"]:
        return readable_directories(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("initial_out", "initial_err", "final_out", "final_err"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        before, initial = load(args.initial_out, args.initial_err, b"initial", b"final")
        after, final = load(args.final_out, args.final_err, b"final")
        if before != after:
            raise ValueError("cwd, argv, needle or match mode differs")
        streams = [path.stat() for path in vars(args).values()]
        if len({(s.st_dev, s.st_ino) for s in streams}) != len(streams):
            raise ValueError("need distinct raw streams")
    except (OSError, ValueError) as exc:
        print(f"inconclusive: {exc}", file=sys.stderr)
        return 2
    if initial == final:
        print(f"equal: {sum(initial.values())} records")
    else:
        report("removed", initial - final)
        report("added", final - initial)
    for raw in (args.initial_out, args.final_out):
        try:
            print(f"readable copy: {readable(raw)}")
        except OSError as exc:
            print(f"no readable copy of {raw}: {exc}", file=sys.stderr)
    return int(initial != final)


if __name__ == "__main__":
    sys.exit(main())
