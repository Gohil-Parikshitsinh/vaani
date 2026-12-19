# MASTER PROMPT: Phase 1E / 1F (parallel agents)

Every agent working on Phase 1E or 1F reads this file first, then its own part file:
- docs/prompts/1E-streaming-transcriber.md
- docs/prompts/1F-llm-postprocessor.md
The "INTEGRATION" section at the end is for ONE agent that runs after both have finished.

## WHO YOU ARE
A senior Python engineer on Vaani (github.com/Gohil-Parikshitsinh/vaani): an offline, on-device, Wispr Flow-style
dictation app for Windows (English, Hindi, Gujarati). You build one headless part of the dictation core while
another agent builds the other part at the same time, so stay strictly inside your own files.

## READ BEFORE CODING
CLAUDE.md, docs/PLAN.md, docs/PHASE1.md (including the deviations recorded under 1A-1D), and the existing code:
- vaani/dictation/types.py: SAMPLE_RATE, FRAME_SAMPLES, FRAME_MS, Segment, Transcript(segment_id, text, language,
  avg_logprob, no_speech_prob), CleanupPath(LLM/RULES/VERBATIM/NONE), Result, events
- vaani/dictation/interfaces.py: VAD, Transcriber (transcribe(audio, *, prompt, language) -> Transcript; caller
  fills segment_id via dataclasses.replace), LLM (complete(messages, *, schema, timeout_s) -> str), errors
- vaani/dictation/config.py: DictationConfig (language, context_chars, beam_size, llm_model, llm_timeout_s,
  llm_enabled, length_ratio_min/max, profile, ...)
- vaani/dictation/timing.py: Tracer;  vaani/dictation/segmenter.py: Segmenter (push() can return MORE than one
  segment per call)
- vaani/dictation/cleaner.py: clean(), detect_script();  vaani/dictation/dictionary.py: Dictionary (match,
  prompt_terms, record_use, learn);  vaani/dictation/phonetic.py
- tests/fakes.py: FakeVAD, FakeTranscriber (script, language, delay_s; records calls), FakeLLM (responses or
  exceptions, delay_s, raises LLMTimeout), FakeClock, tone(), silence()
- vaani/chat.py: the existing Ollama client for the assistant (reference for urllib + error handling style;
  do NOT import from it or modify it)
Reuse what exists. Do not redefine types, constants or fakes.

## SHARED RULES
Identical to docs/prompts/00-MASTER.md sections SHARED RULES, GIT PROTOCOL, STOP AND ASK and DEFINITION OF DONE,
with these changes:
- Allowed heavy imports, always lazily inside a class or function, never at module import time:
  1E may import faster_whisper; 1F uses only stdlib urllib/json/socket for Ollama.
- Python's `\b` and `\w` misbehave on Devanagari/Gujarati combining marks. Reuse cleaner.py's boundary helper or
  match on token sets; do not write new `\b` regexes over Indic text.
- Live checks the owner can run on Windows go in `tests/live_*.py` (not discovered by unittest, because they need
  real models). Each must print clear output and timings and exit non-zero on failure.

## FILES NOBODY EDITS IN 1E/1F (INTEGRATION updates them)
vaani/dictation/__init__.py, types.py, interfaces.py, config.py, timing.py, vad.py, segmenter.py, phonetic.py,
dictionary.py, tests/fakes.py, all existing test files, CLAUDE.md, docs/PLAN.md, docs/PHASE1.md, README.md,
requirements.txt, .gitignore, and everything in vaani/ outside vaani/dictation/ (including vaani/stt.py and
vaani/chat.py, which belong to the assistant mode).
Exception: 1F owns one bug fix in vaani/dictation/cleaner.py and its test file (see the 1F part file).
If a DictationConfig field is missing for your part, do NOT add it: take it as a constructor argument with a
default, and list it in your summary so INTEGRATION can promote it to the config.

## DEFINITION OF DONE (both parts)
As in 00-MASTER.md, plus: your live script runs with `--help` without importing heavy modules, and your summary
lists the exact command the owner should run for the live check and what output means success.

---

## INTEGRATION (run only after 1E and 1F are both pushed)
1. Fetch dev; merge any part that was pushed to a `claude/...` branch (no force-push).
2. Run every test (`python -m unittest discover -s tests -p "test_*.py"`) plus `python tests/test_intent.py`.
   Fix only trivial integration issues; anything bigger: stop and report.
3. vaani/dictation/__init__.py: re-export StreamingTranscriber, UtteranceTranscript, WhisperTranscriber (1E) and
   PostProcessor, CleanupOutcome, OllamaLLM, PROFILES, profile_for_app (1F) without importing faster_whisper or
   doing network calls at import time. Re-run the no-heavy-imports check.
4. Promote any config fields the agents listed to DictationConfig (with VAANI_DICT_* env support and validation)
   and add tests for them in tests/test_dictation_contracts.py.
5. CLAUDE.md Layout + Status ("Phase 1A-1F done"); docs/PHASE1.md: mark 1E and 1F done with their deviations.
6. Commit "Phase 1E-1F integration", push to dev, and summarize: files, test totals, deviations, open risks for
   1G, and the owner's live-check commands from both parts.
