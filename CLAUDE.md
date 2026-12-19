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
  inject.py), hotkey.py (parse_chord, ChordStateMachine, WindowsHotkeyListener), inject.py (utf16_units,
  plan_injection, build_key_events, chunk, WindowsInjector), window.py (exe_from_path, resolve_uwp,
  app_profile, WindowsForegroundApp), audio.py (FrameAssembler, StreamResampler, PrerollGate,
  resolve_device, MicrophoneSource), app.py (DictationApp, main -- `python -m vaani dictate`, joins 2B-2E with
  the `DictationSession` pipeline). Win32/ctypes.windll and sounddevice only touched inside functions.
tests/: ... test_desktop_contracts.py, test_desktop_hotkey.py, test_desktop_inject.py, test_desktop_window.py,
  test_desktop_audio.py, test_desktop_app.py, desktop_fakes.py, live_hotkey.py, live_inject.py, live_window.py,
  live_audio.py (owner-run live checks for the desktop layer)
diagnose.py (mic + wake score check)   docs/ (target design, docs/prompts/ parallel-agent build prompts)

## Status
Done: wake word, capture, offline Whisper (CPU int8), app/site allowlist, maths, search, chained commands,
system commands, spoken Q&A via Ollama, Hindi/Gujarati commands. Phase 1A-1G done: dictation contracts/config/
tracer/fakes, VAD + segmenter, rule-based cleaner, custom SQLite dictionary with phonetic matching, streaming
Whisper transcriber, Ollama LLM post-processor with guardrails/fallback, and the `DictationSession` pipeline +
file CLI joining all of it (`python -m vaani.dictation clip.wav`). Phase 2A-2E done on branch `phase2`:
desktop contracts/settings/fakes, global hotkey (chord state machine + Win32 keyboard hook), text injection
(SendInput typing + clipboard paste), active-app detection (foreground window + elevation), microphone
capture (frame assembler + resampler + pre-roll gate) -- all logic unit-tested on Linux; the Win32/hardware
layers are untested live (owner's PC only). Phase 2F done: `DictationApp`/`python -m vaani dictate` joins
2B-2E with the `DictationSession` pipeline (one controller thread owns the session and audio reads; hotkey
press/release/cancel -> capture -> transcribe -> clean up -> inject, with per-stage timings printed and
repeated audio errors stopping the app safely) -- fully unit-tested on Linux with fakes; the end-to-end app has
not yet been run on Windows. Phase 2 done, live tests pending.
Next: owner runs the Phase 2 live-test scripts and `python -m vaani dictate` itself (see docs/PHASE2.md for the
exact checklist and what success looks like), then merge `phase2` into `dev`. Also still pending from Phase 1
-- `python -m vaani.dictation clip.wav --lang hi --realtime` (with and without `--no-llm`) on a real recorded
clip, and `tests/live_postprocess.py` with Ollama running (median llm_ms + fallback count, tunes the 1.5s
timeout default) if not already done. Update this status after each phase.

## Rules
- Spoken text is never passed to a shell or eval(). Only open things listed in apps.py.
  Maths uses ast with a whitelist (calc.py). Keep it that way.
- Run on CPU (device="cpu"); CUDA libs are not installed.
- Settings come from environment variables in config.py. VAANI_DRY_RUN=1 prints instead of acting.
- Run tests: python tests/test_intent.py and python tests/test_chat.py. Add tests for every new behavior.
- Machine: i7-1185G7, 24 GB RAM, Windows. Whisper "small" int8 is the default.
- Resume claims (latency, WER) must come from real measurements, never guesses.
- No new dependencies without saying so in the commit message and requirements.txt.
