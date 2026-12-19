# PART 1D: Custom dictionary (SQLite)

Read docs/prompts/00-MASTER.md first. Its shared rules, git protocol, stop rules and definition of done apply.

## GOAL
A local dictionary of the user's names and terms that (1) corrects near-miss spellings in transcribed text,
(2) supplies the most relevant terms to bias Whisper, and (3) learns new terms over time. Works for Latin,
Devanagari and Gujarati text. All data stays in one local SQLite file.

## YOUR FILES (only these)
- vaani/dictation/phonetic.py
- vaani/dictation/dictionary.py
- tests/test_dictation_phonetic.py
- tests/test_dictation_dictionary.py

## phonetic.py
- `phonetic_key(word) -> str`: a sound-alike key; same key means "probably the same word".
  - Latin: lowercase, keep letters only; map common Indian-English spelling variants before keying: "th"->"t",
    "dh"->"d", "bh"->"b", "kh"->"k", "gh"->"g", "ph"->"f", "sh"/"ch" kept as one unit, "w"->"v", "z"->"j",
    "q"->"k", "ck"->"k"; collapse repeated letters; drop vowels except the first letter.
  - Devanagari/Gujarati: map Gujarati code points to the Devanagari equivalents (the Gujarati block is laid out at a
    fixed offset of 0x180 from Devanagari; verify per character and handle the few exceptions); remove vowel signs
    (matras), halant/virama, nukta, anusvara, chandrabindu, visarga; map the remaining consonants to the same Latin
    consonant letters used above (क->k, ख->k, ग->g, घ->g, च->ch, ज->j, ट/त->t, ड/द->d, न/ण->n, प->p, फ->f, ब/भ->b,
    म->m, य->y, र->r, ल/ळ->l, व->v, श/ष->sh, स->s, ह->h, क्ष->ksh), so Hindi, Gujarati and Latin spellings of the
    same name can share a key. Independent vowels at the start keep their Latin vowel letter.
  - Expected examples (put them in tests): "Parikshit" == "Parikshith" == "परीक्षित" == "પરીક્ષિત";
    "Gohil" == "Gohill" == "गोहिल"; "Vaani" == "Vani" == "वाणी"; "Ahmedabad" != "Allahabad".
- `similarity(a, b) -> float`: difflib.SequenceMatcher ratio on casefolded strings.

## dictionary.py
`Dictionary(path: str | Path = ":memory:", *, promote_after: int = 3, now: Callable[[], datetime] = utcnow)`
- SQLite schema (create if missing; add a `meta` table with schema_version = 1):
  - `terms(id INTEGER PK, term TEXT NOT NULL, language TEXT, phonetic TEXT NOT NULL, source TEXT CHECK(source IN
    ('manual','learned')), seen_count INTEGER DEFAULT 0, last_used TEXT, created_at TEXT, UNIQUE(term, language))`
  - `candidates(term TEXT, language TEXT, phonetic TEXT, seen_count INTEGER, first_seen TEXT, last_seen TEXT,
    PRIMARY KEY(term, language))`
  - index on terms(phonetic).
- Thread safety: one connection opened with check_same_thread=False plus a threading.Lock around every operation.
  `close()` and context-manager support.
- `add(term, language=None, source="manual") -> None`: upsert; manual always wins over learned; trims whitespace;
  rejects empty terms and terms longer than 64 chars (ValueError).
- `remove(term, language=None) -> bool`; `terms(language=None) -> list[str]`; `__contains__`; `__len__`.
- `match(text, language=None) -> tuple[str, list[tuple[str, str]]]`: returns the corrected text and the list of
  (original, replacement) pairs.
  - Tokenize on whitespace, keeping leading/trailing punctuation attached to restore it exactly.
  - Consider single tokens and n-grams up to 3 tokens (for multi-word terms like "Gujarat Police").
  - Replace a span with a term when: the span is not already an exact term; span length >= 4 characters; the span
    is not in a small built-in list of common English/Hindi/Gujarati words (keep it in the module, document it);
    and (same phonetic key AND similarity >= 0.6) OR similarity >= 0.88. Pick the best-scoring term; longer
    n-grams win ties. Never replace inside URLs, e-mails or numbers.
  - Preserve the original's leading capitalization style only for Latin terms that are lowercase in the dictionary;
    otherwise use the dictionary spelling exactly.
- `prompt_terms(n=20, language=None) -> list[str]`: rank by seen_count * 0.5 ** (days_since_last_used / 30)
  (manual terms never used get a base score of 1); language filter includes language-agnostic terms (NULL).
- `record_use(terms: Iterable[str]) -> None`: bump seen_count and last_used for terms that appeared in final text.
- `learn(final_text, language=None) -> list[str]`: find candidate tokens: Latin words capitalized in the middle of a
  sentence, and mixed letter-digit tokens (e.g. "GPT4", "SCRB"); ignore the common-words list, sentence-initial
  words and anything already a term. Upsert into candidates; promote to terms (source learned) when seen_count
  reaches promote_after; return the newly promoted terms. Devanagari/Gujarati words are not auto-learned (no
  casing signal); they come from manual add only. Document this limitation.
- Use DictationConfig only by its values (path, promote_after) passed in by the caller; do not import it here.

## TESTS
tests/test_dictation_phonetic.py: all the example equalities/inequalities above, Gujarati->Devanagari mapping for
every consonant used, empty/punctuation-only input, idempotence of keying.
tests/test_dictation_dictionary.py (in-memory, FakeClock-style injected `now`):
- add/remove/duplicate/manual-over-learned/invalid terms; persistence to a temp file and reopen;
- match: "parikshith gohill said hi" -> "Parikshit Gohil said hi" with both pairs reported; punctuation kept
  ("Gohill," -> "Gohil,"); multi-word "gujrat police" -> "Gujarat Police"; Devanagari and Gujarati terms matched;
  common words never replaced ("the", "police" alone when only "Gujarat Police" exists, "है", "છે");
  URLs/e-mails/numbers untouched; text with no matches is returned unchanged with an empty list;
- learn: candidate counted per call, promoted exactly at promote_after, sentence-initial words ignored,
  already-known terms ignored;
- prompt_terms ordering with decay using the injected clock, language filter, n limit;
- concurrent add/match from several threads does not raise.

## NOT IN SCOPE
Injecting terms into Whisper (1E) or the LLM prompt (1F), UI, REST endpoints.

## OWNER LIVE TEST
None. List any phonetic edge cases you found that do not match, so the owner can judge them with real names.
