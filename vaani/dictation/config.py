"""DictationConfig: every tunable for the dictation pipeline in one frozen dataclass, with
env-var overrides so the owner can tweak thresholds without editing code."""
from __future__ import annotations

import dataclasses
import math
import os
import typing

from vaani.dictation.types import FRAME_MS

_PROFILES = {"neutral", "formal", "casual", "verbatim"}
# "roman": Hindi/Gujarati (or mixed with English) typed in English letters, e.g.
# "kem cho, kaisa chal raha hai?" -- Whisper decodes as English with a romanised-style seed.
_LANGUAGES = {None, "en", "hi", "gu", "roman"}

_TRUE = {"1", "true", "yes"}
_FALSE = {"0", "false", "no"}


@dataclasses.dataclass(frozen=True)
class DictationConfig:
    vad_on: float = 0.5
    vad_off: float = 0.35
    min_speech_frames: int = 2
    min_silence_ms: float = 500
    pre_pad_ms: float = 200
    post_pad_ms: float = 150
    max_segment_s: float = 12.0
    language: str | None = None
    context_chars: int = 200
    punctuation_seed: bool = True
    beam_size: int = 1
    llm_model: str = "llama3.2:3b"
    llm_timeout_s: float = 1.5
    llm_enabled: bool = True
    llm_fewshot: int = 2
    llm_min_words: int = 8
    length_ratio_min: float = 0.5
    length_ratio_max: float = 1.5
    profile: str = "neutral"
    dictionary_path: str = "vaani_dictionary.db"
    promote_after: int = 3

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if not (0 <= self.vad_off < self.vad_on <= 1):
            raise ValueError(
                f"require 0 <= vad_off < vad_on <= 1, got vad_off={self.vad_off}, vad_on={self.vad_on}"
            )
        for name in (
            "min_silence_ms",
            "pre_pad_ms",
            "post_pad_ms",
            "max_segment_s",
            "llm_timeout_s",
        ):
            value = getattr(self, name)
            if value <= 0:
                raise ValueError(f"{name} must be positive, got {value}")
        if self.min_speech_frames <= 0:
            raise ValueError(f"min_speech_frames must be positive, got {self.min_speech_frames}")
        if self.context_chars < 0:
            raise ValueError(f"context_chars must be >= 0, got {self.context_chars}")
        if self.beam_size <= 0:
            raise ValueError(f"beam_size must be positive, got {self.beam_size}")
        if self.promote_after <= 0:
            raise ValueError(f"promote_after must be positive, got {self.promote_after}")
        if not (0 <= self.llm_fewshot <= 5):
            raise ValueError(f"llm_fewshot must be between 0 and 5, got {self.llm_fewshot}")
        if self.llm_min_words < 0:
            raise ValueError(f"llm_min_words must be >= 0, got {self.llm_min_words}")
        if not (self.length_ratio_min < 1 < self.length_ratio_max):
            raise ValueError(
                "require length_ratio_min < 1 < length_ratio_max, got "
                f"length_ratio_min={self.length_ratio_min}, length_ratio_max={self.length_ratio_max}"
            )
        if self.profile not in _PROFILES:
            raise ValueError(f"profile must be one of {sorted(_PROFILES)}, got {self.profile!r}")
        if self.language not in _LANGUAGES:
            raise ValueError(f"language must be one of {sorted(_LANGUAGES, key=str)}, got {self.language!r}")

    @classmethod
    def from_env(cls, environ: typing.Mapping[str, str] = os.environ) -> "DictationConfig":
        """Read VAANI_DICT_<UPPERCASE_FIELD> for every field, cast to that field's type."""
        kwargs: dict[str, object] = {}
        for field in dataclasses.fields(cls):
            var_name = f"VAANI_DICT_{field.name.upper()}"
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


def ms_to_frames(ms: float) -> int:
    """Ceil(ms / FRAME_MS): the number of VAD frames needed to cover at least ms milliseconds."""
    return math.ceil(ms / FRAME_MS)
