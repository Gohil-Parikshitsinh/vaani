"""Phase 3C: capture the current text selection in the foreground Windows app, for the voice
edit "command" flow (see vaani/commands/interpret.py, vaani/commands/transform.py).

Flow, on PRESS of the command hotkey:
1. Wait for the hotkey's own modifier keys to be released, so the synthetic Ctrl+C below is
   not mangled by whatever chord key the user is still holding down. Reuses
   `WindowsInjector._wait_for_modifiers_released` (and its underlying `GetAsyncKeyState`
   polling) from `vaani.desktop.inject` by import, rather than re-implementing the same
   polling loop here -- `inject.py`'s own paste path needs exactly the same guard before it
   can safely send Ctrl+V.
2. Remember the clipboard's current text and `GetClipboardSequenceNumber()`.
3. Send Ctrl+C via SendInput (reusing `inject.py`'s `KeyEvent`/`_send_events` plumbing, the
   same primitives its own Ctrl+V paste step uses).
4. Poll the clipboard sequence number until it changes (the active app copied its selection)
   or `timeout_s` elapses, in which case `copy_selection()` returns None -- "nothing was
   selected" (or the app ignored Ctrl+C entirely; from the caller's point of view the two
   are indistinguishable and both mean "do nothing").
5. Read the copied text, mark it excluded from the Windows clipboard history (the same
   `RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")` technique
   `WindowsInjector._paste` already uses for its own temporary paste content, reused here by
   import for the temporary *copied* content -- it is just as transient and just as much not
   something the user asked to go into their clipboard history), then restore the clipboard
   text that was there before step 3.

Replacing the selection (pasting the transformed text back over it) is NOT this module's job:
callers use the existing `vaani.desktop.inject.WindowsInjector` paste path for that (its
`plan_injection()` PASTE strategy, or simply calling `.inject(new_text)` with text long enough
to force a paste) -- the text selection in the target app stays active after a Ctrl+C in
virtually every app tested, so a follow-up Ctrl+V simply overwrites it.

Known, accepted limitation: apps that drop/clear the selection on a focus change between the
copy step here and the later paste step (e.g. the user alt-tabs away and back while the
command's speech is being transcribed) are not supported -- the paste will land wherever focus
ended up instead of over the original selection. This is a property of the target app's own
window management, not something `WindowsSelection` can detect or work around, so it is
documented rather than treated as a bug to fix.

Split per the Phase 2/3 Win32 rule: pure decision logic at the top (testable on Linux, no
ctypes.windll at import time), then WindowsSelection, a thin ctypes layer that only the owner
can run on Windows.
"""
from __future__ import annotations

import sys
import time
from typing import Callable

from vaani.desktop.inject import KeyEvent, WindowsInjector, _require_windows, _send_events, _user32
from vaani.desktop.settings import DesktopSettings

# VK_CONTROL is already defined in inject.py; VK_C is only needed here.
VK_CONTROL = 0x11
VK_C = 0x43

DEFAULT_TIMEOUT_S = 0.6
DEFAULT_POLL_INTERVAL_S = 0.02


# ---------------------------------------------------------------------------
# Pure logic -- no ctypes.windll here, so this half is fully testable on Linux.
# ---------------------------------------------------------------------------


def wait_until(
    predicate: Callable[[], bool],
    *,
    timeout_s: float,
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> bool:
    """Call `predicate()` repeatedly until it returns True or `timeout_s` has elapsed.

    This is the pure decision logic behind `copy_selection()`'s "poll the clipboard sequence
    number until it changes, or time out" step: `predicate`, `sleep` and `now` are all
    injected, so the polling/timeout behavior itself (not the real `GetClipboardSequenceNumber`
    call) is testable on Linux with a fake clock and a scripted predicate.

    Checks `predicate()` once before sleeping at all, so a `timeout_s` of 0 still reports a
    same-instant True as True (e.g. a test that pre-seeds the sequence number as already
    changed should not need to wait one full poll interval to see that).
    """
    if timeout_s < 0:
        raise ValueError(f"timeout_s must be >= 0, got {timeout_s}")
    deadline = now() + timeout_s
    if predicate():
        return True
    while now() < deadline:
        sleep(poll_interval_s)
        if predicate():
            return True
    return False


# ---------------------------------------------------------------------------
# Windows layer -- every ctypes.windll access is behind a function call, never at import
# time, so `import vaani.desktop.selection` stays clean on Linux.
# ---------------------------------------------------------------------------


class WindowsSelection:
    """Captures the current text selection in the foreground window via a synthetic Ctrl+C
    plus the clipboard, restoring the clipboard's previous contents afterward.

    Safe to construct on any platform (touches no DLL until `copy_selection()` runs); only
    actually usable on Windows. Reuses a `WindowsInjector` instance purely for its already
    -written modifier-wait and clipboard helpers (`_wait_for_modifiers_released`,
    `_open_clipboard`, `_read_clipboard_unicode_locked`, `_set_clipboard_unicode_locked`,
    `_mark_exclude_from_history_locked`) -- see the module docstring for why; it never calls
    that injector's `inject()`/paste path itself.
    """

    def __init__(self, settings: DesktopSettings | None = None) -> None:
        self._settings = settings or DesktopSettings()
        self._injector = WindowsInjector(self._settings)

    def copy_selection(self, timeout_s: float = DEFAULT_TIMEOUT_S) -> str | None:
        """Copy the current selection in the foreground window and return its text, or None
        if nothing was selected (or the active app did not respond to Ctrl+C) within
        `timeout_s`. Always leaves the clipboard holding whatever it held before this call,
        whether or not a selection was found."""
        _require_windows()

        if not self._injector._wait_for_modifiers_released():
            # The command hotkey's own key(s) are still down after the 1s grace period
            # inject.py's helper allows; sending Ctrl+C now could be read as a different
            # shortcut by the target app. Fail safe: report "nothing captured" rather than
            # risk firing an unintended key combination.
            return None

        if not self._injector._open_clipboard():
            return None
        try:
            backup = self._injector._read_clipboard_unicode_locked()
            before_seq = _user32().GetClipboardSequenceNumber()
        finally:
            _user32().CloseClipboard()

        self._send_ctrl_c()

        changed = wait_until(
            lambda: _user32().GetClipboardSequenceNumber() != before_seq,
            timeout_s=timeout_s,
        )
        if not changed:
            return None

        copied, our_seq = self._read_and_mark_excluded()
        self._restore_clipboard(backup, our_seq)
        return copied

    # -- internals ------------------------------------------------------------

    def _send_ctrl_c(self) -> None:
        _send_events(
            [
                KeyEvent(VK_CONTROL, 0, True, False, 0),
                KeyEvent(VK_C, 0, True, False, 0),
                KeyEvent(VK_C, 0, False, False, 0),
                KeyEvent(VK_CONTROL, 0, False, False, 0),
            ]
        )

    def _read_and_mark_excluded(self) -> tuple[str | None, int | None]:
        """Read whatever the target app just copied, and -- in the same open/close clipboard
        session, so we stay the clipboard's owner -- re-set that same text with the
        exclude-from-history format added, exactly as `WindowsInjector._paste` does for its
        own temporary paste content. This is only ever a few hundred milliseconds before
        `_restore_clipboard` overwrites it with the user's original clipboard text.

        Returns `(copied_text, sequence_number)`: the sequence number is read last, while the
        clipboard is still ours, so `_restore_clipboard` can detect (via
        `GetClipboardSequenceNumber`) whether anything else wrote to the clipboard in the gap
        between this call and the restore -- same guard `WindowsInjector._paste` already uses
        -- and skip the restore rather than clobbering that other write."""
        if not self._injector._open_clipboard():
            return None, None
        try:
            copied = self._injector._read_clipboard_unicode_locked()
            if copied is not None and self._settings.exclude_from_clipboard_history:
                self._injector._set_clipboard_unicode_locked(copied)
                self._injector._mark_exclude_from_history_locked()
            our_seq = _user32().GetClipboardSequenceNumber()
        finally:
            _user32().CloseClipboard()
        return copied, our_seq

    def _restore_clipboard(self, backup: str | None, our_seq: int | None) -> None:
        if backup is None:
            return
        if not self._injector._open_clipboard():
            return
        try:
            # Only restore if the clipboard still holds exactly what we last left it with --
            # if something else (another app, Windows' own Win+V history reader, the user)
            # wrote to it in the meantime, that write must not be silently discarded.
            if our_seq is None or _user32().GetClipboardSequenceNumber() == our_seq:
                self._injector._set_clipboard_unicode_locked(backup)
        finally:
            _user32().CloseClipboard()
