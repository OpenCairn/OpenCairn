#!/usr/bin/env python3
"""Compare two LIVE SEARCH captures offline. Exit 0 equal, 1 changed, 2 inconclusive.

Use the original stdout/stderr files and their capture-time .receipt sidecars.
The sidecars are trusted observations, not signatures or proof of enumeration.
Legacy colon-only output, LF in paths and non-line output are unsupported.
"""
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
import sys


RECEIPT = re.compile(
    rb"phase: (initial|final)\nmatch_mode: (fixed|phrase|word)\nexit_status: ([01])\n"
    rb"scope_sha256: ([a-f0-9]{64})\nstdout_sha256: ([a-f0-9]{64})\n"
    rb"stderr_sha256: ([a-f0-9]{64})\nrecords: ([0-9]+)\nneedle: ([^\n\0]+)\n"
)


def load(out, err, phase):
    sidecar = Path(str(out) + ".receipt")
    for path in (out, err, sidecar):
        if not path.is_file():
            raise ValueError(f"missing regular file {path!r}")
    match = RECEIPT.fullmatch(sidecar.read_bytes())
    if not match or match[1] != phase:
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
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("initial_out", "initial_err", "final_out", "final_err"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        before, initial = load(args.initial_out, args.initial_err, b"initial")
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
        return 0
    report("removed", initial - final)
    report("added", final - initial)
    return 1


if __name__ == "__main__":
    sys.exit(main())
