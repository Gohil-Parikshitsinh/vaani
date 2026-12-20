"""Tests for vaani.dictation.postprocess.PostProcessor, against FakeLLM (no network, no
real model). Covers the happy path, every guardrail, the profile/config short-circuits,
dictionary integration, and the prompt's shape."""
from __future__ import annotations

import json
import unittest

from vaani.dictation.config import DictationConfig
from vaani.dictation.dictionary import Dictionary
from vaani.dictation.interfaces import LLMError, LLMTimeout
from vaani.dictation.postprocess import CleanupOutcome, PostProcessor, probe_llm_latency
from vaani.dictation.types import CleanupPath
from tests.fakes import FakeClock, FakeLLM


def _good(text: str) -> str:
    return json.dumps({"text": text})


def _config(**overrides) -> DictationConfig:
    """DictationConfig with `llm_min_words` defaulted to 0 (never skip the LLM for being
    short) unless a test explicitly overrides it -- keeps every test written before 7A's
    `llm_min_words` default (8) exercising the LLM path it was written to test, regardless
    of how many words its short sample utterances happen to contain. `LLMMinWordsTests`
    below is where that default (and non-zero overrides) are actually exercised."""
    overrides.setdefault("llm_min_words", 0)
    return DictationConfig(**overrides)


class HappyPathTests(unittest.TestCase):
    def test_good_output_takes_the_llm_path(self) -> None:
        llm = FakeLLM([_good("Hello there, how are you?")])
        pp = PostProcessor(llm, config=_config())
        out = pp.process("um hello there how are you", profile="neutral")
        self.assertEqual(out.path, CleanupPath.LLM)
        self.assertEqual(out.text, "Hello there, how are you?")
        self.assertIsNone(out.fallback_reason)
        self.assertEqual(out.rules_text, "Hello there how are you.")

    def test_llm_ms_recorded_on_llm_path(self) -> None:
        llm = FakeLLM([_good("Hello there.")])
        clock = FakeClock(step=0.0123)
        pp = PostProcessor(llm, config=_config(), clock=clock)
        out = pp.process("hello there", profile="neutral")
        self.assertIsNotNone(out.llm_ms)
        self.assertAlmostEqual(out.llm_ms, 12.3, places=3)

    def test_corrected_number_passes_because_compared_to_rules_text(self) -> None:
        # The rule cleaner already resolves "5, no, 6" to "6", so the LLM's output
        # mentioning only "6" must not be flagged as having lost the number "5".
        llm = FakeLLM([_good("Meet at 6 pm.")])
        pp = PostProcessor(llm, config=_config())
        out = pp.process("meet at 5, no, 6 pm", profile="neutral")
        self.assertEqual(out.path, CleanupPath.LLM)
        self.assertEqual(out.text, "Meet at 6 pm.")


class GuardrailTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = _config()

    def _rules_text_for(self, raw: str) -> str:
        return PostProcessor(None, config=self.config).process(raw).text

    def test_timeout_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("irrelevant")], delay_s=10.0)
        pp = PostProcessor(llm, config=_config(llm_timeout_s=0.5))
        out = pp.process("hello there", profile="neutral")
        self.assertEqual(out.path, CleanupPath.RULES)
        self.assertEqual(out.fallback_reason, "timeout")
        self.assertEqual(out.text, self._rules_text_for("hello there"))

    def test_llm_error_falls_back_to_rules(self) -> None:
        llm = FakeLLM([LLMError("ollama unreachable: boom")])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("hello there", profile="neutral")
        self.assertEqual(out.path, CleanupPath.RULES)
        self.assertEqual(out.fallback_reason, "llm_error")

    def test_bad_json_falls_back_to_rules(self) -> None:
        llm = FakeLLM(["not json at all"])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("hello there", profile="neutral")
        self.assertEqual(out.path, CleanupPath.RULES)
        self.assertEqual(out.fallback_reason, "bad_json")

    def test_json_without_text_key_is_bad_json(self) -> None:
        llm = FakeLLM([json.dumps({"other": "value"})])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("hello there", profile="neutral")
        self.assertEqual(out.fallback_reason, "bad_json")

    def test_json_with_non_string_text_is_bad_json(self) -> None:
        llm = FakeLLM([json.dumps({"text": 123})])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("hello there", profile="neutral")
        self.assertEqual(out.fallback_reason, "bad_json")

    def test_empty_output_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("   ")])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("hello there", profile="neutral")
        self.assertEqual(out.fallback_reason, "empty")

    def test_chatter_prefix_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("Sure, here is the cleaned up text: hello there.")])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("hello there", profile="neutral")
        self.assertEqual(out.fallback_reason, "chatter")

    def test_leaked_system_prompt_wording_is_chatter(self) -> None:
        llm = FakeLLM([_good("I am a dictation clean-up engine and I cleaned your text.")])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("hello there", profile="neutral")
        self.assertEqual(out.fallback_reason, "chatter")

    def test_length_ratio_too_short_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("Hi.")])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("this is a much longer sentence than the reply we will get back", profile="neutral")
        self.assertEqual(out.fallback_reason, "length_ratio")

    def test_length_ratio_too_long_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("Hi there. " * 20)])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("hi", profile="neutral")
        self.assertEqual(out.fallback_reason, "length_ratio")

    def test_lost_number_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("Call me later.")])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("call me at 9876543210", profile="neutral")
        self.assertEqual(out.fallback_reason, "lost_entity:9876543210")

    def test_lost_url_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("Go check the website.")])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("go check https://example.com/path", profile="neutral")
        self.assertEqual(out.fallback_reason, "lost_entity:https://example.com/path")

    def test_lost_email_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("Email the person about this soon.")])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("email me at jane.doe@example.com soon", profile="neutral")
        self.assertEqual(out.fallback_reason, "lost_entity:jane.doe@example.com")

    def test_lost_glossary_term_falls_back_to_rules(self) -> None:
        dictionary = Dictionary()
        self.addCleanup(dictionary.close)
        dictionary.add("Parikshitsinh", source="manual")
        llm = FakeLLM([_good("Send it to him today.")])
        pp = PostProcessor(llm, config=self.config, dictionary=dictionary)
        out = pp.process("send it to Parikshitsinh today", profile="neutral")
        self.assertEqual(out.fallback_reason, "lost_entity:Parikshitsinh")

    def test_script_change_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("Hello, how are you")])
        pp = PostProcessor(llm, config=self.config)
        out = pp.process("नमस्ते आप कैसे हैं", profile="neutral")
        self.assertEqual(out.fallback_reason, "script_change")


class ProfileAndConfigShortCircuitTests(unittest.TestCase):
    def test_verbatim_profile_never_calls_the_llm(self) -> None:
        llm = FakeLLM([_good("should never be used")])
        pp = PostProcessor(llm, config=_config())
        out = pp.process("  um   leave    THIS   exactly  ", profile="verbatim")
        self.assertEqual(out.path, CleanupPath.VERBATIM)
        self.assertEqual(llm.calls, [])
        self.assertEqual(out.text, "um leave THIS exactly")

    def test_llm_none_gives_rules_path(self) -> None:
        pp = PostProcessor(None, config=_config())
        out = pp.process("um hello there", profile="neutral")
        self.assertEqual(out.path, CleanupPath.RULES)
        self.assertIsNone(out.fallback_reason)
        self.assertIsNone(out.llm_ms)

    def test_llm_enabled_false_gives_rules_path(self) -> None:
        llm = FakeLLM([_good("should never be used")])
        pp = PostProcessor(llm, config=_config(llm_enabled=False))
        out = pp.process("um hello there", profile="neutral")
        self.assertEqual(out.path, CleanupPath.RULES)
        self.assertEqual(llm.calls, [])

    def test_empty_input_gives_none_path(self) -> None:
        llm = FakeLLM([_good("should never be used")])
        pp = PostProcessor(llm, config=_config())
        out = pp.process("   ", profile="neutral")
        self.assertEqual(out.path, CleanupPath.NONE)
        self.assertEqual(out.text, "")
        self.assertEqual(out.rules_text, "")
        self.assertEqual(llm.calls, [])
        self.assertEqual(out.replacements, [])


class DictionaryIntegrationTests(unittest.TestCase):
    def test_replacements_applied_on_llm_path(self) -> None:
        dictionary = Dictionary()
        self.addCleanup(dictionary.close)
        dictionary.add("Parikshitsinh", source="manual")
        llm = FakeLLM([_good("Call Parikshitsingh now.")])
        pp = PostProcessor(llm, config=_config(), dictionary=dictionary)
        out = pp.process("call Parikshitsingh now", profile="neutral")
        self.assertEqual(out.path, CleanupPath.LLM)
        self.assertIn("Parikshitsinh", out.text)
        self.assertEqual(out.replacements, [("Parikshitsingh", "Parikshitsinh")])

    def test_replacements_applied_on_rules_path(self) -> None:
        dictionary = Dictionary()
        self.addCleanup(dictionary.close)
        dictionary.add("Parikshitsinh", source="manual")
        pp = PostProcessor(None, config=_config(), dictionary=dictionary)
        out = pp.process("call Parikshitsingh now", profile="neutral")
        self.assertEqual(out.path, CleanupPath.RULES)
        self.assertIn("Parikshitsinh", out.text)
        self.assertEqual(out.replacements, [("Parikshitsingh", "Parikshitsinh")])

    def test_no_dictionary_learn_or_record_use_called(self) -> None:
        # 1F must never call learn()/record_use() -- 1G decides when an utterance is final.
        class _WatchedDictionary(Dictionary):
            def __init__(self) -> None:
                super().__init__()
                self.learn_calls = 0
                self.record_use_calls = 0

            def learn(self, *a, **kw):
                self.learn_calls += 1
                return super().learn(*a, **kw)

            def record_use(self, *a, **kw):
                self.record_use_calls += 1
                return super().record_use(*a, **kw)

        dictionary = _WatchedDictionary()
        self.addCleanup(dictionary.close)
        pp = PostProcessor(None, config=_config(), dictionary=dictionary)
        pp.process("call someone now", profile="neutral")
        self.assertEqual(dictionary.learn_calls, 0)
        self.assertEqual(dictionary.record_use_calls, 0)


class PromptShapeTests(unittest.TestCase):
    def test_system_prompt_contains_required_rules_and_profile_instructions(self) -> None:
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=_config())
        pp.process("hello there", profile="formal")
        system_message = llm.calls[0][0]
        self.assertEqual(system_message["role"], "system")
        content = system_message["content"].lower()
        self.assertIn("never answer", content)
        self.assertIn("language and script", content)
        from vaani.dictation.profiles import PROFILES

        self.assertIn(PROFILES["formal"].instructions.lower(), content)

    def test_system_prompt_lists_glossary_terms_present_in_text(self) -> None:
        dictionary = Dictionary()
        self.addCleanup(dictionary.close)
        dictionary.add("Parikshitsinh", source="manual")
        llm = FakeLLM([_good("Call Parikshitsinh now.")])
        pp = PostProcessor(llm, config=_config(), dictionary=dictionary)
        pp.process("call Parikshitsinh now", profile="neutral")
        system_message = llm.calls[0][0]
        self.assertIn("Parikshitsinh", system_message["content"])

    def test_system_prompt_omits_absent_glossary_terms(self) -> None:
        dictionary = Dictionary()
        self.addCleanup(dictionary.close)
        dictionary.add("Parikshitsinh", source="manual")
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=_config(), dictionary=dictionary)
        pp.process("hello there", profile="neutral")
        system_message = llm.calls[0][0]
        self.assertNotIn("Parikshitsinh", system_message["content"])

    def test_five_few_shot_pairs_present(self) -> None:
        # llm_fewshot=5 (the max) explicitly -- the default is 2 (see LLMFewShotTests).
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=_config(llm_fewshot=5))
        pp.process("hello there", profile="neutral")
        messages = llm.calls[0]
        # system + 5 * (user, assistant) + final user = 12
        self.assertEqual(len(messages), 12)
        roles = [m["role"] for m in messages]
        self.assertEqual(roles, ["system"] + ["user", "assistant"] * 5 + ["user"])
        for assistant_message in messages[2:-1:2]:
            parsed = json.loads(assistant_message["content"])
            self.assertIn("text", parsed)

    def test_final_user_message_is_the_raw_text(self) -> None:
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=_config())
        pp.process("hello there", profile="neutral")
        self.assertEqual(llm.calls[0][-1], {"role": "user", "content": "hello there"})


class LLMMinWordsTests(unittest.TestCase):
    """7A: utterances under `llm_min_words` skip the LLM entirely -- a free latency win,
    since short utterances rarely need a tone rewrite."""

    def test_under_threshold_never_calls_the_llm(self) -> None:
        llm = FakeLLM([_good("should never be used")])
        # rules_text for "hello there" is "Hello there." -- 2 words, under the threshold.
        pp = PostProcessor(llm, config=_config(llm_min_words=3))
        out = pp.process("hello there", profile="neutral")
        self.assertEqual(out.path, CleanupPath.RULES)
        self.assertEqual(out.fallback_reason, "too_short")
        self.assertEqual(llm.calls, [])

    def test_at_threshold_calls_the_llm(self) -> None:
        llm = FakeLLM([_good("Hello there, how are you doing?")])
        # rules_text "Hello there how are you doing." is exactly 6 words.
        pp = PostProcessor(llm, config=_config(llm_min_words=6))
        out = pp.process("hello there how are you doing", profile="neutral")
        self.assertEqual(out.path, CleanupPath.LLM)
        self.assertEqual(len(llm.calls), 1)

    def test_over_threshold_calls_the_llm(self) -> None:
        llm = FakeLLM([_good("Hello there, how are you doing today?")])
        pp = PostProcessor(llm, config=_config(llm_min_words=3))
        out = pp.process("hello there how are you doing today", profile="neutral")
        self.assertEqual(out.path, CleanupPath.LLM)
        self.assertEqual(len(llm.calls), 1)

    def test_default_min_words_is_eight(self) -> None:
        llm = FakeLLM([_good("should never be used")])
        pp = PostProcessor(llm, config=DictationConfig())  # the real default, not _config()
        out = pp.process("hello there how are you", profile="neutral")  # 5 words < 8
        self.assertEqual(out.fallback_reason, "too_short")
        self.assertEqual(llm.calls, [])

    def test_zero_min_words_never_skips(self) -> None:
        llm = FakeLLM([_good("Hi.")])
        pp = PostProcessor(llm, config=_config(llm_min_words=0))
        out = pp.process("hi", profile="neutral")
        self.assertEqual(out.path, CleanupPath.LLM)


class LLMFewShotTests(unittest.TestCase):
    """7A: `llm_fewshot` controls how many of the 5 example pairs go into the prompt --
    0 for none, up to 5 (the max available) for all of them."""

    def _fewshot_pair_count(self, messages: list[dict[str, str]]) -> int:
        # system + 2*N few-shot + final user => N = (len - 2) // 2
        return (len(messages) - 2) // 2

    def test_zero_fewshot_has_no_examples(self) -> None:
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=_config(llm_fewshot=0))
        pp.process("hello there", profile="neutral")
        messages = llm.calls[0]
        self.assertEqual(self._fewshot_pair_count(messages), 0)
        self.assertEqual([m["role"] for m in messages], ["system", "user"])

    def test_default_fewshot_is_two(self) -> None:
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=_config())  # llm_fewshot left at its default (2)
        pp.process("hello there", profile="neutral")
        self.assertEqual(self._fewshot_pair_count(llm.calls[0]), 2)

    def test_max_fewshot_has_all_five_examples(self) -> None:
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=_config(llm_fewshot=5))
        pp.process("hello there", profile="neutral")
        self.assertEqual(self._fewshot_pair_count(llm.calls[0]), 5)

    def test_fewshot_out_of_range_is_rejected_by_config_validate(self) -> None:
        with self.assertRaises(ValueError):
            DictationConfig(llm_fewshot=6)
        with self.assertRaises(ValueError):
            DictationConfig(llm_fewshot=-1)

    def test_min_words_negative_is_rejected_by_config_validate(self) -> None:
        with self.assertRaises(ValueError):
            DictationConfig(llm_min_words=-1)


class ProbeLlmLatencyTests(unittest.TestCase):
    """7A: `probe_llm_latency`, used by `build_session`'s startup speed probe (see
    vaani/dictation/pipeline.py) to time one synthetic clean-up at startup."""

    def test_returns_elapsed_ms_from_the_given_clock(self) -> None:
        llm = FakeLLM([_good("irrelevant")])
        clock = FakeClock(step=0.25)
        ms = probe_llm_latency(llm, _config(), clock=clock)
        self.assertAlmostEqual(ms, 250.0, places=3)

    def test_uses_configured_fewshot_count(self) -> None:
        llm = FakeLLM([_good("irrelevant")])
        probe_llm_latency(llm, _config(llm_fewshot=0), clock=FakeClock())
        messages = llm.calls[0]
        self.assertEqual([m["role"] for m in messages], ["system", "user"])

    def test_does_not_use_the_dictation_timeout_as_the_network_timeout(self) -> None:
        # A probe bound by config.llm_timeout_s could never report "N ms slower than
        # budget" -- it would just raise LLMTimeout right at that budget. delay_s below
        # (3.0s) is well past llm_timeout_s (0.1s) but still comfortably under the probe's
        # own generous ceiling, so this must return normally, not raise.
        llm = FakeLLM([_good("irrelevant")], delay_s=3.0)
        ms = probe_llm_latency(llm, _config(llm_timeout_s=0.1), clock=FakeClock(step=0.001))
        self.assertGreaterEqual(ms, 0.0)

    def test_propagates_llm_timeout(self) -> None:
        llm = FakeLLM([_good("irrelevant")], delay_s=999.0)
        with self.assertRaises(LLMTimeout):
            probe_llm_latency(llm, _config(), clock=FakeClock())

    def test_propagates_llm_error(self) -> None:
        llm = FakeLLM([LLMError("ollama unreachable: boom")])
        with self.assertRaises(LLMError):
            probe_llm_latency(llm, _config(), clock=FakeClock())


if __name__ == "__main__":
    unittest.main()
