"""Tests for vaani.commands.transform.CommandTransformer, against FakeLLM (no network, no
real model). Covers the happy path for each CommandKind, every guardrail, and the "no LLM
available" case (commands have no rule-based fallback, unlike dictation)."""
from __future__ import annotations

import json
import unittest

from vaani.commands.interpret import Command, CommandKind
from vaani.commands.transform import CommandTransformer, TransformResult
from vaani.dictation.interfaces import LLMError, LLMTimeout
from tests.fakes import FakeClock, FakeLLM


def _good(text: str) -> str:
    return json.dumps({"text": text})


class HappyPathTests(unittest.TestCase):
    def test_rewrite_formal(self) -> None:
        llm = FakeLLM([_good("I would like to request your assistance.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.REWRITE, {"tone": "formal"}), "can you help me out")
        self.assertTrue(out.ok)
        self.assertEqual(out.text, "I would like to request your assistance.")
        self.assertIsNone(out.reason)

    def test_fix_grammar(self) -> None:
        llm = FakeLLM([_good("She doesn't like coffee.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.FIX_GRAMMAR, {}), "she don't like coffee")
        self.assertTrue(out.ok)
        self.assertEqual(out.text, "She doesn't like coffee.")

    def test_expand(self) -> None:
        llm = FakeLLM([_good("The meeting is scheduled for 3 pm tomorrow in the main conference room.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.EXPAND, {}), "meeting at 3 pm tomorrow")
        self.assertTrue(out.ok)

    def test_bullets(self) -> None:
        llm = FakeLLM([_good("- buy milk\n- call bob\n- finish report")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.BULLETS, {}), "buy milk, call bob, finish report")
        self.assertTrue(out.ok)
        self.assertIn("buy milk", out.text)

    def test_shorten(self) -> None:
        llm = FakeLLM([_good("Meet at 6 pm.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.SHORTEN, {}), "Let's meet up later today at around 6 pm or so.")
        self.assertTrue(out.ok)
        self.assertEqual(out.text, "Meet at 6 pm.")

    def test_summarize_with_length(self) -> None:
        llm = FakeLLM([_good("Short summary.")])
        ct = CommandTransformer(llm)
        out = ct.apply(
            Command(CommandKind.SUMMARIZE, {"n": 1, "unit": "lines"}),
            "This is a long paragraph with a lot of detail that needs summarizing.",
        )
        self.assertTrue(out.ok)

    def test_translate_to_hindi(self) -> None:
        llm = FakeLLM([_good("नमस्ते, आप कैसे हैं?")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.TRANSLATE, {"target": "hi"}), "Hello, how are you?")
        self.assertTrue(out.ok)
        self.assertEqual(out.text, "नमस्ते, आप कैसे हैं?")

    def test_translate_to_gujarati(self) -> None:
        llm = FakeLLM([_good("નમસ્તે, તમે કેમ છો?")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.TRANSLATE, {"target": "gu"}), "Hello, how are you?")
        self.assertTrue(out.ok)

    def test_translate_to_english(self) -> None:
        llm = FakeLLM([_good("Hello, how are you?")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.TRANSLATE, {"target": "en"}), "नमस्ते, आप कैसे हैं?")
        self.assertTrue(out.ok)

    def test_translate_to_romanized_hindi_accepts_latin_script(self) -> None:
        llm = FakeLLM([_good("aap kaise hain?")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.TRANSLATE, {"target": "hi-roman"}), "How are you?")
        self.assertTrue(out.ok)

    def test_custom_instruction_is_sent_to_llm(self) -> None:
        llm = FakeLLM([_good("Arrr, help me out ye scallywag!")])
        ct = CommandTransformer(llm)
        cmd = Command(CommandKind.CUSTOM, {"instruction": "write this like a pirate"})
        out = ct.apply(cmd, "help me out")
        self.assertTrue(out.ok)
        system_message = llm.calls[-1][0]["content"]
        self.assertIn("write this like a pirate", system_message)

    def test_ms_is_recorded(self) -> None:
        llm = FakeLLM([_good("Hi there.")])
        clock = FakeClock(step=0.0321)
        ct = CommandTransformer(llm, clock=clock)
        out = ct.apply(Command(CommandKind.FIX_GRAMMAR, {}), "hi their")
        self.assertAlmostEqual(out.ms, 32.1, places=3)


class NoLlmTests(unittest.TestCase):
    def test_no_llm_available(self) -> None:
        ct = CommandTransformer(None)
        out = ct.apply(Command(CommandKind.REWRITE, {"tone": "formal"}), "hello")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "LLM not running: start Ollama")
        self.assertEqual(out.text, "hello")
        self.assertEqual(out.ms, 0.0)


class SelectionTooLongTests(unittest.TestCase):
    def test_over_4000_chars_rejected_without_calling_llm(self) -> None:
        llm = FakeLLM([_good("short")])
        ct = CommandTransformer(llm)
        selection = "a" * 4001
        out = ct.apply(Command(CommandKind.SHORTEN, {}), selection)
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "selection too long")
        self.assertEqual(out.text, selection)
        self.assertEqual(llm.calls, [])

    def test_exactly_4000_chars_is_allowed(self) -> None:
        llm = FakeLLM([_good("short")])
        ct = CommandTransformer(llm)
        selection = "a" * 4000
        out = ct.apply(Command(CommandKind.SHORTEN, {}), selection)
        self.assertTrue(out.ok)


class GuardrailTests(unittest.TestCase):
    def test_timeout(self) -> None:
        llm = FakeLLM([_good("irrelevant")], delay_s=10.0)
        ct = CommandTransformer(llm, timeout_s=0.5)
        out = ct.apply(Command(CommandKind.FIX_GRAMMAR, {}), "hello their")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "timeout")
        self.assertEqual(out.text, "hello their")

    def test_llm_error(self) -> None:
        llm = FakeLLM([LLMError("boom")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.FIX_GRAMMAR, {}), "hello their")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "llm_error")

    def test_bad_json(self) -> None:
        llm = FakeLLM(["not json at all"])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.FIX_GRAMMAR, {}), "hello their")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "bad_json")

    def test_json_missing_text_key(self) -> None:
        llm = FakeLLM([json.dumps({"oops": "value"})])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.FIX_GRAMMAR, {}), "hello their")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "bad_json")

    def test_empty_output(self) -> None:
        llm = FakeLLM([_good("   ")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.FIX_GRAMMAR, {}), "hello their")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "empty")

    def test_chatter_rejected(self) -> None:
        llm = FakeLLM([_good("Sure, here you go: hello there.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.FIX_GRAMMAR, {}), "hello their")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "chatter")

    def test_shorten_not_actually_shorter_rejected(self) -> None:
        llm = FakeLLM([_good("This is in fact a much longer sentence than before, somehow.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.SHORTEN, {}), "Short text.")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "not shorter")
        self.assertEqual(out.text, "Short text.")

    def test_summarize_not_actually_shorter_rejected(self) -> None:
        llm = FakeLLM([_good("A much, much longer summary than the original short input text.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.SUMMARIZE, {}), "Short input text.")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "not shorter")

    def test_lost_number_rejected_for_rewrite(self) -> None:
        llm = FakeLLM([_good("Please call me sometime soon.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.REWRITE, {"tone": "formal"}), "Please call me at 555-1234.")
        self.assertFalse(out.ok)
        self.assertTrue(out.reason.startswith("lost_entity:"))
        self.assertEqual(out.text, "Please call me at 555-1234.")

    def test_lost_url_rejected_for_fix_grammar(self) -> None:
        llm = FakeLLM([_good("Please visit our website for more information.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.FIX_GRAMMAR, {}), "Please visit www.example.com for more information.")
        self.assertFalse(out.ok)
        self.assertTrue(out.reason.startswith("lost_entity:"))

    def test_lost_email_rejected_for_expand(self) -> None:
        llm = FakeLLM([_good("Please get in touch soon for details.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.EXPAND, {}), "Please e-mail me at bob@example.com for details.")
        self.assertFalse(out.ok)
        self.assertTrue(out.reason.startswith("lost_entity:"))

    def test_shorten_may_drop_numbers_without_penalty(self) -> None:
        # SHORTEN/SUMMARIZE are explicitly exempt from the entity-survival guardrail.
        llm = FakeLLM([_good("Call me soon.")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.SHORTEN, {}), "Please call me at 555-1234 sometime very soon, okay?")
        self.assertTrue(out.ok)
        self.assertEqual(out.text, "Call me soon.")

    def test_translate_wrong_script_rejected(self) -> None:
        # Asked for Hindi (Devanagari), got English back.
        llm = FakeLLM([_good("Hello, how are you?")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.TRANSLATE, {"target": "hi"}), "Hello, how are you?")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "translation script mismatch")

    def test_translate_to_gujarati_but_got_hindi_rejected(self) -> None:
        llm = FakeLLM([_good("नमस्ते, आप कैसे हैं?")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.TRANSLATE, {"target": "gu"}), "Hello, how are you?")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "translation script mismatch")

    def test_script_change_rejected_for_non_translate_kind(self) -> None:
        # A REWRITE must not silently switch language/script.
        llm = FakeLLM([_good("नमस्ते, आप कैसे हैं?")])
        ct = CommandTransformer(llm)
        out = ct.apply(Command(CommandKind.REWRITE, {"tone": "formal"}), "Hello, how are you?")
        self.assertFalse(out.ok)
        self.assertEqual(out.reason, "script_change")


class PromptShapeTests(unittest.TestCase):
    def test_system_prompt_mentions_json_shape_and_instruction(self) -> None:
        llm = FakeLLM([_good("Hi there.")])
        ct = CommandTransformer(llm)
        ct.apply(Command(CommandKind.REWRITE, {"tone": "casual"}), "hi")
        messages = llm.calls[-1]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn('"text"', messages[0]["content"])
        self.assertIn("casual", messages[0]["content"].lower())
        self.assertEqual(messages[1], {"role": "user", "content": "hi"})

    def test_translate_prompt_names_target_language(self) -> None:
        llm = FakeLLM([_good("नमस्ते")])
        ct = CommandTransformer(llm)
        ct.apply(Command(CommandKind.TRANSLATE, {"target": "hi"}), "hello")
        system_message = llm.calls[-1][0]["content"]
        self.assertIn("Hindi", system_message)
        self.assertIn("Devanagari", system_message)


if __name__ == "__main__":
    unittest.main()
