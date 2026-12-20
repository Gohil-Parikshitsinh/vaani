# Vaani build plan

**Status: all phases below (1-7) are built and unit-tested.** See `docs/OVERNIGHT_LOG.md` for the
phase-by-phase build/review log of the overnight run (Phases 0, 3-7) and `docs/MORNING.md` for the owner's
hand-off -- what still needs a live check, in what order. This file is kept as the original design
rationale/decision record; the "Phase N" headings below are historical plan, not a live status board.

Goal: a Wispr Flow-style, fully on-device dictation app (English / Hindi / Gujarati) with a voice-command mode.
Target design and parameters: docs/README_v1_release_draft.md (design targets, not facts).
Phase 1 breakdown: docs/PHASE1.md. Phase 2 breakdown: docs/PHASE2.md (branch `phase2`).

Working method: I build online on branch `dev`; the owner pulls and tests on Windows. Everything that does not need a
real microphone, hotkey or foreign window is written behind interfaces and unit-tested with fakes, so the owner
only tests what genuinely needs his machine. Sizes: S = under a day, M = 1-3 days, L = 3+ days of focused work.

## Core engineering decisions

| Problem | Decision |
|---|---|
| Whisper is not a streaming model | Segment-level streaming: VAD closes a segment, transcribe it immediately, carry the previous text as prompt context, lock language per utterance |
| VAD | Silero ONNX model via onnxruntime (no torch); hysteresis state machine with pre/post padding. Segmenter takes injected per-frame probabilities, so it is testable without a model |
| Hallucinations on silence/noise | Never send non-speech to Whisper; filter known phantom phrases; temperature 0, no fallback loop |
| LLM must not change meaning | JSON-schema output, length-ratio and entity checks (numbers, URLs, e-mails, dictionary terms), timeout, deterministic rule-based fallback. Dictation never blocks on the LLM |
| Hindi/Gujarati accuracy | Measure first (benchmark), then tune: model size, initial prompt/hotwords from the dictionary, language forcing. No claims before numbers |
| Typing into any app | Windows `SendInput` with Unicode for short text, clipboard paste (save/restore) for long text; foreground-process detection for tone profile |
| Dependencies | Interfaces for hotkey, injector, VAD, transcriber, LLM, so each can be faked in tests and swapped for the Rust equivalents later |
| Architecture | Phase A: single Python process (fast to ship and test). Phase B: same logic behind FastAPI + WebSocket, with Tauri as the shell |

## Phase 1: Dictation core, headless (L) , tested online
Package `vaani/dictation/`:
1. `segmenter.py`: ring buffer + VAD hysteresis segmenter (frames in, speech segments out).
2. `streaming.py`: segment-level streaming transcriber: context carry-over, language lock, hallucination filter, per-stage timings.
3. `cleaner.py`: rule-based clean-up per language: filler removal, capitalization, punctuation, spoken-punctuation commands, simple self-correction markers.
4. `postprocess.py`: Ollama JSON-schema clean-up + guardrails + fallback to `cleaner`; tone profiles.
5. `dictionary.py`: SQLite store, fuzzy/phonetic matcher, prompt/hotword biasing, promotion rule for learned terms.
6. `pipeline.py`: orchestrates the above and emits events with latency timings.
Tests: synthetic frame streams for the segmenter, fake transcriber/LLM for the rest, golden examples for the cleaner
(EN/HI/GU), guardrail rejection cases, dictionary promotion and fuzzy-match cases.
Owner tests: nothing yet.

## Phase 2: First live dictation on Windows (M) , owner tests
1. `hotkey.py`: hold-to-talk global hotkey (interface + Windows implementation).
2. `inject.py`: Unicode `SendInput`, clipboard-paste fallback with restore; `window.py`: foreground app detection.
3. `python -m vaani dictate`: hold hotkey, speak, text appears in the active app; per-stage latency printed.
Owner tests: Notepad, Chrome, WhatsApp Web, VS Code; Hindi and Gujarati text; long text; admin windows (expected to fail, must fail gracefully).

## Phase 3: Voice edit commands (S-M) , mostly online
`commands.py`: rewrite / translate / summarize on selected text: copy selection (restore clipboard), classify the spoken
instruction with a schema-constrained LLM call, paste result; unknown instruction leaves text untouched.
Owner tests: select text in a real app and run the three commands.

## Phase 4: Benchmark harness (M) , online build, owner records clips
1. `benchmark/record.py`: guided recorder (shows a sentence, records the clip, saves WAV + manifest) for 100 clips: 25 EN, 25 HI, 25 GU, 25 mixed.
2. `benchmark/run.py`: configs (fp32 / int8 / int8+streaming / +post-processing), WER and CER via jiwer with Indic-aware normalization (NFC, digit mapping), latency p50/p95, real-time factor, memory; writes CSV + markdown table.
Owner: records the clips (about 30-40 minutes), runs the benchmark, shares the numbers. Only these numbers go in the README and resume.

## Phase 5: Backend service (M) , tested online
`vaani/server/`: FastAPI app, `/ws` audio + events protocol, REST for dictionary/settings/history, per-launch token,
localhost-only bind, SQLite history, health endpoint. Tests use a scripted fake audio client against the app.
Owner tests: start the server, connect with a small test client.

## Phase 6: Desktop app (L) , written online, built and tested by owner
`desktop/`: Tauri (Rust shell: microphone capture, global shortcut, `SendInput`, foreground-window detection, backend
sidecar management) and React UI (tray, settings, dictionary editor, history, live status). The Python hotkey/injector
from Phase 2 stays as the fallback and as the reference implementation.
Risk: needs the Rust and Node toolchains; compile errors may only show on the owner's PC.

## Phase 7: Polish and release (M)
Custom "Hey Vaani" wake word (openWakeWord training), error handling and logging, installer/packaging, final README
with measured numbers only, replace README.md with the release draft once everything in it is true.

## Order and dependencies
1 -> 2 (first usable dictation) -> 3 -> 4 (first real numbers) -> 5 -> 6 -> 7. Phase 4 can run in parallel with 3.
After each phase: commit on `dev`, update CLAUDE.md status, list exactly what the owner must test.

## Definition of done per phase
Tests pass; no new unmeasured claims in the README; CLAUDE.md status updated; owner's live-test checklist written.

Overnight build prompts (Phases 0, 3-7): docs/prompts/30-OVERNIGHT-MASTER.md and docs/prompts/P*.md.
