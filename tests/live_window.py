#!/usr/bin/env python3
"""Live check for active-app detection (2D). NOT discovered by unittest -- it needs a real
Windows foreground window, so the owner runs this by hand on Windows:

    python tests/live_window.py
    python tests/live_window.py --seconds 30

Once per second, prints the foreground app's exe name, window title (trimmed), pid,
elevation, the tone profile Vaani would pick for it, and how long the whole lookup took in
milliseconds. Switch between Notepad, Chrome, WhatsApp, VS Code, Calculator (a UWP app, to
exercise the ApplicationFrameHost resolution) and an admin Command Prompt while it runs, and
check each line:

    - Notepad / Chrome / VS Code / WhatsApp / Calculator: a real exe name (not
      "applicationframehost.exe" for Calculator/WhatsApp), a non-empty title, elevated=False,
      and the expected profile (neutral/neutral/verbatim/casual/neutral).
    - An admin Command Prompt: elevated=True (or None with a note, if the token check itself
      is denied -- see the script's output), profile verbatim.
    - Each line's call time should read well under 5 ms.

Exits non-zero if run on a non-Windows platform (after printing a clear message) or if a
lookup raises (WindowsForegroundApp.current() is documented to never raise, so that would
itself be a failure worth reporting).
"""
from __future__ import annotations

import argparse
import sys
import time


def _trim(title: str, width: int = 40) -> str:
    title = title.replace("\n", " ")
    if len(title) <= width:
        return title
    return title[: width - 3] + "..."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--seconds", type=float, default=20.0, help="How long to keep polling (default: 20)"
    )
    args = parser.parse_args(argv)

    # Imported only after argparse has accepted the arguments, so --help never touches
    # ctypes.WinDLL and works on any platform.
    if sys.platform != "win32":
        print("This live test needs Windows (uses ctypes to query the foreground window).")
        print("Nothing to run on this platform.")
        return 1

    from vaani.desktop.window import WindowsForegroundApp, app_profile

    provider = WindowsForegroundApp()
    print(f"Polling the foreground window once a second for {args.seconds:.0f}s ...")
    print("Switch between Notepad, Chrome, WhatsApp, VS Code, Calculator, and an admin cmd.exe.\n")

    deadline = time.monotonic() + args.seconds
    failures = 0
    try:
        while time.monotonic() < deadline:
            start = time.perf_counter()
            try:
                app = provider.current()
            except Exception as e:  # current() must never raise; report it if it does
                failures += 1
                print(f"FAIL: current() raised: {e!r}")
                time.sleep(1)
                continue
            elapsed_ms = (time.perf_counter() - start) * 1000

            profile = app_profile(app)
            print(
                f"exe={app.exe or '?':<24} title={_trim(app.title)!r:<44} "
                f"pid={app.pid} elevated={app.elevated} profile={profile.name:<9} "
                f"call={elapsed_ms:.2f}ms"
            )
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopped by user.")

    if failures:
        print(f"\n{failures} lookup(s) raised -- that is a bug (current() must never raise).")
        return 1

    print("\nDone. Review the lines above against the checklist in this script's docstring.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
