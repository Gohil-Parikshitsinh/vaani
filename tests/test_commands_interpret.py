"""Tests for vaani.commands.interpret.interpret: keyword classification of spoken voice
-edit instructions in English, Hindi (Devanagari + romanized) and Gujarati. At least 40
phrasings are covered across every CommandKind, per the Phase 3B spec."""
from __future__ import annotations

import unittest

from vaani.commands.interpret import Command, CommandKind, interpret


class RewriteToneTests(unittest.TestCase):
    def test_english_formal(self) -> None:
        self.assertEqual(interpret("make this more formal"), Command(CommandKind.REWRITE, {"tone": "formal"}))

    def test_english_professional(self) -> None:
        self.assertEqual(
            interpret("make it sound more professional"),
            Command(CommandKind.REWRITE, {"tone": "professional"}),
        )

    def test_english_casual(self) -> None:
        self.assertEqual(interpret("make this casual"), Command(CommandKind.REWRITE, {"tone": "casual"}))

    def test_english_friendly(self) -> None:
        self.assertEqual(
            interpret("can you make it sound friendlier"),
            Command(CommandKind.REWRITE, {"tone": "friendly"}),
        )

    def test_english_simpler(self) -> None:
        self.assertEqual(interpret("simplify this"), Command(CommandKind.REWRITE, {"tone": "simpler"}))

    def test_hindi_formal(self) -> None:
        self.assertEqual(interpret("इसे औपचारिक बनाओ"), Command(CommandKind.REWRITE, {"tone": "formal"}))

    def test_hindi_friendly(self) -> None:
        self.assertEqual(interpret("इसे दोस्ताना बनाओ"), Command(CommandKind.REWRITE, {"tone": "friendly"}))

    def test_hindi_simpler(self) -> None:
        self.assertEqual(interpret("इसे सरल बनाओ"), Command(CommandKind.REWRITE, {"tone": "simpler"}))

    def test_gujarati_formal(self) -> None:
        self.assertEqual(interpret("આને ઔપચારિક બનાવો"), Command(CommandKind.REWRITE, {"tone": "formal"}))

    def test_gujarati_professional(self) -> None:
        self.assertEqual(
            interpret("આને પ્રોફેશનલ બનાવો"), Command(CommandKind.REWRITE, {"tone": "professional"})
        )

    def test_gujarati_casual(self) -> None:
        self.assertEqual(interpret("આને કેઝ્યુઅલ બનાવો"), Command(CommandKind.REWRITE, {"tone": "casual"}))


class ShortenTests(unittest.TestCase):
    def test_english_shorten(self) -> None:
        self.assertEqual(interpret("shorten this"), Command(CommandKind.SHORTEN, {}))

    def test_english_make_shorter(self) -> None:
        self.assertEqual(interpret("make this shorter"), Command(CommandKind.SHORTEN, {}))

    def test_english_to_the_point(self) -> None:
        self.assertEqual(interpret("make it to the point"), Command(CommandKind.SHORTEN, {}))

    def test_hindi_shorten(self) -> None:
        self.assertEqual(interpret("इसे छोटा करो"), Command(CommandKind.SHORTEN, {}))

    def test_hindi_concise(self) -> None:
        self.assertEqual(interpret("इसे संक्षिप्त कर दो"), Command(CommandKind.SHORTEN, {}))

    def test_gujarati_shorten(self) -> None:
        self.assertEqual(interpret("આને ટૂંકું કરો"), Command(CommandKind.SHORTEN, {}))


class ExpandTests(unittest.TestCase):
    def test_english_expand(self) -> None:
        self.assertEqual(interpret("expand this"), Command(CommandKind.EXPAND, {}))

    def test_english_make_longer(self) -> None:
        self.assertEqual(interpret("make this longer"), Command(CommandKind.EXPAND, {}))

    def test_english_elaborate(self) -> None:
        self.assertEqual(interpret("elaborate on this please"), Command(CommandKind.EXPAND, {}))

    def test_hindi_expand(self) -> None:
        self.assertEqual(interpret("इसे विस्तार से बताओ"), Command(CommandKind.EXPAND, {}))

    def test_gujarati_expand(self) -> None:
        self.assertEqual(interpret("આને વિસ્તૃત કરો"), Command(CommandKind.EXPAND, {}))


class FixGrammarTests(unittest.TestCase):
    def test_english_fix_grammar(self) -> None:
        self.assertEqual(interpret("fix the grammar"), Command(CommandKind.FIX_GRAMMAR, {}))

    def test_english_fix_spelling(self) -> None:
        self.assertEqual(interpret("fix spelling mistakes"), Command(CommandKind.FIX_GRAMMAR, {}))

    def test_english_proofread(self) -> None:
        self.assertEqual(interpret("proofread this"), Command(CommandKind.FIX_GRAMMAR, {}))

    def test_hindi_fix_grammar(self) -> None:
        self.assertEqual(interpret("इसका व्याकरण ठीक करो"), Command(CommandKind.FIX_GRAMMAR, {}))

    def test_gujarati_fix_grammar(self) -> None:
        self.assertEqual(interpret("આનું વ્યાકરણ સુધારો"), Command(CommandKind.FIX_GRAMMAR, {}))


class TranslateTests(unittest.TestCase):
    def test_english_to_hindi(self) -> None:
        self.assertEqual(interpret("translate this to Hindi"), Command(CommandKind.TRANSLATE, {"target": "hi"}))

    def test_english_to_gujarati(self) -> None:
        self.assertEqual(
            interpret("translate this into Gujarati"), Command(CommandKind.TRANSLATE, {"target": "gu"})
        )

    def test_english_to_english(self) -> None:
        self.assertEqual(
            interpret("translate this to English"), Command(CommandKind.TRANSLATE, {"target": "en"})
        )

    def test_english_to_romanized_hindi(self) -> None:
        self.assertEqual(
            interpret("translate this to romanized Hindi"), Command(CommandKind.TRANSLATE, {"target": "hi-roman"})
        )

    def test_english_to_hinglish(self) -> None:
        self.assertEqual(
            interpret("translate this into Hinglish"), Command(CommandKind.TRANSLATE, {"target": "hi-roman"})
        )

    def test_hindi_translate_to_english(self) -> None:
        self.assertEqual(
            interpret("इसका अनुवाद अंग्रेजी में करो"), Command(CommandKind.TRANSLATE, {"target": "en"})
        )

    def test_hindi_translate_to_gujarati(self) -> None:
        self.assertEqual(
            interpret("इसे गुजराती में अनुवाद करो"), Command(CommandKind.TRANSLATE, {"target": "gu"})
        )

    def test_gujarati_translate_to_english(self) -> None:
        self.assertEqual(
            interpret("આને અંગ્રેજીમાં અનુવાદ કરો"), Command(CommandKind.TRANSLATE, {"target": "en"})
        )

    def test_gujarati_translate_to_hindi(self) -> None:
        self.assertEqual(
            interpret("આનું ભાષાંતર હિંદીમાં કરો"), Command(CommandKind.TRANSLATE, {"target": "hi"})
        )

    def test_translate_no_target_defaults_to_english(self) -> None:
        self.assertEqual(interpret("translate this"), Command(CommandKind.TRANSLATE, {"target": "en"}))


class SummarizeTests(unittest.TestCase):
    def test_english_summarize_plain(self) -> None:
        self.assertEqual(interpret("summarize this"), Command(CommandKind.SUMMARIZE, {}))

    def test_english_summarize_in_lines(self) -> None:
        self.assertEqual(
            interpret("summarize this in 2 lines"),
            Command(CommandKind.SUMMARIZE, {"n": 2, "unit": "lines"}),
        )

    def test_english_summarize_in_spelled_sentences(self) -> None:
        self.assertEqual(
            interpret("summarize this in three sentences"),
            Command(CommandKind.SUMMARIZE, {"n": 3, "unit": "sentences"}),
        )

    def test_english_summarize_in_words(self) -> None:
        self.assertEqual(
            interpret("summarize this in 10 words"),
            Command(CommandKind.SUMMARIZE, {"n": 10, "unit": "words"}),
        )

    def test_english_sum_it_up(self) -> None:
        self.assertEqual(interpret("sum it up for me"), Command(CommandKind.SUMMARIZE, {}))

    def test_hindi_summarize_plain(self) -> None:
        self.assertEqual(interpret("इसका सारांश बताओ"), Command(CommandKind.SUMMARIZE, {}))

    def test_hindi_summarize_with_lines(self) -> None:
        self.assertEqual(
            interpret("इसे दो पंक्तियों में सारांश दो"),
            Command(CommandKind.SUMMARIZE, {"n": 2, "unit": "lines"}),
        )

    def test_gujarati_summarize_plain(self) -> None:
        self.assertEqual(interpret("આનો સારાંશ આપો"), Command(CommandKind.SUMMARIZE, {}))

    def test_gujarati_summarize_with_lines(self) -> None:
        self.assertEqual(
            interpret("આને ત્રણ લીટીમાં સારાંશ આપો"),
            Command(CommandKind.SUMMARIZE, {"n": 3, "unit": "lines"}),
        )


class BulletsTests(unittest.TestCase):
    def test_english_bullet_points(self) -> None:
        self.assertEqual(interpret("turn this into bullet points"), Command(CommandKind.BULLETS, {}))

    def test_english_as_bullets(self) -> None:
        self.assertEqual(interpret("make this as bullets"), Command(CommandKind.BULLETS, {}))

    def test_hindi_bullets(self) -> None:
        self.assertEqual(interpret("इसे बिंदुओं में बदलो"), Command(CommandKind.BULLETS, {}))

    def test_gujarati_bullets(self) -> None:
        self.assertEqual(interpret("આને મુદ્દાઓમાં ફેરવો"), Command(CommandKind.BULLETS, {}))


class CustomFallbackTests(unittest.TestCase):
    def test_unrecognized_english_instruction_falls_back_to_custom(self) -> None:
        cmd = interpret("write this like a pirate")
        self.assertEqual(cmd.kind, CommandKind.CUSTOM)
        self.assertEqual(cmd.params, {"instruction": "write this like a pirate"})

    def test_empty_instruction_falls_back_to_custom(self) -> None:
        cmd = interpret("")
        self.assertEqual(cmd.kind, CommandKind.CUSTOM)

    def test_whitespace_only_instruction_falls_back_to_custom(self) -> None:
        cmd = interpret("   ")
        self.assertEqual(cmd.kind, CommandKind.CUSTOM)

    def test_gibberish_falls_back_to_custom(self) -> None:
        cmd = interpret("asdkjf qweoiru xzcvasdf")
        self.assertEqual(cmd.kind, CommandKind.CUSTOM)

    def test_none_like_odd_input_does_not_raise(self) -> None:
        # interpret() never raises, even on unusual input such as only punctuation,
        # digits, or control characters.
        for odd in ["!!!???", "12345", "\n\t\n", "🙂🙂🙂", "a" * 5000]:
            with self.subTest(odd=odd):
                cmd = interpret(odd)
                self.assertIsInstance(cmd, Command)

    def test_custom_free_form_business_email_rewrite(self) -> None:
        cmd = interpret("write this like a pirate")
        self.assertEqual(cmd.kind, CommandKind.CUSTOM)

    def test_rewrite_without_recognized_tone_falls_back_to_custom(self) -> None:
        # "rewrite this" alone names no specific tone keyword, so it is passed through
        # as a free-form instruction rather than guessed at.
        cmd = interpret("rewrite this")
        self.assertEqual(cmd.kind, CommandKind.CUSTOM)


class OrderingAndAmbiguityTests(unittest.TestCase):
    def test_bullets_wins_over_summarize_when_both_present(self) -> None:
        self.assertEqual(
            interpret("summarize this as bullet points"), Command(CommandKind.BULLETS, {})
        )

    def test_translate_wins_over_other_keywords(self) -> None:
        self.assertEqual(
            interpret("translate this and make it shorter too"),
            Command(CommandKind.TRANSLATE, {"target": "en"}),
        )

    def test_case_insensitive_english(self) -> None:
        self.assertEqual(interpret("MAKE THIS MORE FORMAL"), Command(CommandKind.REWRITE, {"tone": "formal"}))


if __name__ == "__main__":
    unittest.main()
