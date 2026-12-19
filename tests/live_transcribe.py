#!/usr/bin/env python
"""Owner-run live check for Phase 1E (not discovered by unittest; needs a real model).

Runs a recorded WAV file through VAD -> Segmenter -> StreamingTranscriber ->
WhisperTranscriber, exactly as if a hotkey had been held for the file's whole length,
and prints each segment, the final text, timings and a real-time factor.

Usage:
    python tests/live_transcribe.py path\\to\\file.wav [--lang hi] [--model small]

`--help` must work without importing faster_whisper/onnxruntime/numpy-heavy code, so
every import beyond argparse/sys/time/wave/pathlib happens inside _run(), after the
arguments have already been parsed.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import wave
from pathlib import Path

# So `python tests/live_transcribe.py ...` finds the `vaani` package when run directly
# from the repo (matching the existing tests/test_intent.py convention).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run a 16 kHz mono WAV file through the dictation VAD/segmenter/streaming-"
            "transcriber pipeline and print segments, final text and timings."
        )
    )
    parser.add_argument(
        "wav_path",
        help="Path to a mono 16-bit PCM WAV file (other sample rates are resampled).",
    )
    parser.add_argument(
        "--lang",
        choices=["en", "hi", "gu"],
        default=None,
        help="Force a language instead of auto-detecting it from the first segment.",
    )
    parser.add_argument(
        "--model",
        default="small",
        help="faster-whisper model size to load (default: small).",
    )
    return parser


def _read_wav(path: Path, np):
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    if sampwidth != 2:
        raise ValueError(
            f"{path}: only 16-bit PCM WAV is supported, got {sampwidth * 8}-bit samples"
        )
    audio = np.frombuffer(raw, dtype=np.int16)
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1).astype(np.int16)
    return audio, rate


def _resample_linear(audio, orig_rate: int, target_rate: int, np):
    if orig_rate == target_rate or len(audio) == 0:
        return audio.astype(np.int16)
    duration_s = len(audio) / orig_rate
    n_target = max(1, int(round(duration_s * target_rate)))
    x_orig = np.linspace(0.0, duration_s, num=len(audio), endpoint=False)
    x_target = np.linspace(0.0, duration_s, num=n_target, endpoint=False)
    resampled = np.interp(x_target, x_orig, audio.astype(np.float64))
    return np.clip(resampled, -32768, 32767).astype(np.int16)


def _build_vad():
    from vaani.dictation.vad import EnergyVAD, SileroVAD

    try:
        return SileroVAD(), "SileroVAD"
    except Exception as exc:  # no bundled model, onnxruntime missing, etc.
        print(f"SileroVAD unavailable ({exc}); falling back to EnergyVAD", file=sys.stderr)
        return EnergyVAD(), "EnergyVAD"


def _run(args: argparse.Namespace) -> int:
    import numpy as np

    from vaani.dictation.config import DictationConfig
    from vaani.dictation.segmenter import Segmenter
    from vaani.dictation.streaming import StreamingTranscriber
    from vaani.dictation.types import SAMPLE_RATE, frames_from_audio
    from vaani.dictation.whisper_backend import WhisperTranscriber

    wav_path = Path(args.wav_path)
    if not wav_path.is_file():
        print(f"error: no such file: {wav_path}", file=sys.stderr)
        return 1

    audio, rate = _read_wav(wav_path, np)
    if rate != SAMPLE_RATE:
        print(f"resampling {rate} Hz -> {SAMPLE_RATE} Hz (simple linear interpolation)")
        audio = _resample_linear(audio, rate, SAMPLE_RATE, np)
    duration_s = len(audio) / SAMPLE_RATE
    print(f"loaded {wav_path} ({duration_s:.2f}s at {SAMPLE_RATE} Hz)")

    vad, vad_name = _build_vad()
    print(f"VAD: {vad_name}")

    config = DictationConfig(language=args.lang)
    segmenter = Segmenter(vad, config)

    print(f"loading faster-whisper model {args.model!r} (CPU, int8)...")
    load_start = time.perf_counter()
    transcriber = WhisperTranscriber(args.model, compute_type="int8", device="cpu")
    transcriber.warmup()
    load_time_s = time.perf_counter() - load_start
    print(f"model load + warmup: {load_time_s:.2f}s")

    streaming = StreamingTranscriber(transcriber, config=config)
    streaming.start(language=args.lang)

    all_segments = []
    wall_start = time.perf_counter()
    try:
        for frame in frames_from_audio(audio):
            for segment in segmenter.push(frame):
                all_segments.append(segment)
                streaming.submit(segment)
        for segment in segmenter.flush():
            all_segments.append(segment)
            streaming.submit(segment)

        result = streaming.finish()
    finally:
        streaming.close()
    wall_time_s = time.perf_counter() - wall_start

    print(f"\n{len(all_segments)} segment(s):")
    transcripts_by_id = {t.segment_id: t for t in result.transcripts}
    dropped_by_id = dict(result.dropped)
    for segment in all_segments:
        span = f"[{segment.start_s:6.2f}-{segment.end_s:6.2f}]"
        if segment.id in transcripts_by_id:
            print(f"  {span} {transcripts_by_id[segment.id].text!r}")
        else:
            reason = dropped_by_id.get(segment.id, "unknown")
            print(f"  {span} (dropped: {reason})")

    rtf = (result.total_stt_ms / 1000.0) / duration_s if duration_s > 0 else float("inf")
    print(f"\nfinal text: {result.text!r}")
    print(f"detected/locked language: {result.language}")
    print(f"model load time: {load_time_s:.2f}s")
    print(f"total transcription time: {result.total_stt_ms / 1000.0:.2f}s")
    print(f"stt wait after release: {result.stt_wait_ms:.1f}ms")
    print(f"wall time (segmenting + transcribing): {wall_time_s:.2f}s")
    print(f"real-time factor (transcription time / audio duration): {rtf:.2f}")
    if result.dropped:
        print(f"dropped segments: {result.dropped}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except Exception as exc:  # pragma: no cover - top-level error reporting
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
