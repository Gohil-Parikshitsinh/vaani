# P7: Polish, packaging and the morning hand-off

## Parts and order
```
7A LLM speed policy      ─┐
7B logging + errors      ─┤ parallel
7C packaging + installer ─┤
7D wake-word guide       ─┘
7E final docs, README, MORNING.md (serial, last)
```

## 7A LLM speed policy
The owner's CPU timed out 12/12 clean-ups with llama3.2:3b at 1.5 s, so every dictation would wait 1.5 s and then
fall back. Fix the defaults so dictation is never slowed by an LLM that cannot keep up:
- Startup speed probe: after warm-up, run one short clean-up; if it takes longer than the dictation budget
  (llm_timeout_s), disable LLM clean-up for dictation for this run and say so in one line (UI shows it too, P5/P6
  status field). Commands (P3) still use the LLM with their own long timeout.
- Shorter clean-up prompt variant for small models (fewer few-shot pairs, configurable `llm_fewshot` 0-5,
  default 2) and `llm_min_words` (default 8): short utterances skip the LLM entirely (rules are enough there).
- Keep defaults otherwise; the benchmark (P4 llm_bench) will pick the final model. Tests for the probe decision,
  min-words skip and prompt variants.

## 7B Logging and error handling
- Rotating log files in %LOCALAPPDATA%\Vaani\logs (vaani.log, 5 x 1 MB). Default level INFO; transcripts are NOT
  logged unless `--debug`/setting `log_text` is on (privacy). Every stage's timing at DEBUG.
- Friendly messages for the common failures: no microphone, mic in use by another app, Whisper model download
  failure (offline first run), Ollama not running, hotkey hook refused, admin window. One clear line each, with
  the fix. Unhandled exceptions in threads are logged, not silently lost.

## 7C Packaging
- requirements-build.txt (pyinstaller). `packaging/build_backend.ps1`: builds `vaani-backend.exe` (one-folder build
  is fine) from `vaani/server/__main__.py`, including onnxruntime/faster-whisper/sounddevice data files; models are
  NOT bundled (downloaded on first run to the user cache; document size and time).
- Tauri sidecar config pointing to it; `packaging/build_all.ps1` builds backend then `npm run tauri build`
  (NSIS installer). CI job builds both on windows-latest and uploads the installer artifact (it is unsigned: document
  the SmartScreen warning).
- If PyInstaller cannot handle a dependency in CI, record the exact error and leave the dev path working.

## 7D Wake word guide
docs/WAKE_WORD.md: how to train a custom "Hey Vaani" openWakeWord model (the official training notebook, synthetic
data, time/GPU needed), then use it with VAANI_WAKE=path\to\hey_vaani.onnx. Do not attempt training tonight.

## 7E Final docs and hand-off
- README.md rewritten to the finished state: what Vaani is, features that exist and work (dictation, commands, app,
  assistant), install and quick start (Python path and desktop-app path), privacy, architecture diagram (current),
  configuration, benchmark section with markers and "not measured yet", limitations, roadmap. Every claim must be
  true for the code on the branch. docs/README_v1_release_draft.md stays a draft; note which of its parts are now real.
- CLAUDE.md Status/Layout updated. docs/PLAN.md: phases marked.
- docs/MORNING.md for the owner (short, practical, in this order):
  1. What was built tonight (one line per phase) and the test/CI status.
  2. What was verified and how (unit tests, Windows CI, sandbox build), and what was NOT verified (needs his PC).
  3. Quick check (10 minutes, no new installs): `git fetch; git checkout overnight; git pull;
     pip install -r requirements.txt; python -m vaani dictate --no-llm --lang en` then voice commands with Right Alt
     (needs Ollama), then `python -m vaani serve` + browser UI (`cd desktop-app; npm install; npm run dev`; needs
     Node).
  4. Full app (needs Rust + Node, about 20-30 minutes first time): exact install links and commands, or the CI
     installer artifact download steps (`gh run download` or the Actions page) if CI built one.
  5. Known issues and decisions taken (link docs/DECISIONS.md).
  6. How to merge: after testing, `git checkout dev; git merge overnight; git push`, then dev into main.

## Acceptance
All tests green; CI green or reasons recorded; MORNING.md exists and every command in it was checked to exist and
show --help in the sandbox.
