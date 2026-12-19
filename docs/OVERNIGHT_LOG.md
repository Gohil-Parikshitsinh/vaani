# Overnight log

Autonomous run on branch `overnight`, started from `origin/dev` at commit `3f9f6e1`. Owner is asleep;
this log is written as each part finishes so a new session can resume (see docs/prompts/30-OVERNIGHT-MASTER.md,
section RESUME). Baseline before any work: 488 unittest tests passed, 8 skipped; `python tests/test_intent.py` OK.

## Phases
- [x] P0 CI on Windows
- [ ] P3 Voice edit commands (3A done, 3B/3C/3D pending)
- [ ] P4 Benchmark harness
- [ ] P5 Local backend service
- [ ] P6 Desktop app (Tauri + React)
- [ ] P7 Polish, packaging and hand-off

## P0: CI on Windows
- [x] `.github/workflows/ci.yml`, `requirements-dev.txt`, `docs/CI.md`: done (8f75b2e), +0 tests
  (no Python behavior changed, only workflow/docs files). `python-windows` and `python-linux` jobs run the
  full suite, `test_intent.py`, and `--help` checks for both CLIs on push/PR to overnight/dev/main plus
  manual dispatch. No model downloads in CI (VAANI_TEST_WHISPER/VAANI_TEST_MIC stay unset). Commented
  placeholder for the Phase 6 `desktop-app-windows` job.
- First CI run (both jobs) FAILED on exactly the kind of bug CI exists to catch: a pre-existing test
  (`test_models_available_false_without_faster_whisper` in `tests/test_dictation_whisper_backend.py`)
  assumed `faster_whisper` is never actually installed in the test environment -- true in this sandbox, but
  false in CI, which really does `pip install -r requirements.txt` (and `faster-whisper` is a listed
  dependency), so `models_available()` correctly returned `True` and the test's assumption, not the code,
  was wrong. Fixed by patching `importlib.util.find_spec` to return `None` within the test instead of
  relying on the ambient environment lacking the package. Full suite re-run (488 passed, 8 skipped) before
  pushing the fix.
- Second CI run surfaced a genuine Windows-only networking difference (`python-linux` passed, `python-windows`
  failed): `test_unreachable_port_raises_llm_error` in `tests/test_dictation_ollama.py` connects to a closed
  loopback port expecting an immediate refusal (Linux: instant `ConnectionRefusedError` -> `LLMError`
  "unreachable"). On the Windows runner the connection attempt was silently dropped and the call timed out
  instead (`LLMTimeout`) -- `ollama_client.py`'s classification logic is correct either way, this is a real
  platform/network behavior difference, not a code bug. Fixed the test to accept either outcome (both mean
  "nothing is there"). Proactively applied the same hardening to `tests/test_chat.py`'s analogous
  `test_unreachable_server_does_not_crash` (same risk, worse: its default 120s timeout would have made a hit
  slow as well as failing; forced to a short timeout for that test).
- CI status: GREEN on both `python-windows` and `python-linux` as of commit `db3d05e`. P0 fully done.

## P3A: multiple hotkey chords
- [x] `vaani/desktop/hotkey.py`, `interfaces.py`, `settings.py`, `app.py` (callback-signature only),
  `tests/test_desktop_hotkey.py`, `tests/test_desktop_contracts.py`, `tests/desktop_fakes.py`,
  `tests/test_desktop_app.py`: done (commit hash: see this commit, "P3A: multiple hotkey chords"), +30
  tests (518 total unittest tests passing, 9 skipped -- one new Windows-only skip for the two-arg-callback
  listener test, on top of the existing 8), `python tests/test_intent.py` OK.
- New setting `DesktopSettings.command_hotkey` (env `VAANI_COMMAND_HOTKEY`, default `"right_alt"`).
  `HotkeyListener.start()`'s callback is now `callback(event, chord_name)`; legacy one-argument callbacks
  are detected via `inspect.signature` and still called with just `event` (see
  `vaani.desktop.interfaces.dispatch_hotkey_callback`, and the `P3A` entries in docs/DECISIONS.md for the
  arity-detection and chord-overlap algorithms).
- `WindowsHotkeyListener` now builds one `ChordStateMachine` per named chord ("dictate", "command") behind
  a new pure `MultiChordHotkeyRouter` that enforces "only one chord active at a time, a second chord
  pressed while one is active is ignored" while still feeding every key event to every chord's own machine
  (so Start-menu/menu-bar masking -- the Phase 2B fix -- keeps working per chord, verified with new tests,
  not just assumed, including a regression test that a suppressed chord's `needs_menu_mask` still updates).
  Overlap is validated at `WindowsHotkeyListener.__init__` time (pure, raises `HotkeyError`, runs cross
  -platform) before `start()`'s Win32-only path is ever reached.
- `DictationApp._on_hotkey_event`/`_handle_event` take the new `(event, chord)` signature; the "dictate"
  chord behaves exactly as before, a "command" chord PRESS/RELEASE is logged
  ("command hotkey press/release: not implemented yet (see Phase 3D)") and otherwise a no-op -- 3D's job.
  `FakeHotkey.fire(event, chord="dictate")` updated to match, defaulting to "dictate" so every pre-3A test
  call site (`fire(event)`) kept working unchanged.
- All existing Phase 2 hotkey regression tests (including every Start-menu-mask test) pass unmodified.
  Full suite + `test_intent.py` + `python -m vaani dictate --help` all green before committing.
- Nothing for the owner to test live yet for 3A specifically (it's pure logic plus an unreached Win32 code
  path change); the full command-hotkey flow becomes live-testable once 3D lands. Owner checks for 3A, if
  curious before then: `python -c "from vaani.desktop.settings import DesktopSettings; from vaani.desktop.hotkey import WindowsHotkeyListener; WindowsHotkeyListener(DesktopSettings())"` should construct without error on Windows (proves the default chords don't overlap).
- Decisions recorded in docs/DECISIONS.md: callback backward-compatibility approach, chord
  overlap-validation algorithm, command chord mode fixed to "hold", suppressed chords still see every key
  event (menu-mask correctness).

## P3B: command interpreter (pure)
- [x] `vaani/commands/__init__.py`, `interpret.py`, `transform.py`, `tests/test_commands_interpret.py`,
  `tests/test_commands_transform.py`: done, +92 tests (610 total unittest tests passing, 9 skipped --
  same 9 as baseline, no new skips), `python tests/test_intent.py` and `test_chat.py` OK.
- `interpret(instruction) -> Command(kind, params)`: rule-based keyword matching (word-boundary-safe for
  Devanagari/Gujarati, same `_b()`-style helper as `vaani/dictation/cleaner.py`, not a plain `\b`) across
  English, Hindi (Devanagari + romanized) and Gujarati; 60 phrasing tests across all 8 `CommandKind`
  values, never raises (falls back to CUSTOM, verified on empty/whitespace/gibberish/emoji/5000-char input).
- `CommandTransformer(llm, timeout_s=60)`: no rule-based fallback by design (commands are an explicit
  action that needs the LLM, unlike dictation) -- `llm is None` -> `ok=False,
  reason="LLM not running: start Ollama"`. Reused `vaani.dictation.postprocess`'s `_looks_like_chatter`,
  `_lost_entity` and `_script_changed`, and `vaani.dictation.cleaner.detect_script` directly (per the part
  file's explicit instruction to reuse them) instead of reimplementing the same regexes; wrote a local,
  command-specific `_parse_output`/system-prompt/`_SCHEMA` since those are shaped around `Command.kind`/
  `params`, not `Profile`. Guardrails: selection >4000 chars rejected before any LLM call; bad JSON/empty/
  chatter -> `ok=False`; SHORTEN/SUMMARIZE must be strictly shorter (entity-survival check skipped for
  those two, per spec); all other kinds must not lose a number/URL/e-mail and must not change script
  (TRANSLATE instead checks the output script matches the target, treating "mixed"/"none" as inconclusive
  rather than a failure, same judgment call `_script_changed` already makes).
- Decisions recorded in `docs/DECISIONS.md`: default TRANSLATE target ("en") when no language is named;
  `hi-roman` (romanized Hindi) shares Latin script with `en` so the script guardrail cannot tell them
  apart (accepted limitation, not fixed with extra NLP).
- Risks/open questions for 3C/3D: `Command.params` keys are informal (`"tone"`, `"target"`, `"n"`/`"unit"`,
  `"instruction"`) -- 3D's app-integration layer should treat them as opaque and pass them straight to
  `CommandTransformer.apply()` rather than re-deriving them. The length hint in SUMMARIZE
  (`{"n": int, "unit": ...}`) is advisory only -- `CommandTransformer` does not enforce it against the
  LLM's actual output length/line count, just the general "must be shorter" rule; 3D/owner testing may
  want to judge whether the LLM honors it closely enough in practice. No new dependencies.
- Push: see the "P3B: command interpreter" commit itself for the push result (this log entry is written
  and committed before the push step runs).
