"""Benchmark harness for Vaani's dictation pipeline.

Built during the overnight autonomous run, Phase 4 part A (2026-12-19): this package
will grow into the WER/CER + latency measurement harness (see docs/PLAN.md Phase 4 and
docs/prompts/P4-benchmark.md) -- a recorder that guides the owner through reading a
fixed sentence set into clips (4B), pure scoring/latency metrics (4C), a runner that
feeds recorded clips through the real dictation pipeline under different configs (4D),
and a report generator (4E). Tonight only adds the sentence set and this loader; no
WER/latency numbers exist yet anywhere in this codebase, and none should be invented --
every number that ever appears in README.md, docs/BENCHMARK.md or a resume must come
from the owner actually running this harness on his own machine.

`load_sentences()` is the one place that parses and validates `sentences.jsonl`, so 4B's
recorder and 4D's runner can both reuse it instead of re-parsing JSONL and re-deriving
the same invariants themselves.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Unicode blocks used to classify a sentence's script. Kept independent from
# `vaani.dictation.cleaner.detect_script` on purpose (see docs/DECISIONS.md, P4A):
# that function's "mixed when >20% of letters" rule is tuned for the post-processor's
# guardrails, whereas sentence-set validation needs a stricter, simpler yes/no check
# ("en" must be *only* Latin letters, "mixed" must contain *some* of each), so this
# module stays stdlib-only and does not import anything from `vaani`.
_DEVANAGARI_RANGE = (0x0900, 0x097F)
_GUJARATI_RANGE = (0x0A80, 0x0AFF)

_PREFIX_FOR_LANG = {"en": "en_", "hi": "hi_", "gu": "gu_", "mixed": "mixed_"}
_VALID_LANGS = tuple(_PREFIX_FOR_LANG)
_EXPECTED_PER_GROUP = 25

_DEFAULT_PATH = Path(__file__).resolve().parent / "sentences.jsonl"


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


def _script_matches_lang(lang: str, text: str) -> bool:
    has_latin, has_deva, has_guj = _script_flags(text)
    if lang == "en":
        return has_latin and not has_deva and not has_guj
    if lang == "hi":
        return has_deva and not has_latin and not has_guj
    if lang == "gu":
        return has_guj and not has_latin and not has_deva
    if lang == "mixed":
        # Simplifying rule (see docs/DECISIONS.md, P4A): "mixed" must literally contain
        # Latin letters together with Devanagari or Gujarati letters. This catches the
        # two cases the part file names explicitly (Hinglish written in Devanagari with
        # English words, and Gujarati with English words) without needing a vocabulary
        # list to recognize purely-romanized Hinglish/Gujlish as "mixed" too.
        return has_latin and (has_deva or has_guj)
    return False


def _validate(sentences: list[dict[str, Any]], source: str) -> None:
    """Raise ValueError, with a clear message, on the first invariant violation."""
    ids_seen: set[str] = set()
    texts_by_group: dict[str, set[str]] = {lang: set() for lang in _VALID_LANGS}
    counts: dict[str, int] = {lang: 0 for lang in _VALID_LANGS}

    for entry in sentences:
        if not isinstance(entry, dict):
            raise ValueError(f"{source}: every line must be a JSON object, got {entry!r}")

        entry_id = entry.get("id")
        lang = entry.get("lang")
        text = entry.get("text")
        tags = entry.get("tags")

        if not isinstance(entry_id, str) or not entry_id:
            raise ValueError(f"{source}: entry missing a non-empty string 'id': {entry!r}")
        if entry_id in ids_seen:
            raise ValueError(f"{source}: duplicate id {entry_id!r}")
        ids_seen.add(entry_id)

        if lang not in _VALID_LANGS:
            raise ValueError(
                f"{source}: {entry_id}: 'lang' must be one of {_VALID_LANGS}, got {lang!r}"
            )

        expected_prefix = _PREFIX_FOR_LANG[lang]
        if not entry_id.startswith(expected_prefix):
            raise ValueError(
                f"{source}: {entry_id}: id must start with {expected_prefix!r} for lang {lang!r}"
            )

        if not isinstance(text, str) or not text.strip():
            raise ValueError(
                f"{source}: {entry_id}: 'text' must be a non-empty, non-whitespace string"
            )

        if not isinstance(tags, list):
            raise ValueError(f"{source}: {entry_id}: 'tags' must be a list, got {tags!r}")

        if not _script_matches_lang(lang, text):
            raise ValueError(
                f"{source}: {entry_id}: text's script does not match declared lang "
                f"{lang!r}: {text!r}"
            )

        if text in texts_by_group[lang]:
            raise ValueError(f"{source}: duplicate text within group {lang!r}: {text!r}")
        texts_by_group[lang].add(text)

        counts[lang] += 1

    total_expected = len(_VALID_LANGS) * _EXPECTED_PER_GROUP
    if len(sentences) != total_expected:
        raise ValueError(
            f"{source}: expected {total_expected} sentences total, got {len(sentences)}"
        )

    for lang, count in counts.items():
        if count != _EXPECTED_PER_GROUP:
            raise ValueError(
                f"{source}: expected {_EXPECTED_PER_GROUP} sentences for lang {lang!r}, "
                f"got {count}"
            )


def load_sentences(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load, validate and return the benchmark sentence set as a list of dicts.

    `path` defaults to `sentences.jsonl` next to this module. Each line is one JSON
    object with `id`, `lang`, `text` and `tags`. Raises ValueError with a clear message
    if any invariant is violated (duplicate/malformed id, wrong group size, script/lang
    mismatch, empty text, duplicate text within a group, non-list tags) so callers never
    have to re-derive these checks themselves.
    """
    file_path = Path(path) if path is not None else _DEFAULT_PATH
    text = file_path.read_text(encoding="utf-8")

    sentences: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{file_path}:{line_no}: invalid JSON ({exc})") from exc
        sentences.append(entry)

    _validate(sentences, str(file_path))
    return sentences
