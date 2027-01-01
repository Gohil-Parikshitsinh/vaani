"""Tests for vaani.dictation.pipeline.DictationSession (Phase 1G).

Uses FakeVAD (per-frame probability scripts), FakeTranscriber, FakeLLM, an in-memory
Dictionary (wrapped by a thin call-counting spy) and FakeClock -- no real audio, models
or network. `_frames()` below feeds plain zero frames: FakeVAD ignores frame content
(it just returns the next scripted probability) and FakeTranscriber ignores audio
content too (it returns the next scripted text), so the *content* of a frame never
matters here, only how many are fed and what the VAD script says about them.
"""
from __future__ import annotations

import json
import threading
import unittest
from unittest import mock

import numpy as np

from tests.fakes import FakeClock, FakeLLM, FakeTranscriber, FakeVAD

from vaani.dictation.config import DictationConfig
from vaani.dictation.dictionary import Dictionary
from vaani.dictation.interfaces import DictationError, LLMError, LLMTimeout
from vaani.dictation.pipeline import DictationSession, build_session
from vaani.dictation.postprocess import PostProcessor
from vaani.dictation.profiles import PROFILES
from vaani.dictation.types import (
    CleanupPath,
    ErrorEvent,
    FinalEvent,
    FRAME_SAMPLES,
    PartialEvent,
    SpeakingEvent,
)


def _frames(n: int):
    frame = np.zeros(FRAME_SAMPLES, dtype=np.int16)
    for _ in range(n):
        yield frame


def _speech_script(lead_silence: int = 3, speech: int = 10, trail_silence: int = 20) -> list[float]:
    """A FakeVAD probability script producing exactly one closed segment during feed()
    (16 consecutive low-probability frames, the default min_silence_ms, close it before
    the test ever calls end())."""
    return [0.1] * lead_silence + [0.9] * speech + [0.05] * trail_silence


def _good(text: str) -> str:
    return json.dumps({"text": text})


class SpyDictionary(Dictionary):
    """A real (in-memory) Dictionary that also records how many times record_use()/
    learn() were called and with what, so tests can check "called exactly once"."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.record_use_calls: list[list[str]] = []
        self.learn_calls: list[tuple[str, str | None]] = []

    def record_use(self, terms) -> None:
        terms = list(terms)
        self.record_use_calls.append(terms)
        return super().record_use(terms)

    def learn(self, final_text: str, language: str | None = None):
        self.learn_calls.append((final_text, language))
        return super().learn(final_text, language)


def _make_session(
    *,
    transcriber_script=("hello world",),
    llm_responses=None,
    use_llm=True,
    dictionary=None,
    on_event=None,
    config=None,
    clock=None,
    vad_script=None,
):
    # llm_min_words defaults to 0 here (not the real default of 8): most of this file's
    # scripted transcripts are a handful of words and these tests exercise everything
    # *except* the length-based skip (see LLMMinWordsPipelineTests, which overrides it
    # explicitly), so leaving the real default in would silently reroute them to the rules
    # path instead of the LLM path they're written to test.
    config = config or DictationConfig(llm_min_words=0)
    vad = FakeVAD(vad_script if vad_script is not None else _speech_script())
    transcriber = FakeTranscriber(list(transcriber_script))
    llm = FakeLLM(list(llm_responses)) if (use_llm and llm_responses is not None) else None
    dictionary = dictionary if dictionary is not None else SpyDictionary(":memory:")
    postprocessor = PostProcessor(llm, config=config, dictionary=dictionary, clock=clock or FakeClock())
    session = DictationSession(
        vad=vad,
        transcriber=transcriber,
        postprocessor=postprocessor,
        config=config,
        dictionary=dictionary,
        on_event=on_event,
        clock=clock or FakeClock(step=0.001),
    )
    return session, vad, transcriber, llm, dictionary


class FullUtteranceTests(unittest.TestCase):
    def test_event_order_and_result_fields(self) -> None:
        events: list[object] = []
        session, *_ = _make_session(
            transcriber_script=["hello world"], llm_responses=[_good("Hello world.")],
            on_event=events.append,
        )
        try:
            session.begin(language="en")
            for frame in _frames(33):
                session.feed(frame)
            result = session.end()
        finally:
            session.close()

        self.assertEqual(events[0], SpeakingEvent(True))
        self.assertIsInstance(events[-1], FinalEvent)
        self.assertEqual(events[-1].result, result)

        speaking_events = [e for e in events if isinstance(e, SpeakingEvent)]
        self.assertEqual(speaking_events, [SpeakingEvent(True), SpeakingEvent(False)])

        partials = [e for e in events if isinstance(e, PartialEvent)]
        self.assertEqual(len(partials), 1)
        self.assertEqual(partials[0].text, "hello world")
        # The partial for the utterance's only segment is necessarily available before
        # end() returns (finish() blocks for it) -- it must appear before FinalEvent.
        self.assertLess(events.index(partials[0]), events.index(events[-1]))

        self.assertEqual(result.raw_text, "hello world")
        self.assertEqual(result.final_text, "Hello world.")
        self.assertEqual(result.language, "en")
        self.assertEqual(result.path, CleanupPath.LLM)
        self.assertEqual(result.segments, 1)
        self.assertIsNone(result.fallback_reason)
        for key in ("speech_end", "stt_done", "cleanup_done", "total_ms", "stt_wait_ms", "total_stt_ms", "llm_ms"):
            self.assertIn(key, result.timings_ms)

    def test_reuses_same_streaming_transcriber_across_utterances(self) -> None:
        session, *_ = _make_session(
            transcriber_script=["first", "second"],
            llm_responses=[_good("First."), _good("Second.")],
        )
        try:
            session.begin()
            for frame in _frames(33):
                session.feed(frame)
            r1 = session.end()

            streaming_before = session._streaming
            thread_before = streaming_before._thread

            session.begin()
            for frame in _frames(33):
                session.feed(frame)
            r2 = session.end()

            self.assertIs(session._streaming, streaming_before)
            self.assertIs(session._streaming._thread, thread_before)
            self.assertEqual(r1.final_text, "First.")
            self.assertEqual(r2.final_text, "Second.")
        finally:
            session.close()


class ProfileTests(unittest.TestCase):
    def test_profile_from_app(self) -> None:
        session, _vad, _transcriber, llm, _dict = _make_session(
            transcriber_script=["print hello"], llm_responses=["should never be used"],
        )
        try:
            session.begin(app="code.exe")
            for frame in _frames(33):
                session.feed(frame)
            result = session.end()
        finally:
            session.close()

        self.assertEqual(result.path, CleanupPath.VERBATIM)
        self.assertEqual(llm.calls, [])

    def test_explicit_profile_wins_over_app(self) -> None:
        session, *_rest, llm, _dict = _make_session(
            transcriber_script=["hi there"], llm_responses=[_good("Hi there!")],
        )
        try:
            session.begin(profile="casual", app="code.exe")
            for frame in _frames(33):
                session.feed(frame)
            result = session.end()
        finally:
            session.close()

        self.assertEqual(result.path, CleanupPath.LLM)
        self.assertEqual(len(llm.calls), 1)


class FallbackPathTests(unittest.TestCase):
    def test_llm_fallback_reason_surfaces(self) -> None:
        session, *_rest = _make_session(
            transcriber_script=["hello there"], llm_responses=[LLMTimeout("slow")],
        )
        try:
            session.begin()
            for frame in _frames(33):
                session.feed(frame)
            result = session.end()
        finally:
            session.close()

        self.assertEqual(result.path, CleanupPath.RULES)
        self.assertEqual(result.fallback_reason, "timeout")

    def test_no_llm_gives_rules_path(self) -> None:
        config = DictationConfig()
        vad = FakeVAD(_speech_script())
        transcriber = FakeTranscriber(["hello there"])
        dictionary = SpyDictionary(":memory:")
        postprocessor = PostProcessor(None, config=config, dictionary=dictionary)
        session = DictationSession(
            vad=vad, transcriber=transcriber, postprocessor=postprocessor,
            config=config, dictionary=dictionary, clock=FakeClock(step=0.001),
        )
        try:
            session.begin()
            for frame in _frames(33):
                session.feed(frame)
            result = session.end()
        finally:
            session.close()

        self.assertEqual(result.path, CleanupPath.RULES)
        self.assertIsNone(result.fallback_reason)


class DictionaryIntegrationTests(unittest.TestCase):
    def test_replacements_and_record_use_and_learn_once_per_utterance(self) -> None:
        dictionary = SpyDictionary(":memory:")
        dictionary.add("Parikshit", language="en")
        session, *_rest = _make_session(
            transcriber_script=["call parikshit now"],
            llm_responses=None,
            use_llm=False,
            dictionary=dictionary,
        )
        try:
            session.begin(language="en")
            for frame in _frames(33):
                session.feed(frame)
            result = session.end()
        finally:
            session.close()

        self.assertIn("Parikshit", result.final_text)
        self.assertEqual(len(dictionary.record_use_calls), 1)
        self.assertEqual(len(dictionary.learn_calls), 1)
        self.assertEqual(dictionary.learn_calls[0][0], result.final_text)

    def test_no_learning_on_cancel(self) -> None:
        dictionary = SpyDictionary(":memory:")
        session, *_rest = _make_session(
            transcriber_script=["irrelevant"], use_llm=False, dictionary=dictionary,
        )
        try:
            session.begin()
            for frame in _frames(13):  # speech started, not yet closed
                session.feed(frame)
            session.cancel()
        finally:
            session.close()

        self.assertEqual(dictionary.record_use_calls, [])
        self.assertEqual(dictionary.learn_calls, [])

    def test_no_learning_on_empty_text(self) -> None:
        dictionary = SpyDictionary(":memory:")
        session, *_rest = _make_session(
            use_llm=False, dictionary=dictionary, vad_script=[0.1] * 10,
        )
        try:
            session.begin()
            for frame in _frames(10):  # all below vad_on: no segment ever opens
                session.feed(frame)
            result = session.end()
        finally:
            session.close()

        self.assertEqual(result.final_text, "")
        self.assertEqual(dictionary.record_use_calls, [])
        self.assertEqual(dictionary.learn_calls, [])


class CancelTests(unittest.TestCase):
    def test_cancel_mid_utterance_discards_and_session_is_reusable(self) -> None:
        events: list[object] = []
        session, *_rest = _make_session(
            transcriber_script=["one", "two"], llm_responses=[_good("One."), _good("Two.")],
            on_event=events.append,
        )
        try:
            session.begin()
            for frame in _frames(13):
                session.feed(frame)
            self.assertTrue(session.active)
            session.cancel()
            self.assertFalse(session.active)
            self.assertFalse(any(isinstance(e, FinalEvent) for e in events))

            # session is reusable: a fresh utterance works normally afterwards.
            session.begin()
            for frame in _frames(33):
                session.feed(frame)
            result = session.end()
            self.assertEqual(result.final_text, "One.")
        finally:
            session.close()

    def test_cancel_when_idle_is_a_no_op(self) -> None:
        session, *_rest = _make_session(use_llm=False)
        try:
            session.cancel()  # must not raise
            self.assertFalse(session.active)
        finally:
            session.close()


class StateErrorTests(unittest.TestCase):
    def test_begin_twice_raises(self) -> None:
        session, *_rest = _make_session(use_llm=False)
        try:
            session.begin()
            with self.assertRaises(DictationError):
                session.begin()
        finally:
            session.cancel()
            session.close()

    def test_feed_before_begin_raises(self) -> None:
        session, *_rest = _make_session(use_llm=False)
        try:
            with self.assertRaises(DictationError):
                session.feed(next(_frames(1)))
        finally:
            session.close()

    def test_end_before_begin_raises(self) -> None:
        session, *_rest = _make_session(use_llm=False)
        try:
            with self.assertRaises(DictationError):
                session.end()
        finally:
            session.close()

    def test_close_is_idempotent(self) -> None:
        session, *_rest = _make_session(use_llm=False)
        session.close()
        session.close()  # must not raise


class OnEventSafetyTests(unittest.TestCase):
    def test_raising_on_event_does_not_break_session(self) -> None:
        def bad_on_event(_event):
            raise RuntimeError("callback exploded")

        session, *_rest = _make_session(
            transcriber_script=["hello there"], llm_responses=[_good("Hello there.")],
            on_event=bad_on_event,
        )
        try:
            session.begin()
            for frame in _frames(33):
                session.feed(frame)
            result = session.end()  # must not raise despite on_event always raising
        finally:
            session.close()

        self.assertEqual(result.final_text, "Hello there.")


class ErrorPathTests(unittest.TestCase):
    def test_unexpected_postprocess_exception_yields_error_event_and_empty_result(self) -> None:
        class BrokenPostProcessor:
            def process(self, *args, **kwargs):
                raise RuntimeError("postprocess exploded")

        events: list[object] = []
        config = DictationConfig()
        vad = FakeVAD(_speech_script())
        transcriber = FakeTranscriber(["hello there"])
        session = DictationSession(
            vad=vad, transcriber=transcriber, postprocessor=BrokenPostProcessor(),
            config=config, on_event=events.append, clock=FakeClock(step=0.001),
        )
        try:
            session.begin()
            for frame in _frames(33):
                session.feed(frame)
            result = session.end()

            self.assertEqual(result.final_text, "")
            self.assertEqual(result.path, CleanupPath.NONE)
            self.assertEqual(result.fallback_reason, "error: RuntimeError")
            self.assertFalse(session.active)
            error_events = [e for e in events if isinstance(e, ErrorEvent)]
            self.assertEqual(len(error_events), 1)
            self.assertEqual(error_events[0].code, "pipeline_error")
            final_events = [e for e in events if isinstance(e, FinalEvent)]
            self.assertEqual(len(final_events), 1)
            self.assertEqual(final_events[0].result, result)

            # session is reusable after an error.
            session.begin()
            for frame in _frames(1):
                session.feed(frame)
            session.cancel()
        finally:
            session.close()


class SilenceOnlyTests(unittest.TestCase):
    def test_silence_only_utterance(self) -> None:
        dictionary = SpyDictionary(":memory:")
        session, *_rest = _make_session(
            use_llm=False, dictionary=dictionary, vad_script=[0.1] * 10,
        )
        try:
            session.begin()
            for frame in _frames(10):  # never reaches vad_on
                session.feed(frame)
            result = session.end()
        finally:
            session.close()

        self.assertEqual(result.final_text, "")
        self.assertEqual(result.path, CleanupPath.NONE)
        self.assertEqual(result.segments, 0)
        self.assertEqual(dictionary.record_use_calls, [])
        self.assertEqual(dictionary.learn_calls, [])


class BuildSessionLLMSpeedProbeTests(unittest.TestCase):
    """7A: build_session()'s startup speed probe. Real `build_session()`, with
    `WhisperTranscriber` (needs faster_whisper, not installed in this sandbox) and
    `OllamaLLM` (would make a real network call) replaced by fakes -- everything else
    (VAD, Dictionary, PostProcessor, DictationSession) is the real thing."""

    def setUp(self) -> None:
        patcher = mock.patch("vaani.dictation.whisper_backend.WhisperTranscriber")
        fake_transcriber_cls = patcher.start()
        self.addCleanup(patcher.stop)
        fake_transcriber_cls.return_value.warmup.return_value = None

    def _patch_llm(self, fake_llm) -> None:
        patcher = mock.patch("vaani.dictation.ollama_client.OllamaLLM", return_value=fake_llm)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _patch_probe(self, *, return_value=None, side_effect=None):
        # `probe_llm_latency`'s own correctness (it measures real elapsed time through
        # `llm.complete()`) is tested directly in test_dictation_postprocess.py; here we
        # only need build_session() to act correctly on whatever it returns/raises, so
        # stubbing it out keeps these tests deterministic without a real clock/sleep.
        patcher = mock.patch(
            "vaani.dictation.postprocess.probe_llm_latency",
            return_value=return_value,
            side_effect=side_effect,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_probe_over_budget_disables_llm_for_dictation(self) -> None:
        self._patch_llm(FakeLLM([]))
        self._patch_probe(return_value=5000.0)
        logs: list[str] = []
        config = DictationConfig(llm_timeout_s=1.0, dictionary_path=":memory:")

        session = build_session(config, warmup=True, log=logs.append)
        self.addCleanup(session.close)

        self.assertFalse(session.llm_active)
        self.assertTrue(
            any(
                "LLM clean-up disabled" in line and "5000ms" in line and "1000ms" in line
                for line in logs
            ),
            logs,
        )

    def test_probe_under_budget_keeps_llm_enabled(self) -> None:
        self._patch_llm(FakeLLM([]))
        self._patch_probe(return_value=200.0)
        config = DictationConfig(llm_timeout_s=5.0, dictionary_path=":memory:")

        session = build_session(config, warmup=True, log=lambda *a, **k: None)
        self.addCleanup(session.close)

        self.assertTrue(session.llm_active)

    def test_no_warmup_skips_the_probe_entirely(self) -> None:
        # /transcribe-file (vaani/server/api.py) calls build_session(warmup=False) for a
        # one-off session -- the probe must not add a network round trip there.
        fake_llm = FakeLLM([], delay_s=5.0)
        self._patch_llm(fake_llm)
        config = DictationConfig(llm_timeout_s=1.0, dictionary_path=":memory:")

        session = build_session(config, warmup=False, log=lambda *a, **k: None)
        self.addCleanup(session.close)

        self.assertTrue(session.llm_active)
        self.assertEqual(fake_llm.calls, [])

    def test_probe_error_also_disables_llm(self) -> None:
        fake_llm = FakeLLM([LLMError("ollama unreachable: boom")])
        self._patch_llm(fake_llm)
        logs: list[str] = []
        config = DictationConfig(dictionary_path=":memory:")

        session = build_session(config, warmup=True, log=logs.append)
        self.addCleanup(session.close)

        self.assertFalse(session.llm_active)
        self.assertTrue(any("LLM clean-up disabled" in line for line in logs), logs)


if __name__ == "__main__":
    unittest.main()


class BuildSessionBackgroundLLMTests(BuildSessionLLMSpeedProbeTests):
    """background_llm=True: build_session() returns as soon as Whisper is warm, with the
    rules path active, and attaches the LLM only after the background warm-up + speed probe
    passes. Reuses the probe tests' fakes; their own tests run again here harmlessly."""

    def _build(self, probe_ms: float, warmup_gate: threading.Event):
        llm = FakeLLM([])
        llm.warmup = lambda timeout_s=60: warmup_gate.wait(5) and 0.0
        self._patch_llm(llm)
        self._patch_probe(return_value=probe_ms)
        results: list = []
        done = threading.Event()

        def on_ready(active, reason):
            results.append((active, reason))
            done.set()

        config = DictationConfig(llm_timeout_s=1.5, dictionary_path=":memory:")
        session = build_session(
            config, warmup=True, log=lambda *a, **k: None, background_llm=True, on_llm_ready=on_ready
        )
        self.addCleanup(session.close)
        return session, results, done

    def test_returns_before_the_llm_is_ready_then_attaches_it(self) -> None:
        gate = threading.Event()
        session, results, done = self._build(probe_ms=800.0, warmup_gate=gate)
        # Ollama is still "warming up": the session is already usable on the rules path.
        self.assertFalse(session.llm_active)
        self.assertEqual(results, [])
        gate.set()
        self.assertTrue(done.wait(5))
        self.assertTrue(session.llm_active)
        self.assertEqual(results[0][0], True)

    def test_slow_probe_leaves_rules_only_and_reports_why(self) -> None:
        gate = threading.Event()
        gate.set()
        session, results, done = self._build(probe_ms=4000.0, warmup_gate=gate)
        self.assertTrue(done.wait(5))
        self.assertFalse(session.llm_active)
        self.assertEqual(results[0][0], False)
        self.assertIn("4000 ms", results[0][1])

