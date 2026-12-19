# PART 2B: Global hotkey

Read docs/prompts/20-MASTER-PHASE2.md first. Parallel with 2C, 2D, 2E. Needs 2A.

## GOAL
A system-wide hotkey that works in every app: hold Ctrl+Win to dictate, release to stop (or toggle mode), Esc to
cancel. It must never break normal typing and never pop up the Start menu.

## YOUR FILES
- vaani/desktop/hotkey.py
- tests/test_desktop_hotkey.py
- tests/live_hotkey.py

## Pure logic (tested online)
- `parse_chord(spec: str) -> Chord`: "ctrl+win", "right_alt", "f9", "ctrl+shift+space", "alt+`"; case-insensitive;
  generic "ctrl"/"shift"/"alt"/"win" match either side, "left_ctrl"/"right_ctrl" etc. are specific. Map names to
  Windows virtual-key codes (VK_LCONTROL 0xA2, VK_RCONTROL 0xA3, VK_LWIN 0x5B, VK_RWIN 0x5C, VK_LMENU 0xA4,
  VK_RMENU 0xA5, VK_LSHIFT 0xA0, VK_RSHIFT 0xA1, F1-F24, letters, digits, space, backtick). Invalid -> ValueError
  listing valid names.
- `ChordStateMachine(chord, mode, min_hold_ms, max_hold_s, clock)` fed with `on_key(vk, is_down, injected, t)`;
  returns a list of HotkeyEvent to emit.
  - Track the set of physically held keys; ignore injected events (our own SendInput) and auto-repeat (a down for
    a key already held).
  - hold mode: PRESS when all chord keys are down (in any order); RELEASE when any chord key goes up. If released
    before min_hold_ms, emit CANCEL instead of RELEASE (an accidental tap must not inject anything).
  - toggle mode: first full chord press -> PRESS, next full chord press -> RELEASE (release of keys emits nothing).
  - While dictating: Esc down -> CANCEL (and the machine returns to idle).
  - max_hold_s exceeded -> RELEASE automatically (checked on every event and by a `tick(t)` method).
  - Extra non-chord keys pressed while the chord is held: in hold mode they do not cancel (the user may still be
    adjusting); document the choice.
  - `needs_menu_mask` flag: true when the chord contains Win (or Alt) and the chord was used, so the Windows layer
    can suppress the Start menu / menu-bar activation on release.

## Windows layer (owner tests)
`WindowsHotkeyListener(settings: DesktopSettings)` implementing HotkeyListener:
- Own thread: installs `SetWindowsHookExW(WH_KEYBOARD_LL=13, proc, GetModuleHandleW(None), 0)`, runs a
  GetMessageW loop; `stop()` posts WM_QUIT with PostThreadMessageW, unhooks, joins.
- The hook proc must be FAST (Windows silently removes low-level hooks that take longer than about 1 s): read
  KBDLLHOOKSTRUCT (vkCode, flags; LLKHF_INJECTED=0x10), feed the state machine, put resulting events on a queue,
  always `return CallNextHookEx(...)` (never swallow keys). A separate dispatcher thread calls the user callback.
- Start-menu suppression: when needs_menu_mask is set and a Win/Alt chord key is released, send a key down/up of an
  unassigned virtual key (0xE8) via SendInput BEFORE the Win key-up passes through (the AutoHotkey "menu mask"
  technique). Mark it injected so our own machine ignores it.
- A timer thread calls `tick()` every 100 ms for max_hold.
- Errors installing the hook -> HotkeyError with GetLastError text.

## TESTS
tests/test_desktop_hotkey.py (pure, Linux): parse_chord valid/invalid/left-right; hold press/release in both key
orders; tap shorter than min_hold -> CANCEL; auto-repeat ignored; injected events ignored; Esc cancel; toggle mode;
max hold auto-release via tick; needs_menu_mask for ctrl+win and not for f9; extra keys while held; releasing a
non-chord key does nothing. Windows-only (skipUnless win32): KBDLLHOOKSTRUCT size, listener start/stop.

## tests/live_hotkey.py
`python tests/live_hotkey.py [--hotkey ctrl+win] [--mode hold]`: prints PRESS/RELEASE/CANCEL with timestamps and
hold duration for 30 s (or until Ctrl+C). The owner checks: events appear in Notepad, Chrome and VS Code focus;
the Start menu does not open on release; normal typing is unaffected while it runs; a quick tap prints CANCEL.
