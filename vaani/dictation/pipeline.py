"""DictationSession: joins 1A-1F into one long-lived object that Phase 2 (hotkey +
injector) will drive -- hotkey press -> begin(), feed microphone frames -> feed(),
release -> end() -- and `build_session()`, the real factory used by both the file CLI
(`__main__.py`) and, later, Phase 2.

Heavy imports (faster_whisper, onnxruntime, Ollama's network client) stay inside
`build_session()` so importing this module, and `vaani.dictation` as a whole, pulls in
none of them.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from vaani.dictation.config import DictationConfig
from vaani.dictation.dictionary import Dictionary
from vaani.dictation.interfaces import DictationError, LLM, Transcriber, VAD
from vaani.dictation.postprocess import PostProcessor
from vaani.dictation.profiles import PROFILES, Profile, profile_for_app
from vaani.dictation.segmenter import Segmenter
from vaani.dictation.streaming import StreamingTranscriber
from vaani.dictation.timing import CLEANUP_DONE, SPEECH_END, STT_DONE, Tracer
from vaani.dictation.types import (
    CleanupPath,
    ErrorEvent,
    FinalEvent,
    PartialEvent,
    Result,
    SpeakingEvent,
    Transcript,
)

logger = logging.getLogger(__name__)

# Sentinel distinguishing "profile left at its default" (app, if given, decides it) from
# an explicit `profile="neutral"` call (which must win over `app` either way).
_UNSET = object()


class DictationSession:
    """One long-lived object per app run: one `Segmenter`, one `StreamingTranscriber`,
    reused for every utterance via `begin()` / `feed()` / `end()` / `cancel()`.

    `begin/feed/end/cancel` are meant to be called from a single thread (the app's audio
    thread), except `cancel()`, which may be called from another thread to abort an
    in-progress utterance; a single lock around every public method's state keeps that
    safe (at the cost of `cancel()` blocking until any in-flight call finishes, rather
    than interrupting it instantly -- acceptable here since cancellation only needs to
    be safe, not instantaneous).
    """

    def __init__(
        self,
        *,
        vad: VAD,
        transcriber: Transcriber,
        postprocessor: PostProcessor,
        config: DictationConfig,
        dictionary: Dictionary | None = None,
        on_event: Callable[[object], None] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._config = config
        self._dictionary = dictionary
        self._on_event = on_event
        self._clock = clock
        self._lock = threading.RLock()

        self._segmenter = Segmenter(vad, config)
        self._segmenter.on_speaking(self._handle_speaking_change)

        prompt_terms = (lambda: dictionary.prompt_terms()) if dictionary is not None else None
        self._streaming = StreamingTranscriber(
            transcriber,
            config=config,
            prompt_terms=prompt_terms,
            on_partial=self._handle_partial,
            clock=clock,
        )
        self._postprocessor = postprocessor

        self._active = False
        self._current_profile: Profile = PROFILES["neutral"]
        self._tracer: Tracer | None = None
        self._segment_count = 0

    # -- context manager --------------------------------------------------------------

    def __enter__(self) -> "DictationSession":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- public API ---------------------------------------------------------------------

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def begin(
        self,
        *,
        language: str | None = None,
        profile: str | Profile = _UNSET,  # type: ignore[assignment]
        app: str | None = None,
    ) -> None:
        """Start a new utterance. Resets the segmenter/VAD and starts the streaming
        transcriber. `profile`, left unset, is taken from `app` via `profile_for_app`;
        an explicitly given `profile` always wins over `app`."""
        with self._lock:
            if self._active:
                raise DictationError("begin() called while an utterance is already active")
            self._current_profile = self._resolve_profile(profile, app)
            self._segment_count = 0
            self._segmenter.reset()
            self._streaming.start(language=language)
            self._tracer = Tracer(clock=self._clock)
            self._tracer.start()
            self._active = True

    def feed(self, frame) -> None:
        """Push one FRAME_SAMPLES-sample int16 frame; submits any segment(s) it closes."""
        with self._lock:
            if not self._active:
                raise DictationError("feed() called before begin()")
            for segment in self._segmenter.push(frame):
                self._segment_count += 1
                self._streaming.submit(segment)

    def end(self, timeout_s: float | None = None) -> Result:
        """Hotkey released: close out the utterance and return its Result."""
        with self._lock:
            if not self._active:
                raise DictationError("end() called before begin()")
            tracer = self._tracer
            profile = self._current_profile
            assert tracer is not None
            utterance = None
            try:
                for segment in self._segmenter.flush():
                    self._segment_count += 1
                    self._streaming.submit(segment)
                tracer.mark(SPEECH_END)

                utterance = self._streaming.finish(timeout_s=timeout_s)
                tracer.mark(STT_DONE)

                outcome = self._postprocessor.process(
                    utterance.text, language=utterance.language, profile=profile
                )
                tracer.mark(CLEANUP_DONE)

                if outcome.text:
                    self._apply_dictionary_learning(outcome.text, utterance.language)

                timings = tracer.report()
                timings["stt_wait_ms"] = round(utterance.stt_wait_ms, 1)
                timings["total_stt_ms"] = round(utterance.total_stt_ms, 1)
                if outcome.llm_ms is not None:
                    timings["llm_ms"] = round(outcome.llm_ms, 1)

                result = Result(
                    raw_text=utterance.text,
                    final_text=outcome.text,
                    language=utterance.language,
                    path=outcome.path,
                    timings_ms=timings,
                    segments=self._segment_count,
                    fallback_reason=outcome.fallback_reason,
                )
                self._safe_emit(FinalEvent(result))
                return result
            except Exception as exc:  # unexpected failure: 1E/1F already absorb their own
                logger.exception("unexpected error in DictationSession.end()")
                result = self._error_result(tracer, utterance, exc)
                self._safe_emit(ErrorEvent(code="pipeline_error", message=f"{type(exc).__name__}: {exc}"))
                self._safe_emit(FinalEvent(result))
                return result
            finally:
                self._active = False

    def cancel(self) -> None:
        """Drop the current utterance (if any): no learning, no FinalEvent. Safe to
        call when idle. `flush()` itself fires `SpeakingEvent(False)` if speaking."""
        with self._lock:
            if not self._active:
                return
            self._segmenter.flush()
            try:
                self._streaming.finish(timeout_s=0)
            except DictationError:
                pass
            self._active = False

    def close(self) -> None:
        """Stop the streaming worker and close the dictionary. Idempotent."""
        with self._lock:
            self._active = False
        self._streaming.close()
        if self._dictionary is not None:
            self._dictionary.close()

    # -- internals ------------------------------------------------------------------------

    def _resolve_profile(self, profile: str | Profile, app: str | None) -> Profile:
        if profile is _UNSET:
            return profile_for_app(app)
        if isinstance(profile, Profile):
            return profile
        return PROFILES[profile]

    def _apply_dictionary_learning(self, final_text: str, language: str | None) -> None:
        if self._dictionary is None:
            return
        lowered = final_text.lower()
        terms = [t for t in self._dictionary.terms() if t.lower() in lowered]
        self._dictionary.record_use(terms)
        self._dictionary.learn(final_text, language)

    def _error_result(self, tracer: Tracer, utterance, exc: Exception) -> Result:
        try:
            tracer.mark(CLEANUP_DONE)
        except ValueError:
            pass
        timings = tracer.report()
        if utterance is not None:
            timings["stt_wait_ms"] = round(utterance.stt_wait_ms, 1)
            timings["total_stt_ms"] = round(utterance.total_stt_ms, 1)
        return Result(
            raw_text=utterance.text if utterance is not None else "",
            final_text="",
            language=utterance.language if utterance is not None else None,
            path=CleanupPath.NONE,
            timings_ms=timings,
            segments=self._segment_count,
            fallback_reason=f"error: {type(exc).__name__}",
        )

    def _handle_speaking_change(self, speaking: bool) -> None:
        self._safe_emit(SpeakingEvent(speaking))

    def _handle_partial(self, transcript: Transcript) -> None:
        # Runs on StreamingTranscriber's own worker thread, not the audio thread.
        self._safe_emit(PartialEvent(segment_id=transcript.segment_id, text=transcript.text))

    def _safe_emit(self, event: object) -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(event)
        except Exception:  # an on_event callback must never break the session
            logger.exception("on_event callback raised for %r; dropping it", event)


def build_session(
    config: DictationConfig | None = None,
    *,
    whisper_model: str = "small",
    use_llm: bool = True,
    llm_model: str | None = None,
    warmup: bool = False,
    on_event: Callable[[object], None] | None = None,
    log: Callable[..., None] = print,
) -> DictationSession:
    """The real factory: wires real VAD/transcriber/LLM/dictionary. Used by the file CLI
    (`__main__.py`) and, later, by Phase 2's hotkey-driven app."""
    from vaani.dictation.ollama_client import OllamaLLM
    from vaani.dictation.vad import EnergyVAD, SileroVAD
    from vaani.dictation.whisper_backend import WhisperTranscriber

    config = config if config is not None else DictationConfig.from_env()

    try:
        vad: VAD = SileroVAD()
        log("VAD: SileroVAD")
    except Exception as exc:  # no bundled model, onnxruntime missing, bad ONNX, ...
        log(f"warning: SileroVAD unavailable ({exc}); falling back to EnergyVAD")
        vad = EnergyVAD()

    transcriber = WhisperTranscriber(
        whisper_model, device="cpu", compute_type="int8", beam_size=config.beam_size
    )

    llm: LLM | None = None
    if not use_llm or not config.llm_enabled:
        log("LLM disabled: disabled")
    else:
        candidate = OllamaLLM(llm_model or config.llm_model)
        if candidate.available():
            llm = candidate
        else:
            log("LLM disabled: Ollama not running")

    dictionary = Dictionary(config.dictionary_path, promote_after=config.promote_after)
    postprocessor = PostProcessor(llm, config=config, dictionary=dictionary)

    session = DictationSession(
        vad=vad,
        transcriber=transcriber,
        postprocessor=postprocessor,
        config=config,
        dictionary=dictionary,
        on_event=on_event,
    )

    if warmup:
        t0 = time.perf_counter()
        transcriber.warmup()
        log(f"whisper warmup: {time.perf_counter() - t0:.2f}s")
        if llm is not None:
            t1 = time.perf_counter()
            try:
                llm.warmup()
            except Exception as exc:
                log(f"ollama warmup failed: {exc}")
            else:
                log(f"ollama warmup: {time.perf_counter() - t1:.2f}s")

    return session
