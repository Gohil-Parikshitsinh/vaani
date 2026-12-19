# PART 1G: Dictation pipeline and file CLI

Single agent (no parallel work). Read docs/prompts/00-MASTER.md for SHARED RULES, GIT PROTOCOL, STOP AND ASK and
DEFINITION OF DONE; they apply except where this file says otherwise. Branch: `dev`.

## ROLE & GOAL
You are a senior Python engineer on Vaani, an offline Wispr Flow-style dictation app for Windows (English, Hindi,
Gujarati). Join the finished Phase 1 parts into one `DictationSession` that the Phase 2 desktop app will drive
(hotkey press -> feed microphone frames -> release -> final text), plus a command-line tool that runs a WAV file
through the whole pipeline. Also fix one cleaner bug found in the owner's live run.

## READ FIRST
CLAUDE.md, docs/PLAN.md, docs/PHASE1.md (all deviations and the "Pending from the owner's first live run" section),
and the code you integrate (do not re-implement any of it):
- types.py (Segment, Transcript, CleanupPath, Result, SpeakingEvent, PartialEvent, FinalEvent, ErrorEvent,
  frames_from_audio, FRAME_SAMPLES), config.py (DictationConfig.from_env), timing.py (Tracer, SPEECH_END, STT_DONE,
  CLEANUP_DONE), interfaces.py
- vad.py (SileroVAD, EnergyVAD, find_silero_model), segmenter.py (Segmenter: push() may return several segments,
  flush(), reset(), on_speaking())
- whisper_backend.py (WhisperTranscriber, warmup, models_available), streaming.py (StreamingTranscriber: long-lived,
  start/submit/finish/close, on_partial runs on its worker thread; UtteranceTranscript with stt_wait_ms)
- postprocess.py (PostProcessor.process -> CleanupOutcome), profiles.py (PROFILES, profile_for_app),
  ollama_client.py (OllamaLLM.available/warmup), dictionary.py (Dictionary.match/record_use/learn/prompt_terms)
- tests/fakes.py and tests/live_transcribe.py (it already contains a WAV reader you should reuse, see below)

## TARGET & SCOPE
Create:
- vaani/dictation/pipeline.py        DictationSession + build_session()
- vaani/dictation/audio_io.py        WAV reading/resampling shared by the CLI and live scripts
- vaani/dictation/__main__.py        `python -m vaani.dictation`
- tests/test_dictation_pipeline.py
- tests/test_dictation_cli.py
Edit only:
- tests/live_transcribe.py: replace its private WAV reader with an import from audio_io.py (no behavior change)
- vaani/dictation/cleaner.py + tests/test_dictation_cleaner.py: the question-mark fix below
- vaani/dictation/__init__.py: export DictationSession, build_session, read_wav
- CLAUDE.md (Layout + Status), docs/PHASE1.md (mark 1G done, deviations, remove the fixed pending item)
Do NOT modify: any other file in vaani/dictation/, vaani/ outside vaani/dictation/ (including vaani/__main__.py:
`python -m vaani dictate` belongs to Phase 2), README.md, requirements.txt, tests/fakes.py, other tests,
DictationConfig defaults (the LLM timeout is tuned later from the owner's measurements).

## pipeline.py
`DictationSession(*, vad, transcriber, postprocessor, config, dictionary=None, on_event=None,
clock=time.perf_counter)`: one long-lived object; it creates ONE Segmenter and ONE StreamingTranscriber and reuses
them for every utterance.
- `begin(*, language=None, profile="neutral" | Profile, app: str | None = None)`: start an utterance.
  If `app` (an exe name) is given and profile was left at default, use profile_for_app(app). Reset the segmenter
  (and VAD state), call streaming.start(language), start a Tracer. Calling begin while active -> DictationError.
- `feed(frame)`: 512-sample int16 frame -> segmenter.push -> submit every returned segment. Before begin -> error.
- `end(timeout_s=None) -> Result`: mark SPEECH_END; segmenter.flush() and submit; streaming.finish(timeout_s)
  -> mark STT_DONE; postprocessor.process(utterance.text, language=utterance.language, profile) -> mark
  CLEANUP_DONE; if the final text is non-empty, dictionary.record_use(terms that appear in it) and
  dictionary.learn(final_text, language). Build Result(raw_text, final_text, language, path, timings_ms, segments,
  fallback_reason) where timings_ms = tracer.report() plus "stt_wait_ms", "total_stt_ms" and "llm_ms" (when
  present). Emit FinalEvent and return the Result.
- `cancel()`: drop the current utterance (finish streaming, discard results, no learning, no events except
  SpeakingEvent(False) if speaking). Safe to call when idle.
- `close()`: close the streaming worker and the dictionary; idempotent; context manager.
- `active` property.
- Events (via on_event, never required): SpeakingEvent on every segmenter speaking change, PartialEvent per accepted
  segment (from StreamingTranscriber's on_partial, i.e. on its worker thread: document this), FinalEvent at end,
  ErrorEvent for unexpected failures. Exceptions raised inside on_event are caught and logged, never propagated.
- Failure policy: transcriber and LLM failures are already absorbed by 1E/1F. Any other unexpected exception during
  end(): emit ErrorEvent(code="pipeline_error", message), return a Result with empty final text, path NONE and
  fallback_reason "error: <type>", and leave the session reusable (not active). Programming errors such as wrong
  state (begin twice, feed before begin) still raise DictationError.
- Thread safety: begin/feed/end/cancel are called from one thread (the app's audio thread); guard state with a lock
  so a cancel from another thread is safe.

`build_session(config=None, *, whisper_model="small", use_llm=True, llm_model=None, warmup=False, on_event=None,
log=print) -> DictationSession`: the real factory used by the CLI and later by Phase 2.
- config defaults to DictationConfig.from_env().
- VAD: SileroVAD if find_silero_model() works, otherwise EnergyVAD with a logged warning.
- Transcriber: WhisperTranscriber(whisper_model, device "cpu", int8, beam_size=config.beam_size).
- LLM: OllamaLLM(llm_model or config.llm_model) only if use_llm and config.llm_enabled and available(); otherwise
  None with a logged reason ("Ollama not running", "disabled").
- Dictionary(config.dictionary_path, promote_after=config.promote_after).
- warmup=True: whisper warmup() and OllamaLLM warmup(), logging the time of each.
- Heavy imports stay inside this function (importing pipeline.py must not import faster_whisper/onnxruntime).

## audio_io.py
`read_wav(path) -> np.ndarray` (int16 mono 16 kHz): stdlib `wave`; downmix stereo; convert 8/16/24/32-bit PCM;
linear-interpolation resample to 16 kHz with a logged note; clear ValueError for unsupported files (e.g. MP3,
float WAV: say "convert to 16-bit PCM WAV"). Move the logic from tests/live_transcribe.py here instead of duplicating it.

## __main__.py: `python -m vaani.dictation`
`python -m vaani.dictation FILE.wav [--lang en|hi|gu] [--profile neutral|formal|casual|verbatim] [--app EXE]
[--no-llm] [--model small] [--llm-model NAME] [--llm-timeout SECONDS] [--realtime] [--json]`
- Builds a session with build_session (CLI options override config via dataclasses.replace), warms up, then
  feeds the file frame by frame inside begin()/end().
- `--realtime`: paces frames at 32 ms each (injectable sleep for tests) to simulate someone speaking live. Without
  it the file is fed instantly, which queues every segment at the end; print a note that latency figures are only
  representative with --realtime.
- Output: each partial as it arrives, then raw text, final text, language, path, fallback reason, and a timing table
  (speech_end->stt_done, cleanup, stt_wait_ms, total). `--json` prints the Result.to_dict() instead.
- Exit code 0 on success, 2 on bad input, 1 on unexpected error. `--help` must not import heavy modules.

## Cleaner fix (owned by 1G)
Dictated questions currently end with ".". When no final punctuation was spoken, end a sentence with "?" if it starts
with a question word: en what/when/where/who/whom/whose/why/how/which/is/are/am/was/were/do/does/did/can/could/
will/would/should/shall/may/have/has; hi क्या/कब/कहाँ/कहां/कौन/क्यों/कैसे/कितना/कितने; romanized kya/kab/kahan/
kaun/kyun/kyon/kaise/kitna; gu શું/ક્યારે/ક્યાં/કોણ/કેમ/કેવી/કેટલું/કેટલા. Only sentence-initial question words
count (conservative: Hindi and Gujarati often put the question word mid-sentence, and the LLM path handles those).
Never change punctuation the user spoke or
that is already present, and keep the existing idempotence and entity properties. Golden cases to add:
"what time is the meeting tomorrow" -> "What time is the meeting tomorrow?"; "तुम कब आओगे" stays a statement ending
"." (question word not sentence-initial, accepted limitation, document it); "क्या तुम कल आओगे" ->
"क्या तुम कल आओगे?"; "તમે કાલે ક્યારે આવશો" (not initial) -> ends "."; "ક્યારે આવશો" -> "ક્યારે આવશો?";
"how to fix this, i mean the bug" -> ends "?"; "is it done. send it" -> "Is it done. Send it." (spoken full stop kept).
Also run sentence-level: in multi-sentence text only the affected sentence gets "?".

## TESTS
tests/test_dictation_pipeline.py (FakeVAD with per-frame probability scripts, FakeTranscriber, FakeLLM,
in-memory Dictionary, FakeClock):
- full utterance: event order (speaking True, partials, speaking False, final), Result fields, timings keys;
- two utterances on one session reuse the same StreamingTranscriber (no new thread per utterance);
- profile from `app` (e.g. code.exe -> verbatim, LLM not called); explicit profile wins over app;
- LLM fallback reason surfaces in Result; no LLM (None) -> path RULES;
- dictionary: replacements applied, record_use and learn called exactly once per non-empty utterance, never on
  cancel or empty text;
- cancel mid-utterance discards everything and the session is reusable;
- state errors (begin twice, feed/end before begin); close idempotent;
- an on_event callback that raises does not break the session;
- unexpected exception in postprocessing -> ErrorEvent + empty Result, session reusable;
- silence-only utterance -> empty final text, path NONE, no learning.
tests/test_dictation_cli.py:
- `--help` in a subprocess does not import faster_whisper/onnxruntime/sounddevice;
- read_wav: 16 kHz mono, 44.1 kHz stereo (resampled/downmixed), 8-bit, 24-bit, invalid file error message;
- main() end to end on a generated WAV (tone + silence) with build_session patched to return a fake-backed session:
  text output, --json output, --realtime pacing (injected sleep called once per frame), exit codes.
- tests/test_dictation_cleaner.py: the new golden cases; existing cases still pass.

## STOP AND ASK
Besides the master rules: stop if integrating requires changing a Phase 1A-1F module's behavior or signature
(report what and why instead), or if the question-word rule conflicts with existing golden cases.

## DEFINITION OF DONE
- `python -m unittest discover -s tests -p "test_*.py"` all pass (report the total and the skipped count) and
  `python tests/test_intent.py` passes.
- `python -m vaani.dictation --help` works; `python -I -m py_compile` on new files passes.
- No heavy imports at `import vaani.dictation` (subprocess check).
- One commit "Phase 1G: dictation pipeline, file CLI and question-mark fix" on `dev` with the session's
  Co-Authored-By trailer; pushed (or pushed to the session's own branch, reporting its name).
- Summary under 200 words: files, tests, deviations, risks for Phase 2, and the owner's live-check commands:
  `python -m vaani.dictation clip.wav --lang hi --realtime` (with and without `--no-llm`) and what success looks like.
