"""`python -m vaani.dictation FILE.wav [options]`: run a recorded WAV file through the
whole dictation pipeline, as if a hotkey had been held for the file's whole length, and
print raw/final text, language, cleanup path and per-stage timings.

Only argparse/sys/dataclasses/json/time are imported at module import time, so `--help`
(and merely importing this module) never pulls in faster_whisper/onnxruntime/
sounddevice -- those come from `build_session()`, called only after arguments parse.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time

from vaani.dictation.audio_io import read_wav
from vaani.dictation.config import DictationConfig
from vaani.dictation.pipeline import build_session
from vaani.dictation.types import FRAME_MS, PartialEvent, frames_from_audio

_EXIT_OK = 0
_EXIT_BAD_INPUT = 2
_EXIT_ERROR = 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vaani.dictation",
        description=(
            "Run a WAV file through the full dictation pipeline (VAD -> segmenter -> "
            "streaming transcriber -> rule cleaner -> LLM post-processor -> dictionary) "
            "as if a hotkey had been held for the file's whole length."
        ),
    )
    parser.add_argument("wav_path", help="Path to a WAV file (any PCM bit depth, any sample rate/channels).")
    parser.add_argument("--lang", choices=["en", "hi", "gu", "roman"], default=None, help="Force a language.")
    parser.add_argument(
        "--profile",
        choices=["neutral", "formal", "casual", "verbatim"],
        default=None,
        help="Tone profile. Defaults to neutral, or whatever --app maps to.",
    )
    parser.add_argument("--app", default=None, help="Executable name to pick a tone profile from (e.g. code.exe).")
    parser.add_argument("--no-llm", action="store_true", help="Skip the LLM post-processor (rules only).")
    parser.add_argument("--model", default="small", help="faster-whisper model size (default: small).")
    parser.add_argument("--llm-model", default=None, help="Ollama model name (default: config's).")
    parser.add_argument("--llm-timeout", type=float, default=None, help="LLM call budget in seconds.")
    parser.add_argument(
        "--realtime", action="store_true",
        help="Pace frames at 32ms each, simulating someone speaking live.",
    )
    parser.add_argument("--json", action="store_true", help="Print Result.to_dict() instead of a text report.")
    return parser


def main(argv: list[str] | None = None, *, sleep=time.sleep) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        audio = read_wav(args.wav_path)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return _EXIT_BAD_INPUT

    config = DictationConfig.from_env()
    if args.llm_timeout is not None:
        config = dataclasses.replace(config, llm_timeout_s=args.llm_timeout)

    if not args.realtime and not args.json:
        print(
            "note: frames are fed instantly without --realtime, so latency figures "
            "below are not representative of a real dictation session"
        )

    def on_event(event: object) -> None:
        if isinstance(event, PartialEvent) and not args.json:
            print(f"partial[{event.segment_id}]: {event.text}")

    try:
        session = build_session(
            config,
            whisper_model=args.model,
            use_llm=not args.no_llm,
            llm_model=args.llm_model,
            warmup=True,
            on_event=on_event,
        )
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return _EXIT_ERROR

    try:
        begin_kwargs: dict[str, object] = {"language": args.lang, "app": args.app}
        if args.profile is not None:
            begin_kwargs["profile"] = args.profile
        session.begin(**begin_kwargs)

        for frame in frames_from_audio(audio):
            session.feed(frame)
            if args.realtime:
                sleep(FRAME_MS / 1000.0)

        result = session.end()
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return _EXIT_ERROR
    finally:
        session.close()

    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"raw text: {result.raw_text}")
        print(f"final text: {result.final_text}")
        print(f"language: {result.language}")
        print(f"path: {result.path.value}")
        print(f"fallback reason: {result.fallback_reason}")
        print("timings (ms):")
        for key in (
            "speech_end", "stt_done", "cleanup_done", "stt_wait_ms", "total_stt_ms",
            "llm_ms", "total_ms",
        ):
            if key in result.timings_ms:
                print(f"  {key}: {result.timings_ms[key]}")

    return _EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
