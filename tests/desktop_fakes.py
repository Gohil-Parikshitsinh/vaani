"""Reusable test fakes for the Phase 2 desktop layer (2B-2F). No real hotkey, Win32, or mic."""
from __future__ import annotations

from collections import deque
from typing import Callable

import numpy as np

from vaani.desktop.interfaces import (
    AppInfo,
    HotkeyEvent,
    InjectMethod,
    InjectResult,
    dispatch_hotkey_callback,
)


class FakeHotkey:
    """start(cb) stores the callback; fire(event, chord) calls it, as the real listener's
    thread would -- including backward compatibility for a legacy one-argument callback (see
    `dispatch_hotkey_callback`). `chord` defaults to "dictate" (the pre-3A-and-only chord), so
    existing single-chord tests that call `fire(event)` keep working unchanged.
    """

    def __init__(self) -> None:
        self._callback: Callable[..., None] | None = None
        self.running = False
        self.start_calls = 0
        self.stop_calls = 0

    def start(self, callback: Callable[..., None]) -> None:
        self._callback = callback
        self.running = True
        self.start_calls += 1

    def stop(self) -> None:
        self.running = False
        self.stop_calls += 1

    def fire(self, event: HotkeyEvent, chord: str = "dictate") -> None:
        if self._callback is not None:
            dispatch_hotkey_callback(self._callback, event, chord)


class FakeInjector:
    """Records every (text, app) call; always returns the configured InjectResult method."""

    def __init__(self, result_method: InjectMethod = InjectMethod.TYPED) -> None:
        self.result_method = result_method
        self.calls: list[tuple[str, AppInfo | None]] = []

    def inject(self, text: str, *, app: AppInfo | None = None) -> InjectResult:
        self.calls.append((text, app))
        return InjectResult(method=self.result_method, chars=len(text), elapsed_ms=0.0, error=None)


class FakeForegroundApp:
    """Returns the given AppInfo list in turn; the last one repeats once exhausted."""

    def __init__(self, apps: list[AppInfo]) -> None:
        if not apps:
            raise ValueError("FakeForegroundApp needs at least one AppInfo")
        self._apps = list(apps)
        self._i = 0
        self.calls = 0

    def current(self) -> AppInfo:
        self.calls += 1
        index = min(self._i, len(self._apps) - 1)
        self._i += 1
        return self._apps[index]


class FakeAudioSource:
    """Honors open/start_capture/stop_capture/read/close semantics; returns None when exhausted.

    `preroll` frames are only released once start_capture() is called (matching the real
    AudioSource's pre-roll buffer being flushed at capture start); `frames` are the ones
    forwarded while capturing after that.
    """

    def __init__(self, frames: list[np.ndarray], preroll: list[np.ndarray] | None = None) -> None:
        self._frames = list(frames)
        self._preroll = list(preroll) if preroll else []
        self._queue: deque[np.ndarray] = deque()
        self.opened = False
        self.capturing = False
        self.overflows = 0
        self.open_calls = 0
        self.start_calls = 0
        self.stop_calls = 0
        self.close_calls = 0

    def open(self) -> None:
        self.opened = True
        self.open_calls += 1

    def start_capture(self) -> None:
        self.capturing = True
        self._queue = deque(self._preroll + self._frames)
        self.start_calls += 1

    def stop_capture(self) -> None:
        self.capturing = False
        self.stop_calls += 1

    def read(self, timeout_s: float) -> np.ndarray | None:
        if not self.capturing or not self._queue:
            return None
        return self._queue.popleft()

    def close(self) -> None:
        self.opened = False
        self.capturing = False
        self.close_calls += 1
