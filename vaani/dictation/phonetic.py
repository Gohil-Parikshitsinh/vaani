"""Sound-alike keys so "Parikshit" / "Parikshith" / "परीक्षित" / "પરીક્ષિત" can all match
the same dictionary entry, despite different Latin transliterations or scripts.

Why a hand-rolled key instead of a general phonetic algorithm (Soundex/Metaphone): those are
tuned for English surnames and do not know Indian-English spelling variants (th/dh/bh/kh/gh/ph)
or Devanagari/Gujarati script at all. This module is intentionally small and explicit instead.
"""
from __future__ import annotations

import difflib
import re
import unicodedata

# Devanagari block U+0900-U+097F; Gujarati U+0A80-U+0AFF is laid out at a fixed +0x180 offset
# from Devanagari for every character this module needs (consonants, independent vowels, matras,
# virama, nukta, anusvara, candrabindu, visarga). Rare archaic marks/letters outside that range
# (Vedic accents, Marwari/Nukta-extension letters, danda punctuation) are not covered: they do not
# appear in ordinary Hindi/Gujarati personal names, which is all Phase 1 needs.
_GUJARATI_OFFSET = 0x180
_DEVANAGARI_LO, _DEVANAGARI_HI = 0x0900, 0x097F
_GUJARATI_LO, _GUJARATI_HI = 0x0A80, 0x0AFF

# Consonant -> Latin consonant-skeleton letter(s). Devanagari only; Gujarati is normalized to
# Devanagari first. श/ष both become "sh" (two letters), so "parikshit" (Latin) and "परीक्षित"
# (Devanagari, क+्+ष -> "k"+"sh" once the virama is dropped) key identically without any special
# case for the क्ष ligature.
_CONSONANTS: dict[str, str] = {
    "क": "k", "ख": "k", "ग": "g", "घ": "g",
    "च": "ch", "ज": "j",
    "ट": "t", "त": "t", "ड": "d", "द": "d",
    "ण": "n", "न": "n",
    "प": "p", "फ": "f", "ब": "b", "भ": "b", "म": "m",
    "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
}

# Independent vowels (word-initial or standalone), mapped to one Latin vowel letter each. Vowel
# *signs* (matras) attached to a consonant carry no separate letter here -- see _strip_combining.
_INDEPENDENT_VOWELS: dict[str, str] = {
    "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u",
    "ऋ": "r", "ए": "e", "ऐ": "a", "ओ": "o", "औ": "a",
}

# Indian-English spelling variants, collapsed before keying so "Parikshit"/"Parikshith" and
# similar aspirated/unaspirated or transliteration-variant spellings key the same. "sh" and "ch"
# are deliberately NOT in this table: they are kept as the literal two-letter unit they already
# are (matching the Devanagari श/ष->"sh" and च->"ch" mapping above), not merged into anything else.
_DIGRAPHS: dict[str, str] = {
    "th": "t", "dh": "d", "bh": "b", "kh": "k", "gh": "g", "ph": "f", "ck": "k",
    "w": "v", "z": "j", "q": "k",
}
_DIGRAPH_RE = re.compile("|".join(sorted(_DIGRAPHS, key=len, reverse=True)))

_VOWELS = frozenset("aeiou")
_NON_LETTERS_RE = re.compile(r"[^a-z]+")
_REPEAT_RE = re.compile(r"(.)\1+")


def _is_indic(word: str) -> bool:
    return any(
        _DEVANAGARI_LO <= ord(ch) <= _DEVANAGARI_HI or _GUJARATI_LO <= ord(ch) <= _GUJARATI_HI
        for ch in word
    )


def _to_devanagari(ch: str) -> str:
    """Map a single Gujarati character to its Devanagari equivalent; pass through everything else."""
    cp = ord(ch)
    if _GUJARATI_LO <= cp <= _GUJARATI_HI:
        return chr(cp - _GUJARATI_OFFSET)
    return ch


def _latin_key(word: str) -> str:
    return _NON_LETTERS_RE.sub("", word.lower())


def _indic_key(word: str) -> str:
    parts: list[str] = []
    for raw in word:
        ch = _to_devanagari(raw)
        if ch in _CONSONANTS:
            parts.append(_CONSONANTS[ch])
        elif ch in _INDEPENDENT_VOWELS:
            parts.append(_INDEPENDENT_VOWELS[ch])
        elif unicodedata.category(ch).startswith("M"):
            continue  # matra, virama, nukta, anusvara, candrabindu, visarga: no separate letter
        # anything else (digits, punctuation, whitespace, other scripts): dropped
    return "".join(parts)


def _collapse_repeats(text: str) -> str:
    return _REPEAT_RE.sub(r"\1", text)


def _drop_vowels_except_first(text: str) -> str:
    """Keep the first character always; drop every later vowel. Consonants are never dropped."""
    if not text:
        return text
    return text[0] + "".join(ch for ch in text[1:] if ch not in _VOWELS)


def _reduce_once(text: str) -> str:
    """One pass of: collapse digraph spelling variants, collapse repeats, drop later vowels."""
    text = _DIGRAPH_RE.sub(lambda m: _DIGRAPHS[m.group(0)], text)
    text = _collapse_repeats(text)
    return _drop_vowels_except_first(text)


def phonetic_key(word: str) -> str:
    """A sound-alike key for `word`: equal keys mean "probably the same word".

    Works on a single script per call (Latin, or Devanagari/Gujarati); a word is routed to the
    Indic pipeline if it contains any Devanagari or Gujarati character, else the Latin pipeline.
    Empty or punctuation-only input yields "".

    Dropping vowels can bring two consonants together that were not adjacent in the original
    spelling (e.g. "Gohill" -> "ghl" once the vowels are gone, and "gh" is itself one of the
    digraph variants this function collapses). Reducing to a fixed point, rather than a single
    pass, keeps the key stable under re-keying (phonetic_key(phonetic_key(w)) == phonetic_key(w))
    instead of silently drifting on a second application.
    """
    text = _indic_key(word) if _is_indic(word) else _latin_key(word)
    previous = None
    while text != previous:
        previous = text
        text = _reduce_once(text)
    return text


def similarity(a: str, b: str) -> float:
    """difflib.SequenceMatcher ratio on casefolded strings, in [0, 1]."""
    return difflib.SequenceMatcher(None, a.casefold(), b.casefold()).ratio()
