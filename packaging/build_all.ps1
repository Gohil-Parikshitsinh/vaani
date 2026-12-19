#Requires -Version 5.1
<#
.SYNOPSIS
    End-to-end packaging: builds the `vaani-backend` sidecar (PyInstaller), places it where
    Tauri's `externalBin`/`resources` config (`desktop-app/src-tauri/tauri.conf.json`)
    expects it, then runs `npm run tauri build` to produce the NSIS installer.

.DESCRIPTION
    Run from a Windows machine (or `windows-latest` CI) with Python 3.12, Node, and the Rust
    toolchain all available. Does not install any of those itself -- see
    `.github/workflows/ci.yml`'s `desktop-app-windows` job for the exact setup sequence this
    script is meant to run inside of.

    Ordering matters and is exactly what this script enforces: `tauri-build`'s build script
    (compiled into `desktop-app/src-tauri`'s own `cargo build`, which `npm run tauri build`
    triggers) hard-fails if the files `externalBin`/`resources` name in `tauri.conf.json`
    don't already exist on disk for the CURRENT target triple -- so the PyInstaller build
    and the copy into `binaries/` below MUST run before `npm run tauri build`, every time,
    with no cache that could let a stale/missing sidecar slip through silently.

    Two separate copies are made into `desktop-app/src-tauri/binaries/`, because Tauri's
    sidecar mechanism (`externalBin`) and its general resource-bundling mechanism
    (`resources`) are two different features being combined here to work around a real gap:
    `externalBin` is designed for a single-file sidecar binary, but this project's PyInstaller
    build is deliberately `--onedir` (see build_backend.ps1's own docstring for why), which
    produces an exe PLUS a companion `_internal/` directory of DLLs/data the exe cannot run
    without. So:
      1. The onedir folder's `_internal/` directory is copied wholesale to
         `binaries/vaani-backend/_internal` and declared as a `bundle.resources` entry --
         Tauri's own resource system preserves directory structure and places it in the same
         directory as the installed app's main executable (confirmed by reading
         `tauri-utils`' own `resources` doc comment and `tauri-build`'s resource-copying code;
         see docs/DECISIONS.md's 7C entry for the exact reasoning and what is/isn't verified).
      2. Just the `vaani-backend(.exe)` file itself is additionally copied to
         `binaries/vaani-backend-<target-triple>.exe`, matching EXACTLY the naming
         `external_binaries()` (tauri-utils' own target-triple-suffix convention, confirmed
         against that crate's source -- see sidecar.rs's own doc comments) computes, so
         `externalBin`'s build-script copy step finds it.
    Both copies end up, after Tauri's own install-time placement, sitting in the SAME
    directory as `vaani.exe` -- which is exactly what `sidecar.rs`'s `packaged_sidecar_path()`
    (`exe_dir.join("vaani-backend.exe")`) expects to find.

    UNVERIFIED beyond `cargo check`/`cargo build` in this project's Linux sandbox (which only
    proves the two copies satisfy `tauri-build`'s own file-existence checks, not that the
    installed app actually finds `_internal/` at runtime): only a real Windows CI run of
    `npm run tauri build`, followed by actually launching the installed app, confirms the
    sidecar truly starts. Flagged explicitly in the Phase 7C report; re-check this comment's
    claims against that CI run's actual bundle layout before trusting it further.

.EXAMPLE
    pip install -r requirements.txt -r requirements-build.txt
    .\packaging\build_all.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$DesktopApp = Join-Path $RepoRoot "desktop-app"

# --- 1. Build the backend sidecar (PyInstaller) -------------------------------------------
& (Join-Path $PSScriptRoot "build_backend.ps1")
if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) {
    throw "build_backend.ps1 failed (exit code $LASTEXITCODE)"
}

# --- 2. Place it where tauri.conf.json's externalBin/resources expect it -------------------
# Factored into its own script (not inlined here) so .github/workflows/ci.yml's
# desktop-app-windows job can run the exact same placement logic -- see place_sidecar.ps1's
# own docstring for why the two separate copies it makes are both needed.
& (Join-Path $PSScriptRoot "place_sidecar.ps1")
if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) {
    throw "place_sidecar.ps1 failed (exit code $LASTEXITCODE)"
}

# --- 3. Build the Tauri app / NSIS installer ------------------------------------------------
Push-Location $DesktopApp
try {
    npm run tauri build
}
finally {
    Pop-Location
}

Write-Host "Done. Installer output under desktop-app\src-tauri\target\release\bundle\"
