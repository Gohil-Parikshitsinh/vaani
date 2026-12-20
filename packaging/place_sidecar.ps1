#Requires -Version 5.1
<#
.SYNOPSIS
    Copies `packaging/build_backend.ps1`'s PyInstaller output into the exact location
    `desktop-app/src-tauri/tauri.conf.json`'s `bundle.externalBin`/`bundle.resources` entries
    expect, for the CURRENT machine's Rust target triple.

.DESCRIPTION
    Factored out of `build_all.ps1` so both it and `.github/workflows/ci.yml`'s
    `desktop-app-windows` job run the exact same placement logic (no drift between a local
    "build everything" run and what CI does) -- see `build_all.ps1`'s own docstring for the
    full reasoning behind the two separate copies this makes (one for `externalBin`, one for
    `resources`, because a PyInstaller `--onedir` build is an exe PLUS a companion
    `_internal/` directory, and `externalBin` alone only knows how to place a single file).

    Must run AFTER `packaging/build_backend.ps1` and BEFORE any `cargo`/`npm run tauri *`
    command -- see `build_all.ps1`'s docstring for why the ordering is load-bearing, not just
    tidy.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$BinariesDir = Join-Path $RepoRoot "desktop-app\src-tauri\binaries"

$PyInstallerDist = Join-Path $PSScriptRoot "dist\dist\vaani-backend"
$BuiltExe = Join-Path $PyInstallerDist "vaani-backend.exe"
$BuiltInternal = Join-Path $PyInstallerDist "_internal"

if (-not (Test-Path $BuiltExe)) {
    throw "Expected PyInstaller output at $BuiltExe -- run packaging/build_backend.ps1 first."
}
if (-not (Test-Path $BuiltInternal)) {
    throw "Expected PyInstaller output at $BuiltInternal -- run packaging/build_backend.ps1 first."
}

# `rustc -vV`'s `host:` line is the triple `tauri-build`/`tauri-utils` use for
# `externalBin`'s suffix (see `external_binaries()` in tauri-utils' resources.rs) -- read it
# from the toolchain itself rather than hardcoding "x86_64-pc-windows-msvc", so this keeps
# working if the CI runner or a contributor's machine ever uses a different host triple.
$rustcInfo = & rustc -vV
$targetTriple = ($rustcInfo | Select-String '^host:\s*(\S+)').Matches[0].Groups[1].Value
if (-not $targetTriple) {
    throw "Could not determine the Rust host target triple from 'rustc -vV'."
}
Write-Host "Target triple: $targetTriple"

New-Item -ItemType Directory -Force -Path $BinariesDir | Out-Null

# `resources` entry ("binaries/vaani-backend/_internal" -> "_internal" in tauri.conf.json):
# wholesale copy of the onedir build's companion directory.
$ResourcesTarget = Join-Path $BinariesDir "vaani-backend\_internal"
if (Test-Path $ResourcesTarget) {
    Remove-Item -Recurse -Force $ResourcesTarget
}
New-Item -ItemType Directory -Force -Path (Split-Path $ResourcesTarget) | Out-Null
Copy-Item -Recurse -Force $BuiltInternal $ResourcesTarget

# `externalBin` entry ("binaries/vaani-backend" -> this exact triple-suffixed file):
$ExternalBinTarget = Join-Path $BinariesDir "vaani-backend-$targetTriple.exe"
Copy-Item -Force $BuiltExe $ExternalBinTarget

Write-Host "Placed sidecar resources at: $ResourcesTarget"
Write-Host "Placed sidecar binary at   : $ExternalBinTarget"
