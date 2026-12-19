"""Protocols and data types shared by the Phase 2 desktop layer (hotkey, injection, active-app
detection, microphone capture). Pure contracts only: no ctypes, no sounddevice, no Win32 at
import time, so this module (and anything that only imports it) loads cleanly on Linux.
"""
from __future__ import annotations

import dataclasses
import inspect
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
    """Watches for one or more configured named chords on its own thread (Phase 3A: e.g.
    "dictate" and "command")."""

    def start(self, callback: Callable[[HotkeyEvent, str], None]) -> None:
        """Begin listening. `callback` is invoked from the listener's own thread for every
        event with the event and the name of the chord it came from, and must return quickly
        -- it is not safe to block in it.

        Backward compatibility: a `callback` that only accepts one positional argument (the
        pre-3A signature, `callback(event)`) is still supported -- the listener inspects the
        callable's signature and calls it with just `event` in that case. See
        `dispatch_hotkey_callback` below, used by every implementation (and by
        `tests.desktop_fakes.FakeHotkey`)."""
        ...

    def stop(self) -> None:
        """Stop listening. Safe to call even if not running."""
        ...

    running: bool


def accepts_hotkey_chord_arg(callback: Callable[..., None]) -> bool:
    """True if `callback` can be called as `callback(event, chord)`; False if it only accepts
    the legacy one-argument `callback(event)` form.

    Decided once per callback via `inspect.signature` (counting positional parameters, or
    detecting a `*args` catch-all) rather than by trial-and-error calling: a bare `TypeError`
    raised by a 2-arg call could otherwise be confused with a `TypeError` the callback itself
    raises for unrelated reasons. Falls back to True (the new, canonical 2-arg form) when the
    signature cannot be inspected at all (some C-implemented callables) -- newly written
    callbacks are expected to take the current signature.
    """
    try:
        signature = inspect.signature(callback)
    except (TypeError, ValueError):
        return True
    params = list(signature.parameters.values())
    if any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in params):
        return True
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    return len(positional) >= 2


def dispatch_hotkey_callback(callback: Callable[..., None], event: HotkeyEvent, chord: str) -> None:
    """Call a `HotkeyListener.start()` callback with the right arity -- see
    `accepts_hotkey_chord_arg`."""
    if accepts_hotkey_chord_arg(callback):
        callback(event, chord)
    else:
        callback(event)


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
