"""Tests for vaani.dictation.profiles: the PROFILES table and profile_for_app mapping."""
from __future__ import annotations

import unittest

from vaani.dictation.profiles import PROFILES, Profile, profile_for_app

_FORMAL_APPS = ["outlook.exe", "olk.exe", "thunderbird.exe"]
_CASUAL_APPS = ["whatsapp.exe", "whatsapp.root.exe", "telegram.exe", "slack.exe", "discord.exe"]
_VERBATIM_APPS = [
    "code.exe", "cursor.exe", "windowsterminal.exe", "cmd.exe", "powershell.exe",
    "pwsh.exe", "pycharm64.exe", "idea64.exe", "devenv.exe",
]
_NEUTRAL_APPS = [
    "winword.exe", "notepad.exe", "obsidian.exe", "notion.exe",
    "chrome.exe", "msedge.exe", "firefox.exe",
]


class ProfilesTableTests(unittest.TestCase):
    def test_four_profiles_exist(self) -> None:
        self.assertEqual(set(PROFILES), {"neutral", "formal", "casual", "verbatim"})

    def test_profile_name_matches_key(self) -> None:
        for name, profile in PROFILES.items():
            self.assertEqual(profile.name, name)

    def test_only_verbatim_skips_the_llm(self) -> None:
        for name, profile in PROFILES.items():
            with self.subTest(name=name):
                self.assertEqual(profile.use_llm, name != "verbatim")

    def test_every_profile_has_instructions(self) -> None:
        for name, profile in PROFILES.items():
            with self.subTest(name=name):
                self.assertTrue(profile.instructions.strip())

    def test_profile_is_frozen(self) -> None:
        with self.assertRaises(Exception):
            PROFILES["neutral"].name = "other"  # type: ignore[misc]


class ProfileForAppDefaultMappingTests(unittest.TestCase):
    def test_formal_apps(self) -> None:
        for exe in _FORMAL_APPS:
            with self.subTest(exe=exe):
                self.assertEqual(profile_for_app(exe), PROFILES["formal"])

    def test_casual_apps(self) -> None:
        for exe in _CASUAL_APPS:
            with self.subTest(exe=exe):
                self.assertEqual(profile_for_app(exe), PROFILES["casual"])

    def test_verbatim_apps(self) -> None:
        for exe in _VERBATIM_APPS:
            with self.subTest(exe=exe):
                self.assertEqual(profile_for_app(exe), PROFILES["verbatim"])

    def test_neutral_apps_including_browsers(self) -> None:
        for exe in _NEUTRAL_APPS:
            with self.subTest(exe=exe):
                self.assertEqual(profile_for_app(exe), PROFILES["neutral"])


class ProfileForAppCaseInsensitivityTests(unittest.TestCase):
    def test_uppercase_exe_name(self) -> None:
        self.assertEqual(profile_for_app("OUTLOOK.EXE"), PROFILES["formal"])

    def test_mixed_case_exe_name(self) -> None:
        self.assertEqual(profile_for_app("WhatsApp.exe"), PROFILES["casual"])

    def test_surrounding_whitespace_ignored(self) -> None:
        self.assertEqual(profile_for_app("  code.exe  "), PROFILES["verbatim"])


class ProfileForAppOverridesTests(unittest.TestCase):
    def test_override_wins_over_default_mapping(self) -> None:
        result = profile_for_app("outlook.exe", overrides={"outlook.exe": "casual"})
        self.assertEqual(result, PROFILES["casual"])

    def test_override_wins_for_unknown_app(self) -> None:
        result = profile_for_app("myapp.exe", overrides={"myapp.exe": "formal"})
        self.assertEqual(result, PROFILES["formal"])

    def test_override_is_case_insensitive(self) -> None:
        result = profile_for_app("MyApp.EXE", overrides={"myapp.exe": "verbatim"})
        self.assertEqual(result, PROFILES["verbatim"])

    def test_override_for_a_different_app_does_not_apply(self) -> None:
        result = profile_for_app("outlook.exe", overrides={"slack.exe": "casual"})
        self.assertEqual(result, PROFILES["formal"])


class ProfileForAppUnknownOrNoneTests(unittest.TestCase):
    def test_none_is_neutral(self) -> None:
        self.assertEqual(profile_for_app(None), PROFILES["neutral"])

    def test_empty_string_is_neutral(self) -> None:
        self.assertEqual(profile_for_app(""), PROFILES["neutral"])

    def test_unknown_app_is_neutral(self) -> None:
        self.assertEqual(profile_for_app("some_random_app.exe"), PROFILES["neutral"])

    def test_no_overrides_argument_defaults_to_none(self) -> None:
        self.assertEqual(profile_for_app("outlook.exe"), PROFILES["formal"])


if __name__ == "__main__":
    unittest.main()
