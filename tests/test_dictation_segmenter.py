"""Tests for vaani/dictation/segmenter.py: Segmenter, driven by FakeVAD probability scripts.

No model, no microphone: every test feeds a scripted sequence of probabilities and checks
the Segments the state machine produces.
"""
from __future__ import annotations

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np

from vaani.dictation.config import DictationConfig, ms_to_frames
from vaani.dictation.segmenter import Segmenter
from vaani.dictation.types import FRAME_SAMPLES, SAMPLE_RATE
from fakes import FakeVAD

# Frame counts for the default config, used to build probability scripts below.
_DEFAULT = DictationConfig()
_MIN_SPEECH = _DEFAULT.min_speech_frames  # 2
_MIN_SILENCE = ms_to_frames(_DEFAULT.min_silence_ms)  # 16
_PRE_PAD = ms_to_frames(_DEFAULT.pre_pad_ms)  # 7
_POST_PAD = ms_to_frames(_DEFAULT.post_pad_ms)  # 5


def _frame(fill: int = 0) -> np.ndarray:
    return np.full(FRAME_SAMPLES, fill, dtype=np.int16)


def _push_all(seg: Segmenter, probs: list[float]) -> list:
    """Push one dummy frame per probability (content doesn't matter for FakeVAD)."""
    segments = []
    for _ in probs:
        segments.extend(seg.push(_frame()))
    return segments


def _frames_for(probs: list[float], amp_for_speech: int = 1000, amp_for_silence: int = 0):
    """Distinct frame content per probability so RMS tie-breaks have something to grab."""
    frames = []
    for p in probs:
        amp = amp_for_speech if p >= _DEFAULT.vad_off else amp_for_silence
        frames.append(np.full(FRAME_SAMPLES, amp, dtype=np.int16))
    return frames


class OnePhraseTests(unittest.TestCase):
    def setUp(self):
        self.config = _DEFAULT
        self.segmenter = Segmenter(FakeVAD([]), self.config)

    def test_single_phrase_counts_and_padding(self):
        # SILENCE for a while, then speech, then enough silence to close.
        probs = [0.0] * 3 + [0.9] * _MIN_SPEECH + [0.9] * 5 + [0.0] * _MIN_SILENCE
        seg = Segmenter(FakeVAD(probs), self.config)
        out = _push_all(seg, probs)
        self.assertEqual(len(out), 1)
        s = out[0]
        self.assertEqual(s.id, 0)
        self.assertFalse(s.forced_split)
        # Pre-pad: min(_PRE_PAD, 3 silence frames before the run) = 3 frames.
        pre_pad_frames_kept = min(_PRE_PAD, 3)
        speech_frames = _MIN_SPEECH + 5
        post_pad_frames_kept = min(_POST_PAD, _MIN_SILENCE)
        total_frames = pre_pad_frames_kept + speech_frames + post_pad_frames_kept
        self.assertEqual(len(s.audio), total_frames * FRAME_SAMPLES)
        self.assertAlmostEqual(s.start_s, (3 - pre_pad_frames_kept) * FRAME_SAMPLES / SAMPLE_RATE)
        self.assertAlmostEqual(
            s.end_s, (3 - pre_pad_frames_kept + total_frames) * FRAME_SAMPLES / SAMPLE_RATE
        )
        self.assertAlmostEqual(s.speech_prob, 0.9, places=6)

    def test_pre_pad_capped_at_session_start(self):
        # Speech starts immediately: no silence frames available before it.
        probs = [0.9] * _MIN_SPEECH + [0.0] * _MIN_SILENCE
        seg = Segmenter(FakeVAD(probs), self.config)
        out = _push_all(seg, probs)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0].start_s, 0.0)


class TwoPhrasesTests(unittest.TestCase):
    def test_long_pause_gives_two_segments(self):
        pause = _MIN_SILENCE + 4
        probs = (
            [0.0] * 2
            + [0.9] * _MIN_SPEECH
            + [0.0] * pause
            + [0.9] * _MIN_SPEECH
            + [0.0] * _MIN_SILENCE
        )
        seg = Segmenter(FakeVAD(probs), _DEFAULT)
        out = _push_all(seg, probs)
        self.assertEqual(len(out), 2)
        self.assertEqual([s.id for s in out], [0, 1])
        self.assertLess(out[0].end_s, out[1].start_s)

    def test_short_pause_gives_one_segment(self):
        short_pause = _MIN_SILENCE - 1
        probs = (
            [0.0] * 2
            + [0.9] * _MIN_SPEECH
            + [0.0] * short_pause
            + [0.9] * 3
            + [0.0] * _MIN_SILENCE
        )
        seg = Segmenter(FakeVAD(probs), _DEFAULT)
        out = _push_all(seg, probs)
        self.assertEqual(len(out), 1)


class ClickAndDipTests(unittest.TestCase):
    def test_one_frame_click_produces_no_segment(self):
        probs = [0.0] * 5 + [0.9] + [0.0] * 10
        seg = Segmenter(FakeVAD(probs), _DEFAULT)
        out = _push_all(seg, probs)
        self.assertEqual(out, [])
        self.assertFalse(seg.speaking)

    def test_dip_between_off_and_on_keeps_segment_open(self):
        vad_off, vad_on = _DEFAULT.vad_off, _DEFAULT.vad_on
        mid = (vad_off + vad_on) / 2  # above off, below on
        self.assertTrue(vad_off <= mid < vad_on)
        probs = (
            [0.0] * 2
            + [0.9] * _MIN_SPEECH
            + [mid] * 3  # dip: must not close or reset silence timer to closure
            + [0.9] * 2
            + [0.0] * _MIN_SILENCE
        )
        seg = Segmenter(FakeVAD(probs), _DEFAULT)
        out = _push_all(seg, probs)
        self.assertEqual(len(out), 1)


class ForcedSplitTests(unittest.TestCase):
    def test_very_long_speech_forces_a_split(self):
        max_frames = ms_to_frames(_DEFAULT.max_segment_s * 1000.0)
        # Continuous strong speech except one low-probability dip near the end of the
        # first max_frames window, which should be chosen as the split point.
        probs = [0.0] * 2 + [0.9] * _MIN_SPEECH
        remaining = max_frames - len(probs) + 5  # push a bit past the threshold
        body = [0.9] * remaining
        dip_index = len(probs) + remaining - 10
        body[remaining - 10] = 0.6  # still >= vad_off, lower than the rest -> split target
        probs = probs + body
        probs += [0.0] * _MIN_SILENCE  # eventually closes the remainder

        seg = Segmenter(FakeVAD(probs), _DEFAULT)
        out = _push_all(seg, probs)

        self.assertGreaterEqual(len(out), 2)
        forced = [s for s in out if s.forced_split]
        self.assertEqual(len(forced), 1)
        self.assertFalse(out[-1].forced_split)

        # No lost or duplicated samples: concatenating every emitted segment's audio,
        # in order, reproduces every pushed frame except the discarded excess silence
        # beyond post_pad at the very end.
        total_samples = sum(len(s.audio) for s in out)
        kept_silence = min(_POST_PAD, _MIN_SILENCE)
        dropped_silence_frames = _MIN_SILENCE - kept_silence
        expected = len(probs) * FRAME_SAMPLES - dropped_silence_frames * FRAME_SAMPLES
        self.assertEqual(total_samples, expected)

        # Segments must be contiguous and non-overlapping in time.
        for a, b in zip(out, out[1:]):
            self.assertLessEqual(a.end_s, b.start_s + 1e-9)


class FlushTests(unittest.TestCase):
    def test_flush_mid_speech_returns_segment(self):
        probs = [0.0] * 2 + [0.9] * _MIN_SPEECH + [0.9] * 3
        seg = Segmenter(FakeVAD(probs), _DEFAULT)
        _push_all(seg, probs)
        self.assertTrue(seg.speaking)
        out = seg.flush()
        self.assertEqual(len(out), 1)
        self.assertFalse(seg.speaking)

    def test_flush_on_subthreshold_candidate_returns_nothing(self):
        probs = [0.0] * 2 + [0.9] * (_MIN_SPEECH - 1)
        seg = Segmenter(FakeVAD(probs), _DEFAULT)
        _push_all(seg, probs)
        self.assertEqual(seg.flush(), [])

    def test_flush_twice_is_safe(self):
        probs = [0.0] * 2 + [0.9] * _MIN_SPEECH
        seg = Segmenter(FakeVAD(probs), _DEFAULT)
        _push_all(seg, probs)
        first = seg.flush()
        second = seg.flush()
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])


class ResetAndSpeakingEventTests(unittest.TestCase):
    def test_reset_restarts_ids_and_time_base(self):
        probs = [0.0] * 2 + [0.9] * _MIN_SPEECH + [0.0] * _MIN_SILENCE
        seg = Segmenter(FakeVAD(probs + probs), _DEFAULT)
        out1 = _push_all(seg, probs)
        self.assertEqual(out1[0].id, 0)
        seg.reset()
        out2 = _push_all(seg, probs)
        self.assertEqual(out2[0].id, 0)
        self.assertAlmostEqual(out2[0].start_s, out1[0].start_s)

    def test_on_speaking_fires_exactly_once_per_transition(self):
        probs = [0.0] * 2 + [0.9] * _MIN_SPEECH + [0.9] * 3 + [0.0] * _MIN_SILENCE
        seg = Segmenter(FakeVAD(probs), _DEFAULT)
        events = []
        seg.on_speaking(events.append)
        _push_all(seg, probs)
        self.assertEqual(events, [True, False])


class ConfigHonoredTests(unittest.TestCase):
    def test_min_silence_ms_changes_closing_point(self):
        short_cfg = DictationConfig(min_silence_ms=64)  # 2 frames
        probs = [0.0] * 2 + [0.9] * _MIN_SPEECH + [0.0] * 3
        seg = Segmenter(FakeVAD(probs), short_cfg)
        out = _push_all(seg, probs)
        self.assertEqual(len(out), 1)  # closes well before the default 500ms would


class PropertyTests(unittest.TestCase):
    def test_random_scripts_cover_all_and_do_not_overlap(self):
        rng = random.Random(1234)
        for _ in range(20):
            n = rng.randint(20, 80)
            probs = [rng.choice([0.0, 0.2, 0.4, 0.6, 0.9, 0.95]) for _ in range(n)]
            seg = Segmenter(FakeVAD(probs), _DEFAULT)
            out = _push_all(seg, probs)
            out.extend(seg.flush())
            for a, b in zip(out, out[1:]):
                self.assertLessEqual(a.end_s, b.start_s + 1e-9)
                self.assertEqual(a.id + 1, b.id)
            total_pushed_s = n * FRAME_SAMPLES / SAMPLE_RATE
            for s in out:
                self.assertGreaterEqual(s.start_s, 0.0)
                self.assertLessEqual(s.end_s, total_pushed_s + 1e-9)
                self.assertAlmostEqual(
                    len(s.audio), round((s.end_s - s.start_s) * SAMPLE_RATE), delta=1
                )


if __name__ == "__main__":
    unittest.main()
