# Continuous integration

GitHub Actions workflow: `.github/workflows/ci.yml`. Runs on every push and pull request to `overnight`,
`dev` and `main`, and can be triggered manually (`workflow_dispatch`) from the Actions tab.

## What runs

- **`python-windows`** (`windows-latest`): the real target platform. Installs `requirements.txt` +
  `requirements-dev.txt` for Python 3.12, then runs the full unit test suite
  (`python -m unittest discover -s tests -p "test_*.py" -v`), `python tests/test_intent.py`, and checks that
  `python -m vaani dictate --help` and `python -m vaani.dictation --help` work without importing any heavy
  dependency (`faster_whisper`, `onnxruntime`, `sounddevice`, `ctypes.windll`). This is the only place that
  can actually run the Windows-only tests (`skipUnless(sys.platform == "win32")`): Win32 ctypes struct sizes,
  the real keyboard hook, clipboard access, `WindowsForegroundApp.current()`.
- **`python-linux`** (`ubuntu-latest`): the same test commands, as a fast sanity check (also what the
  development sandbox itself runs). Everything here is also covered by `python-windows`, so a failure here
  but not on Windows points at something Linux-specific (rare, since the whole point of the `vaani/desktop/`
  split is that pure logic runs identically on both).
- No model downloads happen in CI. Tests that need a real Whisper, Silero or microphone/Ollama are gated
  behind explicit opt-in environment variables (`VAANI_TEST_WHISPER=1`, `VAANI_TEST_MIC=1`) that CI never
  sets, so they stay skipped — the workflow never pays for or waits on a model download.
- Likewise, `tests/test_desktop_selection.py`'s real-clipboard test is gated behind `VAANI_TEST_SELECTION=1`
  (never set by CI) on top of its Windows-only skip, for a sharper reason than "slow": it sends a real
  synthetic Ctrl+C via `SendInput`, which on an unattended Windows runner can be caught by the console
  hosting the test process itself and interpreted as a break/interrupt — observed live as a CI job hanging
  indefinitely (see the Phase 3 entry in docs/OVERNIGHT_LOG.md). Both jobs also carry a `timeout-minutes` cap
  (15 Windows, 10 Linux) as a second line of defense against any future test that hangs instead of failing
  fast — a run that hits the cap is marked failed/cancelled rather than running for GitHub's full default
  (several hours), so it shows up quickly instead of silently burning Actions minutes.
- **`desktop-app-windows`** (`windows-latest`, added by Phase 6, real since 6D): typechecks, lints and unit-
  tests the React frontend (`npm run typecheck`/`lint`/`test`), then builds the Tauri app
  (`npm run tauri build`) and uploads the installer/app bundle as an artifact. Since Phase 7C, it first
  installs Python 3.12 + `requirements.txt` + `requirements-build.txt` and runs
  `packaging/build_backend.ps1` + `packaging/place_sidecar.ps1` to PyInstaller-build the real
  `vaani-backend` sidecar and place it where `tauri.conf.json`'s `externalBin`/`resources` entries expect it
  — without this step the Tauri build step itself would hard-fail (`tauri-build`'s build script requires
  those files to exist on disk for the runner's target triple), so this is the one place the whole
  packaging pipeline (see `packaging/build_all.ps1` and its own docstring) gets exercised for real, on the
  real target platform.

## How to read results

1. On GitHub, open the **Actions** tab, or a specific push/PR's **Checks**.
2. Each job's steps run top to bottom; a red ✕ step is the first thing to look at — its log is the actual
   `unittest`/`python` output, same as running the command locally.
3. A failure that appears **only** on `python-windows` (not `python-linux`) is almost always a real
   Windows-specific bug the Linux sandbox could not have caught: a `ctypes` struct whose field types don't
   match the Win32 ABI, a `ctypes.sizeof()` mismatch, a ctypes call missing `argtypes`/`restype`, or a Win32
   API genuinely behaving differently than assumed. Fix it the same way the `vaani/desktop/win32.py` /
   `inject.py` fixed-width-type lesson did: define explicit fixed-width ctypes types instead of relying on
   `ctypes.wintypes`, whose `DWORD`/`ULONG` resolve to the host's native `c_ulong` (8 bytes on 64-bit Linux,
   4 bytes on Windows) rather than the real Win32 ABI.
4. On failure, each job uploads any `*.log` files found as a `python-<os>-test-output` artifact (most runs
   won't produce any, since the test commands print directly to the job log — the artifact step is a
   best-effort extra, not the primary way to read results).
5. From the command line: `gh run list --branch <branch> --limit 5`, then `gh run view <run-id> --log-failed`
   for just the failing steps' output, or `gh run watch <run-id>` to follow a run live.
