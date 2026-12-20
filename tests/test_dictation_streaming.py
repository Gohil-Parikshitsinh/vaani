"""Tests for vaani.dictation.streaming.StreamingTranscriber (Phase 1E).

Uses FakeTranscriber with real background threads (the worker is real -- a single
thread pulling a FIFO queue -- so these tests exercise real ordering/timeout/timing
behaviour, not a simulation of it). Delays are simulated with a callable script that
calls time.sleep() itself, since FakeTranscriber.delay_s is recorded but not applied by
fakes.py (this test file supplies its own delay mechanism, kept local to it).
"""
from __future__ import annotations

import sys
import threading
import time
import random
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import FakeTranscriber, tone  # noqa: E402

from vaani.dictation.config import DictationConfig  # noqa: E402
from vaani.dictation.interfaces import DictationError  # noqa: E402
from vaani.dictation.streaming import StreamingTranscriber, UtteranceTranscript  # noqa: E402
from vaani.dictation.types import Segment, Transcript  # noqa: E402


def _segment(seg_id: int, *, seconds: float = 1.0, speech_prob: float = 0.9, start_s: float = 0.0) -> Segment:
    return Segment(
        id=seg_id,
        audio=tone(seconds),
        start_s=start_s,
        end_s=start_s + seconds,
        speech_prob=speech_prob,
    )


def _delayed_script(texts: list[str], delays: list[float]):
    """A FakeTranscriber-compatible callable script: sleeps `delays[i]` before
    returning `texts[i]` on the i-th call."""
    calls = {"i": 0}

    def script(audio, prompt, language):
        i = calls["i"]
        calls["i"] += 1
        if i < len(delays) and delays[i]:
            time.sleep(delays[i])
        return texts[i]

    return script


class StreamingTranscriberOrderingTest(unittest.TestCase):
    def test_order_preserved_even_when_earlier_segment_is_slower(self) -> None:
        script = _delayed_script(["first", "second", "third"], [0.15, 0.0, 0.0])
        transcriber = FakeTranscriber(script)
        config = DictationConfig()
        st = StreamingTranscriber(transcriber, config=config)
        try:
            st.start(language="en")
            st.submit(_segment(0))
            st.submit(_segment(1))
            st.submit(_segment(2))
            result = st.finish(timeout_s=5.0)
        finally:
            st.close()
        self.assertEqual([t.text for t in result.transcripts], ["first", "second", "third"])
        self.assertEqual([t.segment_id for t in result.transcripts], [0, 1, 2])
        self.assertEqual(result.text, "first second third")

    def test_finish_waits_for_queued_work(self) -> None:
        script = _delayed_script(["only"], [0.1])
        st = StreamingTranscriber(FakeTranscriber(script), config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            result = st.finish()
        finally:
            st.close()
        self.assertEqual(result.text, "only")
        self.assertEqual(result.dropped, [])


class StreamingTranscriberLifecycleTest(unittest.TestCase):
    def test_submit_before_start_raises(self) -> None:
        st = StreamingTranscriber(FakeTranscriber(["x"]), config=DictationConfig())
        try:
            with self.assertRaises(DictationError):
                st.submit(_segment(0))
        finally:
            st.close()

    def test_submit_after_finish_raises(self) -> None:
        st = StreamingTranscriber(FakeTranscriber(["x"]), config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            st.finish()
            with self.assertRaises(DictationError):
                st.submit(_segment(1))
        finally:
            st.close()

    def test_start_resets_everything(self) -> None:
        st = StreamingTranscriber(FakeTranscriber(["hello", "world"]), config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            st.finish()
            st.start()
            result = st.finish()
        finally:
            st.close()
        self.assertEqual(result.text, "")
        self.assertEqual(result.transcripts, [])
        self.assertEqual(result.dropped, [])

    def test_close_is_idempotent_and_stops_thread(self) -> None:
        st = StreamingTranscriber(FakeTranscriber(["hello"]), config=DictationConfig())
        st.start()
        st.submit(_segment(0))
        st.finish()
        st.close()
        st.close()  # must not raise or hang

    def test_context_manager_closes(self) -> None:
        with StreamingTranscriber(FakeTranscriber(["hello"]), config=DictationConfig()) as st:
            st.start()
            st.submit(_segment(0))
            result = st.finish()
        self.assertEqual(result.text, "hello")


class StreamingTranscriberPromptTest(unittest.TestCase):
    def test_glossary_only_on_first_segment_then_context_carryover(self) -> None:
        transcriber = FakeTranscriber(["hello world", "second segment"])
        config = DictationConfig(context_chars=200)
        st = StreamingTranscriber(
            transcriber, config=config, prompt_terms=lambda: ["Parikshit", "Gohil"]
        )
        try:
            st.start()
            st.submit(_segment(0))
            st.submit(_segment(1))
            st.finish()
        finally:
            st.close()
        prompt0, _, _ = transcriber.calls[0]
        prompt1, _, _ = transcriber.calls[1]
        self.assertEqual(prompt0, "Glossary: Parikshit, Gohil.")
        self.assertIn("Glossary: Parikshit, Gohil.", prompt1)
        self.assertIn("hello world", prompt1)

    def test_no_glossary_when_prompt_terms_is_none(self) -> None:
        transcriber = FakeTranscriber(["hello"])
        st = StreamingTranscriber(transcriber, config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            st.finish()
        finally:
            st.close()
        prompt0, _, _ = transcriber.calls[0]
        self.assertIsNone(prompt0)

    def test_context_trimmed_to_context_chars(self) -> None:
        # Varied text (not "a" * 500, which the repetition filter rightly drops as a loop).
        rng = random.Random(7)
        long_text = "".join(rng.choice("abcdefghijklmnopqrstuvwxyz ") for _ in range(500))
        transcriber = FakeTranscriber([long_text, "next"])
        config = DictationConfig(context_chars=10, punctuation_seed=False)
        st = StreamingTranscriber(transcriber, config=config)
        try:
            st.start()
            st.submit(_segment(0))
            st.submit(_segment(1))
            st.finish()
        finally:
            st.close()
        prompt1, _, _ = transcriber.calls[1]
        self.assertEqual(prompt1, long_text.strip()[-10:])

    def test_prompt_trimmed_to_max_prompt_chars_from_the_left(self) -> None:
        transcriber = FakeTranscriber(["seed", "next"])
        config = DictationConfig(context_chars=100)
        st = StreamingTranscriber(
            transcriber,
            config=config,
            prompt_terms=lambda: ["x" * 50],
            max_prompt_chars=20,
        )
        try:
            st.start()
            st.submit(_segment(0))
            st.submit(_segment(1))
            st.finish()
        finally:
            st.close()
        prompt1, _, _ = transcriber.calls[1]
        self.assertEqual(len(prompt1), 20)
        self.assertTrue(prompt1.endswith("seed"))


class StreamingTranscriberPunctuationSeedTest(unittest.TestCase):
    """Whisper copies its prompt's style; a punctuated seed in the spoken language keeps commas
    and full stops in the output. Never used before the language is known (an English seed in
    front of Hindi speech risks romanised Hindi)."""

    def _first_prompts(self, transcriber, config, utterances=1):
        st = StreamingTranscriber(transcriber, config=config)
        prompts = []
        try:
            for _ in range(utterances):
                before = len(transcriber.calls)
                st.start()
                st.submit(_segment(0))
                st.finish()
                prompts.append(transcriber.calls[before][0])
        finally:
            st.close()
        return prompts

    def test_fixed_language_gets_its_own_seed(self) -> None:
        (prompt,) = self._first_prompts(FakeTranscriber(["नमस्ते"], language="hi"), DictationConfig(language="hi"))
        self.assertTrue(prompt.startswith("नमस्ते, यह एक छोटा नोट है।"))

    def test_auto_mode_first_utterance_has_no_seed(self) -> None:
        (prompt,) = self._first_prompts(FakeTranscriber(["hello"], language="en"), DictationConfig())
        self.assertIsNone(prompt)

    def test_auto_mode_reuses_last_utterances_language_for_the_seed(self) -> None:
        prompts = self._first_prompts(
            FakeTranscriber(["hello there", "second one"], language="en"), DictationConfig(), utterances=2
        )
        self.assertIsNone(prompts[0])
        self.assertTrue(prompts[1].startswith("Hello, this is a short note."))

    def test_later_segments_in_the_same_utterance_get_the_seed(self) -> None:
        transcriber = FakeTranscriber(["hello world", "next"], language="en")
        st = StreamingTranscriber(transcriber, config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            st.submit(_segment(1))
            st.finish()
        finally:
            st.close()
        prompt1 = transcriber.calls[1][0]
        self.assertTrue(prompt1.startswith("Hello, this is a short note."))
        self.assertTrue(prompt1.endswith("hello world"))

    def test_seed_can_be_turned_off(self) -> None:
        (prompt,) = self._first_prompts(
            FakeTranscriber(["hello"], language="en"), DictationConfig(language="en", punctuation_seed=False)
        )
        self.assertIsNone(prompt)

    def test_a_segment_that_only_echoes_the_seed_is_dropped(self) -> None:
        transcriber = FakeTranscriber(["Hello, this is a short note. Is everything clear? Yes, thanks."])
        st = StreamingTranscriber(transcriber, config=DictationConfig(language="en"))
        try:
            st.start()
            st.submit(_segment(0))
            result = st.finish()
        finally:
            st.close()
        self.assertEqual(result.dropped, [(0, "prompt_echo")])
        self.assertEqual(result.text, "")

    def test_ordinary_short_reply_that_overlaps_the_seed_is_kept(self) -> None:
        transcriber = FakeTranscriber(["Yes, thanks."])
        st = StreamingTranscriber(transcriber, config=DictationConfig(language="en"))
        try:
            st.start()
            st.submit(_segment(0))
            result = st.finish()
        finally:
            st.close()
        self.assertEqual(result.dropped, [])
        self.assertEqual(result.text, "Yes, thanks.")


class StreamingTranscriberRomanModeTest(unittest.TestCase):
    """language="roman": Hindi/Gujarati typed in English letters. Whisper is told "en" (so it
    stays in Latin letters) and the prompt carries a romanised Hindi/Gujarati seed."""

    def test_whisper_decodes_as_english_with_the_romanised_seed(self) -> None:
        transcriber = FakeTranscriber(["kem cho gujarat"], language="en")
        st = StreamingTranscriber(transcriber, config=DictationConfig(language="roman"))
        try:
            st.start()
            st.submit(_segment(0))
            result = st.finish()
        finally:
            st.close()
        prompt, language, _ = transcriber.calls[0]
        self.assertEqual(language, "en")
        self.assertTrue(prompt.startswith("kem cho, majama?"))
        self.assertEqual(result.language, "roman")
        self.assertEqual(result.text, "kem cho gujarat")

    def test_config_accepts_roman(self) -> None:
        self.assertEqual(DictationConfig(language="roman").language, "roman")


class StreamingTranscriberRepetitionTest(unittest.TestCase):
    def _run(self, text: str):
        st = StreamingTranscriber(FakeTranscriber([text]), config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0, seconds=4.0))
            return st.finish()
        finally:
            st.close()

    def test_repeated_phrase_hallucination_is_dropped(self) -> None:
        result = self._run("I am the one who is " + "the one who is " * 30)
        self.assertEqual(result.dropped, [(0, "repetitive")])

    def test_ordinary_long_sentence_is_kept(self) -> None:
        text = "Please send the quarterly report to Priya before the meeting on Friday, and copy the finance team."
        result = self._run(text)
        self.assertEqual(result.dropped, [])
        self.assertEqual(result.text, text)


class StreamingTranscriberLanguageTest(unittest.TestCase):
    def test_argument_overrides_config_and_detection(self) -> None:
        transcriber = FakeTranscriber(["hi"], language="gu")
        config = DictationConfig(language="hi")
        st = StreamingTranscriber(transcriber, config=config)
        try:
            st.start(language="en")
            st.submit(_segment(0))
            result = st.finish()
        finally:
            st.close()
        _, lang0, _ = transcriber.calls[0]
        self.assertEqual(lang0, "en")
        self.assertEqual(result.language, "en")

    def test_config_language_used_when_no_argument(self) -> None:
        transcriber = FakeTranscriber(["hi"], language="gu")
        config = DictationConfig(language="hi")
        st = StreamingTranscriber(transcriber, config=config)
        try:
            st.start()
            st.submit(_segment(0))
            result = st.finish()
        finally:
            st.close()
        _, lang0, _ = transcriber.calls[0]
        self.assertEqual(lang0, "hi")
        self.assertEqual(result.language, "hi")

    def test_language_locked_after_first_segment_and_reused(self) -> None:
        transcriber = FakeTranscriber(["bonjour", "second"], language="gu")
        st = StreamingTranscriber(transcriber, config=DictationConfig())
        try:
            st.start()  # no fixed language -> auto-detect, then lock
            st.submit(_segment(0))
            st.submit(_segment(1))
            result = st.finish()
        finally:
            st.close()
        _, lang0, _ = transcriber.calls[0]
        _, lang1, _ = transcriber.calls[1]
        self.assertIsNone(lang0)  # first call: still auto-detecting
        self.assertEqual(lang1, "gu")  # locked from segment 0's detected language
        self.assertEqual(result.language, "gu")

    def test_urdu_normalized_to_hindi(self) -> None:
        transcriber = FakeTranscriber(["namaste", "second"], language="ur")
        st = StreamingTranscriber(transcriber, config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            st.submit(_segment(1))
            st.finish()
        finally:
            st.close()
        _, lang1, _ = transcriber.calls[1]
        self.assertEqual(lang1, "hi")

    def test_unknown_language_falls_back_to_script(self) -> None:
        transcriber = FakeTranscriber(["नमस्ते दुनिया"], language="xx")
        st = StreamingTranscriber(transcriber, config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            result = st.finish()
        finally:
            st.close()
        # "xx" is not a language Vaani supports -> locked from the text's own script.
        self.assertEqual(result.language, "hi")


class StreamingTranscriberFilterTest(unittest.TestCase):
    def _run_one(self, text: str, *, language="en", speech_prob=0.9, seconds=1.0, no_speech_prob=None, avg_logprob=None):
        def script(audio, prompt, lang):
            return text

        transcriber = FakeTranscriber(script, language=language)
        if no_speech_prob is not None or avg_logprob is not None:
            # wrap transcriber to attach probabilities
            orig = transcriber.transcribe

            def transcribe(audio, *, prompt=None, language=None):
                t = orig(audio, prompt=prompt, language=language)
                import dataclasses as dc

                return dc.replace(t, avg_logprob=avg_logprob, no_speech_prob=no_speech_prob)

            transcriber.transcribe = transcribe  # type: ignore[assignment]
        st = StreamingTranscriber(transcriber, config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0, seconds=seconds, speech_prob=speech_prob))
            return st.finish()
        finally:
            st.close()

    def test_too_short_segment_dropped(self) -> None:
        result = self._run_one("hello", seconds=0.1)
        self.assertEqual(result.dropped, [(0, "too_short")])
        self.assertEqual(result.transcripts, [])

    def test_no_speech_filter_drops(self) -> None:
        result = self._run_one("hello", avg_logprob=-2.0, no_speech_prob=0.9)
        self.assertEqual(result.dropped, [(0, "no_speech")])

    def test_no_speech_filter_requires_both_signals(self) -> None:
        # only no_speech_prob high, avg_logprob fine -> not dropped by this rule
        result = self._run_one("hello", avg_logprob=-0.1, no_speech_prob=0.9)
        self.assertEqual(result.dropped, [])
        self.assertEqual(result.text, "hello")

    def test_empty_text_dropped(self) -> None:
        result = self._run_one("   ...  ")
        self.assertEqual(result.dropped, [(0, "empty")])

    def test_phantom_dropped_when_short_or_unconfident(self) -> None:
        result = self._run_one("Thank you.", speech_prob=0.5, seconds=1.0)
        self.assertEqual(result.dropped, [(0, "phantom")])

    def test_phantom_not_dropped_when_long_and_confident(self) -> None:
        result = self._run_one("Thank you.", speech_prob=0.95, seconds=2.0)
        self.assertEqual(result.dropped, [])
        self.assertEqual(result.text, "Thank you.")

    def test_repeat_dropped(self) -> None:
        transcriber = FakeTranscriber(["same text", "same text"])
        st = StreamingTranscriber(transcriber, config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            st.submit(_segment(1))
            result = st.finish()
        finally:
            st.close()
        self.assertEqual(result.dropped, [(1, "repeat")])
        self.assertEqual(result.text, "same text")

    def test_loop_collapsed_keeps_useful_part(self) -> None:
        result = self._run_one("okay okay okay okay okay okay please stop")
        self.assertEqual(result.dropped, [])
        self.assertEqual(result.text, "okay please stop")

    def test_loop_dropped_when_nothing_else_remains(self) -> None:
        # The whole segment is one stuck-word run with nothing else around it: after
        # collapsing to a single word, "nothing else remains" -- drop it as noise.
        result = self._run_one("okay okay okay okay okay okay")
        self.assertEqual(result.dropped, [(0, "loop")])
        self.assertEqual(result.transcripts, [])


class StreamingTranscriberErrorTest(unittest.TestCase):
    def test_transcriber_exception_recorded_and_worker_keeps_going(self) -> None:
        def script(audio, prompt, language):
            if script.calls == 0:
                script.calls += 1
                raise RuntimeError("boom")
            return "recovered"

        script.calls = 0
        transcriber = FakeTranscriber(script)
        st = StreamingTranscriber(transcriber, config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            st.submit(_segment(1))
            result = st.finish()
        finally:
            st.close()
        self.assertEqual(len(result.dropped), 1)
        seg_id, reason = result.dropped[0]
        self.assertEqual(seg_id, 0)
        self.assertTrue(reason.startswith("error: RuntimeError"))
        self.assertEqual(result.text, "recovered")


class StreamingTranscriberPartialTest(unittest.TestCase):
    def test_on_partial_called_once_per_accepted_in_order(self) -> None:
        seen: list[Transcript] = []
        lock = threading.Lock()

        def on_partial(t: Transcript) -> None:
            with lock:
                seen.append(t)

        transcriber = FakeTranscriber(["first", "   ", "second"])
        st = StreamingTranscriber(transcriber, config=DictationConfig(), on_partial=on_partial)
        try:
            st.start()
            st.submit(_segment(0))
            st.submit(_segment(1))
            st.submit(_segment(2))
            st.finish()
        finally:
            st.close()
        self.assertEqual([t.text for t in seen], ["first", "second"])
        self.assertEqual([t.segment_id for t in seen], [0, 2])


class StreamingTranscriberTimeoutTest(unittest.TestCase):
    def test_finish_timeout_records_unfinished_as_timeout(self) -> None:
        script = _delayed_script(["slow"], [0.3])
        st = StreamingTranscriber(FakeTranscriber(script), config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            result = st.finish(timeout_s=0.05)
        finally:
            st.close()
        self.assertEqual(result.dropped, [(0, "timeout")])
        self.assertEqual(result.transcripts, [])


class StreamingTranscriberTimingTest(unittest.TestCase):
    def test_stt_wait_ms_reflects_only_remaining_work(self) -> None:
        # Segment 0 (0.15s) finishes entirely before finish() is called; segment 1
        # (0.05s) is submitted right before finish(), so finish() only has to wait for
        # segment 1's work, not the combined total of both segments.
        script = _delayed_script(["a", "b"], [0.15, 0.05])
        transcriber = FakeTranscriber(script)
        st = StreamingTranscriber(transcriber, config=DictationConfig())
        try:
            st.start()
            st.submit(_segment(0))
            time.sleep(0.25)  # comfortably longer than segment 0's 0.15s delay
            st.submit(_segment(1))
            result = st.finish(timeout_s=5.0)
        finally:
            st.close()
        self.assertLess(result.stt_wait_ms, result.total_stt_ms)
        self.assertLess(result.stt_wait_ms, 140.0)  # well under segment 0's own delay
        self.assertGreaterEqual(result.total_stt_ms, 190.0)  # >= ~200ms combined work


if __name__ == "__main__":
    unittest.main()
