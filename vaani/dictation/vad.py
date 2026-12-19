"""Voice-activity detectors implementing the 1A `VAD` protocol.

`EnergyVAD` needs no model and is used as a fallback/test double. `SileroVAD` wraps the
real Silero ONNX model via onnxruntime, imported lazily (only inside this module's
classes, never at import time) so importing `vaani.dictation` stays free of onnxruntime.
"""
from __future__ import annotations

import importlib.util
import math
import os
import pathlib

import numpy as np

from vaani.dictation.interfaces import DictationError
from vaani.dictation.types import FRAME_SAMPLES, SAMPLE_RATE

_SILERO_FILENAME = "silero_vad.onnx"
_V5_CONTEXT_SAMPLES = 64


def find_silero_model() -> pathlib.Path:
    """Locate silero_vad.onnx without importing onnxruntime or openwakeword.

    Order: `VAANI_SILERO_PATH` env var, then the installed openwakeword package's
    resources directory (openWakeWord ships/downloads the model there). Raises
    FileNotFoundError with a fix if neither is found.
    """
    env_path = os.environ.get("VAANI_SILERO_PATH")
    if env_path:
        path = pathlib.Path(env_path)
        if path.is_file():
            return path
        raise FileNotFoundError(
            f"VAANI_SILERO_PATH={env_path!r} does not point to an existing file"
        )

    spec = importlib.util.find_spec("openwakeword")
    if spec is not None:
        search_roots: list[pathlib.Path] = []
        if spec.submodule_search_locations:
            search_roots.extend(pathlib.Path(p) for p in spec.submodule_search_locations)
        elif spec.origin:
            search_roots.append(pathlib.Path(spec.origin).parent)
        for root in search_roots:
            matches = sorted(root.rglob(_SILERO_FILENAME))
            if matches:
                return matches[0]

    raise FileNotFoundError(
        "silero_vad.onnx not found. Run Vaani once so openWakeWord downloads its models, "
        "or set VAANI_SILERO_PATH to point at a silero_vad.onnx file."
    )


class SileroVAD:
    """Real Silero VAD: a recurrent ONNX model scoring one 32 ms frame at a time.

    Supports both known Silero ONNX input signatures (inspected at load time):
    v4 (`input`, `sr`, `h`, `c`) and v5 (`input`, `state`, `sr`). State is kept between
    calls so the model sees a continuous stream, as the real one requires.
    """

    def __init__(self, model_path: pathlib.Path | None = None, threads: int = 1) -> None:
        import onnxruntime as ort  # lazy: keep onnxruntime out of module import time

        self._ort = ort
        path = model_path if model_path is not None else find_silero_model()
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = threads
        self._session = ort.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        input_names = {i.name for i in self._session.get_inputs()}
        if {"input", "sr", "h", "c"} <= input_names:
            self._version = "v4"
        elif {"input", "state", "sr"} <= input_names:
            self._version = "v5"
        else:
            raise DictationError(
                f"unrecognized Silero VAD ONNX input signature: {sorted(input_names)}"
            )
        self._context = np.zeros(_V5_CONTEXT_SAMPLES, dtype=np.float32)
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((2, 1, 64), dtype=np.float32)
        self._c = np.zeros((2, 1, 64), dtype=np.float32)
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(_V5_CONTEXT_SAMPLES, dtype=np.float32)

    def score(self, frame: np.ndarray) -> float:
        if len(frame) != FRAME_SAMPLES:
            raise ValueError(
                f"SileroVAD.score() expects a {FRAME_SAMPLES}-sample frame, got {len(frame)}"
            )
        samples = frame.astype(np.float32) / 32768.0
        sr = np.array(SAMPLE_RATE, dtype=np.int64)
        if self._version == "v4":
            feed = {
                "input": samples[np.newaxis, :],
                "sr": sr,
                "h": self._h,
                "c": self._c,
            }
            output, h_out, c_out = self._session.run(None, feed)
            self._h, self._c = h_out, c_out
        else:
            windowed = np.concatenate([self._context, samples])[np.newaxis, :]
            feed = {"input": windowed, "state": self._state, "sr": sr}
            output, state_out = self._session.run(None, feed)
            self._state = state_out
            self._context = samples[-_V5_CONTEXT_SAMPLES:]
        return float(np.asarray(output).reshape(-1)[0])


class EnergyVAD:
    """Simple model-free VAD: a logistic curve over frame RMS.

    Used as a fallback when Silero is unavailable, and in tests that don't need a
    real model.
    """

    def __init__(self, threshold_rms: float = 350.0, softness: float = 150.0) -> None:
        self._threshold = threshold_rms
        self._softness = softness

    def score(self, frame: np.ndarray) -> float:
        rms = float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))
        return 1.0 / (1.0 + math.exp(-(rms - self._threshold) / self._softness))

    def reset(self) -> None:
        pass
