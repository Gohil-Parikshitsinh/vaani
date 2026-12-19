"""Tests for vaani.desktop.inject: pure logic (every platform) plus Windows-only checks for
the ctypes struct layout and the real clipboard round-trip."""
from __future__ import annotations

import ctypes
import sys
import unittest

from vaani.desktop.inject import (
    APPS_THAT_DROP_SYNTHETIC_UNICODE,
    INPUT,
    VK_RETURN,
    VK_TAB,
    InjectStrategy,
    KeyEvent,
    Plan,
    build_key_events,
    chunk,
    own_process_elevated,
    plan_injection,
    utf16_units,
)
from vaani.desktop.interfaces import AppInfo, InjectMethod
from vaani.desktop.settings import DesktopSettings


def _app(exe: str | None = "notepad.exe", elevated: bool | None = False) -> AppInfo:
    return AppInfo(exe=exe, title="t", pid=123, elevated=elevated)


class UTF16UnitsTests(unittest.TestCase):
    def test_ascii(self) -> None:
        self.assertEqual(utf16_units("Hi"), [ord("H"), ord("i")])

    def test_empty(self) -> None:
        self.assertEqual(utf16_units(""), [])

    def test_hindi_combining_marks(self) -> None:
        # "नमस्ते" -- combining vowel signs and the virama are each their own code point /
        # code unit (all within the BMP), so unit count == character count here.
        text = "नमस्ते"
        units = utf16_units(text)
        self.assertEqual(len(units), len(text))
        self.assertEqual(units, [ord(c) for c in text])

    def test_gujarati(self) -> None:
        text = "નમસ્તે"
        units = utf16_units(text)
        self.assertEqual(units, [ord(c) for c in text])

    def test_emoji_surrogate_pair(self) -> None:
        # U+1F600 GRINNING FACE is outside the BMP -> one surrogate pair (2 units).
        units = utf16_units("\U0001F600")
        self.assertEqual(len(units), 2)
        self.assertEqual(units[0], 0xD83D)
        self.assertEqual(units[1], 0xDE00)

    def test_mixed_text_with_emoji(self) -> None:
        units = utf16_units("hi\U0001F600!")
        self.assertEqual(units, [ord("h"), ord("i"), 0xD83D, 0xDE00, ord("!")])

    def test_crlf_normalized(self) -> None:
        self.assertEqual(utf16_units("a\r\nb"), [ord("a"), ord("\n"), ord("b")])

    def test_lone_cr_normalized(self) -> None:
        self.assertEqual(utf16_units("a\rb"), [ord("a"), ord("\n"), ord("b")])


class PlanInjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = DesktopSettings(paste_threshold_chars=200)

    def test_empty_text_is_nothing(self) -> None:
        plan = plan_injection("", settings=self.settings, app=_app(), own_elevated=False)
        self.assertEqual(plan.strategy, InjectStrategy.NOTHING)

    def test_short_text_types(self) -> None:
        plan = plan_injection("hello", settings=self.settings, app=_app(), own_elevated=False)
        self.assertEqual(plan.strategy, InjectStrategy.TYPE)
        self.assertIsNone(plan.reason)

    def test_long_text_pastes(self) -> None:
        text = "x" * 201
        plan = plan_injection(text, settings=self.settings, app=_app(), own_elevated=False)
        self.assertEqual(plan.strategy, InjectStrategy.PASTE)
        self.assertIsNotNone(plan.reason)

    def test_text_at_threshold_types(self) -> None:
        text = "x" * 200
        plan = plan_injection(text, settings=self.settings, app=_app(), own_elevated=False)
        self.assertEqual(plan.strategy, InjectStrategy.TYPE)

    def test_elevated_app_blocks_when_we_are_not_elevated(self) -> None:
        plan = plan_injection(
            "hi", settings=self.settings, app=_app(elevated=True), own_elevated=False
        )
        self.assertEqual(plan.strategy, InjectStrategy.CLIPBOARD_ONLY)
        self.assertIn("elevated", plan.reason)

    def test_elevated_app_ok_when_we_are_also_elevated(self) -> None:
        plan = plan_injection(
            "hi", settings=self.settings, app=_app(elevated=True), own_elevated=True
        )
        self.assertEqual(plan.strategy, InjectStrategy.TYPE)

    def test_elevated_none_is_not_treated_as_elevated(self) -> None:
        plan = plan_injection(
            "hi", settings=self.settings, app=_app(elevated=None), own_elevated=False
        )
        self.assertEqual(plan.strategy, InjectStrategy.TYPE)

    def test_no_app_info_still_works(self) -> None:
        plan = plan_injection("hi", settings=self.settings, app=None, own_elevated=False)
        self.assertEqual(plan.strategy, InjectStrategy.TYPE)

    def test_app_in_drops_unicode_set_pastes(self) -> None:
        plan = plan_injection(
            "hi",
            settings=self.settings,
            app=_app(exe="oldconsole.exe"),
            own_elevated=False,
            apps_that_drop_unicode=frozenset({"oldconsole.exe"}),
        )
        self.assertEqual(plan.strategy, InjectStrategy.PASTE)

    def test_drops_unicode_set_is_case_insensitive(self) -> None:
        plan = plan_injection(
            "hi",
            settings=self.settings,
            app=_app(exe="OldConsole.EXE"),
            own_elevated=False,
            apps_that_drop_unicode=frozenset({"oldconsole.exe"}),
        )
        self.assertEqual(plan.strategy, InjectStrategy.PASTE)

    def test_default_drops_unicode_set_is_empty(self) -> None:
        self.assertEqual(APPS_THAT_DROP_SYNTHETIC_UNICODE, frozenset())

    def test_elevated_takes_priority_over_paste_threshold(self) -> None:
        # Even very long text on an elevated app should be clipboard_only, not "paste".
        plan = plan_injection(
            "x" * 1000, settings=self.settings, app=_app(elevated=True), own_elevated=False
        )
        self.assertEqual(plan.strategy, InjectStrategy.CLIPBOARD_ONLY)


class BuildKeyEventsTests(unittest.TestCase):
    def test_letters_produce_down_up_unicode_pairs(self) -> None:
        events = build_key_events("ab", "enter")
        self.assertEqual(len(events), 4)
        self.assertEqual(events[0], KeyEvent(0, ord("a"), True, True, 0))
        self.assertEqual(events[1], KeyEvent(0, ord("a"), False, True, 0))
        self.assertEqual(events[2], KeyEvent(0, ord("b"), True, True, 1))
        self.assertEqual(events[3], KeyEvent(0, ord("b"), False, True, 1))

    def test_newline_enter_mode(self) -> None:
        events = build_key_events("\n", "enter")
        self.assertEqual(len(events), 2)
        self.assertTrue(all(not e.unicode for e in events))
        self.assertTrue(all(e.vk == VK_RETURN for e in events))
        self.assertEqual([e.down for e in events], [True, False])

    def test_newline_shift_enter_mode(self) -> None:
        events = build_key_events("\n", "shift_enter")
        self.assertEqual(len(events), 4)
        vks = [e.vk for e in events]
        downs = [e.down for e in events]
        self.assertEqual(vks[0], 0x10)  # VK_SHIFT down
        self.assertEqual(vks[1], VK_RETURN)
        self.assertEqual(vks[2], VK_RETURN)
        self.assertEqual(vks[3], 0x10)  # VK_SHIFT up
        self.assertEqual(downs, [True, True, False, False])
        # All four events belong to the same atomic group (never split across a chunk).
        self.assertEqual(len({e.group for e in events}), 1)

    def test_tab(self) -> None:
        events = build_key_events("\t", "enter")
        self.assertEqual(len(events), 2)
        self.assertTrue(all(e.vk == VK_TAB for e in events))
        self.assertTrue(all(not e.unicode for e in events))

    def test_surrogate_pair_single_group(self) -> None:
        events = build_key_events("\U0001F600", "enter")
        self.assertEqual(len(events), 4)  # 2 units x (down, up)
        self.assertEqual(len({e.group for e in events}), 1)
        self.assertTrue(all(e.unicode for e in events))
        self.assertEqual(events[0].scan, 0xD83D)
        self.assertEqual(events[2].scan, 0xDE00)

    def test_two_lines_newline_normalized_first(self) -> None:
        events = build_key_events("a\r\nb", "enter")
        # a (down,up) + enter (down,up) + b (down,up) = 6 events, 3 groups
        self.assertEqual(len(events), 6)
        self.assertEqual(len({e.group for e in events}), 3)


class ChunkTests(unittest.TestCase):
    def test_rejects_non_positive_size(self) -> None:
        with self.assertRaises(ValueError):
            chunk([], 0)

    def test_empty_events(self) -> None:
        self.assertEqual(chunk([], 10), [])

    def test_never_splits_a_down_up_pair(self) -> None:
        events = build_key_events("abcdef", "enter")  # 6 groups of 2 events = 12 events
        chunks = chunk(events, 3)  # not a multiple of 2 on purpose
        # Every down must be followed immediately by its matching up, in the same chunk.
        for group in chunks:
            self.assertEqual(len(group) % 2, 0)
            for i in range(0, len(group), 2):
                self.assertTrue(group[i].down)
                self.assertFalse(group[i + 1].down)
                self.assertEqual(group[i].scan, group[i + 1].scan)

    def test_never_splits_a_surrogate_pair(self) -> None:
        events = build_key_events("a\U0001F600b", "enter")  # groups: a(2), emoji(4), b(2)
        chunks = chunk(events, 3)
        # Find which chunk holds the emoji's 4 events; they must all be together.
        emoji_scans = {0xD83D, 0xDE00}
        for group in chunks:
            scans_here = {e.scan for e in group if e.unicode}
            if scans_here & emoji_scans:
                self.assertEqual(sum(1 for e in group if e.scan in emoji_scans), 4)

    def test_reassembles_to_original_events(self) -> None:
        events = build_key_events("hello world", "enter")
        chunks = chunk(events, 5)
        flat = [e for group in chunks for e in group]
        self.assertEqual(flat, events)

    def test_large_size_yields_one_chunk(self) -> None:
        events = build_key_events("hi", "enter")
        self.assertEqual(chunk(events, 1000), [events])


class Plan2Tests(unittest.TestCase):
    def test_plan_is_frozen(self) -> None:
        plan = Plan(InjectStrategy.TYPE)
        with self.assertRaises(Exception):
            plan.strategy = InjectStrategy.PASTE  # type: ignore[misc]


class OwnProcessElevatedTests(unittest.TestCase):
    def test_false_on_non_windows(self) -> None:
        if sys.platform == "win32":
            self.skipTest("this checks the non-Windows short-circuit")
        self.assertFalse(own_process_elevated())


@unittest.skipUnless(sys.platform == "win32", "Win32 struct layout only matters on Windows")
class WindowsStructTests(unittest.TestCase):
    def test_input_struct_size_matches_platform(self) -> None:
        expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(INPUT), expected)


@unittest.skipUnless(sys.platform == "win32", "real clipboard access only works on Windows")
class WindowsClipboardTests(unittest.TestCase):
    def test_clipboard_round_trip(self) -> None:
        from vaani.desktop.inject import WindowsInjector

        injector = WindowsInjector(DesktopSettings())
        marker = "vaani-test-clipboard-\u0939\u093f\u0928\u094d\u0926\u0940"
        ok = injector._open_clipboard()
        self.assertTrue(ok)
        try:
            self.assertTrue(injector._set_clipboard_unicode_locked(marker))
            readback = injector._read_clipboard_unicode_locked()
        finally:
            from vaani.desktop.inject import _user32

            _user32().CloseClipboard()
        self.assertEqual(readback, marker)


if __name__ == "__main__":
    unittest.main()
