"""Tests for vaani/desktop: interfaces, settings and the test fakes. No network, no mic,
no Win32 -- everything here is logic only, and runs on Linux."""
from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np

from vaani.desktop.interfaces import (
    AppInfo,
    AudioError,
    AudioSource,
    DesktopError,
    ForegroundAppProvider,
    HotkeyError,
    HotkeyEvent,
    HotkeyListener,
    InjectError,
    InjectMethod,
    InjectResult,
    TextInjector,
    accepts_hotkey_chord_arg,
    dispatch_hotkey_callback,
)
from vaani.desktop.settings import DesktopSettings
from desktop_fakes import FakeAudioSource, FakeForegroundApp, FakeHotkey, FakeInjector


def _int16(n, value=0):
    return np.full(n, value, dtype=np.int16)


class EnumTests(unittest.TestCase):
    def test_hotkey_event_values(self):
        self.assertEqual(HotkeyEvent.PRESS.value, "press")
        self.assertEqual(HotkeyEvent.RELEASE.value, "release")
        self.assertEqual(HotkeyEvent.CANCEL.value, "cancel")

    def test_inject_method_values(self):
        self.assertEqual(InjectMethod.TYPED.value, "typed")
        self.assertEqual(InjectMethod.PASTED.value, "pasted")
        self.assertEqual(InjectMethod.CLIPBOARD_ONLY.value, "clipboard_only")
        self.assertEqual(InjectMethod.FAILED.value, "failed")

    def test_enums_are_str_subclasses(self):
        self.assertIsInstance(HotkeyEvent.PRESS, str)
        self.assertIsInstance(InjectMethod.TYPED, str)


class DataclassImmutabilityTests(unittest.TestCase):
    def test_app_info_is_frozen(self):
        app = AppInfo(exe="chrome.exe", title="t", pid=1, elevated=False)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            app.exe = "other.exe"

    def test_inject_result_is_frozen(self):
        result = InjectResult(method=InjectMethod.TYPED, chars=5, elapsed_ms=1.0)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            result.chars = 10

    def test_inject_result_default_error_is_none(self):
        result = InjectResult(method=InjectMethod.PASTED, chars=5, elapsed_ms=1.0)
        self.assertIsNone(result.error)

    def test_app_info_optional_fields_accept_none(self):
        app = AppInfo(exe=None, title="t", pid=None, elevated=None)
        self.assertIsNone(app.exe)
        self.assertIsNone(app.pid)
        self.assertIsNone(app.elevated)


class ErrorHierarchyTests(unittest.TestCase):
    def test_hierarchy(self):
        self.assertTrue(issubclass(HotkeyError, DesktopError))
        self.assertTrue(issubclass(InjectError, DesktopError))
        self.assertTrue(issubclass(AudioError, DesktopError))
        self.assertTrue(issubclass(DesktopError, Exception))


class DesktopSettingsTests(unittest.TestCase):
    def test_defaults(self):
        s = DesktopSettings()
        self.assertEqual(s.hotkey, "ctrl+win")
        self.assertEqual(s.hotkey_mode, "hold")
        self.assertEqual(s.command_hotkey, "right_alt")
        self.assertEqual(s.min_hold_ms, 150)
        self.assertEqual(s.max_hold_s, 120.0)
        self.assertIsNone(s.mic_device)
        self.assertEqual(s.preroll_ms, 300)
        self.assertEqual(s.paste_threshold_chars, 200)
        self.assertEqual(s.type_chunk_units, 50)
        self.assertEqual(s.type_chunk_pause_ms, 5)
        self.assertEqual(s.clipboard_restore_delay_ms, 400)
        self.assertEqual(s.newline_mode, "enter")
        self.assertTrue(s.exclude_from_clipboard_history)
        self.assertTrue(s.beeps)

    def test_is_frozen(self):
        s = DesktopSettings()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            s.hotkey = "f9"

    def test_env_override_str(self):
        s = DesktopSettings.from_env({"VAANI_HOTKEY": "right alt"})
        self.assertEqual(s.hotkey, "right alt")

    def test_env_override_command_hotkey(self):
        s = DesktopSettings.from_env({"VAANI_COMMAND_HOTKEY": "f9"})
        self.assertEqual(s.command_hotkey, "f9")

    def test_env_override_mic_device_uses_short_name(self):
        s = DesktopSettings.from_env({"VAANI_MIC": "USB Microphone"})
        self.assertEqual(s.mic_device, "USB Microphone")

    def test_env_override_mic_device_none(self):
        for value in ("none", "None", ""):
            s = DesktopSettings.from_env({"VAANI_MIC": value})
            self.assertIsNone(s.mic_device, value)

    def test_env_override_float(self):
        s = DesktopSettings.from_env({"VAANI_MIN_HOLD_MS": "200"})
        self.assertEqual(s.min_hold_ms, 200.0)

    def test_env_override_int(self):
        s = DesktopSettings.from_env({"VAANI_PASTE_THRESHOLD_CHARS": "500"})
        self.assertEqual(s.paste_threshold_chars, 500)

    def test_env_override_bool_variants(self):
        for value, expected in [
            ("1", True), ("true", True), ("yes", True),
            ("0", False), ("false", False), ("no", False),
        ]:
            s = DesktopSettings.from_env({"VAANI_BEEPS": value})
            self.assertEqual(s.beeps, expected, value)

    def test_env_override_all_other_fields(self):
        s = DesktopSettings.from_env({
            "VAANI_HOTKEY_MODE": "toggle",
            "VAANI_MAX_HOLD_S": "60",
            "VAANI_PREROLL_MS": "250",
            "VAANI_TYPE_CHUNK_UNITS": "20",
            "VAANI_TYPE_CHUNK_PAUSE_MS": "10",
            "VAANI_CLIPBOARD_RESTORE_DELAY_MS": "600",
            "VAANI_NEWLINE_MODE": "shift_enter",
            "VAANI_EXCLUDE_FROM_CLIPBOARD_HISTORY": "no",
        })
        self.assertEqual(s.hotkey_mode, "toggle")
        self.assertEqual(s.max_hold_s, 60.0)
        self.assertEqual(s.preroll_ms, 250.0)
        self.assertEqual(s.type_chunk_units, 20)
        self.assertEqual(s.type_chunk_pause_ms, 10.0)
        self.assertEqual(s.clipboard_restore_delay_ms, 600.0)
        self.assertEqual(s.newline_mode, "shift_enter")
        self.assertFalse(s.exclude_from_clipboard_history)

    def test_bad_env_value_names_the_variable(self):
        with self.assertRaises(ValueError) as ctx:
            DesktopSettings.from_env({"VAANI_MIN_HOLD_MS": "abc"})
        self.assertIn("VAANI_MIN_HOLD_MS", str(ctx.exception))

    def test_bad_env_bool_names_the_variable(self):
        with self.assertRaises(ValueError) as ctx:
            DesktopSettings.from_env({"VAANI_BEEPS": "maybe"})
        self.assertIn("VAANI_BEEPS", str(ctx.exception))

    def test_validate_empty_hotkey(self):
        with self.assertRaises(ValueError):
            DesktopSettings(hotkey="  ")

    def test_validate_empty_command_hotkey(self):
        with self.assertRaises(ValueError):
            DesktopSettings(command_hotkey="  ")

    def test_validate_hotkey_mode(self):
        with self.assertRaises(ValueError):
            DesktopSettings(hotkey_mode="double-tap")

    def test_validate_newline_mode(self):
        with self.assertRaises(ValueError):
            DesktopSettings(newline_mode="cr")

    def test_validate_positive_fields(self):
        with self.assertRaises(ValueError):
            DesktopSettings(min_hold_ms=0)
        with self.assertRaises(ValueError):
            DesktopSettings(max_hold_s=-1)
        with self.assertRaises(ValueError):
            DesktopSettings(type_chunk_units=0)

    def test_validate_non_negative_fields(self):
        with self.assertRaises(ValueError):
            DesktopSettings(preroll_ms=-1)
        with self.assertRaises(ValueError):
            DesktopSettings(paste_threshold_chars=-1)
        with self.assertRaises(ValueError):
            DesktopSettings(type_chunk_pause_ms=-1)
        with self.assertRaises(ValueError):
            DesktopSettings(clipboard_restore_delay_ms=-1)


class FakeHotkeyTests(unittest.TestCase):
    def test_satisfies_protocol(self):
        self.assertIsInstance(FakeHotkey(), HotkeyListener)

    def test_start_stores_callback_and_fire_invokes_it(self):
        # Legacy one-argument callback (pre-3A): still called with just the event.
        hotkey = FakeHotkey()
        seen = []
        hotkey.start(seen.append)
        hotkey.fire(HotkeyEvent.PRESS)
        hotkey.fire(HotkeyEvent.RELEASE)
        self.assertEqual(seen, [HotkeyEvent.PRESS, HotkeyEvent.RELEASE])

    def test_fire_default_chord_is_dictate(self):
        hotkey = FakeHotkey()
        seen = []
        hotkey.start(lambda event, chord: seen.append((event, chord)))
        hotkey.fire(HotkeyEvent.PRESS)
        self.assertEqual(seen, [(HotkeyEvent.PRESS, "dictate")])

    def test_fire_with_explicit_chord_name(self):
        hotkey = FakeHotkey()
        seen = []
        hotkey.start(lambda event, chord: seen.append((event, chord)))
        hotkey.fire(HotkeyEvent.PRESS, "command")
        hotkey.fire(HotkeyEvent.RELEASE, "command")
        self.assertEqual(seen, [(HotkeyEvent.PRESS, "command"), (HotkeyEvent.RELEASE, "command")])

    def test_running_flag_and_call_counts(self):
        hotkey = FakeHotkey()
        self.assertFalse(hotkey.running)
        hotkey.start(lambda e: None)
        self.assertTrue(hotkey.running)
        hotkey.stop()
        self.assertFalse(hotkey.running)
        self.assertEqual(hotkey.start_calls, 1)
        self.assertEqual(hotkey.stop_calls, 1)

    def test_fire_before_start_is_a_no_op(self):
        hotkey = FakeHotkey()
        hotkey.fire(HotkeyEvent.PRESS)  # must not raise


class HotkeyCallbackDispatchTests(unittest.TestCase):
    """3A: callback(event, chord) is the canonical HotkeyListener.start() signature, but a
    callback that only accepts (event) -- pre-3A code -- must still work unchanged."""

    def test_two_arg_function_accepts_chord(self):
        def cb(event, chord):
            pass

        self.assertTrue(accepts_hotkey_chord_arg(cb))

    def test_one_arg_function_does_not_accept_chord(self):
        def cb(event):
            pass

        self.assertFalse(accepts_hotkey_chord_arg(cb))

    def test_bound_method_with_only_self_and_event(self):
        class Receiver:
            def on_event(self, event):
                pass

        self.assertFalse(accepts_hotkey_chord_arg(Receiver().on_event))

    def test_var_positional_accepts_chord(self):
        self.assertTrue(accepts_hotkey_chord_arg(lambda *args: None))

    def test_list_append_builtin_does_not_accept_chord(self):
        # list.append has exactly one introspectable positional parameter on Python 3.12.
        self.assertFalse(accepts_hotkey_chord_arg([].append))

    def test_dispatch_calls_one_arg_callback_with_event_only(self):
        seen = []
        dispatch_hotkey_callback(seen.append, HotkeyEvent.PRESS, "dictate")
        self.assertEqual(seen, [HotkeyEvent.PRESS])

    def test_dispatch_calls_two_arg_callback_with_event_and_chord(self):
        seen = []
        dispatch_hotkey_callback(lambda e, c: seen.append((e, c)), HotkeyEvent.PRESS, "command")
        self.assertEqual(seen, [(HotkeyEvent.PRESS, "command")])


class FakeInjectorTests(unittest.TestCase):
    def test_satisfies_protocol(self):
        self.assertIsInstance(FakeInjector(), TextInjector)

    def test_records_calls_and_returns_configured_method(self):
        injector = FakeInjector(result_method=InjectMethod.PASTED)
        app = AppInfo(exe="code.exe", title="t", pid=1, elevated=False)
        result = injector.inject("hello world", app=app)
        self.assertEqual(result.method, InjectMethod.PASTED)
        self.assertEqual(result.chars, len("hello world"))
        self.assertEqual(injector.calls, [("hello world", app)])

    def test_default_method_is_typed(self):
        injector = FakeInjector()
        result = injector.inject("x")
        self.assertEqual(result.method, InjectMethod.TYPED)


class FakeForegroundAppTests(unittest.TestCase):
    def test_satisfies_protocol(self):
        self.assertIsInstance(FakeForegroundApp([AppInfo(None, "t", None, None)]), ForegroundAppProvider)

    def test_returns_in_turn_then_repeats_last(self):
        apps = [
            AppInfo(exe="a.exe", title="A", pid=1, elevated=False),
            AppInfo(exe="b.exe", title="B", pid=2, elevated=True),
        ]
        fake = FakeForegroundApp(apps)
        self.assertEqual(fake.current(), apps[0])
        self.assertEqual(fake.current(), apps[1])
        self.assertEqual(fake.current(), apps[1])
        self.assertEqual(fake.current(), apps[1])

    def test_empty_list_rejected(self):
        with self.assertRaises(ValueError):
            FakeForegroundApp([])


class FakeAudioSourceTests(unittest.TestCase):
    def test_satisfies_protocol(self):
        self.assertIsInstance(FakeAudioSource(frames=[]), AudioSource)

    def test_read_before_capture_returns_none(self):
        source = FakeAudioSource(frames=[_int16(512, 1)])
        source.open()
        self.assertIsNone(source.read(0.1))

    def test_preroll_released_at_start_capture_then_frames_in_order(self):
        preroll = [_int16(512, 9)]
        frames = [_int16(512, 1), _int16(512, 2)]
        source = FakeAudioSource(frames=frames, preroll=preroll)
        source.open()
        source.start_capture()
        got = [source.read(0.1), source.read(0.1), source.read(0.1)]
        self.assertEqual([g[0] for g in got], [9, 1, 2])

    def test_returns_none_when_exhausted(self):
        source = FakeAudioSource(frames=[_int16(512, 1)])
        source.open()
        source.start_capture()
        source.read(0.1)
        self.assertIsNone(source.read(0.1))

    def test_stop_capture_then_read_returns_none(self):
        source = FakeAudioSource(frames=[_int16(512, 1), _int16(512, 2)])
        source.open()
        source.start_capture()
        source.stop_capture()
        self.assertIsNone(source.read(0.1))

    def test_overflows_defaults_to_zero(self):
        source = FakeAudioSource(frames=[])
        self.assertEqual(source.overflows, 0)

    def test_close_resets_state(self):
        source = FakeAudioSource(frames=[_int16(512, 1)])
        source.open()
        source.start_capture()
        source.close()
        self.assertFalse(source.opened)
        self.assertFalse(source.capturing)
        self.assertEqual(source.close_calls, 1)


class NoHeavyImportsTests(unittest.TestCase):
    def test_importing_desktop_does_not_pull_in_heavy_deps(self):
        repo_root = os.path.dirname(os.path.dirname(__file__))
        script = (
            "import sys\n"
            f"sys.path.insert(0, {repo_root!r})\n"
            "import vaani.desktop\n"
            "heavy = ('sounddevice',)\n"
            "loaded = [m for m in heavy if m in sys.modules]\n"
            "print(','.join(loaded))\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-c", script],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "", f"unexpectedly loaded: {result.stdout.strip()}")


if __name__ == "__main__":
    unittest.main()
