"""Deterministic, instant rule-based text cleaner for English, Hindi (Devanagari and
romanized) and Gujarati.

This is the dictation pipeline's safety net: it always runs, needs no model or network,
and is also the fallback when the LLM post-processor (1F) fails or times out. Because of
that dual role it must be conservative -- when a rule is not clearly safe, it leaves the
text alone rather than guessing. It never drops or rewrites numbers, URLs, e-mail
addresses or anything the caller quoted in backticks.

Each pipeline step is its own small function (see PIPELINE comment below) so 1F and tests
can call individual steps, not just the full `clean()`.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Literal

# ---------------------------------------------------------------------------
# detect_script
# ---------------------------------------------------------------------------

_DEVANAGARI_RANGE = (0x0900, 0x097F)
_GUJARATI_RANGE = (0x0A80, 0x0AFF)

# Python's \b treats Devanagari/Gujarati combining vowel signs and anusvara (Unicode
# category Mn) as non-word characters, since \w follows Unicode alphanumeric status --
# but those marks are the LAST character of extremely common words ("बजे", "कॉमा",
# "नहीं", "એટલે", ...), so a plain \b after such a word never matches. _b() below
# builds a boundary against the whole Devanagari/Gujarati block instead, so these
# phrases are matched as whole words regardless of which character they end in.
_WORD_EXT_CLASS = r"[\w\u0900-\u097F\u0A80-\u0AFF]"
_LEFT_BOUND = rf"(?<!{_WORD_EXT_CLASS})"
_RIGHT_BOUND = rf"(?!{_WORD_EXT_CLASS})"


def _b(inner: str) -> str:
    """Wrap `inner` with script-aware word-boundary assertions on both sides."""
    return f"{_LEFT_BOUND}(?:{inner}){_RIGHT_BOUND}"

ScriptName = Literal["latin", "devanagari", "gujarati", "mixed", "none"]


def detect_script(text: str) -> ScriptName:
    """Classify `text` by Unicode block counts among its letters.

    "mixed" when two scripts each account for more than 20% of the letters (so a
    sentence with a couple of transliterated proper nouns is not called "mixed").
    Non-letters (digits, punctuation, whitespace) do not count towards the totals.
    """
    counts = {"latin": 0, "devanagari": 0, "gujarati": 0}
    for ch in text:
        if not ch.isalpha():
            continue
        cp = ord(ch)
        if _DEVANAGARI_RANGE[0] <= cp <= _DEVANAGARI_RANGE[1]:
            counts["devanagari"] += 1
        elif _GUJARATI_RANGE[0] <= cp <= _GUJARATI_RANGE[1]:
            counts["gujarati"] += 1
        else:
            counts["latin"] += 1
    total = sum(counts.values())
    if total == 0:
        return "none"
    above_20_pct = [name for name, n in counts.items() if n / total > 0.20]
    if len(above_20_pct) >= 2:
        return "mixed"
    return max(counts, key=counts.get)  # type: ignore[return-value]


_LANGUAGE_FROM_SCRIPT = {"latin": "en", "devanagari": "hi", "gujarati": "gu"}


# ---------------------------------------------------------------------------
# Step 1: normalize
# ---------------------------------------------------------------------------

_CURLY_QUOTES = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2032": "'",
        "\u2033": '"',
    }
)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.translate(_CURLY_QUOTES)
    text = re.sub(r"\s+", " ", text).strip()
    return text


# ---------------------------------------------------------------------------
# Step 2: protect / restore (URLs, e-mails, "heavy" numbers, backtick code)
# ---------------------------------------------------------------------------

# Only numbers that carry a comma, a decimal point or an attached unit/suffix are
# protected here: bare integers ("5", "2024") are never touched by any later step
# anyway (filler/casing/repeated-word rules only match alphabetic words), so they do
# not need placeholders, and leaving them as plain text lets step 3 (self-correction)
# recognise them as correctable values.
_PROTECT_RE = re.compile(
    r"(?P<code>`[^`]*`)"
    r"|(?P<url>https?://\S+|www\.\S+"
    r"|\b[a-zA-Z0-9][\w-]*(?:\.[\w-]+)*\.(?:com|org|net|io|gov|edu|co|in|ai)\b(?:/\S*)?)"
    r"|(?P<email>\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b)"
    r"|(?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|\d+[a-zA-Z%]+)",
    re.IGNORECASE,
)


def _protect(text: str) -> tuple[str, dict[str, str]]:
    placeholders: dict[str, str] = {}
    counter = [0]

    def repl(m: re.Match) -> str:
        idx = counter[0]
        counter[0] += 1
        prefix = "N" if m.group("number") else "X"
        key = f"\x00{prefix}{idx}\x00"
        placeholders[key] = m.group(0)
        return key

    protected = _PROTECT_RE.sub(repl, text)
    return protected, placeholders


def _restore(text: str, placeholders: dict[str, str]) -> str:
    for key, value in placeholders.items():
        text = text.replace(key, value)
    return text


# ---------------------------------------------------------------------------
# Step 3: self-corrections
# ---------------------------------------------------------------------------

_RETRACTION_RE = re.compile(
    _b(r"scratch that|delete that|ignore that|ये\s*हटाओ"), re.IGNORECASE
)


def _apply_retraction(text: str) -> str:
    """Drop the clause before an explicit retraction marker, plus the marker itself."""
    guard = 0
    while guard < 50:
        guard += 1
        m = _RETRACTION_RE.search(text)
        if not m:
            return text
        start, end = m.start(), m.end()
        trailing_comma = re.match(r"\s*,\s*", text[end:])
        if trailing_comma:
            end += trailing_comma.end()
        boundary = 0
        for sep in ".?!।,":
            idx = text.rfind(sep, 0, start)
            if idx + 1 > boundary:
                boundary = idx + 1
        prefix = text[:boundary].rstrip()
        suffix = re.sub(r"^[\s,]+", "", text[end:])
        if prefix and suffix:
            text = prefix + " " + suffix
        else:
            text = prefix or suffix
    return text


_NUM_PLACEHOLDER = r"\x00N\d+\x00"
_EN_TIME_SUFFIX = r"(?:\s*(?:a\.m\.|p\.m\.|am|pm|o'clock))?"
_EN_NUMBER_WORDS = r"(?:twelve|eleven|ten|nine|eight|seven|six|five|four|three|two|one)"
_HI_NUMBER_WORDS = r"(?:दस|नौ|आठ|सात|छह|पांच|चार|तीन|दो|एक)"
_GU_NUMBER_WORDS = r"(?:દસ|નવ|આઠ|સાત|છ|પાંચ|ચાર|ત્રણ|બે|એક)"

_NUM_OR_TIME = _b(r"\d+" + _EN_TIME_SUFFIX)
_EN_SPELLED_VALUE = _b(_EN_NUMBER_WORDS + r"(?:\s*o'clock)?")
_HI_SPELLED_VALUE = _b(_HI_NUMBER_WORDS + r"\s*बजे")
_GU_SPELLED_VALUE = _b(_GU_NUMBER_WORDS + r"\s*વાગ્યે")
# A unit word that can trail a value (e.g. "3.5 lakh", "1,500 rupees"). Protected
# numeric placeholders stand in for the digits themselves (see _protect/_restore),
# so without this a number-with-unit like "3.5 lakh" is invisible to the
# correction regex as a single value: only the placeholder matches, the unit word
# after it does not, and "<value>, no, <value>" never lines up when both sides
# carry the same trailing unit. Letting _VALUE optionally swallow one such word
# does not touch the placeholder/number itself -- it only widens what counts as
# "the value" around it, so the protected digits are still never altered.
_VALUE_UNIT = r"(?:lakh|lakhs|crore|crores|thousand|hundred|rupees|rupaye|percent)"
_VALUE = (
    rf"(?:(?:{_NUM_PLACEHOLDER}{_EN_TIME_SUFFIX}"
    rf"|{_NUM_OR_TIME}"
    rf"|{_EN_SPELLED_VALUE}"
    rf"|{_HI_SPELLED_VALUE}"
    rf"|{_GU_SPELLED_VALUE})"
    rf"(?:\s+{_VALUE_UNIT}\b)?)"
)
_MARKER = _b(
    r"no\s+no|no|sorry|i\s+mean|actually"
    r"|नहीं\s+नहीं|नहीं|ना|मतलब"
    r"|ના\s+ના|ના|એટલે"
)
_CORRECTION_RE = re.compile(
    rf"(?P<a>{_VALUE})\s*,?\s*(?P<marker>{_MARKER})\s*,?\s*(?P<b>{_VALUE})",
    re.IGNORECASE,
)


def _apply_value_correction(text: str) -> str:
    """"<A> [,] <marker> [,] <B>" where A and B are both numbers/number-words/times."""
    guard = 0
    while guard < 50:
        guard += 1
        new_text = _CORRECTION_RE.sub(lambda m: m.group("b"), text, count=1)
        if new_text == text:
            return text
        text = new_text
    return text


# ---------------------------------------------------------------------------
# Step 4: fillers
# ---------------------------------------------------------------------------

# Judgment call: always-standalone fillers are removed wherever they occur (the word
# is never meaningful on its own); the rest only at a sentence start or set off by
# commas, per the part spec.
_ALWAYS_FILLERS = [
    "umm", "um", "uhh", "uh", "erm", "er", "hmm",
    "उम्म", "अं", "हम्म",
    "હમ્મ", "અં",
]
_SENTENCE_START_ONLY_FILLERS = ["so", "तो", "તો"]
_START_OR_COMMA_FILLERS = [
    "you know", "i mean", "basically", "like",
    "मतलब", "अच्छा तो",
    "matlab", "acha to",
    "એટલે",
]


def _strip_standalone_fillers(text: str) -> str:
    phrases = sorted(_ALWAYS_FILLERS, key=len, reverse=True)
    pattern = re.compile(
        r"\s*,?\s*" + _b("|".join(re.escape(p) for p in phrases)) + r"\s*,?\s*",
        re.IGNORECASE,
    )
    return pattern.sub(" ", text)


def _strip_sentence_start(text: str, phrase: str, *, also_comma_enclosed: bool) -> str:
    start_pat = re.compile(
        rf"(?:^|(?<=[.?!।]))\s*{re.escape(phrase)}{_RIGHT_BOUND},?\s*", re.IGNORECASE
    )

    def repl_start(m: re.Match) -> str:
        return "" if m.start() == 0 else " "

    text = start_pat.sub(repl_start, text)
    if also_comma_enclosed:
        comma_pat = re.compile(rf",\s*{re.escape(phrase)}\s*,\s*", re.IGNORECASE)
        text = comma_pat.sub(", ", text)
    return text


def _apply_fillers(text: str) -> str:
    text = _strip_standalone_fillers(text)
    for phrase in sorted(_START_OR_COMMA_FILLERS, key=len, reverse=True):
        text = _strip_sentence_start(text, phrase, also_comma_enclosed=True)
    for phrase in _SENTENCE_START_ONLY_FILLERS:
        text = _strip_sentence_start(text, phrase, also_comma_enclosed=False)
    return text


# ---------------------------------------------------------------------------
# Step 5: spoken punctuation
# ---------------------------------------------------------------------------

# Deliberately excludes "period", "colon", "dot": too often real words (see spec).
_SPOKEN_PUNCTUATION = [
    ("new paragraph", "\n\n"),
    ("new line", "\n"),
    ("full stop", "."),
    ("question mark", "?"),
    ("exclamation mark", "!"),
    ("comma", ","),
    ("पूर्ण विराम", "।"),
    ("पूर्णविराम", "।"),
    ("प्रश्नवाचक चिह्न", "?"),
    ("नई लाइन", "\n"),
    ("कॉमा", ","),
    ("અલ્પવિરામ", ","),
    ("પૂર્ણવિરામ", "."),
    ("નવી લાઇન", "\n"),
]


def _apply_spoken_punctuation(text: str) -> str:
    for phrase, punct in _SPOKEN_PUNCTUATION:
        pattern = re.compile(rf"\s*{_b(re.escape(phrase))}\s*", re.IGNORECASE)
        repl = punct if punct.startswith("\n") else punct + " "
        text = pattern.sub(repl, text)
    return text


# ---------------------------------------------------------------------------
# Step 6: repeated words (Latin script only)
# ---------------------------------------------------------------------------

# Reduplication is meaningful in Hindi/Gujarati ("धीरे धीरे", "જલ્દી જલ્દી") so this
# never runs there (the [A-Za-z] class excludes those scripts entirely). This
# allowlist of doubles that are themselves valid English is a documented judgment
# call: it covers the spec's examples, nothing more.
_ALLOWED_DOUBLES = {"had", "that", "is", "very", "bye", "so", "no"}
_REPEATED_WORD_RE = re.compile(r"\b([A-Za-z]+)\s+\1\b", re.IGNORECASE)


def _collapse_repeated_words(text: str) -> str:
    def repl(m: re.Match) -> str:
        word = m.group(1)
        if word.lower() in _ALLOWED_DOUBLES:
            return m.group(0)
        return word

    return _REPEATED_WORD_RE.sub(repl, text)


# ---------------------------------------------------------------------------
# Step 7: casing (Latin only)
# ---------------------------------------------------------------------------

_SENTENCE_START_LETTER_RE = re.compile(r"(^|[.?!।]\s*)([a-z])")


def _apply_casing(text: str) -> str:
    text = re.sub(r"\bi\b", "I", text)

    def cap(m: re.Match) -> str:
        return m.group(1) + m.group(2).upper()

    return _SENTENCE_START_LETTER_RE.sub(cap, text)


# ---------------------------------------------------------------------------
# Step 8: final punctuation
# ---------------------------------------------------------------------------

_END_PUNCT = (".", "?", "!", "।")

# Sentence-initial question words that earn a spoken-but-unpunctuated utterance a "?"
# instead of the default ".". Conservative and sentence-initial only: Hindi and Gujarati
# often put the question word mid-sentence ("तुम कब आओगे", "તમે કાલે ક્યારે આવશો"), and
# catching those would need real parsing -- the LLM path (1F) handles those instead. This
# never overrides punctuation the user actually spoke or already typed (see
# _add_final_punctuation below: only the unpunctuated tail of the text is ever touched).
_EN_QUESTION_WORDS = [
    "what", "when", "where", "who", "whom", "whose", "why", "how", "which",
    "is", "are", "am", "was", "were", "do", "does", "did",
    "can", "could", "will", "would", "should", "shall", "may", "have", "has",
]
_HI_QUESTION_WORDS = ["क्या", "कब", "कहाँ", "कहां", "कौन", "क्यों", "कैसे", "कितना", "कितने"]
_HI_ROMAN_QUESTION_WORDS = ["kya", "kab", "kahan", "kaun", "kyun", "kyon", "kaise", "kitna"]
_GU_QUESTION_WORDS = ["શું", "ક્યારે", "ક્યાં", "કોણ", "કેમ", "કેવી", "કેટલું", "કેટલા"]

_ALL_QUESTION_WORDS = sorted(
    {*_EN_QUESTION_WORDS, *_HI_QUESTION_WORDS, *_HI_ROMAN_QUESTION_WORDS, *_GU_QUESTION_WORDS},
    key=len,
    reverse=True,
)
_QUESTION_START_RE = re.compile(
    r"^(?:" + "|".join(re.escape(w) for w in _ALL_QUESTION_WORDS) + r")" + _RIGHT_BOUND,
    re.IGNORECASE,
)
_SENTENCE_END_CHAR_RE = re.compile(r"[.?!।]")


def _last_sentence(text: str) -> str:
    """The text after the last existing sentence-ending punctuation (or all of it, if
    none yet) -- the only part of `text` _add_final_punctuation may still punctuate."""
    matches = list(_SENTENCE_END_CHAR_RE.finditer(text))
    if not matches:
        return text
    return text[matches[-1].end() :]


def _starts_with_question_word(sentence: str) -> bool:
    return bool(_QUESTION_START_RE.match(sentence.lstrip()))


def _add_final_punctuation(text: str, language: str | None, hindi_danda: bool, script: str) -> str:
    stripped = text.rstrip()
    if not stripped or stripped.endswith(_END_PUNCT):
        return stripped
    if _starts_with_question_word(_last_sentence(stripped)):
        return stripped + "?"
    if hindi_danda and language == "hi" and script == "devanagari":
        return stripped + "।"
    return stripped + "."


# ---------------------------------------------------------------------------
# Step 9: restore + final spacing fix
# ---------------------------------------------------------------------------


def _fix_spacing(text: str) -> str:
    text = re.sub(r"\s+([,.?!।])", r"\1", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def _collapse_whitespace(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def clean(
    text: str,
    language: str | None = None,
    *,
    profile: str = "neutral",
    hindi_danda: bool = False,
    spoken_punctuation: bool = True,
) -> str:
    """Run the full rule-based cleanup pipeline (see module docstring for the steps).

    `language` of None is inferred from `detect_script` (latin -> "en", devanagari ->
    "hi", gujarati -> "gu"). Judgment call: every language's filler/self-correction/
    spoken-punctuation phrase table is tried regardless of `language`, since the
    phrase sets do not overlap and an utterance may be code-switched; `language` is
    only used here to pick "।" vs "." in step 8 (final punctuation).

    `profile == "verbatim"` (code editors, terminals) only collapses whitespace and
    trims -- nothing else, since changing a single character could break code.
    """
    if not text or not text.strip():
        return ""
    if profile == "verbatim":
        return _collapse_whitespace(text)

    normalized = _normalize(text)
    if not normalized:
        return ""
    script = detect_script(normalized)
    resolved_language = language or _LANGUAGE_FROM_SCRIPT.get(script)

    protected, placeholders = _protect(normalized)
    step = protected
    step = _apply_retraction(step)
    step = _apply_value_correction(step)
    step = _apply_fillers(step)
    if spoken_punctuation:
        step = _apply_spoken_punctuation(step)
    step = _collapse_whitespace(step)
    step = _collapse_repeated_words(step)
    step = _apply_casing(step)
    step = _add_final_punctuation(step, resolved_language, hindi_danda, script)

    restored = _restore(step, placeholders)
    return _fix_spacing(restored)
