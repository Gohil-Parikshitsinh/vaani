"""Protocols and data types shared by the Phase 2 desktop layer (hotkey, injection, active-app
detection, microphone capture). Pure contracts only: no ctypes, no sounddevice, no Win32 at
import time, so this module (and anything that only imports it) loads cleanly on Linux.
"""
from __future__ import annotations

import dataclasses
from enum import Enum
from typing import Callable, Protocol, runtime_checkable

import numpy as np


class HotkeyEvent(str, Enum):
    """A transition reported by a HotkeyListener."""

    PRESS = "press"
    RELEASE = "release"
    CANCEL = "cancel"  # Esc pressed during dictation


@runtime_checkable
class HotkeyListener(Protocol):
    """Watches for the configured chord/hotkey on its own thread."""

    def start(self, callback: Callable[[HotkeyEvent], None]) -> None:
        """Begin listening. `callback` is invoked from the listener's own thread for every
        event and must return quickly -- it is not safe to block in it."""
        ...

    def stop(self) -> None:
        """Stop listening. Safe to call even if not running."""
        ...

    running: bool


class InjectMethod(str, Enum):
    """How (or whether) text ended up in the active app."""

    TYPED = "typed"
    PASTED = "pasted"
    CLIPBOARD_ONLY = "clipboard_only"  # could not inject; text left on the clipboard
    FAILED = "failed"


@dataclasses.dataclass(frozen=True)
class AppInfo:
    """Identifies the foreground app at some moment.

    exe is a lowercase executable file name (e.g. "chrome.exe"), or None if it could not be
    determined. elevated is None when elevation could not be checked (not merely unknown-false).
    """

    exe: str | None
    title: str
    pid: int | None
    elevated: bool | None


@dataclasses.dataclass(frozen=True)
class InjectResult:
    method: InjectMethod
    chars: int
    elapsed_ms: float
    error: str | None = None


@runtime_checkable
class TextInjector(Protocol):
    """Puts text into whatever has keyboard focus."""

    def inject(self, text: str, *, app: AppInfo | None = None) -> InjectResult:
        """`app`, when given, lets the injector adapt its strategy (e.g. an elevated foreground
        app blocks synthetic input)."""
        ...


@runtime_checkable
class ForegroundAppProvider(Protocol):
    """Identifies the app that currently has keyboard focus."""

    def current(self) -> AppInfo:
        ...


@runtime_checkable
class AudioSource(Protocol):
    """A 16 kHz mono int16 microphone stream with a pre-roll buffer.

    Usage: open() once to start the always-on stream; start_capture()/stop_capture() around
    each utterance (start_capture also releases the buffered pre-roll audio); read() during
    capture; close() when done with the device entirely.
    """

    def open(self) -> None:
        ...

    def start_capture(self) -> None:
        """Begin forwarding frames to read(), including whatever pre-roll audio was buffered
        while the stream was open but not capturing."""
        ...

    def stop_capture(self) -> None:
        ...

    def read(self, timeout_s: float) -> np.ndarray | None:
        """The next FRAME_SAMPLES-sample int16 frame while capturing, or None on timeout."""
        ...

    def close(self) -> None:
        ...

    overflows: int


class DesktopError(Exception):
    """Base class for vaani.desktop errors."""


class HotkeyError(DesktopError):
    """The hotkey listener could not start or failed while running."""


class InjectError(DesktopError):
    """Text injection failed in a way the caller should know about."""


class AudioError(DesktopError):
    """The microphone stream could not be opened or failed while running."""
