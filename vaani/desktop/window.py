"""Active-app detection (Phase 2D): which app currently has keyboard focus, so Vaani can
pick the right tone profile (Outlook formal, WhatsApp casual, VS Code verbatim) and avoid
injecting into windows that run elevated.

Split per the Phase 2 constraint: pure decision logic (exe_from_path, resolve_uwp,
app_profile) is plain Python, fully unit-tested on Linux. WindowsForegroundApp is the thin
Win32 layer; it only touches ctypes.WinDLL inside its methods, never at import time, so this
module always imports cleanly on Linux.
"""
from __future__ import annotations

import ctypes
import sys
from typing import Mapping

from vaani.desktop.interfaces import AppInfo, ForegroundAppProvider
from vaani.dictation.profiles import Profile, profile_for_app

# Process is queried only for this (limited) information; it does not require admin rights
# to open even an elevated process, unlike PROCESS_QUERY_INFORMATION.
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TokenElevation = 20  # TOKEN_INFORMATION_CLASS.TokenElevation


def exe_from_path(path: str | None) -> str | None:
    """Lowercase executable file name from a full Windows path.

    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" -> "chrome.exe". Accepts
    forward slashes too (some APIs/tests use them), trims surrounding whitespace, and
    returns None for None/empty/whitespace-only input or a path with no file name (e.g. one
    ending in a separator).
    """
    if path is None:
        return None
    trimmed = path.strip()
    if not trimmed:
        return None
    # Normalize both separator styles, then take the final component.
    normalized = trimmed.replace("/", "\\")
    name = normalized.rsplit("\\", 1)[-1].strip()
    return name.lower() or None


def resolve_uwp(frame_host_pid: int, children: list[tuple[int, str]]) -> str:
    """UWP/Store apps (WhatsApp desktop, Calculator, Mail, ...) report
    "applicationframehost.exe" as the foreground process; the real app lives in a child
    window owned by a different process. `children` is a list of (pid, exe) pairs for the
    foreground window's child windows, in enumeration order. Returns the exe of the first
    child whose pid differs from `frame_host_pid`, or "applicationframehost.exe" if every
    child shares the frame host's pid (or there are no children) -- i.e. we could not find
    the real app, so we keep what we know.
    """
    for pid, exe in children:
        if pid != frame_host_pid:
            return exe
    return "applicationframehost.exe"


def app_profile(app: AppInfo, overrides: Mapping[str, str] | None = None) -> Profile:
    """Thin wrapper over vaani.dictation.profiles.profile_for_app: resolves the tone profile
    for the given foreground app. `app.exe` of None (unknown app) falls back to "neutral",
    same as passing None to profile_for_app directly."""
    return profile_for_app(app.exe, overrides)


def _user32() -> ctypes.WinDLL:
    return ctypes.WinDLL("user32", use_last_error=True)


def _kernel32() -> ctypes.WinDLL:
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _advapi32() -> ctypes.WinDLL:
    return ctypes.WinDLL("advapi32", use_last_error=True)


class WindowsForegroundApp:
    """ForegroundAppProvider backed by Win32 (user32/kernel32/advapi32 via ctypes).

    Every Win32 call here sets argtypes/restype explicitly (64-bit handles and pointers get
    silently truncated otherwise). Nothing touches ctypes.WinDLL until a method actually
    runs, so importing this module never requires Windows.
    """

    def __init__(self) -> None:
        if sys.platform != "win32":
            # Constructing is allowed anywhere (so code can reference the class), but using
            # it off Windows would only produce nonsense -- fail loudly instead.
            raise RuntimeError("WindowsForegroundApp requires Windows")
        self._user32 = _user32()
        self._kernel32 = _kernel32()
        self._advapi32 = _advapi32()
        self._bind()

    def _bind(self) -> None:
        u, k, a = self._user32, self._kernel32, self._advapi32

        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = ctypes.c_void_p

        u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        u.GetWindowThreadProcessId.restype = ctypes.c_uint32

        u.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        u.GetWindowTextLengthW.restype = ctypes.c_int

        u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int

        k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k.OpenProcess.restype = ctypes.c_void_p

        k.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        k.QueryFullProcessImageNameW.restype = ctypes.c_int

        k.CloseHandle.argtypes = [ctypes.c_void_p]
        k.CloseHandle.restype = ctypes.c_int

        a.OpenProcessToken.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        a.OpenProcessToken.restype = ctypes.c_int

        a.GetTokenInformation.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        a.GetTokenInformation.restype = ctypes.c_int

        self._EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        u.EnumChildWindows.argtypes = [ctypes.c_void_p, self._EnumWindowsProc, ctypes.c_void_p]
        u.EnumChildWindows.restype = ctypes.c_int

    def current(self) -> AppInfo:
        """Never raises: on any failure along the way, returns the most complete AppInfo it
        managed to assemble (exe/pid/title default to None/""/None)."""
        u, k = self._user32, self._kernel32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return AppInfo(exe=None, title="", pid=None, elevated=None)

        title = self._window_text(hwnd)

        pid_out = ctypes.c_uint32(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_out))
        pid = pid_out.value or None
        if pid is None:
            return AppInfo(exe=None, title=title, pid=None, elevated=None)

        exe = None
        elevated: bool | None = None
        handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            try:
                exe = self._exe_for_process(handle)
                if exe and exe_from_path(exe) == "applicationframehost.exe":
                    exe = self._resolve_uwp_exe(hwnd, pid)
                elevated = self._elevated_for_process(handle)
            finally:
                k.CloseHandle(handle)
        # handle is falsy (OpenProcess itself failed, e.g. the process is elevated and we
        # are not): exe stays None, and elevated stays None too -- callers (2C) treat this
        # specific case conservatively, since "could not check" here usually means "likely
        # elevated", unlike a successful open that then fails GetTokenInformation.

        return AppInfo(exe=exe_from_path(exe), title=title, pid=pid, elevated=elevated)

    def _window_text(self, hwnd: int) -> str:
        u = self._user32
        length = u.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        u.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    def _exe_for_process(self, handle: int) -> str | None:
        k = self._kernel32
        size = ctypes.c_uint32(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        ok = k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        if not ok:
            return None
        return buf.value

    def _elevated_for_process(self, handle: int) -> bool | None:
        a = self._advapi32
        k = self._kernel32
        token = ctypes.c_void_p(0)
        if not a.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            # Access denied is common when looking at an elevated process from a
            # non-elevated one. OpenProcess (above) already succeeded, so this is the
            # "GetTokenInformation-family failed" case: elevated=None, documented as
            # distinct from "OpenProcess itself failed" (exe is also unknown there).
            return None
        try:
            elevation = ctypes.c_uint32(0)
            returned = ctypes.c_uint32(0)
            ok = a.GetTokenInformation(
                token,
                TokenElevation,
                ctypes.byref(elevation),
                ctypes.sizeof(elevation),
                ctypes.byref(returned),
            )
            if not ok:
                return None
            return bool(elevation.value)
        finally:
            k.CloseHandle(token)

    def _resolve_uwp_exe(self, hwnd: int, frame_host_pid: int) -> str | None:
        u = self._user32
        children: list[tuple[int, str]] = []

        def callback(child_hwnd: int, _lparam: int) -> int:
            child_pid_out = ctypes.c_uint32(0)
            u.GetWindowThreadProcessId(child_hwnd, ctypes.byref(child_pid_out))
            child_pid = child_pid_out.value
            handle = self._kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, child_pid
            )
            if handle:
                try:
                    exe = self._exe_for_process(handle)
                finally:
                    self._kernel32.CloseHandle(handle)
                if exe:
                    children.append((child_pid, exe))
            return 1  # continue enumeration

        proc = self._EnumWindowsProc(callback)
        u.EnumChildWindows(hwnd, proc, None)
        return resolve_uwp(frame_host_pid, children)


# Satisfies ForegroundAppProvider (checked where it matters, in tests) without an
# isinstance assertion here -- that would require instantiating the Win32 class on import.
_ = ForegroundAppProvider
