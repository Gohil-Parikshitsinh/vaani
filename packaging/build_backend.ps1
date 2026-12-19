#Requires -Version 5.1
<#
.SYNOPSIS
    Builds `vaani-backend` -- a PyInstaller one-folder bundle of
    `python -m vaani.server` (vaani/server/__main__.py) -- the sidecar binary
    `desktop-app/src-tauri/src/sidecar.rs`'s `packaged_sidecar_path()` expects to find
    next to the installed Tauri app.

.DESCRIPTION
    Run from a Windows machine (or the real `windows-latest` CI runner) with Python 3.12
    and the project's own venv/interpreter active. This script does NOT install Python
    packages itself -- run, before calling this script:

        pip install -r requirements.txt -r requirements-build.txt

    ONE-FOLDER, not one-file: a one-file PyInstaller build re-extracts its whole payload
    into a temp directory on every single launch, which is both slow to start (the
    dictation hotkey's whole point is a fast, responsive flow) and hard to debug (no
    plain `_internal/` tree to poke at if something inside is missing). A one-folder
    build starts instantly and keeps every bundled file visible on disk -- the task
    spec explicitly calls this out as fine, so no attempt is made to shrink it to one
    file.

    Whisper MODELS are explicitly NOT bundled here. `faster_whisper.WhisperModel(...)`
    downloads them to the user's Hugging Face cache (`~/.cache/huggingface` on
    Windows: `%USERPROFILE%\.cache\huggingface`) the first time the engine actually
    loads one -- this script only packages the *code* that does that downloading, not
    its output. For this project's default ("small", int8 compute type -- CLAUDE.md's
    "Machine" section): the Systran/faster-whisper-small CTranslate2 repo's `model.bin`
    is ~484 MB (confirmed via multiple public mirrors of that exact repo, since
    huggingface.co itself was not reachable from the sandbox this script was written
    in), plus a few MB of tokenizer/config/vocab files -- so budget roughly 500 MB and
    whatever time that takes on the owner's own connection for the FIRST launch only;
    every launch after that reads the cached files and downloads nothing. `int8` is a
    load-time quantization flag passed to `WhisperModel(compute_type=...)`
    (`vaani/dictation/whisper_backend.py`), not a separately-downloaded repo, so this
    number does not change with the compute type. No latency/time number is given here
    because none was actually measured (CLAUDE.md: never claim an unmeasured number) --
    only the file-listing-sourced size above.

.PARAMETER OutDir
    Where to place the PyInstaller `dist`/`build` output. Defaults to `packaging/dist`
    (relative to the repo root), kept out of `desktop-app/` entirely -- `build_all.ps1`
    is the one that copies the finished binary into Tauri's expected `binaries/` spot,
    so this script's own output location is an implementation detail callers shouldn't
    need to know.

.EXAMPLE
    pip install -r requirements.txt -r requirements-build.txt
    .\packaging\build_backend.ps1
#>
[CmdletBinding()]
param(
    [string]$OutDir = (Join-Path $PSScriptRoot "dist")
)

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$DistPath = Join-Path $OutDir "dist"
$WorkPath = Join-Path $OutDir "build"
$SpecPath = $OutDir

Write-Host "Building vaani-backend with PyInstaller..."
Write-Host "  Repo root : $RepoRoot"
Write-Host "  Dist path : $DistPath"

# PyInstaller flags explained (each earns its keep -- don't add more speculatively):
#
#   --collect-all ctranslate2
#       faster-whisper's actual inference engine. ctranslate2 ships a compiled
#       extension (`_ext.*.pyd` on Windows) plus its own native runtime libraries
#       (OpenMP/MKL-equivalent .dll files) that it loads itself at runtime rather than
#       via a normal link-time dependency PyInstaller's binary-dependency walker (ldd/
#       dumpbin-style analysis) would discover on its own -- a well-known PyInstaller +
#       faster-whisper pain point. `--collect-all` (submodules + data + binaries) is
#       the documented fix; verified in this project's own Linux-mode sandbox build
#       (see docs/DECISIONS.md's 7C entry) -- `import ctranslate2` alone does fail
#       without it.
#
#   --collect-data faster_whisper
#       faster-whisper ships its own bundled Silero VAD model as a plain data file
#       (`faster_whisper/assets/silero_vad_v6.onnx`) used by its *own* internal VAD
#       option -- a static Python import of the package does not copy that file in,
#       since PyInstaller's import-graph analysis only follows code, not data
#       alongside it.
#
#   --collect-all openwakeword
#       NOT one of the three packages the task named, but a real 4th hidden dependency
#       found only by actually running the frozen build and watching it fail:
#       `vaani/dictation/vad.py`'s `find_silero_model()` (this project's OWN Silero VAD,
#       used by `SileroVAD` -- distinct from faster-whisper's bundled copy above) never
#       imports `openwakeword` directly; it calls `importlib.util.find_spec
#       ("openwakeword")` purely to locate `openwakeword/resources/models/
#       silero_vad.onnx` on disk without eagerly importing the package. Because nothing
#       anywhere statically imports `openwakeword`, PyInstaller's analysis never
#       discovers it at all -- `--collect-data openwakeword` alone was tried first and
#       is NOT enough: it copies the data files but not the package's own Python
#       modules, so `find_spec("openwakeword")` still returns `None` in the frozen app
#       and `find_silero_model()` raises `FileNotFoundError` exactly as if the package
#       were entirely missing. `--collect-all` pulls in the actual importable package
#       (so `find_spec` succeeds) together with its ~11 MB `resources/models/` data
#       directory (so the file `find_spec`'s caller then looks for is actually there).
#       Confirmed fixed end-to-end against the real `vaani.dictation.vad.
#       find_silero_model()` call in this project's own sandbox build.
#
#   --hidden-import multipart
#       FastAPI's `Request.form()` (used by nothing in this project's own routes today,
#       but reachable through Starlette's own multipart-parsing code path, which
#       imports `python_multipart` lazily/conditionally) -- PyInstaller's static
#       analysis cannot always see a conditional/lazy import; `python-multipart` is
#       already a direct runtime dependency (requirements.txt) so this just makes sure
#       its real module is actually bundled rather than silently dropped.
#
# onnxruntime and sounddevice need NO explicit flags here: `pyinstaller-hooks-contrib`
# (a PyInstaller dependency, installed automatically) already ships `hook-onnxruntime.py`
# (collects its native execution-provider plugin libraries via `collect_dynamic_libs`)
# and `hook-sounddevice.py` (collects the PortAudio shared library PyPI's Windows wheel
# bundles at `sounddevice`'s own `_sounddevice_data/portaudio-binaries/
# libportaudio64bit.dll` -- verified by reading that hook's source; this project's own
# Linux sandbox build had no such bundled library for its manylinux wheel and needed a
# system `libportaudio.so` instead purely as a sandbox workaround, not something the
# real Windows build needs).
$pyinstallerArgs = @(
    "--name", "vaani-backend"
    "--onedir"
    "--noconfirm"
    "--distpath", $DistPath
    "--workpath", $WorkPath
    "--specpath", $SpecPath
    "--collect-all", "ctranslate2"
    "--collect-data", "faster_whisper"
    "--collect-all", "openwakeword"
    "--hidden-import", "multipart"
    (Join-Path $RepoRoot "vaani\server\__main__.py")
)

Push-Location $RepoRoot
try {
    python -m PyInstaller @pyinstallerArgs
}
finally {
    Pop-Location
}

$ExeName = if ($IsWindows -or $env:OS -eq "Windows_NT") { "vaani-backend.exe" } else { "vaani-backend" }
$BuiltExe = Join-Path $DistPath "vaani-backend\$ExeName"

if (-not (Test-Path $BuiltExe)) {
    throw "PyInstaller reported success but $BuiltExe does not exist -- build is broken."
}

Write-Host "Built: $BuiltExe"
Write-Host "Folder (ship the WHOLE 'vaani-backend' directory, not just the exe): $(Join-Path $DistPath 'vaani-backend')"
