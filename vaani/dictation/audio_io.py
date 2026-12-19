"""WAV reading/resampling shared by the file CLI (`__main__.py`) and the owner-run live
scripts (`tests/live_transcribe.py`).

stdlib `wave` only -- no new dependency. Downmixes any channel count, converts 8/16/24/
32-bit integer PCM to int16, and linearly resamples to `SAMPLE_RATE` (16 kHz) when the
file isn't already at that rate. Anything `wave` itself can't open as plain integer PCM
(MP3, IEEE-float WAV, ADPCM/u-law/a-law WAV, a truncated/corrupt file, ...) is reported
as a clear `ValueError` rather than a confusing low-level exception.
"""
from __future__ import annotations

import logging
import wave
from pathlib import Path

import numpy as np

from vaani.dictation.types import SAMPLE_RATE

logger = logging.getLogger(__name__)

_UNSUPPORTED_HINT = "convert to 16-bit PCM WAV"


def read_wav(path: str | Path) -> np.ndarray:
    """Read `path` and return int16 mono audio at `SAMPLE_RATE` (16 kHz).

    Raises ValueError (with a message suggesting conversion to 16-bit PCM WAV) for
    anything `wave` cannot open as plain integer PCM, or an unsupported sample width.
    """
    path = Path(path)
    try:
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            rate = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
    except (wave.Error, EOFError, OSError) as exc:
        raise ValueError(
            f"{path}: not a readable PCM WAV file ({exc}); {_UNSUPPORTED_HINT}"
        ) from exc

    audio = _decode_pcm(raw, sampwidth, path)

    if channels > 1 and len(audio) > 0:
        usable = (len(audio) // channels) * channels
        audio = audio[:usable].reshape(-1, channels).astype(np.float64).mean(axis=1)
        audio = np.clip(audio, -32768, 32767).astype(np.int16)

    if rate != SAMPLE_RATE:
        logger.info(
            "%s: resampling %d Hz -> %d Hz (linear interpolation)", path, rate, SAMPLE_RATE
        )
        audio = _resample_linear(audio, rate, SAMPLE_RATE)

    return audio


def _decode_pcm(raw: bytes, sampwidth: int, path: Path) -> np.ndarray:
    if sampwidth == 1:
        # 8-bit WAV PCM is unsigned, centered on 128.
        unsigned = np.frombuffer(raw, dtype=np.uint8).astype(np.int16)
        return (unsigned - 128) * 256
    if sampwidth == 2:
        return np.frombuffer(raw, dtype=np.int16).copy()
    if sampwidth == 3:
        return _decode_24bit(raw)
    if sampwidth == 4:
        # Only 32-bit *integer* PCM reaches here: `wave.open` itself rejects IEEE-float
        # WAV (format tag 3) with wave.Error before read_wav() gets a chance to decode
        # anything, so there is no float-vs-int ambiguity left to resolve.
        as_int32 = np.frombuffer(raw, dtype=np.int32)
        return (as_int32 >> 16).astype(np.int16)
    raise ValueError(
        f"{path}: unsupported sample width ({sampwidth * 8}-bit PCM); {_UNSUPPORTED_HINT}"
    )


def _decode_24bit(raw: bytes) -> np.ndarray:
    """Little-endian signed 24-bit PCM -> int16, keeping the most-significant 16 bits."""
    n = len(raw) // 3
    as_bytes = np.frombuffer(raw, dtype=np.uint8)[: n * 3].reshape(n, 3)
    # Left-align each 24-bit sample into a 32-bit word (low byte 0), so the sign bit
    # lands in the right place; an arithmetic right-shift by 16 then keeps the top 16
    # bits, the same trick used for 32-bit -> 16-bit above.
    padded = np.zeros((n, 4), dtype=np.uint8)
    padded[:, 1:] = as_bytes
    as_int32 = padded.view(np.int32).reshape(n)
    return (as_int32 >> 16).astype(np.int16)


def _resample_linear(audio: np.ndarray, orig_rate: int, target_rate: int) -> np.ndarray:
    if orig_rate == target_rate or len(audio) == 0:
        return audio.astype(np.int16)
    duration_s = len(audio) / orig_rate
    n_target = max(1, int(round(duration_s * target_rate)))
    x_orig = np.linspace(0.0, duration_s, num=len(audio), endpoint=False)
    x_target = np.linspace(0.0, duration_s, num=n_target, endpoint=False)
    resampled = np.interp(x_target, x_orig, audio.astype(np.float64))
    return np.clip(resampled, -32768, 32767).astype(np.int16)
