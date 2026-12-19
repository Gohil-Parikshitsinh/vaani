# PART 1E: Streaming transcriber

Read docs/prompts/10-MASTER-1E-1F.md first (it points to the shared rules in 00-MASTER.md).

## GOAL
Transcribe each speech segment as soon as the segmenter closes it, in the background, while the user is still
talking, so that when the hotkey is released only the last segment is left to wait for. Keep names and style
consistent across segments, keep one language per utterance, and drop Whisper's hallucinations.

## YOUR FILES (only these)
- vaani/dictation/streaming.py
- vaani/dictation/whisper_backend.py
- tests/test_dictation_streaming.py
- tests/test_dictation_whisper_backend.py
- tests/live_transcribe.py

## whisper_backend.py
`WhisperTranscriber(model_size="small", *, compute_type="int8", device="cpu", beam_size=1, cpu_threads=0)`
implementing the Transcriber protocol.
- Import faster_whisper inside __init__ (lazy). device is always "cpu" by default (CUDA is not installed on the
  owner's PC). Load the model once.
- `transcribe(audio, *, prompt=None, language=None) -> Transcript`: int16 -> float32 /32768; call
  `model.transcribe(audio, language=language, initial_prompt=prompt, beam_size=beam_size, temperature=0.0,
  condition_on_previous_text=False, vad_filter=False, without_timestamps=True)` (the segmenter already did VAD);
  join segment texts; avg_logprob = duration-weighted mean of segment avg_logprob; no_speech_prob = max over
  segments; language = info.language. segment_id=-1 (the caller replaces it).
- `warmup()`: transcribe 1 s of silence once so the first real call does not pay the load cost.
- `models_available() -> bool` static helper for skip decisions (true only if faster_whisper imports).
- Never download anything at import time.

## streaming.py
`UtteranceTranscript` (frozen dataclass): text, language, transcripts: list[Transcript] (accepted, in order),
dropped: list[tuple[int, str]] (segment id, reason), stt_wait_ms: float (time from finish() being called until the
last result was ready: the latency that matters), total_stt_ms: float.

`StreamingTranscriber(transcriber, *, config: DictationConfig, prompt_terms: Callable[[], list[str]] | None = None,
on_partial: Callable[[Transcript], None] | None = None, clock=time.perf_counter, max_prompt_chars=600)`
- One background worker thread and a FIFO queue, so results stay in segment order and audio capture is never
  blocked. The worker is started lazily and stopped by `close()` (also a context manager).
- `start(language: str | None = None)`: begin a new utterance: clear context, results and language lock.
  Language precedence: argument, then config.language, then auto-detect.
- `submit(segment)`: non-blocking enqueue. Calling submit before start() or after finish() raises DictationError.
- `finish(timeout_s: float | None = None) -> UtteranceTranscript`: wait for every queued segment, then return.
  On timeout, return what is ready and record the rest in `dropped` with reason "timeout".
- Prompt for each call: "Glossary: <terms>." from prompt_terms() (if given) followed by the last
  config.context_chars characters of accepted text, trimmed from the left to max_prompt_chars total. The first
  segment of an utterance gets only the glossary.
- Language lock: if no language is fixed, the first accepted segment's detected language is locked and passed to
  every later call in that utterance. Normalize: "ur" -> "hi" (Whisper often labels Hindi as Urdu). If the result is
  not in {"en","hi","gu"}, choose from the script of the text via detect_script (devanagari -> "hi",
  gujarati -> "gu", otherwise "en").
- Hallucination filter, applied per segment, in order (record the reason when dropping):
  1. "too_short": segment.duration_s < 0.3;
  2. "no_speech": no_speech_prob > 0.6 and avg_logprob < -1.0 (when both are present);
  3. "empty": text empty or punctuation-only after stripping;
  4. "phantom": normalized text is in a phantom list ("thank you", "thanks for watching", "thank you for
     watching", "please subscribe", "subscribe", "you", "bye", "धन्यवाद", "सब्सक्राइब करें", "આભાર") AND
     (segment.speech_prob < 0.7 or segment.duration_s < 1.5);
  5. "repeat": identical (casefolded) to the previous accepted text;
  6. "loop": the same token repeated 5+ times in a row: collapse the run to one occurrence and keep the segment
     (record as a note, not a drop) unless nothing else remains, then drop.
- Transcriber exceptions: record ("error: <type>: <msg>") in dropped, keep the worker alive, continue.
- on_partial is called from the worker thread, in order, once per accepted transcript (with the real segment_id).
- Joining: accepted texts joined with single spaces; no cleaning (that is 1C/1F).
- Timing: per-segment duration measured around transcribe(); stt_wait_ms from finish() start to the last result.

## TESTS
tests/test_dictation_streaming.py (FakeTranscriber, FakeClock where useful, real threads):
- order is preserved even when earlier segments are slower (callable script with per-call delays);
- finish() waits for queued work; submit before start / after finish raises; start() resets everything; close() is
  idempotent and stops the thread;
- prompt: glossary only on the first segment; context carry-over afterwards; trimming to max_prompt_chars and
  context_chars; no glossary when prompt_terms is None;
- language: argument > config > detection; lock after first segment (later calls receive it); "ur" -> "hi";
  unknown language falls back by script;
- every filter rule, including the phantom rule NOT dropping a long, confident "thank you";
- loop collapse keeps the useful part;
- transcriber exception recorded and later segments still processed;
- on_partial called once per accepted segment, in order, with correct segment ids;
- finish(timeout_s) records unfinished segments as "timeout";
- stt_wait_ms reflects only the work remaining after finish() (simulate with delays).
tests/test_dictation_whisper_backend.py:
- import of whisper_backend does not import faster_whisper (subprocess sys.modules check);
- with a fake faster_whisper module injected into sys.modules: arguments passed to model.transcribe (temperature 0,
  vad_filter False, condition_on_previous_text False, initial_prompt, language, beam_size, device "cpu"),
  int16 -> float32 scaling, logprob/no_speech aggregation, segment joining.
- real model test only when env VAANI_TEST_WHISPER=1 (skip otherwise).

## tests/live_transcribe.py (owner runs on Windows)
`python tests/live_transcribe.py path\to\file.wav [--lang hi] [--model small]`: reads a 16 kHz mono WAV (stdlib
`wave`; resample by simple linear interpolation if the rate differs, and say so), runs it through EnergyVAD or
SileroVAD (Silero when available) + Segmenter + StreamingTranscriber + WhisperTranscriber, and prints each segment
(start-end, text, dropped reasons), the final joined text, detected language, model load time, total transcription
time and real-time factor. `--help` must work without loading models.

## NOT IN SCOPE
Cleaning text, the LLM, dictionary writes (only prompt_terms is read), microphone, hotkeys, events wiring (1G).

## OWNER LIVE TEST
Record two or three short WAVs on the phone (English, Hindi, Gujarati), convert or save them as WAV, and run the
live script. Your summary must state the exact command and what successful output looks like.
