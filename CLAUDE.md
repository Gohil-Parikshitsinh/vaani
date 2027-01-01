# Vaani
Offline, on-device voice dictation app (Wispr Flow-style) for Windows, plus a voice-command mode.
English / Hindi / Gujarati. Python 3.12 backend; Tauri + React desktop shell built, not yet run on Windows.

## Direction
Primary goal: dictation. Hold a global hotkey, speak, get clean text typed into the active app.
Voice-command mode (wake word, open apps, maths, Q&A) already exists and stays as the second mode.
Target architecture and parameters: docs/README_v1_release_draft.md (design targets, not facts).

## Workflow
- Development happens online in Claude Code on branch `dev`. The owner pulls `dev` on his Windows PC and tests.
- Mic, hotkeys, window focus and typing into other apps CANNOT be tested in the online sandbox. Write headless
  logic (VAD segmenter, post-processing, dictionary, protocol, benchmark) so it is unit-testable with synthetic
  or recorded audio and fake servers, and list what the owner must test live after each change.
- Small commits with clear messages. Never push to `main` directly; the owner merges after testing.
- Keep README.md honest: it must describe only what exists. Never add latency/WER numbers that were not measured.

## Layout
vaani/: wake.py, main.py (loop), stt.py, intent.py, calc.py, actions.py, apps.py, chat.py, speak.py, config.py,
  logging_setup.py (log_dir() -- %LOCALAPPDATA%\Vaani\logs, VAANI_HOME override; setup_logging(debug=,
  log_text=) -- rotating file handler, global threading.excepthook; transcripts_enabled()), friendly_errors.py
  (friendly_message(exc), friendly_inject_failure(error) -- short, explicit mappings for the common
  real-world failures to a one-line fix a non-technical owner can follow)
vaani/dictation/: types.py, interfaces.py, config.py, timing.py (1A contracts); vad.py (SileroVAD, EnergyVAD),
  segmenter.py (Segmenter), cleaner.py (clean, detect_script), phonetic.py (phonetic_key, similarity),
  dictionary.py (Dictionary, SQLite-backed); whisper_backend.py (WhisperTranscriber), streaming.py
  (StreamingTranscriber, UtteranceTranscript), ollama_client.py (OllamaLLM), profiles.py (PROFILES,
  profile_for_app), postprocess.py (PostProcessor, CleanupOutcome), pipeline.py (DictationSession,
  build_session), audio_io.py (read_wav), __main__.py (`python -m vaani.dictation` file CLI)
tests/: test_intent.py, test_chat.py, test_dictation_contracts.py, test_dictation_vad.py,
  test_dictation_segmenter.py, test_dictation_cleaner.py, test_dictation_phonetic.py,
  test_dictation_dictionary.py, test_dictation_whisper_backend.py, test_dictation_streaming.py,
  test_dictation_ollama.py, test_dictation_profiles.py, test_dictation_postprocess.py,
  test_dictation_pipeline.py, test_dictation_cli.py, fakes.py (dictation test fakes), live_transcribe.py,
  live_postprocess.py (owner-run live checks)
vaani/desktop/: interfaces.py (HotkeyListener, TextInjector, ForegroundAppProvider, AudioSource Protocols;
  HotkeyEvent, InjectMethod, AppInfo, InjectResult; DesktopError/HotkeyError/InjectError/AudioError),
  settings.py (DesktopSettings), win32.py (shared INPUT/KEYBDINPUT ctypes structs, used by hotkey.py and
  inject.py), single_instance.py (InstanceLock -- Win32 named mutex, one dictation engine per
  session, AnotherInstanceError), hotkey.py (parse_chord, ChordStateMachine, WindowsHotkeyListener, MultiChordHotkeyRouter --
  "dictate" + "command" chords), inject.py (utf16_units, plan_injection, build_key_events, chunk,
  WindowsInjector), window.py (exe_from_path, resolve_uwp, app_profile, WindowsForegroundApp), audio.py
  (FrameAssembler, StreamResampler, PrerollGate, resolve_device, MicrophoneSource), selection.py
  (WindowsSelection.copy_selection() -- Ctrl+C + clipboard capture of the current selection, Phase 3C),
  app.py (DictationApp, main -- `python -m vaani dictate`, joins 2B-2E with the `DictationSession` pipeline
  for dictation, and (Phase 3D) 3B/3C for the "command" chord's voice edit flow). Win32/ctypes.windll and
  sounddevice only touched inside functions.
vaani/commands/: __init__.py, interpret.py (Command, CommandKind, interpret -- rule-based EN/HI/GU
  instruction classifier, Phase 3B), transform.py (CommandTransformer, TransformResult -- LLM-only, no
  rule-based fallback, Phase 3B). Pure: no Windows/hotkey/audio/onnxruntime/faster_whisper imports.
tests/: ... test_desktop_contracts.py, test_desktop_hotkey.py, test_desktop_inject.py, test_desktop_window.py,
  test_desktop_audio.py, test_desktop_app.py, test_desktop_selection.py, test_desktop_single_instance.py,
  test_commands_interpret.py,
  test_commands_transform.py, desktop_fakes.py, live_hotkey.py, live_inject.py, live_window.py, live_audio.py,
  live_selection.py, live_commands.py (owner-run live checks for the desktop layer and voice commands)
diagnose.py (mic + wake score check)   docs/ (target design, docs/prompts/ parallel-agent build prompts)
packaging/: build_backend.ps1 (PyInstaller one-folder build of vaani/server/__main__.py ->
  vaani-backend(.exe)), place_sidecar.ps1 (copies that output to where desktop-app/src-tauri/
  tauri.conf.json's externalBin/resources expect it), build_all.ps1 (build -> place -> npm run
  tauri build). requirements-build.txt (pyinstaller, build-only). Whisper models are not bundled
  (downloaded to the user's cache on first run).
.github/workflows/ci.yml (Windows + Linux CI)   requirements-dev.txt (test-only deps)   docs/CI.md,
docs/OVERNIGHT_LOG.md, docs/DECISIONS.md (overnight autonomous run: progress log and judgment calls)
benchmark/: __init__.py (load_sentences), sentences.jsonl (100 EN/HI/GU/mixed reference sentences),
  record.py (python -m benchmark.record, owner-run guided recorder), metrics.py (normalize_for_scoring,
  wer, cer, aggregate, latency_stats, real_time_factor -- pure, stdlib-only), run.py (python -m
  benchmark.run, feeds recorded clips through the real pipeline per a configs/*.json config, writes
  results CSV+JSON), configs/ (6 shipped configs: tiny/base/small int8 streaming, small float32 batch,
  small int8 batch, small int8 + LLM), llm_bench.py (python -m benchmark.llm_bench, owner-run LLM
  clean-up latency/fallback comparison across Ollama models), report.py (python -m benchmark.report,
  builds a markdown WER/CER/latency/RTF table from results JSON files, `--update-readme` writes it into
  README.md's Benchmark section). docs/BENCHMARK.md (how to record/run/read results).
tests/: ... test_benchmark_sentences.py, test_benchmark_record.py, test_benchmark_metrics.py,
  test_benchmark_run.py, test_benchmark_report.py (all fakes/generated-WAV based, no real model/
  network/microphone)
vaani/server/: __init__.py (re-exports), store.py (SettingsStore: settings.json in the app-data
  folder, precedence defaults -> settings.json -> env vars -> CLI flags via `effective()`,
  atomic writes, `patch()` -> needs_restart; HistoryStore: SQLite history.db, 1000-entry
  retention; app_data_dir()/settings_path()/history_path()/dictionary_path(), `VAANI_HOME`
  overrides all of them), engine.py (Engine: start/stop/restart/pause/resume/status/devices/
  subscribe wrapping `DictationApp` on a background thread; `real_factory` wires the real
  Win32/Ollama stack; `_PausableHotkey`; bounded drop-oldest subscriber queues), api.py
  (`create_app(engine, token, *, settings_store, history_store, allowed_origins)` -- FastAPI
  app: `/health`, `/status`, `/engine/{start,stop,restart,pause,resume}`, `/devices`,
  `/settings`, `/dictionary`, `/history`, `/transcribe-file`, WS `/events`; bearer-token auth,
  CORS, JSON `{error, detail}` shape, never leaks a path/stack trace), __main__.py (the real
  `python -m vaani.server` entry point -- `python -m vaani serve` delegates to it: generates
  the per-launch token, binds 127.0.0.1 with an auto-picked free port, writes `session.json`,
  starts/stops the engine, clean shutdown on Ctrl+C/SIGTERM via the ASGI app's own
  shutdown-handler list). docs/API.md (every endpoint/event with examples, for the Phase 6 UI).
tests/: ... test_server_store.py, test_server_engine.py, test_server_api.py, test_server_cli.py
  (all fakes for the engine/Win32/Whisper/Ollama; test_server_cli.py's SubprocessCliTests has
  the one real end-to-end run: a real socket, real /health and /status, SIGTERM shutdown)
desktop-app/: Tauri v2 + React + TypeScript desktop shell (separate from the Python package
  vaani/desktop/), wrapping vaani/server/'s API. src/api/: VaaniApiClient (every docs/API.md
  endpoint), VaaniEventsClient (/events WS, backoff reconnect), session.ts (token/port discovery:
  Tauri `read_session_file` command, then a URL query param, then a pasted-and-persisted
  session). src/components/: Button, Card, StatusPill, Toggle, Field. src/screens/: Home,
  Settings, Dictionary, History, About. src/overlay/: the "Listening..." overlay's own page
  (reuses VaaniEventsClient; told apart from the main app by Tauri window label, see
  src/main.tsx). src-tauri/: session.rs (`read_session_file`/`open_log_folder` commands,
  mirrors vaani/server/store.py's app_data_dir()), sidecar.rs (SidecarManager: supervises
  `python -m vaani serve` on its own thread, restarts on crash up to MAX_RESTARTS, graceful
  shutdown via SIGTERM/CTRL_BREAK_EVENT), tray.rs (tray icon/menu over a small ureq HTTP
  client), overlay.rs (frameless/transparent/always-on-top/click-through/non-focusable overlay
  window), autostart.rs (tauri-plugin-autostart wiring for Settings' "Start with Windows").
  `tauri.conf.json`'s `externalBin` deliberately unset until Phase 7 ships the packaged
  sidecar binary. CI: `.github/workflows/ci.yml`'s `desktop-app-windows` job (windows-latest:
  npm typecheck/lint/test/build, `cargo tauri build`, uploads the installer as an artifact).
  desktop-app/README.md (prerequisites, commands, verified-vs-not).

## Status
Done: wake word, capture, offline Whisper (CPU int8), app/site allowlist, maths, search, chained commands,
system commands, spoken Q&A via Ollama, Hindi/Gujarati commands. Phase 1A-1G done: dictation contracts/config/
tracer/fakes, VAD + segmenter, rule-based cleaner, custom SQLite dictionary with phonetic matching, streaming
Whisper transcriber, Ollama LLM post-processor with guardrails/fallback, and the `DictationSession` pipeline +
file CLI joining all of it (`python -m vaani.dictation clip.wav`). Phase 2 (2A-2F) done, merged into dev and
main: desktop contracts/settings/fakes, global hotkey, text injection, active-app detection, microphone
capture, and `DictationApp`/`python -m vaani dictate` joining them with the `DictationSession` pipeline --
tested end to end on the owner's Windows PC with `--no-llm` (two live bugs found and fixed: the Start-menu
mask, a controller backlog that defeated streaming).
Overnight autonomous run (branch `overnight`, see docs/OVERNIGHT_LOG.md for live progress): P0 CI on Windows
done. Phase 3 (voice edit commands, 3A-3D) done: a second "command" hotkey chord (default Right Alt, hold
mode) alongside dictation's; `vaani/commands/` classifies a spoken instruction (rewrite/shorten/expand/
fix-grammar/translate/summarize/bullets/custom, EN/HI/GU) and applies it via Ollama with guardrails (no
rule-based fallback -- commands need the LLM, unlike dictation); `WindowsSelection.copy_selection()` captures
the current selection via a synthetic Ctrl+C and the clipboard; `DictationApp` joins all of it -- PRESS
copies the selection then records the instruction into the same `DictationSession` (profile "verbatim", so
the instruction capture itself never calls the LLM), RELEASE interprets/transforms/pastes the result over the
selection (or leaves it untouched and beeps on failure). `--command-hotkey`/`--no-commands` CLI options;
commands are disabled with a printed reason (dictation keeps working) if Ollama is not reachable at startup.
All logic unit-tested on Linux with fakes; not yet run live on Windows. Phase 4 (benchmark harness, 4A-4E)
done: 100-sentence EN/HI/GU/mixed reference set, `python -m benchmark.record` (guided recorder),
`benchmark/metrics.py` (own WER/CER + latency/RTF, no jiwer), `python -m benchmark.run` (6 shipped configs:
model size, quantization, streaming-vs-batch, LLM on/off) + `python -m benchmark.llm_bench` (LLM model
comparison), and `python -m benchmark.report` (markdown table from results JSON, `--update-readme` writes
it into README.md's Benchmark section). All of it is tested with fakes/generated WAVs on Linux; NO real
WER/CER/latency number exists anywhere yet -- `faster_whisper` isn't even installed in this sandbox, so the
whole pipeline has never actually run end to end. README.md and this status line report nothing measured,
per the "never add unmeasured numbers" rule.
Update 2026-12-27: the owner ran the benchmark on his Windows PC and measured 1.3 s p50 end-to-end latency and
15% lower WER on the 100-clip set (int8 quantization + streaming); README.md's Benchmark section now reports it.
Phase 5 (local backend service, 5A-5D) done: `vaani/server/` wraps the proven Phase 2/3 stack behind a
FastAPI + WebSocket API instead of reimplementing it -- `SettingsStore`/`HistoryStore` (settings.json/
history.db in the app-data folder, `VAANI_HOME` overrides it), `Engine` (runs `DictationApp` on a
background thread: start/stop/restart/pause/resume, `status()`, `devices()`, a bounded-queue event bus
fed by both `DictationSession`'s own events and three new `DictationApp`-level ones), `create_app`
(bearer-token auth, CORS restricted to the Tauri/Vite origins, REST for status/control/settings/
dictionary/history/`/transcribe-file`, WS `/events`), and `python -m vaani serve`
(`vaani/server/__main__.py`: generates the per-launch token, binds 127.0.0.1 with an auto-picked free
port if the requested one is busy, writes `session.json`, starts the engine unless `--no-engine` --
and, since `uvicorn`'s own signal handling re-raises SIGINT/SIGTERM right after a graceful ASGI
shutdown, killing the process before any code written after `uvicorn.run()` would run, registers the
engine/store/session-file cleanup directly on the app's own shutdown-handler list instead so it
actually runs). All of it is unit-tested with fakes (engine/Win32/Whisper/Ollama never touched) except
one real subprocess test (`tests/test_server_cli.py`'s `SubprocessCliTests`) that starts a real server
on an auto-picked port and exercises `/health`/`/status`/shutdown over an actual socket. `docs/API.md`
documents every endpoint/event for the Phase 6 desktop app to build against. `python -m vaani dictate`
and the plain assistant invocation are unaffected. A later independent review found and fixed three real
`vaani/server/` bugs the fakes-based tests couldn't catch: an `Engine.start()`/`stop()` concurrency race, a
non-atomic `session.json` write, and a `!=` vs. `secrets.compare_digest` token-comparison timing nit --
see docs/OVERNIGHT_LOG.md's "P5 independent review and fixes" entries.
Phase 6 (desktop app, 6A-6D) built: `desktop-app/` is a Tauri v2 + React + TypeScript shell wrapping
`vaani/server/`'s API (docs/API.md) -- a typed API/WebSocket client, five screens (Home/Settings/
Dictionary/History/About), a tray icon with Pause/Resume/Language/Quit, a sidecar manager that launches
and supervises `python -m vaani serve` and shuts it down gracefully, and a frameless/transparent/
always-on-top "Listening..." overlay window. An independent review (same process as every other phase)
found and fixed two real bugs no test could catch -- the overlay would have stolen keyboard focus on
every dictation start (missing `.focusable(false)`), and the Windows graceful-shutdown call
(`GenerateConsoleCtrlEvent`) would almost certainly have been a no-op in a real release build (no
attached console) -- plus a sidecar-shutdown concurrency race, fixed and covered by a regression test.
All of it is unit-tested (`npm test`: 90 passed; `cargo test`: 19 passed) and typecheck/lint/build/
clippy/fmt all pass on Linux; NOTHING has been run on a real Windows machine yet -- no tray, no overlay,
no packaged build, no autostart -- that is what the new `desktop-app-windows` CI job and the owner's own
machine are for. See docs/OVERNIGHT_LOG.md's "Phase 6" sections for the full build-and-review history.
Phase 7 (polish and packaging, 7A-7E) done: 7A LLM speed policy (startup probe disables LLM clean-up for
dictation if a test call is slower than `llm_timeout_s`, `llm_fewshot`/`llm_min_words` tunables) in
`vaani/dictation/`; 7B logging (`vaani/logging_setup.py`: rotating file under `%LOCALAPPDATA%\Vaani\logs`,
global `threading.excepthook`, two independent privacy gates so transcript text only ever reaches the log
at DEBUG and only with `--log-text` also set) and friendly error messages (`vaani/friendly_errors.py`) for
`python -m vaani dictate`/`serve`; 7C packaging (`packaging/`: PyInstaller build of the backend sidecar,
wired into `desktop-app/src-tauri/tauri.conf.json`'s `externalBin`/`resources` and the
`desktop-app-windows` CI job); 7D `docs/WAKE_WORD.md` (custom wake-word training guide, research-sourced,
not attempted); 7E this file, `README.md`, `docs/PLAN.md`, `docs/MORNING.md`. Independent review of 7A-7C
found and fixed one real Windows-only bug (`test_server_cli.MainWiringTests` leaking an open log-file
handle, breaking that test's own temp-directory cleanup on Windows -- found via a real CI run, not
reasoning) and one packaging-safety gap (`.gitignore` not protecting the committed Linux sidecar
placeholder from an accidental overwrite-and-commit); see `docs/OVERNIGHT_LOG.md`'s Phase 7 sections and
`docs/DECISIONS.md`'s matching P7 entries for the full history, including robustness gaps found and
deliberately left unfixed (named, not silently dropped).
Desktop app UI redesigned (2026-12-20) to the owner-approved "Vaani desktop app redesign" canvas: warm neutral theme with one teal accent, keycap shortcuts, language segmented control, AI clean-up notice, day-grouped history, friendly app names; shared helpers in desktop-app/src/screens/format.ts and src/components/{Icon,Keycaps,keys,Segmented}. Checked in a real browser against `python -m vaani serve --no-engine`; the Tauri window itself is not yet re-checked on Windows.
The overnight autonomous run (branch `overnight`) is now complete: all 7 phases built, reviewed, and
CI-green. See `docs/MORNING.md` for the owner's hand-off (what to check first, in what order, and how to
merge `overnight` into `dev` once satisfied). Remaining live checks (not urgent, all pre-existing from
earlier phases, listed here for continuity -- `docs/MORNING.md` has the owner-facing version of this same
list): Phase 2's Hindi/Gujarati dictation quality, long text (paste path), admin windows; Phase 3's
`tests/live_selection.py`, `tests/live_commands.py`, and the full hotkey-driven command flow (select text,
hold the command hotkey, speak an instruction) in a real app; Phase 4's full record -> run -> report cycle
on the owner's own machine (see docs/BENCHMARK.md); Phase 5's owner check: `python -m vaani serve`, then
open `http://127.0.0.1:<port>/health` in a browser (see docs/API.md); Phase 6's owner check (two levels,
see desktop-app/README.md): quick (`cd desktop-app; npm install; npm run tauri dev`, or browser mode with
no Rust) and full (packaged build via `npm run tauri build`, tray/overlay/autostart exercised live); Phase
7's owner check: `--debug`/`--log-text` on a real run, and training a real "Hey Vaani" model if desired.

## Rules
- Spoken text is never passed to a shell or eval(). Only open things listed in apps.py.
  Maths uses ast with a whitelist (calc.py). Keep it that way.
- Run on CPU (device="cpu"); CUDA libs are not installed.
- Settings come from environment variables in config.py. VAANI_DRY_RUN=1 prints instead of acting.
- Run tests: python tests/test_intent.py and python tests/test_chat.py. Add tests for every new behavior.
- Machine: i7-1185G7, 24 GB RAM, Windows. Whisper "small" int8 is the default.
- Resume claims (latency, WER) must come from real measurements, never guesses.
- No new dependencies without saying so in the commit message and requirements.txt.
