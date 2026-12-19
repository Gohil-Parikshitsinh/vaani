#!/usr/bin/env python
"""Owner-run live check for Phase 2B (not discovered by unittest; needs Windows).

Starts the real global hotkey listener and prints PRESS/RELEASE/CANCEL events with timestamps
and hold duration, for a fixed window (default 30s) or until Ctrl+C.

Usage:
    python tests/live_hotkey.py [--hotkey ctrl+win] [--mode hold] [--duration 30]

The owner checks: events appear while Notepad/Chrome/VS Code have focus; the Start menu does
not open when the chord's Win/Alt key is released; normal typing is unaffected while this runs;
a quick tap prints CANCEL, not RELEASE.

`--help` must work without touching Win32: argument parsing happens first, and every import or
platform/ctypes access happens only afterward, inside `_run()`.
"""
from __future__ import annotations

import argparse
import os
import signal
import sys
import time

# So `python tests/live_hotkey.py ...` finds the `vaani` package when run directly from the
# repo (matching the existing tests/live_transcribe.py convention).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Hold (or toggle) the configured hotkey and watch PRESS/RELEASE/CANCEL events "
            "printed with timestamps, using the real Windows low-level keyboard hook."
        )
    )
    parser.add_argument(
        "--hotkey",
        default="ctrl+win",
        help='Chord spec, e.g. "ctrl+win", "right_alt", "f9" (default: ctrl+win).',
    )
    parser.add_argument(
        "--mode",
        choices=["hold", "toggle"],
        default="hold",
        help="hotkey_mode: hold-to-talk or press-to-toggle (default: hold).",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=30.0,
        help="Seconds to listen before exiting automatically (default: 30).",
    )
    return parser


def _run(args: argparse.Namespace) -> int:
    if sys.platform != "win32":
        print(
            "error: live_hotkey.py needs Windows (a real WH_KEYBOARD_LL hook); "
            f"this is {sys.platform!r}.",
            file=sys.stderr,
        )
        return 1

    from vaani.desktop.hotkey import WindowsHotkeyListener
    from vaani.desktop.interfaces import HotkeyError, HotkeyEvent
    from vaani.desktop.settings import DesktopSettings

    try:
        settings = DesktopSettings(hotkey=args.hotkey, hotkey_mode=args.mode)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    press_started_at: dict[str, float] = {}

    def on_event(event: HotkeyEvent) -> None:
        now_str = time.strftime("%H:%M:%S")
        if event == HotkeyEvent.PRESS:
            press_started_at["t"] = time.monotonic()
            print(f"[{now_str}] PRESS")
        else:
            held_s = time.monotonic() - press_started_at.get("t", time.monotonic())
            label = "RELEASE" if event == HotkeyEvent.RELEASE else "CANCEL"
            print(f"[{now_str}] {label} (held {held_s:.2f}s)")

    listener = WindowsHotkeyListener(settings)
    print(
        f"listening for {settings.hotkey!r} ({settings.hotkey_mode} mode) for "
        f"{args.duration:.0f}s (Ctrl+C to stop early)..."
    )
    try:
        listener.start(on_event)
    except HotkeyError as exc:
        print(f"error: could not start listener: {exc}", file=sys.stderr)
        return 1

    stop_requested = {"flag": False}

    def _on_sigint(signum, frame) -> None:
        stop_requested["flag"] = True

    old_handler = signal.signal(signal.SIGINT, _on_sigint)
    try:
        deadline = time.monotonic() + args.duration
        while time.monotonic() < deadline and not stop_requested["flag"]:
            time.sleep(0.05)
    finally:
        signal.signal(signal.SIGINT, old_handler)
        listener.stop()
    print("done.")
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
