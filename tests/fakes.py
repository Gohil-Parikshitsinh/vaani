"""Reusable test fakes for dictation parts 1B-1G. No real audio, models, or network."""
from __future__ import annotations

from typing import Callable

import numpy as np

from vaani.dictation.interfaces import LLMTimeout
from vaani.dictation.types import SAMPLE_RATE, Transcript


class FakeVAD:
    """Returns the next probability from `probs` per call, then 0.0 once exhausted."""

    def __init__(self, probs: list[float]) -> None:
        self._probs = list(probs)
        self._i = 0
        self.calls = 0

    def score(self, frame: np.ndarray) -> float:
        self.calls += 1
        if self._i < len(self._probs):
            value = self._probs[self._i]
            self._i += 1
            return value
        return 0.0

    def reset(self) -> None:
        self._i = 0


class FakeTranscriber:
    """Returns Transcripts from `script` in order (or calls it if it's a callable).

    Records every (prompt, language, audio length) call so tests can assert on prompt
    carry-over and language locking without a real Whisper model.
    """

    def __init__(
        self,
        script: list[str] | Callable[[np.ndarray, str | None, str | None], str],
        language: str | None = "en",
        delay_s: float = 0.0,
    ) -> None:
        self._script = script
        self._i = 0
        self.language = language
        self.delay_s = delay_s
        self.calls: list[tuple[str | None, str | None, int]] = []

    def transcribe(
        self, audio: np.ndarray, *, prompt: str | None = None, language: str | None = None
    ) -> Transcript:
        self.calls.append((prompt, language, len(audio)))
        if callable(self._script):
            text = self._script(audio, prompt, language)
        else:
            text = self._script[self._i]
            self._i += 1
        return Transcript(segment_id=-1, text=text, language=language or self.language)


class FakeLLM:
    """Returns or raises the next entry of `responses` in order.

    Raises LLMTimeout (without actually sleeping) when delay_s exceeds the call's timeout_s,
    so timeout-handling tests stay fast and deterministic.
    """

    def __init__(self, responses: list[str | Exception], delay_s: float = 0.0) -> None:
        self._responses = list(responses)
        self._i = 0
        self.delay_s = delay_s
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]], *, schema: dict, timeout_s: float) -> str:
        self.calls.append(messages)
        if self.delay_s > timeout_s:
            raise LLMTimeout(f"fake LLM delay {self.delay_s}s exceeds timeout {timeout_s}s")
        response = self._responses[self._i]
        self._i += 1
        if isinstance(response, Exception):
            raise response
        return response

    # Matches enough of OllamaLLM's public surface (available()/warmup()) for tests that
    # exercise build_session()'s real wiring/warmup/speed-probe logic with this fake
    # standing in for the real network client.
    def available(self, timeout_s: float = 1.0) -> bool:
        return True

    def warmup(self, timeout_s: float = 60) -> float:
        return 0.0


class FakeClock:
    """A callable clock for Tracer, advanced manually instead of sleeping in real time."""

    def __init__(self, step: float = 0.0) -> None:
        self._t = 0.0
        self._step = step

    def __call__(self) -> float:
        value = self._t
        self._t += self._step
        return value

    def advance(self, seconds: float) -> None:
        self._t += seconds


def tone(seconds: float, freq: float = 440.0, amp: float = 0.3) -> np.ndarray:
    """int16 mono sine wave at 16 kHz."""
    n = int(round(seconds * SAMPLE_RATE))
    t = np.arange(n) / SAMPLE_RATE
    wave = amp * np.sin(2 * np.pi * freq * t)
    return (wave * 32767).astype(np.int16)


def silence(seconds: float) -> np.ndarray:
    """int16 mono silence at 16 kHz."""
    n = int(round(seconds * SAMPLE_RATE))
    return np.zeros(n, dtype=np.int16)
