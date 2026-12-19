#!/usr/bin/env python
"""Owner-run live check for Phase 2E (not discovered by unittest; needs a real microphone).

Lists input devices, opens the microphone (the always-on `MicrophoneSource` stream, with
its pre-roll ring buffer already filling), then: press Enter to start recording, press
Enter again to stop (or wait out `--seconds` as a safety cap if Enter is never pressed a
second time -- useful when stdin isn't interactive). While recording, prints a live level
meter. On stop, saves a 16 kHz mono WAV and prints duration, overflow count, and whether
pre-roll audio (spoken just before Enter was pressed) made it into the file.

Usage:
    python tests/live_audio.py [--device NAME_OR_INDEX] [--seconds 4] [--out capture.wav]

Listen to the saved file: the first word of what you said must be complete, not clipped.

`--help` must work without touching sounddevice/Win32, so every import beyond argparse/
os/sys/threading/time/pathlib happens inside _run(), after arguments are already parsed.
Exits non-zero (with a message on stderr) on any failure to open or use the microphone.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

# So `python tests/live_audio.py ...` finds the `vaani` package when run directly from the
# repo (matching the existing tests/live_transcribe.py convention).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "List input devices, open the microphone, show a live level meter while "
            "recording (Enter to start, Enter again to stop) and save a 16 kHz mono WAV."
        )
    )
    parser.add_argument(
        "--device",
        default=None,
        metavar="NAME_OR_INDEX",
        help="Input device: a case-insensitive name substring or a numeric index. "
        "Default: the system default input device.",
    )
    parser.add_argument(
        "--seconds",
        type=float,
        default=4.0,
        help="Safety cap on recording length in seconds, used if Enter is not pressed a "
        "second time (e.g. non-interactive stdin). Default: 4.",
    )
    parser.add_argument(
        "--out",
        default="capture.wav",
        help="Output WAV path (default: capture.wav).",
    )
    return parser


def _print_devices(sd) -> None:
    print("Input devices:")
    found = False
    for i, info in enumerate(sd.query_devices()):
        if info.get("max_input_channels", 0) > 0:
            found = True
            rate = info.get("default_samplerate", 0)
            print(f"  [{i}] {info.get('name', '?')} (channels={info['max_input_channels']}, default_rate={rate:.0f} Hz)")
    if not found:
        print("  (none found)")


def _level_bar(frame, np, width: int = 40) -> str:
    if len(frame) == 0:
        rms = 0.0
    else:
        rms = float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))
    # Normal speech rarely approaches full scale; scale up so a bar is visibly useful.
    level = min(1.0, (rms / 32768.0) * 6.0)
    filled = int(level * width)
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def _run(args: argparse.Namespace) -> int:
    import numpy as np
    import sounddevice as sd

    from vaani.desktop.audio import MicrophoneSource
    from vaani.desktop.interfaces import AudioError
    from vaani.desktop.settings import DesktopSettings
    from vaani.dictation.types import FRAME_SAMPLES, SAMPLE_RATE

    _print_devices(sd)

    settings = DesktopSettings(mic_device=args.device)
    source = MicrophoneSource(settings)
    try:
        source.open()
    except AudioError as exc:
        print(f"FAIL: could not open microphone: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - top-level hardware error reporting
        print(f"FAIL: unexpected error opening microphone: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(f"\nmicrophone opened (pre-roll buffer: {settings.preroll_ms:.0f}ms); speak before pressing Enter to test it")

    try:
        input("Press Enter to start recording... ")
    except EOFError:
        print("(stdin not interactive: starting immediately)")

    source.start_capture()
    start_time = time.perf_counter()
    print(f"recording... press Enter to stop (safety cap: {args.seconds:.1f}s)")

    stop_event = threading.Event()

    def _wait_for_enter() -> None:
        try:
            input()
        except EOFError:
            pass
        stop_event.set()

    waiter = threading.Thread(target=_wait_for_enter, daemon=True)
    waiter.start()

    frames: list[np.ndarray] = []
    try:
        while True:
            elapsed = time.perf_counter() - start_time
            if stop_event.is_set() or elapsed >= args.seconds:
                break
            frame = source.read(0.1)
            if frame is not None:
                frames.append(frame.copy())
                print(f"\r{_level_bar(frame, np)}", end="", flush=True)
    except AudioError as exc:
        print(f"\nFAIL: microphone error during capture: {exc}", file=sys.stderr)
        source.stop_capture()
        source.close()
        return 1
    finally:
        print()

    capture_elapsed_s = time.perf_counter() - start_time
    source.stop_capture()

    if not frames:
        print("FAIL: no audio captured", file=sys.stderr)
        source.close()
        return 1

    audio = np.concatenate(frames)
    duration_s = len(audio) / SAMPLE_RATE
    preroll_frames = int(round(settings.preroll_ms / 1000.0 * SAMPLE_RATE / FRAME_SAMPLES))
    preroll_likely_included = duration_s > capture_elapsed_s and preroll_frames > 0

    out_path = Path(args.out)
    _write_wav(out_path, audio, SAMPLE_RATE)

    source.close()

    print(f"\nsaved {out_path} ({duration_s:.2f}s at {SAMPLE_RATE} Hz)")
    print(f"overflow count: {source.overflows}")
    print(
        f"pre-roll included: {'yes' if preroll_likely_included else 'no'} "
        f"(captured {duration_s:.2f}s of audio vs {capture_elapsed_s:.2f}s between start/stop)"
    )
    print(f"\nPASS: listen to {out_path} -- the first word must be complete, not clipped.")
    print(f"Next: python -m vaani.dictation {out_path} --realtime")
    return 0


def _write_wav(path: Path, audio, sample_rate: int) -> None:
    import wave

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # int16
        wf.setframerate(sample_rate)
        wf.writeframes(audio.tobytes())


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - top-level error reporting
        print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
