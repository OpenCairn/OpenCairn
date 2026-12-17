#!/usr/bin/env python3
"""Transcribe a 16kHz mono PCM WAV through installed Handy into timed chunks.

Output and diagnostics must be scratch paths outside the vault. Chunk bounds
are approximate; run WhisperX alignment before presenting word timestamps.

A chunk on which Handy fails or times out is split at its quietest point in its
middle third and each half retried; a chunk shorter than 2 * MIN_SPLIT_SECONDS
is not split again and fails. A decoder stuck repeating itself until the token
cap fails the same way on the same audio, so a plain retry would not help; other
failures (timeouts, GPU contention) are split too. Split chunks are listed in
the output.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np

MODEL = 'handy-computer/parakeet-tdt-0.6b-v3-gguf/parakeet-tdt-0.6b-v3-Q8_0.gguf'
MIN_SPLIT_SECONDS = 5


def valid_timing(value):
    # Exclude booleans and bound large JSON integers before float arithmetic.
    return type(value) in (int, float) and 0 <= value <= sys.float_info.max


def chunk_bounds(audio, rate=16000):
    """Partition all samples; choose a quiet 200ms window near each 30s bound."""
    bounds = [0]
    start = 0
    while len(audio) - start > 30 * rate:
        candidates = np.arange(start + 25 * rate, start + 30 * rate - 3200, 1600)
        end = int(min(candidates, key=lambda a: float(np.mean(
            audio[a:a + 3200].astype(float) ** 2)))) + 1600
        bounds.append(end)
        start = end
    bounds.append(len(audio))
    return list(zip(bounds, bounds[1:]))


def quiet_split(audio, a, b, rate=16000):
    """Quietest 200ms window in the middle third of [a, b); returns its centre."""
    candidates = np.arange(a + (b - a) // 3, b - (b - a) // 3 - 3200, 1600)
    return int(min(candidates, key=lambda x: float(np.mean(
        audio[x:x + 3200].astype(float) ** 2)))) + 1600


def transcribe(wav_path, output, handy='handy', model=MODEL, allow_cpu=False):
    output = Path(output)
    if output.exists():
        raise ValueError('Output already exists; choose a fresh scratch path')
    with wave.open(str(wav_path)) as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getcomptype()) != (16000, 1, 2, 'NONE'):
            raise ValueError('Input must be uncompressed 16kHz mono signed 16-bit PCM WAV')
        frames = wav.getnframes()
        expected = frames * wav.getsampwidth()
        pcm = wav.readframes(frames)
        if len(pcm) != expected:
            raise ValueError(f'Truncated WAV: expected {frames} frames ({expected} bytes), '
                             f'read {len(pcm)} bytes')
        audio = np.frombuffer(pcm, dtype='<i2')
    if not len(audio):
        raise ValueError('Input WAV is empty')
    scratch = Path(tempfile.mkdtemp(prefix='handy-gguf-'))
    segments = []
    inference_ms = 0.0
    backends = set()
    started = time.monotonic()
    split = []

    def run(label, a, b):
        nonlocal inference_ms
        path = scratch / f'{label}.wav'
        with wave.open(str(path), 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(audio[a:b].tobytes())
        try:
            result = subprocess.run(
                [handy, '--transcribe-file', str(path), '--model', model, '--json'],
                capture_output=True, text=True, timeout=120,
            )
            failed = result.returncode != 0
            (scratch / f'{label}.log').write_text(result.stderr)
            (scratch / f'{label}.jsonl').write_text(result.stdout)
        except subprocess.TimeoutExpired:
            failed = True
            (scratch / f'{label}.log').write_text('timed out after 120s\n')
        if failed:
            if (b - a) / 16000 < 2 * MIN_SPLIT_SECONDS:
                raise RuntimeError(f'Handy failed on chunk {label}, too short to split further; see {scratch}')
            m = quiet_split(audio, a, b)
            split.append({'chunk': label, 'start': a / 16000, 'end': b / 16000, 'at': m / 16000})
            run(label + 'a', a, m)
            run(label + 'b', m, b)
            return
        lines = [line for line in result.stdout.splitlines() if line.strip().startswith('{')]
        try:
            row = json.loads(lines[-1])
        except (IndexError, ValueError) as exc:
            raise RuntimeError(f'Invalid decoder JSON on chunk {label}; see {scratch}') from exc
        backend = row.get('bound_backend', '')
        gpu_bound = any(kind in backend.lower() for kind in ('vulkan', 'metal', 'cuda'))
        if not gpu_bound and not (allow_cpu and backend.lower() == 'cpu'):
            raise RuntimeError(f'No verified GPU binding ({backend!r}); see {scratch}. '
                               'Use --allow-cpu only for a deliberate CPU run.')
        if row.get('model') != model or not isinstance(row.get('text'), str):
            raise RuntimeError(f'Unexpected model/output on chunk {label}; see {scratch}')
        duration = row.get('audio_secs')
        if not valid_timing(duration) or duration == 0:
            raise RuntimeError(f'Invalid audio_secs on chunk {label}; see {scratch}')
        if abs(duration - (b - a) / 16000) > 0.1:
            raise RuntimeError(f'Audio duration mismatch (audio_secs) on chunk {label}; see {scratch}')
        times = row.get('transcribe_ms')
        if not isinstance(times, list) or not times or not valid_timing(times[0]):
            raise RuntimeError(f'Invalid transcribe_ms on chunk {label}; see {scratch}')
        total = inference_ms + times[0]
        if not math.isfinite(total):
            raise RuntimeError(f'Non-finite transcribe_ms total on chunk {label}; see {scratch}')
        inference_ms = total
        backends.add(backend)
        segments.append({'start': a / 16000, 'end': b / 16000, 'text': row['text']})

    for i, (a, b) in enumerate(chunk_bounds(audio)):
        run(f'{i:04d}', a, b)
    result = {
        'segments': segments, 'language': 'en', 'model': model,
        'engine_metadata': {
            'backend': sorted(backends), 'duration_seconds': len(audio) / 16000,
            'audio_sha256': hashlib.sha256(audio.tobytes()).hexdigest(),
            'inference_seconds': inference_ms / 1000, 'wall_seconds': time.monotonic() - started,
            'diagnostics': str(scratch), 'segmentation': 'quiet-boundary chunks; no audio discarded',
            'split_chunks': split,
            'language': 'English source required by this adapter; not detected',
        },
    }
    with output.open('x') as f:
        json.dump(result, f, indent=2)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wav', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--handy', default='handy')
    parser.add_argument('--model', default=MODEL)
    parser.add_argument('--allow-cpu', action='store_true')
    args = parser.parse_args()
    transcribe(args.wav, args.output, args.handy, args.model, args.allow_cpu)
    print(args.output)


if __name__ == '__main__':
    main()
