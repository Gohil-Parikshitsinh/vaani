"""Phase 2C: put dictated text where the cursor is, in any Windows app, including Hindi and
Gujarati (full UTF-16, surrogate pairs) -- without breaking the user's clipboard or keyboard
state.

Split per the Phase 2 rule: pure decision logic at the top (testable on Linux, no ctypes.windll
at import time), then WindowsInjector, a thin ctypes layer that only the owner can run.
"""
from __future__ import annotations

import ctypes
import dataclasses
import sys
import time
from enum import Enum

from vaani.desktop.interfaces import AppInfo, InjectMethod, InjectResult
from vaani.desktop.settings import DesktopSettings

# ---------------------------------------------------------------------------
# Pure logic -- no ctypes.windll here, so this half is fully testable on Linux.
# ---------------------------------------------------------------------------

# Virtual-key codes used below (winuser.h). These are plain integers, not Win32 calls.
VK_RETURN = 0x0D
VK_TAB = 0x09
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_V = 0x56

# A few well-known apps are reported to drop SendInput's synthetic KEYEVENTF_UNICODE keys
# (older consoles, some remote-desktop/VM clients). Kept empty by default -- nobody has
# measured which of the owner's apps actually need this -- but callers can pass their own
# set via `apps_that_drop_unicode` on plan_injection(), and this module constant is the
# default source of truth so an owner can extend it in one place without touching the logic.
APPS_THAT_DROP_SYNTHETIC_UNICODE: frozenset[str] = frozenset()


class InjectStrategy(str, Enum):
    """What plan_injection() decided to do, before anything has actually happened."""

    NOTHING = "nothing"  # empty text
    TYPE = "type"
    PASTE = "paste"
    CLIPBOARD_ONLY = "clipboard_only"  # injection is blocked; leave text on the clipboard


@dataclasses.dataclass(frozen=True)
class Plan:
    """The decision plan_injection() made and why, so WindowsInjector (and tests) can see
    the reasoning without re-deriving it."""

    strategy: InjectStrategy
    reason: str | None = None


@dataclasses.dataclass(frozen=True)
class KeyEvent:
    """One synthetic key transition, as plain data so it is testable without ctypes.

    `vk`/`scan` follow SendInput's KEYBDINPUT fields: for a synthetic Unicode character,
    `vk` is 0 and `scan` is the UTF-16 code unit (KEYEVENTF_UNICODE); for a "real" key such
    as Enter or Tab, `vk` is the virtual-key code and `scan` is 0 and `unicode` is False.
    `group` ties together events that must never be split across a SendInput chunk (a
    down/up pair, the two units of a surrogate pair, or a Shift+Enter sequence).
    """

    vk: int
    scan: int
    down: bool
    unicode: bool
    group: int


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def utf16_units(text: str) -> list[int]:
    """UTF-16 code units for `text` (surrogate pairs for characters outside the BMP, e.g.
    emoji), after normalizing \\r\\n and \\r to \\n. This is exactly what Windows expects,
    one KEYEVENTF_UNICODE key event per unit."""
    text = _normalize_newlines(text)
    raw = text.encode("utf-16-le")
    return [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw), 2)]


def plan_injection(
    text: str,
    *,
    settings: DesktopSettings,
    app: AppInfo | None,
    own_elevated: bool,
    apps_that_drop_unicode: frozenset[str] | None = None,
) -> Plan:
    """Decide TYPE vs PASTE vs CLIPBOARD_ONLY vs doing nothing, without touching Win32."""
    if not text:
        return Plan(InjectStrategy.NOTHING, "nothing to inject (empty text)")

    if app is not None and app.elevated is True and not own_elevated:
        return Plan(
            InjectStrategy.CLIPBOARD_ONLY,
            "the foreground app is running elevated and we are not; Windows blocks "
            "synthetic input into elevated windows from a non-elevated process",
        )

    drops_unicode = (
        APPS_THAT_DROP_SYNTHETIC_UNICODE if apps_that_drop_unicode is None else apps_that_drop_unicode
    )

    if len(text) > settings.paste_threshold_chars:
        return Plan(
            InjectStrategy.PASTE,
            f"text is {len(text)} chars, over paste_threshold_chars ({settings.paste_threshold_chars})",
        )

    if app is not None and app.exe is not None and app.exe.lower() in drops_unicode:
        return Plan(InjectStrategy.PASTE, f"{app.exe} is known to drop synthetic Unicode keys")

    return Plan(InjectStrategy.TYPE, None)


def build_key_events(text: str, newline_mode: str) -> list[KeyEvent]:
    """Turn `text` into the down/up KeyEvents SendInput needs: one Unicode key event pair per
    UTF-16 code unit, Enter (optionally Shift+Enter) for newlines, Tab for tabs."""
    text = _normalize_newlines(text)
    events: list[KeyEvent] = []
    group = 0
    for ch in text:
        if ch == "\n":
            if newline_mode == "shift_enter":
                events.append(KeyEvent(VK_SHIFT, 0, True, False, group))
                events.append(KeyEvent(VK_RETURN, 0, True, False, group))
                events.append(KeyEvent(VK_RETURN, 0, False, False, group))
                events.append(KeyEvent(VK_SHIFT, 0, False, False, group))
            else:
                events.append(KeyEvent(VK_RETURN, 0, True, False, group))
                events.append(KeyEvent(VK_RETURN, 0, False, False, group))
        elif ch == "\t":
            events.append(KeyEvent(VK_TAB, 0, True, False, group))
            events.append(KeyEvent(VK_TAB, 0, False, False, group))
        else:
            # ch is one Python character; utf16_units(ch) is 2 units for an astral
            # character (surrogate pair) and both stay in this same group.
            for unit in utf16_units(ch):
                events.append(KeyEvent(0, unit, True, True, group))
                events.append(KeyEvent(0, unit, False, True, group))
        group += 1
    return events


def chunk(events: list[KeyEvent], size: int) -> list[list[KeyEvent]]:
    """Group events for successive SendInput calls, never splitting a down/up pair or a
    surrogate pair (both are kept together by `group`, assigned by build_key_events)."""
    if size <= 0:
        raise ValueError("size must be positive")
    chunks: list[list[KeyEvent]] = []
    current: list[KeyEvent] = []
    current_group: int | None = None
    for ev in events:
        if current and ev.group != current_group and len(current) >= size:
            chunks.append(current)
            current = []
        current.append(ev)
        current_group = ev.group
    if current:
        chunks.append(current)
    return chunks


# ---------------------------------------------------------------------------
# Windows layer -- every ctypes.windll access is behind a function call, never at import
# time, so `import vaani.desktop.inject` stays clean on Linux.
# ---------------------------------------------------------------------------

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_KEYBOARD = 1
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20  # TOKEN_INFORMATION_CLASS.TokenElevation

_MODIFIER_VKS = (VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN)

# Explicit fixed-width ctypes aliases. We deliberately do NOT use ctypes.wintypes: its
# DWORD/ULONG are plain c_ulong, which is 8 bytes on 64-bit Linux (native "unsigned long")
# but must be 4 bytes to match the real Win32 ABI on every platform. Defining our own gives
# the correct struct layout (and the right ctypes.sizeof(INPUT)) regardless of host OS.
_DWORD = ctypes.c_uint32
_WORD = ctypes.c_uint16
_LONG = ctypes.c_int32
_UINT = ctypes.c_uint32
_BOOL = ctypes.c_int32
_HANDLE = ctypes.c_void_p


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", _WORD),
        ("wScan", _WORD),
        ("dwFlags", _DWORD),
        ("time", _DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", _LONG),
        ("dy", _LONG),
        ("mouseData", _DWORD),
        ("dwFlags", _DWORD),
        ("time", _DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", _DWORD),
        ("wParamL", _WORD),
        ("wParamH", _WORD),
    ]


class _INPUTUnion(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", _DWORD), ("u", _INPUTUnion)]


_user32_dll: ctypes.WinDLL | None = None
_kernel32_dll: ctypes.WinDLL | None = None
_advapi32_dll: ctypes.WinDLL | None = None


def _require_windows() -> None:
    if sys.platform != "win32":
        raise OSError("vaani.desktop.inject's Windows layer only runs on Windows")


def _user32() -> ctypes.WinDLL:
    global _user32_dll
    _require_windows()
    if _user32_dll is None:
        dll = ctypes.WinDLL("user32", use_last_error=True)
        dll.SendInput.argtypes = [_UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        dll.SendInput.restype = _UINT
        dll.GetAsyncKeyState.argtypes = [ctypes.c_int]
        dll.GetAsyncKeyState.restype = ctypes.c_ushort
        dll.OpenClipboard.argtypes = [_HANDLE]
        dll.OpenClipboard.restype = _BOOL
        dll.CloseClipboard.argtypes = []
        dll.CloseClipboard.restype = _BOOL
        dll.EmptyClipboard.argtypes = []
        dll.EmptyClipboard.restype = _BOOL
        dll.GetClipboardData.argtypes = [_UINT]
        dll.GetClipboardData.restype = _HANDLE
        dll.SetClipboardData.argtypes = [_UINT, _HANDLE]
        dll.SetClipboardData.restype = _HANDLE
        dll.GetClipboardSequenceNumber.argtypes = []
        dll.GetClipboardSequenceNumber.restype = _DWORD
        dll.RegisterClipboardFormatW.argtypes = [ctypes.c_wchar_p]
        dll.RegisterClipboardFormatW.restype = _UINT
        _user32_dll = dll
    return _user32_dll


def _kernel32() -> ctypes.WinDLL:
    global _kernel32_dll
    _require_windows()
    if _kernel32_dll is None:
        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        dll.GlobalAlloc.argtypes = [_UINT, ctypes.c_size_t]
        dll.GlobalAlloc.restype = _HANDLE
        dll.GlobalLock.argtypes = [_HANDLE]
        dll.GlobalLock.restype = ctypes.c_void_p
        dll.GlobalUnlock.argtypes = [_HANDLE]
        dll.GlobalUnlock.restype = _BOOL
        dll.GlobalFree.argtypes = [_HANDLE]
        dll.GlobalFree.restype = _HANDLE
        dll.GetCurrentProcess.argtypes = []
        dll.GetCurrentProcess.restype = _HANDLE
        dll.CloseHandle.argtypes = [_HANDLE]
        dll.CloseHandle.restype = _BOOL
        _kernel32_dll = dll
    return _kernel32_dll


def _advapi32() -> ctypes.WinDLL:
    global _advapi32_dll
    _require_windows()
    if _advapi32_dll is None:
        dll = ctypes.WinDLL("advapi32", use_last_error=True)
        dll.OpenProcessToken.argtypes = [_HANDLE, _DWORD, ctypes.POINTER(_HANDLE)]
        dll.OpenProcessToken.restype = _BOOL
        dll.GetTokenInformation.argtypes = [
            _HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            _DWORD,
            ctypes.POINTER(_DWORD),
        ]
        dll.GetTokenInformation.restype = _BOOL
        _advapi32_dll = dll
    return _advapi32_dll


def own_process_elevated() -> bool:
    """True if this process itself is running elevated (as administrator). False (never
    raises) if elevation could not be determined, including on a non-Windows platform."""
    if sys.platform != "win32":
        return False
    try:
        advapi32 = _advapi32()
        kernel32 = _kernel32()
        token = _HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
            return False
        try:
            elevation = _DWORD()
            size = _DWORD()
            ok = advapi32.GetTokenInformation(
                token, TOKEN_ELEVATION, ctypes.byref(elevation), ctypes.sizeof(elevation), ctypes.byref(size)
            )
            if not ok:
                return False
            return bool(elevation.value)
        finally:
            kernel32.CloseHandle(token)
    except OSError:
        return False


def _to_input(ev: KeyEvent) -> INPUT:
    flags = 0
    if ev.unicode:
        flags |= KEYEVENTF_UNICODE
    if not ev.down:
        flags |= KEYEVENTF_KEYUP
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(wVk=ev.vk, wScan=ev.scan, dwFlags=flags, time=0, dwExtraInfo=None)
    return inp


def _send_events(events: list[KeyEvent]) -> int:
    """Send one SendInput call for `events`; returns the number of events SendInput reports
    as sent (per Win32, a short count usually means UIPI blocked the rest)."""
    if not events:
        return 0
    user32 = _user32()
    arr = (INPUT * len(events))(*[_to_input(e) for e in events])
    return user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


class WindowsInjector:
    """TextInjector implementation using Win32 SendInput, with a clipboard-paste fallback.

    Safe to construct on any platform (it touches no DLL until inject() runs); only actually
    usable on Windows.
    """

    def __init__(self, settings: DesktopSettings) -> None:
        self._settings = settings
        self._own_elevated: bool | None = None

    def _get_own_elevated(self) -> bool:
        if self._own_elevated is None:
            self._own_elevated = own_process_elevated()
        return self._own_elevated

    def inject(self, text: str, *, app: AppInfo | None = None) -> InjectResult:
        start = time.monotonic()
        try:
            plan = plan_injection(
                text, settings=self._settings, app=app, own_elevated=self._get_own_elevated()
            )

            if plan.strategy is InjectStrategy.NOTHING:
                return InjectResult(
                    method=InjectMethod.TYPED, chars=0, elapsed_ms=self._elapsed_ms(start), error=None
                )

            if plan.strategy is InjectStrategy.CLIPBOARD_ONLY:
                return self._clipboard_only(text, start, plan.reason)

            if not self._wait_for_modifiers_released():
                return self._clipboard_only(
                    text,
                    start,
                    "Ctrl/Shift/Alt/Win were still held after 1s; typing now would send "
                    "shortcuts instead of text",
                )

            if plan.strategy is InjectStrategy.TYPE:
                return self._type(text, start)
            return self._paste(text, start)
        except OSError as exc:
            return InjectResult(
                method=InjectMethod.FAILED, chars=0, elapsed_ms=self._elapsed_ms(start), error=str(exc)
            )

    @staticmethod
    def _elapsed_ms(start: float) -> float:
        return (time.monotonic() - start) * 1000

    # -- modifier-key guard --------------------------------------------------

    def _modifiers_held(self) -> bool:
        user32 = _user32()
        for vk in _MODIFIER_VKS:
            if user32.GetAsyncKeyState(vk) & 0x8000:
                return True
        return False

    def _wait_for_modifiers_released(self, timeout_s: float = 1.0) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if not self._modifiers_held():
                return True
            time.sleep(0.01)
        return not self._modifiers_held()

    # -- typing ---------------------------------------------------------------

    def _type(self, text: str, start: float) -> InjectResult:
        events = build_key_events(text, self._settings.newline_mode)
        # type_chunk_units counts UTF-16 units per chunk; each unit is a down+up pair, so
        # the event-level chunk size is twice that (Enter/Tab/Shift sequences count the
        # same way, as a handful of events per logical key press).
        chunks = chunk(events, max(1, self._settings.type_chunk_units * 2))
        for i, group in enumerate(chunks):
            sent = _send_events(group)
            if sent != len(group):
                err = ctypes.get_last_error()
                return InjectResult(
                    method=InjectMethod.FAILED,
                    chars=0,
                    elapsed_ms=self._elapsed_ms(start),
                    error=(
                        f"SendInput sent {sent}/{len(group)} events (GetLastError={err}); "
                        "often caused by UIPI or the foreground app running elevated"
                    ),
                )
            if i < len(chunks) - 1 and self._settings.type_chunk_pause_ms > 0:
                time.sleep(self._settings.type_chunk_pause_ms / 1000)
        return InjectResult(
            method=InjectMethod.TYPED, chars=len(text), elapsed_ms=self._elapsed_ms(start), error=None
        )

    # -- clipboard helpers ------------------------------------------------------

    def _open_clipboard(self) -> bool:
        user32 = _user32()
        for _ in range(10):
            if user32.OpenClipboard(None):
                return True
            time.sleep(0.02)
        return False

    def _read_clipboard_unicode_locked(self) -> str | None:
        user32 = _user32()
        kernel32 = _kernel32()
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)

    def _set_clipboard_unicode_locked(self, text: str) -> bool:
        user32 = _user32()
        kernel32 = _kernel32()
        data = text.encode("utf-16-le") + b"\x00\x00"
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            kernel32.GlobalFree(h)
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h)
        user32.EmptyClipboard()
        result = user32.SetClipboardData(CF_UNICODETEXT, h)
        if not result:
            kernel32.GlobalFree(h)  # ownership stays ours only when SetClipboardData failed
            return False
        return True

    def _mark_exclude_from_history_locked(self) -> None:
        user32 = _user32()
        fmt = user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
        if fmt:
            user32.SetClipboardData(fmt, None)

    def _send_ctrl_v(self) -> None:
        _send_events(
            [
                KeyEvent(VK_CONTROL, 0, True, False, 0),
                KeyEvent(VK_V, 0, True, False, 0),
                KeyEvent(VK_V, 0, False, False, 0),
                KeyEvent(VK_CONTROL, 0, False, False, 0),
            ]
        )

    def _clipboard_only(self, text: str, start: float, reason: str | None) -> InjectResult:
        if not self._open_clipboard():
            return InjectResult(
                method=InjectMethod.FAILED,
                chars=0,
                elapsed_ms=self._elapsed_ms(start),
                error="could not open the clipboard to leave the text for a manual paste",
            )
        try:
            ok = self._set_clipboard_unicode_locked(text)
        finally:
            _user32().CloseClipboard()
        if not ok:
            return InjectResult(
                method=InjectMethod.FAILED,
                chars=0,
                elapsed_ms=self._elapsed_ms(start),
                error=reason or "could not set clipboard text",
            )
        # Deliberately NOT excluded from clipboard history: the user still has to paste it.
        return InjectResult(
            method=InjectMethod.CLIPBOARD_ONLY, chars=len(text), elapsed_ms=self._elapsed_ms(start), error=reason
        )

    def _paste(self, text: str, start: float) -> InjectResult:
        if not self._open_clipboard():
            return InjectResult(
                method=InjectMethod.FAILED,
                chars=0,
                elapsed_ms=self._elapsed_ms(start),
                error="could not open the clipboard (another app may be holding it)",
            )
        try:
            backup = self._read_clipboard_unicode_locked()
            if not self._set_clipboard_unicode_locked(text):
                return InjectResult(
                    method=InjectMethod.FAILED,
                    chars=0,
                    elapsed_ms=self._elapsed_ms(start),
                    error="could not set clipboard text",
                )
            if self._settings.exclude_from_clipboard_history:
                self._mark_exclude_from_history_locked()
            our_seq = _user32().GetClipboardSequenceNumber()
        finally:
            _user32().CloseClipboard()

        self._send_ctrl_v()
        time.sleep(self._settings.clipboard_restore_delay_ms / 1000)

        if backup is not None and self._open_clipboard():
            try:
                if _user32().GetClipboardSequenceNumber() == our_seq:
                    self._set_clipboard_unicode_locked(backup)
            finally:
                _user32().CloseClipboard()

        return InjectResult(
            method=InjectMethod.PASTED, chars=len(text), elapsed_ms=self._elapsed_ms(start), error=None
        )
