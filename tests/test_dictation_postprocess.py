"""Tests for vaani.dictation.postprocess.PostProcessor, against FakeLLM (no network, no
real model). Covers the happy path, every guardrail, the profile/config short-circuits,
dictionary integration, and the prompt's shape."""
from __future__ import annotations

import json
import unittest

from vaani.dictation.config import DictationConfig
from vaani.dictation.dictionary import Dictionary
from vaani.dictation.interfaces import LLMError, LLMTimeout
from vaani.dictation.postprocess import CleanupOutcome, PostProcessor
from vaani.dictation.types import CleanupPath
from tests.fakes import FakeClock, FakeLLM


def _good(text: str) -> str:
    return json.dumps({"text": text})


class HappyPathTests(unittest.TestCase):
    def test_good_output_takes_the_llm_path(self) -> None:
        llm = FakeLLM([_good("Hello there, how are you?")])
        pp = PostProcessor(llm, config=DictationConfig())
        out = pp.process("um hello there how are you", profile="neutral")
        self.assertEqual(out.path, CleanupPath.LLM)
        self.assertEqual(out.text, "Hello there, how are you?")
        self.assertIsNone(out.fallback_reason)
        self.assertEqual(out.rules_text, "Hello there how are you.")

    def test_llm_ms_recorded_on_llm_path(self) -> None:
        llm = FakeLLM([_good("Hello there.")])
        clock = FakeClock(step=0.0123)
        pp = PostProcessor(llm, config=DictationConfig(), clock=clock)
        out = pp.process("hello there", profile="neutral")
        self.assertIsNotNone(out.llm_ms)
        self.assertAlmostEqual(out.llm_ms, 12.3, places=3)

    def test_corrected_number_passes_because_compared_to_rules_text(self) -> None:
        # The rule cleaner already resolves "5, no, 6" to "6", so the LLM's output
        # mentioning only "6" must not be flagged as having lost the number "5".
        llm = FakeLLM([_good("Meet at 6 pm.")])
        pp = PostProcessor(llm, config=DictationConfig())
        out = pp.process("meet at 5, no, 6 pm", profile="neutral")
        self.assertEqual(out.path, CleanupPath.LLM)
        self.assertEqual(out.text, "Meet at 6 pm.")


class GuardrailTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = DictationConfig()

    def _rules_text_for(self, raw: str) -> str:
        return PostProcessor(None, config=self.config).process(raw).text

    def test_timeout_falls_back_to_rules(self) -> None:
        llm = FakeLLM([_good("irrelevant")], delay_s=10.0)
        pp = PostProcessor(llm, config=DictationConfig(llm_timeout_s=0.5))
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
        pp = PostProcessor(llm, config=DictationConfig())
        out = pp.process("  um   leave    THIS   exactly  ", profile="verbatim")
        self.assertEqual(out.path, CleanupPath.VERBATIM)
        self.assertEqual(llm.calls, [])
        self.assertEqual(out.text, "um leave THIS exactly")

    def test_llm_none_gives_rules_path(self) -> None:
        pp = PostProcessor(None, config=DictationConfig())
        out = pp.process("um hello there", profile="neutral")
        self.assertEqual(out.path, CleanupPath.RULES)
        self.assertIsNone(out.fallback_reason)
        self.assertIsNone(out.llm_ms)

    def test_llm_enabled_false_gives_rules_path(self) -> None:
        llm = FakeLLM([_good("should never be used")])
        pp = PostProcessor(llm, config=DictationConfig(llm_enabled=False))
        out = pp.process("um hello there", profile="neutral")
        self.assertEqual(out.path, CleanupPath.RULES)
        self.assertEqual(llm.calls, [])

    def test_empty_input_gives_none_path(self) -> None:
        llm = FakeLLM([_good("should never be used")])
        pp = PostProcessor(llm, config=DictationConfig())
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
        pp = PostProcessor(llm, config=DictationConfig(), dictionary=dictionary)
        out = pp.process("call Parikshitsingh now", profile="neutral")
        self.assertEqual(out.path, CleanupPath.LLM)
        self.assertIn("Parikshitsinh", out.text)
        self.assertEqual(out.replacements, [("Parikshitsingh", "Parikshitsinh")])

    def test_replacements_applied_on_rules_path(self) -> None:
        dictionary = Dictionary()
        self.addCleanup(dictionary.close)
        dictionary.add("Parikshitsinh", source="manual")
        pp = PostProcessor(None, config=DictationConfig(), dictionary=dictionary)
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
        pp = PostProcessor(None, config=DictationConfig(), dictionary=dictionary)
        pp.process("call someone now", profile="neutral")
        self.assertEqual(dictionary.learn_calls, 0)
        self.assertEqual(dictionary.record_use_calls, 0)


class PromptShapeTests(unittest.TestCase):
    def test_system_prompt_contains_required_rules_and_profile_instructions(self) -> None:
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=DictationConfig())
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
        pp = PostProcessor(llm, config=DictationConfig(), dictionary=dictionary)
        pp.process("call Parikshitsinh now", profile="neutral")
        system_message = llm.calls[0][0]
        self.assertIn("Parikshitsinh", system_message["content"])

    def test_system_prompt_omits_absent_glossary_terms(self) -> None:
        dictionary = Dictionary()
        self.addCleanup(dictionary.close)
        dictionary.add("Parikshitsinh", source="manual")
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=DictationConfig(), dictionary=dictionary)
        pp.process("hello there", profile="neutral")
        system_message = llm.calls[0][0]
        self.assertNotIn("Parikshitsinh", system_message["content"])

    def test_five_few_shot_pairs_present(self) -> None:
        llm = FakeLLM([_good("Hello there.")])
        pp = PostProcessor(llm, config=DictationConfig())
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
        pp = PostProcessor(llm, config=DictationConfig())
        pp.process("hello there", profile="neutral")
        self.assertEqual(llm.calls[0][-1], {"role": "user", "content": "hello there"})


if __name__ == "__main__":
    unittest.main()
