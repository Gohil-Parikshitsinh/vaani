# `binaries/`

This directory holds the PyInstaller-built `vaani-backend` sidecar that `tauri.conf.json`'s
`bundle.externalBin` and `bundle.resources` entries point at. It is populated two ways:

- **Real build**: `packaging/build_all.ps1` runs `packaging/build_backend.ps1` (PyInstaller) and
  copies its output here -- see that script for exact source/destination paths. This is what
  `.github/workflows/ci.yml`'s `desktop-app-windows` job does before `npm run tauri build`, and
  what the owner should do before building a real installer.
- **Placeholder (checked into git)**: `vaani-backend-x86_64-unknown-linux-gnu` (a tiny stub,
  not a real executable) and `vaani-backend/_internal/.gitkeep` (an empty directory marker)
  exist ONLY so `cargo check`/`cargo build` succeed in this Linux dev sandbox without requiring
  a PyInstaller run first -- `tauri-build`'s build script (see `sidecar.rs`'s own doc comments)
  hard-fails if the files `externalBin`/`resources` name don't exist on disk for the CURRENT
  target triple, even for a plain `cargo check`. There is no Windows placeholder committed:
  the `desktop-app-windows` CI job always runs the real PyInstaller build before any `cargo`
  command runs on that runner, so the real `vaani-backend-x86_64-pc-windows-msvc.exe` (and the
  real `_internal/`) are already in place by the time `cargo build` (invoked by `npm run tauri
  build`) looks for them. For a local **debug** build on Windows (`npm run tauri dev`),
  `build.rs` writes a gitignored placeholder `vaani-backend-x86_64-pc-windows-msvc.exe` if the
  real one is missing, so dev mode works without running the packaging scripts first. A
  **release** build (`npm run tauri build`) still fails if the real sidecar is missing, so an
  installer can never ship with the placeholder -- run `packaging\build_all.ps1` for that.

Nothing in this directory (placeholders or real build output) should ever be executed except
by Tauri's own bundler/sidecar-spawn machinery. The dev path (`npm run tauri dev`, debug
builds) does NOT use this directory at all -- `sidecar.rs`'s `resolve_command()` only resolves
`packaged_sidecar_path()` in a release build; dev mode always spawns `python -m vaani serve`
directly.

**Never run a real (non-Windows) PyInstaller build of the backend and then commit the
result here.** The committed `vaani-backend-x86_64-unknown-linux-gnu` is tracked in git
at that exact path so `cargo check` has something to find on this sandbox's own target
triple -- a real local build would silently overwrite that tiny stub with a genuine,
tens-of-MB native binary (ctranslate2/onnxruntime's own shared libraries included), and
since the path is already tracked, `git add -A`/a routine commit would stage all of it
with no warning (found by independent review; `.gitignore`'s own patterns cannot protect
an already-tracked path, only a path that gets re-added after being untracked). If you
need to iterate on packaging locally with a real Linux-mode build, build into a
scratch/temp directory outside this repository, never into `binaries/` directly, and run
`git status` before committing anything in this folder.
