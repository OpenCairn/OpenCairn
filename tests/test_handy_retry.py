"""Replay deterministic decoder failure through the distributed Handy CLIs."""

import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import wave

import pytest

ROOT = Path(__file__).parents[1]
SOURCE = ROOT / ".claude/scripts/handy-gguf.py"
BUNDLE = ROOT / "codex/skills/transcribe/scripts/handy_gguf.py"
RATE = 16000

# The decoder cannot finish a long chunk. Its text identifies the exact
# audio it received, so timestamps alone cannot hide lost or repeated bytes.
DECODER = """#!/usr/bin/env python3
import hashlib, json, os, sys, wave
with wave.open(sys.argv[sys.argv.index('--transcribe-file') + 1]) as wav:
    frames = wav.getnframes()
    digest = hashlib.sha256(wav.readframes(frames)).hexdigest()
with open(os.environ['TRACE'], 'a') as log:
    print(frames, digest, file=log)
if frames >= int(os.environ['FAIL_AT']):
    sys.exit(1)
print(json.dumps(dict(model=sys.argv[sys.argv.index('--model') + 1],
                      bound_backend='cpu', text=digest, audio_secs=frames/16000,
                      transcribe_ms=[1])))
"""


def test_distributed_adapter_matches_source():
    assert SOURCE.read_bytes() == BUNDLE.read_bytes(), (
        f"Copy {SOURCE.relative_to(ROOT)} to {BUNDLE.relative_to(ROOT)} before shipping"
    )


@pytest.mark.parametrize("fail_at", [31, 10, 0], ids=["healthy", "recoverable", "permanent"])
def test_retry_partition(tmp_path, fail_at):
    audio = random.Random(0).randbytes(26 * RATE * 2)
    source = tmp_path / "audio.wav"
    with wave.open(str(source), "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes(audio)
    decoder = tmp_path / "decoder"
    decoder.write_text(DECODER)
    decoder.chmod(0o755)
    output = tmp_path / "result.json"
    trace = tmp_path / "attempts"
    result = subprocess.run(
        [sys.executable, str(SOURCE), str(source), str(output),
         "--handy", str(decoder), "--allow-cpu"],
        env={**os.environ, "TMPDIR": str(tmp_path), "TRACE": str(trace),
             "FAIL_AT": str(fail_at * RATE)},
        timeout=20, capture_output=True, text=True,
    )
    assert trace.exists(), result.stderr

    # A transition consumes one pending interval. Success emits it, failure
    # partitions it, and an unsplittable failure must abort without a result.
    pending = [(0, len(audio) // 2)]
    emitted = []
    aborted = False
    attempts = trace.read_text().splitlines()
    for i, row in enumerate(attempts):
        assert pending and not aborted, "decoder called after a terminal state"
        start, end = pending.pop()
        size = end - start
        digest = hashlib.sha256(audio[2 * start:2 * end]).hexdigest()
        assert row == f"{size} {digest}"
        if size < fail_at * RATE:
            emitted.append({"start": start / RATE, "end": end / RATE, "text": digest})
        elif size < 10 * RATE:
            aborted = True
        else:
            assert i + 1 < len(attempts), "decoder failed on a splittable chunk without retry"
            cut = start + int(attempts[i + 1].split()[0])
            assert start < cut < end, "retry must shrink the failed chunk"
            pending.extend([(cut, end), (start, cut)])

    if aborted:
        assert fail_at == 0 and result.returncode != 0 and not output.exists()
    else:
        assert not pending and result.returncode == 0, result.stderr
        assert json.loads(output.read_text())["segments"] == emitted
