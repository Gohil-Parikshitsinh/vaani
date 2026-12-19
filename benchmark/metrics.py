"""Pure scoring and latency metrics for the benchmark harness (overnight run, Phase 4
part C, 2026-12-19).

Everything here is stdlib-only (no `jiwer`, no numpy) and has no I/O, no Windows/audio/
model imports, and no dependency on `vaani.dictation` or `vaani.desktop` -- it only
turns (reference, hypothesis) text pairs and latency-number lists into scores, so 4D's
runner can call it on real transcripts and this module itself stays fully unit-testable
on Linux. No WER/CER/latency number from this module may be invented or guessed when
reported to the owner -- it only computes what it is given.

Two things this module gets right on purpose (see docs/DECISIONS.md for the "P4C"
entries and docs/OVERNIGHT_LOG.md's P3/P4A notes for the same underlying lesson):

- `normalize_for_scoring()` removes punctuation by Unicode *general category* (anything
  starting with "P": Po, Pd, Ps, Pe, Pc, Pi, Pf), never by a `\\w`/`\\W`-style regex.
  Python's `\\w` excludes Unicode category Mn/Mc (combining marks), and Devanagari/
  Gujarati vowel signs (matras) and the anusvara/candrabindu/virama are exactly that
  category -- they are the last part of extremely common words ("है", "बजे", "ઓછું",
  ...), not punctuation. A `\\W`-based "strip everything that isn't a word character"
  approach would silently delete those marks, corrupting the text being scored. Using
  `unicodedata.category()` keeps every letter and every combining mark, strips only
  real punctuation (which includes the Devanagari danda `।` and double danda `॥`: both
  are Unicode category Po, so no special-casing is needed for them).
- Corpus-level WER/CER aggregation is the sum of errors over all clips divided by the
  sum of reference lengths over all clips (`aggregate()`), never the mean of each
  clip's own rate -- these are mathematically different whenever clips have different
  lengths, and only the former is the standard, correct corpus-level WER/CER.
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Sequence

# ---------------------------------------------------------------------------
# normalize_for_scoring
# ---------------------------------------------------------------------------

# Devanagari digits U+0966 (DEVANAGARI DIGIT ZERO) .. U+096F (DEVANAGARI DIGIT NINE),
# and Gujarati digits U+0AE6 (GUJARATI DIGIT ZERO) .. U+0AEF (GUJARATI DIGIT NINE), both
# Unicode category Nd ("decimal digit") in the same zero-to-nine order as ASCII, so a
# straight positional mapping is correct and does not need `unicodedata.digit()` at
# normalization time (verified once, here, against `unicodedata`):
_DEVANAGARI_DIGITS = "०१२३४५६७८९"
_GUJARATI_DIGITS = "૦૧૨૩૪૫૬૭૮૯"
assert len(_DEVANAGARI_DIGITS) == 10 and len(_GUJARATI_DIGITS) == 10
_DIGIT_MAP: dict[str, str] = {}
for _i, _ch in enumerate(_DEVANAGARI_DIGITS):
    _DIGIT_MAP[_ch] = str(_i)
for _i, _ch in enumerate(_GUJARATI_DIGITS):
    _DIGIT_MAP[_ch] = str(_i)
del _i, _ch

# A small, explicit, DOCUMENTED set of spelling variants normalized away for SCORING
# ONLY (never applied to real dictation output -- this file only ever touches copies of
# text used to compute a metric). Deliberately kept short: British/American English
# spelling pairs that plausibly differ between a benchmark sentence's reference text and
# what Whisper transcribes, plus one very common casual spelling. This is NOT a spell
# checker and is not meant to grow into one -- add to it only for a concrete case seen in
# real benchmark output, not speculatively. Keys and values are matched post-lowercasing,
# whole word only (space-separated tokens), key -> canonical value.
SPELLING_VARIANTS: dict[str, str] = {
    "colour": "color",
    "favour": "favor",
    "favourite": "favorite",
    "organise": "organize",
    "organisation": "organization",
    "realise": "realize",
    "recognise": "recognize",
    "ok": "okay",
}


def _strip_punctuation(text: str) -> str:
    """Remove characters whose Unicode general category is Punctuation (P*).

    This includes the Devanagari danda `।` (U+0964) and double danda `॥` (U+0965),
    both category Po, with no special-casing needed. It does NOT touch combining marks
    (category Mn/Mc) -- see the module docstring for why that distinction matters.
    """
    return "".join(ch for ch in text if not unicodedata.category(ch).startswith("P"))


def _map_digits(text: str) -> str:
    return "".join(_DIGIT_MAP.get(ch, ch) for ch in text)


def _collapse_whitespace(text: str) -> str:
    return " ".join(text.split())


def normalize_for_scoring(text: str, *, apply_variants: bool = True) -> str:
    """Normalize `text` for WER/CER comparison.

    Steps, in order: Unicode NFC; map Devanagari/Gujarati digits to ASCII; lowercase
    (a no-op on Devanagari/Gujarati, which have no case); strip punctuation by Unicode
    category (including `।`/`॥`); collapse whitespace; optionally map a small set of
    documented spelling variants (`SPELLING_VARIANTS`), word by word.

    This is for SCORING only. It must never be used to alter real dictation output.
    """
    text = unicodedata.normalize("NFC", text)
    text = _map_digits(text)
    text = text.lower()
    text = _strip_punctuation(text)
    text = _collapse_whitespace(text)
    if apply_variants and text:
        words = [SPELLING_VARIANTS.get(w, w) for w in text.split(" ")]
        text = " ".join(words)
    return text


# ---------------------------------------------------------------------------
# edit distance (own Levenshtein DP implementation -- no jiwer, no new dependency)
# ---------------------------------------------------------------------------


def _edit_counts(ref: Sequence[object], hyp: Sequence[object]) -> tuple[int, int, int]:
    """Classic Levenshtein dynamic-programming edit distance between two token
    sequences (words or characters), with equal cost 1 for substitution, deletion and
    insertion. Returns (substitutions, deletions, insertions) from one canonical
    backtrace through the DP table (match/substitution preferred over an insertion+
    deletion pair when costs tie, then deletion before insertion) -- the same
    convention standard WER/CER tools use, so sub+del+ins always equals the DP table's
    final edit distance exactly.
    """
    n, m = len(ref), len(hyp)
    # dp[i][j] = edit distance between ref[:i] and hyp[:j]
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = i
    for j in range(1, m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        ref_i = ref[i - 1]
        for j in range(1, m + 1):
            if ref_i == hyp[j - 1]:
                dp[i][j] = dp[i - 1][j - 1]
            else:
                dp[i][j] = 1 + min(dp[i - 1][j - 1], dp[i - 1][j], dp[i][j - 1])

    substitutions = deletions = insertions = 0
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and ref[i - 1] == hyp[j - 1] and dp[i][j] == dp[i - 1][j - 1]:
            i -= 1
            j -= 1  # exact match, no error
        elif i > 0 and j > 0 and dp[i][j] == dp[i - 1][j - 1] + 1:
            substitutions += 1
            i -= 1
            j -= 1
        elif i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            deletions += 1
            i -= 1
        elif j > 0 and dp[i][j] == dp[i][j - 1] + 1:
            insertions += 1
            j -= 1
        else:  # pragma: no cover - defensive, the DP table always allows one of the above
            raise AssertionError("inconsistent edit-distance DP table")
    return substitutions, deletions, insertions


@dataclass(frozen=True)
class EditResult:
    """Substitution/deletion/insertion counts for one WER or CER comparison (or a
    corpus-level sum of several, from `aggregate()`), plus the reference length they
    are measured against.
    """

    substitutions: int
    deletions: int
    insertions: int
    ref_length: int

    @property
    def errors(self) -> int:
        return self.substitutions + self.deletions + self.insertions

    @property
    def rate(self) -> float:
        """errors / ref_length. If `ref_length` is 0 (empty reference): 0.0 when there
        are also no errors (both ref and hyp normalize to nothing), else `float("inf")`
        (an error rate against zero reference units is mathematically undefined; `inf`
        makes that visible instead of raising or silently returning 0.0).
        """
        if self.ref_length == 0:
            return 0.0 if self.errors == 0 else float("inf")
        return self.errors / self.ref_length


def aggregate(results: Iterable[EditResult]) -> EditResult:
    """Corpus-level aggregation: sum substitutions/deletions/insertions/ref_length
    across all `results` and return one `EditResult` whose `.rate` is therefore
    (sum of errors) / (sum of reference lengths) -- NOT the mean of each result's own
    `.rate`. These differ whenever the inputs have different reference lengths; this
    function always computes the former, which is the standard corpus-level WER/CER.
    """
    results = list(results)
    return EditResult(
        substitutions=sum(r.substitutions for r in results),
        deletions=sum(r.deletions for r in results),
        insertions=sum(r.insertions for r in results),
        ref_length=sum(r.ref_length for r in results),
    )


def wer(ref: str, hyp: str, *, apply_variants: bool = True) -> EditResult:
    """Word error rate between `ref` and `hyp`, after `normalize_for_scoring()`.
    Tokenizes on whitespace after normalization (never on a `\\b`-style regex -- see
    the module docstring)."""
    ref_tokens = normalize_for_scoring(ref, apply_variants=apply_variants).split()
    hyp_tokens = normalize_for_scoring(hyp, apply_variants=apply_variants).split()
    s, d, i = _edit_counts(ref_tokens, hyp_tokens)
    return EditResult(s, d, i, len(ref_tokens))


def cer(ref: str, hyp: str, *, apply_variants: bool = True) -> EditResult:
    """Character error rate between `ref` and `hyp`, after `normalize_for_scoring()`.
    Operates on the normalized string's Unicode code points, one at a time, including
    the space between words as a character -- so a missing/extra word boundary also
    counts. Devanagari/Gujarati combining marks (matras, anusvara, virama, ...) are
    never precomposed away by NFC (there is no single code point for most base+matra
    combinations) and are never stripped by normalization (they are not punctuation),
    so each one is its own character position here, exactly as it is in the text --
    they are not double-counted or dropped.
    """
    ref_chars = list(normalize_for_scoring(ref, apply_variants=apply_variants))
    hyp_chars = list(normalize_for_scoring(hyp, apply_variants=apply_variants))
    s, d, i = _edit_counts(ref_chars, hyp_chars)
    return EditResult(s, d, i, len(ref_chars))


def corpus_wer(pairs: Sequence[tuple[str, str]], *, apply_variants: bool = True) -> EditResult:
    """WER aggregated (sum of errors / sum of reference words) over `pairs` of
    (reference, hypothesis) strings, one pair per clip."""
    return aggregate(wer(ref, hyp, apply_variants=apply_variants) for ref, hyp in pairs)


def corpus_cer(pairs: Sequence[tuple[str, str]], *, apply_variants: bool = True) -> EditResult:
    """CER aggregated (sum of errors / sum of reference characters) over `pairs` of
    (reference, hypothesis) strings, one pair per clip."""
    return aggregate(cer(ref, hyp, apply_variants=apply_variants) for ref, hyp in pairs)


# ---------------------------------------------------------------------------
# latency stats
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LatencyStats:
    p50: float
    p90: float
    p95: float
    max: float


def _percentile(sorted_values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile: the smallest value such that at least `pct` percent of
    the (sorted) values are <= it. Chosen over linear interpolation because it always
    returns an actually-observed latency value (simpler to reason about for a benchmark
    report, and the standard method used by many latency-reporting tools); documented
    in docs/DECISIONS.md since the spec did not name a specific method.
    """
    n = len(sorted_values)
    rank = math.ceil(pct / 100 * n)
    rank = min(max(rank, 1), n)
    return sorted_values[rank - 1]


def latency_stats(values_ms: Sequence[float]) -> LatencyStats:
    """p50/p90/p95/max over a list of latency numbers (milliseconds). Raises
    `ValueError` on an empty list (no meaningful percentile exists)."""
    if not values_ms:
        raise ValueError("latency_stats() requires at least one value")
    values = sorted(values_ms)
    return LatencyStats(
        p50=_percentile(values, 50),
        p90=_percentile(values, 90),
        p95=_percentile(values, 95),
        max=values[-1],
    )


def real_time_factor(processing_time: float, audio_duration: float) -> float:
    """processing_time / audio_duration (same time unit for both, e.g. seconds).
    RTF < 1.0 means processing is faster than real time. Raises `ValueError` if
    `audio_duration` is not strictly positive (undefined otherwise)."""
    if audio_duration <= 0:
        raise ValueError("real_time_factor() requires audio_duration > 0")
    return processing_time / audio_duration
