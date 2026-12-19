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

## 2B Global hotkey (M) -- done
`vaani/desktop/hotkey.py`, `tests/test_desktop_hotkey.py`, `tests/live_hotkey.py`
- How it works: a Win32 low-level keyboard hook (`SetWindowsHookExW(WH_KEYBOARD_LL)`) on its own thread with a
  message loop. Each key down/up goes into a pure `ChordStateMachine`.
- Modes: hold-to-talk (press starts, release of any chord key stops) and toggle (press once to start, again to
  stop). Default chord: Ctrl+Win, configurable (e.g. right Alt, F9).
- Engineering details: ignore key auto-repeat; minimum hold (about 150 ms) so an accidental tap does nothing;
  maximum hold safety stop (e.g. 120 s); never swallow other keys; the chord's own keys must not leak a stray
  Win-key press (Start menu opening) on release, so inject a harmless key-up when needed.
- Online tests: 33, the state machine with scripted key events (repeats, taps, overlapping keys, toggle, max
  hold); 3 Windows-only (`skipUnless`): `KBDLLHOOKSTRUCT`/`INPUT` size, listener start/stop.
- Deviations: extra non-chord keys held during an active hold-mode session emit no events and do not cancel
  (only Esc or a chord-member release ends the session, per spec's documented choice); `needs_menu_mask` is a
  live boolean (true only while a win/alt chord key is actually held), not a one-shot flag.
- Shared Win32 structs (`INPUT`/`KEYBDINPUT`/...) were duplicated with 2C and consolidated into
  `vaani/desktop/win32.py` during integration (pure refactor, no test or behavior change).
- Risk for 2F: the hook proc swallows all exceptions internally (required -- it must never raise), so a silent
  bug there would show up only as missing events, not a crash.
- Live test: `python tests/live_hotkey.py [--hotkey ctrl+win] [--mode hold]`. Hold/release the chord with
  Notepad, Chrome and VS Code focused. Success: PRESS/RELEASE print with a sensible held duration; the Start
  menu never pops on release; normal typing elsewhere is unaffected while it runs; a tap under 150 ms prints
  CANCEL instead of RELEASE; Ctrl+C stops it early.

## 2C Text injection (M) -- done
`vaani/desktop/inject.py`, `tests/test_desktop_inject.py`, `tests/live_inject.py`
- Typing: `SendInput` with `KEYEVENTF_UNICODE`, one key-down/key-up pair per UTF-16 code unit (so Hindi, Gujarati
  and emoji surrogate pairs work); newlines as Enter (option: Shift+Enter for chat apps); sent in chunks with a
  tiny pause so slow apps keep up.
- Paste fallback: for long text (over about 200 chars) or apps known to drop synthetic keys: save the clipboard
  (Unicode text; note that images/other formats are not preserved), set the text, send Ctrl+V, restore the old
  clipboard after a short delay.
- Elevation: if the foreground app runs as administrator and Vaani does not, Windows blocks injection. Detect it
  (from 2D) and return `failed` with a clear reason, leaving the text on the clipboard so the user can paste.
- Online tests: 36, strategy choice, UTF-16 unit splitting, INPUT record building (as plain data), chunking; 2
  Windows-only (`skipUnless`): `sizeof(INPUT)` (40/28 on 64/32-bit), a real clipboard round-trip.
- Deviations: the "built-in set of apps that drop synthetic Unicode keys" is an empty `frozenset` by default,
  plus an `apps_that_drop_unicode` keyword on `plan_injection()` to configure it without hardcoding; `Plan`/
  `InjectStrategy` are a small new type local to `inject.py` (not in 2A's `interfaces.py`, since
  `plan_injection`'s return type wasn't predefined there); explicitly defined fixed-width ctypes aliases
  instead of `ctypes.wintypes` (whose `DWORD`/`ULONG` are 8-byte `c_ulong` on 64-bit Linux, not matching the
  real 4-byte Win32 ABI) -- lets `sizeof(INPUT)` be verified correct even off Windows. On elevation-check
  failure, `own_elevated` defaults to `False` (prefers `clipboard_only` over risking a failed injection into
  an elevated window).
- Risk for 2F: untested on real Windows; validate across the listed apps including an elevated Command Prompt.
- Live test: `python tests/live_inject.py [--mode type|paste] [--delay 5]`. Focus Notepad/Chrome/WhatsApp/VS
  Code/an admin Command Prompt during the countdown; it types English, Hindi, Gujarati, an emoji line and a
  two-line sample. Success: all five appear correctly in normal apps (method typed/pasted); the admin Command
  Prompt instead reports `clipboard_only` without typing; the clipboard is restored afterward (except for the
  intentional `clipboard_only` case).

## 2D Active-app detection (S) -- done
`vaani/desktop/window.py`, `tests/test_desktop_window.py`, `tests/live_window.py`
- `GetForegroundWindow` -> `GetWindowThreadProcessId` -> `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` ->
  `QueryFullProcessImageNameW` -> exe name; `GetWindowTextW` for the title; token elevation check for `elevated`.
- Output feeds `profile_for_app()` (formal / casual / verbatim / neutral) from Phase 1F.
- Online tests: 25, path parsing, fallbacks when access is denied (exe unknown -> neutral profile); 1
  Windows-only (`skipUnless`): `current()` under 50 ms.
- Elevation documentation (no spec deviation, just made explicit): `elevated=None` with `exe=None` means
  `OpenProcess` itself failed (a strong "probably elevated" signal); `elevated=None` with a known `exe` means
  `OpenProcess` succeeded but the token check was denied (a weaker signal) -- 2C treats both conservatively.
- Risk for 2F: untested on real Windows; the owner must verify UWP resolution (Calculator/WhatsApp, which
  show `applicationframehost.exe` without this fix) and elevation detection on an admin window live.
- Live test: `python tests/live_window.py [--seconds 30]`. Switch between Notepad, Chrome, WhatsApp, VS Code,
  Calculator (UWP) and an admin Command Prompt. Success: once/second prints exe, title, pid, elevated, the
  chosen profile and call time -- correct exe names (not `applicationframehost.exe` for Calculator/WhatsApp),
  correct profiles (verbatim for VS Code/cmd, casual for WhatsApp, neutral otherwise), `elevated=True` on the
  admin window, call time well under 5 ms, no tracebacks.

## 2E Microphone capture (M) -- done
`vaani/desktop/audio.py`, `tests/test_desktop_audio.py`, `tests/live_audio.py`
- `sounddevice.InputStream` at 16 kHz mono int16 in 512-sample blocks (already a dependency); device chosen by
  index or name; resampling fallback if the device refuses 16 kHz.
- Always-open stream with a pre-roll ring buffer (about 300 ms): when the hotkey is pressed, the buffered audio is
  included, so the first syllable spoken while pressing the key is not lost. Frames are only forwarded while
  dictating.
- Handles device disconnects with a clear error.
- Online tests: 28, pre-roll buffer and gating logic with synthetic blocks, resampler (48000/44100 -> 16000
  length accuracy, bit-exact match between chunked and whole-signal resampling); a subprocess check that
  importing the module never imports `sounddevice`; a `VAANI_TEST_MIC=1`-gated real-device test (skipped here).
- Deviations: the resampler's "within 1 sample" length bound only reliably holds for downsampling (the two
  spec-named rate pairs, the only realistic device-fallback scenario) -- a structural property of
  position-based streaming linear interpolation, not a bug; `PrerollGate.push()`/`stop()` fully serialize on
  one lock so a frame can never leak into the queue mid-stop, while `read()` stays lock-free; `live_audio.py`
  treats `--seconds` as a safety cap (Enter-to-stop is still the primary path, since the spec didn't fully
  reconcile `--seconds` with Enter-based start/stop).
- Risk for 2F: `MicrophoneSource`'s device-rejects-16kHz fallback path and overflow counting are untested
  against real hardware.
- Live test: `python tests/live_audio.py [--device NAME_OR_INDEX] [--seconds 4] [--out capture.wav]`. Lists
  devices, opens the mic, shows a level meter, Enter starts/stops, saves a 16 kHz WAV, reports duration/
  overflow count/pre-roll-included. Success: the saved file's first word is complete (not clipped); then
  `python -m vaani.dictation capture.wav --realtime` transcribes it end to end.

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
