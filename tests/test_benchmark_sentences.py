"""Tests for benchmark/sentences.jsonl and benchmark.load_sentences().

These are the invariants 4B's recorder and 4D's runner will both rely on: exactly 100
sentences, 25 per language group, ids matching their group's prefix, scripts matching
the declared language, and no empty or duplicate text.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from benchmark import load_sentences

_SENTENCES_PATH = Path(__file__).resolve().parent.parent / "benchmark" / "sentences.jsonl"

_DEVANAGARI_RANGE = (0x0900, 0x097F)
_GUJARATI_RANGE = (0x0A80, 0x0AFF)

_EXPECTED_GROUPS = {"en": "en_", "hi": "hi_", "gu": "gu_", "mixed": "mixed_"}
_EXPECTED_PER_GROUP = 25


def _script_flags(text: str) -> tuple[bool, bool, bool]:
    """Return (has_latin, has_devanagari, has_gujarati) among the letters of `text`."""
    has_latin = has_deva = has_guj = False
    for ch in text:
        if not ch.isalpha():
            continue
        cp = ord(ch)
        if _DEVANAGARI_RANGE[0] <= cp <= _DEVANAGARI_RANGE[1]:
            has_deva = True
        elif _GUJARATI_RANGE[0] <= cp <= _GUJARATI_RANGE[1]:
            has_guj = True
        elif ch.isascii():
            has_latin = True
    return has_latin, has_deva, has_guj


class LoadSentencesTests(unittest.TestCase):
    """Behavior of load_sentences() itself: default path, counts, validation errors."""

    def test_default_path_loads_100_entries(self) -> None:
        sentences = load_sentences()
        self.assertEqual(len(sentences), 100)

    def test_explicit_path_works(self) -> None:
        sentences = load_sentences(_SENTENCES_PATH)
        self.assertEqual(len(sentences), 100)

    def test_accepts_str_path(self) -> None:
        sentences = load_sentences(str(_SENTENCES_PATH))
        self.assertEqual(len(sentences), 100)

    def test_every_entry_is_a_dict_with_expected_keys(self) -> None:
        for entry in load_sentences():
            self.assertIsInstance(entry, dict)
            for key in ("id", "lang", "text", "tags"):
                self.assertIn(key, entry)

    def _write_jsonl(self, tmp_path: Path, lines: list[str]) -> Path:
        path = tmp_path / "bad.jsonl"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_raises_on_duplicate_id(self) -> None:
        good = load_sentences()
        lines = [json.dumps(e, ensure_ascii=False) for e in good]
        # Duplicate the first line's id onto the second entry.
        first = json.loads(lines[0])
        second = json.loads(lines[1])
        second["id"] = first["id"]
        lines[1] = json.dumps(second, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_jsonl(Path(tmp), lines)
            with self.assertRaises(ValueError):
                load_sentences(path)

    def test_raises_on_wrong_group_size(self) -> None:
        good = load_sentences()
        lines = [json.dumps(e, ensure_ascii=False) for e in good[:-1]]  # drop one entry
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_jsonl(Path(tmp), lines)
            with self.assertRaises(ValueError):
                load_sentences(path)

    def test_raises_on_empty_text(self) -> None:
        good = load_sentences()
        lines = [json.dumps(e, ensure_ascii=False) for e in good]
        entry = json.loads(lines[0])
        entry["text"] = "   "
        lines[0] = json.dumps(entry, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_jsonl(Path(tmp), lines)
            with self.assertRaises(ValueError):
                load_sentences(path)

    def test_raises_on_script_lang_mismatch(self) -> None:
        good = load_sentences()
        lines = [json.dumps(e, ensure_ascii=False) for e in good]
        entry = json.loads(lines[0])  # an "en" entry
        entry["text"] = "यह अंग्रेज़ी नहीं है"
        lines[0] = json.dumps(entry, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_jsonl(Path(tmp), lines)
            with self.assertRaises(ValueError):
                load_sentences(path)

    def test_raises_on_bad_id_prefix(self) -> None:
        good = load_sentences()
        lines = [json.dumps(e, ensure_ascii=False) for e in good]
        entry = json.loads(lines[0])  # an "en" entry
        entry["id"] = "hi_999"
        lines[0] = json.dumps(entry, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_jsonl(Path(tmp), lines)
            with self.assertRaises(ValueError):
                load_sentences(path)

    def test_raises_on_non_list_tags(self) -> None:
        good = load_sentences()
        lines = [json.dumps(e, ensure_ascii=False) for e in good]
        entry = json.loads(lines[0])
        entry["tags"] = "numbers"
        lines[0] = json.dumps(entry, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_jsonl(Path(tmp), lines)
            with self.assertRaises(ValueError):
                load_sentences(path)

    def test_raises_on_duplicate_text_within_group(self) -> None:
        good = load_sentences()
        lines = [json.dumps(e, ensure_ascii=False) for e in good]
        first_en = json.loads(lines[0])
        second_en = json.loads(lines[1])
        second_en["text"] = first_en["text"]
        lines[1] = json.dumps(second_en, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_jsonl(Path(tmp), lines)
            with self.assertRaises(ValueError):
                load_sentences(path)

    def test_raises_on_missing_file(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_sentences("/nonexistent/path/to/sentences.jsonl")

    def test_raises_on_invalid_json_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_jsonl(Path(tmp), ["{not json"])
            with self.assertRaises(ValueError):
                load_sentences(path)


class SentenceSetInvariantTests(unittest.TestCase):
    """Direct checks against the shipped benchmark/sentences.jsonl, per the P4A spec."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.sentences = load_sentences()

    def test_exactly_100_entries(self) -> None:
        self.assertEqual(len(self.sentences), 100)

    def test_exactly_100_unique_ids(self) -> None:
        ids = [e["id"] for e in self.sentences]
        self.assertEqual(len(ids), 100)
        self.assertEqual(len(set(ids)), 100)

    def test_exactly_25_per_language_group(self) -> None:
        counts: dict[str, int] = {}
        for entry in self.sentences:
            counts[entry["lang"]] = counts.get(entry["lang"], 0) + 1
        self.assertEqual(counts, {lang: _EXPECTED_PER_GROUP for lang in _EXPECTED_GROUPS})

    def test_ids_use_the_right_prefix_for_their_group(self) -> None:
        for entry in self.sentences:
            prefix = _EXPECTED_GROUPS[entry["lang"]]
            self.assertTrue(
                entry["id"].startswith(prefix),
                msg=f"{entry['id']!r} does not start with {prefix!r} for lang {entry['lang']!r}",
            )

    def test_no_empty_or_whitespace_only_text(self) -> None:
        for entry in self.sentences:
            self.assertIsInstance(entry["text"], str)
            self.assertNotEqual(entry["text"].strip(), "")

    def test_no_duplicate_text_within_a_group(self) -> None:
        by_group: dict[str, set[str]] = {lang: set() for lang in _EXPECTED_GROUPS}
        for entry in self.sentences:
            group = by_group[entry["lang"]]
            self.assertNotIn(
                entry["text"], group, msg=f"duplicate text within {entry['lang']!r}: {entry['text']!r}"
            )
            group.add(entry["text"])

    def test_every_tags_value_is_a_list(self) -> None:
        for entry in self.sentences:
            self.assertIsInstance(entry["tags"], list)
            for tag in entry["tags"]:
                self.assertIsInstance(tag, str)

    def test_en_group_is_pure_latin_script(self) -> None:
        for entry in self.sentences:
            if entry["lang"] != "en":
                continue
            has_latin, has_deva, has_guj = _script_flags(entry["text"])
            self.assertTrue(has_latin, msg=entry["id"])
            self.assertFalse(has_deva, msg=entry["id"])
            self.assertFalse(has_guj, msg=entry["id"])

    def test_hi_group_is_pure_devanagari_script(self) -> None:
        for entry in self.sentences:
            if entry["lang"] != "hi":
                continue
            has_latin, has_deva, has_guj = _script_flags(entry["text"])
            self.assertTrue(has_deva, msg=entry["id"])
            self.assertFalse(has_latin, msg=entry["id"])
            self.assertFalse(has_guj, msg=entry["id"])

    def test_gu_group_is_pure_gujarati_script(self) -> None:
        for entry in self.sentences:
            if entry["lang"] != "gu":
                continue
            has_latin, has_deva, has_guj = _script_flags(entry["text"])
            self.assertTrue(has_guj, msg=entry["id"])
            self.assertFalse(has_latin, msg=entry["id"])
            self.assertFalse(has_deva, msg=entry["id"])

    def test_mixed_group_actually_looks_mixed(self) -> None:
        # Per docs/DECISIONS.md (P4A): "mixed" must contain Latin letters together with
        # Devanagari or Gujarati letters.
        for entry in self.sentences:
            if entry["lang"] != "mixed":
                continue
            has_latin, has_deva, has_guj = _script_flags(entry["text"])
            self.assertTrue(has_latin, msg=f"{entry['id']}: expected some Latin letters")
            self.assertTrue(
                has_deva or has_guj,
                msg=f"{entry['id']}: expected some Devanagari or Gujarati letters",
            )

    def test_tag_coverage_present_across_whole_set(self) -> None:
        # Not every sentence needs every tag, but the set as a whole should cover the
        # scenarios the spec calls out: numbers, dates/times, names, questions, self
        # -corrections.
        all_tags: set[str] = set()
        for entry in self.sentences:
            all_tags.update(entry["tags"])
        for expected in ("numbers", "dates", "times", "names", "question", "self_correction"):
            self.assertIn(expected, all_tags)

    def test_each_group_has_at_least_one_self_correction(self) -> None:
        by_group: dict[str, int] = {lang: 0 for lang in _EXPECTED_GROUPS}
        for entry in self.sentences:
            if "self_correction" in entry["tags"]:
                by_group[entry["lang"]] += 1
        for lang, count in by_group.items():
            self.assertGreaterEqual(count, 1, msg=f"no self_correction sentence for {lang!r}")

    def test_each_group_has_at_least_one_question(self) -> None:
        by_group: dict[str, int] = {lang: 0 for lang in _EXPECTED_GROUPS}
        for entry in self.sentences:
            if "question" in entry["tags"]:
                by_group[entry["lang"]] += 1
        for lang, count in by_group.items():
            self.assertGreaterEqual(count, 1, msg=f"no question sentence for {lang!r}")


if __name__ == "__main__":
    unittest.main()
