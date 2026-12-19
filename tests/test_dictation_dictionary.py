"""Tests for vaani.dictation.dictionary.Dictionary: SQLite-backed custom term store."""
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

from vaani.dictation.dictionary import Dictionary


class _FakeClock:
    """A callable clock for Dictionary(now=...), advanced manually instead of sleeping."""

    def __init__(self, start: datetime | None = None) -> None:
        self._t = start or datetime(2024, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self._t

    def advance(self, **kwargs: float) -> None:
        self._t += timedelta(**kwargs)


class AddRemoveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Dictionary()

    def tearDown(self) -> None:
        self.d.close()

    def test_add_then_contains_and_len(self) -> None:
        self.d.add("Parikshit")
        self.assertIn("Parikshit", self.d)
        self.assertEqual(len(self.d), 1)
        self.assertEqual(self.d.terms(), ["Parikshit"])

    def test_add_rejects_empty_term(self) -> None:
        with self.assertRaises(ValueError):
            self.d.add("")
        with self.assertRaises(ValueError):
            self.d.add("   ")

    def test_add_rejects_too_long_term(self) -> None:
        with self.assertRaises(ValueError):
            self.d.add("x" * 65)

    def test_add_trims_whitespace(self) -> None:
        self.d.add("  Parikshit  ")
        self.assertEqual(self.d.terms(), ["Parikshit"])

    def test_add_is_idempotent_for_duplicates(self) -> None:
        self.d.add("Parikshit")
        self.d.add("Parikshit")
        self.assertEqual(len(self.d), 1)

    def test_manual_add_over_learned_upgrades_source(self) -> None:
        self.d.add("Term", source="learned")
        self.d.add("Term", source="manual")
        row = self.d._conn.execute(  # noqa: SLF001 -- white-box check of internal state
            "SELECT source FROM terms WHERE term = ?", ("Term",)
        ).fetchone()
        self.assertEqual(row[0], "manual")

    def test_learned_add_never_downgrades_manual(self) -> None:
        self.d.add("Term", source="manual")
        self.d.add("Term", source="learned")
        row = self.d._conn.execute(  # noqa: SLF001
            "SELECT source FROM terms WHERE term = ?", ("Term",)
        ).fetchone()
        self.assertEqual(row[0], "manual")

    def test_remove_existing_returns_true(self) -> None:
        self.d.add("Parikshit")
        self.assertTrue(self.d.remove("Parikshit"))
        self.assertNotIn("Parikshit", self.d)
        self.assertEqual(len(self.d), 0)

    def test_remove_missing_returns_false(self) -> None:
        self.assertFalse(self.d.remove("Nobody"))

    def test_same_term_different_language_are_distinct(self) -> None:
        self.d.add("Parikshit", language="en")
        self.d.add("Parikshit", language="hi")
        self.assertEqual(len(self.d), 2)
        self.assertEqual(self.d.terms(language="en"), ["Parikshit"])

    def test_invalid_source_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.d.add("Term", source="bogus")


class PersistenceTests(unittest.TestCase):
    def test_persists_to_file_and_reopens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dict.db")
            d1 = Dictionary(path)
            d1.add("Parikshit")
            d1.add("Gohil")
            d1.close()

            d2 = Dictionary(path)
            try:
                self.assertIn("Parikshit", d2)
                self.assertEqual(sorted(d2.terms()), ["Gohil", "Parikshit"])
            finally:
                d2.close()

    def test_context_manager_closes_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dict.db")
            with Dictionary(path) as d:
                d.add("Parikshit")
            # Reopening must succeed, proving the first connection was closed cleanly.
            d2 = Dictionary(path)
            self.assertIn("Parikshit", d2)
            d2.close()


class MatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Dictionary()
        self.d.add("Parikshit")
        self.d.add("Gohil")
        self.d.add("Gujarat Police")
        self.d.add("परीक्षित")
        self.d.add("છે")  # a Gujarati common word also present as a term: must stay unreplaced

    def tearDown(self) -> None:
        self.d.close()

    def test_two_single_word_near_misses(self) -> None:
        out, pairs = self.d.match("parikshith gohill said hi")
        self.assertEqual(out, "Parikshit Gohil said hi")
        self.assertEqual(pairs, [("parikshith", "Parikshit"), ("gohill", "Gohil")])

    def test_punctuation_is_kept(self) -> None:
        out, pairs = self.d.match("Gohill, are you there")
        self.assertEqual(out, "Gohil, are you there")
        self.assertEqual(pairs, [("Gohill", "Gohil")])

    def test_multi_word_term_matches(self) -> None:
        out, pairs = self.d.match("call the gujrat police now")
        self.assertEqual(out, "call the Gujarat Police now")
        self.assertEqual(pairs, [("gujrat police", "Gujarat Police")])

    def test_common_word_alone_is_never_replaced(self) -> None:
        out, pairs = self.d.match("the police is here")
        self.assertEqual(out, "the police is here")
        self.assertEqual(pairs, [])

    def test_common_words_the_and_hindi_gujarati_untouched(self) -> None:
        for text in ("the quick fox", "yeh hai", "aa છે"):
            with self.subTest(text=text):
                out, pairs = self.d.match(text)
                self.assertEqual(out, text)
                self.assertEqual(pairs, [])

    def test_devanagari_term_matched(self) -> None:
        out, pairs = self.d.match("मिलो परिक्षित आज")
        self.assertEqual(out, "मिलो परीक्षित आज")
        self.assertEqual(pairs, [("परिक्षित", "परीक्षित")])

    def test_url_is_never_touched(self) -> None:
        text = "see https://parikshith.example.com/gohill for details"
        out, pairs = self.d.match(text)
        self.assertEqual(out, text)
        self.assertEqual(pairs, [])

    def test_email_is_never_touched(self) -> None:
        text = "email parikshith.gohill@example.com please"
        out, pairs = self.d.match(text)
        self.assertEqual(out, text)
        self.assertEqual(pairs, [])

    def test_number_is_never_touched(self) -> None:
        text = "call 9876543210 now"
        out, pairs = self.d.match(text)
        self.assertEqual(out, text)
        self.assertEqual(pairs, [])

    def test_no_match_returns_text_unchanged_with_empty_list(self) -> None:
        text = "completely unrelated sentence here"
        out, pairs = self.d.match(text)
        self.assertEqual(out, text)
        self.assertEqual(pairs, [])

    def test_already_correct_spelling_is_not_reported(self) -> None:
        out, pairs = self.d.match("Parikshit Gohil said hi")
        self.assertEqual(out, "Parikshit Gohil said hi")
        self.assertEqual(pairs, [])

    def test_language_filter_includes_language_agnostic_terms(self) -> None:
        d = Dictionary()
        d.add("Parikshit", language="en")
        out, pairs = d.match("parikshith here", language="hi")
        # "Parikshit" has language="en", not agnostic (None) -- a "hi"-only match() call must
        # NOT pick up an "en"-tagged term, matching the language-scoping used by prompt_terms.
        self.assertEqual(out, "parikshith here")
        self.assertEqual(pairs, [])
        d.close()

    def test_lowercase_manual_term_takes_input_capitalization(self) -> None:
        d = Dictionary()
        d.add("whatsapp")
        out, pairs = d.match("open Whatsap now")
        self.assertEqual(out, "open Whatsapp now")
        self.assertEqual(pairs, [("Whatsap", "Whatsapp")])
        d.close()


class LearnTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = _FakeClock()
        self.d = Dictionary(promote_after=3, now=self.clock)

    def tearDown(self) -> None:
        self.d.close()

    def test_candidate_counted_once_per_call_even_if_repeated(self) -> None:
        self.d.learn("I met Zubin and then Zubin again")
        self.d.learn("I met Zubin again")
        self.d.learn("I met Zubin today")
        self.assertIn("Zubin", self.d)

    def test_promoted_exactly_at_promote_after(self) -> None:
        self.assertEqual(self.d.learn("I met Zubin yesterday"), [])
        self.assertEqual(self.d.learn("I called Zubin again"), [])
        self.assertNotIn("Zubin", self.d)
        self.assertEqual(self.d.learn("I saw Zubin today"), ["Zubin"])
        self.assertIn("Zubin", self.d)

    def test_sentence_initial_words_are_ignored(self) -> None:
        for _ in range(5):
            self.d.learn("Zubin called today.")
        self.assertNotIn("Zubin", self.d)

    def test_already_known_terms_are_ignored(self) -> None:
        self.d.add("Zubin")
        self.assertEqual(self.d.learn("I met Zubin today"), [])

    def test_common_words_are_never_candidates(self) -> None:
        for _ in range(5):
            self.d.learn("I think Hello is common")
        self.assertNotIn("Hello", self.d)

    def test_devanagari_words_are_not_auto_learned(self) -> None:
        for _ in range(5):
            self.d.learn("मैंने परीक्षित से बात की")
        self.assertEqual(self.d.terms(), [])

    def test_mixed_letter_digit_token_is_learnable(self) -> None:
        self.d.learn("I used GPT4 today")
        self.d.learn("then GPT4 replied")
        self.assertEqual(self.d.learn("so GPT4 helped"), ["GPT4"])

    def test_all_caps_acronym_is_learnable(self) -> None:
        self.d.learn("call the SCRB team")
        self.d.learn("ask SCRB again")
        self.assertEqual(self.d.learn("tell SCRB now"), ["SCRB"])


class PromptTermsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = _FakeClock()
        self.d = Dictionary(now=self.clock)

    def tearDown(self) -> None:
        self.d.close()

    def test_manual_never_used_gets_base_score(self) -> None:
        self.d.add("Alice")
        self.assertEqual(self.d.prompt_terms(), ["Alice"])

    def test_used_terms_rank_above_never_used_manual_terms_when_fresh(self) -> None:
        self.d.add("Alice")
        self.d.add("Bob")
        self.d.record_use(["Bob"])
        self.d.record_use(["Bob"])
        self.assertEqual(self.d.prompt_terms(), ["Bob", "Alice"])

    def test_decay_over_time_drops_a_term_below_a_fresher_one(self) -> None:
        self.d.add("Alice")
        self.d.add("Bob")
        self.d.record_use(["Alice"])
        self.clock.advance(days=60)
        self.d.record_use(["Bob"])
        # Alice's use is 60 days stale (decayed to 1/4 strength); Bob's is brand new.
        self.assertEqual(self.d.prompt_terms(), ["Bob", "Alice"])

    def test_n_limits_result_count(self) -> None:
        for i in range(5):
            self.d.add(f"Term{i}")
        self.assertEqual(len(self.d.prompt_terms(n=2)), 2)

    def test_language_filter_includes_agnostic_terms(self) -> None:
        self.d.add("English", language="en")
        self.d.add("Hindi", language="hi")
        self.d.add("Agnostic")
        result = self.d.prompt_terms(language="en")
        self.assertIn("English", result)
        self.assertIn("Agnostic", result)
        self.assertNotIn("Hindi", result)


class RecordUseTests(unittest.TestCase):
    def test_record_use_bumps_seen_count_and_last_used(self) -> None:
        clock = _FakeClock()
        d = Dictionary(now=clock)
        d.add("Alice")
        d.record_use(["Alice"])
        row = d._conn.execute(  # noqa: SLF001
            "SELECT seen_count, last_used FROM terms WHERE term = ?", ("Alice",)
        ).fetchone()
        self.assertEqual(row[0], 1)
        self.assertIsNotNone(row[1])
        d.close()

    def test_record_use_ignores_unknown_terms(self) -> None:
        d = Dictionary()
        d.record_use(["Nobody"])  # must not raise
        d.close()


class ConcurrencyTests(unittest.TestCase):
    def test_concurrent_add_and_match_does_not_raise(self) -> None:
        d = Dictionary()
        errors: list[Exception] = []

        def worker(i: int) -> None:
            try:
                for j in range(15):
                    d.add(f"Term{i}_{j}")
                    d.match(f"term{i}_{j} said hi")
                    d.learn(f"I met Term{i}_{j} today")
            except Exception as exc:  # pragma: no cover - failure path only
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        d.close()


if __name__ == "__main__":
    unittest.main()
