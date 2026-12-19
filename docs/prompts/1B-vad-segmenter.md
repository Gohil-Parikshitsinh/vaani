# PART 1B: VAD and segmenter

Read docs/prompts/00-MASTER.md first. Its shared rules, git protocol, stop rules and definition of done apply.

## GOAL
Turn a stream of 32 ms audio frames into speech segments: open a segment when the user starts talking, close it
after a pause, keep a little audio before and after so words are not clipped, split very long speech, and flush
on hotkey release. Ship a real Silero VAD and a simple energy VAD behind the 1A `VAD` protocol.

## YOUR FILES (only these)
- vaani/dictation/vad.py
- vaani/dictation/segmenter.py
- tests/test_dictation_vad.py
- tests/test_dictation_segmenter.py

## vad.py
1. `find_silero_model() -> pathlib.Path`
   - Order: env var `VAANI_SILERO_PATH`; then the installed openwakeword package directory, searched for
     `silero_vad.onnx` (openWakeWord downloads it into its resources/models folder; locate the package with
     importlib.util.find_spec("openwakeword") WITHOUT importing openwakeword).
   - Not found: raise FileNotFoundError whose message says how to fix it (run Vaani once so openWakeWord downloads
     its models, or set VAANI_SILERO_PATH).
2. `SileroVAD(model_path: Path | None = None, threads: int = 1)` implementing VAD:
   - Import onnxruntime inside __init__. CPU provider only. intra/inter op threads = `threads`.
   - Silero ONNX models exist in two input signatures. Inspect `session.get_inputs()` at load time and support both:
     v4-style (`input`, `sr`, `h`, `c`; h and c shaped (2, 1, 64)) and v5-style (`input`, `state` (2, 1, 128),
     `sr`). For v5, follow the official wrapper: prepend the previous 64 samples of context to each 512-sample frame.
     Anything else: raise DictationError naming the inputs found.
   - `score(frame)`: accepts a 512-sample int16 array, converts to float32 in [-1, 1], runs the model, keeps the
     recurrent state (and v5 context) for the next call, returns a float in [0, 1]. Wrong frame length: ValueError.
   - `reset()`: zero the state and context (call between utterances).
3. `EnergyVAD(threshold_rms: float = 350.0, softness: float = 150.0)` implementing VAD:
   - Probability from frame RMS with a smooth logistic around the threshold; no model needed. Used as a fallback
     when Silero is missing and in tests. `reset()` is a no-op.

## segmenter.py
`Segmenter(vad: VAD, config: DictationConfig)` with:
- `push(frame) -> list[Segment]`: score the frame, update state, return any segments closed by this frame (usually
  empty, sometimes one, two after a forced split).
- `flush() -> list[Segment]`: hotkey released: close the open segment (with whatever trailing audio exists) and
  return it; a candidate start that never reached `min_speech_frames` is discarded.
- `reset()`: clear everything, reset the VAD, restart segment ids at 0 and the time base at 0.
- `speaking: bool` property (true while inside a segment). Optional `on_speaking(callback)` that is called with
  True/False exactly when `speaking` changes (the pipeline will turn this into SpeakingEvent).

Behavior (all durations converted with ms_to_frames; times come from the frame count, never from a wall clock):
- States: SILENCE -> SPEECH -> TRAILING -> back to SPEECH (speech resumed) or SILENCE (segment closed).
- Start: `min_speech_frames` consecutive frames with prob >= vad_on. The segment includes those frames plus up to
  `pre_pad_ms` of audio before them, taken from a ring buffer.
- Hysteresis: while in a segment, a frame with prob >= vad_off counts as speech (resets the silence counter); a frame
  below vad_off counts as silence. Close after `min_silence_ms` of consecutive silence.
- End padding: keep the first `post_pad_ms` of the trailing silence, drop the rest.
- `start_s`/`end_s`: seconds from the session start for the first and last sample in the segment (including pads).
- `speech_prob`: mean probability over the frames inside the segment that counted as speech.
- Max length: when a segment reaches `max_segment_s`, split it at the frame with the lowest probability within the
  last 1.0 s (ties: lowest RMS, then the latest frame). Emit the first part with forced_split=True; the remainder
  continues as the open segment (its id is the next id).
- Segment ids increase by 1 per emitted segment within a session.
- The audio of every segment is the exact concatenation of its frames (no resampling, no gaps, no overlap between
  consecutive segments).

## TESTS
tests/test_dictation_segmenter.py (FakeVAD probability scripts; no model):
- one phrase: correct count, start/end times, pre/post padding sample counts, speech_prob;
- two phrases separated by a pause longer than min_silence_ms -> two segments; shorter pause -> one segment;
- a 1-frame click above vad_on -> no segment; dips between vad_off and vad_on keep the segment open;
- very long speech -> forced split at the lowest-probability frame, forced_split flags, no lost or duplicated samples;
- flush mid-speech returns the segment; flush on a sub-threshold candidate returns nothing; flush twice is safe;
- reset restarts ids and time base; on_speaking fires exactly once per transition;
- property check: for random probability scripts (fixed seed) the total segment audio equals the frames that should
  be kept, and segments never overlap;
- config values from DictationConfig are honored (change min_silence_ms and see the effect).
tests/test_dictation_vad.py:
- EnergyVAD: silence -> low, loud tone -> high, monotonic in amplitude, values in [0, 1];
- find_silero_model: env var path wins; missing everything -> FileNotFoundError with the fix in the message;
- SileroVAD (skipUnless onnxruntime is importable AND a model is found): outputs in [0, 1], state persists between
  calls, reset() restores the first-call output for the same input, silence scores below 0.2, wrong frame length
  raises. Do NOT assert that a sine tone is speech (it is not).
- Sandbox: you may `pip install onnxruntime` (and openwakeword, then `openwakeword.utils.download_models()`) to run
  the Silero tests locally. If the model cannot be downloaded, keep the tests skipped and say so in the summary.

## NOT IN SCOPE
Transcription, cleaning, events wiring, threading, microphone capture. Do not change DictationConfig defaults.

## OWNER LIVE TEST
None required for 1B. Mention in your summary whether the real Silero tests ran or were skipped.
