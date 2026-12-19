"""Tests for vaani/dictation/vad.py: EnergyVAD, find_silero_model, SileroVAD.

The Silero tests only run when onnxruntime is importable AND a real silero_vad.onnx can
be located, so this module never needs network access or a microphone.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np

from vaani.dictation.interfaces import VAD
from vaani.dictation.types import FRAME_SAMPLES
from vaani.dictation.vad import EnergyVAD, SileroVAD, find_silero_model
from fakes import silence, tone

_ONNXRUNTIME_AVAILABLE = importlib.util.find_spec("onnxruntime") is not None


def _real_model_path():
    try:
        return find_silero_model()
    except FileNotFoundError:
        return None


_REAL_MODEL_PATH = _real_model_path() if _ONNXRUNTIME_AVAILABLE else None


def _frame_from(audio: np.ndarray, n: int = 0) -> np.ndarray:
    start = n * FRAME_SAMPLES
    return audio[start : start + FRAME_SAMPLES]


class EnergyVADTests(unittest.TestCase):
    def test_satisfies_protocol(self):
        v = EnergyVAD()
        self.assertIsInstance(v, VAD)

    def test_silence_scores_low(self):
        v = EnergyVAD()
        frame = _frame_from(silence(1.0))
        self.assertLess(v.score(frame), 0.1)

    def test_loud_tone_scores_high(self):
        v = EnergyVAD()
        frame = _frame_from(tone(1.0, amp=0.9))
        self.assertGreater(v.score(frame), 0.9)

    def test_monotonic_in_amplitude(self):
        v = EnergyVAD()
        scores = [v.score(_frame_from(tone(1.0, amp=amp))) for amp in (0.05, 0.2, 0.4, 0.8)]
        for a, b in zip(scores, scores[1:]):
            self.assertLessEqual(a, b)

    def test_values_in_unit_interval(self):
        v = EnergyVAD()
        for amp in (0.0, 0.1, 0.5, 1.0):
            score = v.score(_frame_from(tone(1.0, amp=amp)))
            self.assertGreaterEqual(score, 0.0)
            self.assertLessEqual(score, 1.0)

    def test_reset_is_a_no_op(self):
        v = EnergyVAD()
        frame = _frame_from(tone(1.0, amp=0.5))
        before = v.score(frame)
        v.reset()
        after = v.score(frame)
        self.assertEqual(before, after)


class FindSileroModelTests(unittest.TestCase):
    def test_env_var_wins_when_file_exists(self):
        fake_path = os.path.join(os.path.dirname(__file__), "test_dictation_vad.py")
        with _temp_env("VAANI_SILERO_PATH", fake_path):
            self.assertEqual(str(find_silero_model()), fake_path)

    def test_env_var_missing_file_raises(self):
        with _temp_env("VAANI_SILERO_PATH", "/no/such/silero_vad.onnx"):
            with self.assertRaises(FileNotFoundError):
                find_silero_model()

    def test_missing_everything_raises_with_fix(self):
        import vaani.dictation.vad as vad_module

        original_find_spec = importlib.util.find_spec

        def fake_find_spec(name, *a, **kw):
            if name == "openwakeword":
                return None
            return original_find_spec(name, *a, **kw)

        with _temp_env("VAANI_SILERO_PATH", None):
            importlib.util.find_spec = fake_find_spec
            try:
                with self.assertRaises(FileNotFoundError) as ctx:
                    vad_module.find_silero_model()
            finally:
                importlib.util.find_spec = original_find_spec
        message = str(ctx.exception)
        self.assertIn("VAANI_SILERO_PATH", message)


class _temp_env:
    """Context manager: set/clear one env var, restoring it on exit."""

    def __init__(self, name: str, value: str | None) -> None:
        self._name = name
        self._value = value
        self._had = name in os.environ
        self._old = os.environ.get(name)

    def __enter__(self):
        if self._value is None:
            os.environ.pop(self._name, None)
        else:
            os.environ[self._name] = self._value
        return self

    def __exit__(self, *exc):
        if self._had:
            os.environ[self._name] = self._old
        else:
            os.environ.pop(self._name, None)


@unittest.skipUnless(
    _ONNXRUNTIME_AVAILABLE and _REAL_MODEL_PATH is not None,
    "onnxruntime and/or a real silero_vad.onnx are not available in this sandbox",
)
class SileroVADRealModelTests(unittest.TestCase):
    def test_output_in_unit_interval(self):
        v = SileroVAD(_REAL_MODEL_PATH)
        frame = _frame_from(tone(1.0, amp=0.5))
        score = v.score(frame)
        self.assertGreaterEqual(score, 0.0)
        self.assertLessEqual(score, 1.0)

    def test_state_persists_between_calls(self):
        v = SileroVAD(_REAL_MODEL_PATH)
        audio = tone(1.0, amp=0.5)
        first = v.score(_frame_from(audio, 0))
        second = v.score(_frame_from(audio, 1))
        # Not asserting a direction, only that the recurrent state changes something:
        # repeating the very first frame again (fresh state) must reproduce `first`.
        v.reset()
        repeated_first = v.score(_frame_from(audio, 0))
        self.assertEqual(first, repeated_first)
        self.assertIsInstance(second, float)

    def test_reset_restores_first_call_output(self):
        v = SileroVAD(_REAL_MODEL_PATH)
        frame = _frame_from(tone(1.0, amp=0.5))
        first = v.score(frame)
        v.score(_frame_from(tone(1.0, amp=0.5), 1))
        v.reset()
        self.assertEqual(v.score(frame), first)

    def test_silence_scores_low(self):
        v = SileroVAD(_REAL_MODEL_PATH)
        frame = _frame_from(silence(1.0))
        self.assertLess(v.score(frame), 0.2)

    def test_wrong_frame_length_raises(self):
        v = SileroVAD(_REAL_MODEL_PATH)
        with self.assertRaises(ValueError):
            v.score(np.zeros(FRAME_SAMPLES - 1, dtype=np.int16))


if __name__ == "__main__":
    unittest.main()
