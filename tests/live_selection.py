#!/usr/bin/env python3
"""Owner-run live check for vaani.desktop.selection.WindowsSelection (Phase 3C).

Not discovered by unittest. Supports --help without touching Win32 (safe to run anywhere,
though the actual selection capture only works on Windows).

Usage:
    python tests/live_selection.py [--delay 5] [--timeout 0.6]

Counts down, then copies whatever text is currently selected in the foreground window (select
some text in Notepad/Chrome/VS Code/etc. and switch focus back to it before the countdown
ends), prints what was captured, and verifies the system clipboard was restored to whatever it
held before this script ran.

Checks for the owner:
    - With text selected: prints the exact selected text (try English, Hindi and Gujarati
      selections) and "clipboard restored: yes".
    - With nothing selected (click into empty space first): prints "no selection captured"
      and still "clipboard restored: yes" -- the script never leaves stray text on the
      clipboard.
    - Run this once with something already on the clipboard (e.g. copy a sentence manually
      first) so the "before" value is non-trivial, then paste (Ctrl+V) somewhere after the
      script finishes to confirm that original content, not the captured selection, comes back.
"""
from __future__ import annotations

import argparse
import sys
import time


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--delay", type=float, default=5.0, help="Countdown seconds before capturing (default 5).")
    parser.add_argument(
        "--timeout", type=float, default=0.6, help="Seconds to wait for the clipboard to change (default 0.6)."
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = _parse_args(argv)

    if sys.platform != "win32":
        print("live_selection: this script only captures selections on Windows (sys.platform == 'win32').")
        print("Nothing to do here; re-run on the owner's Windows PC.")
        return 1

    # Imported here, not at module scope: --help must work without touching ctypes.windll.
    from vaani.desktop.inject import WindowsInjector, _user32
    from vaani.desktop.selection import WindowsSelection
    from vaani.desktop.settings import DesktopSettings

    settings = DesktopSettings()
    injector = WindowsInjector(settings)

    # Remember what the clipboard held before we touch anything, purely so this script can
    # report whether it put things back correctly -- WindowsSelection does its own save/restore
    # internally regardless.
    before_text: str | None = None
    if injector._open_clipboard():
        try:
            before_text = injector._read_clipboard_unicode_locked()
        finally:
            _user32().CloseClipboard()

    print("Select some text in the target window now (try English, Hindi, Gujarati), then")
    print(f"switch focus back to it. Capturing in {args.delay:.0f}s...")
    for remaining in range(int(args.delay), 0, -1):
        print(f"  {remaining}...", flush=True)
        time.sleep(1)

    selection = WindowsSelection(settings)
    captured = selection.copy_selection(timeout_s=args.timeout)

    if captured is None:
        print("[CHECK] no selection captured (nothing was selected, or Ctrl+C did nothing).")
    else:
        print(f"[PASS] captured {len(captured)} char(s):")
        print(f"    {captured!r}")

    after_text: str | None = None
    if injector._open_clipboard():
        try:
            after_text = injector._read_clipboard_unicode_locked()
        finally:
            _user32().CloseClipboard()

    restored = after_text == before_text
    print(f"clipboard restored: {'yes' if restored else 'NO'}")
    if not restored:
        print(f"    before={before_text!r}")
        print(f"    after ={after_text!r}")
        print("\nFAIL: the clipboard was not restored to its original contents.")
        return 1

    print("\nDone. Confirm the printed text (if any) matches what you selected, with correct")
    print("Hindi/Gujarati shaping, and that pasting (Ctrl+V) now gives back whatever was on")
    print("the clipboard before this script ran, not the captured selection.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
