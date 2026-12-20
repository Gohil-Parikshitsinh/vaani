# P3: Voice edit commands

Goal: select text in any app, hold the command hotkey, say what to do ("make this more formal", "translate this to
Hindi", "summarize in two lines", "इसे छोटा करो", "આને અંગ્રેજીમાં કરો"), release, and the selection is replaced by the
result. Uses the local LLM (this is an explicit action, so waiting a few seconds is acceptable, unlike dictation).

## Parts and order
```
3A hotkey: multiple chords (serial first)
3B command interpreter (pure)        ─┐ parallel after 3A
3C selection capture (Windows)       ─┘
3D app integration (after 3B, 3C)
```

## 3A Multiple hotkey chords
Files: vaani/desktop/hotkey.py, vaani/desktop/interfaces.py, vaani/desktop/settings.py, tests/test_desktop_hotkey.py,
tests/test_desktop_contracts.py, tests/desktop_fakes.py.
- The listener watches several named chords: "dictate" (settings.hotkey, default ctrl+win) and "command"
  (new setting command_hotkey, env VAANI_COMMAND_HOTKEY, default "right_alt", hold mode). Callback signature becomes
  `callback(event: HotkeyEvent, chord: str)`. Keep backward compatibility for code calling with one chord.
- Validation at startup: two chords must not overlap such that one is a subset of the other (e.g. ctrl+win and
  ctrl+shift+win) -> clear error. Each chord has its own ChordStateMachine; only one may be active at a time
  (a second chord pressed while one is active is ignored).
- The Start-menu/menu-bar mask logic must work for both chords (right_alt release activates the menu bar in many
  apps; the existing mask handles Alt). Keep the Phase 2 regression tests passing; add equivalents for the command chord.
- Update DictationApp and FakeHotkey for the new callback signature.

## 3B Command interpreter (pure, parallel)
Files: vaani/commands/__init__.py, vaani/commands/interpret.py, vaani/commands/transform.py,
tests/test_commands_interpret.py, tests/test_commands_transform.py.
- `interpret(instruction: str) -> Command`: Command(kind, params) with kinds REWRITE (tone: formal/casual/
  friendly/professional/simpler), SHORTEN, EXPAND, FIX_GRAMMAR, TRANSLATE (target: en/hi/gu; romanized Hindi too),
  SUMMARIZE (optional length: N lines/sentences/words), BULLETS, CUSTOM (anything else: free-form instruction passed
  to the LLM). Rule-based keyword matching in English, Hindi (Devanagari + romanized) and Gujarati, with tests for
  at least 40 phrasings. Never raises on odd input.
- `CommandTransformer(llm, timeout_s=60)`: `apply(command, selected_text) -> TransformResult(text, ok, reason, ms)`.
  System prompt: you transform the given text as instructed; return JSON {"text": ...}; never add commentary;
  keep names, numbers, URLs; for TRANSLATE output only in the target language's script; for other kinds keep the
  input's language unless asked. Guardrails: empty/bad JSON/chatter (reuse postprocess helpers where possible) ->
  ok=False with reason; TRANSLATE checks the output script matches the target (detect_script); SHORTEN/SUMMARIZE
  must be shorter than the input; numbers/URLs/e-mails of the input must survive except for SUMMARIZE/SHORTEN.
  Selected text over 4000 characters -> ok=False "selection too long".
- No LLM available -> ok=False "LLM not running: start Ollama" (commands need the LLM; dictation does not).

## 3C Selection capture (Windows, parallel)
Files: vaani/desktop/selection.py, tests/test_desktop_selection.py, tests/live_selection.py.
- `WindowsSelection.copy_selection(timeout_s=0.6) -> str | None`: wait for modifier keys to be released (reuse
  inject.py helpers), remember clipboard text and GetClipboardSequenceNumber, send Ctrl+C via SendInput, poll the
  sequence number until it changes (or timeout -> None = nothing selected), read the text, then restore the original
  clipboard text (exclude-from-history format on our temporary content). Pure parts (decision logic, polling with an
  injected clock) tested on Linux; Windows-only tests behind skipUnless.
- Replacing the selection uses the existing WindowsInjector paste path (selection is still active, so paste
  replaces it). Document that apps which lose the selection on focus change are not supported.
- live_selection.py: countdown, copies the current selection in the focused window, prints it, verifies clipboard restore.

## 3D App integration
Files: vaani/desktop/app.py, tests/test_desktop_app.py, tests/live_commands.py, README.md (Commands section), docs.
- In DictationApp: PRESS on "command" -> copy selection first (if None: error beep + log "select text first", do not
  record), then capture audio into the same DictationSession with profile verbatim and LLM clean-up disabled for the
  instruction; RELEASE -> instruction text -> interpret -> working beep -> CommandTransformer.apply -> on ok, paste
  over the selection; on failure, error beep + clear log, selection untouched. Log one summary line with the command
  kind, timings (selection, stt, llm, paste) and result length.
- `python -m vaani dictate` gets `--command-hotkey` and `--no-commands`. Commands need Ollama; if unavailable at
  startup, commands are disabled with a printed reason while dictation still works.
- tests/live_commands.py (owner): guided script: shows a sample paragraph to paste into Notepad, then asks the owner to
  select it and try 5 commands, printing results.

## Acceptance
All tests green (Linux + Windows CI); chords validated; command flow tested end to end with fakes (selection,
audio, transcriber, LLM, injector); README documents the feature and that it needs Ollama.
Owner checks (morning): select text in Notepad, hold Right Alt, say "make this formal" / "translate this to Hindi"
/ "summarize in one line"; also an empty selection (error beep).
