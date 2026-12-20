"""One dictation engine per Windows session.

Two Vaani backends running at once (a `python -m vaani serve` left open in a terminal plus the
desktop app's own sidecar, or a backend orphaned when `npm run tauri dev` was stopped) each
install their own low-level keyboard hook, so every dictation gets typed twice. A named Win32
mutex makes the second one refuse to start, with a message saying why, instead.

The mutex lives in the `Local\\` namespace (this logon session only) and is released
automatically by Windows when the owning process exits, even if it crashes, so a stale lock
can never block the next start.

Win32 is only touched inside methods, like the rest of vaani/desktop/, so this module imports
cleanly on Linux, where `acquire()` is a no-op that always succeeds.
"""
from __future__ import annotations

import ctypes
import sys

from vaani.desktop.interfaces import DesktopError

MUTEX_NAME = "Local\\Vaani.DictationEngine"
_ERROR_ALREADY_EXISTS = 183


class AnotherInstanceError(DesktopError):
    """Another Vaani dictation engine already owns the shortcut on this PC."""


class InstanceLock:
    """`acquire()` -> True if this process now owns the lock; `release()` is idempotent."""

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self._name = name
        self._handle = None

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return True
        if self._handle is not None:
            return True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.CreateMutexW(None, False, self._name)
        err = ctypes.get_last_error()
        if not handle:
            # Could not even create/open it (very unusual): do not block dictation over it.
            return True
        if err == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is None:
            return
        handle, self._handle = self._handle, None
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle(handle)
        except OSError:
            pass
