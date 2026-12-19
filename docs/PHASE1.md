# Phase 1: Dictation core (headless)

Everything here runs without a microphone, hotkey or other app, so all of it is built and tested online.
Package: `vaani/dictation/`. No new pip dependencies: onnxruntime and the Silero VAD model already come with
openWakeWord; fuzzy matching uses the standard library.

## Order

```
1A Contracts ──┬──> 1B Segmenter ──────┐
               ├──> 1C Rule cleaner ───┼──> 1E Streaming transcriber ─┐
               └──> 1D Dictionary ─────┼──> 1F LLM post-processor ────┼──> 1G Pipeline + file CLI
                                       └──────────────────────────────┘
```
- Serial first: 1A (everything depends on its interfaces).
- Parallel: 1B, 1C, 1D are independent of each other.
- Then parallel: 1E (needs 1B) and 1F (needs 1C for fallback, 1D for terms).
- Last: 1G joins everything.

## 1A Contracts and timing (S) -- done
`types.py`, `interfaces.py`, `config.py`, `timing.py`, `tests/fakes.py`, `tests/test_dictation_contracts.py`
- Data types: `Segment` (audio, start/end time, speech probability), `Transcript` (text, language, segment
  id), `CleanupPath`, `Result` (raw text, final text, which cleaner ran, timings), plus frozen event types
  (`SpeakingEvent`, `PartialEvent`, `FinalEvent`, `ErrorEvent`) for the future WebSocket server.
- Interfaces (Python Protocols): `VAD.score(frame) -> float`, `Transcriber.transcribe(audio, prompt, lang)`,
  `LLM.complete(messages, schema, timeout)`. Real and fake versions plug into the same slots.
- `DictationConfig`: frozen dataclass with every Phase 1 tunable and `VAANI_DICT_*` env overrides.
- `Tracer`: records a timestamp per stage (`speech_end`, `stt_done`, `cleanup_done`, `inject_done`) and
  reports per-stage and total milliseconds. This is where the latency numbers come from later.
- Tests: tracer arithmetic, type validation, config defaults/overrides/validation, fakes satisfy their
  Protocols, no heavy-dependency imports at package import time.
- Deviation from this sketch: no standalone `Frame` type. A frame is just a 512-sample int16 `np.ndarray`;
  `frames_from_audio()` in `types.py` slices one out of raw audio. Functionally equivalent, fewer types.

## 1B VAD segmenter (M)
`vad.py`, `segmenter.py`
- `SileroVAD`: loads `silero_vad.onnx` through onnxruntime and keeps its recurrent state between frames;
  returns a speech probability per 32 ms frame.
- `Segmenter`: a state machine, SILENCE -> SPEECH -> TRAILING -> SILENCE.
  - Starts speech when probability >= `on` (0.5) for a couple of frames (stops clicks from triggering).
  - Ends a segment after `min_silence_ms` (about 500 ms) below `off` (0.35).
  - Keeps a ring buffer so ~200 ms before speech start is included (word onsets are not clipped) and pads the end.
  - Force-splits speech longer than `max_segment_s` (about 12 s) at the quietest recent frame.
  - `flush()` closes the open segment when the hotkey is released.
- Tests: feed made-up probability sequences (no model needed): one phrase, two phrases with a pause,
  a click, a very long phrase, release mid-speech. One test runs the real ONNX model on generated tone/noise.

## 1C Rule-based cleaner (M)
`cleaner.py`
- Deterministic, instant, always available; it is also the fallback when the LLM fails.
- Steps, per language (en / hi / gu, plus romanized Hindi):
  1. Filler removal: "um", "uh", "like", "you know", "मतलब", "अच्छा तो", "એટલે" (only standalone fillers,
     not when the word is meaningful).
  2. Self-correction markers: "five, no, six" / "five, I mean six" / "पांच, नहीं नहीं छह" -> keep the
     correction, drop the corrected part (simple, conservative rules; the LLM handles harder cases).
  3. Spoken punctuation: "comma", "full stop", "new line", "question mark", "पूर्णविराम".
  4. Repeated words ("the the"), spacing, capitalization of sentence starts (Latin only), final punctuation
     (`.` for English, `।` for Hindi when the user chooses it).
- Tests: a golden table of input -> expected output for each language, plus "must not change" cases.

## 1D Dictionary (M)
`dictionary.py`
- SQLite tables `dictionary` (term, language, phonetic key, source manual/learned, seen count, last used)
  and `candidates` (words seen but not yet promoted).
- Phonetic key: simplified sound-alike code for Latin text plus a consonant-skeleton key for Devanagari and
  Gujarati, so "Parikshit" / "Parikshith" / "परीक्षित" can match.
- `match(text)`: finds near-miss words (edit distance via difflib + phonetic key) and replaces them with
  dictionary spellings, only above a confidence threshold.
- `prompt_terms(n)`: the most relevant terms, used to bias Whisper's initial prompt.
- `learn(final_text)`: counts capitalized / unknown words; promotes a candidate after it appears N times;
  manual add/correct promotes immediately.
- Tests: in-memory SQLite: add/remove, promotion, fuzzy match, no false replacement of normal words.

## 1E Streaming transcriber (M) , needs 1A, 1B
`streaming.py`
- Receives segments as the segmenter closes them and transcribes each one immediately, while the user keeps
  talking, so only the last segment is waiting when the hotkey is released.
- Prompt = dictionary terms + the last ~200 characters already transcribed (keeps style and names consistent).
- Language lock: detect on the first segment of an utterance (or use the configured language), reuse it after.
- Hallucination filter: drop segments that are too short, or whose text is a known phantom ("thank you for
  watching", "subscribe") with low confidence; drop exact repeats of the previous segment.
- Decoding: temperature 0, no fallback loop, beam size from settings.
- Tests: fake transcriber returning scripted text: ordering, prompt carry-over, language lock, phantom filtering.

## 1F LLM post-processor (M) , needs 1A, 1C, 1D
`postprocess.py`, `profiles.py`
- Calls Ollama with a JSON schema `{"text": string}`, temperature 0, a short system prompt per tone profile
  (formal / casual / verbatim / neutral) and the dictionary terms to preserve.
- Guardrails, in order; any failure means "use the rule-based cleaner output instead":
  1. Timeout budget (e.g. 1500 ms).
  2. Invalid JSON or empty text.
  3. Length ratio outside 0.5x-1.5x of the rule-cleaned input.
  4. A number, URL, e-mail or dictionary term from the input is missing in the output.
  5. Script change (Gujarati input coming back in Latin, unless translation was requested).
- `verbatim` profile (code editors, terminals) skips the LLM entirely.
- Result records which path was used, so the benchmark can measure how often the fallback fires.
- Tests: fake Ollama server returning good output, slow output, wrong numbers, wrong length, broken JSON.

## 1G Pipeline and file CLI (S-M) , needs everything
`pipeline.py`, `__main__` entry
- `DictationSession`: frames -> segmenter -> streaming transcriber -> on release: join text -> rule cleaner ->
  LLM post-processor -> dictionary match/learn -> `Result` with timings. Emits events (`speaking`, `partial`,
  `final`) that the later WebSocket server will forward unchanged.
- `python -m vaani.dictation file.wav [--lang hi] [--profile casual]`: runs a recorded file through the whole
  pipeline, as if a hotkey had been held for its length, and prints raw text, final text and per-stage timings.
- Tests: end to end with fake VAD/transcriber/LLM; one real run on a generated WAV to check wiring.
- Owner can already try this on his PC with WAV files recorded on his phone, before Phase 2 adds the hotkey.

## Done when
All tests pass; `python -m vaani.dictation` works on a WAV; no new dependencies; CLAUDE.md status updated.
