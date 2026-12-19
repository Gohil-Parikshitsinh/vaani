"""Windows desktop layer for Vaani (global hotkey, text injection, active-app detection,
microphone capture). Every module here must import cleanly on Linux: ctypes.windll /
ctypes.WinDLL and sounddevice are only touched inside functions, or behind
`sys.platform == "win32"`, never at module import time.
"""
from __future__ import annotations

from vaani.desktop.interfaces import (
    AppInfo,
    AudioError,
    AudioSource,
    DesktopError,
    ForegroundAppProvider,
    HotkeyError,
    HotkeyEvent,
    HotkeyListener,
    InjectError,
    InjectMethod,
    InjectResult,
    TextInjector,
)

__all__ = [
    "HotkeyEvent",
    "HotkeyListener",
    "InjectMethod",
    "AppInfo",
    "InjectResult",
    "TextInjector",
    "ForegroundAppProvider",
    "AudioSource",
    "DesktopError",
    "HotkeyError",
    "InjectError",
    "AudioError",
]
