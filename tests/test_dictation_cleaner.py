"""Tests for vaani.dictation.cleaner: golden table (EN/HI/romanized-HI/GU), detect_script,
the verbatim profile, and the required properties (idempotence, digit/URL/email
preservation, empty input, performance bound)."""
from __future__ import annotations

import time
import unittest

from vaani.dictation.cleaner import clean, detect_script

# Each row: (label, input, kwargs, expected_output).
# Rows whose label starts with a language prefix and contains "keep" are the
# "must not change (beyond casing/final punctuation)" cases the spec calls for.
GOLDEN_TABLE: list[tuple[str, str, dict, str]] = [
    # ---- English (~15 cases) -------------------------------------------------
    ("en_filler_um", "um I think we should leave", {}, "I think we should leave."),
    ("en_filler_sentence_start_so", "so I think we should leave", {}, "I think we should leave."),
    ("en_filler_comma_enclosed_like", "we should, like, leave now", {}, "We should, leave now."),
    ("en_self_correction_value", "meet at 5, no, 6 pm", {}, "Meet at 6 pm."),
    (
        "en_self_correction_i_mean",
        "call me at seven, I mean, eight o'clock",
        {},
        "Call me at eight o'clock.",
    ),
    ("en_retraction_scratch_that", "turn left, scratch that, turn right", {}, "Turn left, turn right."),
    ("en_repeated_word", "the the cat sat on the mat", {}, "The cat sat on the mat."),
    (
        "en_spoken_punct_comma_full_stop",
        "wait here comma I will be back full stop",
        {},
        "Wait here, I will be back.",
    ),
    # NOTE (1G question-mark fix): this used to expect a trailing "." -- "how" is a
    # sentence-initial question word per the new rule and no final punctuation was
    # spoken, so it now correctly gets "?" (see the dedicated 1G question-mark cases
    # below for the full set of new golden cases this phase adds).
    ("en_casing_sentence_start", "hello there. how are you", {}, "Hello there. How are you?"),
    ("en_standalone_i", "i am going home", {}, "I am going home."),
    ("en_url_preserved", "visit https://example.com/path for info", {}, "Visit https://example.com/path for info."),
    ("en_email_preserved", "email me at jane.doe@example.com please", {}, "Email me at jane.doe@example.com please."),
    ("en_decimal_preserved", "the total is 3.5 kg", {}, "The total is 3.5 kg."),
    ("en_thousands_comma_preserved", "it cost 1,000 dollars", {}, "It cost 1,000 dollars."),
    ("en_backtick_code_preserved", "run `git status` to check", {}, "Run `git status` to check."),
    (
        "en_self_correction_value_with_unit",
        "it costs 3.5 lakh, no, 4 lakh",
        {},
        "It costs 4 lakh.",
    ),
    (
        "en_self_correction_value_with_comma_and_unit",
        "the price is 1,000, sorry, 1,500 rupees",
        {},
        "The price is 1,500 rupees.",
    ),
    # must-stay-unchanged (English)
    ("en_keep_meaningful_like", "I like pizza a lot", {}, "I like pizza a lot."),
    ("en_keep_real_no", "no, I do not want that", {}, "No, I do not want that."),
    ("en_keep_allowed_double_very", "it was very very good", {}, "It was very very good."),
    ("en_keep_period_as_word", "he described a period of calm", {}, "He described a period of calm."),
    # ---- Hindi, Devanagari (~10 cases) ---------------------------------------
    ("hi_filler_um", "उम्म मुझे लगता है हम चलें", {}, "मुझे लगता है हम चलें."),
    ("hi_filler_sentence_start_to", "तो चलो चलते हैं", {}, "चलो चलते हैं."),
    ("hi_filler_comma_enclosed_matlab", "हम, मतलब, अभी निकलेंगे", {}, "हम, अभी निकलेंगे."),
    (
        "hi_self_correction_value",
        "कल पांच बजे, नहीं नहीं, छह बजे मिलते हैं",
        {},
        "कल छह बजे मिलते हैं.",
    ),
    ("hi_retraction", "वहां चलो, ये हटाओ, यहां रुको", {}, "वहां चलो, यहां रुको."),
    ("hi_spoken_punct", "ठीक है पूर्ण विराम", {"hindi_danda": True}, "ठीक है।"),
    ("hi_reduplication_preserved", "धीरे धीरे चलो", {}, "धीरे धीरे चलो."),
    ("hi_danda_final_punct", "आप कैसे हैं", {"hindi_danda": True}, "आप कैसे हैं।"),
    ("hi_period_final_punct_default", "आप कैसे हैं", {}, "आप कैसे हैं."),
    # must-stay-unchanged (Hindi)
    ("hi_keep_real_nahi", "नहीं, मुझे यह पसंद नहीं है", {}, "नहीं, मुझे यह पसंद नहीं है."),
    # ---- Romanized Hindi (~5 cases) -------------------------------------------
    ("ro_hi_filler_matlab", "matlab mujhe yeh pasand nahi hai", {}, "Mujhe yeh pasand nahi hai."),
    ("ro_hi_filler_acha_to", "acha to chalo nikalte hain", {}, "Chalo nikalte hain."),
    ("ro_hi_casing", "mujhe ghar jaana hai. kal milte hain", {}, "Mujhe ghar jaana hai. Kal milte hain."),
    ("ro_hi_standalone_i_untouched", "aap kaise hain", {}, "Aap kaise hain."),
    ("ro_hi_number_preserved", "mujhe 2.5 ghante lagenge", {}, "Mujhe 2.5 ghante lagenge."),
    # ---- Gujarati (~10 cases) --------------------------------------------------
    ("gu_filler_hamm", "હમ્મ, હું સમજી ગયો", {}, "હું સમજી ગયો."),
    ("gu_filler_sentence_start_to", "તો ચાલો નીકળીએ", {}, "ચાલો નીકળીએ."),
    ("gu_filler_comma_enclosed_etle", "અમે, એટલે, હવે નીકળીશું", {}, "અમે, હવે નીકળીશું."),
    (
        "gu_self_correction_value",
        "કાલે પાંચ વાગ્યે, ના ના, છ વાગ્યે મળીએ",
        {},
        "કાલે છ વાગ્યે મળીએ.",
    ),
    (
        "gu_spoken_punct_comma",
        "અહીં રાહ જુઓ અલ્પવિરામ હું પાછો આવીશ",
        {},
        "અહીં રાહ જુઓ, હું પાછો આવીશ.",
    ),
    ("gu_reduplication_preserved", "જલ્દી જલ્દી આવો", {}, "જલ્દી જલ્દી આવો."),
    ("gu_final_punct", "તમે કેમ છો", {}, "તમે કેમ છો."),
    ("gu_keep_real_na", "ના, મને તે ગમતું નથી", {}, "ના, મને તે ગમતું નથી."),
    ("gu_url_preserved", "example.com પર જુઓ", {}, "example.com પર જુઓ."),
    ("gu_email_preserved", "મને test@example.com પર ઈમેલ કરો", {}, "મને test@example.com પર ઈમેલ કરો."),
    # ---- 1G question-mark fix: sentence-initial question word -> "?" --------
    (
        "en_question_word_initial",
        "what time is the meeting tomorrow",
        {},
        "What time is the meeting tomorrow?",
    ),
    # Accepted limitation: Hindi/Gujarati often put the question word mid-sentence,
    # which this conservative (sentence-initial only) rule does not catch -- the LLM
    # path (1F) handles those instead.
    ("hi_question_word_not_initial_stays_statement", "तुम कब आओगे", {}, "तुम कब आओगे."),
    ("hi_question_word_initial", "क्या तुम कल आओगे", {}, "क्या तुम कल आओगे?"),
    ("gu_question_word_not_initial_stays_statement", "તમે કાલે ક્યારે આવશો", {}, "તમે કાલે ક્યારે આવશો."),
    ("gu_question_word_initial", "ક્યારે આવશો", {}, "ક્યારે આવશો?"),
    (
        "en_question_word_initial_with_filler",
        "how to fix this, i mean the bug",
        {},
        "How to fix this, I mean the bug?",
    ),
    # Spoken/typed full stop is never overridden, even though the first sentence
    # starts with a question word ("is").
    ("en_spoken_full_stop_kept_over_question_word", "is it done. send it", {}, "Is it done. Send it."),
]


class GoldenTableTests(unittest.TestCase):
    def test_golden_table(self) -> None:
        for label, text, kwargs, expected in GOLDEN_TABLE:
            with self.subTest(label=label):
                self.assertEqual(clean(text, **kwargs), expected)


class DetectScriptTests(unittest.TestCase):
    def test_latin(self) -> None:
        self.assertEqual(detect_script("hello world"), "latin")

    def test_devanagari(self) -> None:
        self.assertEqual(detect_script("नमस्ते दुनिया"), "devanagari")

    def test_gujarati(self) -> None:
        self.assertEqual(detect_script("નમસ્તે દુનિયા"), "gujarati")

    def test_mixed(self) -> None:
        # Both scripts well above 20% of the letters.
        self.assertEqual(detect_script("hello नमस्ते दुनिया"), "mixed")

    def test_none(self) -> None:
        self.assertEqual(detect_script("12345 !?,."), "none")

    def test_empty_string_is_none(self) -> None:
        self.assertEqual(detect_script(""), "none")

    def test_minor_foreign_script_not_mixed(self) -> None:
        # A single transliterated name should not flip a mostly-Latin sentence to "mixed".
        script = detect_script(
            "This long English sentence just happens to mention one word in नमस"
        )
        self.assertEqual(script, "latin")


class VerbatimProfileTests(unittest.TestCase):
    def test_only_collapses_whitespace_and_trims(self) -> None:
        self.assertEqual(
            clean("  um   like,   keep    THIS   exactly  ", profile="verbatim"),
            "um like, keep THIS exactly",
        )

    def test_no_filler_removal_no_casing_no_punctuation(self) -> None:
        self.assertEqual(clean("hello world", profile="verbatim"), "hello world")
        self.assertEqual(clean("um scratch that uh", profile="verbatim"), "um scratch that uh")

    def test_empty_input_still_empty(self) -> None:
        self.assertEqual(clean("   ", profile="verbatim"), "")


class RequiredPropertiesTests(unittest.TestCase):
    def test_empty_and_whitespace_only_input(self) -> None:
        self.assertEqual(clean(""), "")
        self.assertEqual(clean("   \t  "), "")
        self.assertEqual(clean("\n\n"), "")

    def test_idempotent_over_golden_table(self) -> None:
        for label, text, kwargs, _ in GOLDEN_TABLE:
            with self.subTest(label=label):
                once = clean(text, **kwargs)
                twice = clean(once, **kwargs)
                self.assertEqual(twice, once, f"not idempotent for {label!r}: {once!r} -> {twice!r}")

    def test_digit_sequences_preserved(self) -> None:
        cases = [
            ("call 9876543210 now", "9876543210"),
            ("the total is 3.5 kg", "3.5"),
            ("it cost 1,000 dollars", "1,000"),
            ("the cost is 1,000.50 dollars", "1,000.50"),
        ]
        for text, digits in cases:
            with self.subTest(text=text):
                self.assertIn(digits, clean(text))

    def test_urls_preserved(self) -> None:
        cases = [
            "visit https://example.com/path?x=1 for info",
            "go to www.example.com please",
            "example.com has the answer",
        ]
        for text in cases:
            with self.subTest(text=text):
                out = clean(text)
                # the URL substring itself must survive untouched
                for token in text.split():
                    if "." in token and ("http" in token or "www" in token or ".com" in token):
                        self.assertIn(token.strip(",.?!"), out)

    def test_emails_preserved(self) -> None:
        cases = [
            "email me at jane.doe@example.com please",
            "contact a.b+tag@example.co.in today",
        ]
        for text in cases:
            with self.subTest(text=text):
                out = clean(text)
                email = next(tok.strip(",.?!") for tok in text.split() if "@" in tok)
                self.assertIn(email, out)

    def test_performance_bound(self) -> None:
        text = (
            "the quick brown fox jumps over the lazy dog, um, scratch that, it runs fast. "
            * 6
        )[:500]
        start = time.perf_counter()
        for _ in range(20):
            clean(text)
        elapsed_ms = (time.perf_counter() - start) / 20 * 1000.0
        # Generous bound (spec target is <5ms; 50ms avoids flaky CI on shared hardware).
        self.assertLess(elapsed_ms, 50.0, f"clean() took {elapsed_ms:.2f} ms on average")


if __name__ == "__main__":
    unittest.main()
