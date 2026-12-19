"""Turns a stream of 32 ms audio frames into closed speech Segments.

A hysteresis state machine (SILENCE -> SPEECH -> TRAILING -> SPEECH/SILENCE) driven by a
VAD's per-frame probability. Frame counts (never a wall clock) are the only source of
timing, so behaviour is fully deterministic and testable with a FakeVAD script.
"""
from __future__ import annotations

import dataclasses
from collections import deque
from typing import Callable

import numpy as np

from vaani.dictation.config import DictationConfig, ms_to_frames
from vaani.dictation.interfaces import VAD
from vaani.dictation.types import FRAME_SAMPLES, SAMPLE_RATE, Segment

_SILENCE = "silence"
_SPEECH = "speech"
_TRAILING = "trailing"

_FORCE_SPLIT_WINDOW_MS = 1000.0


@dataclasses.dataclass
class _Entry:
    """One pushed frame plus everything the segmenter needs to remember about it."""

    frame: np.ndarray
    prob: float
    idx: int  # global frame index since the last reset() (the session's time base)
    is_speech: bool  # True if hysteresis classified this frame as speech, not padding


def _rms(frame: np.ndarray) -> float:
    return float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))


class Segmenter:
    """Frames in, closed Segments out. See module docstring for the state machine."""

    def __init__(self, vad: VAD, config: DictationConfig) -> None:
        self._vad = vad
        self._config = config
        self._vad_on = config.vad_on
        self._vad_off = config.vad_off
        self._min_speech_frames = config.min_speech_frames
        self._min_silence_frames = ms_to_frames(config.min_silence_ms)
        self._pre_pad_frames = ms_to_frames(config.pre_pad_ms)
        self._post_pad_frames = ms_to_frames(config.post_pad_ms)
        self._max_frames = ms_to_frames(config.max_segment_s * 1000.0)
        self._force_split_window_frames = ms_to_frames(_FORCE_SPLIT_WINDOW_MS)
        self._ring: deque[_Entry] = deque(maxlen=self._pre_pad_frames + self._min_speech_frames)
        self._on_speaking: Callable[[bool], None] | None = None
        self.reset()

    # -- public API ---------------------------------------------------------------

    @property
    def speaking(self) -> bool:
        return self._speaking

    def on_speaking(self, callback: Callable[[bool], None]) -> None:
        """Register a callback fired with True/False exactly when `speaking` changes."""
        self._on_speaking = callback

    def reset(self) -> None:
        """Clear all state, reset the VAD, and restart ids and the time base at 0."""
        self._vad.reset()
        self._ring.clear()
        self._consec = 0
        self._open_frames: list[_Entry] = []
        self._open_id = 0
        self._next_id = 0
        self._global_idx = 0
        self._silence_run = 0
        self._state = _SILENCE
        self._speaking = False

    def push(self, frame: np.ndarray) -> list[Segment]:
        """Score one frame, update the state machine, return any segments it closed."""
        idx = self._global_idx
        self._global_idx += 1
        prob = float(self._vad.score(frame))
        frame = np.asarray(frame)

        if self._state == _SILENCE:
            self._ring.append(_Entry(frame, prob, idx, is_speech=False))
            self._consec = self._consec + 1 if prob >= self._vad_on else 0
            if self._consec >= self._min_speech_frames:
                self._start_segment()
            return []

        is_speech = prob >= self._vad_off
        self._open_frames.append(_Entry(frame, prob, idx, is_speech))
        if is_speech:
            self._silence_run = 0
            self._state = _SPEECH
        else:
            self._silence_run += 1
            self._state = _TRAILING
            if self._silence_run >= self._min_silence_frames:
                return [self._close_segment()]

        return self._force_splits_due()

    def flush(self) -> list[Segment]:
        """Hotkey released: close whatever is open (as-is) and discard a weak candidate."""
        if not self._speaking:
            self._ring.clear()
            self._consec = 0
            return []
        seg = self._build_segment(self._open_frames, self._open_id, forced_split=False)
        self._open_frames = []
        self._silence_run = 0
        self._state = _SILENCE
        self._ring.clear()
        self._consec = 0
        self._set_speaking(False)
        return [seg]

    # -- internals ------------------------------------------------------------------

    def _set_speaking(self, value: bool) -> None:
        if value != self._speaking:
            self._speaking = value
            if self._on_speaking is not None:
                self._on_speaking(value)

    def _start_segment(self) -> None:
        ring_list = list(self._ring)
        run_entries = ring_list[-self._min_speech_frames :]
        before = ring_list[: -self._min_speech_frames]
        pre_entries = before[-self._pre_pad_frames :] if self._pre_pad_frames > 0 else []
        pre_entries = [dataclasses.replace(e, is_speech=False) for e in pre_entries]
        run_entries = [dataclasses.replace(e, is_speech=True) for e in run_entries]

        self._open_frames = pre_entries + run_entries
        self._open_id = self._next_id
        self._next_id += 1
        self._silence_run = 0
        self._state = _SPEECH
        self._ring.clear()
        self._consec = 0
        self._set_speaking(True)

    def _close_segment(self) -> Segment:
        total = len(self._open_frames)
        silence_start = total - self._silence_run
        keep = min(self._post_pad_frames, self._silence_run)
        cutoff = silence_start + keep
        final_frames = self._open_frames[:cutoff]

        seg = self._build_segment(final_frames, self._open_id, forced_split=False)
        self._open_frames = []
        self._silence_run = 0
        self._state = _SILENCE
        self._ring.clear()
        self._consec = 0
        self._set_speaking(False)
        return seg

    def _force_splits_due(self) -> list[Segment]:
        emitted: list[Segment] = []
        while len(self._open_frames) >= self._max_frames:
            emitted.append(self._do_force_split())
        return emitted

    def _do_force_split(self) -> Segment:
        window_frames = min(self._force_split_window_frames, len(self._open_frames))
        offset = len(self._open_frames) - window_frames
        window = self._open_frames[offset:]
        best_i = min(
            range(len(window)),
            key=lambda i: (window[i].prob, _rms(window[i].frame), -window[i].idx),
        )
        split_pos = offset + best_i
        first_part = self._open_frames[: split_pos + 1]
        remainder = self._open_frames[split_pos + 1 :]

        seg = self._build_segment(first_part, self._open_id, forced_split=True)

        self._open_id = self._next_id
        self._next_id += 1
        self._open_frames = remainder
        silence_run = 0
        for entry in reversed(remainder):
            if entry.is_speech:
                break
            silence_run += 1
        self._silence_run = silence_run
        self._state = _TRAILING if silence_run > 0 else _SPEECH
        return seg

    @staticmethod
    def _build_segment(entries: list[_Entry], seg_id: int, forced_split: bool) -> Segment:
        if not entries:
            audio = np.zeros(0, dtype=np.int16)
            return Segment(
                id=seg_id, audio=audio, start_s=0.0, end_s=0.0, speech_prob=0.0,
                forced_split=forced_split,
            )
        audio = np.concatenate([e.frame.astype(np.int16) for e in entries])
        start_s = entries[0].idx * FRAME_SAMPLES / SAMPLE_RATE
        end_s = (entries[-1].idx + 1) * FRAME_SAMPLES / SAMPLE_RATE
        speech_entries = [e for e in entries if e.is_speech]
        if speech_entries:
            speech_prob = sum(e.prob for e in speech_entries) / len(speech_entries)
        else:
            speech_prob = 0.0
        speech_prob = min(1.0, max(0.0, speech_prob))
        return Segment(
            id=seg_id, audio=audio, start_s=start_s, end_s=end_s,
            speech_prob=speech_prob, forced_split=forced_split,
        )
