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
- A future **`desktop-app-windows`** job (added by Phase 6) will build the Tauri app on `windows-latest` and
  upload the installer as an artifact; a commented placeholder marks where it goes.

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
