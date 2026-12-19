# Vaani
Offline, on-device voice dictation app (Wispr Flow-style) for Windows, plus a voice-command mode.
English / Hindi / Gujarati. Python 3.12 backend; Tauri + React desktop shell planned.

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
vaani/: wake.py, main.py (loop), stt.py, intent.py, calc.py, actions.py, apps.py, chat.py, speak.py, config.py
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
  inject.py), hotkey.py (parse_chord, ChordStateMachine, WindowsHotkeyListener, MultiChordHotkeyRouter --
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
  test_desktop_audio.py, test_desktop_app.py, test_desktop_selection.py, test_commands_interpret.py,
  test_commands_transform.py, desktop_fakes.py, live_hotkey.py, live_inject.py, live_window.py, live_audio.py,
  live_selection.py, live_commands.py (owner-run live checks for the desktop layer and voice commands)
diagnose.py (mic + wake score check)   docs/ (target design, docs/prompts/ parallel-agent build prompts)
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
per the "never add unmeasured numbers" rule. Next: P5 backend, P6 desktop app, P7 polish, in that order --
see docs/prompts/30-OVERNIGHT-MASTER.md and docs/PLAN.md. Remaining live checks (not urgent): Phase 2's
Hindi/Gujarati dictation quality, long text (paste path), admin windows; Phase 3's `tests/live_selection.py`,
`tests/live_commands.py`, and the full hotkey-driven command flow (select text, hold the command hotkey,
speak an instruction) in a real app; Phase 4's full record -> run -> report cycle on the owner's own machine
(see docs/BENCHMARK.md). Update this status after each phase.

## Rules
- Spoken text is never passed to a shell or eval(). Only open things listed in apps.py.
  Maths uses ast with a whitelist (calc.py). Keep it that way.
- Run on CPU (device="cpu"); CUDA libs are not installed.
- Settings come from environment variables in config.py. VAANI_DRY_RUN=1 prints instead of acting.
- Run tests: python tests/test_intent.py and python tests/test_chat.py. Add tests for every new behavior.
- Machine: i7-1185G7, 24 GB RAM, Windows. Whisper "small" int8 is the default.
- Resume claims (latency, WER) must come from real measurements, never guesses.
- No new dependencies without saying so in the commit message and requirements.txt.
