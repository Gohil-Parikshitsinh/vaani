"""Tests for vaani.desktop.window: pure logic (exe_from_path, resolve_uwp, app_profile) runs
on any platform; WindowsForegroundApp itself is only exercised on Windows."""
from __future__ import annotations

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from vaani.desktop.interfaces import AppInfo, ForegroundAppProvider
from vaani.desktop.window import app_profile, exe_from_path, resolve_uwp


class ExeFromPathTests(unittest.TestCase):
    def test_none_is_none(self) -> None:
        self.assertIsNone(exe_from_path(None))

    def test_empty_is_none(self) -> None:
        self.assertIsNone(exe_from_path(""))

    def test_whitespace_only_is_none(self) -> None:
        self.assertIsNone(exe_from_path("   "))

    def test_full_windows_path(self) -> None:
        self.assertEqual(
            exe_from_path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            "chrome.exe",
        )

    def test_lowercases(self) -> None:
        self.assertEqual(exe_from_path(r"C:\Windows\System32\NOTEPAD.EXE"), "notepad.exe")

    def test_bare_name(self) -> None:
        self.assertEqual(exe_from_path("Chrome.exe"), "chrome.exe")

    def test_forward_slashes(self) -> None:
        self.assertEqual(exe_from_path("C:/Program Files/App/code.exe"), "code.exe")

    def test_trailing_whitespace_on_whole_path(self) -> None:
        self.assertEqual(exe_from_path(r"C:\Windows\System32\cmd.exe   "), "cmd.exe")

    def test_space_before_name(self) -> None:
        self.assertEqual(exe_from_path(r"C:\Windows\System32\ cmd.exe"), "cmd.exe")

    def test_trailing_separator_has_no_file_name(self) -> None:
        self.assertIsNone(exe_from_path(r"C:\Program Files\App\\"))

    def test_mixed_separators(self) -> None:
        self.assertEqual(exe_from_path(r"C:\Program Files/App\chrome.exe"), "chrome.exe")


class ResolveUwpTests(unittest.TestCase):
    def test_distinct_child_wins(self) -> None:
        exe = resolve_uwp(100, [(100, "applicationframehost.exe"), (200, "whatsapp.exe")])
        self.assertEqual(exe, "whatsapp.exe")

    def test_first_distinct_child_wins(self) -> None:
        exe = resolve_uwp(100, [(200, "calculator.exe"), (300, "other.exe")])
        self.assertEqual(exe, "calculator.exe")

    def test_no_children_keeps_frame_host(self) -> None:
        exe = resolve_uwp(100, [])
        self.assertEqual(exe, "applicationframehost.exe")

    def test_only_same_pid_children_keeps_frame_host(self) -> None:
        exe = resolve_uwp(100, [(100, "applicationframehost.exe"), (100, "applicationframehost.exe")])
        self.assertEqual(exe, "applicationframehost.exe")


class AppProfileTests(unittest.TestCase):
    def _app(self, exe: str | None) -> AppInfo:
        return AppInfo(exe=exe, title="t", pid=1234, elevated=False)

    def test_outlook_is_formal(self) -> None:
        self.assertEqual(app_profile(self._app("outlook.exe")).name, "formal")

    def test_whatsapp_is_casual(self) -> None:
        self.assertEqual(app_profile(self._app("whatsapp.exe")).name, "casual")

    def test_code_is_verbatim(self) -> None:
        self.assertEqual(app_profile(self._app("code.exe")).name, "verbatim")

    def test_chrome_is_neutral(self) -> None:
        self.assertEqual(app_profile(self._app("chrome.exe")).name, "neutral")

    def test_none_exe_is_neutral(self) -> None:
        self.assertEqual(app_profile(self._app(None)).name, "neutral")

    def test_unknown_exe_is_neutral(self) -> None:
        self.assertEqual(app_profile(self._app("some_unknown_app.exe")).name, "neutral")

    def test_case_insensitive(self) -> None:
        self.assertEqual(app_profile(self._app("OUTLOOK.EXE")).name, "formal")

    def test_overrides_win(self) -> None:
        profile = app_profile(self._app("chrome.exe"), overrides={"chrome.exe": "verbatim"})
        self.assertEqual(profile.name, "verbatim")


@unittest.skipUnless(sys.platform == "win32", "WindowsForegroundApp needs real Win32 APIs")
class WindowsForegroundAppLiveTests(unittest.TestCase):
    def test_current_returns_nonempty_exe_quickly(self) -> None:
        from vaani.desktop.window import WindowsForegroundApp

        provider = WindowsForegroundApp()
        self.assertIsInstance(provider, ForegroundAppProvider)

        start = time.perf_counter()
        app = provider.current()
        elapsed_ms = (time.perf_counter() - start) * 1000

        self.assertTrue(app.exe)
        self.assertLess(elapsed_ms, 50)


@unittest.skipIf(sys.platform == "win32", "constructor guard only matters off Windows")
class WindowsForegroundAppOffWindowsTests(unittest.TestCase):
    def test_constructor_refuses_off_windows(self) -> None:
        from vaani.desktop.window import WindowsForegroundApp

        with self.assertRaises(RuntimeError):
            WindowsForegroundApp()


if __name__ == "__main__":
    unittest.main()
