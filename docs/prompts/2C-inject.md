# PART 2C: Text injection

Read docs/prompts/20-MASTER-PHASE2.md first. Parallel with 2B, 2D, 2E. Needs 2A.

## GOAL
Put the final text where the user's cursor is, in any Windows app, including Hindi and Gujarati, without breaking
the user's clipboard or keyboard state.

## YOUR FILES
- vaani/desktop/inject.py
- tests/test_desktop_inject.py
- tests/live_inject.py

## Pure logic (tested online)
- `utf16_units(text) -> list[int]`: UTF-16 code units (surrogate pairs for emoji); `\r\n` and `\r` normalized to `\n`.
- `plan_injection(text, *, settings, app: AppInfo | None, own_elevated: bool) -> Plan`:
  - empty text -> nothing to do;
  - app.elevated is True and own_elevated is False -> CLIPBOARD_ONLY (Windows blocks injection into admin windows);
  - len(text) > settings.paste_threshold_chars, or app.exe in a small built-in set of apps that drop synthetic
    Unicode keys (keep it empty by default but configurable), -> PASTE; otherwise TYPE.
- `build_key_events(text, newline_mode) -> list[KeyEvent]`: for each UTF-16 unit a key-down and key-up with
  KEYEVENTF_UNICODE (wVk=0, wScan=unit); `\n` -> VK_RETURN down/up (with VK_SHIFT around it for "shift_enter");
  `\t` -> VK_TAB. KeyEvent is plain data so it is testable without ctypes.
- `chunk(events, size)`: groups for SendInput calls (never split a down/up pair or a surrogate pair).

## Windows layer (owner tests)
`WindowsInjector(settings)` implementing TextInjector:
1. Wait until the user has physically released Ctrl, Shift, Alt and Win (GetAsyncKeyState), up to 1 s; otherwise
   typed letters would become shortcuts (Ctrl+A, Win+L...). If keys are still held after 1 s, fall back to
   CLIPBOARD_ONLY with an error explaining why.
2. TYPE: convert KeyEvents to INPUT structures (INPUT_KEYBOARD=1; correct union layout; sizeof check), SendInput per
   chunk, sleep type_chunk_pause_ms between chunks; if SendInput returns fewer events than sent, stop and report
   FAILED with GetLastError (often UIPI / elevation).
3. PASTE: clipboard backup (CF_UNICODETEXT only; other formats such as images cannot be preserved: document it),
   set our text (GlobalAlloc GMEM_MOVEABLE, GlobalLock, copy, GlobalUnlock, SetClipboardData), also register and set
   "ExcludeClipboardContentFromMonitorProcessing" when settings.exclude_from_clipboard_history (keeps dictated text
   out of Win+V history and cloud clipboard), send Ctrl+V via SendInput, wait clipboard_restore_delay_ms, then restore
   the previous text ONLY if the clipboard still holds our text (compare GetClipboardSequenceNumber), so a copy the
   user made meanwhile is never overwritten. OpenClipboard can fail when another app holds it: retry up to 10 times,
   20 ms apart.
4. CLIPBOARD_ONLY: put the text on the clipboard (not excluded from history, since the user must paste it) and
   return that method with the reason.
5. `own_process_elevated()` helper (OpenProcessToken + GetTokenInformation(TokenElevation)).
Return InjectResult with method, chars and elapsed_ms in every case; never raise for normal failures.

## TESTS
tests/test_desktop_inject.py (pure): utf16_units for English, Hindi (combining marks), Gujarati, emoji surrogates,
CRLF; plan_injection for every branch; build_key_events for letters, newline both modes, tab, surrogate pairs;
chunking never splits pairs. Windows-only: sizeof(INPUT) is 40 on 64-bit Python and 28 on 32-bit (assert based on
ctypes.sizeof(ctypes.c_void_p)), clipboard round-trip (set, read back, restore).

## tests/live_inject.py
`python tests/live_inject.py [--mode type|paste] [--delay 5]`: counts down, then injects into whatever window has
focus: an English sentence, a Hindi sentence, a Gujarati sentence, a line with an emoji, two lines (newline test),
then reports the InjectResult for each and whether the clipboard was restored. The owner runs it with focus in
Notepad, Chrome (a text box), WhatsApp, VS Code and an admin Command Prompt (expected: CLIPBOARD_ONLY).
