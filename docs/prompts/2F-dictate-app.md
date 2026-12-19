# PART 2F: `python -m vaani dictate`

Read docs/prompts/20-MASTER-PHASE2.md first. Single agent; runs after the 2B-2E INTEGRATION is pushed.

## GOAL
The first usable dictation app: run `python -m vaani dictate`, hold Ctrl+Win anywhere, speak, release, and clean
text appears at the cursor. Every dictation prints its latency per stage.

## YOUR FILES
- vaani/desktop/app.py
- vaani/__main__.py (route subcommands; see below)
- tests/test_desktop_app.py
Plus: CLAUDE.md (Layout + Status "Phase 2 done, live tests pending"), docs/PHASE2.md (mark 2F done), and README.md:
ONLY the Status table row for dictation mode ("Done, Windows; live testing in progress") and a short "Dictation"
usage section with the command. No latency or accuracy numbers.

## vaani/__main__.py
`python -m vaani` keeps starting the existing wake-word assistant exactly as today. `python -m vaani dictate [options]`
starts the dictation app. Unknown subcommand -> usage message, exit 2. Do not change vaani/main.py.

## app.py: `DictationApp`
Constructor takes interfaces, not concrete classes, so tests use fakes:
`DictationApp(session: DictationSession, hotkey: HotkeyListener, audio: AudioSource, injector: TextInjector,
foreground: ForegroundAppProvider, settings: DesktopSettings, *, beeper=None, log=print, clock=time.perf_counter)`.
- Threads: the hotkey listener thread only puts HotkeyEvents on a queue; ONE controller thread owns the session and
  the audio reads, so DictationSession is only ever called from one thread.
- PRESS: app = foreground.current(); session.begin(app=app.exe); audio.start_capture(); start beep; state DICTATING;
  the controller loop then reads frames (audio.read(0.05)) and feeds them to the session.
- RELEASE: audio.stop_capture() after draining frames already captured; stop beep; result = session.end();
  if result.final_text: injector.inject(result.final_text, app=app); log a one-line summary plus a timing table
  (stt_wait_ms, cleanup, inject ms, total from release to text on screen), the path (llm/rules/verbatim) and any
  fallback reason; CLIPBOARD_ONLY or FAILED -> error beep and a clear message ("Admin window: text copied, press
  Ctrl+V").
- CANCEL (tap or Esc): stop capture, session.cancel(), cancel beep, nothing injected.
- A new PRESS while still finishing the previous utterance is ignored with a log line (no overlap).
- Errors in one dictation (AudioError, InjectError, unexpected) are logged and the app keeps running; repeated audio
  errors (3 in a row) stop the app with a message.
- `run()` blocks until Ctrl+C / stop(); `stop()` closes hotkey, audio and session cleanly.
- Beeper: default uses winsound (stdlib, Windows only, played on a background thread so it never delays capture);
  disabled by settings.beeps or on non-Windows.

`main(argv)`: options `--hotkey`, `--mode hold|toggle`, `--mic`, `--lang en|hi|gu`, `--no-llm`, `--model small`,
`--llm-model`, `--llm-timeout`, `--no-beeps`. Builds DesktopSettings (CLI over env), session via build_session(...,
warmup=True), WindowsHotkeyListener, MicrophoneSource (opened once), WindowsInjector, WindowsForegroundApp; prints
the hotkey, mic name, Whisper model, whether the LLM is available, and "Ready: hold Ctrl+Win and speak". On
non-Windows prints that the desktop app is Windows-only and exits 2. `--help` imports nothing heavy.

## TESTS (tests/test_desktop_app.py, all fakes, Linux)
Full cycle press -> frames -> release -> injected text with the profile chosen from the foreground app; timings
logged; tap/Esc cancel injects nothing; press during processing ignored; CLIPBOARD_ONLY path logs the admin
message; an exception in one dictation does not stop the app; three audio errors stop it; stop() closes everything;
frames are fed only from the controller thread; `python -m vaani dictate --help` and plain `python -m vaani --help`
behavior (the assistant path is untouched: assert vaani.main.run is what plain `python -m vaani` calls, without
running it).

## OWNER LIVE TEST CHECKLIST (put it in the summary and in docs/PHASE2.md)
`python -m vaani dictate` then, for each: Notepad (English), Chrome text box or Gmail (English, formal check in
Outlook if installed), WhatsApp (casual, Hindi), VS Code (verbatim: no LLM rewrite), Gujarati sentence anywhere,
a long paragraph (paste path; clipboard restored afterwards), a quick tap (nothing happens), Esc while holding
(cancelled), an admin Command Prompt (text copied, message shown). Report the printed timing lines for 3 dictations.
