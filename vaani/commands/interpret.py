"""Rule-based classifier for spoken voice-edit instructions (Phase 3B).

Turns an instruction such as "make this more formal", "इसे छोटा करो" or "આને અંગ્રેજીમાં કરો"
into a `Command(kind, params)` the transformer (`transform.py`) can act on, using keyword
matching in English, Hindi (Devanagari and romanized) and Gujarati -- no model call, so it
is instant and fully offline.

Lesson carried over from Phase 1C (`vaani/dictation/cleaner.py`): Python's `\\b` regex
boundary treats Devanagari/Gujarati combining vowel signs and anusvara (Unicode category
Mn) as non-word characters, so a plain `\\b` after a word ending in one of those marks
never matches. `_kw()` below builds a boundary against the whole Devanagari/Gujarati block
instead (same approach as `cleaner.py`'s `_b()`), so Indic keywords are matched as whole
words regardless of which character they end in.

`interpret()` never raises: anything that does not match a known kind, or that raises
while being matched, falls back to `CUSTOM` with the original instruction text so it can
still be forwarded to the LLM verbatim.
"""
from __future__ import annotations

import dataclasses
import re
import unicodedata
from enum import Enum


class CommandKind(str, Enum):
    """What kind of edit the user asked for."""

    REWRITE = "rewrite"
    SHORTEN = "shorten"
    EXPAND = "expand"
    FIX_GRAMMAR = "fix_grammar"
    TRANSLATE = "translate"
    SUMMARIZE = "summarize"
    BULLETS = "bullets"
    CUSTOM = "custom"


@dataclasses.dataclass(frozen=True)
class Command:
    """One parsed instruction: `kind` plus whatever parameters that kind needs.

    REWRITE: params={"tone": "formal"|"casual"|"friendly"|"professional"|"simpler"}
    TRANSLATE: params={"target": "en"|"hi"|"gu"|"hi-roman"}
    SUMMARIZE: params={} or params={"n": int, "unit": "lines"|"sentences"|"words"}
    SHORTEN, EXPAND, FIX_GRAMMAR, BULLETS: params={}
    CUSTOM: params={"instruction": <original text>}
    """

    kind: CommandKind
    params: dict[str, object] = dataclasses.field(default_factory=dict)


# ---------------------------------------------------------------------------
# Word-boundary helper (see module docstring for why a plain \b is not enough)
# ---------------------------------------------------------------------------

_WORD_EXT_CLASS = r"[\w\u0900-\u097F\u0A80-\u0AFF]"
_LEFT_BOUND = rf"(?<!{_WORD_EXT_CLASS})"
_RIGHT_BOUND = rf"(?!{_WORD_EXT_CLASS})"


def _kw(phrase: str) -> str:
    """Word-boundary-safe match for one literal keyword/phrase."""
    return f"{_LEFT_BOUND}(?:{re.escape(phrase)}){_RIGHT_BOUND}"


def _any_kw(phrases: list[str]) -> re.Pattern[str]:
    longest_first = sorted(phrases, key=len, reverse=True)
    inner = "|".join(re.escape(p) for p in longest_first)
    return re.compile(f"{_LEFT_BOUND}(?:{inner}){_RIGHT_BOUND}", re.IGNORECASE)


def _contains_any(text: str, phrases: list[str]) -> bool:
    return _any_kw(phrases).search(text) is not None


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# Keyword tables, per kind
# ---------------------------------------------------------------------------

_TRANSLATE_KEYWORDS = [
    "translate", "translation",
    "अनुवाद", "ट्रांसलेट", "अनुवाद करो", "अनुवाद कर दो",
    "ભાષાંતર", "અનુવાદ", "ટ્રાન્સલેટ",
]

# Checked before the plain-language keywords below, since "romanized hindi"/"hinglish"
# contains "hindi" too and must not be classified as plain Devanagari Hindi.
_ROMAN_HINDI_KEYWORDS = [
    "roman hindi", "romanized hindi", "hinglish", "roman script",
    "रोमन हिंदी", "रोमन में", "हिंग्लिश",
]
# Each language's name is spelled out in all three scripts, since a Hindi speaker may say
# "Gujarati" in Devanagari and a Gujarati speaker may say "Hindi" in Gujarati script, and
# Gujarati often attaches a postposition straight onto the word with no space ("હિંદીમાં",
# "ગુજરાતીમાં") rather than as a separate token -- those attached forms are listed
# explicitly rather than generalizing postposition-stripping for just two words.
_HINDI_KEYWORDS = ["hindi", "हिंदी", "हिन्दी", "હિંદી", "હિંદીમાં", "હિન્દી", "હિન્દીમાં"]
_GUJARATI_KEYWORDS = ["gujarati", "ગુજરાતી", "गुजराती", "गुजरातीमें"]
_ENGLISH_KEYWORDS = ["english", "अंग्रेजी", "अंग्रेज़ी", "અંગ્રેજી", "અંગ્રેજીમાં"]

_BULLETS_KEYWORDS = [
    "bullet points", "bullet point", "bullets", "bullet list", "as bullets",
    "बुलेट पॉइंट", "बुलेट पॉइंट्स", "बिंदुओं में", "बिंदु बनाओ",
    "બુલેટ પોઈન્ટ", "મુદ્દાઓમાં", "મુદ્દા બનાવો",
]

_SUMMARIZE_KEYWORDS = [
    "summarize", "summarise", "summary", "sum up", "sum it up", "tl;dr",
    "सारांश", "संक्षेप", "संक्षेप में बताओ", "खुलासा",
    "સારાંશ", "ટૂંકસાર", "ટૂંકમાં કહો",
]

_SHORTEN_KEYWORDS = [
    "shorten", "make it shorter", "make this shorter", "shorter", "trim this",
    "trim it", "be more concise", "more concise", "to the point", "cut this down",
    "छोटा करो", "छोटा कर दो", "संक्षिप्त करो", "संक्षिप्त कर दो",
    "ટૂંકું કરો", "ટૂંકાવો", "નાનું કરો",
]

_EXPAND_KEYWORDS = [
    "expand", "make it longer", "make this longer", "elaborate", "add more detail",
    "add detail", "flesh this out", "lengthen this",
    "विस्तार से बताओ", "विस्तार करो", "बड़ा करो", "लंबा करो",
    "વિસ્તૃત કરો", "લાંબું કરો", "વિગતવાર કરો",
]

_FIX_GRAMMAR_KEYWORDS = [
    "fix grammar", "fix the grammar", "correct grammar", "correct the grammar",
    "fix spelling", "fix the spelling", "correct spelling", "proofread this",
    "proofread", "grammar check", "check grammar",
    "व्याकरण ठीक करो", "व्याकरण सुधारो", "वर्तनी ठीक करो", "गलतियां ठीक करो",
    "વ્યાકરણ સુધારો", "જોડણી સુધારો", "ભૂલો સુધારો",
]

_TONE_KEYWORDS: dict[str, list[str]] = {
    "formal": [
        "formal", "formally", "more formal",
        "औपचारिक", "औपचारिक बनाओ",
        "ઔપચારિક",
    ],
    "professional": [
        "professional", "more professional", "business-like", "businesslike",
        "प्रोफेशनल", "व्यावसायिक",
        "પ્રોફેશનલ", "વ્યાવસાયિક",
    ],
    "casual": [
        "casual", "casually", "more casual", "informal", "make it casual",
        "कैजुअल", "अनौपचारिक",
        "કેઝ્યુઅલ", "અનૌપચારિક",
    ],
    "friendly": [
        "friendly", "friendlier", "more friendly", "warmer", "sound friendlier",
        "दोस्ताना", "मित्रवत", "दोस्ताना बनाओ",
        "મૈત્રીપૂર્ણ", "દોસ્તાના",
    ],
    "simpler": [
        "simpler", "simplify", "make it simple", "make this simple", "easier to read",
        "सरल", "आसान", "सरल बनाओ",
        "સરળ", "સરળ બનાવો",
    ],
}

# Order matters: a kind earlier in this list wins over a later one if both match (e.g.
# an instruction that happens to contain both a tone word and a shorten word is rare,
# but TRANSLATE/BULLETS/SUMMARIZE are the most specific/least ambiguous, so they are
# checked first; REWRITE (tone) is the most general and goes last before CUSTOM).
_KIND_KEYWORDS: list[tuple[CommandKind, list[str]]] = [
    (CommandKind.TRANSLATE, _TRANSLATE_KEYWORDS),
    (CommandKind.BULLETS, _BULLETS_KEYWORDS),
    (CommandKind.SUMMARIZE, _SUMMARIZE_KEYWORDS),
    (CommandKind.SHORTEN, _SHORTEN_KEYWORDS),
    (CommandKind.EXPAND, _EXPAND_KEYWORDS),
    (CommandKind.FIX_GRAMMAR, _FIX_GRAMMAR_KEYWORDS),
]


# ---------------------------------------------------------------------------
# Length extraction for SUMMARIZE ("in two lines", "3 sentences", "एक पंक्ति में")
# ---------------------------------------------------------------------------

_EN_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
_HI_NUMBER_WORDS = {
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5,
    "छह": 6, "छः": 6, "सात": 7, "आठ": 8, "नौ": 9, "दस": 10,
}
_GU_NUMBER_WORDS = {
    "એક": 1, "બે": 2, "ત્રણ": 3, "ચાર": 4, "પાંચ": 5,
    "છ": 6, "સાત": 7, "આઠ": 8, "નવ": 9, "દસ": 10,
}
_ALL_NUMBER_WORDS: dict[str, int] = {**_EN_NUMBER_WORDS, **_HI_NUMBER_WORDS, **_GU_NUMBER_WORDS}

_UNIT_KEYWORDS: dict[str, str] = {
    "lines": "lines", "line": "lines",
    "sentences": "sentences", "sentence": "sentences",
    "words": "words", "word": "words",
    "पंक्तियों": "lines", "पंक्ति": "lines", "लाइनों": "lines", "लाइन": "lines",
    "वाक्यों": "sentences", "वाक्य": "sentences",
    "शब्दों": "words", "शब्द": "words",
    "લીટીઓમાં": "lines", "લીટીમાં": "lines", "લીટી": "lines",
    "વાક્યોમાં": "sentences", "વાક્યમાં": "sentences", "વાક્ય": "sentences",
    "શબ્દોમાં": "words", "શબ્દમાં": "words", "શબ્દ": "words",
}

_DIGIT_RE = re.compile(r"\d+")
_WINDOW_CHARS = 20


def _extract_length(text: str) -> dict[str, object]:
    for unit_phrase, unit_name in sorted(_UNIT_KEYWORDS.items(), key=lambda kv: len(kv[0]), reverse=True):
        for m in _kw_finditer(unit_phrase, text):
            window = text[max(0, m.start() - _WINDOW_CHARS) : m.end()]
            digit_match = None
            for dm in _DIGIT_RE.finditer(window):
                digit_match = dm  # keep the closest (last) digit group before the unit
            if digit_match is not None:
                return {"n": int(digit_match.group()), "unit": unit_name}
            for num_word, n in sorted(_ALL_NUMBER_WORDS.items(), key=lambda kv: len(kv[0]), reverse=True):
                if _kw_search(num_word, window):
                    return {"n": n, "unit": unit_name}
    return {}


def _kw_finditer(phrase: str, text: str) -> list[re.Match[str]]:
    return list(re.finditer(_kw(phrase), text, re.IGNORECASE))


def _kw_search(phrase: str, text: str) -> bool:
    return re.search(_kw(phrase), text, re.IGNORECASE) is not None


# ---------------------------------------------------------------------------
# Translate target extraction
# ---------------------------------------------------------------------------


def _extract_translate_target(text: str) -> dict[str, object]:
    if _contains_any(text, _ROMAN_HINDI_KEYWORDS):
        return {"target": "hi-roman"}
    if _contains_any(text, _HINDI_KEYWORDS):
        return {"target": "hi"}
    if _contains_any(text, _GUJARATI_KEYWORDS):
        return {"target": "gu"}
    if _contains_any(text, _ENGLISH_KEYWORDS):
        return {"target": "en"}
    # Ambiguous: no target language named. Safest, simplest-to-change-later default is
    # English (the most common app/document language for this user base) -- see
    # docs/DECISIONS.md "P3B: default TRANSLATE target".
    return {"target": "en"}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def interpret(instruction: str) -> Command:
    """Classify one spoken instruction into a `Command`. Never raises."""
    try:
        return _interpret(instruction)
    except Exception:
        return Command(CommandKind.CUSTOM, {"instruction": instruction})


def _interpret(instruction: str) -> Command:
    if not instruction or not instruction.strip():
        return Command(CommandKind.CUSTOM, {"instruction": instruction})

    text = _normalize(instruction)

    for kind, keywords in _KIND_KEYWORDS:
        if _contains_any(text, keywords):
            if kind is CommandKind.TRANSLATE:
                return Command(kind, _extract_translate_target(text))
            if kind is CommandKind.SUMMARIZE:
                return Command(kind, _extract_length(text))
            return Command(kind, {})

    for tone, keywords in _TONE_KEYWORDS.items():
        if _contains_any(text, keywords):
            return Command(CommandKind.REWRITE, {"tone": tone})

    return Command(CommandKind.CUSTOM, {"instruction": instruction})
