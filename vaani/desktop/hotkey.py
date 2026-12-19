"""Phase 2B: the global hotkey.

Split per the Phase 2 design: `parse_chord` and `ChordStateMachine` are pure decision logic,
fully unit-tested on Linux. `WindowsHotkeyListener` is the thin Win32 layer (a WH_KEYBOARD_LL
low-level keyboard hook on its own thread) that only the owner can run on Windows.

This module must import cleanly on Linux: `ctypes.WinDLL`/`ctypes.windll` and `ctypes.WINFUNCTYPE`
(which does not even exist outside Windows) are only touched inside functions/methods that are
only ever called once `sys.platform == "win32"` has already been checked.
"""
from __future__ import annotations

import ctypes
import dataclasses
import queue
import sys
import threading
import time
from ctypes import wintypes
from typing import Callable

from vaani.desktop.interfaces import HotkeyError, HotkeyEvent, dispatch_hotkey_callback
from vaani.desktop.settings import DesktopSettings
from vaani.desktop.win32 import INPUT, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP

# Name of the chord driving ordinary dictation (unchanged from before Phase 3A) and of the new
# Phase 3A command chord. `validate_hotkey_chords`/`WindowsHotkeyListener` always use exactly
# these two names; 3D will add command behavior under the "command" name.
DICTATE_CHORD_NAME = "dictate"
COMMAND_CHORD_NAME = "command"

# The command chord is always hold-to-talk: a command is "say this while holding a key", not a
# toggle, regardless of settings.hotkey_mode (which only configures the dictate chord's mode).
COMMAND_CHORD_MODE = "hold"

# --------------------------------------------------------------------------------------------
# Virtual-key codes (stable, documented Windows constants -- safe to use at import time; no
# Win32 call is made to obtain them).
# --------------------------------------------------------------------------------------------

VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LMENU = 0xA4  # left alt
VK_RMENU = 0xA5  # right alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_OEM_3 = 0xC0  # backtick/tilde on a US keyboard

_GENERIC_GROUPS: dict[str, tuple[int, int]] = {
    "ctrl": (VK_LCONTROL, VK_RCONTROL),
    "shift": (VK_LSHIFT, VK_RSHIFT),
    "alt": (VK_LMENU, VK_RMENU),
    "win": (VK_LWIN, VK_RWIN),
}

_SPECIFIC_VKS: dict[str, int] = {
    "left_ctrl": VK_LCONTROL,
    "right_ctrl": VK_RCONTROL,
    "left_shift": VK_LSHIFT,
    "right_shift": VK_RSHIFT,
    "left_alt": VK_LMENU,
    "right_alt": VK_RMENU,
    "left_win": VK_LWIN,
    "right_win": VK_RWIN,
}

_NAMED_VKS: dict[str, int] = {
    "space": VK_SPACE,
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "`": VK_OEM_3,
    "backtick": VK_OEM_3,
}
_NAMED_VKS.update({f"f{i}": 0x6F + i for i in range(1, 25)})  # VK_F1=0x70 .. VK_F24=0x87

_WIN_OR_ALT_VKS = frozenset({VK_LWIN, VK_RWIN, VK_LMENU, VK_RMENU})

_VALID_NAMES_HINT = (
    "ctrl, shift, alt, win, left_ctrl, right_ctrl, left_shift, right_shift, left_alt, "
    "right_alt, left_win, right_win, f1-f24, a-z, 0-9, space, ` (backtick), esc"
)


@dataclasses.dataclass(frozen=True)
class Chord:
    """A parsed chord: one or more key groups that must all be held (any key within a group
    satisfies it -- that is how "ctrl" matches either left or right Ctrl)."""

    spec: str
    groups: tuple[frozenset[int], ...]
    all_vks: frozenset[int]
    has_win_or_alt: bool


def _token_to_vks(token: str) -> frozenset[int]:
    if token in _GENERIC_GROUPS:
        return frozenset(_GENERIC_GROUPS[token])
    if token in _SPECIFIC_VKS:
        return frozenset({_SPECIFIC_VKS[token]})
    if token in _NAMED_VKS:
        return frozenset({_NAMED_VKS[token]})
    if len(token) == 1:
        if "a" <= token <= "z":
            return frozenset({ord(token.upper())})
        if "0" <= token <= "9":
            return frozenset({ord(token)})
    raise KeyError(token)


def parse_chord(spec: str) -> Chord:
    """Parse a chord spec like "ctrl+win", "right_alt", "f9", "ctrl+shift+space", "alt+`".

    Case-insensitive. Generic names ("ctrl", "shift", "alt", "win") match either side;
    "left_ctrl"/"right_ctrl" etc. require a specific side. Raises ValueError (listing the
    valid key names) for anything else.
    """
    if not spec or not spec.strip():
        raise ValueError("chord spec must not be empty")
    tokens: list[str] = []
    for raw in spec.strip().lower().split("+"):
        token = raw.strip()
        if not token:
            raise ValueError(f"invalid chord spec {spec!r}: empty key name between '+'")
        if token not in tokens:
            tokens.append(token)
    groups: list[frozenset[int]] = []
    for token in tokens:
        try:
            groups.append(_token_to_vks(token))
        except KeyError:
            raise ValueError(
                f"unknown chord key {token!r} in {spec!r}; valid names: {_VALID_NAMES_HINT}"
            ) from None
    all_vks: frozenset[int] = frozenset().union(*groups)
    has_win_or_alt = bool(all_vks & _WIN_OR_ALT_VKS)
    return Chord(spec=spec, groups=tuple(groups), all_vks=all_vks, has_win_or_alt=has_win_or_alt)


def chord_subsumes(entailed: Chord, source: Chord) -> bool:
    """True if holding every group of `source` necessarily also satisfies every group of
    `entailed` -- i.e. `source` is the "bigger"/"more specific" chord and `entailed` always
    fires alongside (or instead of) it.

    A group `g_entailed` is necessarily satisfied whenever some group of `source` is a subset
    of it: `source`'s group is satisfied by at least one held key, and if that whole group is
    contained in `g_entailed`, that same held key also satisfies `g_entailed`, whichever key
    of the (possibly several) in `g_entailed` -- and whichever of `g_entailed`'s own candidate
    keys -- actually got pressed. This holds regardless of which specific keys were chosen, so
    it is true for every possible press, not just one example.
    """
    return all(
        any(g_source <= g_entailed for g_source in source.groups) for g_entailed in entailed.groups
    )


def chords_overlap(a: Chord, b: Chord) -> bool:
    """True if `a` and `b` cannot be configured as two independent hotkeys: either one chord's
    keys always also satisfy the other (subsumption, e.g. "ctrl+win" and "ctrl+shift+win", or
    "alt" and "right_alt" -- identical chords also overlap, trivially subsuming each other), or
    they simply share a required key (e.g. "ctrl+win" and "ctrl+alt" both require some form of
    Ctrl). Sharing a key is rejected even without subsumption: holding all of both chords' keys
    at once satisfies both simultaneously, and which one's PRESS actually fires first then
    depends on incidental press order and MultiChordHotkeyRouter's internal (unspecified to the
    user) iteration order over its chords -- an ambiguity a hotkey configuration must not have,
    not just a subsumption relationship."""
    if a.all_vks & b.all_vks:
        return True
    return chord_subsumes(a, b) or chord_subsumes(b, a)


def validate_hotkey_chords(settings: DesktopSettings) -> dict[str, Chord]:
    """Parse the "dictate" and "command" chords from `settings` and check they do not overlap
    (see `chords_overlap`). Pure (no Win32 call), so it runs -- and is tested -- on any
    platform; `WindowsHotkeyListener.__init__` calls it before anything Windows-specific.

    Raises HotkeyError, not ValueError: an overlapping chord configuration is specifically a
    hotkey-subsystem startup failure, same category as the real Win32 listener failing to
    install its hook.
    """
    dictate = parse_chord(settings.hotkey)
    command = parse_chord(settings.command_hotkey)
    if chords_overlap(dictate, command):
        raise HotkeyError(
            f"hotkey {settings.hotkey!r} and command_hotkey {settings.command_hotkey!r} overlap "
            "(one chord's keys always also satisfy the other) -- choose chords that cannot be "
            "satisfied by the same key press"
        )
    return {DICTATE_CHORD_NAME: dictate, COMMAND_CHORD_NAME: command}


class MultiChordHotkeyRouter:
    """Watches several named chords over one physical key stream and enforces that at most one
    is "active" (mid-dictation/mid-command) at a time.

    Every key/tick event is always fed to every chord's own `ChordStateMachine` -- so each
    machine's held-key tracking and `needs_menu_mask` stay correct regardless of what else is
    going on, and the Start-menu/menu-bar mask keeps working for a chord even while another
    chord is active -- but a PRESS is only forwarded (and the chord marked active) when no
    other chord is currently active, and a RELEASE/CANCEL is only forwarded for whichever
    chord is currently active. A chord whose own PRESS was swallowed this way later produces a
    RELEASE/CANCEL from its own machine (it has no idea it was suppressed); that, too, is
    silently dropped here -- "ignored, not queued, not erroring", per spec.
    """

    def __init__(self, machines: dict[str, ChordStateMachine]) -> None:
        if not machines:
            raise ValueError("MultiChordHotkeyRouter needs at least one named chord")
        self._machines = dict(machines)
        self._active_name: str | None = None

    @property
    def active_name(self) -> str | None:
        return self._active_name

    @property
    def machines(self) -> dict[str, ChordStateMachine]:
        return self._machines

    def on_key(
        self, vk: int, is_down: bool, injected: bool, t: float | None = None
    ) -> list[tuple[str, HotkeyEvent]]:
        routed: list[tuple[str, HotkeyEvent]] = []
        for name, machine in self._machines.items():
            for event in machine.on_key(vk, is_down, injected, t):
                routed.extend(self._route(name, event))
        return routed

    def tick(self, t: float | None = None) -> list[tuple[str, HotkeyEvent]]:
        routed: list[tuple[str, HotkeyEvent]] = []
        for name, machine in self._machines.items():
            for event in machine.tick(t):
                routed.extend(self._route(name, event))
        return routed

    def _route(self, name: str, event: HotkeyEvent) -> list[tuple[str, HotkeyEvent]]:
        if event is HotkeyEvent.PRESS:
            if self._active_name is not None:
                return []  # another chord is already active: ignored
            self._active_name = name
            return [(name, event)]
        # RELEASE or CANCEL: only the currently-active chord's own end is forwarded.
        if self._active_name == name:
            self._active_name = None
            return [(name, event)]
        return []


class ChordStateMachine:
    """Pure key-event -> HotkeyEvent state machine. Fed one physical key transition at a time
    via `on_key`; never touches Win32 itself.

    `clock` supplies `t` when the caller does not pass one explicitly (the real listener always
    passes an explicit monotonic timestamp; tests usually do too, for determinism).
    """

    def __init__(
        self,
        chord: Chord,
        mode: str,
        min_hold_ms: float,
        max_hold_s: float,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if mode not in ("hold", "toggle"):
            raise ValueError(f"mode must be 'hold' or 'toggle', got {mode!r}")
        self._chord = chord
        self._mode = mode
        self._min_hold_ms = min_hold_ms
        self._max_hold_s = max_hold_s
        self._clock = clock or time.monotonic
        self._held: set[int] = set()
        self._active = False
        self._press_start: float | None = None
        self._chord_was_satisfied = False
        self.needs_menu_mask = False

    @property
    def active(self) -> bool:
        return self._active

    @property
    def chord(self) -> Chord:
        return self._chord

    def _chord_satisfied(self) -> bool:
        return all(any(vk in self._held for vk in group) for group in self._chord.groups)

    def _begin(self, t: float) -> None:
        self._active = True
        self._press_start = t
        self.needs_menu_mask = self._chord.has_win_or_alt

    def _end(self) -> None:
        # needs_menu_mask is deliberately NOT cleared here: the chord's Win/Alt keys are usually
        # still physically held when RELEASE/CANCEL fires, and their key-up is exactly what would
        # open the Start menu. It is cleared in on_key once the last Win/Alt chord key goes up.
        self._active = False
        self._press_start = None

    def tick(self, t: float | None = None) -> list[HotkeyEvent]:
        """Call periodically (the Windows layer does this every ~100ms) so max_hold_s is
        enforced even if no further key event arrives."""
        if t is None:
            t = self._clock()
        if self._active and self._press_start is not None and (t - self._press_start) >= self._max_hold_s:
            self._end()
            return [HotkeyEvent.RELEASE]
        return []

    def on_key(
        self, vk: int, is_down: bool, injected: bool, t: float | None = None
    ) -> list[HotkeyEvent]:
        """Feed one physical key transition. Returns zero or more HotkeyEvents to emit, in
        order (a max-hold auto-release can be returned together with the result of the key
        itself, though in practice only one or the other applies to a given call)."""
        if t is None:
            t = self._clock()
        events: list[HotkeyEvent] = list(self.tick(t))

        if injected:
            # Our own SendInput (e.g. the Start-menu mask key) must never affect the chord's
            # held-key tracking or emit anything.
            return events

        if is_down:
            if vk in self._held:
                return events  # auto-repeat: a down for a key already held
            self._held.add(vk)
        else:
            if vk not in self._held:
                return events  # releasing a key we never saw go down (or a non-chord key)
            self._held.discard(vk)
            if (
                self.needs_menu_mask
                and vk in self._chord.all_vks
                and vk in _WIN_OR_ALT_VKS
                and not (self._held & self._chord.all_vks & _WIN_OR_ALT_VKS)
            ):
                # Last Win/Alt chord key released: the Windows layer read the flag before this
                # call and sends the mask for this key-up; nothing left to protect afterwards.
                self.needs_menu_mask = False

        if self._active and is_down and vk == VK_ESCAPE:
            events.append(HotkeyEvent.CANCEL)
            self._end()
            return events

        now_satisfied = self._chord_satisfied()
        became_satisfied = is_down and now_satisfied and not self._chord_was_satisfied
        self._chord_was_satisfied = now_satisfied

        if became_satisfied:
            # Any full chord press (PRESS, toggle-mode RELEASE, or a press that will end up as a
            # tap/CANCEL) makes the following Win/Alt key-up dangerous.
            self.needs_menu_mask = self._chord.has_win_or_alt
            if not self._active:
                self._begin(t)
                events.append(HotkeyEvent.PRESS)
            elif self._mode == "toggle":
                events.append(HotkeyEvent.RELEASE)
                self._end()
            # hold mode: chord re-satisfied while already active needs no extra event --
            # release of any chord key (below, on a later call) is what stops hold mode.
        elif (
            not is_down
            and self._active
            and self._mode == "hold"
            and vk in self._chord.all_vks
        ):
            held_ms = (t - self._press_start) * 1000.0 if self._press_start is not None else 0.0
            if held_ms < self._min_hold_ms:
                events.append(HotkeyEvent.CANCEL)
            else:
                events.append(HotkeyEvent.RELEASE)
            self._end()

        return events


# --------------------------------------------------------------------------------------------
# Windows layer. Structures are plain ctypes.Structure/Union definitions, which carry no Win32
# calls and therefore import fine on Linux too (verified: this module is imported by the
# cross-platform test suite). Everything that actually calls into user32/kernel32, or that uses
# ctypes.WINFUNCTYPE (which does not exist outside Windows), lives inside functions/methods only
# reachable after a `sys.platform == "win32"` check.
# --------------------------------------------------------------------------------------------

_WH_KEYBOARD_LL = 13
_HC_ACTION = 0
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_SYSKEYDOWN = 0x0104
_WM_SYSKEYUP = 0x0105
_WM_QUIT = 0x0012
_LLKHF_INJECTED = 0x10

_VK_MENU_MASK = 0xE8  # unassigned VK used purely to stop the Start menu / menu bar activation

# INPUT/KEYBDINPUT, INPUT_KEYBOARD and KEYEVENTF_KEYUP are shared with inject.py (both build
# SendInput's INPUT structures) and live in vaani/desktop/win32.py.


class KBDLLHOOKSTRUCT(ctypes.Structure):
    """Exact layout of the struct WH_KEYBOARD_LL hands the hook procedure (24 bytes on x64)."""

    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_user32_dll = None
_kernel32_dll = None


def _user32():
    """Lazily create and cache the user32 WinDLL with argtypes/restype set on every function we
    call (ctypes defaults to assuming 32-bit ints otherwise, which truncates 64-bit handles and
    pointers and causes random crashes)."""
    global _user32_dll
    if _user32_dll is None:
        dll = ctypes.WinDLL("user32", use_last_error=True)
        dll.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.HINSTANCE, wintypes.DWORD]
        dll.SetWindowsHookExW.restype = wintypes.HHOOK
        dll.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, ctypes.c_void_p]
        dll.CallNextHookEx.restype = ctypes.c_ssize_t
        dll.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        dll.UnhookWindowsHookEx.restype = wintypes.BOOL
        dll.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        dll.GetMessageW.restype = ctypes.c_int
        dll.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        dll.PostThreadMessageW.restype = wintypes.BOOL
        dll.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        dll.SendInput.restype = wintypes.UINT
        _user32_dll = dll
    return _user32_dll


def _kernel32():
    global _kernel32_dll
    if _kernel32_dll is None:
        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        dll.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        dll.GetModuleHandleW.restype = wintypes.HMODULE
        dll.GetCurrentThreadId.argtypes = []
        dll.GetCurrentThreadId.restype = wintypes.DWORD
        _kernel32_dll = dll
    return _kernel32_dll


def _send_menu_mask_key() -> None:
    """The AutoHotkey "menu mask" technique: inject a harmless, unassigned key down/up so the
    about-to-pass-through Win/Alt key-up does not, on its own, pop the Start menu or activate a
    menu bar. dwExtraInfo is left at 0; the hook identifies this as injected via the OS-set
    LLKHF_INJECTED flag, not via dwExtraInfo."""
    user32 = _user32()
    down = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=_VK_MENU_MASK, wScan=0, dwFlags=0, time=0, dwExtraInfo=0))
    up = INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=_VK_MENU_MASK, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0),
    )
    array = (INPUT * 2)(down, up)
    sent = user32.SendInput(2, array, ctypes.sizeof(INPUT))
    if sent != 2:
        # Best-effort: a failed mask send should never crash the hook thread.
        ctypes.get_last_error()


class WindowsHotkeyListener:
    """Real Win32 HotkeyListener: a WH_KEYBOARD_LL hook on its own thread with a GetMessageW
    message loop (required for the hook to actually fire), a dispatcher thread that calls the
    caller's callback (so the hook procedure itself stays fast), and a timer thread that calls
    `ChordStateMachine.tick()` every 100ms for max_hold_s enforcement.
    """

    def __init__(self, settings: DesktopSettings) -> None:
        self._settings = settings
        # Pure (no Win32 call): runs, and is tested, on any platform. Raises HotkeyError at
        # construction time if the two configured chords overlap.
        self._chords = validate_hotkey_chords(settings)
        self._router: MultiChordHotkeyRouter | None = None
        self.running = False
        self._callback: Callable[..., None] | None = None
        self._hook_thread: threading.Thread | None = None
        self._dispatch_thread: threading.Thread | None = None
        self._timer_thread: threading.Thread | None = None
        self._queue: "queue.Queue[tuple[HotkeyEvent, str] | None]" = queue.Queue()
        self._stop_flag = threading.Event()
        self._hook_thread_id: int | None = None
        self._hook_proc_ref = None  # keep the ctypes callback alive for as long as it's installed
        self._ready = threading.Event()
        self._start_error: HotkeyError | None = None

    def start(self, callback: Callable[..., None]) -> None:
        """`callback` is called as `callback(event, chord_name)`; a legacy single-argument
        callback (`callback(event)`) is still supported -- see
        `vaani.desktop.interfaces.dispatch_hotkey_callback`."""
        if sys.platform != "win32":
            raise HotkeyError("WindowsHotkeyListener requires Windows (sys.platform == 'win32')")
        if self.running:
            return
        self._callback = callback
        self._router = MultiChordHotkeyRouter(
            {
                DICTATE_CHORD_NAME: ChordStateMachine(
                    self._chords[DICTATE_CHORD_NAME],
                    self._settings.hotkey_mode,
                    self._settings.min_hold_ms,
                    self._settings.max_hold_s,
                ),
                COMMAND_CHORD_NAME: ChordStateMachine(
                    self._chords[COMMAND_CHORD_NAME],
                    COMMAND_CHORD_MODE,
                    self._settings.min_hold_ms,
                    self._settings.max_hold_s,
                ),
            }
        )
        self._stop_flag.clear()
        self._ready.clear()
        self._start_error = None
        self._hook_thread = threading.Thread(target=self._hook_thread_main, name="vaani-hotkey-hook", daemon=True)
        self._hook_thread.start()
        self._ready.wait(timeout=5.0)
        if self._start_error is not None:
            err = self._start_error
            self._start_error = None
            raise err
        self.running = True
        self._dispatch_thread = threading.Thread(
            target=self._dispatch_loop, name="vaani-hotkey-dispatch", daemon=True
        )
        self._dispatch_thread.start()
        self._timer_thread = threading.Thread(target=self._timer_loop, name="vaani-hotkey-timer", daemon=True)
        self._timer_thread.start()

    def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        self._stop_flag.set()
        self._queue.put(None)  # wake the dispatcher if it's blocked on get()
        if self._hook_thread_id is not None:
            _user32().PostThreadMessageW(self._hook_thread_id, _WM_QUIT, 0, 0)
        for thread in (self._hook_thread, self._dispatch_thread, self._timer_thread):
            if thread is not None:
                thread.join(timeout=5.0)
        self._hook_thread = self._dispatch_thread = self._timer_thread = None
        self._hook_thread_id = None

    def _hook_thread_main(self) -> None:
        user32 = _user32()
        kernel32 = _kernel32()
        self._hook_thread_id = kernel32.GetCurrentThreadId()

        hook_proc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, ctypes.c_void_p)

        def _proc(n_code, w_param, l_param):
            try:
                if n_code == _HC_ACTION:
                    info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    is_down = w_param in (_WM_KEYDOWN, _WM_SYSKEYDOWN)
                    is_up = w_param in (_WM_KEYUP, _WM_SYSKEYUP)
                    if is_down or is_up:
                        injected = bool(info.flags & _LLKHF_INJECTED)
                        vk_code = info.vkCode
                        now = time.monotonic()
                        router = self._router
                        assert router is not None
                        # Read each chord's flag BEFORE on_key: processing this key-up may
                        # clear it. Every chord's own machine is checked -- not just whichever
                        # one is currently "active" -- so the mask still fires for a chord
                        # whose PRESS the router is suppressing (see MultiChordHotkeyRouter).
                        mask_pending = {
                            name: machine.needs_menu_mask for name, machine in router.machines.items()
                        }
                        for name, event in router.on_key(vk_code, is_down, injected, now):
                            self._queue.put((event, name))
                        if not injected and is_up and vk_code in _WIN_OR_ALT_VKS:
                            for name, machine in router.machines.items():
                                if mask_pending[name] and vk_code in machine.chord.all_vks:
                                    _send_menu_mask_key()
                                    break  # one mask key-up suffices even if several chords needed it
            except Exception:
                pass  # the hook proc must never raise; a misbehaving hook gets silently removed
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        hook_proc = hook_proc_type(_proc)
        self._hook_proc_ref = hook_proc  # kept alive for the life of the hook

        module_handle = kernel32.GetModuleHandleW(None)
        hook_handle = user32.SetWindowsHookExW(
            _WH_KEYBOARD_LL, ctypes.cast(hook_proc, ctypes.c_void_p), module_handle, 0
        )
        if not hook_handle:
            err = ctypes.get_last_error()
            self._start_error = HotkeyError(
                f"SetWindowsHookExW failed: {ctypes.FormatError(err)} (error {err})"
            )
            self._ready.set()
            return
        self._ready.set()

        msg = wintypes.MSG()
        try:
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:  # WM_QUIT (0) or an error (-1)
                    break
        finally:
            user32.UnhookWindowsHookEx(hook_handle)
            self._hook_proc_ref = None

    def _dispatch_loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                if self._stop_flag.is_set() and self._queue.empty():
                    return
                continue
            event, chord_name = item
            callback = self._callback
            if callback is not None:
                try:
                    dispatch_hotkey_callback(callback, event, chord_name)
                except Exception:
                    pass  # a misbehaving caller callback must not kill the dispatcher thread
            if self._stop_flag.is_set() and self._queue.empty():
                return

    def _timer_loop(self) -> None:
        while not self._stop_flag.wait(0.1):
            router = self._router
            if router is not None:
                for name, event in router.tick(time.monotonic()):
                    self._queue.put((event, name))
