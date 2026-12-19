# PART 2A: Desktop contracts and fakes

Read docs/prompts/20-MASTER-PHASE2.md first. Single agent; runs before 2B-2E.

## GOAL
Define the interfaces and data types that 2B-2F share, plus fakes, so the four parallel agents can build against
fixed contracts and 2F can be tested end to end on Linux.

## YOUR FILES
- vaani/desktop/__init__.py (re-exports from interfaces.py only)
- vaani/desktop/interfaces.py
- vaani/desktop/settings.py
- tests/desktop_fakes.py
- tests/test_desktop_contracts.py
Plus: CLAUDE.md (Layout + Status), docs/PHASE2.md (mark 2A done).

## interfaces.py
- `HotkeyEvent` (str Enum): PRESS, RELEASE, CANCEL (Esc during dictation).
- `HotkeyListener` Protocol: `start(callback: Callable[[HotkeyEvent], None]) -> None`, `stop() -> None`,
  `running: bool`. The callback is called from the listener's thread and must return quickly.
- `InjectMethod` (str Enum): TYPED, PASTED, CLIPBOARD_ONLY (could not inject, text left on clipboard), FAILED.
- `InjectResult` (frozen dataclass): method, chars, elapsed_ms, error: str | None.
- `TextInjector` Protocol: `inject(text: str, *, app: AppInfo | None = None) -> InjectResult`.
- `AppInfo` (frozen dataclass): exe: str | None (lowercase file name, e.g. "chrome.exe"), title: str, pid: int | None,
  elevated: bool | None (None = unknown).
- `ForegroundAppProvider` Protocol: `current() -> AppInfo`.
- `AudioSource` Protocol: `open() -> None` (start the always-on stream), `start_capture() -> None` (begin forwarding,
  including pre-roll), `stop_capture() -> None`, `read(timeout_s: float) -> np.ndarray | None` (next 512-sample
  int16 frame while capturing, None on timeout), `close() -> None`, `overflows: int`.
- `DesktopError(Exception)` and subclasses `HotkeyError`, `InjectError`, `AudioError`.

## settings.py
`DesktopSettings` (frozen dataclass) with `from_env()` (VAANI_ prefix) and validation:
hotkey="ctrl+win" (VAANI_HOTKEY), hotkey_mode="hold" ("hold"|"toggle", VAANI_HOTKEY_MODE),
min_hold_ms=150, max_hold_s=120.0, mic_device: str | None = None (VAANI_MIC, index or name substring),
preroll_ms=300, paste_threshold_chars=200, type_chunk_units=50, type_chunk_pause_ms=5,
clipboard_restore_delay_ms=400, newline_mode="enter" ("enter"|"shift_enter"), exclude_from_clipboard_history=True,
beeps=True (VAANI_BEEPS). Follow the same casting/validation style as vaani/dictation/config.py.

## tests/desktop_fakes.py
- `FakeHotkey`: `start(cb)` stores the callback; `fire(event)` calls it; records start/stop.
- `FakeInjector(result_method=TYPED)`: records every (text, app) and returns InjectResult.
- `FakeForegroundApp(apps: list[AppInfo])`: returns them in turn (last one repeats).
- `FakeAudioSource(frames: list[np.ndarray], preroll: list[np.ndarray] = [])`: honors open/start/stop/read semantics,
  returns None when exhausted.
All satisfy their Protocols (runtime_checkable isinstance checks in tests).

## TESTS (tests/test_desktop_contracts.py)
Enum values, dataclass immutability, settings defaults/env overrides/validation errors, every fake's behavior and
Protocol conformance, and a subprocess check that `import vaani.desktop` imports neither ctypes.windll users nor
sounddevice.

## DEFINITION OF DONE
Master's definition of done; commit "Phase 2A: desktop contracts, settings and fakes" on `phase2`. No live test.
