"""faster-whisper-backed Transcriber (1A protocol implementation).

`faster_whisper` is imported lazily, inside `WhisperTranscriber.__init__` only, so that
`import vaani.dictation` (and this module itself) never pulls in the model-loading
machinery or triggers a download. The model is loaded once per `WhisperTranscriber`
instance and reused for every `transcribe()` call.
"""
from __future__ import annotations

import importlib.util
import sys

import numpy as np

from vaani.dictation.types import SAMPLE_RATE, Transcript


def models_available() -> bool:
    """True only if `faster_whisper` can be imported. Does not load a model."""
    if "faster_whisper" in sys.modules:
        return True
    try:
        return importlib.util.find_spec("faster_whisper") is not None
    except (ImportError, ValueError):
        # find_spec() can raise ValueError for a module present in sys.modules
        # without a usable __spec__ (e.g. a hand-built test double).
        return False


class WhisperTranscriber:
    """Wraps a faster-whisper `WhisperModel`. Always runs on CPU by default (no CUDA
    on the owner's machine). Decoding is deterministic: temperature 0, no fallback
    temperature loop, beam size from settings, and VAD disabled (the segmenter already
    did that job) so Whisper never re-splits or silently drops what it was given.
    """

    #: exposed so tests/callers can check availability without constructing an instance.
    models_available = staticmethod(models_available)

    def __init__(
        self,
        model_size: str = "small",
        *,
        compute_type: str = "int8",
        device: str = "cpu",
        beam_size: int = 1,
        cpu_threads: int = 0,
    ) -> None:
        from faster_whisper import WhisperModel  # lazy: keep faster_whisper out of import time

        self._beam_size = beam_size
        kwargs = dict(device=device, compute_type=compute_type, cpu_threads=cpu_threads)
        # Load from the local cache first. Without local_files_only, faster-whisper asks the
        # Hugging Face Hub whether the model changed on EVERY start, even when it is already
        # downloaded: a network round trip on each launch (seconds, or a long stall on a slow or
        # flaky connection) from an app that promises to run offline. Only a model that is not
        # cached yet (first run, or a newly picked size) goes to the network, once.
        try:
            self._model = WhisperModel(model_size, local_files_only=True, **kwargs)
        except Exception:  # not in the local cache yet (faster-whisper raises various types)
            self._model = WhisperModel(model_size, **kwargs)

    def transcribe(
        self, audio: np.ndarray, *, prompt: str | None = None, language: str | None = None
    ) -> Transcript:
        samples = audio.astype(np.float32) / 32768.0
        segments, info = self._model.transcribe(
            samples,
            language=language,
            initial_prompt=prompt,
            beam_size=self._beam_size,
            temperature=0.0,
            condition_on_previous_text=False,
            vad_filter=False,
            without_timestamps=True,
        )
        segments = list(segments)
        text = "".join(seg.text for seg in segments).strip()

        avg_logprob: float | None = None
        no_speech_prob: float | None = None
        if segments:
            total_weight = 0.0
            weighted_sum = 0.0
            max_no_speech = 0.0
            have_no_speech = False
            for seg in segments:
                duration = max(0.0, float(seg.end) - float(seg.start))
                weight = duration if duration > 0 else 1.0
                total_weight += weight
                if seg.avg_logprob is not None:
                    weighted_sum += seg.avg_logprob * weight
                if seg.no_speech_prob is not None:
                    have_no_speech = True
                    max_no_speech = max(max_no_speech, seg.no_speech_prob)
            if total_weight > 0:
                avg_logprob = weighted_sum / total_weight
            if have_no_speech:
                no_speech_prob = max_no_speech

        return Transcript(
            segment_id=-1,
            text=text,
            language=info.language,
            avg_logprob=avg_logprob,
            no_speech_prob=no_speech_prob,
        )

    def warmup(self) -> None:
        """Run one throwaway transcription on silence so the first real call does not
        pay the (much larger) first-inference cost."""
        silence = np.zeros(SAMPLE_RATE, dtype=np.int16)
        self.transcribe(silence)
