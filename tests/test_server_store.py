"""Tests for vaani.server.store: SettingsStore (settings.json) and HistoryStore (history.db).

Everything here uses a tempfile directory as VAANI_HOME (or an explicit path / in-memory
SQLite): the real %APPDATA%\\Vaani / ~/.config/vaani folder is never touched.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from vaani.server.store import (
    ALL_FIELDS,
    MAX_HISTORY_ENTRIES,
    RESTART_FIELDS,
    HistoryStore,
    SettingsStore,
    app_data_dir,
    dictionary_path,
    history_path,
    settings_path,
)


class _FakeClock:
    def __init__(self, start: datetime | None = None) -> None:
        self._t = start or datetime(2024, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self._t

    def advance(self, **kwargs: float) -> None:
        self._t += timedelta(**kwargs)


class _TempHomeTestCase(unittest.TestCase):
    """Base class: points VAANI_HOME at a fresh tempdir for the duration of the test."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("VAANI_HOME")
        os.environ["VAANI_HOME"] = self._tmp.name

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("VAANI_HOME", None)
        else:
            os.environ["VAANI_HOME"] = self._old_home
        self._tmp.cleanup()

    @property
    def home(self) -> Path:
        return Path(self._tmp.name)


class AppDataDirTests(_TempHomeTestCase):
    def test_vaani_home_override_wins(self) -> None:
        self.assertEqual(app_data_dir(), self.home)

    def test_settings_history_dictionary_paths_share_the_folder(self) -> None:
        self.assertEqual(settings_path(), self.home / "settings.json")
        self.assertEqual(history_path(), self.home / "history.db")
        self.assertEqual(dictionary_path(), self.home / "dictionary.db")

    def test_no_vaani_home_falls_back_to_platform_default(self) -> None:
        os.environ.pop("VAANI_HOME", None)
        try:
            path = app_data_dir()
        finally:
            os.environ["VAANI_HOME"] = self._tmp.name
        if os.name == "nt":
            self.assertEqual(path.name, "Vaani")
        else:
            self.assertEqual(path, Path.home() / ".config" / "vaani")


class SettingsStoreLoadTests(_TempHomeTestCase):
    def test_missing_file_returns_defaults(self) -> None:
        store = SettingsStore(self.home / "settings.json")
        self.assertEqual(store.load(), store.defaults())
        self.assertFalse(store.path.exists())

    def test_defaults_cover_every_all_fields_entry(self) -> None:
        store = SettingsStore(self.home / "settings.json")
        self.assertEqual(set(store.defaults()), set(ALL_FIELDS))

    def test_valid_file_is_merged_over_defaults(self) -> None:
        path = self.home / "settings.json"
        path.write_text(json.dumps({"hotkey": "ctrl+alt+d", "beeps": False}), encoding="utf-8")
        store = SettingsStore(path)
        loaded = store.load()
        self.assertEqual(loaded["hotkey"], "ctrl+alt+d")
        self.assertFalse(loaded["beeps"])
        self.assertEqual(loaded["command_hotkey"], store.defaults()["command_hotkey"])

    def test_unknown_keys_in_file_are_ignored(self) -> None:
        path = self.home / "settings.json"
        path.write_text(json.dumps({"made_up_field": "x"}), encoding="utf-8")
        store = SettingsStore(path)
        self.assertEqual(store.load(), store.defaults())

    def test_invalid_json_is_backed_up_and_defaults_used(self) -> None:
        path = self.home / "settings.json"
        path.write_text("{not json", encoding="utf-8")
        store = SettingsStore(path)
        self.assertEqual(store.load(), store.defaults())
        backup = path.with_name("settings.json.bad")
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_text(encoding="utf-8"), "{not json")
        # original file is left alone, not deleted
        self.assertTrue(path.exists())

    def test_json_array_is_backed_up_and_defaults_used(self) -> None:
        path = self.home / "settings.json"
        path.write_text("[1, 2, 3]", encoding="utf-8")
        store = SettingsStore(path)
        self.assertEqual(store.load(), store.defaults())
        self.assertTrue(path.with_name("settings.json.bad").exists())

    def test_file_failing_dataclass_validation_is_backed_up(self) -> None:
        path = self.home / "settings.json"
        path.write_text(json.dumps({"hotkey_mode": "bogus"}), encoding="utf-8")
        store = SettingsStore(path)
        self.assertEqual(store.load(), store.defaults())
        self.assertTrue(path.with_name("settings.json.bad").exists())

    def test_file_failing_extra_field_validation_is_backed_up(self) -> None:
        path = self.home / "settings.json"
        path.write_text(
            json.dumps({"tone_profile_overrides": {"code.exe": "not-a-real-profile"}}),
            encoding="utf-8",
        )
        store = SettingsStore(path)
        self.assertEqual(store.load(), store.defaults())
        self.assertTrue(path.with_name("settings.json.bad").exists())


class SettingsStorePatchTests(_TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store = SettingsStore(self.home / "settings.json")

    def test_patch_writes_file_and_is_loadable(self) -> None:
        new_settings, needs_restart = self.store.patch({"beeps": False})
        self.assertFalse(new_settings["beeps"])
        self.assertFalse(needs_restart)
        self.assertTrue(self.store.path.exists())
        self.assertEqual(self.store.load()["beeps"], False)

    def test_patch_is_atomic_no_leftover_tmp_files(self) -> None:
        self.store.patch({"beeps": False})
        leftovers = list(self.home.glob(".settings-*"))
        self.assertEqual(leftovers, [])

    def test_patch_rejects_unknown_field_and_writes_nothing(self) -> None:
        with self.assertRaises(ValueError):
            self.store.patch({"not_a_real_field": 1})
        self.assertFalse(self.store.path.exists())

    def test_patch_rejects_invalid_value_and_writes_nothing(self) -> None:
        with self.assertRaises(ValueError):
            self.store.patch({"hotkey_mode": "bogus"})
        self.assertFalse(self.store.path.exists())

    def test_patch_invalid_value_does_not_corrupt_existing_file(self) -> None:
        self.store.patch({"beeps": False})
        with self.assertRaises(ValueError):
            self.store.patch({"hotkey_mode": "bogus"})
        self.assertEqual(self.store.load()["beeps"], False)
        self.assertEqual(self.store.load()["hotkey_mode"], "hold")

    def test_patch_empty_hotkey_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.store.patch({"hotkey": "   "})

    def test_patch_bad_tone_profile_override_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.store.patch({"tone_profile_overrides": {"code.exe": "nonexistent"}})

    def test_patch_good_tone_profile_override_accepted(self) -> None:
        new_settings, needs_restart = self.store.patch(
            {"tone_profile_overrides": {"code.exe": "casual"}}
        )
        self.assertEqual(new_settings["tone_profile_overrides"], {"code.exe": "casual"})
        self.assertFalse(needs_restart)

    def test_needs_restart_true_for_hotkey_change(self) -> None:
        _, needs_restart = self.store.patch({"hotkey": "ctrl+alt+d"})
        self.assertTrue(needs_restart)

    def test_needs_restart_true_for_mic_device_change(self) -> None:
        _, needs_restart = self.store.patch({"mic_device": "USB Mic"})
        self.assertTrue(needs_restart)

    def test_needs_restart_true_for_whisper_model_change(self) -> None:
        _, needs_restart = self.store.patch({"whisper_model": "base"})
        self.assertTrue(needs_restart)

    def test_needs_restart_true_for_hotkey_mode_and_command_hotkey(self) -> None:
        _, needs_restart = self.store.patch({"hotkey_mode": "toggle"})
        self.assertTrue(needs_restart)
        _, needs_restart = self.store.patch({"command_hotkey": "ctrl+alt"})
        self.assertTrue(needs_restart)

    def test_needs_restart_false_for_non_restart_fields(self) -> None:
        for field, value in (
            ("beeps", False),
            ("llm_enabled", False),
            ("llm_model", "mistral"),
            ("llm_timeout_s", 3.0),
            ("llm_fewshot", 0),
            ("llm_min_words", 4),
            ("language", "hi"),
            ("commands_enabled", False),
            ("history_enabled", False),
        ):
            with self.subTest(field=field):
                _, needs_restart = self.store.patch({field: value})
                self.assertFalse(needs_restart)

    def test_needs_restart_false_when_value_unchanged(self) -> None:
        self.store.patch({"hotkey": "ctrl+alt+d"})
        _, needs_restart = self.store.patch({"hotkey": "ctrl+alt+d"})
        self.assertFalse(needs_restart)

    def test_patch_merges_on_top_of_previous_patch(self) -> None:
        self.store.patch({"beeps": False})
        new_settings, _ = self.store.patch({"llm_model": "mistral"})
        self.assertFalse(new_settings["beeps"])
        self.assertEqual(new_settings["llm_model"], "mistral")

    def test_restart_fields_constant_matches_documented_set(self) -> None:
        self.assertEqual(
            RESTART_FIELDS,
            frozenset({"hotkey", "hotkey_mode", "command_hotkey", "mic_device", "whisper_model"}),
        )


class SettingsStoreEffectiveTests(_TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store = SettingsStore(self.home / "settings.json")

    def test_defaults_only(self) -> None:
        self.assertEqual(self.store.effective(environ={}), self.store.defaults())

    def test_file_wins_over_defaults(self) -> None:
        self.store.patch({"hotkey": "ctrl+alt+d"})
        self.assertEqual(self.store.effective(environ={})["hotkey"], "ctrl+alt+d")

    def test_env_wins_over_file(self) -> None:
        self.store.patch({"hotkey": "ctrl+alt+d"})
        effective = self.store.effective(environ={"VAANI_HOTKEY": "ctrl+shift+d"})
        self.assertEqual(effective["hotkey"], "ctrl+shift+d")

    def test_env_overrides_mic_device_uses_desktop_settings_override_name(self) -> None:
        effective = self.store.effective(environ={"VAANI_MIC": "Realtek Mic"})
        self.assertEqual(effective["mic_device"], "Realtek Mic")

    def test_env_overrides_dictation_fields(self) -> None:
        effective = self.store.effective(
            environ={
                "VAANI_DICT_LANGUAGE": "hi",
                "VAANI_DICT_LLM_ENABLED": "false",
                "VAANI_DICT_LLM_MODEL": "mistral",
                "VAANI_DICT_LLM_TIMEOUT_S": "3.5",
            }
        )
        self.assertEqual(effective["language"], "hi")
        self.assertFalse(effective["llm_enabled"])
        self.assertEqual(effective["llm_model"], "mistral")
        self.assertEqual(effective["llm_timeout_s"], 3.5)

    def test_env_overrides_extra_fields(self) -> None:
        effective = self.store.effective(
            environ={
                "VAANI_WHISPER_MODEL": "medium",
                "VAANI_COMMANDS_ENABLED": "no",
                "VAANI_HISTORY_ENABLED": "0",
            }
        )
        self.assertEqual(effective["whisper_model"], "medium")
        self.assertFalse(effective["commands_enabled"])
        self.assertFalse(effective["history_enabled"])

    def test_unrelated_bad_env_var_does_not_break_effective(self) -> None:
        # VAANI_MAX_HOLD_S belongs to DesktopSettings but is not one of ALL_FIELDS; a
        # garbage value for it must not make effective() raise.
        effective = self.store.effective(environ={"VAANI_MAX_HOLD_S": "not-a-number"})
        self.assertEqual(effective, self.store.defaults())

    def test_cli_overrides_win_over_everything(self) -> None:
        self.store.patch({"hotkey": "ctrl+alt+d"})
        effective = self.store.effective(
            environ={"VAANI_HOTKEY": "ctrl+shift+d"},
            cli_overrides={"hotkey": "ctrl+win"},
        )
        self.assertEqual(effective["hotkey"], "ctrl+win")

    def test_cli_overrides_unknown_field_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.store.effective(environ={}, cli_overrides={"not_a_field": 1})

    def test_cli_overrides_invalid_value_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.store.effective(environ={}, cli_overrides={"hotkey_mode": "bogus"})

    def test_history_enabled_helper_matches_effective(self) -> None:
        self.assertTrue(self.store.history_enabled())
        self.store.patch({"history_enabled": False})
        self.assertFalse(self.store.history_enabled())


class HistoryStoreCrudTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = _FakeClock()
        self.h = HistoryStore(now=self.clock)

    def tearDown(self) -> None:
        self.h.close()

    def test_add_then_list_round_trips_fields(self) -> None:
        entry_id = self.h.add(
            app="notepad.exe",
            language="en",
            raw_text="hello there",
            final_text="Hello there.",
            path="llm",
            timings={"total_ms": 123.0},
        )
        self.assertIsInstance(entry_id, int)
        entries = self.h.list()
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["id"], entry_id)
        self.assertEqual(entry["app"], "notepad.exe")
        self.assertEqual(entry["language"], "en")
        self.assertEqual(entry["raw_text"], "hello there")
        self.assertEqual(entry["final_text"], "Hello there.")
        self.assertEqual(entry["path"], "llm")
        self.assertEqual(entry["timings"], {"total_ms": 123.0})
        self.assertEqual(entry["created_at"], self.clock().isoformat())

    def test_add_defaults_app_language_path_to_none_and_timings_to_empty_dict(self) -> None:
        self.h.add(raw_text="hi", final_text="Hi.")
        entry = self.h.list()[0]
        self.assertIsNone(entry["app"])
        self.assertIsNone(entry["language"])
        self.assertIsNone(entry["path"])
        self.assertEqual(entry["timings"], {})

    def test_list_most_recent_first(self) -> None:
        self.h.add(raw_text="one", final_text="One.")
        self.clock.advance(seconds=1)
        self.h.add(raw_text="two", final_text="Two.")
        self.clock.advance(seconds=1)
        self.h.add(raw_text="three", final_text="Three.")
        texts = [e["final_text"] for e in self.h.list()]
        self.assertEqual(texts, ["Three.", "Two.", "One."])

    def test_list_limit_and_offset(self) -> None:
        for i in range(5):
            self.h.add(raw_text=str(i), final_text=str(i))
            self.clock.advance(seconds=1)
        page1 = [e["final_text"] for e in self.h.list(limit=2, offset=0)]
        page2 = [e["final_text"] for e in self.h.list(limit=2, offset=2)]
        self.assertEqual(page1, ["4", "3"])
        self.assertEqual(page2, ["2", "1"])

    def test_list_rejects_negative_limit_or_offset(self) -> None:
        with self.assertRaises(ValueError):
            self.h.list(limit=-1)
        with self.assertRaises(ValueError):
            self.h.list(offset=-1)

    def test_query_substring_search_over_final_text_only(self) -> None:
        self.h.add(raw_text="x", final_text="Call the plumber tomorrow.")
        self.h.add(raw_text="plumber", final_text="Something unrelated.")
        results = self.h.list(query="plumber")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["final_text"], "Call the plumber tomorrow.")

    def test_query_is_case_insensitive(self) -> None:
        self.h.add(raw_text="x", final_text="Call the Plumber tomorrow.")
        results = self.h.list(query="plumber")
        self.assertEqual(len(results), 1)

    def test_query_with_percent_and_underscore_is_literal(self) -> None:
        self.h.add(raw_text="x", final_text="Discount: 50% off_today")
        self.h.add(raw_text="y", final_text="Discount: fifty percent off today")
        results = self.h.list(query="50% off_today")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["final_text"], "Discount: 50% off_today")

    def test_query_empty_string_returns_everything(self) -> None:
        self.h.add(raw_text="a", final_text="a")
        self.h.add(raw_text="b", final_text="b")
        self.assertEqual(len(self.h.list(query="")), 2)

    def test_delete_existing_returns_true_and_removes(self) -> None:
        entry_id = self.h.add(raw_text="x", final_text="x")
        self.assertTrue(self.h.delete(entry_id))
        self.assertEqual(self.h.list(), [])

    def test_delete_missing_returns_false(self) -> None:
        self.assertFalse(self.h.delete(999))

    def test_clear_removes_everything(self) -> None:
        self.h.add(raw_text="a", final_text="a")
        self.h.add(raw_text="b", final_text="b")
        self.h.clear()
        self.assertEqual(len(self.h), 0)
        self.assertEqual(self.h.list(), [])

    def test_len(self) -> None:
        self.assertEqual(len(self.h), 0)
        self.h.add(raw_text="a", final_text="a")
        self.assertEqual(len(self.h), 1)

    def test_context_manager_closes(self) -> None:
        with HistoryStore() as h:
            h.add(raw_text="a", final_text="a")
        with self.assertRaises(Exception):
            h.list()


class HistoryStoreRetentionTests(unittest.TestCase):
    def test_retention_keeps_only_last_max_entries(self) -> None:
        clock = _FakeClock()
        h = HistoryStore(max_entries=3, now=clock)
        try:
            for i in range(5):
                h.add(raw_text=str(i), final_text=str(i))
                clock.advance(seconds=1)
            self.assertEqual(len(h), 3)
            texts = sorted(e["final_text"] for e in h.list(limit=10))
            self.assertEqual(texts, ["2", "3", "4"])
        finally:
            h.close()

    def test_retention_enforced_on_every_insert_not_just_at_the_end(self) -> None:
        clock = _FakeClock()
        h = HistoryStore(max_entries=2, now=clock)
        try:
            h.add(raw_text="a", final_text="a")
            clock.advance(seconds=1)
            self.assertEqual(len(h), 1)
            h.add(raw_text="b", final_text="b")
            clock.advance(seconds=1)
            self.assertEqual(len(h), 2)
            h.add(raw_text="c", final_text="c")
            self.assertEqual(len(h), 2)
        finally:
            h.close()

    def test_rejects_non_positive_max_entries(self) -> None:
        with self.assertRaises(ValueError):
            HistoryStore(max_entries=0)

    def test_default_max_entries_matches_module_constant(self) -> None:
        h = HistoryStore()
        try:
            self.assertEqual(h._max_entries, MAX_HISTORY_ENTRIES)
        finally:
            h.close()


class HistoryStoreEnabledFlagTests(unittest.TestCase):
    def test_disabled_add_returns_none_and_writes_nothing(self) -> None:
        h = HistoryStore(enabled=lambda: False)
        try:
            result = h.add(raw_text="x", final_text="x")
            self.assertIsNone(result)
            self.assertEqual(len(h), 0)
        finally:
            h.close()

    def test_enabled_flag_rechecked_on_every_call(self) -> None:
        flag = {"on": True}
        h = HistoryStore(enabled=lambda: flag["on"])
        try:
            h.add(raw_text="a", final_text="a")
            self.assertEqual(len(h), 1)
            flag["on"] = False
            h.add(raw_text="b", final_text="b")
            self.assertEqual(len(h), 1)
            flag["on"] = True
            h.add(raw_text="c", final_text="c")
            self.assertEqual(len(h), 2)
        finally:
            h.close()

    def test_wired_to_settings_store_history_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(Path(tmp) / "settings.json")
            h = HistoryStore(enabled=store.history_enabled)
            try:
                h.add(raw_text="a", final_text="a")
                self.assertEqual(len(h), 1)
                store.patch({"history_enabled": False})
                h.add(raw_text="b", final_text="b")
                self.assertEqual(len(h), 1)
            finally:
                h.close()


class DictionaryPathIntegrationTests(_TempHomeTestCase):
    """Sanity check only -- Dictionary itself is 1D's code, reused as-is (see module
    docstring); this just proves dictionary_path() points somewhere Dictionary can open."""

    def test_dictionary_can_be_constructed_at_dictionary_path(self) -> None:
        from vaani.dictation.dictionary import Dictionary

        path = dictionary_path()
        self.assertFalse(path.exists())
        d = Dictionary(path)
        try:
            d.add("Parikshit")
            self.assertIn("Parikshit", d)
        finally:
            d.close()
        self.assertTrue(path.exists())


if __name__ == "__main__":
    unittest.main()


class FirstRunFreshFolderTests(unittest.TestCase):
    """Regression: on a fresh machine %APPDATA%\\Vaani does not exist yet, and `python -m vaani serve`
    crashed with sqlite3.OperationalError "unable to open database file" (owner's first run, 2026-12-20).
    Every other test pre-creates VAANI_HOME, which is why none of them caught it."""

    def test_history_and_dictionary_create_missing_app_data_folder(self) -> None:
        from vaani.dictation.dictionary import Dictionary
        from vaani.server.store import dictionary_path, history_path

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "does" / "not" / "exist" / "Vaani"
            old = os.environ.get("VAANI_HOME")
            os.environ["VAANI_HOME"] = str(home)
            try:
                self.assertFalse(home.exists())
                history = HistoryStore(history_path())
                dictionary = Dictionary(dictionary_path())
                settings = SettingsStore()
                self.assertTrue(history_path().exists())
                self.assertTrue(dictionary_path().exists())
                history.close()
                dictionary.close()
                del settings
            finally:
                if old is None:
                    os.environ.pop("VAANI_HOME", None)
                else:
                    os.environ["VAANI_HOME"] = old


class LlmTuningFieldsTests(unittest.TestCase):
    """llm_fewshot / llm_min_words used to be settable only through VAANI_DICT_* env vars;
    they are now regular settings (settings.json, PATCH /settings, the desktop app)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("VAANI_HOME")
        os.environ["VAANI_HOME"] = self._tmp.name
        self.store = SettingsStore()

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("VAANI_HOME", None)
        else:
            os.environ["VAANI_HOME"] = self._old
        self._tmp.cleanup()

    def test_defaults_come_from_dictation_config(self) -> None:
        from vaani.dictation.config import DictationConfig

        effective = self.store.effective()
        self.assertEqual(effective["llm_fewshot"], DictationConfig.llm_fewshot)
        self.assertEqual(effective["llm_min_words"], DictationConfig.llm_min_words)

    def test_patch_persists_and_survives_reload(self) -> None:
        self.store.patch({"llm_fewshot": 0, "llm_min_words": 12})
        reloaded = SettingsStore().effective()
        self.assertEqual((reloaded["llm_fewshot"], reloaded["llm_min_words"]), (0, 12))

    def test_invalid_values_rejected(self) -> None:
        for bad in ({"llm_fewshot": 9}, {"llm_min_words": -1}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.store.patch(bad)
