# P5: Local backend service (FastAPI + WebSocket)

Goal: run the dictation engine as a local service that the desktop app (P6) controls and watches: status, live
events, settings, dictionary, history, microphone list. The proven Python engine keeps owning the hotkey,
microphone and typing (it already works on Windows); the service wraps it. `python -m vaani dictate` keeps working.

New dependencies: fastapi, uvicorn (requirements.txt); httpx (requirements-dev.txt, for TestClient).

## Parts and order
```
5A settings store + history store (pure)     ─┐ parallel
5B engine wrapper (thread, events, control)  ─┘
5C API server (after 5A, 5B)
5D CLI + docs (serial, last)
```

## 5A Settings and history
Files: vaani/server/__init__.py, vaani/server/store.py, tests/test_server_store.py.
- App data folder: %APPDATA%\Vaani on Windows (~/.config/vaani elsewhere), overridable by VAANI_HOME.
- `SettingsStore`: settings.json holding the user-editable fields of DesktopSettings and DictationConfig (hotkeys,
  mode, mic, language, whisper model, LLM on/off, model, timeout, beeps, tone-profile overrides per app exe, commands
  on/off). Precedence: CLI flags > env vars > settings.json > defaults (documented). Validation reuses the existing
  dataclasses' validation; invalid file -> backup it as settings.json.bad and use defaults (logged). Atomic writes.
  `patch(changes) -> (new_settings, needs_restart: bool)`: model/mic/hotkey changes need an engine restart.
- `HistoryStore`: SQLite history.db (created_at, app, language, raw_text, final_text, path, timings JSON); enabled by
  default with a setting to disable; `list(limit, offset, query)`, `delete(id)`, `clear()`; retention of the last
  1000 entries. Dictionary: reuse vaani.dictation.dictionary (same db folder, dictionary.db).

## 5B Engine wrapper
Files: vaani/server/engine.py, tests/test_server_engine.py.
- `Engine(settings_store, history_store, *, factory=real_factory)`: builds DictationApp with real components
  (or fakes in tests) and runs it on a background thread; `start()`, `stop()`, `restart()`, `pause()/resume()`
  (hotkey ignored while paused), `status()` -> {state: stopped|starting|idle|dictating|processing|paused|error,
  model, llm_available, commands_available, last_error, mic}.
- Event bus: DictationApp gets an optional `on_event` hook (add it to app.py without changing behavior when unset)
  emitting: state changes, mic level (throttled to 10/s while dictating), partial text, final result (text, path,
  language, timings), command results, errors. Engine stores finals in HistoryStore and fans events out to
  subscribers through thread-safe queues (bounded; slow subscribers drop oldest).
- `devices()` lists input microphones (sounddevice, lazy) with index, name, default flag.

## 5C API server
Files: vaani/server/api.py, tests/test_server_api.py.
- FastAPI app factory `create_app(engine, token, *, allowed_origins)`; uvicorn bound to 127.0.0.1 only, port from
  settings (default 8765, auto-pick a free port when busy and report it).
- Auth: every request needs header `Authorization: Bearer <token>` (WebSocket: `?token=` query or first message);
  token is random per launch (secrets.token_urlsafe), written to %APPDATA%\Vaani\session.json together with the port
  (file readable only by the user where the OS allows) so the desktop app can connect. 401 otherwise.
- CORS: only tauri://localhost, http://tauri.localhost, https://tauri.localhost and http://localhost:5173 (Vite dev).
- REST: GET /health (no auth: {ok, version}); GET /status; POST /engine/{start,stop,restart,pause,resume};
  GET /settings; PATCH /settings (validated; returns needs_restart); GET /devices; GET/POST/DELETE /dictionary
  (term add/remove/list); GET /history, DELETE /history/{id}, DELETE /history; POST /transcribe-file (multipart WAV,
  runs the pipeline on it, for testing without a mic, size limit 20 MB).
- WebSocket /events: pushes the engine events as JSON {type, ...}. Also accept client pings.
- Errors return JSON {error, detail}; never leak stack traces.

## 5D CLI and docs
Files: vaani/__main__.py (add `serve`), vaani/server/__main__.py, README.md, docs/API.md, tests.
- `python -m vaani serve [--port 8765] [--no-engine] [--lang ..] [--no-llm]` starts the engine + API and prints
  the URL and where the token file is. `--no-engine` serves settings/dictionary/history only (UI development).
- docs/API.md documents every endpoint and event with examples.

## Acceptance
All tests green on Linux and Windows CI (engine tests use fakes; API tests use TestClient with a fake engine; one
test starts uvicorn on a random port in a thread and connects to /events). `python -m vaani dictate` behavior
unchanged. Owner checks (morning): `python -m vaani serve`, then open http://127.0.0.1:8765/health in a browser.
