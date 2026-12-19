"""Tests for vaani.desktop.hotkey.

parse_chord and ChordStateMachine are pure logic and run everywhere (including this Linux
sandbox). WindowsHotkeyListener and the exact ctypes struct layouts it relies on can only be
exercised on a real Windows box, so those few checks are skipUnless(sys.platform == "win32").
"""
from __future__ import annotations

import sys
import unittest

from vaani.desktop.hotkey import (
    VK_ESCAPE,
    VK_LCONTROL,
    VK_LMENU,
    VK_LWIN,
    VK_RCONTROL,
    VK_RMENU,
    VK_RWIN,
    VK_SPACE,
    VK_OEM_3,
    Chord,
    ChordStateMachine,
    parse_chord,
)
from vaani.desktop.interfaces import HotkeyEvent


class ParseChordTests(unittest.TestCase):
    def test_generic_ctrl_win(self) -> None:
        chord = parse_chord("ctrl+win")
        self.assertEqual(
            chord.groups,
            (frozenset({VK_LCONTROL, VK_RCONTROL}), frozenset({VK_LWIN, VK_RWIN})),
        )
        self.assertTrue(chord.has_win_or_alt)

    def test_case_insensitive(self) -> None:
        a, b = parse_chord("Ctrl+WIN"), parse_chord("ctrl+win")
        self.assertEqual((a.groups, a.all_vks, a.has_win_or_alt), (b.groups, b.all_vks, b.has_win_or_alt))

    def test_specific_side_only(self) -> None:
        chord = parse_chord("right_alt")
        self.assertEqual(chord.groups, (frozenset({VK_RMENU}),))
        self.assertTrue(chord.has_win_or_alt)
        self.assertNotIn(VK_LMENU, chord.all_vks)

    def test_single_function_key_no_win_alt(self) -> None:
        chord = parse_chord("f9")
        self.assertEqual(chord.groups, (frozenset({0x78}),))  # VK_F9
        self.assertFalse(chord.has_win_or_alt)

    def test_f24(self) -> None:
        self.assertEqual(parse_chord("f24").all_vks, frozenset({0x87}))

    def test_letters_digits_space_backtick(self) -> None:
        self.assertEqual(parse_chord("ctrl+shift+space").groups[-1], frozenset({VK_SPACE}))
        self.assertEqual(parse_chord("alt+`").groups[-1], frozenset({VK_OEM_3}))
        self.assertEqual(parse_chord("a").all_vks, frozenset({ord("A")}))
        self.assertEqual(parse_chord("5").all_vks, frozenset({ord("5")}))

    def test_duplicate_token_deduped(self) -> None:
        a, b = parse_chord("ctrl+ctrl+win"), parse_chord("ctrl+win")
        self.assertEqual((a.groups, a.all_vks, a.has_win_or_alt), (b.groups, b.all_vks, b.has_win_or_alt))

    def test_invalid_key_name_lists_valid_names(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            parse_chord("ctrl+bogus")
        message = str(ctx.exception)
        self.assertIn("bogus", message)
        self.assertIn("left_ctrl", message)

    def test_empty_spec(self) -> None:
        with self.assertRaises(ValueError):
            parse_chord("")
        with self.assertRaises(ValueError):
            parse_chord("   ")

    def test_empty_token_between_pluses(self) -> None:
        with self.assertRaises(ValueError):
            parse_chord("ctrl++win")

    def test_result_is_a_chord(self) -> None:
        self.assertIsInstance(parse_chord("f9"), Chord)


def _chord(spec: str = "ctrl+win") -> Chord:
    return parse_chord(spec)


class ChordStateMachineHoldTests(unittest.TestCase):
    def test_press_release_either_key_order(self) -> None:
        for first, second in [(VK_LCONTROL, VK_LWIN), (VK_LWIN, VK_LCONTROL)]:
            with self.subTest(first=first, second=second):
                machine = ChordStateMachine(_chord(), "hold", min_hold_ms=100, max_hold_s=60)
                self.assertEqual(machine.on_key(first, True, False, 0.0), [])
                self.assertEqual(machine.on_key(second, True, False, 0.0), [HotkeyEvent.PRESS])
                self.assertEqual(machine.on_key(first, False, False, 0.5), [HotkeyEvent.RELEASE])

    def test_tap_shorter_than_min_hold_cancels(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=150, max_hold_s=60)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        press = machine.on_key(VK_LWIN, True, False, 0.0)
        self.assertEqual(press, [HotkeyEvent.PRESS])
        events = machine.on_key(VK_LWIN, False, False, 0.05)
        self.assertEqual(events, [HotkeyEvent.CANCEL])

    def test_hold_past_min_hold_releases(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=150, max_hold_s=60)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        events = machine.on_key(VK_LWIN, False, False, 0.2)
        self.assertEqual(events, [HotkeyEvent.RELEASE])

    def test_auto_repeat_ignored(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=100, max_hold_s=60)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        self.assertEqual(machine.on_key(VK_LWIN, True, False, 0.1), [])
        self.assertEqual(machine.on_key(VK_LCONTROL, True, False, 0.2), [])

    def test_injected_events_ignored(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=100, max_hold_s=60)
        self.assertEqual(machine.on_key(VK_LCONTROL, True, True, 0.0), [])
        self.assertEqual(machine.on_key(VK_LWIN, True, True, 0.0), [])
        self.assertFalse(machine.active)  # injected presses never actually arm the chord

    def test_esc_cancels_while_active(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=100, max_hold_s=60)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        events = machine.on_key(VK_ESCAPE, True, False, 0.2)
        self.assertEqual(events, [HotkeyEvent.CANCEL])
        self.assertFalse(machine.active)
        # the machine is idle again: releasing the (still physically held) chord keys next
        # emits nothing.
        self.assertEqual(machine.on_key(VK_LWIN, False, False, 0.3), [])

    def test_esc_without_an_active_chord_does_nothing(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=100, max_hold_s=60)
        self.assertEqual(machine.on_key(VK_ESCAPE, True, False, 0.0), [])

    def test_extra_non_chord_keys_while_held_do_not_cancel(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=100, max_hold_s=60)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        self.assertEqual(machine.on_key(ord("A"), True, False, 0.1), [])
        self.assertEqual(machine.on_key(ord("A"), False, False, 0.2), [])
        self.assertTrue(machine.active)

    def test_releasing_a_non_chord_key_does_nothing(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=100, max_hold_s=60)
        self.assertEqual(machine.on_key(ord("A"), False, False, 0.0), [])

    def test_max_hold_auto_release_via_tick(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=100, max_hold_s=1.0)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        self.assertEqual(machine.tick(0.5), [])
        self.assertTrue(machine.active)
        self.assertEqual(machine.tick(1.5), [HotkeyEvent.RELEASE])
        self.assertFalse(machine.active)

    def test_max_hold_also_checked_on_next_key_event(self) -> None:
        machine = ChordStateMachine(_chord(), "hold", min_hold_ms=100, max_hold_s=1.0)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        events = machine.on_key(ord("A"), True, False, 2.0)
        self.assertEqual(events, [HotkeyEvent.RELEASE])
        self.assertFalse(machine.active)

    def test_needs_menu_mask_true_for_win_chord(self) -> None:
        machine = ChordStateMachine(_chord("ctrl+win"), "hold", min_hold_ms=100, max_hold_s=60)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        self.assertTrue(machine.needs_menu_mask)

    def test_needs_menu_mask_false_for_f9_chord(self) -> None:
        machine = ChordStateMachine(_chord("f9"), "hold", min_hold_ms=100, max_hold_s=60)
        machine.on_key(0x78, True, False, 0.0)  # VK_F9
        self.assertFalse(machine.needs_menu_mask)

    def test_needs_menu_mask_resets_after_release(self) -> None:
        machine = ChordStateMachine(_chord("ctrl+win"), "hold", min_hold_ms=100, max_hold_s=60)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        machine.on_key(VK_LWIN, False, False, 0.5)
        self.assertFalse(machine.needs_menu_mask)


_WIN_ALT = {VK_LWIN, VK_RWIN, VK_LMENU, VK_RMENU}


def _mask_sends(machine: ChordStateMachine, seq: list[tuple[int, bool, float]]) -> list[int]:
    """Replays the Windows hook's exact order of operations (read needs_menu_mask BEFORE on_key,
    then send the mask on a chord Win/Alt key-up) and returns the vks the mask was sent for."""
    sent = []
    for vk, is_down, t in seq:
        pending = machine.needs_menu_mask
        machine.on_key(vk, is_down, False, t)
        if not is_down and pending and vk in machine.chord.all_vks and vk in _WIN_ALT:
            sent.append(vk)
    return sent


class MenuMaskHookOrderTests(unittest.TestCase):
    """Regression: the mask must still be sent although RELEASE ends the chord in the same call."""

    def _m(self, spec: str = "ctrl+win", mode: str = "hold") -> ChordStateMachine:
        return ChordStateMachine(_chord(spec), mode, min_hold_ms=100, max_hold_s=60)

    def test_win_released_first(self) -> None:
        seq = [(VK_LCONTROL, True, 0), (VK_LWIN, True, 0), (VK_LWIN, False, 1), (VK_LCONTROL, False, 1.1)]
        self.assertEqual(_mask_sends(self._m(), seq), [VK_LWIN])

    def test_ctrl_released_first_then_win(self) -> None:
        seq = [(VK_LCONTROL, True, 0), (VK_LWIN, True, 0), (VK_LCONTROL, False, 1), (VK_LWIN, False, 1.1)]
        self.assertEqual(_mask_sends(self._m(), seq), [VK_LWIN])

    def test_tap_is_masked_too(self) -> None:
        seq = [(VK_LCONTROL, True, 0), (VK_LWIN, True, 0), (VK_LWIN, False, 0.02)]
        self.assertEqual(_mask_sends(self._m(), seq), [VK_LWIN])

    def test_esc_cancel_then_win_up_masked(self) -> None:
        seq = [(VK_LCONTROL, True, 0), (VK_LWIN, True, 0), (VK_ESCAPE, True, 0.5), (VK_LWIN, False, 0.6)]
        self.assertEqual(_mask_sends(self._m(), seq), [VK_LWIN])

    def test_toggle_mode_masks_both_presses(self) -> None:
        press = [(VK_LCONTROL, True, 0), (VK_LWIN, True, 0), (VK_LWIN, False, 0.3), (VK_LCONTROL, False, 0.3)]
        again = [(k, d, t + 5) for k, d, t in press]
        self.assertEqual(_mask_sends(self._m(mode="toggle"), press + again), [VK_LWIN, VK_LWIN])

    def test_plain_win_tap_is_not_masked(self) -> None:
        m = self._m()
        used = [(VK_LCONTROL, True, 0), (VK_LWIN, True, 0), (VK_LWIN, False, 1), (VK_LCONTROL, False, 1)]
        self.assertEqual(_mask_sends(m, used), [VK_LWIN])
        # afterwards the user's normal Win tap must still open the Start menu
        self.assertEqual(_mask_sends(m, [(VK_LWIN, True, 3), (VK_LWIN, False, 3.1)]), [])
        self.assertFalse(m.needs_menu_mask)

    def test_f9_never_masked(self) -> None:
        self.assertEqual(_mask_sends(self._m("f9"), [(0x78, True, 0), (0x78, False, 1)]), [])


class ChordStateMachineToggleTests(unittest.TestCase):
    def test_toggle_requires_a_second_full_press_to_release(self) -> None:
        machine = ChordStateMachine(_chord(), "toggle", min_hold_ms=100, max_hold_s=60)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        press = machine.on_key(VK_LWIN, True, False, 0.0)
        self.assertEqual(press, [HotkeyEvent.PRESS])
        self.assertTrue(machine.active)

        # releasing the keys in toggle mode emits nothing -- the chord stays "pressed" logically
        self.assertEqual(machine.on_key(VK_LWIN, False, False, 0.1), [])
        self.assertEqual(machine.on_key(VK_LCONTROL, False, False, 0.2), [])
        self.assertTrue(machine.active)

        self.assertEqual(machine.on_key(VK_LCONTROL, True, False, 0.3), [])
        release = machine.on_key(VK_LWIN, True, False, 0.3)
        self.assertEqual(release, [HotkeyEvent.RELEASE])
        self.assertFalse(machine.active)

    def test_toggle_esc_cancels(self) -> None:
        machine = ChordStateMachine(_chord(), "toggle", min_hold_ms=100, max_hold_s=60)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        events = machine.on_key(VK_ESCAPE, True, False, 0.1)
        self.assertEqual(events, [HotkeyEvent.CANCEL])
        self.assertFalse(machine.active)

    def test_toggle_max_hold_auto_release(self) -> None:
        machine = ChordStateMachine(_chord(), "toggle", min_hold_ms=100, max_hold_s=1.0)
        machine.on_key(VK_LCONTROL, True, False, 0.0)
        machine.on_key(VK_LWIN, True, False, 0.0)
        self.assertEqual(machine.tick(2.0), [HotkeyEvent.RELEASE])


class ChordStateMachineConstructionTests(unittest.TestCase):
    def test_invalid_mode(self) -> None:
        with self.assertRaises(ValueError):
            ChordStateMachine(_chord(), "bogus", min_hold_ms=100, max_hold_s=60)

    def test_default_clock_used_when_t_omitted(self) -> None:
        times = iter([10.0, 10.0, 10.0])
        machine = ChordStateMachine(
            _chord(), "hold", min_hold_ms=100, max_hold_s=60, clock=lambda: next(times)
        )
        machine.on_key(VK_LCONTROL, True, False)
        events = machine.on_key(VK_LWIN, True, False)
        self.assertEqual(events, [HotkeyEvent.PRESS])


@unittest.skipUnless(sys.platform == "win32", "Win32-only: real struct layout and OS hook")
class WindowsOnlyTests(unittest.TestCase):
    def test_kbdllhookstruct_size_matches_platform(self) -> None:
        import ctypes

        from vaani.desktop.hotkey import KBDLLHOOKSTRUCT

        expected = 24 if ctypes.sizeof(ctypes.c_void_p) == 8 else 20
        self.assertEqual(ctypes.sizeof(KBDLLHOOKSTRUCT), expected)

    def test_input_struct_size_matches_platform(self) -> None:
        import ctypes

        from vaani.desktop.hotkey import INPUT

        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(INPUT), 40)

    def test_listener_start_stop(self) -> None:
        from vaani.desktop.hotkey import WindowsHotkeyListener
        from vaani.desktop.settings import DesktopSettings

        events: list[HotkeyEvent] = []
        listener = WindowsHotkeyListener(DesktopSettings(hotkey="f24"))
        listener.start(events.append)
        try:
            self.assertTrue(listener.running)
        finally:
            listener.stop()
        self.assertFalse(listener.running)


if __name__ == "__main__":
    unittest.main()
