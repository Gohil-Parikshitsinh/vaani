"""Tests for benchmark/metrics.py (overnight run, Phase 4 part C, 2026-12-19).

Every WER/CER expectation here was worked out by hand (shown in comments next to each
case) before being checked against the implementation -- not just "it runs". See the
module docstring in benchmark/metrics.py for the two correctness points this guards:
punctuation stripped by Unicode category (not a `\\w`/`\\W` regex, which would eat
Devanagari/Gujarati combining marks), and corpus-level aggregation as sum-of-errors
over sum-of-reference-length, not the mean of per-clip rates.
"""
from __future__ import annotations

import unittest

from benchmark.metrics import (
    SPELLING_VARIANTS,
    EditResult,
    LatencyStats,
    aggregate,
    cer,
    corpus_cer,
    corpus_wer,
    latency_stats,
    normalize_for_scoring,
    real_time_factor,
    wer,
)


class NormalizeForScoringTests(unittest.TestCase):
    def test_nfc_and_lowercase_latin(self):
        # "CAFÉ" with a combining acute accent (NFD: E + U+0301) must normalize the
        # same as the precomposed "café" once NFC + lowercase are applied.
        decomposed = "CAFE\u0301"
        precomposed = "café"
        self.assertEqual(
            normalize_for_scoring(decomposed), normalize_for_scoring(precomposed)
        )
        self.assertEqual(normalize_for_scoring(decomposed), "café")

    def test_devanagari_danda_and_double_danda_stripped(self):
        self.assertEqual(
            normalize_for_scoring("नमस्ते। आप कैसे हैं॥"),
            "नमस्ते आप कैसे हैं",
        )

    def test_ascii_punctuation_stripped(self):
        self.assertEqual(normalize_for_scoring("Hello, world!!"), "hello world")

    def test_devanagari_digits_mapped_to_ascii(self):
        # U+0966 DEVANAGARI DIGIT ZERO .. U+096F DEVANAGARI DIGIT NINE, in order.
        self.assertEqual(normalize_for_scoring("५००"), "500")
        self.assertEqual(normalize_for_scoring("०१२३४५६७८९"), "0123456789")

    def test_gujarati_digits_mapped_to_ascii(self):
        # U+0AE6 GUJARATI DIGIT ZERO .. U+0AEF GUJARATI DIGIT NINE, in order.
        self.assertEqual(normalize_for_scoring("૫૦૦"), "500")
        self.assertEqual(normalize_for_scoring("૦૧૨૩૪૫૬૭૮૯"), "0123456789")

    def test_devanagari_digit_sentence_matches_ascii_digit_sentence(self):
        self.assertEqual(
            normalize_for_scoring("कीमत ५०० रुपये है।"),
            normalize_for_scoring("कीमत 500 रुपये है."),
        )

    def test_gujarati_digit_sentence_matches_ascii_digit_sentence(self):
        self.assertEqual(
            normalize_for_scoring("કિંમત ૫૦૦ રૂપિયા છે."),
            normalize_for_scoring("કિંમત 500 રૂપિયા છે."),
        )

    def test_combining_matra_is_not_stripped_as_punctuation(self):
        # "है" = DEVANAGARI LETTER HA (U+0939) + VOWEL SIGN AI (U+0948, category Mn).
        # A \\w/\\W-based punctuation stripper would treat the matra as a non-word
        # character and delete it, corrupting the word. Category-based stripping (P*
        # only) must leave both code points untouched.
        normalized = normalize_for_scoring("है")
        self.assertEqual(normalized, "है")
        self.assertEqual(len(normalized), 2)
        self.assertEqual(list(normalized), ["\u0939", "\u0948"])

    def test_gujarati_combining_matra_is_not_stripped(self):
        # "ઓછું" ends in a combining anusvara-like/vowel sign cluster; just check the
        # normalized form keeps every code point (no silent character loss).
        text = "ઓછું"
        self.assertEqual(normalize_for_scoring(text), text)

    def test_whitespace_collapsed(self):
        self.assertEqual(normalize_for_scoring("  a   b\t\tc\n"), "a b c")

    def test_spelling_variant_applied(self):
        self.assertIn("colour", SPELLING_VARIANTS)
        self.assertEqual(normalize_for_scoring("my favourite colour"), "my favorite color")

    def test_spelling_variant_can_be_disabled(self):
        self.assertEqual(
            normalize_for_scoring("my favourite colour", apply_variants=False),
            "my favourite colour",
        )


class WerHandComputedTests(unittest.TestCase):
    """Each case's substitutions/deletions/insertions is uniquely optimal (not just
    one of several tied alignments) -- see the long derivation in the P4C session that
    produced this file for why equal-length ref/hyp with a single mismatched word, or
    a single trailing/leading extra word, can never be cheaper via any other reading.
    """

    def test_substitution_only(self):
        # ref: the | cat | sat   (3 words)
        # hyp: the | dog | sat   (3 words)
        # "cat"->"dog" is the only mismatch; any other reading (delete cat, insert
        # dog) costs 2, strictly worse than 1 substitution. rate = 1/3.
        r = wer("the cat sat", "the dog sat")
        self.assertEqual(r, EditResult(substitutions=1, deletions=0, insertions=0, ref_length=3))
        self.assertEqual(r.errors, 1)
        self.assertAlmostEqual(r.rate, 1 / 3)

    def test_insertion_only(self):
        # ref: the | cat | sat          (3 words)
        # hyp: the | cat | sat | down   (4 words)
        # every ref word already matches in order; "down" has nothing to substitute
        # with, so it is a pure trailing insertion. rate = 1/3.
        r = wer("the cat sat", "the cat sat down")
        self.assertEqual(r, EditResult(substitutions=0, deletions=0, insertions=1, ref_length=3))
        self.assertAlmostEqual(r.rate, 1 / 3)

    def test_deletion_only(self):
        # ref: the | cat | sat | down   (4 words)
        # hyp: the | cat | sat          (3 words)
        # mirror of the insertion-only case. rate = 1/4.
        r = wer("the cat sat down", "the cat sat")
        self.assertEqual(r, EditResult(substitutions=0, deletions=1, insertions=0, ref_length=4))
        self.assertAlmostEqual(r.rate, 0.25)

    def test_mixed_errors_total_cost_hand_verified(self):
        # ref: turn | off | the | light     (4 words)
        # hyp: turn | on  | light | please  (4 words)
        # Hand-built DP table (word-level, after matching "turn" for free) for
        # [off,the,light] vs [on,light,please]:
        #        ""  on  light  please
        #   ""    0   1    2      3
        #   off   1   1    2      3
        #   the   2   2    2      3
        #   light 3   3    2      3
        # -> edit distance 3 for the 3-word remainder, so dp[4][4] = 3 overall.
        # Because ref and hyp have EQUAL length here, there is always an equal-cost
        # all-substitution reading available (matching position-for-position), so the
        # exact substitutions/deletions/insertions split is not unique -- only the
        # total error count (3) and rate (3/4) are asserted as the hand-verified
        # invariant; S+D+I must still sum to that total.
        r = wer("turn off the light", "turn on light please")
        self.assertEqual(r.ref_length, 4)
        self.assertEqual(r.errors, 3)
        self.assertAlmostEqual(r.rate, 0.75)
        self.assertEqual(r.substitutions + r.deletions + r.insertions, r.errors)

    def test_spelling_variant_counts_as_no_error(self):
        r = wer("what colour do you like", "what color do you like")
        self.assertEqual(r, EditResult(substitutions=0, deletions=0, insertions=0, ref_length=5))
        self.assertEqual(r.rate, 0.0)

    def test_digit_script_difference_counts_as_no_error(self):
        r = wer("कीमत ५०० रुपये है", "कीमत 500 रुपये है")
        self.assertEqual(r.errors, 0)
        self.assertEqual(r.ref_length, 4)

    def test_empty_reference_and_hypothesis_is_zero_rate(self):
        r = wer("", "")
        self.assertEqual(r, EditResult(0, 0, 0, 0))
        self.assertEqual(r.rate, 0.0)

    def test_empty_reference_with_hypothesis_is_infinite_rate(self):
        r = wer("", "hello world")
        self.assertEqual(r, EditResult(substitutions=0, deletions=0, insertions=2, ref_length=0))
        self.assertEqual(r.rate, float("inf"))


class CerHandComputedTests(unittest.TestCase):
    def test_substitution_only_ascii(self):
        # "cat" vs "cot": c=c, a->o (sub), t=t. ref_length=3, rate=1/3.
        r = cer("cat", "cot")
        self.assertEqual(r, EditResult(substitutions=1, deletions=0, insertions=0, ref_length=3))
        self.assertAlmostEqual(r.rate, 1 / 3)

    def test_insertion_only_ascii(self):
        r = cer("cat", "cats")
        self.assertEqual(r, EditResult(substitutions=0, deletions=0, insertions=1, ref_length=3))

    def test_deletion_only_ascii(self):
        r = cer("cats", "cat")
        self.assertEqual(r, EditResult(substitutions=0, deletions=1, insertions=0, ref_length=4))

    def test_hindi_matra_substitution_not_miscounted(self):
        # "है" (hai) = HA (U+0939) + VOWEL SIGN AI (U+0948) -- 2 code points.
        # "हे"  (he)  = HA (U+0939) + VOWEL SIGN E  (U+0947) -- 2 code points.
        # Only the matra differs: HA matches (0 cost), AI->E is exactly one
        # substitution. ref_length=2 (not 1 -- the base consonant and the matra are
        # both counted, which is correct: they are two distinct code points, neither
        # of which NFC ever composes together for Devanagari).
        r = cer("है", "हे")
        self.assertEqual(r, EditResult(substitutions=1, deletions=0, insertions=0, ref_length=2))
        self.assertAlmostEqual(r.rate, 0.5)

    def test_hindi_word_differing_only_in_final_matra(self):
        # "कैसे" (kaise, how) = KA(0915) + AI-matra(0948) + SA(0938) + E-matra(0947)
        # "कैसी" (kaisi)      = KA(0915) + AI-matra(0948) + SA(0938) + II-matra(0940)
        # First three code points match exactly; only the trailing matra differs.
        # ref_length=4, exactly 1 substitution -- the shared AI-matra in the middle
        # must NOT be double-counted or dropped.
        r = cer("कैसे", "कैसी")
        self.assertEqual(r, EditResult(substitutions=1, deletions=0, insertions=0, ref_length=4))
        self.assertAlmostEqual(r.rate, 0.25)

    def test_gujarati_matra_substitution(self):
        # "ઘર" (ghar, home) vs "ઘીર" inserting the independent vowel sign II (ી,
        # U+0AC0, category Mc) after the first consonant: 1 insertion, ref_length=2.
        r = cer("ઘર", "ઘીર")
        self.assertEqual(r, EditResult(substitutions=0, deletions=0, insertions=1, ref_length=2))

    def test_devanagari_digit_vs_ascii_digit_counts_as_no_error(self):
        r = cer("५", "5")
        self.assertEqual(r.errors, 0)
        self.assertEqual(r.ref_length, 1)

    def test_danda_removed_on_both_sides_so_no_spurious_error(self):
        r = cer("नमस्ते।", "नमस्ते")
        self.assertEqual(r.errors, 0)


class AggregateAndCorpusLevelTests(unittest.TestCase):
    def test_aggregate_sums_components(self):
        a = EditResult(substitutions=1, deletions=2, insertions=0, ref_length=10)
        b = EditResult(substitutions=0, deletions=1, insertions=3, ref_length=5)
        total = aggregate([a, b])
        self.assertEqual(
            total, EditResult(substitutions=1, deletions=3, insertions=3, ref_length=15)
        )
        self.assertAlmostEqual(total.rate, 7 / 15)

    def test_corpus_level_is_sum_of_errors_not_mean_of_rates(self):
        # Clip 1: ref "good morning" (2 words) vs hyp "good evening" (1 substitution)
        #          -> rate 1/2 = 0.5
        # Clip 2: ref "i will call you back in five minutes" (8 words) vs hyp with
        #          "five"->"six" (1 substitution) -> rate 1/8 = 0.125
        # mean of per-clip rates   = (0.5 + 0.125) / 2 = 0.3125
        # sum of errors / sum of ref words = (1 + 1) / (2 + 8) = 2/10 = 0.2
        # These are different numbers; corpus_wer() must return the latter (0.2), the
        # standard corpus-level WER, not the former.
        pairs = [
            ("good morning", "good evening"),
            (
                "i will call you back in five minutes",
                "i will call you back in six minutes",
            ),
        ]
        per_clip = [wer(ref, hyp) for ref, hyp in pairs]
        mean_of_rates = sum(r.rate for r in per_clip) / len(per_clip)
        self.assertAlmostEqual(mean_of_rates, 0.3125)

        corpus = corpus_wer(pairs)
        self.assertEqual(corpus.substitutions, 2)
        self.assertEqual(corpus.ref_length, 10)
        self.assertAlmostEqual(corpus.rate, 0.2)
        self.assertNotAlmostEqual(corpus.rate, mean_of_rates)
        self.assertEqual(corpus, aggregate(per_clip))

    def test_corpus_cer_is_sum_of_errors_not_mean_of_rates(self):
        # clip1: ref "cat" (3 chars), hyp "cot" -> 1 sub, rate 1/3
        # clip2: ref "elephant" (8 chars), hyp "elephants" -> 1 ins, rate 1/8
        # mean = (1/3 + 1/8)/2 = 0.22916...; sum-of-errors/sum-of-ref = 2/11 = 0.1818...
        pairs = [("cat", "cot"), ("elephant", "elephants")]
        per_clip = [cer(ref, hyp) for ref, hyp in pairs]
        mean_of_rates = sum(r.rate for r in per_clip) / len(per_clip)
        corpus = corpus_cer(pairs)
        self.assertEqual(corpus.ref_length, 11)
        self.assertAlmostEqual(corpus.rate, 2 / 11)
        self.assertNotAlmostEqual(corpus.rate, mean_of_rates)

    def test_aggregate_of_empty_iterable_is_zero(self):
        total = aggregate([])
        self.assertEqual(total, EditResult(0, 0, 0, 0))
        self.assertEqual(total.rate, 0.0)


class LatencyStatsTests(unittest.TestCase):
    def test_hand_computed_percentiles(self):
        # 10 values, nearest-rank method: p50 -> ceil(0.5*10)=5th smallest (index 4);
        # p90 -> ceil(0.9*10)=9th smallest (index 8); p95 -> ceil(0.95*10)=10th
        # smallest (index 9, the max).
        values = [1000, 200, 900, 400, 300, 600, 800, 500, 700, 100]
        stats = latency_stats(values)
        self.assertEqual(stats, LatencyStats(p50=500, p90=900, p95=1000, max=1000))

    def test_single_value(self):
        stats = latency_stats([42.0])
        self.assertEqual(stats, LatencyStats(p50=42.0, p90=42.0, p95=42.0, max=42.0))

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            latency_stats([])

    def test_small_list_percentiles(self):
        # 4 values: p50 -> ceil(0.5*4)=2nd smallest; p90 -> ceil(0.9*4)=ceil(3.6)=4th
        # (the max); p95 -> ceil(0.95*4)=ceil(3.8)=4th (the max).
        values = [10, 40, 20, 30]
        stats = latency_stats(values)
        self.assertEqual(stats, LatencyStats(p50=20, p90=40, p95=40, max=40))


class RealTimeFactorTests(unittest.TestCase):
    def test_hand_computed(self):
        self.assertAlmostEqual(real_time_factor(2.0, 4.0), 0.5)
        self.assertAlmostEqual(real_time_factor(5.0, 5.0), 1.0)
        self.assertAlmostEqual(real_time_factor(1.0, 4.0), 0.25)

    def test_zero_or_negative_audio_duration_raises(self):
        with self.assertRaises(ValueError):
            real_time_factor(1.0, 0.0)
        with self.assertRaises(ValueError):
            real_time_factor(1.0, -1.0)


if __name__ == "__main__":
    unittest.main()
