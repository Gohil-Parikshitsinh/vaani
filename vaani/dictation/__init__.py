"""Dictation core: shared contracts for 1B-1G (segmenter, cleaner, dictionary, streaming
transcriber, LLM post-processor, pipeline). Logic only -- no audio, models or I/O here.

vad.py's SileroVAD and whisper_backend.py's WhisperTranscriber import onnxruntime and
faster_whisper lazily inside their own methods, so importing this package stays free of
onnxruntime/faster_whisper/sounddevice/openwakeword and makes no network calls until a
caller actually instantiates one of them.
"""
from __future__ import annotations

from vaani.dictation.audio_io import read_wav
from vaani.dictation.cleaner import clean, detect_script
from vaani.dictation.config import DictationConfig, ms_to_frames
from vaani.dictation.dictionary import Dictionary
from vaani.dictation.interfaces import (
    LLM,
    VAD,
    DictationError,
    LLMError,
    LLMTimeout,
    Transcriber,
)
from vaani.dictation.ollama_client import OllamaLLM
from vaani.dictation.phonetic import phonetic_key
from vaani.dictation.pipeline import DictationSession, build_session
from vaani.dictation.postprocess import CleanupOutcome, PostProcessor, probe_llm_latency
from vaani.dictation.profiles import PROFILES, Profile, profile_for_app
from vaani.dictation.segmenter import Segmenter
from vaani.dictation.streaming import StreamingTranscriber, UtteranceTranscript
from vaani.dictation.timing import (
    CLEANUP_DONE,
    INJECT_DONE,
    SPEECH_END,
    STT_DONE,
    Tracer,
)
from vaani.dictation.types import (
    FRAME_MS,
    FRAME_SAMPLES,
    SAMPLE_RATE,
    CleanupPath,
    ErrorEvent,
    FinalEvent,
    PartialEvent,
    Result,
    Segment,
    SpeakingEvent,
    Transcript,
    frames_from_audio,
)
from vaani.dictation.vad import EnergyVAD, SileroVAD, find_silero_model
from vaani.dictation.whisper_backend import WhisperTranscriber

__all__ = [
    "SAMPLE_RATE",
    "FRAME_SAMPLES",
    "FRAME_MS",
    "Segment",
    "Transcript",
    "CleanupPath",
    "Result",
    "SpeakingEvent",
    "PartialEvent",
    "FinalEvent",
    "ErrorEvent",
    "frames_from_audio",
    "VAD",
    "Transcriber",
    "LLM",
    "DictationError",
    "LLMError",
    "LLMTimeout",
    "DictationConfig",
    "ms_to_frames",
    "Tracer",
    "SPEECH_END",
    "STT_DONE",
    "CLEANUP_DONE",
    "INJECT_DONE",
    "SileroVAD",
    "EnergyVAD",
    "find_silero_model",
    "Segmenter",
    "clean",
    "detect_script",
    "Dictionary",
    "phonetic_key",
    "StreamingTranscriber",
    "UtteranceTranscript",
    "WhisperTranscriber",
    "PostProcessor",
    "CleanupOutcome",
    "probe_llm_latency",
    "OllamaLLM",
    "PROFILES",
    "Profile",
    "profile_for_app",
    "DictationSession",
    "build_session",
    "read_wav",
]
