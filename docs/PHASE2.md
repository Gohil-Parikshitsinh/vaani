# Phase 2: Live dictation on Windows

Goal: hold a hotkey, speak, release, and clean text appears where the cursor is, in any Windows app.
Branch: `phase2` (created from `dev` at the Phase 1E-1F integration). It is merged back into `dev` once 1G exists and
the owner has tested. Package: `vaani/desktop/` (Windows integration, kept separate from the headless `vaani/dictation/`).

## What can be tested where
- Online (sandbox is Linux): every decision is written as pure logic behind an interface and unit-tested: hotkey
  state machine, typing-vs-paste choice, INPUT sequence building, process-name parsing, pre-roll buffer.
- Owner on Windows: the real keyboard hook, typing into real apps, clipboard, foreground window, microphone.
  Each part ships a small `tests/live_*.py` script so the owner can test that part alone, without the full app.
- Windows APIs are called through `ctypes` (stdlib), so Phase 2 needs no new pip packages. Every Windows-only
  module must import cleanly on Linux (guard `ctypes.windll` behind `sys.platform == "win32"`).

## Order
```
2A Contracts ──┬──> 2B Global hotkey ──────┐
               ├──> 2C Text injection ─────┤
               ├──> 2D Active-app detection┼──> 2F `python -m vaani dictate`  (also needs 1G)
               └──> 2E Microphone capture ─┘
```
- Serial first: 2A.  Parallel: 2B, 2C, 2D, 2E (independent).  Last: 2F, after 1G is built on `dev` and merged in.

## 2A Contracts and fakes (S) -- done
`vaani/desktop/interfaces.py`, `vaani/desktop/settings.py`, `tests/desktop_fakes.py`
- Protocols: `HotkeyListener` (`start(callback: Callable[[HotkeyEvent], None])`, `stop()`, `running`),
  `TextInjector` (`inject(text, *, app=None) -> InjectResult`), `ForegroundAppProvider`
  (`current() -> AppInfo`), `AudioSource` (`open()`, `start_capture()`, `stop_capture()`,
  `read(timeout_s) -> np.ndarray | None`, `close()`, `overflows`).
- `HotkeyEvent` (PRESS/RELEASE/CANCEL), `InjectMethod` (TYPED/PASTED/CLIPBOARD_ONLY/FAILED), `AppInfo`
  (exe/title/pid/elevated, frozen), `InjectResult` (method/chars/elapsed_ms/error, frozen).
  `DesktopError`/`HotkeyError`/`InjectError`/`AudioError`.
- `DesktopSettings` (frozen dataclass, `from_env()` with `VAANI_*` overrides and validation, same style as
  `vaani/dictation/config.py`): hotkey, hotkey_mode, min_hold_ms, max_hold_s, mic_device, preroll_ms,
  paste_threshold_chars, type_chunk_units, type_chunk_pause_ms, clipboard_restore_delay_ms, newline_mode,
  exclude_from_clipboard_history, beeps.
- Fakes: `FakeHotkey`, `FakeInjector`, `FakeForegroundApp`, `FakeAudioSource` (pre-roll released at
  `start_capture()`, `read()` returns `None` once exhausted or not capturing) -- so 2F can be tested end to
  end online. All verified to satisfy their Protocols (`isinstance` checks).
- Tests: 42, covering enum values, dataclass immutability, error hierarchy, settings defaults/every env
  override/validation failures, every fake's behavior, Protocol conformance, and a subprocess check that
  `import vaani.desktop` never imports `sounddevice`.
- Deviation from this sketch: interface names follow the more detailed `docs/prompts/2A-contracts.md` spec
  rather than this file's shorthand -- `ForegroundAppProvider` (not `ForegroundApp`), and `AudioSource` uses
  `open()`/`start_capture()`/`stop_capture()`/`read()` (not a bare `start()`/`stop()`/frames-iterator), since
  that spec is the more detailed, later-written authority (same pattern as Phase 1's part files overriding
  this document's earlier sketch).

## 2B Global hotkey (M)
`vaani/desktop/hotkey.py`, `tests/live_hotkey.py`
- How it works: a Win32 low-level keyboard hook (`SetWindowsHookExW(WH_KEYBOARD_LL)`) on its own thread with a
  message loop. Each key down/up goes into a pure `ChordStateMachine`.
- Modes: hold-to-talk (press starts, release of any chord key stops) and toggle (press once to start, again to
  stop). Default chord: Ctrl+Win, configurable (e.g. right Alt, F9).
- Engineering details: ignore key auto-repeat; minimum hold (about 150 ms) so an accidental tap does nothing;
  maximum hold safety stop (e.g. 120 s); never swallow other keys; the chord's own keys must not leak a stray
  Win-key press (Start menu opening) on release, so inject a harmless key-up when needed.
- Online tests: the state machine with scripted key events (repeats, taps, overlapping keys, toggle, max hold).
- Live test: press and release the chord, see press/release events printed with timestamps.

## 2C Text injection (M)
`vaani/desktop/inject.py`, `tests/live_inject.py`
- Typing: `SendInput` with `KEYEVENTF_UNICODE`, one key-down/key-up pair per UTF-16 code unit (so Hindi, Gujarati
  and emoji surrogate pairs work); newlines as Enter (option: Shift+Enter for chat apps); sent in chunks with a
  tiny pause so slow apps keep up.
- Paste fallback: for long text (over about 200 chars) or apps known to drop synthetic keys: save the clipboard
  (Unicode text; note that images/other formats are not preserved), set the text, send Ctrl+V, restore the old
  clipboard after a short delay.
- Elevation: if the foreground app runs as administrator and Vaani does not, Windows blocks injection. Detect it
  (from 2D) and return `failed` with a clear reason, leaving the text on the clipboard so the user can paste.
- Online tests: strategy choice, UTF-16 unit splitting, INPUT record building (as plain data), chunking.
- Live test: a countdown, then types sample English/Hindi/Gujarati lines into whatever window has focus.

## 2D Active-app detection (S)
`vaani/desktop/window.py`, `tests/live_window.py`
- `GetForegroundWindow` -> `GetWindowThreadProcessId` -> `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` ->
  `QueryFullProcessImageNameW` -> exe name; `GetWindowTextW` for the title; token elevation check for `elevated`.
- Output feeds `profile_for_app()` (formal / casual / verbatim / neutral) from Phase 1F.
- Online tests: path parsing, fallbacks when access is denied (exe unknown -> neutral profile).
- Live test: prints the exe, title, elevation and chosen profile every second as you switch windows.

## 2E Microphone capture (M)
`vaani/desktop/audio.py`, `tests/live_audio.py`
- `sounddevice.InputStream` at 16 kHz mono int16 in 512-sample blocks (already a dependency); device chosen by
  index or name; resampling fallback if the device refuses 16 kHz.
- Always-open stream with a pre-roll ring buffer (about 300 ms): when the hotkey is pressed, the buffered audio is
  included, so the first syllable spoken while pressing the key is not lost. Frames are only forwarded while
  dictating.
- Handles device disconnects with a clear error.
- Online tests: pre-roll buffer and gating logic with synthetic blocks, resampler.
- Live test: hold Enter to record 3 s, shows level meter, saves `capture.wav` to listen back.

## 2F `python -m vaani dictate` (M) , needs 1G
`vaani/desktop/app.py`, entry point
- Flow: hotkey press -> start beep (winsound, stdlib) -> 2E frames into 1G's DictationSession (segmenting and
  transcribing while you talk) -> release -> stop beep -> final text -> 2C inject; 2D picks the tone profile at
  press time. Prints per-stage latency for every dictation.
- Runs the existing wake-word assistant only when asked (`python -m vaani` stays the assistant; `dictate` is new).
- Online tests: the whole flow with all fakes (hotkey, audio, injector, app, transcriber, LLM).
- Live test checklist for the owner: Notepad, Chrome (Gmail/Docs), WhatsApp Web or desktop, VS Code (verbatim),
  Hindi and Gujarati dictation, a long paragraph (paste path), an admin window (must fail gracefully), clipboard
  restored afterwards.

## Done when
All online tests pass on the branch; each live script works on the owner's PC; 2F works end to end after 1G;
branch merged into `dev`.
