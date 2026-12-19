# Phase 1: Dictation core (headless)

Everything here runs without a microphone, hotkey or other app, so all of it is built and tested online.
Package: `vaani/dictation/`. No new pip dependencies: onnxruntime and the Silero VAD model already come with
openWakeWord; fuzzy matching uses the standard library. 1B now imports onnxruntime directly (lazily, inside
`SileroVAD` only), so it was added explicitly to requirements.txt -- it was never a new install.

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

## 1B VAD segmenter (M) -- done
`vad.py`, `segmenter.py`
- `SileroVAD`: loads `silero_vad.onnx` through onnxruntime and keeps its recurrent state between frames;
  returns a speech probability per 32 ms frame. Supports both v4 (`input`/`sr`/`h`/`c`) and v5
  (`input`/`state`/`sr`) Silero ONNX input signatures, detected from the model's own input list.
  `EnergyVAD` is a model-free RMS/logistic fallback. `find_silero_model()` locates the ONNX file via
  `VAANI_SILERO_PATH` or the installed openwakeword package.
- `Segmenter`: a state machine, SILENCE -> SPEECH -> TRAILING -> SILENCE.
  - Starts speech when probability >= `on` (0.5) for a couple of frames (stops clicks from triggering).
  - Ends a segment after `min_silence_ms` (about 500 ms) below `off` (0.35).
  - Keeps a ring buffer so ~200 ms before speech start is included (word onsets are not clipped) and pads the end.
  - Force-splits speech longer than `max_segment_s` (about 12 s) at the quietest recent frame.
  - `flush()` closes the open segment when the hotkey is released.
- Tests: 14 VAD tests + 14 segmenter tests, probability-script based (no model needed) for the segmenter;
  all 5 real-Silero tests ran (not skipped) since onnxruntime + a bundled model were available via
  `pip install openwakeword`.
- Deviations (agent's judgment calls): `flush()` packages whatever trailing audio exists literally, without
  trimming to `post_pad_ms` (a hard stop is not the same as a VAD-detected close, where post-padding is
  trimmed); `on_speaking` is a registration method `segmenter.on_speaking(callback)`, matching the spec's
  phrasing ("optional on_speaking(callback)") rather than a constructor argument.
- Note for 1E: `Segmenter.push()` can return more than one segment per call under repeated forced splits;
  the streaming transcriber must handle a list, not assume at most one.

## 1C Rule-based cleaner (M) -- done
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
- Tests: 40-row golden table (15 EN, 10 HI-Devanagari, 5 romanized-HI, 10 GU) plus `detect_script`, verbatim
  profile, and required-property tests (idempotence, digit/URL/e-mail preservation, empty input, speed bound).
- Deviations/judgment calls: filler/punctuation/correction-marker phrase tables apply regardless of
  `language` (the phrase sets don't overlap across languages) -- `language` only picks `।` vs `.` for final
  punctuation; bare integers (no comma/decimal/unit) are not placeholder-protected, since step 3 needs to see
  plain digits for value-correction matching (the "digits preserved" property still holds, nothing mutates
  digit runs); value-correction number-words cover 1-12 (EN) / 1-10 (HI/GU) plus time forms, not general
  dates (no worked example in the spec); repeated-word allowlist is limited to the spec's named examples
  (had, that, is, very, bye, so, no); "so"/"I mean" at a sentence start is stripped unconditionally per the
  spec's wording, so it can occasionally eat a meaningful "So be it." -- documented, not a bug.
- Important finding for 1D/1F (and anyone else matching Indic text): Python's `\b` regex boundary does not
  work with Devanagari/Gujarati combining vowel signs and anusvara (Unicode category Mn, not `\w`), so a
  plain `\b` after words like "बजे" or "એટલે" silently fails to match. `cleaner.py` works around this with a
  custom boundary helper (`_b()`) against the whole Devanagari+Gujarati block.
- Known limitations carried into 1F's fallback path: sentence-start casing can mis-capitalize compound
  tokens not covered by `_protect` (e.g. "Node.js" -> "Node.Js"); narrow date/number-word coverage above.

## 1D Dictionary (M) -- done
`phonetic.py`, `dictionary.py`
- SQLite tables `terms` (term, language, phonetic key, source manual/learned, seen count, last used) and
  `candidates` (words seen but not yet promoted), plus a `meta` table with `schema_version`.
- `phonetic_key`: simplified sound-alike code for Latin text plus a consonant-skeleton key for Devanagari and
  Gujarati (Gujarati mapped to Devanagari via the fixed +0x180 code-point offset), so "Parikshit" /
  "Parikshith" / "परीक्षित" / "પરીક્ષિત" match. Reduced to a fixed point (loops until stable) rather than one
  pass, since a single pass is not idempotent (vowel-dropping can create a new digraph adjacency).
- `match(text)`: finds near-miss words/n-grams (up to 3 tokens, difflib similarity + phonetic key) and
  replaces them with dictionary spellings above a confidence threshold; URLs/e-mails/numbers are never
  touched; a small built-in common-words list is never replaced.
- `prompt_terms(n)`: ranks by `seen_count * 0.5 ** (days_since_last_used / 30)`, manual-never-used terms get
  a base score of 1; used for Whisper prompt biasing later.
- `learn(final_text)`: finds capitalized mid-sentence Latin words and letter+digit tokens, promotes a
  candidate to a term after `promote_after` sightings; Devanagari/Gujarati words are not auto-learned (no
  casing signal) -- manual add only.
- Tests: 21 phonetic tests (all spec example equalities/inequalities) + 42 dictionary tests (add/remove/
  persistence/match/learn/prompt_terms decay/concurrent access from several threads).
- Phonetic edge cases for the owner to judge against real names: "Shubham" vs "Subham" do NOT key the same
  (kept "sh" as its own unit rather than merging with plain "s"); Devanagari nukta letters (ड़/ढ़) fall back to
  their non-nukta base consonant (ड/ढ), untested against real names.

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
