"""Pluggable-component contracts. Real implementations (1B-1F) and test fakes both satisfy
these Protocols, so the pipeline (1G) never imports a concrete VAD/STT/LLM class directly.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

import numpy as np

from vaani.dictation.types import Transcript


@runtime_checkable
class VAD(Protocol):
    """Per-frame speech probability. Stateful (e.g. a recurrent ONNX model); reset() clears it."""

    def score(self, frame: np.ndarray) -> float:
        """Return a speech probability in [0, 1] for one FRAME_SAMPLES-sample int16 frame."""
        ...

    def reset(self) -> None:
        """Clear any internal state (e.g. between utterances)."""
        ...


@runtime_checkable
class Transcriber(Protocol):
    """Wraps Whisper (or a fake). The caller sets Transcript.segment_id via dataclasses.replace,
    since the transcriber itself only knows the audio it was given, not which segment it was."""

    def transcribe(
        self, audio: np.ndarray, *, prompt: str | None = None, language: str | None = None
    ) -> Transcript:
        ...


@runtime_checkable
class LLM(Protocol):
    """Wraps an Ollama chat call constrained to a JSON schema."""

    def complete(self, messages: list[dict[str, str]], *, schema: dict, timeout_s: float) -> str:
        """Return the raw model text (not yet parsed/validated). Raises LLMError on failure."""
        ...


class DictationError(Exception):
    """Base class for dictation-pipeline errors."""


class LLMError(DictationError):
    """The LLM call failed (bad response, connection error, etc.)."""


class LLMTimeout(LLMError):
    """The LLM call exceeded its timeout budget."""
