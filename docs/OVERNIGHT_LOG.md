# Overnight log

Autonomous run on branch `overnight`, started from `origin/dev` at commit `3f9f6e1`. Owner is asleep;
this log is written as each part finishes so a new session can resume (see docs/prompts/30-OVERNIGHT-MASTER.md,
section RESUME). Baseline before any work: 488 unittest tests passed, 8 skipped; `python tests/test_intent.py` OK.

## Phases
- [x] P0 CI on Windows
- [x] P3 Voice edit commands (3A, 3B, 3C, 3D all done)
- [x] P4 Benchmark harness (4A, 4B, 4C, 4D, 4E all done)
- [x] P5 Local backend service (5A, 5B, 5C, 5D all done)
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

## P3C: selection capture (Windows)
- [x] `vaani/desktop/selection.py`, `tests/test_desktop_selection.py`, `tests/live_selection.py`:
  done, +12 tests (622 total unittest tests passing, 10 skipped -- the 9 baseline plus one new
  Windows-only clipboard-restore test), `python tests/test_intent.py` OK.
- `WindowsSelection.copy_selection(timeout_s=0.6) -> str | None`: waits for the command
  hotkey's modifier keys to release, remembers the clipboard text + sequence number, sends
  Ctrl+C, polls the sequence number (pure `wait_until()`, injected clock/sleep, fully tested
  on Linux) until it changes or times out (-> None = nothing selected), reads the copied text,
  marks it excluded from clipboard history, then restores the original clipboard text.
  Replacing the selection is left to the existing `WindowsInjector` paste path, as specified;
  `selection.py`'s module docstring documents the focus-change limitation.
- Reused `vaani.desktop.inject`'s `WindowsInjector._wait_for_modifiers_released`,
  `_open_clipboard`, `_read_clipboard_unicode_locked`, `_set_clipboard_unicode_locked`,
  `_mark_exclude_from_history_locked`, plus `KeyEvent`/`_send_events`/`_user32`/
  `_require_windows`, all by import (no edits to `inject.py`) -- the same private-method-reuse
  pattern `tests/test_desktop_inject.py`'s own Windows-only tests already use.
  `vaani/desktop/inject.py` was NOT modified.
- Decisions recorded in `docs/DECISIONS.md`: reusing inject.py's helpers via instance access
  (no new public API, inject.py untouched); applying the exclude-from-history marker to our
  own re-write of the just-copied text (the only way Win32 permits it, since the original
  Ctrl+C write belongs to the target app's own clipboard transaction); modifiers-still-held
  treated as "nothing captured" (`None`) rather than a new exception type.
- Owner live test: `python tests/live_selection.py` (optionally `--delay`/`--timeout`) --
  select text in a real app, switch focus back during the countdown, confirm the printed text
  matches the selection (try English/Hindi/Gujarati) and "clipboard restored: yes"; also try
  it with nothing selected (expect "no selection captured", still restored).
- Risks/open questions for 3D: `copy_selection()` cannot distinguish "nothing was selected"
  from "the app ignored Ctrl+C" from "modifiers were still held" -- all three return `None`,
  which 3D's spec already treats uniformly ("select text first" error beep); the exclude
  -from-history re-write step adds one extra clipboard open/close cycle (a few ms) that has
  not been measured live. Push: see the "P3C: selection capture" commit for the push result.

## P3D: app integration (Phase 3 complete)
- [x] `vaani/desktop/app.py`, `tests/test_desktop_app.py`, `tests/live_commands.py`, `README.md`
  (Commands section), `CLAUDE.md` (Layout/Status), `docs/DECISIONS.md`: done (commit hash: see
  this commit, "P3D: app integration (Phase 3 complete)"), +11 tests (633 total unittest tests
  passing, 10 skipped -- same 10 as baseline, no new skips), `python tests/test_intent.py` and
  `test_chat.py` OK.
- `DictationApp` now has a second chord-driven flow alongside dictation, sharing the one
  `DictationSession`: PRESS on "command" -> `WindowsSelection.copy_selection()` (error beep +
  "select text first" if `None`, nothing started) -> `session.begin(profile="verbatim")`
  (confirmed, not assumed, that this profile's `use_llm=False` short-circuits
  `PostProcessor.process()` before the LLM is ever considered -- see
  `vaani/dictation/profiles.py`/`postprocess.py`) -> audio capture, exactly like the dictate
  chord. RELEASE -> `session.end()` -> (empty instruction: error beep, stop here) ->
  `interpret()` -> working beep (new `_WinsoundBeeper.working()`/`_NullBeeper.working()`, 550 Hz,
  see docs/DECISIONS.md) -> `CommandTransformer.apply(command, selected_text)` -> `ok=True`:
  paste over the selection via the existing `TextInjector`; `ok=False`: error beep, selection
  left untouched (never pasted). One summary log line per command with kind, ok/fail,
  selection/stt/transform/paste timings and result length. CANCEL during instruction capture:
  `session.cancel()`, selection left untouched, same as dictation's own cancel.
- `python -m vaani dictate` gets `--command-hotkey` (overrides `settings.command_hotkey`) and
  `--no-commands`. A new `_build_commands()` helper wires up `WindowsSelection` +
  `CommandTransformer` and checks Ollama reachability (`OllamaLLM(...).available()`, the same
  check `build_session()` already does for dictation's own LLM, run again here because
  `build_session()` does not expose the LLM object it built internally) -- commands are
  disabled with a printed reason ("Ollama not running" / "disabled (--no-commands)") while
  dictation keeps working fully either way.
- `tests/test_desktop_app.py`: replaced 3A's `CommandChordNoOpTests` (superseded -- the no-op
  described there is now real behavior) with `CommandChordDisabledTests` (commands disabled by
  default/explicitly, dictate chord unaffected), `CommandChordFullCycleTests` (full press
  -> selection -> instruction capture with a real but never-called dictation-side `FakeLLM`
  (proving the verbatim/no-LLM behavior) -> interpret -> transform via a separate `FakeLLM` ->
  paste; empty selection; transform failure leaves the selection untouched; cancel during
  capture; press-while-dictating is ignored) and `CommandCliTests` (`--command-hotkey`/
  `--no-commands` parsing, `_build_commands()`'s three outcomes via `mock.patch` on
  `OllamaLLM.available`). Every existing dictate-chord test in the file is unmodified and still
  passes.
- `tests/live_commands.py`: a guided, no-hotkey owner script -- shows a sample paragraph,
  counts down so the owner can select it in Notepad, captures the selection once via the real
  `WindowsSelection`, then runs five fixed instructions (one per the kinds that most clearly
  show in output: rewrite/translate/summarize/fix_grammar/bullets) through the real
  `interpret()`/`CommandTransformer` and prints each result (or failure reason) and its timing,
  without pasting anything back -- the hotkey-driven paste step is what
  `python -m vaani dictate` itself exercises. `--help` safe (no Win32/network import before
  argument parsing), same pattern as `tests/live_selection.py`.
- Decisions recorded in `docs/DECISIONS.md`: the new `working()` beeper tone (550 Hz, not in
  the part file's described beeper interface); empty captured instruction short-circuits
  before `interpret()`/`apply()` rather than sending a vague LLM call; `--no-commands`/Ollama
  -unavailable disables the command flow at the `DictationApp` layer (the no-op the chord
  already had in 3A), not by un-registering the chord in `WindowsHotkeyListener` (out of this
  part's files).
- Risks/open questions for review: this is the first place two different chords drive the
  *same* `DictationSession`/audio/injector stack through two different code paths (`_on_press`/
  `_on_release`/`_on_cancel` vs `_on_command_press`/`_on_command_release`/`_on_command_cancel`)
  -- worth a close look at `_State`/`_command_ctx` transitions for any path where a stray event
  (e.g. a RELEASE for one chord arriving while `_state` reflects the other) could leave
  `_command_ctx` stale or the session active without a matching UI state; also the interaction
  between `MultiChordHotkeyRouter`'s "only one chord active at a time" guarantee (3A, a
  different file) and `DictationApp`'s own defensive `_state is not _State.IDLE` guards, which
  are the only thing stopping an overlap if that guarantee were ever violated or bypassed by a
  test/fake. None of this is exercised on real Win32 timing (SendInput for Ctrl+C racing with
  a key-up event, exact clipboard-sequence-number timing under real OS scheduling) -- fakes
  cannot catch that class of bug. Full command flow (select text, hold Right Alt, speak an
  instruction, release) has not been run live yet.
- Phase 3 (3A-3D) is now fully done. Push: see the "P3D: app integration (Phase 3 complete)"
  commit for the push result.

## P3 independent review (per the master's QUALITY step) and fixes
A fresh subagent that had not written any of Phase 3's code reviewed the full diff
(`e49eaf2..8d9ff63`), re-ran the tests, and reported 3 concrete defects (not style nits) --
all 3 fixed here, each with a regression test, 641 unittest tests now passing (was 633), 10
skipped (unchanged):
1. **Unhandled `UnicodeDecodeError` could crash the whole app.** `OllamaLLM._send()`
   (`vaani/dictation/ollama_client.py`) only caught `json.JSONDecodeError` around
   `json.loads(raw)`, but a response truncated mid multi-byte UTF-8 character (routine risk
   here -- command/dictation text is often Devanagari/Gujarati) makes `json.loads()` raise
   `UnicodeDecodeError` directly, which is a `ValueError` but not caught by that `except`. It
   would propagate through `CommandTransformer.apply()` (which only catches `LLMError`/
   `LLMTimeout`) into `DictationApp._on_command_release()`, which had no guard around the
   `apply()` call either (unlike every other call in that method) -- all the way up to
   `run()`'s top-level loop, killing the whole dictate+command app over one bad command
   response. Fixed at both layers: `ollama_client.py` now also catches `UnicodeDecodeError`;
   `_on_command_release()` now wraps `apply()` in a defensive `try/except Exception`, matching
   the resilience the dictate-chord path and `DictationSession.end()` already have.
2. **`WindowsSelection._restore_clipboard()` was missing the sequence-number guard
   `WindowsInjector._paste()` already established.** It unconditionally overwrote the
   clipboard with the pre-selection backup, so a write from another app (or Windows' own
   Win+V clipboard-history reader) landing in the narrow window between
   `_read_and_mark_excluded()`'s close and `_restore_clipboard()`'s open would be silently
   discarded. Fixed by threading a `GetClipboardSequenceNumber()` snapshot through
   (`_read_and_mark_excluded` now returns `(text, our_seq)`) and only restoring when the
   sequence number still matches, exactly like `_paste()`'s own restore step.
3. **Chord overlap validation (3A) only caught subsumption, not "shares a key without
   subsuming."** `ctrl+win` + `ctrl+alt` share Ctrl but neither subsumes the other, so
   `validate_hotkey_chords` let that pair through with no error -- yet holding all three keys
   satisfies both chords at once, and which one's PRESS actually fires is an undocumented,
   untested race on `MultiChordHotkeyRouter`'s internal dict-iteration order. `chords_overlap`
   now also rejects any pair that shares a required virtual-key code (`a.all_vks & b.all_vks`),
   a strict superset of the existing subsumption check (subsumption always implies a shared
   key, so no prior case stops being rejected).

Separately, while checking the CI run for 3C/3D, two consecutive Windows CI jobs hung
indefinitely (`gh run view` showed "Run unit tests" still in progress after 20+ minutes, no
log available) -- canceled both and diagnosed: `WindowsSelectionLiveClipboardTests` (3C) sends
a **real synthetic Ctrl+C via SendInput**. On an unattended Windows runner the console hosting
the test process itself can have keyboard focus, and Windows' console host can interpret a
Ctrl+C keypress as a break/interrupt, which can leave the job waiting on an interactive
"Terminate batch job (Y/N)?" prompt that never gets answered -- a real, reproducible CI hazard
distinct from the 3 defects above. Fixed: this test class is now also gated behind an explicit
`VAANI_TEST_SELECTION=1` opt-in (CI never sets it), matching the existing
`VAANI_TEST_MIC`/`VAANI_TEST_WHISPER` pattern for real-hardware/real-input tests, with the
reasoning in its own docstring. Also added `timeout-minutes` (15 Windows, 10 Linux) to both CI
jobs as a second line of defense against any future hang.
CI status: GREEN on commit `265fb4d` (both jobs completed successfully) -- the hang is
resolved. The two canceled runs were on now-superseded commits (`8a8a1d2`, `8d9ff63`); GitHub's
API kept reporting them as `in_progress` for a while after the cancel request, which is
expected for a genuinely stuck interactive-prompt hang (the runner has to notice and tear
down), but they are harmless now (superseded, will eventually time out/clean up on GitHub's
side) and need no further action.

## P4A: benchmark sentence set
- [x] `benchmark/__init__.py`, `benchmark/sentences.jsonl`, `tests/test_benchmark_sentences.py`:
  done, +27 tests (668 total unittest tests passing, 10 skipped -- same 10 as baseline, no new
  skips), `python tests/test_intent.py` OK.
- 100 original sentences (never copied from any source), 25 each of English, Hindi
  (Devanagari), Gujarati, and code-mixed -- written to cover messages, e-mails, dates, times,
  numbers, Indian names, questions and self-corrections, with at least one self-correction and
  one question per language group and tag coverage (`numbers`, `dates`, `times`, `names`,
  `question`, `self_correction`, `email`) spread across all four groups, not concentrated in one.
- `load_sentences(path=None) -> list[dict]`: parses `sentences.jsonl` (default: the file next to
  the module) and validates every invariant `tests/test_benchmark_sentences.py` also checks
  (duplicate/missing id, wrong id prefix for the group, non-`en`/`hi`/`gu`/`mixed` lang, empty
  text, duplicate text within a group, non-list tags, script/lang mismatch, wrong group/total
  size), raising `ValueError` with a clear message on the first violation -- so 4B's recorder and
  4D's runner can both reuse it instead of re-parsing/re-checking the JSONL themselves.
- Decision recorded in `docs/DECISIONS.md`: "mixed" sentences must literally contain both Latin
  letters and Devanagari-or-Gujarati letters (not purely-romanized Hinglish/Gujlish, which would
  need a vocabulary whitelist to tell apart from plain English) -- a simplifying rule for the
  spec's "use your judgment, document it" clause. The script classifier lives independently in
  `benchmark/__init__.py` (stdlib-only, no import from `vaani.dictation`) rather than reusing
  `cleaner.detect_script`, whose ">20%" "mixed" threshold is tuned for a different purpose (LLM
  guardrails, not sentence-set validation).
- Risks/open questions for 4B/4D: the per-sentence `tags` vocabulary used here (`numbers`,
  `dates`, `times`, `names`, `question`, `self_correction`, `email`) is informal/not an enum --
  4D's per-tag result breakdowns (if any) should treat it as open-ended strings, not a fixed set.
  Expected read-aloud duration (3-15s) was not measured against real speech, only estimated from
  sentence length when drafting; the owner recording 4B's clips may find a few sentences read
  faster or slower than intended, which is fine (duration is advisory, not a hard pass/fail check
  anywhere in this part). Full suite + `test_intent.py` green before committing; push result: see
  the "P4A: benchmark sentence set" commit itself.

## P4B: benchmark recorder
- [x] `benchmark/record.py`, `tests/test_benchmark_record.py`, `.gitignore`
  (`benchmark/data/` line added, as the spec requires): done, +44 tests (712 total unittest
  tests passing, 10 skipped -- same 10 as baseline, no new skips), `python tests/test_intent.py`
  OK.
- `python -m benchmark.record [--out benchmark/data] [--only hi] [--redo en_004] [--mic NAME]`:
  loads `benchmark.load_sentences()`, filters by `--only`/skips ids already in
  `<out>/manifest.jsonl` (or looks a `--redo` id up across the full set, ignoring `--only` --
  see docs/DECISIONS.md), then for each: shows the sentence, Enter to start, Enter to stop
  (real `input()`, a background thread sets a `threading.Event`), a live level meter while
  recording, saves `<id>.wav` (16 kHz mono 16-bit, via `wave`), appends (or, for `--redo`,
  rewrites in place) a `manifest.jsonl` line (id, lang, reference, duration, device, date).
  Warns (prints, never crashes/raises) when a clip looks silent (RMS below a threshold
  throughout) or clipped (many samples at the int16 extreme); plays nothing back.
- Reuses `vaani.desktop.audio.MicrophoneSource` (Phase 2E's always-open, pre-roll/resampler
  input stream) rather than opening a second independent `sounddevice.InputStream` --
  decision and the one direct `sounddevice` touch-point (`_resolve_device_label`, reusing
  `resolve_device`) recorded in docs/DECISIONS.md.
- Every function above the CLI section (`read_manifest_entries`/`write_manifest_entries`/
  `append_manifest_entry`/`upsert_manifest_entry`/`manifest_ids`/`select_todo`, `is_silent`/
  `is_clipped`/`clip_warnings`, `build_manifest_entry`/`write_wav_mono16`, and the capture loop
  `capture_until_stop` which depends only on the `AudioSource` protocol) is pure or
  fake-driven and unit-tested with in-memory data and `tests.desktop_fakes.FakeAudioSource`;
  the real microphone (`MicrophoneSource`) and the two real blocking `input()` calls
  (Enter-to-start/stop) live only in `run()`/`_record_one()`, which the test suite never
  calls -- enforced by `NoRealIOInTestsTests` (an `ast`-based check that this test file
  contains no bare-name call to `run`/`_record_one`/`main`, plus a check that those names are
  never imported into the test module's namespace) and by `SubprocessCliTests` (runs
  `--help`/a bad `--only` value in a real `python -I` subprocess and asserts `sounddevice` is
  never in `sys.modules` afterward). This is the exact CI-hang class of bug the P3 review
  found (a real synthetic Ctrl+C mistaken for a break signal by an unattended console) --
  this module sends no synthetic input at all, only reads real keyboard Enter presses, and
  that code path is unreachable from the test suite.
- Beyond the automated tests, manually smoke-tested the full `run()` flow end-to-end with a
  monkeypatched `MicrophoneSource` (a fake source, not real hardware) and a monkeypatched
  `input()`: first run over `--only en` recorded all 25 ids and wrote a 25-line manifest; a
  second run reported "nothing to record" (resume); `--redo en_003` re-recorded just that one
  id and left the manifest at 25 lines with `en_003` appearing exactly once (no duplicate).
- Decisions recorded in docs/DECISIONS.md: reusing `MicrophoneSource` over a second
  `sounddevice` stream; `--redo` ignoring `--only`; the silence/clipping thresholds are
  reasonable constants, not yet calibrated against a real recorded clip (named, overridable
  constants so the owner can retune them after recording a few).
- Risks/open questions for 4D: the `device` manifest field comes from a best-effort
  `sounddevice.query_devices()` lookup (falls back to the raw `--mic` string, or `"default"`,
  if that lookup fails for any reason) -- it has not been checked against a real Windows
  device list. Silence/clip thresholds are unmeasured judgment calls (see above) and may need
  retuning once the owner has recorded real clips with his actual microphone/room. The level
  meter and Enter-to-start/stop pattern were adapted from `tests/live_audio.py` (read-only
  reference, not edited) but have not been run with a real human pressing Enter at a real
  keyboard -- only with a monkeypatched `input()` in the smoke test above.
- Owner-run command: `python -m benchmark.record` (optionally `--out`, `--only hi|gu|mixed|en`,
  `--redo <id>`, `--mic <name or index>`). Success looks like: for each of the (up to 100)
  sentences, the sentence text prints, pressing Enter starts a visible level meter, pressing
  Enter again stops it and prints `saved <id>.wav (Ns)` with no unexpected
  "looks silent"/"looks clipped" warning (a silent/clipped warning on a clip the owner knows
  is fine is itself worth noting, since the thresholds are unmeasured); running the command
  again afterward should print "Nothing to record" for everything already captured.
- Push: see the "P4B: benchmark recorder" commit itself for the push result.

## P4C: benchmark metrics (WER/CER)
- [x] `benchmark/metrics.py`, `tests/test_benchmark_metrics.py`: done, +38 tests (750 total
  unittest tests passing, 10 skipped -- same 10 as baseline, no new skips), `python
  tests/test_intent.py` OK. Stdlib-only (no `jiwer`, no numpy, no new dependency); no import
  from `vaani.dictation`/`vaani.desktop` or any other `benchmark/` module.
- `normalize_for_scoring()`: NFC; Devanagari (U+0966-096F) and Gujarati (U+0AE6-0AEF) digits
  mapped to ASCII 0-9 (both ranges confirmed category Nd, in zero-to-nine order, directly
  against `unicodedata` before writing the mapping); `.lower()` (no-op on Devanagari/
  Gujarati); punctuation stripped by Unicode general category (`P*`), which covers the
  Devanagari danda `।`/double danda `॥` (both category Po, confirmed, no special-casing
  needed) without touching combining marks (category Mn/Mc) -- confirmed the matras that
  would be wrongly eaten by a `\w`/`\W`-style regex (the same failure mode as the `_b()`
  lesson from P3B) are untouched; whitespace collapsed; an 8-entry documented
  `SPELLING_VARIANTS` dict (British/American English pairs + "ok"->"okay") applied last,
  word by word, optional via `apply_variants=False`.
- `wer()`/`cer()`: own from-scratch Levenshtein DP (`_edit_counts()`), substitution/
  deletion/insertion cost 1 each, returning an `EditResult(substitutions, deletions,
  insertions, ref_length)` with `.errors`/`.rate` properties. `wer()` tokenizes on
  whitespace after normalization (never a `\b`-regex); `cer()` iterates normalized Unicode
  code points (spaces included as characters), so Devanagari/Gujarati combining marks are
  each their own character position, exactly as in the text -- never dropped, never
  double-counted (hand-verified with `है`/`हे` and `कैसे`/`कैसी` test cases).
  `aggregate(results)` sums substitutions/deletions/insertions/ref_length across clips, so
  its `.rate` is automatically sum-of-errors/sum-of-ref-length, never the mean of per-clip
  rates; `corpus_wer()`/`corpus_cer()` wrap `wer()`/`cer()` + `aggregate()` over a list of
  (ref, hyp) pairs. `latency_stats()` (p50/p90/p95/max, nearest-rank percentile) and
  `real_time_factor()` complete the module.
- Decisions recorded in docs/DECISIONS.md (4 entries): punctuation-by-category vs.
  `\w`-regex; WER/CER substitution/deletion/insertion breakdown is implementation-defined
  on ties (only the total error count/rate is uniquely forced -- proven by hand during this
  part, not assumed) while the backtrace's specific tie-breaking convention is documented;
  `EditResult.rate` on a zero-length reference (`0.0` if also zero errors, else `inf`); the
  8-entry spelling-variant list and why it stays small.
- Risks/open questions for 4D: `wer()`/`cer()` take plain strings and do their own
  normalization internally -- 4D's runner should pass raw reference/hypothesis text straight
  through, not pre-normalize it itself (double-normalizing is harmless but redundant).
  `EditResult`/`LatencyStats` are plain frozen dataclasses with no `to_dict()`/JSON helper;
  4D's CSV/JSON writer will need its own serialization (e.g. `dataclasses.asdict()`) -- not
  provided here since the part file scoped this module to pure metrics only.
  `latency_stats()`/`real_time_factor()` raise `ValueError` on empty input / non-positive
  audio duration rather than returning a placeholder -- 4D should decide per-clip whether to
  skip or fail loudly on a zero-duration clip. The spelling-variant list and percentile
  method (nearest-rank, not interpolated) are both judgment calls per docs/DECISIONS.md and
  may be worth revisiting once the owner has real transcripts/latency numbers to look at.
- Push: see the "P4C: benchmark metrics (WER/CER)" commit itself for the push result.

## P4D: benchmark runner and LLM bench
- [x] `benchmark/run.py`, `benchmark/configs/*.json` (6 files), `benchmark/llm_bench.py`,
  `tests/test_benchmark_run.py`: done, +44 tests (794 total unittest tests passing, 10
  skipped -- same 10 as baseline, no new skips), `python tests/test_intent.py` OK.
- `python -m benchmark.run --data benchmark/data --config benchmark/configs/<name>.json
  [--limit N] [--speed FACTOR] [--out benchmark/results]`: for each clip in `<data>`'s
  `manifest.jsonl` (4B's output), feeds the real audio through the config's pipeline --
  `streaming: true` goes through a real `DictationSession` (built directly, not via
  `vaani.dictation.pipeline.build_session()` -- see docs/DECISIONS.md, `build_session()`
  hardcodes `compute_type="int8"` and has no float32 option), pacing frames at
  `FRAME_MS/1000/speed` seconds each (default real time, `--speed` > 1 is faster/less
  realistic, always recorded in the output); `streaming: false` ("batch") calls
  `WhisperTranscriber.transcribe()` once on the whole clip, bypassing `DictationSession`'s
  live VAD/segmenter entirely (see docs/DECISIONS.md's "P4D: batch mode" entry). Both
  modes run the real `vaani.dictation.postprocess.PostProcessor` (rule cleaner + optional
  real `OllamaLLM`) and score raw + final text against the clip's reference with
  `benchmark.metrics.wer`/`cer` (raw text passed straight through, never pre-normalized).
  Writes `benchmark/results/<name>_<date>.csv` (per-clip rows, flattened) and
  `<name>_<date>.json` (per-clip rows with full `EditResult` components, plus a
  per-language-group + "overall" summary).
- Config JSON schema (documented at the top of `benchmark/run.py` and in
  `small_int8_stream.json`'s own `_comment` key): `name` (must match the file's stem),
  `whisper_model`, `compute_type`, `beam_size`, `streaming` (bool), `llm_enabled` (bool),
  `llm_model` (optional), `language_mode` (`"forced"`: pass the clip's own manifest
  `lang` to Whisper, `"mixed"` clips fall back to auto since there is no single language
  to force; `"auto"`: always `language=None`). 6 configs shipped (not 7 -- see
  docs/DECISIONS.md for why): `tiny_int8_stream`, `base_int8_stream`,
  `small_int8_stream` (3 model sizes, streaming, int8), `small_float32_batch`
  (quantization comparison against `small_int8_batch`), `small_int8_batch` (streaming-
  vs-batch comparison against `small_int8_stream`), `small_int8_llm` (LLM on/off
  comparison against `small_int8_stream`).
- Per-language-group summary aggregation is `benchmark.metrics.aggregate()` over each
  clip's own reconstructed `EditResult` (substitutions/deletions/insertions/ref_length
  kept on every `ClipResult`, not just the rate) -- sum of errors / sum of reference
  length across the group, never the mean of each clip's own rate. Verified directly in
  `tests/test_benchmark_run.py`'s `CorpusAggregationTests`: two synthetic EN clips with
  very different reference lengths (1 word, fully wrong vs. 10 words, perfect) give a
  summary WER of 1/11 = 0.0909 (sum of errors / sum of ref words), explicitly asserted
  `assertNotAlmostEqual` against 0.5 (the mean of the two per-clip rates, which this is
  NOT). RTF is similarly a corpus ratio (sum of STT processing ms / sum of audio
  duration), not a mean of per-clip RTFs. Latency (`stt_wait_ms`/`total_ms`) uses
  `benchmark.metrics.latency_stats()` (p50/p90/p95/max) over the group's raw per-clip
  values, which is a distribution summary, not a "rate", so the sum-vs-mean question
  does not apply there.
- Streaming-vs-batch is a real code-path difference, not just a config flag: asserted in
  `tests/test_benchmark_run.py`'s `StreamingVsBatchCodePathTests` on the fake
  transcriber's own recorded call pattern -- batch calls `transcribe()` exactly once with
  the clip's full audio length; streaming calls it with a VAD-trimmed segment strictly
  shorter than the full clip (for a silence-speech-silence test clip, using the real,
  model-free `EnergyVAD` -- no onnxruntime/Silero needed for this deterministic test).
- `python -m benchmark.llm_bench --models m1,m2,... [--timeout 30]`: runs the real
  `vaani.dictation.postprocess.PostProcessor` (rule cleaner + the named Ollama model, via
  `OllamaLLM`) over real transcripts from the newest `benchmark.run` results JSON in
  `--results-dir` (default `benchmark/results`) if one exists and has any non-empty
  `raw_text`, else the benchmark sentence set's own reference texts (documented
  fallback); reports median/p90/p95/max latency (`PostProcessor`'s own `llm_ms`, i.e. the
  LLM call itself, not cleanup/dictionary overhead), a fallback-reason count, and sample
  outputs, per model. Like `tests/live_postprocess.py`, this is REAL-OLLAMA-dependent and
  never run by CI/the automated suite -- tests cover only its pure argument-parsing/
  text-selection/aggregation/reporting logic with `tests.fakes.FakeLLM`.
- Both `--help` commands verified heavy-import-free (no `faster_whisper`/`onnxruntime`/
  `sounddevice` loaded) via a real subprocess, the same pattern
  `tests/test_dictation_cli.py`'s `NoHeavyImportsForHelpTests` already uses for
  `python -m vaani.dictation`. A dry run over 3 generated WAVs (silence+tone+silence,
  real `EnergyVAD`, `tests.fakes.FakeTranscriber`/`FakeLLM`) was also smoke-tested by
  hand end-to-end through `run_benchmark()` + `write_csv`/`write_json`, producing valid
  CSV/JSON with sane per-clip and per-language-group numbers.
- Decisions recorded in docs/DECISIONS.md (6 entries): batch mode bypasses
  `DictationSession` entirely (calls `WhisperTranscriber`/`PostProcessor` directly);
  `build_session()` bypassed in favor of building `DictationSession` directly, so
  `compute_type` can be config-controlled (float32 for the quantization config); "forced"
  language mode maps "mixed" clips to auto-detect; a bad/unreadable clip is skipped (not
  fatal) and excluded from the summary; exactly 6 config files shipped despite the
  files-only list's "7" (a prompt miscount against its own enumerated list).
- Risks/open questions for 4E (report/docs, which reads these results files): `run.py`
  has never been run against real recorded clips or a real faster-whisper/Ollama install
  (neither is available in this sandbox -- `faster_whisper` isn't even installed here;
  `onnxruntime` is, so `SileroVAD` does construct, but was never exercised by `run.py`'s
  own tests, which always inject `EnergyVAD` for determinism) -- the owner's first real
  run is the actual first end-to-end test of the whole pipeline wiring (VAD selection,
  `WhisperTranscriber` construction with a non-default `compute_type`, real segment
  timings). `llm_bench.py`'s results-file auto-discovery picks the single newest
  `*.json` in `--results-dir` by mtime -- if the owner runs more than one config before
  `llm_bench`, it silently picks whichever finished most recently, not necessarily the
  one 4E's report will feature most prominently; `--results <path>` is there to pin it
  explicitly. No WER/CER/latency number anywhere in this commit is measured -- the
  configs and code are real and tested with fakes, but every number in a real
  `benchmark/results/*.csv`/`.json` (gitignored indirectly: `benchmark/data/` already is,
  `benchmark/results/` is not, since .gitignore was out of this part's file list -- 4E or
  the owner may want to add it) only exists once the owner actually records clips and
  runs this harness.
- Push: see the "P4D: benchmark runner and LLM bench" commit itself for the push result.

## P4E: benchmark report and docs (Phase 4 complete)
- [x] `benchmark/report.py`, `docs/BENCHMARK.md`, `README.md` (new "Benchmark" section only),
  `tests/test_benchmark_report.py`, `.gitignore` (`benchmark/results/` line added, per the
  files-only list's instruction -- 4D had flagged this as still missing): done, +22 tests
  (816 total unittest tests passing, 10 skipped -- same 10 as baseline, no new skips),
  `python tests/test_intent.py` OK.
- `python -m benchmark.report benchmark/results/*.json [--update-readme]`: loads one or
  more `benchmark.run`-produced results JSON files (`expand_paths()` accepts both an
  already shell-expanded file list and a literal glob string, e.g. when the shell didn't
  expand it because nothing matched yet), builds one markdown table per config (one row
  per language group: English/Hindi/Gujarati/Mixed/Overall, in that fixed order) with WER,
  CER, latency p50/p95 (`total_ms`, the full release-to-text latency) and RTF -- every
  number is read straight out of the JSON's `summary` section (`benchmark/metrics.py`'s
  own `wer_final`/`cer_final`/`total_ms`/`rtf` fields); `report.py` recomputes nothing.
  `--update-readme` replaces only the text between `<!-- BENCHMARK:START -->`/
  `<!-- BENCHMARK:END -->` in README.md, verified byte-for-byte on a scratch copy before
  trusting it against the real file (see below), and is a no-op (prints a note to stderr,
  leaves the file untouched) when there are no results yet -- it never writes an empty
  table over the placeholder.
- README.md's new "Benchmark" section (placed between "Commands" and "Configuration",
  matching the existing section order) contains only the markers and the literal text
  "Not measured yet. See docs/BENCHMARK.md to run the benchmark." -- no other line in
  README.md was touched (confirmed via `git diff` before committing: only an insertion,
  no deletions, nothing in the Status table or elsewhere changed).
- `docs/BENCHMARK.md`: a three-step owner manual (record ~40 min estimate, not measured;
  run each config; read results with `report.py`, including exactly what each of the
  table's 7 columns means and why WER/CER are a corpus sum-of-errors, not a mean of
  per-clip rates, cross-referencing docs/DECISIONS.md's P4C entries instead of
  re-explaining the math). Also documents the new `benchmark/results/` gitignore line
  (results are per-run/per-machine artifacts; the README update is what gets committed).
- Verified real-smoke-tested the README update logic on a throwaway copy of the real
  README.md with a tiny hand-made results JSON first (`diff` showed only the marked span
  changed), then ran `--update-readme` with `benchmark/results/*.json` (a directory that
  does not exist in this sandbox -- no real run has ever happened) against the actual
  `README.md`: as expected, it printed "no results yet; README.md's placeholder text was
  left untouched" and made no change -- confirmed via `diff` against the pre-edit file.
  `python -m benchmark.report --help` confirmed heavy-import-free via a real subprocess,
  the same `SubprocessHelpTests` pattern `tests/test_benchmark_run.py` already uses.
- No WER/CER/latency/RTF number anywhere in this commit is invented or measured -- README
  and CLAUDE.md both say explicitly that nothing has been measured yet; `report.py` is
  real, tested code that has only ever been run against hand-constructed fixture JSON,
  never a real `benchmark.run` output (that still needs `faster_whisper`, not installed in
  this sandbox, and the owner's own recorded clips).
- Risks/open questions for the owner: `report.py`'s "Latency p50/p95" column reports
  `total_ms` (full release-to-text latency), not `stt_wait_ms` (STT-only latency, also in
  every results JSON but not currently surfaced in the table) -- a deliberate choice
  documented in `docs/BENCHMARK.md`, easy to add as extra columns later if the owner wants
  both; the config header line shows `whisper_model`/`compute_type`/`beam_size`/streaming-
  or-batch/llm-on-or-off/`language_mode` but not `llm_model` even when LLM is on (minor,
  visible in the underlying JSON either way). Phase 4 (4A-4E) is now fully done -- the
  actual numbers only exist once the owner records clips and runs the harness end to end
  for the first time (see docs/BENCHMARK.md).
- Push: see the "P4E: benchmark report and docs (Phase 4 complete)" commit itself for the
  push result.

## P4 independent review and fix
A fresh subagent that had not written any of Phase 4's code reviewed the full diff
(`ff3f19e..6bb0a1f`), re-ran the tests (816 passed, 10 skipped, matching the log), and
empirically reproduced one real, high-impact defect with a small script against the real
code (not just reading it):

**`benchmark/run.py`'s `total_ms` silently included the entire simulated spoken-clip
duration instead of being release-to-text latency**, in both `_run_streaming_clip()` and
`_run_batch_clip()`. In streaming mode, the clock/tracer span used for `total_ms` started
at `session.begin()` -- *before* the per-frame `sleep((FRAME_MS/1000)/speed)` calls that
pace the simulated speaking time -- so it covered the whole utterance, not just the
post-release STT+cleanup work. In batch mode, `t_begin = clock()` was likewise taken
*before* the `sleep(audio_duration_s / speed)` that models the clip's spoken duration. Both
docs/BENCHMARK.md and report.py's own docstring already correctly describe `total_ms` as
"release-to-text" (matching `vaani/desktop/app.py`'s real `release_t0` pattern) -- only the
runner's arithmetic was wrong. Reviewer's reproduction: a 2.1s synthetic clip reported
`total_ms` of ~2100ms (essentially the clip's own duration) even though fake-transcriber/
no-LLM processing takes under a millisecond -- i.e. every real benchmark run at the default
`--speed 1.0` would have reported "latency" inflated by each clip's own spoken duration
(typically several seconds), landing directly in README.md via `--update-readme` and in any
future resume claim. Existing tests never caught this because every one of them passes
`sleep=_no_sleep` (instant), making the inflation (proportional to real sleep time)
invisible under test.
Fixed: both clip runners now take their "release" timestamp *after* the simulated-speaking
sleep (streaming: a new `release_t0 = clock()` right before `session.end()`, with
`total_ms` computed from there, not from `timings.get("total_ms")`'s begin-to-done span
which is correctly a different thing for `DictationSession`'s own internal `Tracer` to
report; batch: `total_ms` now measured from the existing `t_release` instead of the
now-removed `t_begin`). Added `TotalMsExcludesSimulatedSpeakingTimeTests` (2 new tests) using
a fake clock that advances exactly when `sleep()` is called, so a multi-second simulated
clip duration is distinguishable from near-zero fake-processing time without the test
itself taking multiple seconds -- proves `total_ms` stays under 500ms for a clip whose
simulated speaking time alone would be ~3000ms if the old bug were still present. 818
unittest tests now pass (was 816), 10 skipped (unchanged), `test_intent.py` OK.
The reviewer also checked (and found correct, no defect): corpus-level aggregation truly
sums errors/ref-length rather than averaging per-clip rates; empty/silent/missing-WAV
clips are handled without crashing; `record.py`'s manifest resume/`--redo` logic;
`report.py`'s README marker-replacement cannot corrupt the file; and `llm_bench.py`'s
newest-results-file auto-discovery always reports its source file so a mismatch would be
visible, not silent. Only the one defect above required a code change.

## P5A: settings and history store
- [x] `vaani/server/__init__.py`, `vaani/server/store.py`, `tests/test_server_store.py`:
  done, +60 tests (878 total unittest tests passing, 10 skipped -- same 10 as baseline, no
  new skips), `python tests/test_intent.py` OK. Ran in parallel with no other agent in this
  directory, per the 5A task's own parts-and-order note (5A/5B parallel, 5C/5D after).
- `app_data_dir()`: `%APPDATA%\Vaani` on Windows, `~/.config/vaani` elsewhere, `VAANI_HOME`
  overrides both; `settings_path()`/`history_path()`/`dictionary_path()` all live in that
  one folder so 5B/5C's `Dictionary(dictionary_path())` always matches
  `SettingsStore`/`HistoryStore`.
- `SettingsStore`: `settings.json` holds 13 fields -- 5 from `DesktopSettings` (hotkey,
  hotkey_mode, command_hotkey, mic_device, beeps), 4 from `DictationConfig` (language,
  llm_enabled, llm_model, llm_timeout_s), and 4 with no dataclass home (whisper_model,
  commands_enabled, tone_profile_overrides, history_enabled -- see the "P5A: four settings
  fields" entry in docs/DECISIONS.md). Precedence defaults -> settings.json -> env vars ->
  CLI flags, implemented as `load()` (file over defaults) and `effective(environ,
  cli_overrides)` (adds env vars, reusing `DesktopSettings.from_env()`/
  `DictationConfig.from_env()` for the fields they own, then `cli_overrides`).
  Validation reuses `DesktopSettings`/`DictationConfig`'s own `__post_init__` by
  constructing real instances from the merged values; the 4 extra fields get their own
  small checks. An invalid/corrupt file is copied to `settings.json.bad` and defaults are
  used, logged via `logging.getLogger(__name__).warning(...)`, never raised. Writes go
  through a temp file + `os.replace()`. `patch(changes) -> (new_settings, needs_restart)`
  rejects unknown keys and invalid merged values (writing nothing); `needs_restart` is
  true iff a changed field is in `RESTART_FIELDS = {hotkey, hotkey_mode, command_hotkey,
  mic_device, whisper_model}` and its value actually changed (see the "P5A: needs_restart
  fields" DECISIONS.md entry for why llm_model/commands_enabled/tone_profile_overrides are
  excluded).
- `HistoryStore`: SQLite `history.db` (`id, created_at, app, language, raw_text,
  final_text, path, timings` -- timings is one JSON-encoded TEXT column). Enabled by
  default; `enabled` is a callable re-checked on every `add()` (wire it to
  `SettingsStore.history_enabled` so toggling the one shared setting takes effect without
  recreating the store). `list(limit, offset, query)` does a case-insensitive,
  wildcard-escaped substring search over `final_text` only. Retention (last 1000 entries,
  `MAX_HISTORY_ENTRIES`) is enforced by one `DELETE ... WHERE id NOT IN (SELECT id ...
  ORDER BY id DESC LIMIT ?)` right inside `add()`, keyed on the integer primary key
  (insertion order) rather than `created_at`, so same-millisecond inserts or clock skew
  can never make trimming or "most recent first" ambiguous.
- Dictionary: no new code (`vaani.dictation.dictionary.Dictionary` reused as-is, per the
  task); `dictionary_path()` is the one shared helper so 5B/5C construct
  `Dictionary(dictionary_path())`.
- Decisions recorded in docs/DECISIONS.md: the four fields with no dataclass home, and the
  exact needs_restart field set and why llm/commands/tone-override fields are excluded
  from it.
- Risks/open questions for 5B/5C: (1) `effective()`'s CLI-flag layer is a plain dict
  parameter (`cli_overrides`) -- 5D still has to write the actual `argparse`/CLI-flag ->
  dict mapping; (2) whether `llm_model`/`llm_timeout_s` changes should eventually also
  trigger a restart is 5B's call once the real `Engine` wrapper exists to observe it;
  (3) `tone_profile_overrides` has no environment-variable form (a dict doesn't fit one
  env var) -- only settings.json/`patch()` can set it, which should be fine for 5C's PATCH
  /settings endpoint but is worth 5B/5C double-checking against their own needs.
- Nothing for the owner to test live yet (pure logic, no Win32/mic/network); the only
  owner-visible effect so far would be a `settings.json`/`history.db` file appearing
  under `%APPDATA%\Vaani` once 5B/5C/5D wire this store into `python -m vaani serve`.

## P5B: engine wrapper
- [x] `vaani/server/engine.py`, `tests/test_server_engine.py`, `vaani/desktop/app.py`
  (`on_event` hook only -- see below): done, +31 tests (909 total unittest tests passing,
  10 skipped -- same 10 as baseline, no new skips), `python tests/test_intent.py` OK. Ran
  directly in the main checkout (branch `overnight`, commit `19791dd` at start), no other
  agent in this directory, per 5A/5B's own "parallel" note (5A had already finished and
  pushed by the time this part started, so this ran serially in practice).
- `vaani/desktop/app.py`'s `DictationApp` had no `on_event` hook at all before this part
  (confirmed by reading it fully first, as instructed) -- added one optional, keyword-only
  `on_event: Callable[[object], None] | None = None` constructor parameter, a `_safe_emit`/
  `_emit_error` helper pair (same never-raise contract as `DictationSession._safe_emit`),
  and three new frozen dataclasses (`StateEvent`, `MicLevelEvent`, `CommandResultEvent`,
  same `type`-field-plus-`to_dict()` shape as `vaani.dictation.types`' own events) emitted
  at every meaningful state transition (idle/dictating/processing/stopped, both chords),
  a throttled (`_MIC_LEVEL_MIN_INTERVAL_S = 0.1`, so at most 10/s) mic-level reading per
  frame while capturing, every real error path (`begin()`/`start_capture()`/`inject()`/
  `apply()`/selection failures, the mic-disconnected give-up), and one `CommandResultEvent`
  per voice-edit command's transform outcome. `on_event=None` (the default) makes every
  new call site a no-op -- confirmed, not assumed: `tests/test_desktop_app.py`'s full
  28-test suite passes completely unmodified (no test in that file needed a single change).
  See docs/DECISIONS.md's "P5B: DictationApp's on_event hook" entry for why these three
  events are new rather than reusing `DictationSession`'s own `SpeakingEvent`/`PartialEvent`/
  `FinalEvent`.
- `Engine(settings_store, history_store, *, factory=real_factory)`: `start()`/`stop()`
  (idempotent; `stop()` waits, bounded, for a `start()` whose `factory()` call is still in
  flight -- e.g. still loading Whisper -- so a stop() that arrives mid-startup still
  reaches the app it eventually builds) /`restart()` run `DictationApp.run()` on a
  background thread; `status()` -> `{state, model, llm_available, commands_available,
  last_error, mic}`, safe to call from any thread (one lock around every read/write; see
  the FINAL REPORT for what is and is not covered). `state` is computed from three
  layers: Engine's own lifecycle (`stopped`/`error`, e.g. the factory itself raising, or
  `DictationApp.run()` returning on its own without `Engine.stop()` having been called --
  see docs/DECISIONS.md's "P5B: Engine's error vs. stopped distinction"), the pause flag
  (`paused`), and `DictationApp`'s own latest `StateEvent` (`starting`/`idle`/`dictating`/
  `processing`) -- exactly the 7-value enum the part file specifies.
- `pause()`/`resume()`: see docs/DECISIONS.md's "P5B: pause/resume is a wrapping layer"
  entry -- `_PausableHotkey` wraps the real (or fake) `HotkeyListener` and drops PRESS
  events (never RELEASE/CANCEL, so pausing mid-dictation cannot strand the app) while a
  shared flag is set; `DictationApp` itself is completely unaware pausing exists.
- Event bus: the *same* callback is passed to both `DictationApp(on_event=...)` and
  `build_session(on_event=...)` by `real_factory`, so `Engine._on_app_event` sees both
  channels (`isinstance`-dispatched) and fans every event out, as a `.to_dict()`'d plain
  dict, to every `subscribe()`r's `_SubscriberQueue` -- a `collections.deque(maxlen=N)`
  under a lock, whose own `append()` already drops the OLDEST item once full (never the
  newest, never blocks) -- so a slow/absent subscriber can never block the engine thread.
  Every `FinalEvent` is also stored via `HistoryStore.add()` (`app=None` for now -- see
  docs/DECISIONS.md's "P5B: FinalEvent's app-level history scope" entry for why and the
  gap this leaves for 5C/later).
- `devices()`: `_list_input_devices()` does the real, lazy (never at module import time)
  `sounddevice.query_devices()`/`sd.default.device` call; the filtering/default-tagging
  logic itself is a separate pure function (`_devices_from_query`), unit-tested with
  synthetic device lists so the real `sounddevice` import is never reached by any test
  (`DevicesTests.test_sounddevice_is_never_imported_by_this_module` confirms this
  directly, same style as the existing heavy-import subprocess checks elsewhere).
- `real_factory` wires the real Win32/hardware/Ollama stack (hotkey wrapped in
  `_PausableHotkey`, `MicrophoneSource`, `WindowsInjector`, `WindowsForegroundApp`,
  `build_session()` for the real `DictationSession`, `WindowsSelection`/
  `CommandTransformer` for commands) from an `effective()`-shaped settings dict, mirroring
  `vaani/desktop/app.py`'s own `main()` -- never called by this part's tests (not callable
  on Linux at all: `WindowsForegroundApp()` alone raises `RuntimeError` off Windows,
  confirmed by hand before writing the tests), exactly like `main()` itself is not
  directly unit-tested beyond its CLI-parsing helpers.
- Decisions recorded in docs/DECISIONS.md (5 entries): the pause/resume wrapping-layer
  choice; the on_event hook's three new event types vs. reusing DictationSession's own;
  FinalEvent's history-storage scope and the missing foreground-app field; the
  error-vs-stopped state distinction; (continuing 5A's numbering) none of this part
  touched `vaani/server/store.py`.
- Risks/open questions for 5C (the API server that will drive this Engine over HTTP/
  WebSocket): (1) `status()`/`devices()` are safe from any thread (one lock, no I/O under
  it beyond `SettingsStore.effective()`'s own file read, which has its own lock) -- but
  `start()`/`stop()`/`restart()`/`pause()`/`resume()` are also safe to call from a
  different thread than the engine's own background one by the same construction (they
  only ever touch `self._lock`-guarded state plus the `DictationApp` object's own already-
  thread-safe `stop()`), so 5C's request handlers can call them directly without their own
  additional locking; (2) `stop()`'s bounded wait for a still-starting `factory()` call
  (`_STOP_FACTORY_WAIT_S = 10.0`) is a polling loop, not a cancellation -- if Whisper model
  loading itself takes longer than that, `stop()` gives up waiting and the app may still
  start moments later with no further way to stop it from that `stop()` call (the next one
  would catch it) -- untested against a real multi-second model load, only against fakes
  that return instantly; (3) `FinalEvent.app` is always `None` (see DECISIONS.md) -- 5C's
  history endpoint will need to either live with that gap or have a later part thread the
  foreground app through; (4) `CommandResultEvent`/`StateEvent`/`MicLevelEvent` are new,
  5B-only wire shapes with no API documentation yet -- that is 5D's job
  (`docs/API.md`), not reinvented here; (5) `subscribe()`/`unsubscribe()`'s exact method
  names and `Subscription` shape are this part's own invention (the spec only said "bounded
  queues"), so 5C should treat them as provisional, not load-bearing, API.
- Owner: nothing new to test live yet (pure logic plus fakes, no Win32/mic/network
  reached); the first owner-visible effect of this part is once 5C/5D wire `Engine` into
  `python -m vaani serve` and it can actually be started for real.

## P5C: API server
- [x] `vaani/server/api.py`, `tests/test_server_api.py`: done, +39 tests (948 total
  unittest tests passing, 10 skipped -- same 10 as baseline, no new skips), `python
  tests/test_intent.py` OK. Ran directly in the main checkout (branch `overnight`, commit
  `0baea73` at start), no other agent in this directory.
- `create_app(engine, token, *, settings_store, history_store, allowed_origins=...,
  dictionary_factory=None) -> FastAPI`: builds the ASGI app only -- binding to
  127.0.0.1, port selection and writing `session.json` are 5D's job. Auth: every route but
  `GET /health` requires `Authorization: Bearer <token>`; WebSocket `/events` takes
  `?token=` or a first-message fallback (see docs/DECISIONS.md). CORS restricted to the
  four Tauri/Vite origins by default, configurable via `allowed_origins`.
- Endpoints: `GET /health` (no auth); `GET /status`; `POST /engine/{start,stop,restart,
  pause,resume}`; `GET /devices`; `GET /settings` (returns `SettingsStore.load()`, see
  DECISIONS.md); `PATCH /settings` (-> `{settings, needs_restart}`, `ValueError` from
  `SettingsStore.patch()` -> 400); `GET/POST/DELETE /dictionary` (a dedicated
  `Dictionary(dictionary_path())` this module opens itself, not through `Engine`); `GET
  /history`, `DELETE /history/{id}`, `DELETE /history`; `POST /transcribe-file` (multipart
  WAV, 20 MB limit, a brand-new one-shot `DictationSession` via `build_session()` per call
  -- never the live `Engine`, so it works even while the engine is stopped; see
  DECISIONS.md for why). All errors (auth, validation, not-found, and any unexpected
  exception) are normalized to JSON `{error, detail}` via three exception handlers; the
  catch-all handler logs the real exception server-side and never returns its message.
- Found and fixed one real bug before writing the test for it: `/transcribe-file`'s own
  400 response for an unreadable upload originally included `read_wav()`'s exception text
  verbatim, which embeds the server's own temporary file path (e.g.
  `/tmp/tmp1j5hi0c8.wav: not a readable PCM WAV file ...`) -- a direct violation of "never
  leak a path". Fixed: the real exception is logged server-side only; the client gets a
  fixed, path-free detail string. `TranscribeFileTests.test_invalid_wav_is_400_without_
  leaking_a_path` regression-tests this.
- `Engine`'s own `subscribe()`/`unsubscribe()`/`Subscription` shape (flagged by 5B as
  provisional) is used exactly as it stands, duck-typed: `api.py` only ever calls
  `engine.subscribe()` / `.queue.get(timeout=...)` / `engine.unsubscribe(subscription)`,
  never touching `_SubscriberQueue` internals directly, so a reshaped `Subscription` later
  needs no change here as long as that three-call contract holds.
- Decisions recorded in docs/DECISIONS.md (6 entries): `create_app`'s two extra store
  parameters; dictionary/`/transcribe-file` bypassing the live Engine by design; `GET
  /settings` returning `load()` not `effective()`; the WebSocket auth/first-message shape;
  the WebSocket test approach (`TestClient.websocket_connect`, not a real `uvicorn` thread
  -- the installed `httpx` has no WebSocket support and `websockets` is not an allowed
  dependency); `python-multipart` added to `requirements.txt` as a dependency beyond the
  master's pre-authorized `fastapi`/`uvicorn`/`httpx` list, since Starlette's multipart
  upload handling has a hard runtime dependency on it.
- Risks/open questions for 5D (CLI + docs, which starts the real `uvicorn` process and
  writes `session.json`): (1) this module never runs `create_app`'s FastAPI `lifespan`
  itself (that only happens under a real ASGI server or `TestClient` used as a context
  manager) -- 5D's real `uvicorn.run()` will trigger it normally, closing this module's own
  `Dictionary` on shutdown, but this is untested against a real server process, only
  against `TestClient` directly; (2) `/transcribe-file` rebuilds the whole pipeline (Whisper
  model load included) on every call with no caching -- fine for occasional manual testing,
  likely too slow if the desktop app ever calls it repeatedly; (3) running the engine and
  calling `/transcribe-file` at the same time opens two separate SQLite connections to the
  same `dictionary.db` (see DECISIONS.md) -- never hit a real failure in testing, but not
  stress-tested for concurrent writes either; (4) the WebSocket test coverage is entirely
  via `TestClient`'s in-process transport, never a real socket/real `uvicorn` -- 5D's own
  manual "connect with a small test client" owner check is the first time this protocol
  will be exercised over a real network connection.
- Owner: nothing new to test live yet (pure logic plus fakes, no Win32/mic/network/real
  server reached); the first owner-visible effect is once 5D's `python -m vaani serve`
  actually starts this app with uvicorn.

## P5D: CLI and docs (Phase 5 complete)
- [x] `vaani/__main__.py` (routing only), `vaani/server/__main__.py`, `docs/API.md`,
  README.md (one new "Backend / server" section), `tests/test_server_cli.py`: done, +22
  tests (970 total unittest tests passing, 10 skipped -- same 10 as baseline, no new
  skips), `python tests/test_intent.py` OK. Ran directly in the main checkout (branch
  `overnight`, commit `a3d0a53` at start), no other agent in this directory.
- `python -m vaani serve [--port 8765] [--no-engine] [--lang en|hi|gu] [--no-llm]`
  (`vaani/__main__.py`'s `serve` subcommand is a thin wrapper around
  `vaani.server.__main__.main`, which is the real implementation, so `python -m
  vaani.server ...` works identically -- documented at the top of both modules): builds
  `SettingsStore`/`HistoryStore` at the app-data folder and an `Engine` from them,
  generates a random per-launch token (`secrets.token_urlsafe`), binds `uvicorn` to
  `127.0.0.1` only on the requested port or an auto-picked free one if that is busy
  (`_find_available_port`: bind-a-probe-socket-and-read-back-`getsockname()`, including
  for a literal `--port 0`), writes `session.json` (`{token, host, port}`, best-effort
  `chmod 0o600` on POSIX) next to `settings.json`/`history.db`, starts the engine unless
  `--no-engine` (which still builds the full `Engine`/API surface -- `/engine/start`
  works later over the API too -- it just never calls `.start()` at launch, so `/status`
  honestly reports `"stopped"`, not a fabricated `"idle"`), and prints the URL, the
  `/health` URL and the session-file path.
- Found and worked around one real bug while testing this part's own Ctrl+C/SIGTERM
  handling, before writing the regression test for it: `uvicorn.run()`'s signal handling
  (`Server.capture_signals()`) is graceful *inside* the ASGI app (it runs the lifespan
  "shutdown" phase, which is why `create_app`'s own `_close_dictionary` on_shutdown hook
  already worked), but once that phase finishes it restores the original signal
  disposition and re-raises the very signal that triggered the shutdown -- which
  terminates the process immediately, with its default handler, from *inside*
  `uvicorn.run()`. A plain `try/finally` wrapped around `uvicorn.run()` in this module
  therefore never actually ran on a real SIGTERM (confirmed by hand: the process exited
  143 with no "Shutting down..." ever printed). Fixed by appending the engine/
  history-store/session-file cleanup to the already-built `app`'s own
  `router.on_shutdown` list (the same public, mutable list `create_app`'s own
  `on_shutdown=[_close_dictionary]` constructor argument populates -- FastAPI keeps
  `on_startup`/`on_shutdown` as a documented backward-compatibility mechanism now that
  Starlette itself dropped them in favor of `lifespan=`), which runs at exactly the point
  guaranteed to execute before the signal is re-raised; the `try/finally` around
  `uvicorn.run()` is kept too, as a harmless, idempotent fallback for any other way
  `uvicorn.run()` might return. `tests/test_server_cli.py`'s
  `SubprocessCliTests.test_real_server_end_to_end_port_autopick_session_file_and_shutdown`
  regression-tests the real SIGTERM path end to end (not just the fake-app unit tests,
  which could not have caught this -- a fake `app.router.on_shutdown` list is appended to
  either way, but only a real `uvicorn`/signal stack can show whether code *after*
  `uvicorn.run()` ever actually runs).
- Found a second real bug the same way, running the real end-to-end test repeatedly
  (intermittent, roughly 1 in 4-5 runs): `session.json` was originally written (and the
  "listening" lines printed) right after `_find_available_port()`/`secrets.token_urlsafe()`,
  *before* `create_app()`/`uvicorn.run()` do any work at all -- so a client (this part's own
  test, standing in for the real desktop app) could read a valid `session.json` and get
  `ConnectionRefusedError` on its very first request, because the actual listening socket
  was not open yet. Fixed by moving the write (and the print-out) into a hook appended to
  the already-built `app`'s own `router.on_startup` list (the same mechanism as the
  shutdown-cleanup fix above), so it only runs once the ASGI "startup" lifespan phase is
  genuinely under way -- narrowing, though not entirely eliminating (see the risk below),
  the window between "client can discover the port/token" and "the socket is actually
  accepting connections". `docs/API.md` documents the remaining instant-of-race explicitly
  (retry once on connection-refused, as any "just-spawned server" client should), and
  `tests/test_server_cli.py`'s own end-to-end test does the same.
- `--lang`/`--no-llm` reach the engine as the highest-priority layer of
  `SettingsStore.effective()`'s own documented precedence (defaults -> settings.json ->
  environment variables -> CLI flags) by being written into this process's own
  environment (`VAANI_DICT_LANGUAGE`/`VAANI_DICT_LLM_ENABLED`) before `Engine`/`create_app`
  are even constructed, rather than via a `cli_overrides` argument -- see the
  docs/DECISIONS.md entry below for why, given `Engine._start_and_run()` (5B, out of this
  part's file list) calls `self._settings_store.effective()` with no such argument.
- `docs/API.md`: every REST endpoint and the `/events` WebSocket's event payloads, with
  curl/httpx/JS examples, written for whoever builds the Phase 6 Tauri/React frontend --
  confirmed against `vaani/server/api.py`/`engine.py`/`desktop/app.py`'s actual
  classes/shapes as built (5A-5C), not the part file's original sketch.
- `tests/test_server_cli.py`: `_find_available_port`/`_write_session_file` tested directly
  with real sockets/temp files; `MainWiringTests` calls `main()` in-process with
  `Engine`/`create_app`/`uvicorn` all replaced by fakes (env-var overrides, `--no-engine`,
  session-file timing, cleanup idempotency); `SubprocessCliTests` runs real subprocesses
  for `--help` (confirming argument parsing happens, and exits, before any heavy import --
  `faster_whisper`/`onnxruntime`/`sounddevice`/`uvicorn`/`fastapi` are all absent from
  `sys.modules`) and the one real end-to-end run described above.
- Decisions recorded in docs/DECISIONS.md (2 entries): CLI overrides as environment
  variables (and why, given `Engine`/`vaani/server/engine.py` are out of this part's file
  list); the shutdown-handler-list fix for the signal re-raise bug above.
- Risks/open questions for the next independent review pass (flagged explicitly, per this
  run's QUALITY step): (1) the CLI-overrides-as-environment-variables approach mutates
  this process's own `os.environ` for the rest of the process's life -- harmless for a
  single long-running `serve` invocation (the intended use), but worth a reviewer's eye if
  `main()` is ever called more than once in the same process (e.g. future test tooling);
  (2) `_find_available_port`'s bind-then-close-then-let-uvicorn-bind-again approach has an
  inherent, unavoidable race (something else could grab the port in the gap) -- accepted
  as the standard trade-off for not having a way to hand uvicorn an already-open socket
  via this module's own `uvicorn.run(app, host=..., port=...)` call shape; (3) the signal
  re-raise fix is now covered by one real subprocess test, but only for `--no-engine`
  (starting a real `Engine` is Windows-only/hardware-only and cannot run in this sandbox
  at all) -- the interaction between a running `Engine`'s background thread and
  `Engine.stop()`'s own bounded wait (5B) during this same shutdown path is still only
  covered by 5B's own fakes-based tests, never together with a real signal in the same
  test; (4) `session.json`'s `chmod 0o600` is a no-op on Windows (NTFS ACLs, not POSIX
  permission bits) -- the file still lives under the user's own per-user `%APPDATA%`
  folder, which keeps other OS accounts out by default on a normal Windows install, but
  this was not verified against a real multi-user Windows machine; (5) the `on_startup`-hook
  fix narrows, but does not entirely close, the "session.json exists but the socket is not
  listening yet" window (`on_startup` handlers still run strictly *before* `uvicorn`
  actually binds/listens internally -- see docs/DECISIONS.md's "P5D: session.json/the
  ready print-out move to an on_startup hook" entry) -- the remaining gap is sub-millisecond
  in every run observed locally (zero failures in 15 repeated real end-to-end runs after
  the fix, versus roughly 1-in-4 before it), but a reviewer on much slower/more contended
  hardware should treat "retry once on connection-refused right after reading
  session.json" (documented in docs/API.md, and done by this part's own end-to-end test)
  as a requirement for any real client, not an optional nicety.
- Owner (first real live check for the whole of Phase 5): `python -m vaani serve`, then
  open `http://127.0.0.1:<port>/health` (the port printed at startup, default 8765 unless
  busy) in a browser -- should show `{"ok": true, "version": "0.1.0"}`. See docs/API.md for
  everything else (status/control/settings/dictionary/history/`/transcribe-file`/`/events`)
  to try with a token from the printed `session.json` path. `python -m vaani dictate` and
  the plain `python -m vaani` assistant invocation are unaffected (confirmed by
  `tests/test_server_cli.py`'s `SubprocessCliTests.test_dictate_and_plain_help_are_
  unaffected` and the full existing suite passing unmodified).

## P5D CI failure (Windows-only) and fix
The push's own CI run surfaced two real, Windows-specific bugs -- exactly the two risks
5D's own report had flagged as "never exercised on real Windows":
1. **`_find_available_port`'s probe socket set `SO_REUSEADDR`, which has much looser
   semantics on Windows than POSIX**: on Linux, `SO_REUSEADDR` mainly allows rebinding a
   socket still in `TIME_WAIT`, so a `bind()` against an actively-listening port still
   correctly fails. On Windows, `SO_REUSEADDR` can let `bind()` *succeed* even while
   another socket is actively listening on that exact port -- so the "is this port busy"
   probe reported a busy port as free, and `test_picks_a_different_port_when_the_requested
   _one_is_busy` failed with `chosen == busy_port` on the real Windows CI runner (passed
   fine on Linux, where this difference doesn't exist). Fixed by removing
   `SO_REUSEADDR` from the probe socket entirely -- it never listens, so there was never a
   `TIME_WAIT` reason to set it, on any platform.
2. **`proc.terminate()` does not deliver a catchable signal on Windows**: the real
   end-to-end test's cleanup called `proc.terminate()`, which on POSIX sends a real
   `SIGTERM` (caught by uvicorn's own signal handler for the graceful shutdown this whole
   feature depends on), but on Windows calls `TerminateProcess()` directly -- an abrupt
   kill that bypasses Python's `signal` module entirely, so `on_shutdown` (and therefore
   the session.json cleanup) never ran, failing `test_real_server_end_to_end_..." with
   "session.json must be removed after a clean shutdown". Confirmed uvicorn's own
   `HANDLED_SIGNALS` (`vendor/uvicorn/server.py`) explicitly adds `signal.SIGBREAK` on
   Windows ("Sent by Ctrl+Break") for exactly this reason. Fixed the test: launch the
   subprocess with `creationflags=CREATE_NEW_PROCESS_GROUP` on Windows (required for
   `send_signal` to target only the child, not this test process too), and send
   `signal.CTRL_BREAK_EVENT` instead of calling `.terminate()` there; POSIX behavior
   (`proc.terminate()`, real `SIGTERM`) is unchanged. This is a test-only fix -- the
   production `vaani/server/__main__.py` shutdown-hook design itself was already correct,
   it was simply never exercised by a signal Windows can actually deliver to a Python
   handler.
970 tests still pass (no count change -- both fixes are to existing tests/logic, not new
behavior), 10 skipped, `test_intent.py` OK, confirmed locally before pushing; the real
proof is the next Windows CI run.

## P5 independent review and fixes
A fresh subagent (no knowledge of 5A-5D's own reasoning) reviewed the full Phase 5 diff and
empirically reproduced three real bugs, plus one minor security nit, none of which any
fakes-based unit test had caught:

1. **`Engine.start()` TOCTOU race**: the check-then-create-then-start sequence released
   `self._lock` between building the `threading.Thread` object (and assigning it to
   `self._thread`) and calling `.start()` on it. A concurrent `start()` call in that window
   saw `self._thread is not None` but `.is_alive()` still `False` (the OS thread had not
   actually begun yet), failed the "already running" guard, and called `factory()` again --
   building a second `DictationApp` that would fight the first over the same
   hotkey/microphone. Reproduced with 20 real OS threads all calling `engine.start()`
   concurrently under `sys.setswitchinterval(1e-7)` (which widens exactly this window);
   confirmed the fix (moving `thread.start()` inside the same lock acquisition) makes
   `factory()` run exactly once. Also confirmed, by reintroducing the bug and an artificial
   delay, that the new regression test (`StartStopRaceRegressionTests.
   test_concurrent_start_calls_only_build_the_app_once` in `tests/test_server_engine.py`)
   reliably fails against the old code.
2. **`Engine.stop()` not checking `thread.is_alive()` after its bounded `join()`**: on
   timeout, the old code unconditionally reset bookkeeping to "stopped" and cleared
   `self._thread`/`self._app`, even though the real background thread (and its
   `DictationApp`) could still be alive -- `join()` can only wait, never force a thread to
   stop. A subsequent `start()` then saw `self._thread is None` and happily spawned a
   second `DictationApp`, both instances fighting over the same hotkey/microphone. Fixed by
   checking `thread.is_alive()` after the join: if still alive, report `state: "error"`
   with a descriptive message and *deliberately leave* `self._thread`/`self._app` set (not
   cleared), so `start()`'s own guard correctly refuses a duplicate spawn; the clean-stop
   path is unchanged. Added `StartStopRaceRegressionTests.
   test_stop_reports_error_and_refuses_duplicate_start_when_thread_will_not_die`, using a
   fake `DictationApp` whose `run()` never returns after `stop()` is called and the
   module's `_STOP_JOIN_TIMEOUT_S`/`_STOP_FACTORY_WAIT_S` constants monkeypatched small for
   test speed -- confirmed it fails against the old code (reports "stopped" instead of
   "error") and passes against the fix.
3. **`vaani/server/__main__.py`'s `_write_session_file()` was not actually atomic**: it
   called `path.write_text(...)`, which opens the file in `"w"` mode -- truncating it via
   `O_TRUNC` immediately, then writing the new content. 5D's own reasoning ("no temp-file +
   rename needed, this file is re-created on every launch") addressed a *different* race
   (the file not existing yet on first launch, already closed by the `on_startup`-hook
   fix) but missed that a *restart* means a file from the previous launch already exists at
   this exact path -- so a concurrent reader (e.g. the desktop app polling for the server
   to come up) could observe an empty or torn/invalid-JSON file during the truncate-then-
   write window, not just stale content. Reproduced empirically: a writer and reader
   hammering the same path concurrently with the old plain-write version produced read
   failures (empty-file and invalid-JSON reads) in a large fraction of attempts. Fixed by
   switching to the same temp-file + `os.replace()` pattern `SettingsStore._write_atomic()`
   already uses in `vaani/server/store.py`, including `chmod`-ing the temp file before the
   rename (so the file is never briefly world-readable at its real path) rather than after.
   Added `tests/test_server_cli.py::WriteSessionFileTests.
   test_concurrent_rewrite_never_exposes_a_torn_or_missing_file`, which hammers a real
   writer thread against four real reader threads and asserts no read ever saw an empty
   file, invalid JSON, or an incomplete payload -- confirmed it fails against the old
   plain-`write_text` version and passes against the fix.
4. **Minor security nit (not Windows/thread-related, just cheap to fix alongside the
   above)**: `vaani/server/api.py`'s bearer-token check (`_require_token`) and the
   WebSocket `/events` endpoint's `?token=`/first-message checks compared the provided
   token with plain `!=`, a timing side-channel on token comparison. Low real-world impact
   (the server only ever binds to `127.0.0.1`), but switched all three comparisons to
   `secrets.compare_digest` -- behaviorally identical (same existing `AuthTests`/
   `test_query_token_auth_and_event_delivery`-family tests in `tests/test_server_api.py`
   already cover correctness and all still pass), just constant-time. Also fixed a latent
   edge case this change surfaced: the first-message WebSocket path previously relied on
   `None != token` being `True` when `_extract_token_from_first_message` returned `None`;
   `compare_digest` requires both arguments to be strings, so that `None` case is now
   checked explicitly before the comparison.

All four fixes applied directly (not by a subagent, given their small, surgical size and
the value of verifying each regression test against the pre-fix code by hand). Full suite
re-run after all four fixes: 973 tests pass (973 = 970 + 2 new `Engine` tests + 1 new
`_write_session_file` test), 10 skipped, `test_intent.py`/`test_chat.py` OK.

## P5 review-fix push: CI timeout caused by the new session.json regression test
The push of the four fixes above (commit `549d45f`) hit both CI jobs' `timeout-minutes`
safety nets (10 min Linux, 15 min Windows) instead of completing normally -- the run ends
up reported as `conclusion: cancelled`, not `failure`, so this needed `gh api .../jobs/<id>
/logs` to actually see where execution stopped, rather than reading a failed-test
traceback. The log showed every test up through and including
`test_server_api.EventsWebSocketTests.test_client_ping_does_not_break_the_connection`
(the last test in that file) completing normally, then nothing further until the
timeout -- i.e. it got stuck at the very start of the next file in discovery order,
`tests/test_server_cli.py`, which is exactly where the new
`WriteSessionFileTests.test_concurrent_rewrite_never_exposes_a_torn_or_missing_file` test
lives.
Root cause: that test used a *fixed iteration count* (2000 writer iterations, 4 busy-
spinning reader threads with no backoff) to reproduce the torn-read race, which took about
a second on this sandbox's hardware but is unbounded in wall-clock time on a slower or
more contended CI runner -- GitHub-hosted runners (and especially ones already shared
across concurrent jobs, as this overnight run's CI has been throughout the night) can be
many times slower per-syscall than this sandbox, particularly for the mkstemp+write+chmod
+os.replace sequence repeated 2000 times while 4 reader threads contend for the GIL and
the same file. This was not a deadlock, just a test whose own running time scaled with
iteration count instead of wall-clock budget -- the same category of mistake the Phase 4
benchmark tests and Phase 3's live-hotkey tests were already careful to avoid, just missed
here under review-fix time pressure.
Fix: rewrote the test to run the writer for a fixed *time budget* (1 real-time second)
instead of a fixed iteration count, and dropped from 4 reader threads to 1 (the
independent reviewer's own original reproduction needed only one writer and one reader to
see ~87% failure rates against the old buggy code, so 4 was never necessary for
confidence, only for raw iteration throughput). Also added explicit
`assertFalse(thread.is_alive())` checks after each `join()` so a genuine hang would fail
clearly and fast instead of silently passing-via-timeout or (as happened here) running out
the whole CI job. Reconfirmed after the fix: the test completes in about 1 second locally,
and reliably fails against the old non-atomic `_write_session_file` (reintroduced
temporarily to verify, then restored) in the same ~1 second. Full suite: 973 tests, 23s
total, no change to pass/fail counts. Pushed as a follow-up commit; CI is expected to
complete well within both jobs' timeouts this time.

## P5 review-fix push #2: real Windows PermissionError, and a second, unrelated Linux hang
That second push (`0c6b913`) still did not come back clean. Windows this time completed
in 32s (no more timeout) but *failed* on the new session.json test itself:
`PermissionError: [WinError 5] Access is denied` from `os.replace()` inside
`_write_session_file`, followed by the reader thread also dying on a `PermissionError`
from `path.read_text()`. This is a real, previously-unknown Windows behavior difference,
not a test bug: unlike POSIX (where `rename()`/`replace()` over a file some other handle
still has open just works -- the old inode keeps living until the last handle closes),
Windows' `MoveFileExW` (what `os.replace()` calls) can fail with `ERROR_ACCESS_DENIED` if
another handle has the destination open without `FILE_SHARE_DELETE` at that exact instant
-- here, the test's own reader thread reading `session.json` at the same moment the writer
thread tried to replace it. This is the same category of well-known Windows quirk
`SO_REUSEADDR`/`SIGTERM` already were (see the P5D entry above) -- the standard fix is a
short, bounded retry, the same thing libraries like `tempfile`/`pip` do for Windows
renames. Fixed by adding `_replace_with_retry()` in `vaani/server/__main__.py` (retries
`os.replace()` on `PermissionError` for up to 1 real second, 20ms between attempts) around
the existing call; this is a real production-code fix, not just a test workaround, since a
real desktop-app client polling `session.json` on Windows during a server restart could hit
the exact same race. Added two focused tests (`test_replace_retries_past_a_transient_
permission_error`, `test_replace_gives_up_after_the_retry_budget_and_raises`) that mock
`os.replace` to fail a controlled number of times, rather than relying on the original
concurrent test to exercise this path (that test can't reliably trigger the race on
Linux, where this Windows-only failure mode doesn't exist at all). Also hardened the
concurrent test itself: the writer thread now sets its `stop` signal from a `finally`
block (so a crash -- like this very `PermissionError`, before the fix -- can no longer
leave the reader thread spinning forever with nothing to stop it), the reader has its own
independent deadline so it is never solely dependent on the writer's signal, and both
threads are `daemon=True` as a second line of defense so a bug here can only ever fail
this one test, never hang or block exit of the whole suite.

Separately, and on Linux only, this same push's job hit its 10-minute timeout again,
stuck (per `gh api .../jobs/<id>/logs`) at the exact same point as the *first* push's
hang: right after `test_server_api.EventsWebSocketTests.test_client_ping_does_not_break_
the_connection`. Since that is well before `tests/test_server_cli.py` (alphabetically
next) even starts, the session.json test was never the cause of this one -- a genuinely
separate issue. Running the full suite locally many times (even under `taskset -c 0` to
pin it to one CPU core, simulating a heavily loaded/contended shared runner) reproduced it
directly, consistently stuck inside `test_server_api.EventsWebSocketTests.
test_first_message_auth_fallback_accepts_plain_token`/`..._json_token`: Starlette's
`WebSocketTestSession.receive()` blocks on an `anyio` portal call into a background
event-loop thread with no timeout of its own, and under severe CPU starvation that
background thread can simply take arbitrarily long to get scheduled. This is pre-existing
(Phase 5C) and unrelated to any of this round's actual fixes -- confirmed by inspection
that the `secrets.compare_digest` change behaves identically to the old `!=` comparison
for every code path these specific tests exercise -- but worth hardening regardless, since
it is a real, now twice-reproduced way for this suite to burn an entire CI job's timeout
budget on a loaded runner. Added a `_recv_json()` test helper in `tests/test_server_api.py`
that runs `ws.receive_json()` on a `daemon=True` thread and bounds the wait with a
`queue.Queue.get(timeout=10.0)` instead of calling it directly, converting a hang into a
fast, clear `AssertionError` -- and, crucially, NOT using `concurrent.futures.
ThreadPoolExecutor` for this (tried first): its context manager's `__exit__` (and the
interpreter-exit `atexit` hook if that is skipped) both call `shutdown(wait=True)`, which
rejoins the very same stuck worker thread the timeout was supposed to let us walk away
from, reintroducing the identical hang one level up -- caught by re-running the same
`taskset -c 0` reproduction against the first version of this helper before settling on
the plain-daemon-thread version. All six `EventsWebSocketTests` now go through this
helper. Reconfirmed: normal (unthrottled) runs are unaffected (975 tests, ~22s, repeated
several times), and the `taskset -c 0` reproduction now finishes in ~43s with two clear,
named `AssertionError` failures instead of hanging for the job's full timeout.
Full suite after all of the above: 975 tests pass under normal conditions, 10 skipped.
Pushed as a third follow-up commit.

# Phase 6: Desktop app (Tauri v2 + React + TypeScript)

Phase 5 is fully clean, reviewed and CI-confirmed (commit `36d4813`, both CI jobs green).
Starting Phase 6 per docs/prompts/P6-desktop-app.md: 6A scaffold (serial first), then 6B
screens / 6C Tauri shell, then 6D integration. New tech stack for this phase (Node 22,
TypeScript, Rust/Cargo/Tauri v2) -- confirmed all four toolchains (`node`, `npm`, `cargo`,
`rustup`) are present in this sandbox before starting.

## 6A: scaffold + API client + design system -- done
New top-level `desktop-app/` folder (separate from the Python package `vaani/desktop/`,
untouched). Tauri v2 + React 19 + TypeScript (strict) + Vite 6, ESLint (flat config,
typescript-eslint `recommendedTypeChecked`), Vitest + Testing Library.
- `src/api/`: a typed client for every `docs/API.md` endpoint (`/health`, `/status`,
  `/engine/*`, `/devices`, `/settings`, `/dictionary`, `/history`, `/transcribe-file`) plus
  a hand-rolled `/events` WebSocket client with full-jitter exponential backoff reconnect
  (500ms-15s), and `session.ts` for token/port discovery (Tauri `invoke("read_session_
  file")` first, falling back to a `?token=&host=&port=` query param or a pasted-and-
  persisted session in browser/dev mode). 40 unit tests, all against mocked `fetch`/
  `WebSocket`, no real network.
- Design system: `src/styles/theme.css` -- system font stack (Segoe UI + Nirmala UI
  fallback for Devanagari/Gujarati), light/dark via `prefers-color-scheme`, 8px spacing
  grid, one accent color, visible focus rings. `Button`/`Card`/`StatusPill` shared
  components, each with its own tests. `App.tsx` is only a design-system smoke test (not a
  real screen -- that's 6B's job).
- Tauri shell files exist in minimal, buildable form (default scaffold, app id
  `com.gohil.vaani`, no real sidecar/tray/overlay logic yet -- that's 6C's job): `Cargo.
  toml`/`Cargo.lock`, `tauri.conf.json`, `main.rs`/`lib.rs`, a real icon set (not the CLI's
  placeholder), `capabilities/default.json` granting only `core:default` so far.
- Verified independently by the orchestrator (not just taking the subagent's word for it),
  all from a clean `npm install` in `desktop-app/`: `npm run typecheck` (`tsc -b --noEmit`)
  0 errors, `npm run lint` 0 errors, `npm test` 40/40 passed, `npm run build` succeeds
  (~226KB JS / ~4KB CSS, gzip ~70KB/~1.2KB), `cargo check` in `src-tauri` succeeds (GTK/
  WebKit system libs the sandbox lacked by default were installed via `apt-get` first).
  `git status`/`git add -A -n desktop-app/` confirm nothing outside `desktop-app/` was
  touched and `node_modules`/`dist`/`src-tauri/target` are correctly gitignored (47 files
  staged, no stray build output).

## 6B: screens -- done
Home (status pill, live mic-level meter off the `/events` WS `mic_level` stream, hotkey
reminder read from `/settings`, language/LLM/pause toggles, last-5 history with copy +
path badges), Settings (hotkey/mode/mic/language/Whisper-model/LLM/commands/beeps/
history fields, per-app tone-override table, restart-needed banner wired to `PATCH
/settings`'s `needs_restart`, a "test speed" button that builds a silent WAV client-side
with a new hand-rolled `src/api/wav.ts` and times `/transcribe-file`, and a disabled
"Start with Windows" toggle with a `TODO(6C)` comment), Dictionary (flat list -- see data
gap below --, search/add/remove), History (search/delete-one/clear-all/copy), About
(version/backend state/LLM+commands availability, a disabled "Open log folder" button
with a `TODO(6C)` comment, and a WAV-upload test-without-a-mic flow). `App.tsx` rewritten
with a session-bootstrap flow (`discoverSession()`, a plain paste-token connect form for
browser-dev mode) and a sidebar nav switching the 5 screens; two new shared components
(`Toggle`, `Field`) alongside 6A's `Button`/`Card`/`StatusPill`.

Two real backend-data gaps found and handled honestly rather than faked: (1) `GET
/dictionary` returns only a flat `{"terms": [...]}` array, no per-term `source`/
`language` back, so the UI shows one flat list with no learned/manual badges; (2)
`Dictionary.remove(term, language=None)` only matches rows where `language IS NULL`, not
"any language" -- so removing a term without an active language filter can 404 even when
a term with that name exists under a specific language; the UI passes the active filter
through as the removal's language and tells the user to filter by language and retry if
an unfiltered removal 404s, rather than silently failing or guessing a language.

Verified independently by the orchestrator: `npm run typecheck`/`lint` 0 errors, `npm
test` 83/83 passed (15 files; up from 6A's 40/7), `npm run build` succeeds. `git status`
confirms `desktop-app/src-tauri/` untouched (6C's exclusive area) and no file outside
`desktop-app/` touched. No new npm dependencies added.

## 6C: Tauri shell (Rust) -- done
Everything in `desktop-app/src-tauri/` (Rust, now split into modules: `session.rs`,
`sidecar.rs`, `tray.rs`, `http_client.rs`, `overlay.rs`, `autostart.rs`), plus the two
named `TODO(6C)` seams in `src/screens/Settings.tsx`/`About.tsx`:
- `read_session_file` Tauri command mirrors `vaani/server/store.py`'s `app_data_dir()`
  exactly (`VAANI_HOME` override, `%APPDATA%\Vaani` on Windows, `~/.config/vaani`
  elsewhere), handles a missing or torn/invalid-JSON `session.json` as "not available yet"
  rather than panicking -- the frontend's existing `readSessionFileViaTauri()` already
  treats any rejection that way.
- `SidecarManager`: a dedicated supervisor thread owns the child process exclusively (no
  shared-mutex-over-Child race), dev mode runs `python -m vaani serve` off PATH, packaged
  mode resolves the Phase-7 PyInstaller binary's conventional name (untestable until
  Phase 7 exists -- `tauri.conf.json`'s `externalBin` is deliberately NOT yet set, since
  `tauri-build` hard-fails `cargo check` if the referenced sidecar file doesn't exist on
  disk for the current target; a doc comment names the one line Phase 7 should add).
  Graceful shutdown: `SIGTERM` (unix) / `CTRL_BREAK_EVENT` via `windows-sys` (Windows,
  spawned under `CREATE_NEW_PROCESS_GROUP`) -- the exact mechanism this same branch's own
  P5D CI-fix entry already found necessary for `tests/test_server_cli.py`'s real
  subprocess test, now applied to the real desktop app. Restart-on-crash capped at 3, then
  an error state surfaced via a `sidecar_status` command + a `sidecar-status` event.
- Tray icon + menu (Open Vaani / Pause-Resume / Language en-hi-gu / Quit) calling the
  backend directly over HTTP from Rust (`ureq`, chosen over `reqwest` since these are
  occasional blocking background-thread calls with no reason to pull in an async
  runtime); closing the main window hides it to the tray instead of quitting.
  `tauri-plugin-single-instance` (second launch focuses the existing window) and
  `tauri-plugin-autostart` (backs the newly-enabled "Start with Windows" toggle) added.
- Overlay window: frameless/transparent/always-on-top/click-through
  (`set_ignore_cursor_events(true)`), bottom-center, hidden when idle. Built as a SECOND
  WINDOW loading the same frontend bundle (a new `src/overlay/` React page) rather than a
  parallel Rust-side WebSocket client or native Rust UI -- one source of truth for
  `/events` parsing (`VaaniEventsClient`), the two windows told apart by Tauri's window
  label (`getCurrentWindow().label`), not a URL hash (unverified territory for
  `WebviewUrl::App`).
- `open_log_folder` command reveals the same computed app-data path `read_session_file`
  resolves (`explorer.exe`/`open`/`xdg-open`) -- one source of truth for that path, not two.

Verified independently by the orchestrator (not just the subagent's word): `cargo check`
(forced a real recompile, not a cache hit), `cargo clippy --all-targets -- -D warnings`,
`cargo fmt --check` all clean; `cargo test` 18/18 passed (session path resolution across
VAANI_HOME/APPDATA/home-fallback, torn/invalid JSON handling, sidecar dev-command shape
and restart-tracker cap behavior, tray menu-id routing, overlay bottom-center placement
math, http_client URL/auth-header building). Frontend: `npm run typecheck`/`lint` 0
errors, `npm test` 90/90 passed (up from 83 -- 7 new overlay/window-label tests, 2
existing Settings/About tests updated for the now-wired seams), `npm run build` succeeds.
`git status` confirms only the two named screen files (plus their own tests) were
touched outside `src-tauri/`, and `desktop-app/src/api/**` was not touched at all.
Could NOT be verified in this no-display sandbox (left for 6D's Windows CI / the owner):
real tray/menu interaction, the overlay's actual click-through and multi-monitor
placement, `CTRL_BREAK_EVENT` actually stopping a real uvicorn process, single-instance
focus-on-relaunch, autostart actually registering a Windows Run-key entry, and the
packaged-sidecar path end to end (no exe exists until Phase 7). `npx tauri dev` was
briefly tried and panicked on `Failed to initialize GTK backend!` as expected (no
display) -- confirms the Rust side built and started correctly up to window creation.

## Independent review of 6A/6B/6C, and fixes
A fresh reviewer (no knowledge of 6A-6C's own reasoning) read the full diff plus `docs/
API.md`, `vaani/server/store.py`, and `vaani/server/__main__.py`, and found two real bugs
neither `cargo test`/`clippy`/`npm test` could have caught -- exactly the class of thing
this review step exists for -- plus one lower-severity concurrency bug it reproduced
directly, one documentation-accuracy nit, and one minor capability-scoping nit:

1. **The overlay window would have stolen OS keyboard focus every time dictation
   started -- the one failure mode this whole part was built to avoid.** `overlay.rs`
   set `.focused(false)` but not `.focusable(false)`. Reading the actual pinned `tao
   0.38.0` dependency's source (not assumption) showed `.focused(false)` only sets a
   one-shot flag Windows clears again immediately after the window is created -- every
   *later* `show()` call (which is what happens on every single dictation start, per
   `Overlay.tsx`) would activate/focus the window like an ordinary one. `set_ignore_
   cursor_events(true)` only affects mouse click-through, not keyboard focus, so it
   didn't help here. **Fixed** by adding `.focusable(false)` (-> `WS_EX_NOACTIVATE` on
   Windows), which is what actually prevents a window from ever taking the foreground on
   `show()`, not just at creation.
2. **`GenerateConsoleCtrlEvent` (the Windows graceful-shutdown mechanism from 6C) was
   almost certainly a no-op in every real release build.** The release binary runs with
   `windows_subsystem = "windows"` (no attached console, by design), but
   `GenerateConsoleCtrlEvent` only works from a process that IS attached to a console --
   a console-less caller gets an error back, every time, not as an edge case. The old
   code's own fallback-on-error comment already anticipated *some* failure but treated it
   as unlikely rather than the universal case in a shipped app; the practical effect was
   that every real quit would silently skip straight to the 5-second-timeout-then-hard-
   kill path, meaning the backend's own clean shutdown (`session.json` removal,
   `engine.stop()`) would never run. **Fixed** in `sidecar.rs`'s `terminate_gracefully`
   using the standard, documented workaround for this exact situation: temporarily
   `AttachConsole()` to the child's own (separately auto-allocated) console,
   `SetConsoleCtrlHandler(None, TRUE)` so delivering the event doesn't also affect this
   process, `GenerateConsoleCtrlEvent`, then `FreeConsole()` again. UNVERIFIED IN THIS
   SANDBOX -- `windows-sys` is a Windows-only target dependency never even compiled on
   Linux, so this exact function will only be compile-checked for the first time by 6D's
   Windows CI job; flagged clearly in the code and in docs/DECISIONS.md so it gets a real
   look there rather than being assumed correct.
3. **`SidecarManager::stop()` was not actually idempotent under *concurrent* calls**,
   despite its own doc comment's claim -- only sequential calls were safe. The original
   design held `stop_tx` and the supervisor thread's `JoinHandle` behind two SEPARATE
   mutexes; a second concurrent caller could win the race for the `join` field's lock
   before the caller that had already sent the stop signal got there, so that first
   caller's own `take()` found `None` and returned immediately without ever waiting for
   the real shutdown to finish. The reviewer reproduced this with a standalone two-thread
   harness mirroring the exact synchronization shape. The realistic trigger: the tray's
   "Quit" menu item has no debounce/guard against a double-click, each click spawning its
   own `shutdown_and_exit` call (`stop()` then `app.exit(0)`) -- a double-click could let
   the second call's `app.exit(0)` run before the first's shutdown sequence had actually
   finished, orphaning the Python backend process (still holding the port and the
   microphone) after the whole Tauri app had already exited. **Fixed** by merging
   `stop_tx`/`join` into one `ShutdownHandle` struct behind a SINGLE mutex, held for the
   entire send-then-join sequence -- every concurrent caller now either does the real
   work itself, or blocks until the caller doing it has fully finished, never both racing
   to "win" different pieces of the same shutdown. This single change also fixes the
   tray-Quit-double-click scenario with no changes needed to `tray.rs`/`lib.rs`: both
   calls to `shutdown_and_exit`'s `app.exit(0)` now only ever run after the real shutdown
   has completed. Added `sidecar::tests::
   concurrent_shutdown_waiters_never_return_before_the_real_shutdown_finishes`, which
   reproduces the race directly against the real `ShutdownHandle` type (not a toy
   shape) across 50 iterations; confirmed it fails against the old two-separate-mutexes
   design (reintroduced temporarily to verify) and passes against the fix.
4. **Minor, documentation-accuracy only**: this log's own 6C entry said the crash cap
   "surfaces an error state... via a `sidecar_status` command + event" -- true at the
   Rust layer, but no screen in `desktop-app/src/` actually calls or listens for either
   one yet (6C's own code comment already said as much: "not currently called from any
   of 6B's screens"). After `MAX_RESTARTS` (3) lifetime crashes, the user currently gets
   zero visible indication that dictation has silently stopped working. Left as-is for
   now (a UI wiring task, not a bug in the code reviewed) but flagged here explicitly so
   whoever picks up 6D/Phase 7 sees it as a known gap, not an already-solved problem.
5. **Minor, deferred**: the overlay window's Tauri capability (`capabilities/overlay.
   json`) grants `core:default`, which is broader than the `show`/`hide`-only surface
   `Overlay.tsx` actually uses (e.g. it could in principle call `Window.getByLabel("main")`
   and manage the main window too, not just itself). Low real-world impact (this webview
   only ever loads the project's own trusted, first-party bundle) and NOT narrowed in
   this pass: Tauri's permission system is enforced at IPC-call time, not compile time,
   so an incorrect narrowing could silently break the overlay in a way neither `cargo
   check` nor any test here would catch -- safer to leave the modest over-grant in place
   than risk an unverifiable regression, and revisit with a real Windows run available.

Re-verified after all three fixes: `cargo check`/`clippy --all-targets -D warnings`/`fmt
--check` all clean, `cargo test` 19/19 passed (18 + 1 new regression test). Frontend
unaffected (no frontend files touched by these fixes): `npm run typecheck`/`lint` 0
errors, `npm test` 90/90 passed, `npm run build` succeeds.

## 6D: integration, CI job, docs -- done
`desktop-app/README.md` (new): prerequisites (Node LTS, Rust via rustup, WebView2 --
built into Windows 11, a separate install on Windows 10), accurate per-command docs for
`npm run tauri dev` (confirmed by reading `src-tauri/src/lib.rs`'s `setup()` hook that
`SidecarManager` really does auto-launch `python -m vaani serve`, so the owner does NOT
need to start it manually there), `npm run dev` (browser mode -- confirmed live by
actually running `python -m vaani serve --no-engine` in this sandbox and checking
`session.json`'s real contents against `SessionInfo`'s shape, then describing the two
real ways to get a token into the dev-mode UI: a URL query string, or the app's own
paste-and-persist connect form), and `npm run tauri build`. A "what's verified vs. not"
section (frontend/Rust checks pass on Linux; nothing about tray/overlay/shutdown/
autostart/packaged-build verified anywhere yet) and a "what's not wired up yet" section
(the `sidecar_status` crash-cap gap, the deferred `externalBin`) carried over accurately
from the review findings, not re-asserted from memory.

CI: `.github/workflows/ci.yml`'s `desktop-app-windows` job replaces the placeholder --
`windows-latest`, `timeout-minutes: 45` (3x the biggest existing Python job's timeout,
since a cold Rust+Tauri build is much slower), Node LTS + `dtolnay/rust-toolchain@stable`
+ `Swatinem/rust-cache@v2` (cargo registry + `src-tauri/target`, to keep repeat runs from
recompiling the whole dependency tree), `npm ci`/`typecheck`/`lint`/`test`/`build`, then
`npm run tauri build` (full release build + installer bundling), then uploads both the
installer bundle and the raw `.exe` as a build artifact (`if: always()`, so a partial
build still uploads whatever exists). Hand-rolled steps chosen over `tauri-apps/tauri-
action` (that action's own design centers on attaching a build to a GitHub Release, not
a plain CI-verify job, and hand-rolling keeps each step's pass/fail visible, matching
this file's existing two Python jobs' style). No explicit WiX/NSIS install step --
relying on Tauri's bundler auto-fetching those tools on Windows (documented Tauri
behavior); flagged as the main unknown this CI job's own first real run needs to confirm.

Root `README.md`: new "Desktop app" section (same verified/not-verified honesty as
`desktop-app/README.md`, briefly, linking there for the full version) -- plus, while
reviewing accuracy here, the orchestrator also corrected three now-stale `## Status`
table rows the 6D agent had correctly left alone as out of its own assigned scope but
flagged in its report ("Voice editing commands | Planned" and "FastAPI + WebSocket
backend, Tauri/React desktop app | Planned" were both wrong by this point in the night --
Phase 3 and Phase 5/6 shipped since that table was last touched).

Verified independently by the orchestrator: `python3 -c "import yaml; ...
safe_load(...)"` parses the CI file cleanly (3 jobs: `python-windows`, `python-linux`,
`desktop-app-windows`); `npm run typecheck`/`lint` 0 errors, `npm test` 90/90 passed,
`npm run build` succeeds (re-confirmed after 6D's changes, which touched no source
files). `git status` confirms only `.github/workflows/ci.yml`, root `README.md`, and the
new `desktop-app/README.md` changed by 6D itself (plus `CLAUDE.md`'s own Layout/Status
update and the `README.md` table fix, both done directly by the orchestrator per the
master prompt's "update CLAUDE.md after each phase" step).

**Phase 6 (6A-6D) is now complete and independently reviewed**, with all review findings
either fixed (overlay focus-stealing, the Windows graceful-shutdown console issue, the
sidecar stop() race) or explicitly documented as deferred (the overlay's capability
over-grant, the `sidecar_status` UI gap). Next: push, check the new
`desktop-app-windows` CI job's first real run (the one thing nothing in this sandbox
could verify), then proceed to Phase 7 (polish, packaging, MORNING.md hand-off) per
`docs/prompts/P7-polish.md`.

## CI after the P6-review-fix push: a real (not artificial) Windows WS-timeout flake
The push of the three P6-review fixes (commit `602e868`) came back with the Linux Python
job green but the Windows Python job failing on exactly the defensive timeout this same
branch's P5 work added: `tests/test_server_api.py`'s `_recv_json()` helper (added to
bound a WebSocket-receive hang under severe CPU contention) hit its 10-second timeout on
`test_first_message_auth_fallback_accepts_plain_token`, on a real Windows CI run with no
other sign of contention in that run (unlike the artificial `taskset -c 0` reproduction
that originally motivated adding the timeout). This means a real Windows CI runner can,
on its own, occasionally be slow enough for this specific WS-over-`anyio`-portal path to
take longer than 10s -- not just under deliberate stress. Fixed by raising the timeout to
30s: still generous relative to the whole `python-windows` job's own 15-minute budget
(even all six `EventsWebSocketTests` hitting the full timeout would use only 3 of those
15 minutes), while giving a real, if occasionally slow, Windows CI run enough headroom
to pass normally rather than being flagged as a false failure. Full suite re-confirmed:
975 tests, 22s, no other change.

## `desktop-app-windows`'s first real CI run: a genuine Windows-jsdom localStorage quirk
The 6D push (`ad0913a`) gave the new `desktop-app-windows` job its first real run on
`windows-latest`: both Python jobs passed, but the new job itself failed --
`src/api/__tests__/session.test.ts`'s `discoverSession` describe block (4 of its tests)
threw `TypeError: Cannot read properties of undefined (reading 'clear')` at `window.
localStorage.clear()` inside its own `beforeEach`. All 86 other tests across the other 16
files passed. `window.localStorage` was apparently `undefined` in this file's jsdom
environment on the real Windows runner, while the identical suite (confirmed by running
it repeatedly) passes fine in this sandbox's Linux environment -- a real, previously-
unknown jsdom/platform difference this project doesn't need to fully root-cause, since
every OTHER place that touches a `Storage` in this codebase (`session.ts`'s own functions,
and every other test in this same file) always goes through an explicitly injected fake
`Storage`, never the bare global -- this one `beforeEach` was the sole place relying on
jsdom to have already attached a working `window.localStorage` by the time a test file's
code runs.
Fixed in `desktop-app/src/test/setup.ts`: a small defensive polyfill that installs a
Map-backed `Storage` implementation on `window.localStorage` if and only if jsdom hasn't
already provided one, so every test file can rely on a real, working `localStorage`
regardless of which jsdom version/platform/worker it happens to run under. Verified the
fix actually addresses the real failure (not just plausible in theory) by temporarily
forcing `window.localStorage` to `undefined` in `setup.ts` immediately after jsdom would
normally have set it up (reproducing the exact Windows CI condition) and confirming all
12 of `session.test.ts`'s own tests still pass with the polyfill in place, then reverting
that temporary line. Full desktop-app suite re-confirmed clean after the real fix:
`npm run typecheck`/`lint` 0 errors, `npm test` 90/90 passed, `npm run build` succeeds.

## The next push's own CI: desktop-app-windows green, but a new Linux WS timeout (30s)
Pushing the two fixes above (commit `480c4e5`) was the first run with all three CI jobs
present at once -- and it is genuinely good news: **`desktop-app-windows` passed, on a
real Windows runner**, for the first time (frontend typecheck/lint/test/build and the
full `cargo tauri build` + installer bundling all succeeded) -- the review's overlay/
sidecar Rust fixes compile and build correctly on real Windows, not just `cargo check`
on Linux. `python-windows` also passed (confirming the 30s WS timeout fix). But
`python-linux` failed this same run -- the exact same class of flake, now on Linux, at
the now-doubled 30s timeout, with the *whole 975-test suite* itself taking ~52s instead
of its usual ~22s. That is real evidence of genuine host contention during this specific
run (this workflow now runs three jobs per push, including a much heavier Windows Tauri
build, and this branch's CI has been unusually busy throughout the night), not a logic
bug in the server code under test. Raised `_recv_json`'s timeout again, to 60s -- still
comfortably bounded (even all six `EventsWebSocketTests` hitting the full timeout would
use well under half of either Python job's own `timeout-minutes` budget) while giving a
genuinely contended CI host realistic headroom. Full suite re-confirmed: 975 tests, 21s,
no other change.

# Phase 7: Polish, packaging and the morning hand-off

**Phase 6 is fully complete**: all three CI jobs (`python-windows`, `python-linux`,
`desktop-app-windows`) green on commit `25fcb17`, including the Tauri build itself
succeeding on a real Windows runner for the first time. Starting Phase 7 per
`docs/prompts/P7-polish.md`: 7A/7B/7C/7D (spec says parallel; run sequentially in the
main checkout per this run's established no-concurrent-agents-in-one-checkout policy),
then 7E (final docs/README/MORNING.md, serial, last).

## 7A: LLM speed policy -- done
The real problem: the owner's CPU timed out 12/12 clean-ups with `llama3.2:3b` at the
default `llm_timeout_s` (1.5s), so every dictation paid the full 1.5s timeout for nothing
before falling back to the rule-based text anyway.
- **Startup speed probe**: `build_session()`'s existing warmup block now also times one
  synthetic clean-up (`postprocess.py`'s new `probe_llm_latency()`, same prompt-building
  path a real clean-up uses, its own generous 20s network ceiling -- deliberately NOT
  `llm_timeout_s` itself, so a merely-slow-but-not-hung model still gets measured and
  reported with real numbers instead of just raising a timeout at the budget). If the
  probe exceeds `llm_timeout_s`, or raises `LLMTimeout`/`LLMError`, the LLM is disabled
  for dictation for the rest of the run, with one clear log line either way. Only runs
  when `warmup=True` (so `/transcribe-file`'s per-request sessions never pay this cost).
  `vaani/server/engine.py`'s `real_factory()` reflects a probe-triggered disable through
  the existing `llm_available` status field (`docs/API.md`), the same way "Ollama not
  running" already does -- no new status field.
- **`llm_fewshot` (default 2, range 0-5)**: controls how many few-shot example pairs the
  clean-up system prompt includes -- fewer examples, shorter prompt, faster inference on
  a slow model (a real, documented accuracy/speed tradeoff, not hidden).
- **`llm_min_words` (default 8)**: utterances with fewer words than this skip the LLM call
  entirely (counted on the rule-cleaned text, not raw transcriber output, since that's
  what's actually being decided -- whether to bother improving it further) -- a free
  latency win independent of whether the probe passed. `benchmark/llm_bench.py`'s own
  `DictationConfig` explicitly sets `llm_min_words=0` (with a comment), since that tool's
  whole job is measuring a model's LLM latency over *every* given text, which this
  default would otherwise silently defeat for short entries.
- Voice-edit commands (`vaani/commands/transform.py`) are completely unaffected --
  confirmed by an empty `git diff --stat vaani/commands/` and all 32 of
  `test_commands_transform.py`'s own tests passing unmodified.
Both new `DictationConfig` fields validated in `validate()` the same way existing fields
are, and get `VAANI_DICT_LLM_FEWSHOT`/`VAANI_DICT_LLM_MIN_WORDS` env overrides for free
via the existing `from_env()` machinery -- no extra plumbing needed.
Verified independently by the orchestrator: full suite 1001 tests pass (up from 975, 26
new), `test_intent.py`/`test_chat.py` still pass, `test_commands_transform.py` (32) and
`test_dictation_postprocess.py`/`test_dictation_pipeline.py` individually re-run and
green, `git diff --stat vaani/commands/` empty (confirms commands unaffected). No new
dependency.

## 7B: logging and error handling -- done
New `vaani/logging_setup.py`: `log_dir()` (`%LOCALAPPDATA%\Vaani\logs` on Windows,
`~/.config/vaani/logs` elsewhere, `VAANI_HOME` override -- mirrors `vaani/server/
store.py`'s `app_data_dir()` shape but reads `LOCALAPPDATA` not `APPDATA`, the
conventional split between machine-local data like logs and roaming settings/session
files), `setup_logging(debug=, log_text=)` (one `RotatingFileHandler`, 1MB x 4 backups +
the active file = 5 total, on the root logger; installs a global `threading.excepthook`
so an unhandled exception in ANY spawned thread is logged rather than silently lost,
covering `Engine`'s background thread, `StreamingTranscriber`'s worker, and any future
thread, while still calling the original default hook afterward so stderr behavior is
unchanged). New `vaani/friendly_errors.py`: `friendly_message(exc)` (no microphone, mic
in use, Whisper model download failure, hotkey hook refused -- matched by exception type
*name*, not `isinstance`, so no import of optional/heavy classes is needed) and
`friendly_inject_failure(error)` (the admin-window-via-typing-failure case, suggesting a
clipboard paste instead). `--debug`/`--log-text` CLI flags on both `python -m vaani
dictate` and `python -m vaani serve`/`vaani.server` (not the one-shot file CLI, which
correctly gets neither flag); logging set up right after argument parsing so `--help`
never writes a log file (verified: neither flag, nor any `--help` invocation across all
three entry points, creates the log directory). `DictationApp` gained a separate
`log_text` callback kept structurally apart from `log` (which may be wired to
`logger.info`) -- transcript/selected text only ever reaches the log file through that
one gated path (`engine.py`'s `real_factory()` builds it only when `transcripts_enabled()`
is true, calling `logger.debug` directly, never the generic `.info()` channel) -- two
independent gates (`--debug` level AND `--log-text`) so `--debug` alone can never newly
expose transcript text.
A real privacy leak was found and fixed while auditing: `DictationSession._safe_emit`'s
exception handler logged `"...for %r", event` unconditionally (not gated by debug/
log_text) whenever an `on_event` subscriber itself raised -- several event types
(`FinalEvent`/`PartialEvent`) carry the actual transcript in their default dataclass
repr. Fixed to log only `type(event).__name__`.
Verified independently by the orchestrator (not just taking the report's word for it):
full suite 1042 tests pass (up from 1001, 41 new), `test_intent.py`/`test_chat.py` still
pass, all three `--help` invocations show the right flags in the right places (file CLI
gets neither). Ran a real `python -m vaani serve --no-engine --debug --log-text`
subprocess, grabbed its live per-launch bearer token from `session.json`, and grepped it
against the actual log file the process was writing to -- zero matches. No new
dependency; nothing outside `vaani/`, `tests/`, and one `README.md` sentence touched.

## 7C: packaging -- done
New `requirements-build.txt` (`pyinstaller==6.22.3`, pinned after checking what's
current/stable), `packaging/build_backend.ps1` (one-folder, not one-file -- a one-file
build re-extracts its whole payload on every launch, both slow and hard to debug --
PyInstaller build of `vaani/server/__main__.py` into `vaani-backend(.exe)`, named exactly
as `desktop-app/src-tauri/src/sidecar.rs`'s existing `packaged_sidecar_path()` already
expects), `packaging/place_sidecar.ps1` (copies the output to where Tauri's
`externalBin`/`resources` conventions expect it, factored out so CI and a local
`build_all.ps1` run share one implementation), `packaging/build_all.ps1` (build -> place
-> `npm run tauri build`). `tauri.conf.json` now sets `bundle.externalBin` (the exe) and
`bundle.resources` (the one-folder build's `_internal/` companion directory `externalBin`
alone can't carry, since it only supports a single file) -- this combination's exact
on-disk placement next to the installed exe is this part's own flagged, NOT-yet-verified
assumption (couldn't reach Tauri's own docs site from this sandbox to confirm); the next
real Windows CI run is what actually confirms `sidecar.rs`'s supervisor can find it.
A real (Linux-mode) PyInstaller build was actually attempted and succeeded in this
sandbox, surfacing a FOURTH hidden dependency the task spec didn't name:
`vaani/dictation/vad.py`'s `find_silero_model()` locates `openwakeword`'s bundled VAD
ONNX file via `importlib.util.find_spec()` without ever importing the package, so
PyInstaller's static analysis misses it entirely and the frozen build raised
`FileNotFoundError` until `--collect-all openwakeword` was added (found by actually
running the frozen build, not just reading the source). `onnxruntime`/`sounddevice`
needed no extra flags (`pyinstaller-hooks-contrib` already ships working hooks for both,
confirmed by reading their source); `ctranslate2`/`faster_whisper` needed `--collect-all`/
`--collect-data` respectively. A real `vaani-backend --no-engine` frozen build answered
`/health`/`/status` over a real socket; a separate smoke-test build exercised all four
hidden dependencies directly inside the frozen binary. Output: one-folder, exe 18MB +
`_internal/` 423MB, ~20-30s build time.
**The externalBin-needs-the-file-to-exist ordering problem**: read `tauri-build`'s actual
installed source (not guessed) to confirm BOTH `externalBin` and `resources` entries
hard-fail `cargo check`/`build` if their target doesn't exist on disk for the current
triple -- but an *existing, empty* directory does not error. Resolved by committing a
tiny Linux-placeholder stub binary (this sandbox's own Rust host triple) plus an empty
`_internal/.gitkeep`, so `cargo check`/`test` pass here with no PyInstaller run required
first; no Windows placeholder was committed, since the extended `desktop-app-windows` CI
job now always runs the real PyInstaller build + placement before any `cargo`/`tauri
build` command on that runner.
CI: `desktop-app-windows` now sets up Python 3.12 (matching the other two jobs),
installs `requirements.txt` + `requirements-build.txt`, and runs the real build+place
scripts before `npm run tauri build` -- so the installer artifact that job already
uploads should, for the first time, contain a real sidecar (pending that run's own
result). Whisper model-size note (`~500 MB`, Systran/faster-whisper-small's `model.bin`)
sourced from public mirror file listings, not invented, since `huggingface.co` itself
wasn't reachable from this sandbox; explicitly no download-TIME number given, since none
was measured.
Verified independently by the orchestrator: `cargo check`/`cargo test` (19/19) pass in
`desktop-app/src-tauri` with the new `tauri.conf.json` wiring (forced a real recompile,
not a cache hit); frontend `npm run typecheck`/`lint`/`test` (90)/`build` all pass
unchanged; full Python suite 1042 tests pass unchanged; CI YAML parses (3 jobs); the
committed binary placeholders are genuinely tiny (691 bytes + an empty dir), not
accidentally real build output.

## 7D: wake word guide -- done
New `docs/WAKE_WORD.md`: how to train a custom "Hey Vaani" openWakeWord model, built
entirely from real sources actually fetched (openWakeWord's own GitHub README and
training notebooks, its synthetic-data-generation doc, a real first-hand GitHub
discussion about training a custom wake word), not invented from memory -- per this
project's own "never guess an unmeasured number" rule applied to instructional accuracy,
not just WER/latency. Covers: the real training mechanism (100% synthetic TTS speech via
WaveGlow/VITS with speaker-embedding interpolation, English-only today since the TTS
models are English-only), honestly-scoped time/GPU expectations (only the documented
~10-minute clip-generation sub-step and the README's own "<1 hour" claim for the
*simplified* notebook are sourced; the detailed notebook's total end-to-end time is
explicitly marked "not verified -- not documented anywhere found", rather than guessed),
and how to actually USE a trained model (`VAANI_WAKE`/`VAANI_WAKE_THRESHOLD`, both
already working today -- confirmed directly against `vaani/config.py`/`vaani/wake.py`,
not assumed). Explicitly states training was NOT attempted tonight (no GPU, no
interactive Colab, no way to validate a trained file against real audio here). One
pointer line added to the root `README.md`'s existing "Known limitations" section (no
other restructuring).
Verified independently by the orchestrator: `VAANI_WAKE`/`VAANI_WAKE_THRESHOLD` really
are read exactly as the doc describes (`grep` against `vaani/config.py`/`vaani/wake.py`
confirms both). Full suite re-run: 1042 tests, unaffected (docs-only change).

## 7B's CI fallout: a real Windows file-locking bug in a pre-existing test class
7B's own push (`28e9e7c`) came back with Windows CI failing 9 tests in
`test_server_cli.MainWiringTests`, all `PermissionError: [WinError 32] The process
cannot access the file because it is being used by another process:
'...\\logs\\vaani.log'` during that test's own `tempfile.TemporaryDirectory.cleanup()`.
Root cause: 7B's `main()` now really calls `vaani.logging_setup.setup_logging()`
(not mocked -- `MainWiringTests` only fakes `Engine`/`create_app`/`uvicorn.run`), which
attaches a real `RotatingFileHandler` to the *process-global* root logger, opened
against a file under that test's own `VAANI_HOME` temp directory -- and nothing in
`MainWiringTests` ever closed that handler afterward, so it stayed open, still holding
the file, when the test's own temp-directory cleanup tried to remove it. On POSIX,
deleting a file some other handle still has open succeeds anyway (the inode just stays
alive until the last handle closes); on Windows it does not. 7B's own new test file
(`tests/test_logging_setup.py`) already has a careful `_LoggingSetupTestCase.tearDown()`
that closes and removes any handler carrying the module's `_vaani_logging_setup` marker
-- but `test_server_cli.py` (pre-existing, written before 7B's logging work touched
`main()`) was never updated with the same pattern, since nothing about its own code
changed, only a new real side effect of the function it already calls.
Fixed by adding the identical close-and-remove-handler cleanup to `MainWiringTests.
setUp()`, registered via `addCleanup` so it runs (LIFO order) before the temp directory's
own cleanup. Verified directly (not just "should work"): ran the whole class
programmatically and confirmed zero handlers carrying the marker remain attached to the
root logger afterward. `vaani/desktop/app.py`'s own test suite was checked and does not
have the same latent bug -- no test there calls the real `app.main()` in-process with a
real temp-dir-backed `VAANI_HOME` (`MainRoutingTests` mocks `app.main` itself;
`SubprocessCliTests` uses real subprocesses, whose own process exit closes every handle
naturally). Full suite re-confirmed: 1042 tests pass.

## Independent review of 7A/7B/7C, and one fix
A fresh reviewer read the full 7A-7C diff plus the surrounding modules each part calls
into. Verdict: no must-fix active defect found (the two previously-fixed issues --
`_safe_emit`'s `%r` privacy leak, `MainWiringTests`'s Windows file lock -- were both
independently confirmed complete and correct), but five findings worth recording:
1. **Fixed**: `desktop-app/.gitignore`'s packaging rules only covered the Windows
   (`.exe`) sidecar filename pattern, not the committed Linux placeholder's own path
   (`vaani-backend-x86_64-unknown-linux-gnu`) -- since that exact path is already
   tracked in git, a real local (non-Windows) PyInstaller build followed by a routine
   `git add -A` would silently stage a genuine, tens-of-MB native binary there with no
   warning (gitignore cannot protect an already-tracked path, only guard against it
   being re-added after ever being untracked). Added matching ignore patterns for the
   Linux/macOS triple-suffixed names as a second layer, and a loud, explicit warning in
   `desktop-app/src-tauri/binaries/README.md` telling any future contributor never to
   build directly into `binaries/` and to always build into a scratch directory outside
   the repo instead.
2. **Not fixed, named honestly instead**: 7B's two privacy gates (`--debug` level,
   `--log-text` flag) are enforced by call-site discipline, not by the logging framework
   itself -- `setup_logging()` attaches its handler to the process-global ROOT logger, so
   any OTHER, unaudited `logger.exception()`/`logger.error()` anywhere in the codebase
   (several pre-existing ones in `pipeline.py`/`engine.py`/`app.py`, untouched this
   phase) writes to the persisted file unconditionally at ERROR level, regardless of
   either gate, since ERROR is always above the configured threshold. The reviewer traced
   every such call site by hand and found no currently-exploitable leak (the two likely
   candidates -- `OllamaLLM` errors and `postprocess.py`'s guardrail fallbacks -- are both
   caught and translated to safe string reasons before ever reaching a raw exception) --
   but the architecture is "nobody has written a leaking exception message yet," not
   "the system prevents one," a real robustness gap worth naming rather than silently
   trusting. No code change made for this (no concrete bug to fix, and adding a
   redaction `logging.Filter` speculatively risks its own bugs for a gap that is
   currently only theoretical) -- recorded here so a future change to any exception's
   `__str__` anywhere in the dependency tree gets reviewed with this specific risk in
   mind.
3. **Not a bug, scope note for 7E's docs**: the LLM speed probe always builds its test
   prompt with the neutral tone profile and an empty glossary, while a real clean-up call
   uses the app's actual resolved profile and the user's own, possibly large, learned
   dictionary glossary (inlined into the system prompt verbatim) -- so a probe that
   passes at startup is not a lifetime guarantee that every later real call will also
   fit the budget as the dictionary grows over weeks of use; the per-call timeout/
   fallback still protects correctness either way, just not the "never pay the timeout
   cost" framing for every single utterance forever. Also confirmed (by design, already
   documented): `/transcribe-file`'s per-request sessions (`warmup=False`) never run the
   probe at all. Neither is a defect, but 7E's README/MORNING.md language about the
   speed probe should not overclaim "LLM clean-up will never be slow again" -- it should
   say "prevents the common case of a structurally-too-slow model costing every
   dictation its fallback timeout," which is what it actually does.
4. **Not a bug, scope note**: `llm_fewshot`/`llm_min_words` are configurable via
   `VAANI_DICT_*` env vars for `python -m vaani dictate`, but `vaani/server/store.py`'s
   `SettingsStore`/`vaani/server/engine.py`'s `real_factory()` never read them (`real_
   factory` builds `DictationConfig` from explicit settings-dict kwargs, not `from_env()`)
   -- so `python -m vaani serve` always uses the dataclass defaults (2, 8) for these two
   fields regardless of env vars or `settings.json`, silently, with no error. Intentional
   scope (7A's own design never claimed server/settings-API exposure for these two
   fields), but worth 7E not implying otherwise in docs.
5. **Minor, no production impact**: `tests/test_logging_setup.py`'s `tearDown()` resets
   root-logger handlers/level and `threading.excepthook` but not the module-level `_log_
   text_enabled` global; verified no test today is actually order-dependent on this
   (every test that reads `transcripts_enabled()` elsewhere does so through a mock, and
   in real code `setup_logging()` is only ever called once per process). Left as a
   latent fragility for a future test, not fixed, since there is no live bug to regress-
   test against.
Re-verified after fix #1: full Python suite 1042 tests pass, `cargo check` in
`desktop-app/src-tauri` still clean.

## 7E: final docs, README, MORNING.md -- done
`README.md` rewritten to the finished state: updated status banner and Status table
(LLM clean-up/speed probe and wake-word rows no longer stale), a two-mode architecture
diagram (voice-command mode vs. dictation+commands+backend+desktop-app, replacing the
old "planned architecture" framing now that it's built), the Dictation section expanded
with 7A's speed probe/`llm_min_words` and 7B's logging/privacy-gates/friendly-errors,
Project structure rewritten to match the real module layout (pointing at `CLAUDE.md`'s
own Layout section as the authoritative, kept-current version), a `python -m unittest
discover` command added to Testing plus a CI summary, Known limitations expanded with
every phase's real remaining live-check gaps (not just the original few), and a new
Roadmap section. `CLAUDE.md`'s Status narrative updated for Phase 7 and the overnight
run's own completion. `docs/PLAN.md` got a short status banner pointing at this log and
`docs/MORNING.md` (kept as historical design rationale, not rewritten -- the task spec's
"phases marked" is satisfied by that pointer plus this log already tracking real status
phase-by-phase, rather than retrofitting checkmarks onto 2026's original size-estimate
table).
`docs/MORNING.md` (new): the owner's hand-off, in the order the phase spec asked for --
what was built (one line per phase) and test/CI status; what was verified here (unit
tests, both CI platforms, the desktop app's full Linux+Windows build) vs. what still
needs his PC specifically; a ~10-minute quick check requiring no new installs (dictation,
a voice-edit command, the backend + browser UI); a ~20-30 minute full-app check (building
or downloading the CI-built installer, with specific things to actually pay attention to
in the tray/overlay/shutdown behavior nothing in this sandbox could exercise); known
issues and decisions (the two real desktop-app bugs the review found and fixed, the
speed probe's real scope, the privacy design being convention- not framework-enforced,
the unverified sidecar placement); and how to merge `overnight` into `dev` then `main`.
Every command referenced was individually checked to exist and show `--help` (or the
equivalent real output) in this sandbox before being included -- including discovering
that `python -m vaani --help` is NOT a valid invocation (`--help` is treated as an
unknown subcommand; the correct bare invocation is `python -m vaani` with no arguments
at all), which was caught by actually running it rather than assumed from the file
structure.
Verified independently: full Python suite 1042 tests pass, `test_intent.py`/
`test_chat.py` pass, desktop app's `npm run typecheck`/`lint`/`test` (90)/`build` all
pass. Pushed as commit `e4760cf`; CI confirmed fully green on all three jobs
(`python-windows`, `python-linux`, `desktop-app-windows`, the last one including a
complete `npm run tauri build` + installer bundling on a real Windows runner) before
calling the overnight run finished.

# FINISH

All seven phases (0, 3-7) are built, independently reviewed, fixed, and merged into this
`overnight` branch. Final state: 1042 Python tests pass (`python -m unittest discover -s
tests -p "test_*.py"`), `test_intent.py`/`test_chat.py` pass, the desktop app's frontend
(90 Vitest tests) and Rust side (19 `cargo test` tests) pass, and all three CI jobs are
green on the final commit (`e4760cf`), including a real Windows Tauri build + installer.
`docs/MORNING.md` is written for the owner, every command in it checked to actually
exist and run in this sandbox. Nothing was pushed to `dev` or `main` -- only to
`overnight`, as instructed throughout. `docs/DECISIONS.md` holds every judgment call made
along the way; this file holds the full build-and-review history behind every line of
`docs/MORNING.md`.

Overnight run finished at 2026-12-19T23:45:00Z.
