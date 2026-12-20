"""Segment-level streaming transcription.

Whisper is not a streaming model, so each closed `Segment` from the segmenter (1B) is
transcribed whole, as soon as it closes, on a single background worker thread -- while
the user keeps talking the next segment is already being queued. Because there is
exactly one worker thread pulling from a FIFO queue, results are produced strictly in
submission order even when an earlier segment takes longer to transcribe than a later
one; nothing here needs to re-sort anything.

This module also carries the parts of the pipeline that must happen close to the raw
Whisper output and before any Transcriber call: building the context/glossary prompt,
locking the utterance's language, and filtering Whisper's own hallucinations (short
noise blips, "thanks for watching"-style phantoms, exact repeats, stuck word loops).
"""
from __future__ import annotations

import dataclasses
import queue
import threading
import time
import zlib
from typing import Callable

from vaani.dictation.cleaner import detect_script
from vaani.dictation.config import DictationConfig
from vaani.dictation.interfaces import DictationError, Transcriber
from vaani.dictation.types import Segment, Transcript

# Phantom phrases Whisper is known to hallucinate on silence/noise/music. Matched only
# after stripping leading/trailing punctuation and casefolding -- never with a `\b`
# regex, since that boundary silently fails on Devanagari/Gujarati combining marks
# (see cleaner.py's module docstring). A phantom match alone is not enough to drop a
# segment: it must also be short or not very confidently "speech", so a genuine long,
# clearly-spoken "thank you" survives.
_PHANTOM_PHRASES: frozenset[str] = frozenset(
    {
        "thank you",
        "thanks for watching",
        "thank you for watching",
        "please subscribe",
        "subscribe",
        "you",
        "bye",
        "धन्यवाद",
        "सब्सक्राइब करें",
        "આભાર",
    }
)

# Whisper copies the style of its prompt. With no prompt, or with only the user's own earlier
# unpunctuated words as context, it tends to write long runs with no commas or full stops. A short,
# properly punctuated sentence in the language being spoken, at the start of the prompt, steers it
# back to normal punctuation. Only used once the language is known (fixed, locked, or the last
# utterance's): an English seed in front of Hindi speech can push Whisper into romanised Hindi.
# Neutral wording that is unlikely to be dictated for real; a segment that merely echoes it back
# is dropped as "prompt_echo".
_PUNCTUATION_SEEDS: dict[str, str] = {
    "en": "Hello, this is a short note. Is everything clear? Yes, thanks.",
    "hi": "नमस्ते, यह एक छोटा नोट है। क्या सब ठीक है? हाँ, धन्यवाद।",
    "gu": "નમસ્તે, આ એક નાની નોંધ છે. શું બધું બરાબર છે? હા, આભાર.",
    # Hindi/Gujarati in English letters (Hinglish/Gujlish), for the "roman" language mode.
    "roman": "kem cho, majama? haa, badhu saru che. kaisa hai bhai, sab theek hai? Good morning.",
}

# Vaani language -> the language Whisper is told to decode in. "roman" decodes as English so the
# output stays in Latin letters; the seed above supplies the romanised Hindi/Gujarati style.
_WHISPER_LANGUAGE = {"roman": "en"}


def _too_repetitive(text: str) -> bool:
    data = text.strip().encode("utf-8")
    if len(data) < _COMPRESSION_MIN_CHARS:
        return False
    return len(data) / len(zlib.compress(data)) > _COMPRESSION_RATIO_MAX


def _is_seed_echo(text: str) -> bool:
    normalized = _normalize_for_phantom_match(text)
    if not normalized:
        return False
    for seed in _PUNCTUATION_SEEDS.values():
        seed_norm = _normalize_for_phantom_match(seed)
        if normalized == seed_norm or (len(normalized.split()) >= 4 and normalized in seed_norm):
            return True
    return False


# Whisper language code -> Vaani language code. Whisper frequently mislabels Hindi as
# Urdu (the two are nearly identical spoken, and the acoustic model doesn't see script).
_LANGUAGE_ALIASES = {"ur": "hi"}
_SUPPORTED_LANGUAGES = frozenset({"en", "hi", "gu"})
# Fallback when Whisper's own language guess isn't one Vaani supports: pick from the
# script of the text it actually produced.
_SCRIPT_TO_LANGUAGE = {"devanagari": "hi", "gujarati": "gu"}

_LOOP_RUN_THRESHOLD = 5
# Whisper's own hallucination heuristic: text that compresses this well is a repeated phrase
# ("I am the one who is the one who is ..."), which the single-token loop rule can't see.
# Only applied to text long enough for the ratio to mean something.
_COMPRESSION_RATIO_MAX = 2.4
_COMPRESSION_MIN_CHARS = 60  # same token repeated this many times in a row -> collapse it

_STOP = object()  # sentinel put on the queue to tell the worker thread to exit


@dataclasses.dataclass(frozen=True)
class UtteranceTranscript:
    """Everything StreamingTranscriber produced for one hotkey-held utterance."""

    text: str  # accepted segment texts, joined with single spaces; uncleaned
    language: str | None  # the locked/fixed language, if any was ever determined
    transcripts: list[Transcript]  # accepted transcripts, in order, real segment_ids
    dropped: list[tuple[int, str]]  # (segment_id, reason) for every rejected segment
    stt_wait_ms: float  # wall time from finish() being called to the last result
    total_stt_ms: float  # sum of all transcribe() call durations this utterance


def _collapse_loop(text: str) -> tuple[str, bool]:
    """Collapse runs of 5+ identical consecutive whitespace tokens down to one.

    Token-set based (plain `str.split()`), not a `\\b`/`\\w` regex, so it behaves the
    same on Devanagari/Gujarati text as on Latin text.
    """
    tokens = text.split()
    if not tokens:
        return text, False
    out: list[str] = []
    changed = False
    i = 0
    n = len(tokens)
    while i < n:
        j = i + 1
        while j < n and tokens[j] == tokens[i]:
            j += 1
        run_len = j - i
        if run_len >= _LOOP_RUN_THRESHOLD:
            out.append(tokens[i])
            changed = True
        else:
            out.extend(tokens[i:j])
        i = j
    return (" ".join(out), changed) if changed else (text, False)


def _strip_edge_punct(text: str) -> str:
    """Strip leading/trailing non-alphanumeric characters. Per-character `.isalnum()`
    checks, not a regex boundary, so it is safe on Indic combining marks."""
    start = 0
    end = len(text)
    while start < end and not text[start].isalnum():
        start += 1
    while end > start and not text[end - 1].isalnum():
        end -= 1
    return text[start:end]


def _normalize_for_phantom_match(text: str) -> str:
    return _strip_edge_punct(text.strip()).casefold()


def _is_empty_text(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    return not any(ch.isalnum() for ch in stripped)


class StreamingTranscriber:
    """Feeds closed Segments to a Transcriber on a background worker thread, in order,
    applying prompt carry-over, language locking and hallucination filtering.

    Usage: `start()` an utterance, `submit()` each segment as the segmenter closes it,
    `finish()` once the hotkey is released (or `close()`/context-manager exit at
    shutdown, independent of any particular utterance).
    """

    def __init__(
        self,
        transcriber: Transcriber,
        *,
        config: DictationConfig,
        prompt_terms: Callable[[], list[str]] | None = None,
        on_partial: Callable[[Transcript], None] | None = None,
        clock: Callable[[], float] = time.perf_counter,
        max_prompt_chars: int = 600,
    ) -> None:
        self._transcriber = transcriber
        self._config = config
        self._prompt_terms = prompt_terms
        self._on_partial = on_partial
        self._clock = clock
        self._max_prompt_chars = max_prompt_chars

        self._queue: queue.Queue = queue.Queue()
        self._cv = threading.Condition()
        self._thread: threading.Thread | None = None
        self._closed = False

        # Per-utterance state; all (re)set in start().
        self._active = False
        self._language_fixed: str | None = None
        self._language_locked: str | None = None
        # Kept across utterances (never reset in start()): only picks the punctuation seed's
        # language in auto mode, never forces Whisper's language.
        self._last_language: str | None = None
        self._accepted_texts: list[str] = []
        self._transcripts: list[Transcript] = []
        self._dropped: list[tuple[int, str]] = []
        self._previous_accepted_casefold: str | None = None
        self._pending_ids: list[int] = []
        self._submitted = 0
        self._processed = 0
        self._total_stt_ms = 0.0

    # -- context manager ------------------------------------------------------------

    def __enter__(self) -> "StreamingTranscriber":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- public API -------------------------------------------------------------------

    def start(self, language: str | None = None) -> None:
        """Begin a new utterance: language precedence is argument, then config.language,
        then auto-detect (locked from the first accepted segment)."""
        with self._cv:
            if self._closed:
                raise DictationError("start() called after close()")
            self._language_fixed = language if language is not None else self._config.language
            self._language_locked = None
            self._accepted_texts = []
            self._transcripts = []
            self._dropped = []
            self._previous_accepted_casefold = None
            self._pending_ids = []
            self._submitted = 0
            self._processed = 0
            self._total_stt_ms = 0.0
            self._active = True
        self._ensure_worker()

    def submit(self, segment: Segment) -> None:
        """Non-blocking enqueue. Raises DictationError before start() or after finish()."""
        with self._cv:
            if not self._active:
                raise DictationError("submit() called before start() or after finish()")
            self._submitted += 1
            self._pending_ids.append(segment.id)
        self._queue.put(segment)

    def finish(self, timeout_s: float | None = None) -> UtteranceTranscript:
        """Wait for every queued segment (up to timeout_s, if given), then return.
        Anything still unprocessed at the deadline is recorded as dropped: "timeout"."""
        with self._cv:
            if not self._active:
                raise DictationError("finish() called before start()")
            self._active = False
        finish_start = self._clock()
        deadline = None if timeout_s is None else finish_start + timeout_s
        with self._cv:
            while self._processed < self._submitted:
                if deadline is None:
                    self._cv.wait()
                    continue
                remaining = deadline - self._clock()
                if remaining <= 0:
                    break
                self._cv.wait(timeout=remaining)
            if self._processed < self._submitted:
                for seg_id in self._pending_ids[self._processed :]:
                    self._dropped.append((seg_id, "timeout"))
                self._processed = self._submitted
            last_ready_t = self._clock()
            language = self._language_fixed if self._language_fixed is not None else self._language_locked
            return UtteranceTranscript(
                text=" ".join(self._accepted_texts),
                language=language,
                transcripts=list(self._transcripts),
                dropped=list(self._dropped),
                stt_wait_ms=(last_ready_t - finish_start) * 1000.0,
                total_stt_ms=self._total_stt_ms,
            )

    def close(self) -> None:
        """Stop the worker thread. Idempotent; safe to call even if never started."""
        with self._cv:
            if self._closed:
                return
            self._closed = True
            self._active = False
            thread = self._thread
        if thread is not None:
            self._queue.put(_STOP)
            thread.join()

    # -- worker thread ----------------------------------------------------------------

    def _ensure_worker(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, name="StreamingTranscriber", daemon=True
            )
            self._thread.start()

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is _STOP:
                return
            self._handle_segment(item)

    def _handle_segment(self, segment: Segment) -> None:
        accepted = False
        transcript: Transcript | None = None
        reason: str | None = None

        if segment.duration_s < 0.3:
            reason = "too_short"
        else:
            with self._cv:
                prompt = self._build_prompt_locked()
                language = self._effective_language_locked()
                previous_casefold = self._previous_accepted_casefold

            start_t = self._clock()
            try:
                raw = self._transcriber.transcribe(
                    segment.audio, prompt=prompt, language=_WHISPER_LANGUAGE.get(language, language)
                )
            except Exception as exc:  # transcriber misbehaved -- keep the worker alive
                elapsed_ms = (self._clock() - start_t) * 1000.0
                with self._cv:
                    self._total_stt_ms += elapsed_ms
                reason = f"error: {type(exc).__name__}: {exc}"
            else:
                elapsed_ms = (self._clock() - start_t) * 1000.0
                with self._cv:
                    self._total_stt_ms += elapsed_ms
                transcript = dataclasses.replace(raw, segment_id=segment.id)
                accepted, transcript, reason = self._evaluate(transcript, segment, previous_casefold)

        with self._cv:
            if accepted and transcript is not None:
                self._accepted_texts.append(transcript.text)
                self._transcripts.append(transcript)
                self._previous_accepted_casefold = transcript.text.strip().casefold()
                if self._language_fixed is None and self._language_locked is None:
                    self._language_locked = self._lock_language(transcript.language, transcript.text)
                effective = self._effective_language_locked()
                if effective is not None:
                    self._last_language = effective
            else:
                self._dropped.append((segment.id, reason or "unknown"))
            self._processed += 1
            self._cv.notify_all()

        if accepted and transcript is not None and self._on_partial is not None:
            self._on_partial(transcript)

    # -- filtering ----------------------------------------------------------------------

    @staticmethod
    def _evaluate(
        transcript: Transcript, segment: Segment, previous_casefold: str | None
    ) -> tuple[bool, Transcript, str | None]:
        """Apply the hallucination filter, in spec order. Returns (accepted, transcript,
        reason). `transcript` may come back with a collapsed `text` (the "loop" rule)."""
        if (
            transcript.no_speech_prob is not None
            and transcript.avg_logprob is not None
            and transcript.no_speech_prob > 0.6
            and transcript.avg_logprob < -1.0
        ):
            return False, transcript, "no_speech"

        if _is_empty_text(transcript.text):
            return False, transcript, "empty"

        normalized = _normalize_for_phantom_match(transcript.text)
        if normalized in _PHANTOM_PHRASES and (segment.speech_prob < 0.7 or segment.duration_s < 1.5):
            return False, transcript, "phantom"

        if _too_repetitive(transcript.text):
            return False, transcript, "repetitive"

        if _is_seed_echo(transcript.text):
            return False, transcript, "prompt_echo"

        casefolded = transcript.text.strip().casefold()
        if previous_casefold is not None and casefolded == previous_casefold:
            return False, transcript, "repeat"

        collapsed_text, changed = _collapse_loop(transcript.text)
        if changed:
            # "Nothing else remains": the whole segment was a single stuck-word run
            # (e.g. "okay okay okay okay okay") with no other content around it --
            # that is noise, not an utterance, so drop it rather than keep one word.
            if len(collapsed_text.split()) <= 1:
                return False, transcript, "loop"
            transcript = dataclasses.replace(transcript, text=collapsed_text)

        return True, transcript, None

    # -- prompt / language (call while holding self._cv) -------------------------------

    def _build_prompt_locked(self) -> str | None:
        parts: list[str] = []
        if self._config.punctuation_seed:
            seed_language = self._effective_language_locked() or self._last_language
            seed = _PUNCTUATION_SEEDS.get(seed_language or "")
            if seed:
                parts.append(seed)
        if self._prompt_terms is not None:
            terms = self._prompt_terms()
            if terms:
                parts.append("Glossary: " + ", ".join(terms) + ".")
        joined = " ".join(self._accepted_texts)
        if joined and self._config.context_chars > 0:
            parts.append(joined[-self._config.context_chars :])
        if not parts:
            return None
        prompt = " ".join(parts)
        if self._max_prompt_chars > 0 and len(prompt) > self._max_prompt_chars:
            prompt = prompt[-self._max_prompt_chars :]
        return prompt

    def _effective_language_locked(self) -> str | None:
        if self._language_fixed is not None:
            return self._language_fixed
        return self._language_locked

    @staticmethod
    def _lock_language(detected: str | None, text: str) -> str:
        lang = _LANGUAGE_ALIASES.get(detected, detected)
        if lang in _SUPPORTED_LANGUAGES:
            return lang
        script = detect_script(text)
        return _SCRIPT_TO_LANGUAGE.get(script, "en")
