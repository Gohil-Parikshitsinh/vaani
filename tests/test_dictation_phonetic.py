"""Tests for vaani.dictation.phonetic: sound-alike keys across Latin/Devanagari/Gujarati."""
from __future__ import annotations

import unittest

from vaani.dictation.phonetic import phonetic_key, similarity

# Every Devanagari consonant this module maps, paired with its Gujarati equivalent (offset +0x180).
_DEVANAGARI_CONSONANTS = "कखगघचजटतडदणनपफबभमयरलळवशषसह"
_GUJARATI_OFFSET = 0x180


class PhoneticKeyExampleTests(unittest.TestCase):
    """The exact equalities/inequalities called out in docs/prompts/1D-dictionary.md."""

    def test_parikshit_variants_match(self) -> None:
        key = phonetic_key("Parikshit")
        self.assertEqual(key, phonetic_key("Parikshith"))
        self.assertEqual(key, phonetic_key("परीक्षित"))
        self.assertEqual(key, phonetic_key("પરીક્ષિત"))

    def test_gohil_variants_match(self) -> None:
        key = phonetic_key("Gohil")
        self.assertEqual(key, phonetic_key("Gohill"))
        self.assertEqual(key, phonetic_key("गोहिल"))

    def test_vaani_variants_match(self) -> None:
        key = phonetic_key("Vaani")
        self.assertEqual(key, phonetic_key("Vani"))
        self.assertEqual(key, phonetic_key("वाणी"))

    def test_ahmedabad_and_allahabad_do_not_match(self) -> None:
        self.assertNotEqual(phonetic_key("Ahmedabad"), phonetic_key("Allahabad"))


class PhoneticKeyLatinRulesTests(unittest.TestCase):
    def test_case_insensitive(self) -> None:
        self.assertEqual(phonetic_key("PARIKSHIT"), phonetic_key("parikshit"))

    def test_digraph_variants_collapse(self) -> None:
        # th/dh/bh/kh/gh/ph are Indian-English aspirate spelling variants of the same sound.
        self.assertEqual(phonetic_key("Rath"), phonetic_key("Rat"))
        self.assertEqual(phonetic_key("Madhu"), phonetic_key("Madu"))

    def test_w_z_q_ck_variants_collapse(self) -> None:
        self.assertEqual(phonetic_key("Wani"), phonetic_key("Vani"))
        self.assertEqual(phonetic_key("Zubin"), phonetic_key("Jubin"))
        self.assertEqual(phonetic_key("Nick"), phonetic_key("Nik"))

    def test_sh_and_ch_are_kept_as_one_unit(self) -> None:
        # "sh" must not be split or merged into the kh/gh rules; Shyam != Syam and != Cham.
        self.assertNotEqual(phonetic_key("Shyam"), phonetic_key("Syam"))
        self.assertNotEqual(phonetic_key("Shyam"), phonetic_key("Cham"))

    def test_repeated_letters_collapse(self) -> None:
        self.assertEqual(phonetic_key("Gohill"), phonetic_key("Gohil"))
        self.assertEqual(phonetic_key("Vaani"), phonetic_key("Vani"))

    def test_vowels_dropped_except_first_letter(self) -> None:
        # First letter is a consonant: every vowel is dropped.
        self.assertEqual(phonetic_key("parikshit"), "prksht")
        # First letter is a vowel: it survives, later vowels do not.
        self.assertEqual(phonetic_key("Amit"), phonetic_key("Amt"))
        self.assertTrue(phonetic_key("Amit").startswith("a"))


class PhoneticKeyIndicRulesTests(unittest.TestCase):
    def test_every_mapped_consonant_matches_gujarati_equivalent(self) -> None:
        for dev in _DEVANAGARI_CONSONANTS:
            guj = chr(ord(dev) + _GUJARATI_OFFSET)
            with self.subTest(consonant=dev):
                self.assertEqual(phonetic_key(dev), phonetic_key(guj))

    def test_ksha_ligature_matches_latin_ksh(self) -> None:
        self.assertEqual(phonetic_key("क्ष"), "ksh")
        self.assertEqual(phonetic_key("ક્ષ"), "ksh")

    def test_matras_and_virama_carry_no_separate_vowel(self) -> None:
        # मित and मीत differ only by a long-vowel matra; both reduce to the same consonant key.
        self.assertEqual(phonetic_key("मित"), phonetic_key("मीत"))

    def test_independent_vowel_at_start_is_kept(self) -> None:
        self.assertTrue(phonetic_key("अमित").startswith("a"))


class PhoneticKeyEdgeCaseTests(unittest.TestCase):
    def test_empty_input(self) -> None:
        self.assertEqual(phonetic_key(""), "")

    def test_punctuation_only_input(self) -> None:
        self.assertEqual(phonetic_key("..."), "")
        self.assertEqual(phonetic_key("---,,,"), "")

    def test_idempotence(self) -> None:
        for word in ("Parikshit", "परीक्षित", "Gohill", "", "...", "123", "Vaani"):
            key = phonetic_key(word)
            with self.subTest(word=word):
                self.assertEqual(phonetic_key(key), key)


class SimilarityTests(unittest.TestCase):
    def test_identical_strings_score_one(self) -> None:
        self.assertEqual(similarity("hello", "hello"), 1.0)

    def test_case_insensitive(self) -> None:
        self.assertEqual(similarity("Hello", "hello"), 1.0)

    def test_completely_different_strings_score_low(self) -> None:
        self.assertLess(similarity("hello", "xyzzy"), 0.3)

    def test_near_miss_spelling_scores_high(self) -> None:
        self.assertGreaterEqual(similarity("parikshith", "parikshit"), 0.88)


if __name__ == "__main__":
    unittest.main()
