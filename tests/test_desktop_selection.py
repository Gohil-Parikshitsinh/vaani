"""Tests for vaani.desktop.selection: pure polling logic (every platform) plus Windows-only
checks for the real clipboard round-trip, following the split used by
tests/test_desktop_inject.py."""
from __future__ import annotations

import os
import sys
import unittest
import unittest.mock

from vaani.desktop.selection import DEFAULT_POLL_INTERVAL_S, WindowsSelection, wait_until
from vaani.desktop.settings import DesktopSettings


class _FakeClock:
    """A monotonic-looking clock that only advances when `advance()` is called -- lets tests
    assert exactly how many times `sleep`/`predicate` were invoked without any real waiting."""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class WaitUntilTests(unittest.TestCase):
    def test_true_immediately_needs_no_sleep(self) -> None:
        clock = _FakeClock()
        sleeps: list[float] = []
        result = wait_until(
            lambda: True,
            timeout_s=1.0,
            sleep=sleeps.append,
            now=clock.now,
        )
        self.assertTrue(result)
        self.assertEqual(sleeps, [])

    def test_becomes_true_after_a_few_polls(self) -> None:
        clock = _FakeClock()
        calls = {"n": 0}

        def predicate() -> bool:
            calls["n"] += 1
            return calls["n"] >= 3

        def sleep(seconds: float) -> None:
            clock.advance(seconds)

        result = wait_until(predicate, timeout_s=1.0, poll_interval_s=0.1, sleep=sleep, now=clock.now)
        self.assertTrue(result)
        self.assertEqual(calls["n"], 3)

    def test_times_out_when_predicate_never_true(self) -> None:
        clock = _FakeClock()

        def sleep(seconds: float) -> None:
            clock.advance(seconds)

        result = wait_until(lambda: False, timeout_s=0.3, poll_interval_s=0.1, sleep=sleep, now=clock.now)
        self.assertFalse(result)

    def test_zero_timeout_false_predicate_returns_false_without_sleeping(self) -> None:
        clock = _FakeClock()
        sleeps: list[float] = []
        result = wait_until(lambda: False, timeout_s=0.0, sleep=sleeps.append, now=clock.now)
        self.assertFalse(result)
        self.assertEqual(sleeps, [])

    def test_zero_timeout_true_predicate_still_returns_true(self) -> None:
        clock = _FakeClock()
        result = wait_until(lambda: True, timeout_s=0.0, now=clock.now)
        self.assertTrue(result)

    def test_negative_timeout_raises(self) -> None:
        with self.assertRaises(ValueError):
            wait_until(lambda: True, timeout_s=-0.1)

    def test_default_poll_interval_is_positive(self) -> None:
        self.assertGreater(DEFAULT_POLL_INTERVAL_S, 0)

    def test_uses_given_poll_interval(self) -> None:
        clock = _FakeClock()
        intervals: list[float] = []

        def sleep(seconds: float) -> None:
            intervals.append(seconds)
            clock.advance(seconds)

        wait_until(lambda: clock.t >= 0.5, timeout_s=1.0, poll_interval_s=0.25, sleep=sleep, now=clock.now)
        self.assertTrue(all(i == 0.25 for i in intervals))


class WindowsSelectionConstructionTests(unittest.TestCase):
    """These must pass on every platform: constructing WindowsSelection touches no DLL."""

    def test_constructs_with_default_settings(self) -> None:
        selection = WindowsSelection()
        self.assertIsInstance(selection._settings, DesktopSettings)

    def test_constructs_with_given_settings(self) -> None:
        settings = DesktopSettings(command_hotkey="right_alt")
        selection = WindowsSelection(settings)
        self.assertIs(selection._settings, settings)


class CopySelectionNonWindowsTests(unittest.TestCase):
    def test_raises_oserror_off_windows(self) -> None:
        if sys.platform == "win32":
            self.skipTest("this checks the non-Windows short-circuit")
        with self.assertRaises(OSError):
            WindowsSelection().copy_selection()


@unittest.skipUnless(sys.platform == "win32", "real clipboard/keyboard access only works on Windows")
@unittest.skipUnless(
    os.environ.get("VAANI_TEST_SELECTION") == "1",
    "set VAANI_TEST_SELECTION=1 to send a real synthetic Ctrl+C (see module docstring below "
    "for why this must never run unattended in CI)",
)
class WindowsSelectionLiveClipboardTests(unittest.TestCase):
    """DANGEROUS TO RUN UNATTENDED: this sends a real SendInput Ctrl+C keypress. Whatever
    window currently has keyboard focus receives it -- on an interactive machine that's
    whatever the user was last using, which is the point (this is exactly what
    copy_selection() does for real); but on an unattended CI runner, if the console/terminal
    hosting the test process itself has focus, Windows' console host can interpret a Ctrl+C
    keypress as a break/interrupt signal, which can leave the job hung waiting on an
    interactive prompt ("Terminate batch job (Y/N)?") that will never be answered -- observed
    live on GitHub's windows-latest runners during this phase's own CI run, which is why this
    class is gated behind an explicit VAANI_TEST_SELECTION=1 opt-in on top of the usual
    Windows-only skip, never run by `ci.yml`. Run it locally on a real Windows machine, with a
    normal foreground window (not this test's own console) holding focus, if you need to
    verify this by hand."""
    def test_copy_selection_timeout_leaves_clipboard_restored(self) -> None:
        # CI (and any run without a real selected-text window in the foreground) has nothing
        # for the synthetic Ctrl+C to copy, so the clipboard sequence number should never
        # change: copy_selection() must time out, return None, and leave the clipboard exactly
        # as it found it.
        from vaani.desktop.inject import WindowsInjector, _user32

        settings = DesktopSettings()
        injector = WindowsInjector(settings)
        marker = "vaani-test-selection-\u0939\u093f\u0928\u094d\u0926\u0940"
        ok = injector._open_clipboard()
        self.assertTrue(ok)
        try:
            self.assertTrue(injector._set_clipboard_unicode_locked(marker))
        finally:
            _user32().CloseClipboard()

        selection = WindowsSelection(settings)
        result = selection.copy_selection(timeout_s=0.2)
        self.assertIsNone(result)

        ok = injector._open_clipboard()
        self.assertTrue(ok)
        try:
            readback = injector._read_clipboard_unicode_locked()
        finally:
            _user32().CloseClipboard()
        self.assertEqual(readback, marker)


class RestoreClipboardSequenceGuardTests(unittest.TestCase):
    """Pure (mocked Win32) coverage of the sequence-number guard, runnable on any platform --
    regression for a bug where _restore_clipboard() unconditionally overwrote the clipboard
    even if something else had written to it since _read_and_mark_excluded() last touched it
    (the same guard WindowsInjector._paste() already applies before its own restore)."""

    def _selection_with_mocked_injector(self) -> WindowsSelection:
        selection = WindowsSelection(DesktopSettings())
        selection._injector = unittest.mock.Mock()
        selection._injector._open_clipboard.return_value = True
        return selection

    def test_restores_when_sequence_number_unchanged(self) -> None:
        selection = self._selection_with_mocked_injector()
        with unittest.mock.patch("vaani.desktop.selection._user32") as user32:
            user32.return_value.GetClipboardSequenceNumber.return_value = 42
            selection._restore_clipboard("original text", our_seq=42)
        selection._injector._set_clipboard_unicode_locked.assert_called_once_with("original text")

    def test_skips_restore_when_something_else_wrote_in_between(self) -> None:
        selection = self._selection_with_mocked_injector()
        with unittest.mock.patch("vaani.desktop.selection._user32") as user32:
            user32.return_value.GetClipboardSequenceNumber.return_value = 43  # changed since our_seq
            selection._restore_clipboard("original text", our_seq=42)
        selection._injector._set_clipboard_unicode_locked.assert_not_called()

    def test_restores_unconditionally_when_sequence_unknown(self) -> None:
        # our_seq=None means _read_and_mark_excluded() never got to read one (e.g. it could
        # not open the clipboard at all) -- best effort: fall back to the old unconditional
        # restore rather than never restoring.
        selection = self._selection_with_mocked_injector()
        with unittest.mock.patch("vaani.desktop.selection._user32") as user32:
            user32.return_value.GetClipboardSequenceNumber.return_value = 99
            selection._restore_clipboard("original text", our_seq=None)
        selection._injector._set_clipboard_unicode_locked.assert_called_once_with("original text")

    def test_no_backup_is_a_no_op(self) -> None:
        selection = self._selection_with_mocked_injector()
        selection._restore_clipboard(None, our_seq=42)
        selection._injector._open_clipboard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
