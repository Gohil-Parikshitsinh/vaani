#!/usr/bin/env python3
"""Owner-run live check for vaani.desktop.inject.WindowsInjector (Phase 2C).

Not discovered by unittest. Supports --help without touching Win32 (safe to run anywhere,
though the actual injection only works on Windows).

Usage:
    python tests/live_inject.py [--mode type|paste] [--delay 5]

Counts down, then injects a short sequence of lines into whatever window currently has
keyboard focus: an English sentence, a Hindi sentence, a Gujarati sentence, a line with an
emoji, and a two-line (newline) sample. Prints the InjectResult for each and whether the
clipboard was restored, so the owner can check:
    - Notepad, a Chrome text box, WhatsApp, VS Code: text appears correctly, in order,
      with correct Hindi/Gujarati shaping and the newline producing two lines.
    - An admin Command Prompt run as Administrator while Vaani itself is not elevated:
      InjectResult.method should be "clipboard_only", with the text left on the clipboard
      for a manual paste, and not typed into the window.
    - After a --mode paste run, the system clipboard holds whatever was there before this
      script ran (paste restores it a short delay after Ctrl+V), unless --mode is
      clipboard_only, which intentionally leaves the dictated text there.
"""
from __future__ import annotations

import argparse
import sys
import time

SAMPLES = [
    ("English", "The quick brown fox jumps over the lazy dog."),
    ("Hindi", "नमस्ते, यह एक परीक्षण वाक्य है।"),
    ("Gujarati", "નમસ્તે, આ એક પરીક્ષણ વાક્ય છે."),
    ("Emoji", "Great job \U0001F600 keep going!"),
    ("Newline", "First line.\nSecond line."),
]


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--mode",
        choices=["type", "paste"],
        default=None,
        help="Force 'type' or 'paste' for every sample by overriding paste_threshold_chars, "
        "instead of letting plan_injection() decide per sample (default: let it decide).",
    )
    parser.add_argument("--delay", type=float, default=5.0, help="Countdown seconds before injecting (default 5).")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = _parse_args(argv)

    if sys.platform != "win32":
        print("live_inject: this script only injects on Windows (sys.platform == 'win32').")
        print("Nothing to do here; re-run on the owner's Windows PC.")
        return 1

    # Imported here, not at module scope: --help must work without touching ctypes.windll.
    from vaani.desktop.inject import WindowsInjector
    from vaani.desktop.settings import DesktopSettings

    settings = DesktopSettings()
    if args.mode == "type":
        settings = DesktopSettings(paste_threshold_chars=10_000)
    elif args.mode == "paste":
        settings = DesktopSettings(paste_threshold_chars=0)

    injector = WindowsInjector(settings)

    print(f"Switch focus to the target window now. Injecting in {args.delay:.0f}s...")
    for remaining in range(int(args.delay), 0, -1):
        print(f"  {remaining}...", flush=True)
        time.sleep(1)

    failures = 0
    for label, text in SAMPLES:
        result = injector.inject(text)
        status = "PASS" if result.method.value in ("typed", "pasted") else "CHECK"
        if result.method.value == "failed":
            status = "FAIL"
            failures += 1
        print(
            f"[{status}] {label}: method={result.method.value} chars={result.chars} "
            f"elapsed_ms={result.elapsed_ms:.1f} error={result.error}"
        )
        time.sleep(0.5)

    if failures:
        print(f"\n{failures} sample(s) reported FAILED -- see errors above.")
        return 1

    print("\nDone. Check the target window for all five lines, in order, with correct text,")
    print("and confirm your clipboard is back to what it held before this script ran (unless")
    print("a sample used clipboard_only, which intentionally leaves the text there).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
