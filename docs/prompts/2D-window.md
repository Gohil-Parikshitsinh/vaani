# PART 2D: Active-app detection

Read docs/prompts/20-MASTER-PHASE2.md first. Parallel with 2B, 2C, 2E. Needs 2A.

## GOAL
Know which app the user is dictating into (exe name, window title, whether it runs as administrator) so Vaani can
pick the tone profile (Outlook formal, WhatsApp casual, VS Code verbatim) and avoid injecting into admin windows.

## YOUR FILES
- vaani/desktop/window.py
- tests/test_desktop_window.py
- tests/live_window.py

## Pure logic (tested online)
- `exe_from_path(path: str | None) -> str | None`: lowercase file name from a full Windows path
  ("C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" -> "chrome.exe"); handles None, empty, forward
  slashes, trailing spaces.
- `resolve_uwp(frame_host_pid, children: list[tuple[pid, exe]]) -> exe`: Store apps (WhatsApp desktop, Calculator,
  Mail) show "applicationframehost.exe" as the foreground process; the real app is a child window owned by a
  different process. Pick the first child whose pid differs from the frame host; keep the frame host if none.
- `app_profile(app: AppInfo, overrides=None) -> Profile`: thin wrapper over vaani.dictation.profiles.profile_for_app.

## Windows layer (owner tests)
`WindowsForegroundApp()` implementing ForegroundAppProvider. `current()`:
1. `GetForegroundWindow()`; no window -> AppInfo(None, "", None, None).
2. `GetWindowThreadProcessId` -> pid; `GetWindowTextW` (buffer from GetWindowTextLengthW) -> title.
3. `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION=0x1000, False, pid)` -> `QueryFullProcessImageNameW` -> exe.
4. If exe is applicationframehost.exe: `EnumChildWindows` collecting (pid, exe) of children, then resolve_uwp.
5. Elevation: `OpenProcessToken(TOKEN_QUERY)` + `GetTokenInformation(TokenElevation)`. Access denied (common for
   elevated processes seen from a normal process) -> elevated=None, and document that 2C treats None conservatively
   only when OpenProcess itself failed.
6. Always close handles (CloseHandle) in finally blocks; never raise: on any failure return what is known.
Each call should take well under 5 ms; it runs once per hotkey press.

## TESTS
tests/test_desktop_window.py (pure): exe_from_path cases; resolve_uwp with and without a distinct child; app_profile
mapping for outlook.exe, whatsapp.exe, code.exe, chrome.exe, None. Windows-only: current() returns a non-empty exe
for the test runner's own console window and finishes under 50 ms.

## tests/live_window.py
`python tests/live_window.py [--seconds 30]`: once per second prints exe, title (trimmed), pid, elevated, the chosen
profile and the call time in ms. The owner switches between Notepad, Chrome, WhatsApp, VS Code, Calculator (UWP) and
an admin Command Prompt and checks each line.
