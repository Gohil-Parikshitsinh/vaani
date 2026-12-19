# P6: Desktop app (Tauri v2 + React + TypeScript)

Goal: a real Windows app with a tray icon and a clean interface, in the style of Wispr Flow: it starts the Vaani
backend (P5) in the background, shows live status, and lets the user change settings, edit the dictionary and see
history, without touching the command line. A small floating "listening" pill appears while dictating.

Folder: `desktop-app/` (separate from the Python package `vaani/desktop/`).

## Build reality (read carefully)
The sandbox is Linux; the target is Windows. Verify what you can: `npm ci`, `npm run typecheck`, `npm run lint`,
`npm test`, `npm run build` (frontend) in the sandbox; `cargo check` in src-tauri if a Rust toolchain can be installed
(try `rustup` from the package registries allowed; if not possible, skip and rely on CI). Add a CI job
`desktop-app-windows` (windows-latest: Node LTS, Rust stable, `npm ci`, `npm run build`, `npm run tauri build`) that
uploads the built installer as an artifact. The frontend must ALSO run in a normal browser against
`python -m vaani serve` (`npm run dev`, reading the token from a dev helper endpoint or a pasted token), so the owner
can see the interface even before installing Rust.

## Parts and order
```
6A scaffold + API client + design system (serial first)
6B screens (parallel with 6C)
6C Tauri shell: sidecar, tray, overlay window (parallel with 6B)
6D integration, CI job, docs (serial, last)
```

## 6A Scaffold
- `npm create tauri-app`-equivalent structure written by hand or generated (Tauri v2, React, TypeScript, Vite),
  app id `com.gohil.vaani`, product name "Vaani". Strict TypeScript, ESLint, Vitest + Testing Library.
- `src/api/`: typed client for every P5 endpoint and the /events WebSocket (auto-reconnect with backoff, connection
  state exposed to the UI), token + port discovery (Tauri command reading %APPDATA%\Vaani\session.json; browser mode:
  token from a query param or a paste box). Unit tests with a mocked fetch/WebSocket.
- Design system (no external CDNs, no web fonts downloaded at runtime): system font stack (Segoe UI on Windows,
  with Devanagari/Gujarati fallbacks: Nirmala UI), light and dark themes following the OS, a calm neutral palette with
  one accent color, 8 px spacing grid, accessible contrast, keyboard focus states. Keep it simple and fast.

## 6B Screens
- Home: big status indicator (idle / listening / processing / paused / error, live mic level while listening), hotkey
  reminder ("Hold Ctrl+Win to dictate, Right Alt for commands"), language selector, LLM on/off, pause toggle, last
  5 dictations with copy buttons and the path used (rules/LLM).
- Settings: hotkeys (record-a-chord input with validation messages from the backend), hold/toggle, microphone (list
  from /devices, test level meter), language, Whisper model, LLM (on/off, model, timeout, "test speed" button that
  runs one clean-up and shows the time), beeps, per-app tone overrides table, history on/off, start with Windows
  (Tauri autostart plugin), restart-needed banner.
- Dictionary: list, search, add, remove terms (language optional), shows learned vs manual.
- History: searchable list, delete one / clear all, copy.
- About/Diagnostics: versions, backend URL/state, model status, Ollama availability, log folder button, "transcribe a
  WAV file" upload for testing without a mic.
Component tests for every screen with mocked API.

## 6C Tauri shell (Rust)
- Sidecar management: on start, launch the backend. Dev: `python -m vaani serve` using the Python found on PATH or a
  configured path (setting stored by Tauri). Packaged: the PyInstaller-built `vaani-backend.exe` from P7 declared as
  a Tauri sidecar (externalBin). Restart it if it crashes (max 3 times, then show an error state); stop it on quit.
- Tray icon with menu: Open Vaani, Pause/Resume dictation, Language submenu, Quit. Closing the main window hides it
  to the tray. Single-instance plugin. Optional autostart plugin.
- Overlay window: small, frameless, transparent, always-on-top, click-through, bottom-center pill showing
  "Listening..." with a level animation / "Processing..." / short error, driven by /events; never steals focus
  (important: focus must stay in the user's app, or typing would go to the overlay). Hidden when idle.
- Rust code kept small; anything testable in Rust gets unit tests (`cargo test`), e.g. session.json parsing.

## 6D Integration and docs
- `desktop-app/README.md`: prerequisites (Node LTS, Rust via rustup, WebView2 which Windows 11 has), commands:
  `npm install`, `npm run tauri dev` (needs `python -m vaani serve` available), `npm run dev` (browser mode),
  `npm run tauri build`.
- CI job added and green (or the failure recorded with the reason).
- Root README: Desktop app section (honest about what is verified).

## Acceptance
Frontend typecheck, lint, tests and build pass in the sandbox; Windows CI builds the Tauri app (or a recorded
reason); browser mode works against `python -m vaani serve --no-engine` in the sandbox (verify with a headless
browser screenshot if available, e.g. Playwright; describe what was checked).
Owner checks (morning, two levels): quick, without Rust: `python -m vaani serve` + `cd desktop-app; npm install;
npm run dev`, open the printed URL. Full: install Rust, `npm run tauri dev`, use tray and overlay while dictating.
