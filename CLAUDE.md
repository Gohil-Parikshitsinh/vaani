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
  dictionary.py (Dictionary, SQLite-backed)
tests/: test_intent.py, test_chat.py, test_dictation_contracts.py, test_dictation_vad.py,
  test_dictation_segmenter.py, test_dictation_cleaner.py, test_dictation_phonetic.py,
  test_dictation_dictionary.py, fakes.py (dictation test fakes)
diagnose.py (mic + wake score check)   docs/ (target design, docs/prompts/ parallel-agent build prompts)

## Status
Done: wake word, capture, offline Whisper (CPU int8), app/site allowlist, maths, search, chained commands,
system commands, spoken Q&A via Ollama, Hindi/Gujarati commands. Phase 1A-1D done: dictation contracts/config/
tracer/fakes, VAD + segmenter, rule-based cleaner, custom SQLite dictionary with phonetic matching.
Next: 1E (streaming transcriber) and 1F (LLM post-processor), then 1G (pipeline + file CLI); see docs/PLAN.md
and docs/PHASE1.md. Update this status after each phase.

## Rules
- Spoken text is never passed to a shell or eval(). Only open things listed in apps.py.
  Maths uses ast with a whitelist (calc.py). Keep it that way.
- Run on CPU (device="cpu"); CUDA libs are not installed.
- Settings come from environment variables in config.py. VAANI_DRY_RUN=1 prints instead of acting.
- Run tests: python tests/test_intent.py and python tests/test_chat.py. Add tests for every new behavior.
- Machine: i7-1185G7, 24 GB RAM, Windows. Whisper "small" int8 is the default.
- Resume claims (latency, WER) must come from real measurements, never guesses.
- No new dependencies without saying so in the commit message and requirements.txt.
