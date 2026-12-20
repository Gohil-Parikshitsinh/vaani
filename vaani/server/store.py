"""SettingsStore and HistoryStore: the local backend's persisted state (Phase 5A).

App data folder: `%APPDATA%\\Vaani` on Windows, `~/.config/vaani` elsewhere, overridable by
the `VAANI_HOME` environment variable -- see `app_data_dir()`. Tests must always override
`VAANI_HOME` (or pass an explicit path) and never touch the real folder.

`vaani.dictation.dictionary.Dictionary` is reused as-is for the dictionary store (no new
dictionary code here): it is SQLite-backed and already does everything 5A would otherwise
reimplement. `dictionary_path()` below is the one place that decides where its file lives,
so 5B/5C construct `Dictionary(dictionary_path())` and always point at the same file as
`SettingsStore`/`HistoryStore`.

Settings precedence (lowest to highest): dataclass defaults (`DesktopSettings()` /
`DictationConfig()`) -> `settings.json` (`SettingsStore.load()`) -> environment variables ->
CLI flags. `SettingsStore.effective()` computes the fully-merged result; `SettingsStore.load()`
/`patch()` only ever read or write the file layer -- CLI parsing itself is 5D's job, this
module just defines `cli_overrides` as the highest-priority input to `effective()`.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from vaani.desktop.settings import _ENV_NAME_OVERRIDES as _DESKTOP_ENV_NAME_OVERRIDES
from vaani.desktop.settings import DesktopSettings
from vaani.dictation.config import DictationConfig
from vaani.dictation.profiles import PROFILES

logger = logging.getLogger(__name__)

SETTINGS_FILENAME = "settings.json"
HISTORY_FILENAME = "history.db"
DICTIONARY_FILENAME = "dictionary.db"

# Only the last this-many history rows are kept (enforced inside HistoryStore.add() itself).
MAX_HISTORY_ENTRIES = 1000

# The user-editable fields of vaani.desktop.settings.DesktopSettings that settings.json
# exposes: "hotkeys, mode, mic, ... beeps" per docs/prompts/P5-backend.md's 5A bullet. The
# dataclass's other fields (min_hold_ms, preroll_ms, paste_threshold_chars, ...) are internal
# tuning knobs, not listed there, and stay at their dataclass defaults for now.
_DESKTOP_FIELDS: tuple[str, ...] = ("hotkey", "hotkey_mode", "command_hotkey", "mic_device", "beeps")

# The user-editable fields of vaani.dictation.config.DictationConfig: "language, ... LLM
# on/off, model, timeout" per the same bullet.
_DICTATION_FIELDS: tuple[str, ...] = (
    "language", "llm_enabled", "llm_model", "llm_timeout_s", "llm_fewshot", "llm_min_words",
)

# Fields the 5A bullet names that have no home in either dataclass today (see the "P5A:
# fields with no dataclass home" entry in docs/DECISIONS.md):
#   - whisper_model: build_session()'s own `whisper_model` keyword (vaani/dictation/pipeline.py)
#     controls Whisper model *size*; DictationConfig has no such field (only beam_size).
#   - commands_enabled: DictationApp's own `commands_enabled` constructor flag (Phase 3D,
#     vaani/desktop/app.py), not a DesktopSettings field.
#   - tone_profile_overrides: the `overrides` mapping vaani.dictation.profiles.profile_for_app
#     accepts (exe name -> profile name); nothing persists it today.
#   - history_enabled: HistoryStore's own on/off switch (the 5A bullet explicitly says to
#     reuse SettingsStore for this rather than invent a second settings mechanism).
# These are validated directly in `_validate()` below instead of by constructing a dataclass.
_EXTRA_DEFAULTS: dict[str, Any] = {
    "whisper_model": "small",
    "commands_enabled": True,
    "tone_profile_overrides": {},
    "history_enabled": True,
}

# Env var names for the extra fields above, following the same "VAANI_<FIELD>" convention
# DesktopSettings.from_env() uses. tone_profile_overrides has no env var: it is a mapping,
# which does not fit a single environment variable value, so it is only settable through
# settings.json / patch().
_ENV_WHISPER_MODEL = "VAANI_WHISPER_MODEL"
_ENV_COMMANDS_ENABLED = "VAANI_COMMANDS_ENABLED"
_ENV_HISTORY_ENABLED = "VAANI_HISTORY_ENABLED"

_TRUE = {"1", "true", "yes"}
_FALSE = {"0", "false", "no"}

# Changing any of these needs the engine (Win32 hotkey listener, microphone stream, loaded
# Whisper model) torn down and rebuilt -- see the "P5A: needs_restart fields" entry in
# docs/DECISIONS.md for why `llm_model`/`commands_enabled`/`tone_profile_overrides` are NOT
# in this set.
RESTART_FIELDS: frozenset[str] = frozenset(
    {"hotkey", "hotkey_mode", "command_hotkey", "mic_device", "whisper_model"}
)

ALL_FIELDS: tuple[str, ...] = _DESKTOP_FIELDS + _DICTATION_FIELDS + tuple(_EXTRA_DEFAULTS)


def app_data_dir() -> Path:
    """`%APPDATA%\\Vaani` on Windows, `~/.config/vaani` elsewhere; `VAANI_HOME` overrides
    both (tests must always set this, never the real folder)."""
    override = os.environ.get("VAANI_HOME")
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "Vaani"
        return Path.home() / "AppData" / "Roaming" / "Vaani"
    return Path.home() / ".config" / "vaani"


def settings_path() -> Path:
    return app_data_dir() / SETTINGS_FILENAME


def history_path() -> Path:
    return app_data_dir() / HISTORY_FILENAME


def dictionary_path() -> Path:
    """Where 5B/5C should construct `vaani.dictation.dictionary.Dictionary(dictionary_path())`
    -- same app-data folder as settings.json/history.db, so all three always move together
    when VAANI_HOME changes (e.g. between real use and tests)."""
    return app_data_dir() / DICTIONARY_FILENAME


def _defaults() -> dict[str, Any]:
    desktop = DesktopSettings()
    dictation = DictationConfig()
    values: dict[str, Any] = {name: getattr(desktop, name) for name in _DESKTOP_FIELDS}
    values.update({name: getattr(dictation, name) for name in _DICTATION_FIELDS})
    values.update(dict(_EXTRA_DEFAULTS))
    return values


def _cast_bool(var_name: str, raw: str) -> bool:
    low = raw.strip().lower()
    if low in _TRUE:
        return True
    if low in _FALSE:
        return False
    raise ValueError(f"{var_name}: expected a boolean (1/0/true/false/yes/no), got {raw!r}")


def _validate(values: Mapping[str, Any]) -> None:
    """Raise ValueError if `values` (a full, defaults-filled field set) is invalid.

    Reuses DesktopSettings/DictationConfig's own `__post_init__`/`validate()` for every field
    they own -- field-level checks are never reimplemented here. Only the fields outside both
    dataclasses (`_EXTRA_DEFAULTS`) are checked directly, since no existing dataclass owns them.
    """
    DesktopSettings(**{name: values[name] for name in _DESKTOP_FIELDS})
    DictationConfig(**{name: values[name] for name in _DICTATION_FIELDS})

    whisper_model = values["whisper_model"]
    if not isinstance(whisper_model, str) or not whisper_model.strip():
        raise ValueError("whisper_model must be a non-empty string")
    if not isinstance(values["commands_enabled"], bool):
        raise ValueError("commands_enabled must be a bool")
    if not isinstance(values["history_enabled"], bool):
        raise ValueError("history_enabled must be a bool")

    overrides = values["tone_profile_overrides"]
    if not isinstance(overrides, dict):
        raise ValueError("tone_profile_overrides must be an object of exe name -> profile name")
    for exe, profile_name in overrides.items():
        if not isinstance(exe, str) or not exe.strip():
            raise ValueError(f"tone_profile_overrides: bad executable name {exe!r}")
        if profile_name not in PROFILES:
            raise ValueError(
                f"tone_profile_overrides[{exe!r}]: unknown profile {profile_name!r}, "
                f"must be one of {sorted(PROFILES)}"
            )


class SettingsStore:
    """`settings.json` in the app data folder: the user-editable fields of `DesktopSettings`
    and `DictationConfig`, plus the handful of server-only fields in `_EXTRA_DEFAULTS`.
    Thread-safe: every read/write is taken under one lock.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self._path = Path(path) if path is not None else settings_path()
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def defaults(self) -> dict[str, Any]:
        return _defaults()

    def load(self) -> dict[str, Any]:
        """Dataclass defaults filled in with whatever `settings.json` holds.

        A missing file is not an error (first run): defaults are returned as-is. A file that
        exists but is not valid JSON, is not a JSON object, or fails validation once merged
        onto the defaults, is backed up to `settings.json.bad` (so the owner can recover what
        was there) and defaults are used instead -- logged, never raised, so a corrupt file
        can never crash the whole store.
        """
        with self._lock:
            values = _defaults()
            if not self._path.exists():
                return values
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("settings.json must contain a JSON object")
                merged = dict(values)
                merged.update({key: val for key, val in raw.items() if key in values})
                _validate(merged)
            except Exception as exc:  # noqa: BLE001 -- any bad file must fall back, not crash
                logger.warning(
                    "%s is invalid (%s); backing it up to %s.bad and using defaults",
                    self._path, exc, self._path.name,
                )
                self._backup_bad_file()
                return values
            return merged

    def _backup_bad_file(self) -> None:
        bad_path = self._path.with_name(self._path.name + ".bad")
        try:
            shutil.copy2(self._path, bad_path)
        except OSError as exc:
            logger.error("could not back up invalid %s to %s: %s", self._path, bad_path, exc)

    def _write_atomic(self, values: Mapping[str, Any]) -> None:
        """Write to a temp file in the same directory, then `os.replace()` it over the real
        file -- a crash or power loss mid-write leaves either the old file or the new one,
        never a half-written `settings.json`."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._path.parent), prefix=".settings-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(dict(values), fh, indent=2, sort_keys=True)
                fh.write("\n")
            os.replace(tmp_name, self._path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(tmp_name)
            raise

    def patch(self, changes: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
        """Apply `changes` on top of the current file, validate the merged result, write it
        atomically, and return `(new_settings, needs_restart)`.

        `needs_restart` is True iff at least one changed field is in `RESTART_FIELDS` *and*
        its value actually changed (patching a field to its current value never triggers a
        restart). Unknown keys raise `ValueError` (a typo'd field name is rejected, not
        silently ignored); an invalid merged result raises `ValueError` and writes nothing.
        """
        with self._lock:
            unknown = set(changes) - set(ALL_FIELDS)
            if unknown:
                raise ValueError(f"unknown setting(s): {sorted(unknown)}")
        current = self.load()
        merged = dict(current)
        merged.update(changes)
        _validate(merged)
        with self._lock:
            self._write_atomic(merged)
        needs_restart = any(
            key in RESTART_FIELDS and current.get(key) != value for key, value in changes.items()
        )
        return merged, needs_restart

    def effective(
        self,
        *,
        environ: Mapping[str, str] | None = None,
        cli_overrides: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The fully-merged settings a session should actually run with: defaults ->
        `settings.json` -> environment variables -> `cli_overrides`, in that order of
        increasing priority. Never writes anything.

        Environment variables reuse `DesktopSettings.from_env()`/`DictationConfig.from_env()`
        for the fields those dataclasses own (so their casting/validation rules apply
        unchanged), restricted to only the env vars this store actually exposes -- an
        unrelated bad env var for a field *outside* `ALL_FIELDS` (e.g. `VAANI_MAX_HOLD_S`)
        must not break `effective()`. `cli_overrides` keys must be in `ALL_FIELDS`.
        """
        environ = environ if environ is not None else os.environ
        values = self.load()

        desktop_subset = {
            var: environ[var]
            for name in _DESKTOP_FIELDS
            if (var := _DESKTOP_ENV_NAME_OVERRIDES.get(name, f"VAANI_{name.upper()}")) in environ
        }
        if desktop_subset:
            desktop_env = DesktopSettings.from_env(desktop_subset)
            for name in _DESKTOP_FIELDS:
                var = _DESKTOP_ENV_NAME_OVERRIDES.get(name, f"VAANI_{name.upper()}")
                if var in desktop_subset:
                    values[name] = getattr(desktop_env, name)

        dictation_subset = {
            var: environ[var]
            for name in _DICTATION_FIELDS
            if (var := f"VAANI_DICT_{name.upper()}") in environ
        }
        if dictation_subset:
            dictation_env = DictationConfig.from_env(dictation_subset)
            for name in _DICTATION_FIELDS:
                var = f"VAANI_DICT_{name.upper()}"
                if var in dictation_subset:
                    values[name] = getattr(dictation_env, name)

        if _ENV_WHISPER_MODEL in environ:
            values["whisper_model"] = environ[_ENV_WHISPER_MODEL]
        if _ENV_COMMANDS_ENABLED in environ:
            values["commands_enabled"] = _cast_bool(_ENV_COMMANDS_ENABLED, environ[_ENV_COMMANDS_ENABLED])
        if _ENV_HISTORY_ENABLED in environ:
            values["history_enabled"] = _cast_bool(_ENV_HISTORY_ENABLED, environ[_ENV_HISTORY_ENABLED])

        if cli_overrides:
            unknown = set(cli_overrides) - set(ALL_FIELDS)
            if unknown:
                raise ValueError(f"unknown setting(s) in cli_overrides: {sorted(unknown)}")
            values.update(cli_overrides)

        _validate(values)
        return values

    def history_enabled(self) -> bool:
        """Convenience accessor so `HistoryStore` can be wired to `SettingsStore` without a
        second settings mechanism (see the class docstring): `HistoryStore(..., enabled=
        settings_store.history_enabled)`."""
        return bool(self.load()["history_enabled"])


_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    app TEXT,
    language TEXT,
    raw_text TEXT NOT NULL,
    final_text TEXT NOT NULL,
    path TEXT,
    timings TEXT NOT NULL
);
"""

_LIKE_ESCAPE = "\\"


def _escape_like(raw: str) -> str:
    """Escape SQLite LIKE wildcards so `query` is matched as a literal substring, not a
    pattern (a search for "100%" must not match every row)."""
    return raw.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2).replace("%", _LIKE_ESCAPE + "%").replace(
        "_", _LIKE_ESCAPE + "_"
    )


def _row_to_entry(row: tuple) -> dict[str, Any]:
    entry_id, created_at, app, language, raw_text, final_text, path, timings_json = row
    return {
        "id": entry_id,
        "created_at": created_at,
        "app": app,
        "language": language,
        "raw_text": raw_text,
        "final_text": final_text,
        "path": path,
        "timings": json.loads(timings_json),
    }


class HistoryStore:
    """SQLite-backed dictation history (`history.db`): `created_at`, `app`, `language`,
    `raw_text`, `final_text`, `path`, `timings` (JSON-encoded in one TEXT column -- the set of
    per-stage timing keys varies by run, so a fixed column per key would need a migration
    every time `vaani.dictation.timing.Tracer` grows a new stage).

    Enabled by default; `enabled` (normally `SettingsStore.history_enabled`) is re-checked on
    every `add()` call so flipping the setting takes effect immediately, without recreating
    this store or `vaani.dictation.dictionary.Dictionary` having a second settings mechanism.

    Retention: only the most recent `max_entries` (default `MAX_HISTORY_ENTRIES` = 1000) rows
    are kept, trimmed inside `add()` itself right after each insert -- there is no separate
    cleanup job to forget to run. Trimming and `list()`'s ordering both use the integer
    primary key (insertion order), not the `created_at` string: two inserts in the same
    millisecond, or the system clock moving backwards, must never make "which 1000 are kept"
    or "most recent first" ambiguous.
    """

    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        enabled: Callable[[], bool] | None = None,
        max_entries: int = MAX_HISTORY_ENTRIES,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        if max_entries <= 0:
            raise ValueError(f"max_entries must be positive, got {max_entries}")
        self._enabled = enabled if enabled is not None else (lambda: True)
        self._max_entries = max_entries
        self._now = now
        self._lock = threading.Lock()
        # First run on a fresh machine: %APPDATA%\Vaani does not exist yet, and SQLite cannot
        # create a database inside a missing folder ("unable to open database file").
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.executescript(_HISTORY_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "HistoryStore":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def add(
        self,
        *,
        raw_text: str,
        final_text: str,
        app: str | None = None,
        language: str | None = None,
        path: str | None = None,
        timings: Mapping[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> int | None:
        """Insert one entry and enforce retention; returns the new row's id, or `None` if
        history is currently disabled (nothing is written)."""
        if not self._enabled():
            return None
        created = created_at if created_at is not None else self._now()
        timings_json = json.dumps(dict(timings) if timings else {})
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO history(created_at, app, language, raw_text, final_text, path, "
                "timings) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (created.isoformat(), app, language, raw_text, final_text, path, timings_json),
            )
            new_id = cur.lastrowid
            self._conn.execute(
                "DELETE FROM history WHERE id NOT IN "
                "(SELECT id FROM history ORDER BY id DESC LIMIT ?)",
                (self._max_entries,),
            )
            self._conn.commit()
            return new_id

    def list(
        self, limit: int = 50, offset: int = 0, query: str | None = None
    ) -> list[dict[str, Any]]:
        """Most-recent-first; `query` (when truthy) does a case-insensitive substring search
        over `final_text` only (raw_text is intentionally not searched: `final_text` is what
        the user actually sees and would remember)."""
        if limit < 0:
            raise ValueError(f"limit must be >= 0, got {limit}")
        if offset < 0:
            raise ValueError(f"offset must be >= 0, got {offset}")
        with self._lock:
            if query:
                pattern = "%" + _escape_like(query) + "%"
                rows = self._conn.execute(
                    "SELECT id, created_at, app, language, raw_text, final_text, path, "
                    "timings FROM history WHERE final_text LIKE ? ESCAPE '\\' "
                    "ORDER BY id DESC LIMIT ? OFFSET ?",
                    (pattern, limit, offset),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, created_at, app, language, raw_text, final_text, path, "
                    "timings FROM history ORDER BY id DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                ).fetchall()
            return [_row_to_entry(row) for row in rows]

    def delete(self, entry_id: int) -> bool:
        """True iff a row with this id existed and was removed."""
        with self._lock:
            cur = self._conn.execute("DELETE FROM history WHERE id = ?", (entry_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM history")
            self._conn.commit()

    def __len__(self) -> int:
        with self._lock:
            (count,) = self._conn.execute("SELECT COUNT(*) FROM history").fetchone()
            return count
