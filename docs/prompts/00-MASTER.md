# MASTER PROMPT: Phase 1B / 1C / 1D (parallel agents)

Every agent working on Phase 1B, 1C or 1D reads this file first, then its own part file:
- docs/prompts/1B-vad-segmenter.md
- docs/prompts/1C-rule-cleaner.md
- docs/prompts/1D-dictionary.md
Section "INTEGRATION" at the end is for ONE agent that runs after all three have finished.

## WHO YOU ARE
A senior Python engineer on Vaani (github.com/Gohil-Parikshitsinh/vaani): an offline, on-device, Wispr Flow-style
dictation app for Windows (English, Hindi, Gujarati). You build one headless part of the dictation core. Two other
agents build the other parts at the same time, so you must stay strictly inside your own files.

## READ BEFORE CODING
CLAUDE.md, docs/PLAN.md, docs/PHASE1.md, and the Phase 1A code you build on:
- vaani/dictation/types.py: SAMPLE_RATE=16000, FRAME_SAMPLES=512, FRAME_MS=32, Segment(id, audio int16 1-D,
  start_s, end_s, speech_prob, forced_split), Transcript, CleanupPath, Result, events, frames_from_audio()
- vaani/dictation/interfaces.py: VAD (score(frame)->float, reset()), Transcriber, LLM, DictationError/LLMError/LLMTimeout
- vaani/dictation/config.py: DictationConfig (vad_on, vad_off, min_speech_frames, min_silence_ms, pre_pad_ms,
  post_pad_ms, max_segment_s, language, dictionary_path, promote_after, ...), ms_to_frames()
- vaani/dictation/timing.py: Tracer
- tests/fakes.py: FakeVAD(probs), FakeTranscriber, FakeLLM, FakeClock, tone(), silence()
Reuse these. Do not redefine types, constants or fakes that already exist.

## SHARED RULES (all parts)
- Python 3.12 target, `from __future__ import annotations`, full type hints, short docstrings explaining WHY.
- Dependencies: stdlib + numpy only, except 1B may use onnxruntime (imported lazily inside the class, never at
  module import time). No other new packages. Do not edit requirements.txt (integration does that).
- Importing `vaani.dictation` must stay free of onnxruntime / faster_whisper / sounddevice / openwakeword / network.
- Tests: unittest, no network, no microphone. Tests that need a real model file must `skipUnless` it is available
  and say so in the skip reason.
- No shell, eval or exec on any text. Pure functions where possible; inject clocks/time for determinism.
- Comments and identifiers in English; Hindi/Gujarati only inside data tables and test strings.

## FILES NOBODY EDITS IN 1B/1C/1D (shared; INTEGRATION updates them)
vaani/dictation/__init__.py, vaani/dictation/types.py, interfaces.py, config.py, timing.py, tests/fakes.py,
CLAUDE.md, docs/PLAN.md, docs/PHASE1.md, README.md, requirements.txt, .gitignore, and everything in vaani/ outside
vaani/dictation/. If you think one of these must change, STOP and ask (say exactly what and why).
Need an extra test helper? Put it inside your own test file.

## GIT PROTOCOL (parallel-safe)
1. `git fetch origin dev && git checkout dev && git pull --rebase origin dev` before starting.
2. Run the existing tests first and record the result:
   `python -m unittest tests.test_dictation_contracts tests.test_chat` and `python tests/test_intent.py`.
3. Commit only your own files. Before pushing: `git pull --rebase origin dev` (other agents may have pushed;
   with disjoint files this rebase is clean), re-run your tests, then `git push origin dev`.
4. If the rebase conflicts, or the session only allows pushing to its own `claude/...` branch: push to that
   branch instead, and report the branch name in your summary. Never force-push. Never touch `main`.
5. One commit for the part, message "Phase 1X: <title>", with the session's required Co-Authored-By trailer.
   Remove __pycache__ folders by literal path before committing.

## STOP AND ASK (do not guess) IF
- existing tests fail before your change; - your part file conflicts with the 1A code or docs/PHASE1.md;
- you need a new dependency or a change to a shared file; - a behavior in your part file is ambiguous enough that
  two reasonable readings give different results; - push or permissions fail.

## DEFINITION OF DONE (all parts)
- `python -I -m py_compile` on your new files passes.
- Your new test module(s) pass: `python -m unittest <module> -v`.
- Existing tests still pass (contracts, chat, intent).
- `git diff --name-only origin/dev...HEAD` lists only your part's files.
- Final summary, under 200 words: (a) files added, one line each; (b) test counts and results, including skipped
  tests and why; (c) deviations from the part file and why; (d) branch pushed to; (e) risks or open questions;
  (f) what, if anything, the owner must test live on Windows.

---

## INTEGRATION (run only after 1B, 1C and 1D are all pushed)
1. Fetch dev; merge any part that was pushed to a `claude/...` branch (no force-push).
2. Run every test: all `tests/test_dictation_*.py` modules plus test_chat and test_intent. Fix only trivial
   integration issues (imports, names); anything bigger: stop and report.
3. vaani/dictation/__init__.py: re-export the public API of 1B (SileroVAD, EnergyVAD, Segmenter,
   find_silero_model), 1C (clean, detect_script) and 1D (Dictionary, phonetic_key) without importing onnxruntime
   at import time.
4. requirements.txt: add `onnxruntime` (it was already installed through openWakeWord; 1B now uses it directly).
   Say so in the commit message.
5. CLAUDE.md: Layout lines for the new files; Status "Phase 1A-1D done". docs/PHASE1.md: mark 1B, 1C, 1D done and
   copy each agent's deviations under its section.
6. Verify the no-heavy-imports check still passes, commit "Phase 1B-1D integration", push to dev, and summarize
   (files, test totals, deviations collected, open risks for 1E/1F).
