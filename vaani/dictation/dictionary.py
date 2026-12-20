"""A local SQLite dictionary of the user's names/terms: corrects near-miss spellings in
transcribed text, ranks terms to bias Whisper's prompt, and learns new terms from repeated use.

Why SQLite instead of a plain in-memory dict: the dictionary must survive process restarts
(it is the user's own names and vocabulary, built up over many dictation sessions) and is small
enough that a single local file is simpler and more inspectable than a custom file format.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from vaani.dictation.phonetic import phonetic_key, similarity

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS terms (
    id INTEGER PRIMARY KEY,
    term TEXT NOT NULL,
    language TEXT,
    phonetic TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('manual', 'learned')),
    seen_count INTEGER NOT NULL DEFAULT 0,
    last_used TEXT,
    created_at TEXT,
    UNIQUE(term, language)
);
CREATE INDEX IF NOT EXISTS idx_terms_phonetic ON terms(phonetic);
CREATE TABLE IF NOT EXISTS candidates (
    term TEXT NOT NULL,
    language TEXT,
    phonetic TEXT NOT NULL,
    seen_count INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT,
    last_seen TEXT,
    PRIMARY KEY (term, language)
);
"""

MAX_TERM_LENGTH = 64

# Words common enough in English/Hindi/Gujarati dictation that they must never be "corrected"
# into a dictionary term, even if they happen to be phonetically close to one (e.g. plain
# "police" must stay put even when "Gujarat Police" is a known two-word term). Kept short and
# deliberately incomplete: this is a safety net against over-eager correction, not a stop-word
# list. Extend it if the owner reports a false-positive replacement.
COMMON_WORDS: frozenset[str] = frozenset(
    {
        # English
        "the", "a", "an", "is", "are", "was", "were", "am", "be", "been", "being",
        "i", "you", "he", "she", "it", "we", "they", "this", "that", "these", "those",
        "and", "or", "but", "if", "so", "to", "of", "in", "on", "at", "for", "with",
        "said", "says", "hi", "hello", "hey", "ok", "okay", "yes", "no", "not",
        "police", "please", "thanks", "thank", "sir", "madam", "good", "morning",
        # Romanized Hindi / Devanagari
        "hai", "hain", "tha", "thi", "nahi", "nahin", "haan", "matlab", "accha",
        "है", "हैं", "था", "थी", "नहीं", "हां", "मतलब", "अच्छा",
        # Romanized Gujarati / Gujarati
        "chhe", "che", "ane", "nathi", "છે", "અને", "નથી",
    }
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --- tokenizing helpers, shared by match() and learn() ------------------------------------

_EDGE_RE = re.compile(r"^(\W*)(.*?)(\W*)$", re.UNICODE | re.DOTALL)
_TOKEN_RE = re.compile(r"\S+")
_URL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://\S+$|^www\.\S+$", re.IGNORECASE)
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_NUMBER_RE = re.compile(r"^[+\-]?\d[\d.,:]*$")
_STRIP_PUNCT = ".,;:!?()[]{}\"'"


def _looks_protected(raw: str) -> bool:
    """True for URLs, e-mails and numbers: match() and learn() must never touch these."""
    candidates = {raw, raw.strip(_STRIP_PUNCT)}
    for candidate in candidates:
        if not candidate:
            continue
        if _URL_RE.match(candidate) or _EMAIL_RE.match(candidate) or _NUMBER_RE.match(candidate):
            return True
    return False


class _Token:
    __slots__ = ("start", "end", "raw", "prefix", "core", "suffix", "protected")

    def __init__(self, start: int, end: int, raw: str) -> None:
        self.start = start
        self.end = end
        self.raw = raw
        self.protected = _looks_protected(raw)
        match = _EDGE_RE.match(raw)
        assert match is not None
        self.prefix, self.core, self.suffix = match.group(1), match.group(2), match.group(3)


def _tokenize(text: str) -> list[_Token]:
    return [_Token(m.start(), m.end(), m.group(0)) for m in _TOKEN_RE.finditer(text)]


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\u0964])\s+")


class Dictionary:
    """SQLite-backed term store. Thread-safe: one shared connection guarded by a lock."""

    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        promote_after: int = 3,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._promote_after = promote_after
        self._now = now
        self._lock = threading.Lock()
        if str(path) != ":memory:":
            # SQLite cannot create a database inside a missing folder (first run, fresh app-data dir).
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.executescript(_SCHEMA)
        self._conn.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        self._conn.commit()

    # -- lifecycle ------------------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "Dictionary":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- basic CRUD -----------------------------------------------------------------------

    def add(self, term: str, language: str | None = None, source: str = "manual") -> None:
        """Upsert `term`. Manual always wins over learned; never the other way round."""
        trimmed = term.strip()
        if not trimmed:
            raise ValueError("term must not be empty")
        if len(trimmed) > MAX_TERM_LENGTH:
            raise ValueError(f"term longer than {MAX_TERM_LENGTH} characters: {trimmed!r}")
        if source not in ("manual", "learned"):
            raise ValueError(f"source must be 'manual' or 'learned', got {source!r}")
        phonetic = phonetic_key(trimmed)
        now_iso = self._now().isoformat()
        with self._lock:
            row = self._conn.execute(
                "SELECT id, source FROM terms WHERE term = ? AND language IS ?",
                (trimmed, language),
            ).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO terms(term, language, phonetic, source, seen_count, last_used, "
                    "created_at) VALUES (?, ?, ?, ?, 0, NULL, ?)",
                    (trimmed, language, phonetic, source, now_iso),
                )
            else:
                term_id, existing_source = row
                final_source = "manual" if "manual" in (existing_source, source) else "learned"
                self._conn.execute(
                    "UPDATE terms SET phonetic = ?, source = ? WHERE id = ?",
                    (phonetic, final_source, term_id),
                )
            self._conn.commit()

    def remove(self, term: str, language: str | None = None) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM terms WHERE term = ? AND language IS ?", (term, language)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def terms(self, language: str | None = None) -> list[str]:
        with self._lock:
            if language is None:
                rows = self._conn.execute("SELECT term FROM terms ORDER BY term").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT term FROM terms WHERE language = ? ORDER BY term", (language,)
                ).fetchall()
            return [r[0] for r in rows]

    def __contains__(self, term: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM terms WHERE term = ? LIMIT 1", (term,)
            ).fetchone()
            return row is not None

    def __len__(self) -> int:
        with self._lock:
            (count,) = self._conn.execute("SELECT COUNT(*) FROM terms").fetchone()
            return count

    # -- matching -------------------------------------------------------------------------

    def match(self, text: str, language: str | None = None) -> tuple[str, list[tuple[str, str]]]:
        """Return (corrected_text, [(original, replacement), ...]) for near-miss spellings."""
        with self._lock:
            candidate_rows = self._candidate_terms(language)
            tokens = _tokenize(text)

            exact_terms = {t for t, _phon in candidate_rows}
            pieces: list[str] = []
            replacements: list[tuple[str, str]] = []
            prev_end = 0
            i = 0
            n = len(tokens)
            while i < n:
                tok = tokens[i]
                best: tuple[float, int, str, list[_Token]] | None = None
                if not tok.protected and tok.core:
                    for size in (1, 2, 3):
                        if i + size > n:
                            continue
                        window = tokens[i : i + size]
                        if any(t.protected or not t.core for t in window):
                            continue
                        span_core = " ".join(t.core for t in window)
                        letters = sum(len(t.core) for t in window)
                        if letters < 4:
                            continue
                        if span_core.casefold() in COMMON_WORDS or span_core in COMMON_WORDS:
                            continue
                        if span_core in exact_terms:
                            continue
                        found = self._best_term_for_span(span_core, candidate_rows)
                        if found is None:
                            continue
                        term_text, score = found
                        key = (score, size)
                        if best is None or key > (best[0], best[1]):
                            best = (score, size, term_text, window)
                if best is not None:
                    score, size, term_text, window = best
                    start, end = window[0].start, window[-1].end
                    pieces.append(text[prev_end:start])
                    span_core = " ".join(t.core for t in window)
                    replacement = _apply_casing(term_text, window[0].core)
                    pieces.append(window[0].prefix + replacement + window[-1].suffix)
                    replacements.append((span_core, replacement))
                    prev_end = end
                    i += size
                else:
                    pieces.append(text[prev_end : tok.start])
                    pieces.append(tok.raw)
                    prev_end = tok.end
                    i += 1
            pieces.append(text[prev_end:])
            return "".join(pieces), replacements

    def _candidate_terms(self, language: str | None) -> list[tuple[str, str]]:
        if language is None:
            rows = self._conn.execute("SELECT term, phonetic FROM terms").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT term, phonetic FROM terms WHERE language = ? OR language IS NULL",
                (language,),
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    @staticmethod
    def _best_term_for_span(
        span_core: str, candidate_rows: list[tuple[str, str]]
    ) -> tuple[str, float] | None:
        span_key = phonetic_key(span_core)
        best: tuple[str, float] | None = None
        for term_text, term_phonetic in candidate_rows:
            score = similarity(span_core, term_text)
            qualifies = (span_key == term_phonetic and score >= 0.6) or score >= 0.88
            if not qualifies:
                continue
            if best is None or score > best[1]:
                best = (term_text, score)
        return best

    # -- prompt biasing / usage tracking ---------------------------------------------------

    def prompt_terms(self, n: int = 20, language: str | None = None) -> list[str]:
        with self._lock:
            if language is None:
                rows = self._conn.execute(
                    "SELECT term, source, seen_count, last_used FROM terms ORDER BY id"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT term, source, seen_count, last_used FROM terms "
                    "WHERE language = ? OR language IS NULL ORDER BY id",
                    (language,),
                ).fetchall()
            now = self._now()
            scored = [(term, self._prompt_score(source, seen_count, last_used, now))
                      for term, source, seen_count, last_used in rows]
            scored.sort(key=lambda pair: pair[1], reverse=True)
            return [term for term, _score in scored[:n]]

    @staticmethod
    def _prompt_score(
        source: str, seen_count: int, last_used: str | None, now: datetime
    ) -> float:
        if source == "manual" and last_used is None:
            return 1.0
        days_since = 0.0
        if last_used is not None:
            days_since = max((now - datetime.fromisoformat(last_used)).total_seconds() / 86400.0, 0.0)
        return seen_count * (0.5 ** (days_since / 30.0))

    def record_use(self, terms: Iterable[str]) -> None:
        now_iso = self._now().isoformat()
        with self._lock:
            for term in terms:
                self._conn.execute(
                    "UPDATE terms SET seen_count = seen_count + 1, last_used = ? WHERE term = ?",
                    (now_iso, term),
                )
            self._conn.commit()

    # -- learning ---------------------------------------------------------------------------

    def learn(self, final_text: str, language: str | None = None) -> list[str]:
        """Track candidate words across calls; promote once seen_count reaches promote_after.

        Only Latin-script candidates are considered: a capitalized word mid-sentence, or a
        letter+digit / all-caps token (e.g. "GPT4", "SCRB"). Devanagari/Gujarati text carries no
        casing signal to tell a name from an ordinary word, so those terms must be added manually.
        """
        seen_this_call: set[str] = set()
        for sentence in _SENTENCE_SPLIT_RE.split(final_text):
            tokens = _tokenize(sentence)
            for idx, tok in enumerate(tokens):
                if idx == 0 or tok.protected or not tok.core:
                    continue
                core = tok.core
                if core.casefold() in COMMON_WORDS:
                    continue
                if not _is_learnable_candidate(core):
                    continue
                if core in self:
                    continue
                seen_this_call.add(core)

        promoted: list[str] = []
        with self._lock:
            now_iso = self._now().isoformat()
            for core in sorted(seen_this_call):
                phonetic = phonetic_key(core)
                row = self._conn.execute(
                    "SELECT seen_count FROM candidates WHERE term = ? AND language IS ?",
                    (core, language),
                ).fetchone()
                if row is None:
                    new_count = 1
                    self._conn.execute(
                        "INSERT INTO candidates(term, language, phonetic, seen_count, "
                        "first_seen, last_seen) VALUES (?, ?, ?, 1, ?, ?)",
                        (core, language, phonetic, now_iso, now_iso),
                    )
                else:
                    new_count = row[0] + 1
                    self._conn.execute(
                        "UPDATE candidates SET seen_count = ?, last_seen = ? "
                        "WHERE term = ? AND language IS ?",
                        (new_count, now_iso, core, language),
                    )
                if new_count >= self._promote_after:
                    self._conn.execute(
                        "DELETE FROM candidates WHERE term = ? AND language IS ?", (core, language)
                    )
                    existing = self._conn.execute(
                        "SELECT id, source FROM terms WHERE term = ? AND language IS ?",
                        (core, language),
                    ).fetchone()
                    if existing is None:
                        self._conn.execute(
                            "INSERT INTO terms(term, language, phonetic, source, seen_count, "
                            "last_used, created_at) VALUES (?, ?, ?, 'learned', ?, NULL, ?)",
                            (core, language, phonetic, new_count, now_iso),
                        )
                        promoted.append(core)
                    # else: a manual/learned term already exists (e.g. added concurrently);
                    # leave it as-is rather than overwriting a manual entry.
            self._conn.commit()
        return promoted


def _is_learnable_candidate(core: str) -> bool:
    if not core.isascii():
        return False
    if core.isalpha() and core[0].isupper():
        return True
    has_letter = any(ch.isalpha() for ch in core)
    has_digit = any(ch.isdigit() for ch in core)
    if has_letter and has_digit:
        return True
    if core.isalpha() and core.isupper() and len(core) >= 2:
        return True
    return False


def _apply_casing(term_text: str, original_first_core: str) -> str:
    """Use the dictionary spelling exactly, unless it is lowercase Latin: then match the
    input's leading capitalization, since a lowercase manual entry carries no casing of its own.
    """
    if term_text.isascii() and term_text == term_text.lower() and original_first_core[:1].isupper():
        return term_text[:1].upper() + term_text[1:]
    return term_text
