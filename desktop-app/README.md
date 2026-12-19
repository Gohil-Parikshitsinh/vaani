# Vaani desktop app

Tauri v2 + React + TypeScript desktop shell for Vaani. It does not reimplement any dictation logic itself --
it wraps `vaani/server/` (Phase 5's FastAPI + WebSocket backend) in a tray-icon app with a settings UI, a
dictionary/history browser, and a small floating "listening" overlay pill, in the style of Wispr Flow. See
[docs/API.md](../docs/API.md) for the HTTP/WebSocket API this app talks to, and
[docs/OVERNIGHT_LOG.md](../docs/OVERNIGHT_LOG.md)'s "Phase 6" sections for exactly what was built and verified
in each part (6A scaffold, 6B screens, 6C Tauri shell, the independent review and fixes after 6C).

This folder (`desktop-app/`) is separate from the Python package `vaani/desktop/` (the Windows hotkey/mic/
injection layer that Phase 5's backend already wraps) -- same project, two different "desktop" layers.

## What's verified vs. not

Verified, in this repository's own Linux CI and in this sandbox: the frontend's `npm run typecheck`, `npm run
lint`, `npm test` (90 tests) and `npm run build` all pass, and the Rust side's `cargo check`, `cargo clippy
--all-targets -- -D warnings`, `cargo fmt --check` and `cargo test` (19 tests) all pass on Linux. `npx tauri
dev` was tried in this no-display sandbox and panicked at GTK window creation as expected -- that at least
confirms the Rust side builds and starts correctly up to the point a real display is required.

**Not verified anywhere yet** (needs a real Windows machine, or this repo's own `desktop-app-windows` CI job
once it has actually run): real tray icon/menu interaction, the overlay window's click-through and placement
across multiple monitors, the `CTRL_BREAK_EVENT`-based graceful shutdown of the backend process on Windows,
single-instance focus-on-relaunch, autostart actually registering a Windows Run-key entry, and the packaged
sidecar path end to end (no `vaani-backend.exe` exists until Phase 7 builds it with PyInstaller). See
`docs/OVERNIGHT_LOG.md`'s 6C entry and its "Independent review of 6A/6B/6C" entry for the full list, including
two real bugs found by review (an overlay focus-stealing bug, a Windows graceful-shutdown bug) and fixed, and
one documented known gap (a crash-cap error state with no UI wired to show it yet).

## Prerequisites

- **Node.js**, an LTS version (the project was built and is tested against Node 22; any current LTS should
  work).
- **Rust**, via [rustup](https://rustup.rs/) (stable toolchain). Only needed for `npm run tauri dev` / `npm
  run tauri build` -- plain `npm run dev` (browser mode, below) needs no Rust at all.
- **WebView2**: Tauri on Windows renders through Microsoft's WebView2 runtime. **Windows 11 has it built in.**
  **Windows 10 needs it installed separately** -- get it from
  [Microsoft's WebView2 page](https://developer.microsoft.com/microsoft-edge/webview2/) if `npm run tauri dev`
  fails to open a window on a Windows 10 machine.
- A running Vaani backend to talk to -- see below for whether you need to start it yourself.

## Commands

Run these from inside `desktop-app/`.

```powershell
npm install
```

### `npm run tauri dev` -- the real app, backend included

Launches the actual Tauri shell (window, tray icon, overlay). **You do not need to start the backend
yourself**: on startup, the Tauri app's own `SidecarManager` launches `python -m vaani serve` itself (dev mode
resolves `python` off `PATH`, run from the repository root so `-m vaani` finds the checked-out package; see
`src-tauri/src/sidecar.rs`'s `dev_command`). It restarts the backend if it crashes (capped at 3 times) and
shuts it down gracefully when you quit the app. The one thing to have ready before running this is a `python`
on `PATH` whose environment has Vaani's own dependencies installed (`pip install -r requirements.txt` from the
repo root) -- there is no UI setting yet for a custom interpreter path.

### `npm run dev` -- browser mode, no Rust/Tauri needed

Starts a plain Vite dev server (default `http://localhost:5173`) that renders the same React UI in an ordinary
browser tab, with no Tauri runtime present. This is for UI development, or for seeing the interface before
installing Rust at all -- but because there is no Tauri shell, nothing launches the backend for you. Start it
yourself first, in a separate terminal, from the repository root:

```powershell
python -m vaani serve --no-engine
```

`--no-engine` starts the HTTP/WebSocket API (settings, dictionary, history, `/transcribe-file`) without the
real dictation engine (no hotkey/mic/typing) -- the right choice for UI work on a machine without a mic, or in
this sandbox. It prints the host, port and a per-launch token, and writes the same three values as JSON to a
`session.json` file (path printed at startup; `%APPDATA%\Vaani\session.json` on Windows). Confirmed directly
in this sandbox: it prints lines like
```
Vaani backend listening on http://127.0.0.1:8765
Session token written to .../session.json
```
and `session.json` contains `{"token": "...", "host": "127.0.0.1", "port": 8765}`.

With no Tauri runtime, `src/api/session.ts`'s `discoverSession()` cannot read that file directly (that only
works through the Tauri `read_session_file` command), so the browser-mode app falls back to two ways of
getting the same three values in:

1. **A query string on the dev server's own URL**: `http://localhost:5173/?token=<token>&host=127.0.0.1&port=8765`.
2. **The app's own "Connect to the backend" form**, shown automatically whenever no session was found any other
   way: paste the host/port/token printed above into the three fields and submit. The app persists what you
   paste in `localStorage` for next time (`clearPastedSession()` in `src/api/session.ts` resets it).

Either way, once connected the same screens (Home/Settings/Dictionary/History/About) render against the real
backend over plain HTTP/WebSocket, exactly as they would inside the Tauri window -- only the tray icon and the
overlay pill (both Tauri-only, driven by native window/tray APIs with no browser equivalent) are absent in
this mode.

### `npm run tauri build` -- packaged build

Produces a release build and (platform permitting) an installer under
`src-tauri/target/release/bundle/`. On Windows this is the `.msi`/NSIS installer Tauri's bundler produces by
default. Not run in this sandbox (no Windows target); the `desktop-app-windows` CI job (see the root
`.github/workflows/ci.yml`) runs it on a real `windows-latest` runner and uploads the result as a build
artifact -- see that job's own result for whether it currently succeeds.

### Other scripts

`npm run typecheck`, `npm run lint`, `npm test`, `npm run build` (frontend-only production build, used by both
`tauri build` and CI) -- all pure-frontend, no Rust or backend needed.

## What's not wired up yet

Two seams exist in the UI with `TODO(6C)`-era comments now resolved by 6C except where noted: the
`sidecar_status` crash-state Rust command/event exists but no screen currently calls or listens for it, so if
the backend sidecar hits its crash-restart cap (3 crashes) the user currently sees no visible indication that
dictation has silently stopped working (see `docs/OVERNIGHT_LOG.md`'s review entry #4). The packaged sidecar
path (`tauri.conf.json`'s `externalBin`) is intentionally not yet configured -- it depends on Phase 7's
PyInstaller-built `vaani-backend` binary existing, which it does not yet.
