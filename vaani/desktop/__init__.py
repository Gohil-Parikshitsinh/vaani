"""Windows desktop layer for Vaani (global hotkey, text injection, active-app detection,
microphone capture). Every module here must import cleanly on Linux: ctypes.windll /
ctypes.WinDLL and sounddevice are only touched inside functions, or behind
`sys.platform == "win32"`, never at module import time. vaani/desktop/win32.py holds the
Win32 ctypes structures (INPUT/KEYBDINPUT/...) shared by hotkey.py and inject.py; it is pure
data definitions, so it too imports cleanly everywhere.
"""
from __future__ import annotations

from vaani.desktop.audio import (
    FrameAssembler,
    MicrophoneSource,
    PrerollGate,
    StreamResampler,
    resolve_device,
)
from vaani.desktop.hotkey import Chord, ChordStateMachine, WindowsHotkeyListener, parse_chord
from vaani.desktop.inject import (
    InjectStrategy,
    KeyEvent,
    Plan,
    WindowsInjector,
    build_key_events,
    chunk,
    own_process_elevated,
    plan_injection,
    utf16_units,
)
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
from vaani.desktop.window import WindowsForegroundApp, app_profile, exe_from_path, resolve_uwp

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
    "Chord",
    "ChordStateMachine",
    "parse_chord",
    "WindowsHotkeyListener",
    "InjectStrategy",
    "Plan",
    "KeyEvent",
    "utf16_units",
    "plan_injection",
    "build_key_events",
    "chunk",
    "own_process_elevated",
    "WindowsInjector",
    "exe_from_path",
    "resolve_uwp",
    "app_profile",
    "WindowsForegroundApp",
    "FrameAssembler",
    "StreamResampler",
    "PrerollGate",
    "resolve_device",
    "MicrophoneSource",
]
