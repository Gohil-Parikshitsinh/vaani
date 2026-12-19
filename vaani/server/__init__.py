"""Local backend service state: settings and history stores (Phase 5A).

App data folder: `%APPDATA%\\Vaani` on Windows, `~/.config/vaani` elsewhere, overridable by
the `VAANI_HOME` environment variable (see `app_data_dir()`). `settings.json` is managed by
`SettingsStore`, `history.db` by `HistoryStore`. `vaani.dictation.dictionary.Dictionary`
(unchanged, reused as-is -- no new dictionary code here) is the dictionary store; it lives in
the same folder as `dictionary.db`, at the path `dictionary_path()` returns, so 5B/5C always
construct `Dictionary(dictionary_path())` and every store moves together when `VAANI_HOME`
changes (e.g. between real use and tests).

5B (engine wrapper) and 5C (API server) are separate, later work: this package only owns the
pure settings/history persistence, not the engine or any HTTP/WebSocket surface.
"""
from __future__ import annotations

from vaani.server.store import (
    ALL_FIELDS,
    DICTIONARY_FILENAME,
    HISTORY_FILENAME,
    MAX_HISTORY_ENTRIES,
    RESTART_FIELDS,
    SETTINGS_FILENAME,
    HistoryStore,
    SettingsStore,
    app_data_dir,
    dictionary_path,
    history_path,
    settings_path,
)

__all__ = [
    "ALL_FIELDS",
    "DICTIONARY_FILENAME",
    "HISTORY_FILENAME",
    "MAX_HISTORY_ENTRIES",
    "RESTART_FIELDS",
    "SETTINGS_FILENAME",
    "HistoryStore",
    "SettingsStore",
    "app_data_dir",
    "dictionary_path",
    "history_path",
    "settings_path",
]
