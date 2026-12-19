"""Shared data types for the dictation pipeline (segments, transcripts, results, events).

Every later part (1B-1G) builds on these, so they carry no audio/model imports -- only
numpy and stdlib -- and validate eagerly so bad data is caught at the producing stage,
not three stages downstream.
"""
from __future__ import annotations

import dataclasses
from enum import Enum
from typing import Iterator

import numpy as np

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512
FRAME_MS = 32


@dataclasses.dataclass
class Segment:
    """A closed span of speech audio, as produced by the VAD segmenter (1B)."""

    id: int
    audio: np.ndarray  # int16, 1-D, 16 kHz mono
    start_s: float
    end_s: float
    speech_prob: float  # mean VAD probability over the segment
    forced_split: bool = False  # True if cut by max_segment_s rather than silence

    def __post_init__(self) -> None:
        if self.audio.dtype != np.int16:
            raise ValueError(f"Segment.audio must be int16, got {self.audio.dtype}")
        if self.audio.ndim != 1:
            raise ValueError(f"Segment.audio must be 1-D, got {self.audio.ndim}-D")
        if self.end_s < self.start_s:
            raise ValueError(f"Segment.end_s ({self.end_s}) < start_s ({self.start_s})")
        if not (0.0 <= self.speech_prob <= 1.0):
            raise ValueError(f"Segment.speech_prob must be in [0, 1], got {self.speech_prob}")

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


@dataclasses.dataclass
class Transcript:
    """Whisper output for one segment. segment_id is filled in by the caller, not here."""

    segment_id: int
    text: str
    language: str | None
    avg_logprob: float | None = None
    no_speech_prob: float | None = None


class CleanupPath(str, Enum):
    """Which cleanup stage produced Result.final_text, for benchmarking fallback rate."""

    LLM = "llm"
    RULES = "rules"
    VERBATIM = "verbatim"
    NONE = "none"


@dataclasses.dataclass
class Result:
    """The end product of one dictation utterance: text, which path produced it, and timings."""

    raw_text: str
    final_text: str
    language: str | None
    path: CleanupPath
    timings_ms: dict[str, float]
    segments: int
    fallback_reason: str | None = None

    def to_dict(self) -> dict:
        return {
            "raw_text": self.raw_text,
            "final_text": self.final_text,
            "language": self.language,
            "path": self.path.value,
            "timings_ms": self.timings_ms,
            "segments": self.segments,
            "fallback_reason": self.fallback_reason,
        }


@dataclasses.dataclass(frozen=True)
class SpeakingEvent:
    speaking: bool
    type: str = dataclasses.field(default="vad", init=False)

    def to_dict(self) -> dict:
        return {"type": self.type, "speaking": self.speaking}


@dataclasses.dataclass(frozen=True)
class PartialEvent:
    segment_id: int
    text: str
    type: str = dataclasses.field(default="partial", init=False)

    def to_dict(self) -> dict:
        return {"type": self.type, "segment_id": self.segment_id, "text": self.text}


@dataclasses.dataclass(frozen=True)
class FinalEvent:
    result: Result
    type: str = dataclasses.field(default="final", init=False)

    def to_dict(self) -> dict:
        return {"type": self.type, "result": self.result.to_dict()}


@dataclasses.dataclass(frozen=True)
class ErrorEvent:
    code: str
    message: str
    type: str = dataclasses.field(default="error", init=False)

    def to_dict(self) -> dict:
        return {"type": self.type, "code": self.code, "message": self.message}


def frames_from_audio(audio: np.ndarray) -> Iterator[np.ndarray]:
    """Split int16 mono audio into FRAME_SAMPLES-sample frames, zero-padding the last one."""
    n = len(audio)
    for start in range(0, n, FRAME_SAMPLES):
        chunk = audio[start : start + FRAME_SAMPLES]
        if len(chunk) < FRAME_SAMPLES:
            chunk = np.pad(chunk, (0, FRAME_SAMPLES - len(chunk)))
        yield chunk
