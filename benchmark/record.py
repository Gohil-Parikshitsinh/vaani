"""Guided recorder for Phase 4B: reads `benchmark.load_sentences()` one at a time, waits for
the owner to press Enter twice (start, stop), saves a 16 kHz mono 16-bit WAV, and appends an
entry to `<out>/manifest.jsonl` (id, lang, reference, duration, device, date). Resume-friendly:
ids already in the manifest are skipped; `--redo <id>` re-records exactly that one clip and
overwrites (not duplicates) its manifest line. Plays nothing back.

Usage (owner-run only -- opens a real microphone):
    python -m benchmark.record [--out benchmark/data] [--only hi] [--redo en_004] [--mic NAME]

Uses `vaani.desktop.audio.MicrophoneSource` (Phase 2E's always-open input stream with its
pre-roll/resampler/frame-assembly already written and unit-tested) rather than driving
`sounddevice` directly a second time -- reusing it is both less code and consistent with how
`python -m vaani dictate` itself captures audio. The one place this module talks to
`sounddevice` directly is to look up a human-readable device name for the manifest's `device`
field (`MicrophoneSource` does not expose the index it resolved internally), reusing
`vaani.desktop.audio.resolve_device` rather than re-deriving that lookup.

Every function above `run()`/`main()` is pure or depends only on the `AudioSource` protocol
(duck-typed: `open`/`start_capture`/`stop_capture`/`read`/`close`), so it is exercised in
`tests/test_benchmark_record.py` with `tests.desktop_fakes.FakeAudioSource` and in-memory
data -- never a real microphone, never a real `SendInput`/keyboard event, and never a real
blocking `input()` call. `_record_one`'s two `input()` calls (Enter-to-start, Enter-to-stop)
and `run()`'s use of the real `MicrophoneSource` are exactly the Windows/live parts the part
file says stay untested by CI; see docs/OVERNIGHT_LOG.md's P4B entry for the reasoning (this
project already hit a real CI hang from a *different* module sending a real synthetic Ctrl+C
that an unattended console misread as a break signal -- this module never sends any synthetic
input, only reads real keyboard Enter presses from a human, and that code path is never
imported or called by the test suite).

Level meter and Enter-to-start/stop pattern borrowed from `tests/live_audio.py` (read-only
reference; not edited).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

from benchmark import load_sentences
from vaani.dictation.types import SAMPLE_RATE

# A clip whose RMS (int16 scale) never rises above this looks like near-silence throughout,
# not just a quiet pause -- worth a warning, not a hard failure (the owner decides whether to
# re-record with --redo).
_SILENCE_RMS_THRESHOLD = 50.0

# "Looks clipped": many samples sitting at the int16 extreme. A few are normal for loud
# speech, so both an absolute floor and a fraction-of-clip threshold must be crossed before
# warning.
_CLIP_EXTREME_FRACTION_THRESHOLD = 0.01
_CLIP_MIN_EXTREME_SAMPLES = 50


# ---------------------------------------------------------------------------
# Manifest handling (pure: reads/writes a path, no hardware).
# ---------------------------------------------------------------------------


def read_manifest_entries(path: Path) -> list[dict[str, Any]]:
    """Parse `manifest.jsonl` into a list of dicts, in file order. A missing file is an empty
    manifest (first run), not an error."""
    if not path.exists():
        return []
    entries: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line_no, raw_line in enumerate(f, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON in manifest ({exc})") from exc
    return entries


def write_manifest_entries(path: Path, entries: list[dict[str, Any]]) -> None:
    """Overwrite the manifest file with exactly these entries, one JSON object per line.
    Used by --redo, which needs to replace one entry's position in the existing file rather
    than merely append."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for entry in entries:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def append_manifest_entry(path: Path, entry: dict[str, Any]) -> None:
    """Append one manifest line without reading/rewriting the rest of the file -- the common
    case (a brand-new id, not a --redo)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def upsert_manifest_entry(entries: list[dict[str, Any]], entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a new list with `entry` replacing any existing entry sharing its id (in place),
    or appended if the id is not present. This is how --redo "overwrites its old manifest
    entry, not duplicating it" without needing a key-value store."""
    result = list(entries)
    for i, existing in enumerate(result):
        if existing.get("id") == entry.get("id"):
            result[i] = entry
            return result
    result.append(entry)
    return result


def manifest_ids(entries: list[dict[str, Any]]) -> set[str]:
    return {e["id"] for e in entries if isinstance(e, dict) and "id" in e}


def select_todo(
    sentences: list[dict[str, Any]],
    existing_ids: set[str],
    *,
    only: str | None = None,
    redo: str | None = None,
) -> list[dict[str, Any]]:
    """Which sentences to record this run, in sentence-set order.

    `redo` looks the sentence up by id across the *full* set, ignoring `only`: the id already
    names its own language group, so a mismatched `--only` would be a confusing way to say
    "not found" rather than a useful filter when you are asking to re-record one specific
    clip. Raises ValueError if the id does not exist at all.

    Without `redo`: `only` (a lang) filters the pool first, then any id already in
    `existing_ids` is skipped (resume support)."""
    if redo is not None:
        for sentence in sentences:
            if sentence["id"] == redo:
                return [sentence]
        raise ValueError(f"--redo {redo!r}: no such sentence id in the benchmark sentence set")
    pool = sentences if only is None else [s for s in sentences if s["lang"] == only]
    return [s for s in pool if s["id"] not in existing_ids]


# ---------------------------------------------------------------------------
# Silence / clipping checks (pure: operate on a given numpy array).
# ---------------------------------------------------------------------------


def is_silent(audio: np.ndarray, rms_threshold: float = _SILENCE_RMS_THRESHOLD) -> bool:
    """True if the whole clip's RMS (int16 scale) stays below `rms_threshold` -- i.e. it looks
    like near-silence throughout, not merely a quiet pause at the start or end."""
    if len(audio) == 0:
        return True
    rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2)))
    return rms < rms_threshold


def is_clipped(
    audio: np.ndarray,
    extreme_fraction_threshold: float = _CLIP_EXTREME_FRACTION_THRESHOLD,
    min_extreme_samples: int = _CLIP_MIN_EXTREME_SAMPLES,
) -> bool:
    """True if "many" samples sit at the int16 extreme (-32768 or 32767), a sign the input
    gain was too hot. A handful of extreme samples is normal for loud speech, so both an
    absolute floor and a fraction-of-clip threshold must be crossed."""
    if len(audio) == 0:
        return False
    extreme = int(np.count_nonzero((audio <= -32767) | (audio >= 32767)))
    if extreme < min_extreme_samples:
        return False
    return (extreme / len(audio)) >= extreme_fraction_threshold


def clip_warnings(audio: np.ndarray) -> list[str]:
    """Human-readable warnings for a just-recorded clip, or [] if it looks fine. Never raises;
    warning only, the recorder keeps going either way (the owner decides whether to --redo)."""
    warnings: list[str] = []
    if is_silent(audio):
        warnings.append("looks silent (near-zero RMS throughout) -- check the microphone/device")
    if is_clipped(audio):
        warnings.append("looks clipped (many samples at full scale) -- lower the input gain")
    return warnings


# ---------------------------------------------------------------------------
# Manifest entry / WAV building (pure except for the filesystem write).
# ---------------------------------------------------------------------------


def build_manifest_entry(
    sentence: dict[str, Any],
    *,
    duration_s: float,
    device: str,
    when: _dt.datetime,
) -> dict[str, Any]:
    return {
        "id": sentence["id"],
        "lang": sentence["lang"],
        "reference": sentence["text"],
        "duration": round(duration_s, 3),
        "device": device,
        "date": when.isoformat(timespec="seconds"),
    }


def write_wav_mono16(path: Path, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    """Save `audio` (int16 samples) as a 16 kHz mono 16-bit WAV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(np.asarray(audio, dtype=np.int16).tobytes())


# ---------------------------------------------------------------------------
# Capture loop: depends only on the AudioSource protocol, so it is testable with
# tests.desktop_fakes.FakeAudioSource -- no real hardware here.
# ---------------------------------------------------------------------------


def capture_until_stop(
    source: Any,
    stop_event: threading.Event,
    *,
    poll_timeout_s: float = 0.1,
    on_frame: Callable[[np.ndarray], None] | None = None,
) -> np.ndarray:
    """Read frames from `source` (an AudioSource whose `open()` has already been called)
    until `stop_event` is set, then concatenate and return them. Brackets the read loop with
    `source.start_capture()` / `stop_capture()`. Depends only on the `AudioSource` protocol
    (vaani.desktop.interfaces), so it works identically with the real `MicrophoneSource` and
    with `tests.desktop_fakes.FakeAudioSource` in tests -- no hardware access happens here."""
    frames: list[np.ndarray] = []
    source.start_capture()
    try:
        while not stop_event.is_set():
            frame = source.read(poll_timeout_s)
            if frame is not None:
                frames.append(frame)
                if on_frame is not None:
                    on_frame(frame)
    finally:
        source.stop_capture()
    if not frames:
        return np.zeros(0, dtype=np.int16)
    return np.concatenate(frames)


def level_bar(frame: np.ndarray, width: int = 40) -> str:
    """A simple live level meter bar, scaled so normal speech is visibly useful (matches
    `tests/live_audio.py`'s `_level_bar`)."""
    if len(frame) == 0:
        rms = 0.0
    else:
        rms = float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))
    level = min(1.0, (rms / 32768.0) * 6.0)
    filled = int(level * width)
    return "[" + "#" * filled + "-" * (width - filled) + "]"


# ---------------------------------------------------------------------------
# CLI (real I/O below this line: real microphone, real blocking input()). Never imported or
# called by the test suite.
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m benchmark.record",
        description=(
            "Guided recorder for the Phase 4 benchmark sentence set: shows each sentence, "
            "Enter to start recording, Enter again to stop, saves a 16 kHz mono WAV plus a "
            "manifest.jsonl entry. Owner-run only -- opens a real microphone."
        ),
    )
    parser.add_argument(
        "--out",
        default="benchmark/data",
        help="Output directory for WAVs and manifest.jsonl (default: benchmark/data).",
    )
    parser.add_argument(
        "--only",
        default=None,
        choices=["en", "hi", "gu", "mixed"],
        help="Only record sentences from this language group.",
    )
    parser.add_argument(
        "--redo",
        default=None,
        metavar="ID",
        help="Re-record just this one sentence id, overwriting its manifest entry (not "
        "duplicating it). Ignores --only.",
    )
    parser.add_argument(
        "--mic",
        default=None,
        metavar="NAME_OR_INDEX",
        help="Input device: a case-insensitive name substring or a numeric index (default: "
        "the system default input device).",
    )
    return parser


def _wait_for_enter(prompt: str) -> None:
    try:
        input(prompt)
    except EOFError:
        print("(stdin not interactive: continuing immediately)")


def _record_one(source: Any, sentence: dict[str, Any]) -> np.ndarray:
    """Shows the sentence, Enter to start, Enter to stop, live level meter while recording.
    Real blocking `input()` calls live here only -- never reached by the test suite."""
    print(f"\n[{sentence['id']}] ({sentence['lang']}) {sentence['text']}")
    _wait_for_enter("Press Enter to start recording... ")

    stop_event = threading.Event()

    def _waiter() -> None:
        try:
            input()
        except EOFError:
            pass
        stop_event.set()

    waiter = threading.Thread(target=_waiter, daemon=True)
    waiter.start()
    print("recording... press Enter to stop")

    def _on_frame(frame: np.ndarray) -> None:
        print(f"\r{level_bar(frame)}", end="", flush=True)

    audio = capture_until_stop(source, stop_event, on_frame=_on_frame)
    print()
    return audio


def _resolve_device_label(mic_spec: str | None) -> str:
    """A human-readable label for the manifest's `device` field. Reuses
    `vaani.desktop.audio.resolve_device` (the same lookup `MicrophoneSource.open()` uses
    internally) rather than re-deriving the match logic; falls back to a plain label if
    `sounddevice` can't be queried for some reason (never fatal -- the clip is still saved)."""
    try:
        import sounddevice as sd

        from vaani.desktop.audio import resolve_device

        devices = sd.query_devices()
        index = resolve_device(mic_spec, devices)
        if index is None:
            info = sd.query_devices(kind="input")
            return str(info.get("name", "default"))
        return str(devices[index].get("name", f"device {index}"))
    except Exception:
        return mic_spec if mic_spec else "default"


def run(args: argparse.Namespace) -> int:
    from vaani.desktop.audio import MicrophoneSource
    from vaani.desktop.interfaces import AudioError
    from vaani.desktop.settings import DesktopSettings

    try:
        sentences = load_sentences()
    except ValueError as exc:
        print(f"FAIL: could not load sentence set: {exc}", file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    manifest_path = out_dir / "manifest.jsonl"
    entries = read_manifest_entries(manifest_path)
    existing_ids = manifest_ids(entries)

    try:
        todo = select_todo(sentences, existing_ids, only=args.only, redo=args.redo)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    if not todo:
        print(
            "Nothing to record: every matching sentence already has a manifest entry "
            "(use --redo <id> to re-record one)."
        )
        return 0

    settings = DesktopSettings(mic_device=args.mic)
    source = MicrophoneSource(settings)
    try:
        source.open()
    except AudioError as exc:
        print(f"FAIL: could not open microphone: {exc}", file=sys.stderr)
        return 1

    device_label = _resolve_device_label(args.mic)
    print(
        f"{len(todo)} sentence(s) to record into {out_dir} (device: {device_label}). "
        "Plays nothing back; Ctrl+C stops early, progress so far is kept."
    )

    try:
        for sentence in todo:
            start_wall = time.perf_counter()
            audio = _record_one(source, sentence)
            duration_s = len(audio) / SAMPLE_RATE

            wav_path = out_dir / f"{sentence['id']}.wav"
            write_wav_mono16(wav_path, audio)

            for warning in clip_warnings(audio):
                print(f"  WARNING: {warning}")

            entry = build_manifest_entry(
                sentence, duration_s=duration_s, device=device_label, when=_dt.datetime.now()
            )
            if sentence["id"] in existing_ids:
                entries = upsert_manifest_entry(entries, entry)
                write_manifest_entries(manifest_path, entries)
            else:
                append_manifest_entry(manifest_path, entry)
                entries.append(entry)
                existing_ids.add(sentence["id"])

            print(f"  saved {wav_path} ({duration_s:.2f}s, took {time.perf_counter() - start_wall:.1f}s)")
    except KeyboardInterrupt:
        print("\ninterrupted -- progress so far is saved.")
    finally:
        source.close()

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as exc:  # pragma: no cover - top-level error reporting
        print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
