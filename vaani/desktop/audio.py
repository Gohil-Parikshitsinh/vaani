"""Microphone capture for live dictation.

Pure, platform-independent logic (`FrameAssembler`, `StreamResampler`, `PrerollGate`,
`resolve_device`) is fully unit-tested on Linux. `MicrophoneSource` is the thin Windows/
hardware layer around `sounddevice`; it imports `sounddevice` lazily inside `open()`, never
at module import time, so `import vaani.desktop.audio` stays safe on Linux.

Note: the wake-word assistant (`python -m vaani`) also opens the microphone; dictation and
the assistant are separate commands for now and are not meant to run at the same time.
"""
from __future__ import annotations

import queue
import threading
from collections import deque

import numpy as np

from vaani.desktop.interfaces import AudioError
from vaani.desktop.settings import DesktopSettings
from vaani.dictation.types import FRAME_SAMPLES, SAMPLE_RATE


class FrameAssembler:
    """Accepts audio blocks of any length (int16 or float32, mono or multi-channel),
    downmixes to mono int16, and emits exact `frame_samples`-length frames, carrying any
    leftover samples to the next call."""

    def __init__(self, frame_samples: int = FRAME_SAMPLES) -> None:
        if frame_samples <= 0:
            raise ValueError(f"frame_samples must be positive, got {frame_samples}")
        self._frame_samples = frame_samples
        self._carry = np.zeros(0, dtype=np.int16)

    def reset(self) -> None:
        self._carry = np.zeros(0, dtype=np.int16)

    def push(self, block: np.ndarray) -> list[np.ndarray]:
        """Returns zero or more complete int16 frames of `frame_samples` samples each."""
        mono = _to_mono_int16(block)
        buf = np.concatenate([self._carry, mono]) if len(self._carry) else mono
        n = len(buf)
        cut = (n // self._frame_samples) * self._frame_samples
        frames = [buf[start : start + self._frame_samples].copy() for start in range(0, cut, self._frame_samples)]
        self._carry = buf[cut:].copy()
        return frames


def _to_mono_int16(block: np.ndarray) -> np.ndarray:
    arr = np.asarray(block)
    if arr.ndim == 1:
        channels_merged = arr
    elif arr.ndim == 2:
        channels_merged = arr
    else:
        raise ValueError(f"expected a 1-D or 2-D audio block, got {arr.ndim}-D")

    is_float = np.issubdtype(arr.dtype, np.floating)
    if not is_float and arr.dtype != np.int16:
        raise ValueError(f"unsupported audio dtype {arr.dtype!r}; expected int16 or float32")

    mono = channels_merged.astype(np.float64)
    if mono.ndim == 2:
        mono = mono.mean(axis=1)

    if is_float:
        scaled = np.clip(mono, -1.0, 1.0) * 32767.0
        return scaled.astype(np.int16)
    return np.clip(mono, -32768, 32767).astype(np.int16)


class StreamResampler:
    """Streaming linear resampler from `src_rate` to `dst_rate`.

    Keeps its fractional output position and the last sample of the previous block so that
    a block boundary produces no click or drift: the result is the same as resampling the
    whole stream at once, just computed incrementally. Pass-through (identity) when the
    rates match. Preserves the input dtype (int16 or float).
    """

    def __init__(self, src_rate: int, dst_rate: int = SAMPLE_RATE) -> None:
        if src_rate <= 0 or dst_rate <= 0:
            raise ValueError("sample rates must be positive")
        self._src_rate = src_rate
        self._dst_rate = dst_rate
        self._ratio = src_rate / dst_rate
        self.reset()

    def reset(self) -> None:
        self._pos = 0.0  # global input-sample position of the next output sample
        self._total_in = 0  # count of input samples consumed so far
        self._carry: float | None = None  # last input sample (for boundary interpolation)

    def push(self, block: np.ndarray) -> np.ndarray:
        if self._src_rate == self._dst_rate:
            return np.asarray(block)

        arr = np.asarray(block)
        if arr.ndim != 1:
            raise ValueError(f"StreamResampler expects 1-D blocks, got {arr.ndim}-D")
        dtype = arr.dtype
        data = arr.astype(np.float64)

        if self._carry is not None:
            extended = np.concatenate(([self._carry], data))
            offset = self._total_in - 1
        else:
            extended = data
            offset = self._total_in

        out: list[float] = []
        max_local = len(extended) - 2  # last local index i such that i and i+1 both exist
        if max_local >= 0:
            while True:
                local = self._pos - offset
                i = int(np.floor(local))
                if i > max_local:
                    break
                if i < 0:
                    # Output position is behind all data we have ever seen (can only happen
                    # if pos somehow fell before the stream start); skip it rather than
                    # reading out of bounds.
                    self._pos += self._ratio
                    continue
                frac = local - i
                sample = extended[i] * (1.0 - frac) + extended[i + 1] * frac
                out.append(sample)
                self._pos += self._ratio

        if len(data) > 0:
            self._carry = float(data[-1])
        self._total_in += len(data)

        if not out:
            return np.zeros(0, dtype=dtype)
        result = np.array(out, dtype=np.float64)
        if dtype == np.int16:
            return np.clip(result, -32768, 32767).astype(np.int16)
        return result.astype(dtype)


class PrerollGate:
    """Keeps the most recent `preroll_frames` frames while idle; `start()` releases them
    first, then live frames are forwarded as they are pushed; `stop()` goes back to idle and
    drops anything queued but not yet read.

    Thread-safe: `push()` is called from the audio callback thread, `start()`/`stop()`/
    `read()` from the app thread. `push()` and `stop()` serialize on a lock so a frame can
    never be queued by a push that straddles a stop() call; `read()` blocks on `queue.Queue`
    (itself thread-safe) without holding that lock, so it never blocks `push()`.
    """

    def __init__(self, preroll_frames: int) -> None:
        if preroll_frames < 0:
            raise ValueError(f"preroll_frames must be >= 0, got {preroll_frames}")
        self._preroll_frames = preroll_frames
        self._lock = threading.Lock()
        self._ring: deque[np.ndarray] = deque(maxlen=preroll_frames or None)
        self._queue: "queue.Queue[np.ndarray]" = queue.Queue()
        self._capturing = False

    def push(self, frame: np.ndarray) -> None:
        with self._lock:
            if self._capturing:
                self._queue.put_nowait(frame)
            elif self._preroll_frames > 0:
                self._ring.append(frame)

    def start(self) -> None:
        with self._lock:
            for frame in self._ring:
                self._queue.put_nowait(frame)
            self._ring.clear()
            self._capturing = True

    def stop(self) -> None:
        with self._lock:
            self._capturing = False
            while True:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break

    def read(self, timeout_s: float) -> np.ndarray | None:
        try:
            return self._queue.get(timeout=timeout_s)
        except queue.Empty:
            return None


def resolve_device(spec: str | None, devices: list[dict]) -> int | None:
    """Resolve a device spec to a `sounddevice` device index.

    None -> default input device (returns None, the sounddevice default). A string of
    digits -> that index, unchecked. Otherwise, a case-insensitive substring match against
    the name of an input-capable device (`max_input_channels > 0`) in `devices`; no match or
    more than one match raises AudioError listing the available input devices.
    """
    if spec is None:
        return None
    spec = spec.strip()
    if spec.lstrip("+-").isdigit():
        return int(spec)

    candidates = [(i, d) for i, d in enumerate(devices) if d.get("max_input_channels", 0) > 0]
    needle = spec.lower()
    matches = [(i, d) for i, d in candidates if needle in str(d.get("name", "")).lower()]

    def _listing(items: list[tuple[int, dict]]) -> str:
        return ", ".join(f"{i}: {d.get('name', '?')}" for i, d in items)

    if len(matches) == 1:
        return matches[0][0]
    if not matches:
        raise AudioError(
            f"no input device matching {spec!r}; available input devices: {_listing(candidates)}"
        )
    raise AudioError(
        f"device {spec!r} is ambiguous, matches {len(matches)} input devices "
        f"({_listing(matches)}); available input devices: {_listing(candidates)}"
    )


def _preroll_frame_count(preroll_ms: float) -> int:
    return max(0, int(round(preroll_ms / 1000.0 * SAMPLE_RATE / FRAME_SAMPLES)))


class MicrophoneSource:
    """`AudioSource` backed by a `sounddevice.InputStream`, opened once and left running for
    the lifetime of the app so pressing the hotkey has no device start-up delay.

    Note: the wake-word assistant (`python -m vaani`) also opens the microphone; dictation
    and the assistant are separate commands for now and must not be run at the same time.
    """

    def __init__(self, settings: DesktopSettings) -> None:
        self._settings = settings
        self._gate = PrerollGate(_preroll_frame_count(settings.preroll_ms))
        self._assembler = FrameAssembler()
        self._resampler: StreamResampler | None = None
        self._stream = None
        self._pending_error: AudioError | None = None
        self.overflows = 0

    def open(self) -> None:
        import sounddevice as sd  # lazy: keep this module importable without sounddevice

        devices = sd.query_devices()
        device_index = resolve_device(self._settings.mic_device, devices)

        def _callback(indata, frames, time_info, status) -> None:  # pragma: no cover - needs hardware
            if status and getattr(status, "input_overflow", False):
                self.overflows += 1
            try:
                block = indata[:, 0] if indata.ndim == 2 and indata.shape[1] == 1 else indata
                if self._resampler is not None:
                    block = self._resampler.push(block)
                for frame in self._assembler.push(block):
                    self._gate.push(frame)
            except Exception as exc:
                self._pending_error = AudioError(f"microphone callback failed: {exc}")

        try:
            stream = sd.InputStream(
                device=device_index,
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=FRAME_SAMPLES,
                callback=_callback,
            )
            stream.start()
        except Exception as exc:
            try:
                info = sd.query_devices(device_index, "input") if device_index is not None else sd.query_devices(kind="input")
                src_rate = int(round(info["default_samplerate"]))
            except Exception:
                raise AudioError(f"could not open microphone: {exc}") from exc
            self._resampler = StreamResampler(src_rate, SAMPLE_RATE)
            try:
                stream = sd.InputStream(
                    device=device_index,
                    samplerate=src_rate,
                    channels=1,
                    dtype="int16",
                    callback=_callback,
                )
                stream.start()
            except Exception as exc2:
                raise AudioError(f"could not open microphone at {src_rate} Hz either: {exc2}") from exc2
        self._stream = stream

    def start_capture(self) -> None:
        self._pending_error = None
        self._gate.start()

    def stop_capture(self) -> None:
        self._gate.stop()

    def read(self, timeout_s: float) -> np.ndarray | None:
        if self._pending_error is not None:
            error, self._pending_error = self._pending_error, None
            raise error
        return self._gate.read(timeout_s)

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
