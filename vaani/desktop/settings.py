"""DesktopSettings: every tunable for the Phase 2 desktop layer in one frozen dataclass, with
env-var overrides so the owner can tweak the hotkey/injection/capture behavior without editing
code. Same casting/validation style as vaani.dictation.config.DictationConfig."""
from __future__ import annotations

import dataclasses
import os
import typing

_HOTKEY_MODES = {"hold", "toggle"}
_NEWLINE_MODES = {"enter", "shift_enter"}

_TRUE = {"1", "true", "yes"}
_FALSE = {"0", "false", "no"}

# Fields whose env var name is not the generic "VAANI_<FIELD_UPPER>".
_ENV_NAME_OVERRIDES = {"mic_device": "VAANI_MIC"}


@dataclasses.dataclass(frozen=True)
class DesktopSettings:
    hotkey: str = "ctrl+win"
    hotkey_mode: str = "hold"
    command_hotkey: str = "right_alt"
    min_hold_ms: float = 150
    max_hold_s: float = 120.0
    mic_device: str | None = None
    preroll_ms: float = 300
    paste_threshold_chars: int = 200
    type_chunk_units: int = 50
    type_chunk_pause_ms: float = 5
    clipboard_restore_delay_ms: float = 400
    newline_mode: str = "enter"
    exclude_from_clipboard_history: bool = True
    beeps: bool = True

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if not self.hotkey.strip():
            raise ValueError("hotkey must not be empty")
        if not self.command_hotkey.strip():
            raise ValueError("command_hotkey must not be empty")
        if self.hotkey_mode not in _HOTKEY_MODES:
            raise ValueError(f"hotkey_mode must be one of {sorted(_HOTKEY_MODES)}, got {self.hotkey_mode!r}")
        if self.newline_mode not in _NEWLINE_MODES:
            raise ValueError(f"newline_mode must be one of {sorted(_NEWLINE_MODES)}, got {self.newline_mode!r}")
        if self.min_hold_ms <= 0:
            raise ValueError(f"min_hold_ms must be positive, got {self.min_hold_ms}")
        if self.max_hold_s <= 0:
            raise ValueError(f"max_hold_s must be positive, got {self.max_hold_s}")
        if self.preroll_ms < 0:
            raise ValueError(f"preroll_ms must be >= 0, got {self.preroll_ms}")
        if self.paste_threshold_chars < 0:
            raise ValueError(f"paste_threshold_chars must be >= 0, got {self.paste_threshold_chars}")
        if self.type_chunk_units <= 0:
            raise ValueError(f"type_chunk_units must be positive, got {self.type_chunk_units}")
        if self.type_chunk_pause_ms < 0:
            raise ValueError(f"type_chunk_pause_ms must be >= 0, got {self.type_chunk_pause_ms}")
        if self.clipboard_restore_delay_ms < 0:
            raise ValueError(
                f"clipboard_restore_delay_ms must be >= 0, got {self.clipboard_restore_delay_ms}"
            )

    @classmethod
    def from_env(cls, environ: typing.Mapping[str, str] = os.environ) -> "DesktopSettings":
        """Read VAANI_<FIELD> (or the override in _ENV_NAME_OVERRIDES) for every field, cast to
        that field's type."""
        kwargs: dict[str, object] = {}
        for field in dataclasses.fields(cls):
            var_name = _ENV_NAME_OVERRIDES.get(field.name, f"VAANI_{field.name.upper()}")
            if var_name not in environ:
                continue
            raw = environ[var_name]
            kwargs[field.name] = _cast(var_name, raw, field.type)
        return cls(**kwargs)


def _is_optional_str(field_type: object) -> bool:
    return field_type in ("str | None", str | None)


def _cast(var_name: str, raw: str, field_type: object):
    optional = _is_optional_str(field_type)
    if optional and raw.strip().lower() in ("none", ""):
        return None
    if field_type in ("bool", bool):
        low = raw.strip().lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
        raise ValueError(f"{var_name}: expected a boolean (1/0/true/false/yes/no), got {raw!r}")
    if field_type in ("int", int):
        try:
            return int(raw)
        except ValueError:
            raise ValueError(f"{var_name}: expected an int, got {raw!r}") from None
    if field_type in ("float", float):
        try:
            return float(raw)
        except ValueError:
            raise ValueError(f"{var_name}: expected a float, got {raw!r}") from None
    # str or "str | None" with a real value
    return raw
