"""Tests for vaani/dictation: types, interfaces, config, timing and the test fakes.
No network, no mic, no models -- everything here is logic only."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np

from vaani.dictation.config import DictationConfig, ms_to_frames
from vaani.dictation.interfaces import (
    LLM,
    VAD,
    DictationError,
    LLMError,
    LLMTimeout,
    Transcriber,
)
from vaani.dictation.timing import CLEANUP_DONE, SPEECH_END, STT_DONE, Tracer
from vaani.dictation.types import (
    FRAME_MS,
    FRAME_SAMPLES,
    SAMPLE_RATE,
    CleanupPath,
    ErrorEvent,
    FinalEvent,
    PartialEvent,
    Result,
    Segment,
    SpeakingEvent,
    Transcript,
    frames_from_audio,
)
from fakes import FakeClock, FakeLLM, FakeTranscriber, FakeVAD, silence, tone


def _int16(n):
    return np.zeros(n, dtype=np.int16)


class SegmentTests(unittest.TestCase):
    def test_valid_segment(self):
        s = Segment(id=1, audio=_int16(100), start_s=0.0, end_s=1.5, speech_prob=0.8)
        self.assertEqual(s.duration_s, 1.5)

    def test_rejects_wrong_dtype(self):
        with self.assertRaises(ValueError):
            Segment(id=1, audio=np.zeros(10, dtype=np.float32), start_s=0.0, end_s=1.0, speech_prob=0.5)

    def test_rejects_2d_audio(self):
        with self.assertRaises(ValueError):
            Segment(id=1, audio=np.zeros((2, 10), dtype=np.int16), start_s=0.0, end_s=1.0, speech_prob=0.5)

    def test_rejects_end_before_start(self):
        with self.assertRaises(ValueError):
            Segment(id=1, audio=_int16(10), start_s=2.0, end_s=1.0, speech_prob=0.5)

    def test_rejects_prob_above_one(self):
        with self.assertRaises(ValueError):
            Segment(id=1, audio=_int16(10), start_s=0.0, end_s=1.0, speech_prob=1.5)

    def test_rejects_prob_below_zero(self):
        with self.assertRaises(ValueError):
            Segment(id=1, audio=_int16(10), start_s=0.0, end_s=1.0, speech_prob=-0.1)

    def test_equal_start_end_is_allowed(self):
        s = Segment(id=1, audio=_int16(0), start_s=1.0, end_s=1.0, speech_prob=0.0)
        self.assertEqual(s.duration_s, 0.0)


class FramesFromAudioTests(unittest.TestCase):
    def test_exact_multiple(self):
        audio = np.arange(FRAME_SAMPLES * 3, dtype=np.int16)
        frames = list(frames_from_audio(audio))
        self.assertEqual(len(frames), 3)
        for f in frames:
            self.assertEqual(len(f), FRAME_SAMPLES)
        np.testing.assert_array_equal(frames[1], audio[FRAME_SAMPLES : 2 * FRAME_SAMPLES])

    def test_padded_remainder(self):
        audio = np.ones(FRAME_SAMPLES + 10, dtype=np.int16)
        frames = list(frames_from_audio(audio))
        self.assertEqual(len(frames), 2)
        self.assertEqual(len(frames[1]), FRAME_SAMPLES)
        self.assertTrue(np.all(frames[1][:10] == 1))
        self.assertTrue(np.all(frames[1][10:] == 0))

    def test_empty_input(self):
        frames = list(frames_from_audio(_int16(0)))
        self.assertEqual(frames, [])

    def test_constants(self):
        self.assertEqual(SAMPLE_RATE, 16000)
        self.assertEqual(FRAME_SAMPLES, 512)
        self.assertEqual(FRAME_MS, 32)


class ResultAndEventJsonTests(unittest.TestCase):
    def test_result_to_dict_round_trip(self):
        r = Result(
            raw_text="um hello",
            final_text="Hello.",
            language="en",
            path=CleanupPath.RULES,
            timings_ms={"stt_done": 120.5},
            segments=1,
            fallback_reason=None,
        )
        encoded = json.dumps(r.to_dict())
        decoded = json.loads(encoded)
        self.assertEqual(decoded["final_text"], "Hello.")
        self.assertEqual(decoded["path"], "rules")
        self.assertIsNone(decoded["fallback_reason"])

    def test_cleanup_path_values(self):
        self.assertEqual(CleanupPath.LLM.value, "llm")
        self.assertEqual(CleanupPath.RULES.value, "rules")
        self.assertEqual(CleanupPath.VERBATIM.value, "verbatim")
        self.assertEqual(CleanupPath.NONE.value, "none")

    def test_speaking_event(self):
        ev = SpeakingEvent(speaking=True)
        d = json.loads(json.dumps(ev.to_dict()))
        self.assertEqual(d, {"type": "vad", "speaking": True})

    def test_partial_event(self):
        ev = PartialEvent(segment_id=3, text="hel")
        d = json.loads(json.dumps(ev.to_dict()))
        self.assertEqual(d, {"type": "partial", "segment_id": 3, "text": "hel"})

    def test_final_event_nests_result(self):
        r = Result("raw", "final", "en", CleanupPath.VERBATIM, {}, 0)
        ev = FinalEvent(result=r)
        d = json.loads(json.dumps(ev.to_dict()))
        self.assertEqual(d["type"], "final")
        self.assertEqual(d["result"]["path"], "verbatim")

    def test_error_event(self):
        ev = ErrorEvent(code="llm_timeout", message="took too long")
        d = json.loads(json.dumps(ev.to_dict()))
        self.assertEqual(d, {"type": "error", "code": "llm_timeout", "message": "took too long"})

    def test_transcript_fields(self):
        t = Transcript(segment_id=1, text="hi", language="en")
        self.assertIsNone(t.avg_logprob)
        self.assertIsNone(t.no_speech_prob)


class DictationConfigTests(unittest.TestCase):
    def test_defaults(self):
        c = DictationConfig()
        self.assertEqual(c.vad_on, 0.5)
        self.assertEqual(c.vad_off, 0.35)
        self.assertEqual(c.min_speech_frames, 2)
        self.assertEqual(c.min_silence_ms, 500)
        self.assertEqual(c.pre_pad_ms, 200)
        self.assertEqual(c.post_pad_ms, 150)
        self.assertEqual(c.max_segment_s, 12.0)
        self.assertIsNone(c.language)
        self.assertEqual(c.context_chars, 200)
        self.assertEqual(c.beam_size, 1)
        self.assertEqual(c.llm_model, "llama3.2:3b")
        self.assertEqual(c.llm_timeout_s, 1.5)
        self.assertTrue(c.llm_enabled)
        self.assertEqual(c.llm_fewshot, 2)
        self.assertEqual(c.llm_min_words, 8)
        self.assertEqual(c.length_ratio_min, 0.5)
        self.assertEqual(c.length_ratio_max, 1.5)
        self.assertEqual(c.profile, "neutral")
        self.assertEqual(c.dictionary_path, "vaani_dictionary.db")
        self.assertEqual(c.promote_after, 3)

    def test_env_override_float(self):
        c = DictationConfig.from_env({"VAANI_DICT_VAD_ON": "0.7"})
        self.assertEqual(c.vad_on, 0.7)

    def test_env_override_int(self):
        c = DictationConfig.from_env({"VAANI_DICT_MIN_SPEECH_FRAMES": "5"})
        self.assertEqual(c.min_speech_frames, 5)

    def test_env_override_bool_variants(self):
        for value, expected in [
            ("1", True), ("true", True), ("True", True), ("yes", True),
            ("0", False), ("false", False), ("no", False),
        ]:
            c = DictationConfig.from_env({"VAANI_DICT_LLM_ENABLED": value})
            self.assertEqual(c.llm_enabled, expected, value)

    def test_env_override_str(self):
        c = DictationConfig.from_env({"VAANI_DICT_LLM_MODEL": "qwen2.5:7b"})
        self.assertEqual(c.llm_model, "qwen2.5:7b")

    def test_env_override_optional_none(self):
        for value in ("none", "None", ""):
            c = DictationConfig.from_env({"VAANI_DICT_LANGUAGE": value})
            self.assertIsNone(c.language, value)

    def test_env_override_optional_value(self):
        c = DictationConfig.from_env({"VAANI_DICT_LANGUAGE": "hi"})
        self.assertEqual(c.language, "hi")

    def test_bad_env_float_names_the_variable(self):
        with self.assertRaises(ValueError) as ctx:
            DictationConfig.from_env({"VAANI_DICT_VAD_ON": "not-a-number"})
        self.assertIn("VAANI_DICT_VAD_ON", str(ctx.exception))

    def test_bad_env_int_names_the_variable(self):
        with self.assertRaises(ValueError) as ctx:
            DictationConfig.from_env({"VAANI_DICT_BEAM_SIZE": "abc"})
        self.assertIn("VAANI_DICT_BEAM_SIZE", str(ctx.exception))

    def test_bad_env_bool_names_the_variable(self):
        with self.assertRaises(ValueError) as ctx:
            DictationConfig.from_env({"VAANI_DICT_LLM_ENABLED": "maybe"})
        self.assertIn("VAANI_DICT_LLM_ENABLED", str(ctx.exception))

    def test_validate_vad_order(self):
        with self.assertRaises(ValueError):
            DictationConfig(vad_on=0.3, vad_off=0.5)

    def test_validate_vad_bounds(self):
        with self.assertRaises(ValueError):
            DictationConfig(vad_on=1.5)

    def test_validate_positive_durations(self):
        with self.assertRaises(ValueError):
            DictationConfig(min_silence_ms=0)
        with self.assertRaises(ValueError):
            DictationConfig(max_segment_s=-1)

    def test_validate_ratio_bounds(self):
        with self.assertRaises(ValueError):
            DictationConfig(length_ratio_min=1.2)
        with self.assertRaises(ValueError):
            DictationConfig(length_ratio_max=0.8)

    def test_validate_profile(self):
        with self.assertRaises(ValueError):
            DictationConfig(profile="sarcastic")

    def test_validate_language(self):
        with self.assertRaises(ValueError):
            DictationConfig(language="fr")

    def test_validate_llm_fewshot_range(self):
        with self.assertRaises(ValueError):
            DictationConfig(llm_fewshot=-1)
        with self.assertRaises(ValueError):
            DictationConfig(llm_fewshot=6)
        DictationConfig(llm_fewshot=0)  # boundary: must not raise
        DictationConfig(llm_fewshot=5)  # boundary: must not raise

    def test_validate_llm_min_words_non_negative(self):
        with self.assertRaises(ValueError):
            DictationConfig(llm_min_words=-1)
        DictationConfig(llm_min_words=0)  # boundary: must not raise

    def test_env_override_llm_fewshot(self):
        c = DictationConfig.from_env({"VAANI_DICT_LLM_FEWSHOT": "4"})
        self.assertEqual(c.llm_fewshot, 4)

    def test_env_override_llm_min_words(self):
        c = DictationConfig.from_env({"VAANI_DICT_LLM_MIN_WORDS": "0"})
        self.assertEqual(c.llm_min_words, 0)

    def test_ms_to_frames(self):
        self.assertEqual(ms_to_frames(32), 1)
        self.assertEqual(ms_to_frames(33), 2)
        self.assertEqual(ms_to_frames(0), 0)
        self.assertEqual(ms_to_frames(500), 16)
        self.assertEqual(ms_to_frames(64), 2)


class TracerTests(unittest.TestCase):
    def test_report_math(self):
        clock = FakeClock()
        tracer = Tracer(clock=clock)
        tracer.start()
        clock.advance(0.100)
        tracer.mark(SPEECH_END)
        clock.advance(0.250)
        tracer.mark(STT_DONE)
        clock.advance(0.030)
        tracer.mark(CLEANUP_DONE)
        report = tracer.report()
        self.assertEqual(report[SPEECH_END], 100.0)
        self.assertEqual(report[STT_DONE], 250.0)
        self.assertEqual(report[CLEANUP_DONE], 30.0)
        self.assertEqual(report["total_ms"], 380.0)

    def test_elapsed_ms(self):
        clock = FakeClock()
        tracer = Tracer(clock=clock)
        tracer.start()
        clock.advance(0.2)
        tracer.mark(SPEECH_END)
        self.assertEqual(tracer.elapsed_ms(SPEECH_END), 200.0)

    def test_double_mark_raises(self):
        clock = FakeClock()
        tracer = Tracer(clock=clock)
        tracer.start()
        tracer.mark(SPEECH_END)
        with self.assertRaises(ValueError):
            tracer.mark(SPEECH_END)

    def test_mark_before_start_raises(self):
        tracer = Tracer(clock=FakeClock())
        with self.assertRaises(ValueError):
            tracer.mark(SPEECH_END)

    def test_span_marks_on_exit(self):
        clock = FakeClock()
        tracer = Tracer(clock=clock)
        tracer.start()
        with tracer.span(SPEECH_END):
            clock.advance(0.05)
        self.assertEqual(tracer.elapsed_ms(SPEECH_END), 50.0)

    def test_span_marks_even_on_exception(self):
        clock = FakeClock()
        tracer = Tracer(clock=clock)
        tracer.start()
        with self.assertRaises(RuntimeError):
            with tracer.span(SPEECH_END):
                raise RuntimeError("boom")
        self.assertIn(SPEECH_END, tracer.report())

    def test_report_before_start_raises(self):
        tracer = Tracer(clock=FakeClock())
        with self.assertRaises(ValueError):
            tracer.report()

    def test_empty_report_after_start(self):
        tracer = Tracer(clock=FakeClock())
        tracer.start()
        self.assertEqual(tracer.report(), {"total_ms": 0.0})


class FakesSatisfyProtocolsTests(unittest.TestCase):
    def test_fake_vad_protocol(self):
        v = FakeVAD([0.1, 0.9])
        self.assertIsInstance(v, VAD)

    def test_fake_vad_sequence_then_zero(self):
        v = FakeVAD([0.2, 0.8])
        frame = _int16(FRAME_SAMPLES)
        self.assertEqual(v.score(frame), 0.2)
        self.assertEqual(v.score(frame), 0.8)
        self.assertEqual(v.score(frame), 0.0)
        self.assertEqual(v.calls, 3)

    def test_fake_vad_reset_rewinds(self):
        v = FakeVAD([0.3])
        frame = _int16(FRAME_SAMPLES)
        v.score(frame)
        v.reset()
        self.assertEqual(v.score(frame), 0.3)

    def test_fake_transcriber_protocol(self):
        t = FakeTranscriber(["hello"])
        self.assertIsInstance(t, Transcriber)

    def test_fake_transcriber_records_calls(self):
        t = FakeTranscriber(["one", "two"], language="hi")
        audio = tone(0.1)
        r1 = t.transcribe(audio, prompt="ctx", language="hi")
        r2 = t.transcribe(audio)
        self.assertEqual(r1.text, "one")
        self.assertEqual(r2.text, "two")
        self.assertEqual(r2.language, "hi")
        self.assertEqual(t.calls, [("ctx", "hi", len(audio)), (None, None, len(audio))])

    def test_fake_llm_protocol(self):
        l = FakeLLM(["{}"])
        self.assertIsInstance(l, LLM)

    def test_fake_llm_returns_in_order(self):
        l = FakeLLM(["a", "b"])
        self.assertEqual(l.complete([], schema={}, timeout_s=1.0), "a")
        self.assertEqual(l.complete([], schema={}, timeout_s=1.0), "b")
        self.assertEqual(len(l.calls), 2)

    def test_fake_llm_raises_given_exception(self):
        l = FakeLLM([LLMError("bad json")])
        with self.assertRaises(LLMError):
            l.complete([], schema={}, timeout_s=1.0)

    def test_error_hierarchy(self):
        self.assertTrue(issubclass(LLMError, DictationError))
        self.assertTrue(issubclass(LLMTimeout, LLMError))

    def test_fake_llm_raises_timeout_without_sleeping(self):
        l = FakeLLM(["too slow"], delay_s=5.0)
        with self.assertRaises(LLMTimeout):
            l.complete([], schema={}, timeout_s=0.1)

    def test_fake_clock_advances(self):
        clock = FakeClock()
        self.assertEqual(clock(), 0.0)
        clock.advance(1.5)
        self.assertEqual(clock(), 1.5)

    def test_fake_clock_step(self):
        clock = FakeClock(step=0.1)
        self.assertEqual(clock(), 0.0)
        self.assertEqual(clock(), 0.1)

    def test_tone_and_silence_shapes(self):
        a = tone(0.5)
        s = silence(0.5)
        self.assertEqual(a.dtype, np.int16)
        self.assertEqual(s.dtype, np.int16)
        self.assertEqual(len(a), SAMPLE_RATE // 2)
        self.assertEqual(len(s), SAMPLE_RATE // 2)
        self.assertTrue(np.all(s == 0))


class NoHeavyImportsTests(unittest.TestCase):
    def test_importing_dictation_does_not_pull_in_heavy_deps(self):
        repo_root = os.path.dirname(os.path.dirname(__file__))
        script = (
            "import sys\n"
            f"sys.path.insert(0, {repo_root!r})\n"
            "import vaani.dictation\n"
            "heavy = ('faster_whisper', 'onnxruntime', 'sounddevice', 'openwakeword')\n"
            "loaded = [m for m in heavy if m in sys.modules]\n"
            "print(','.join(loaded))\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-c", script],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "", f"unexpectedly loaded: {result.stdout.strip()}")


if __name__ == "__main__":
    unittest.main()
