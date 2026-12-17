"""Check PCM delivery and decoder timing at both Handy CLI boundaries."""

import hashlib
import json
import math
import os
from pathlib import Path
import random
import subprocess
import sys
import wave

import pytest

ROOT = Path(__file__).resolve().parents[1]
RATE = 16000
DECODER = """#!/usr/bin/env python3
import hashlib, json, os, sys, wave
from pathlib import Path
with open(os.environ['TRACE'], 'a') as log:
    path = Path(sys.argv[sys.argv.index('--transcribe-file') + 1])
    print(path.stem, end=' ', file=log, flush=True)
    with wave.open(str(path)) as wav:
        pcm = wav.readframes(wav.getnframes())
    frames = len(pcm) // 2
    digest = hashlib.sha256(pcm).hexdigest()
    print(frames, digest, file=log)
if os.environ['SPLIT'] and path.stem == '0000':
    sys.exit(1)
row = dict(model=sys.argv[sys.argv.index('--model') + 1], bound_backend='cpu',
           text=digest, audio_secs=frames/16000, transcribe_ms=[1])
for key, value in json.loads(os.environ['TIMINGS']).get(path.stem, {}).items():
    if value == 'omit':
        del row[key]
    else:
        row[key] = value
print(json.dumps(row))
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture(params=[".claude/scripts/handy-gguf.py",
                        "codex/skills/transcribe/scripts/handy_gguf.py"],
                ids=["claude", "codex"])
def adapter(request):
    return ROOT / request.param


def invoke(adapter, tmp_path, frames, *, cut=0, extra=False, split=False, existing=False,
           timings=None):
    audio = random.Random(0).randbytes(frames * 2)
    source = tmp_path / "input.wav"
    with wave.open(str(source), "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes(audio)
    if extra:
        # Insert a padded RIFF chunk before the format and data chunks.
        data = source.read_bytes()
        chunk = b"JUNK\x03\0\0\0abc\0"
        size = len(data) - 8 + len(chunk)
        source.write_bytes(b"RIFF" + size.to_bytes(4, "little") + data[8:12] + chunk + data[12:])
    if cut:
        source.write_bytes(source.read_bytes()[:-cut])
    before = sha(source.read_bytes())
    with wave.open(str(source)) as wav:
        assert wav.getnframes() == frames
        assert wav.readframes(frames) == audio[:len(audio) - cut]

    decoder = tmp_path / "decoder"
    decoder.write_text(DECODER)
    decoder.chmod(0o755)
    output = tmp_path / "result.json"
    if existing:
        output.write_bytes(b"previous result")
    trace = tmp_path / "attempts"
    result = subprocess.run(
        [sys.executable, str(adapter), str(source), str(output),
         "--allow-cpu", "--handy", str(decoder)],
        env={**os.environ, "TMPDIR": str(tmp_path), "TRACE": str(trace),
             "SPLIT": "yes" if split else "", "TIMINGS": json.dumps(timings or {})},
        capture_output=True, text=True, timeout=20,
    )
    assert sha(source.read_bytes()) == before
    return result, output, trace, audio


def read_transcript(output):
    def finite(token):
        value = float(token)
        assert math.isfinite(value), token
        return value

    return json.loads(output.read_text(), parse_constant=finite, parse_float=finite)


@pytest.mark.parametrize("frames,cut,existing", [
    (32000, 2, False),
    (32000, 1, False),
    (32000, 32000, False),
    (32000, 64000, False),
    (0, 0, False),
    (32000, 0, True),
    (32000, 32000, True),
], ids=["frame", "byte", "half", "missing", "empty", "existing", "existing-short"])
def test_reject_input(adapter, tmp_path, frames, cut, existing):
    result, output, trace, _ = invoke(adapter, tmp_path, frames, cut=cut, existing=existing)
    assert result.returncode != 0
    assert not result.stdout
    assert not trace.exists()
    assert not list(tmp_path.glob("handy-gguf-*"))
    if existing:
        assert "Output already exists" in result.stderr
        assert output.read_bytes() == b"previous result"
    else:
        assert not output.exists()
        if cut:
            assert "Truncated WAV: expected 32000 frames (64000 bytes)" in result.stderr
            assert f"read {64000 - cut} bytes" in result.stderr
        else:
            assert "Input WAV is empty" in result.stderr


@pytest.mark.parametrize("frames,extra,split", [
    (2 * RATE, False, False),
    (RATE, False, False),
    (RATE + 1, True, False),
    (12 * RATE + 7, False, True),
    (30 * RATE + 1, False, False),
], ids=["intact", "short", "extra", "split", "multi"])
def test_complete_input(adapter, tmp_path, frames, extra, split):
    result, output, trace, audio = invoke(adapter, tmp_path, frames, extra=extra, split=split)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(output)
    assert not result.stderr
    transcript = read_transcript(output)
    meta = transcript["engine_metadata"]
    assert meta["duration_seconds"] == frames / RATE
    assert meta["audio_sha256"] == sha(audio)
    calls = trace.read_text().splitlines()
    if split:
        assert calls.pop(0) == f"0000 {frames} {sha(audio)}"
        labels = ["0000a", "0000b"]
    else:
        labels = ["0000", "0001"] if frames > 30 * RATE else ["0000"]
    assert [line.split()[0] for line in calls] == labels
    assert meta["inference_seconds"] == len(labels) / 1000
    start = 0
    for line, segment in zip(calls, transcript["segments"], strict=True):
        label, count, digest = line.split()
        end = start + int(count)
        assert start < end <= frames
        assert digest == sha(audio[2 * start:2 * end])
        assert segment == {"start": start / RATE, "end": end / RATE, "text": digest}
        assert (Path(meta["diagnostics"]) / f"{label}.log").is_file()
        start = end
    assert start == frames


@pytest.mark.parametrize("field,value", [
    ("audio_secs", "omit"),
    ("audio_secs", None),
    ("audio_secs", "1"),
    ("audio_secs", True),
    ("audio_secs", math.nan),
    ("audio_secs", math.inf),
    ("audio_secs", -math.inf),
    pytest.param("audio_secs", 10**400, id="oversized-duration"),
    ("audio_secs", 1.101),
    ("transcribe_ms", "omit"),
    ("transcribe_ms", None),
    ("transcribe_ms", 1),
    ("transcribe_ms", {}),
    ("transcribe_ms", []),
    ("transcribe_ms", [None]),
    ("transcribe_ms", ["1"]),
    ("transcribe_ms", [False]),
    ("transcribe_ms", [math.nan]),
    ("transcribe_ms", [math.inf]),
    ("transcribe_ms", [-math.inf]),
    ("transcribe_ms", [-1]),
    pytest.param("transcribe_ms", [10**310], id="oversized-ms"),
])
def test_bad_timing(adapter, tmp_path, field, value):
    result, output, trace, _ = invoke(adapter, tmp_path, RATE, timings={"0000": {field: value}})
    assert result.returncode != 0
    assert not result.stdout and not output.exists()
    assert field in result.stderr and "chunk 0000" in result.stderr
    assert [line.split()[0] for line in trace.read_text().splitlines()] == ["0000"]


@pytest.mark.parametrize("duration", [0, -0.01, False])
def test_nonpositive_within_tolerance(adapter, tmp_path, duration):
    result, output, _, _ = invoke(adapter, tmp_path, RATE // 20,
                                  timings={"0000": {"audio_secs": duration}})
    assert result.returncode != 0
    assert not result.stdout and not output.exists()
    assert "audio_secs" in result.stderr and "chunk 0000" in result.stderr


@pytest.mark.parametrize("timings,diagnostic", [
    ({"0001": {"transcribe_ms": [-1]}}, "transcribe_ms"),
    ({"0001": {"audio_secs": math.nan}}, "audio_secs"),
    ({"0000": {"transcribe_ms": [1e308]}, "0001": {"transcribe_ms": [1e308]}},
     "total"),
], ids=["negative", "nan", "overflow"])
def test_bad_final_timing(adapter, tmp_path, timings, diagnostic):
    result, output, trace, _ = invoke(adapter, tmp_path, 30 * RATE + 1, timings=timings)
    assert [line.split()[0] for line in trace.read_text().splitlines()] == ["0000", "0001"]
    assert result.returncode != 0
    assert not result.stdout and not output.exists()
    assert diagnostic in result.stderr and "chunk 0001" in result.stderr


@pytest.mark.parametrize("duration,elapsed", [(0.95, 0), (1, 2.5), (1.099, 1e308)])
def test_valid_timing(adapter, tmp_path, duration, elapsed):
    timings = {"0000": {"audio_secs": duration, "transcribe_ms": [elapsed]}}
    result, output, _, _ = invoke(adapter, tmp_path, RATE, timings=timings)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(output)
    transcript = read_transcript(output)
    assert transcript["segments"][0]["end"] == 1
    assert transcript["engine_metadata"]["inference_seconds"] == elapsed / 1000
