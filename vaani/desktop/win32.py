"""Shared Win32 ctypes bindings used by more than one vaani.desktop module (currently
hotkey.py and inject.py, both building SendInput's INPUT structures). Pure data/type
definitions only -- no WinDLL loading happens here, so importing this module is safe on any
platform, including Linux.

Deliberately not ctypes.wintypes: its DWORD/ULONG are plain c_ulong, which is 8 bytes on
64-bit Linux (the host's native "unsigned long") but must be 4 bytes to match the real Win32
ABI on every platform Vaani targets. Defining explicit fixed-width aliases gives the correct
struct layout (and the right ctypes.sizeof(INPUT): 40 on 64-bit, 28 on 32-bit) regardless of
host OS, so it can be verified even without a Windows machine.
"""
from __future__ import annotations

import ctypes

DWORD = ctypes.c_uint32
WORD = ctypes.c_uint16
LONG = ctypes.c_int32
UINT = ctypes.c_uint32
BOOL = ctypes.c_int32
HANDLE = ctypes.c_void_p

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", WORD),
        ("wScan", WORD),
        ("dwFlags", DWORD),
        ("time", DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", LONG),
        ("dy", LONG),
        ("mouseData", DWORD),
        ("dwFlags", DWORD),
        ("time", DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", DWORD),
        ("wParamL", WORD),
        ("wParamH", WORD),
    ]


class _INPUTUnion(ctypes.Union):
    # Must include mi/hi even though callers only ever send ki, or ctypes computes the wrong
    # union (and therefore struct) size -- SendInput rejects/mis-reads an INPUT whose cbSize
    # is wrong.
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", DWORD), ("u", _INPUTUnion)]
