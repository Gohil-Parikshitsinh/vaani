# P0: Continuous integration on Windows (do this first)

Serial, one agent. Small. Purpose: the sandbox is Linux, the product is Windows. GitHub Actions gives a real
Windows machine to run the Windows-only tests and builds after every push tonight.

## Files
- .github/workflows/ci.yml
- requirements-dev.txt (test-only deps; create, initially empty or with httpx once P5 needs it)
- docs/CI.md (one page: what runs, how to read results)

## ci.yml
- Triggers: push and pull_request on `overnight`, `dev`, `main`; workflow_dispatch.
- Job `python-windows` on `windows-latest`: setup Python 3.12, cache pip, `pip install -r requirements.txt` and
  requirements-dev.txt, then `python -m unittest discover -s tests -p "test_*.py" -v` and `python tests/test_intent.py`.
  Heavy model downloads must NOT happen in CI: tests that need Whisper/Silero/Ollama models stay skipped (they
  already use skip conditions; set env VAANI_TEST_WHISPER unset). Also run `python -m vaani dictate --help` and
  `python -m vaani.dictation --help`.
- Job `python-linux` on `ubuntu-latest`: same tests (fast sanity).
- Later phases add: job `desktop-app-windows` (Node LTS + Rust stable on windows-latest: `npm ci`, `npm run build`,
  `npm run tauri build -- --no-bundle` or `cargo check` in src-tauri). P6 adds it; leave a commented placeholder now.
- Upload test output as an artifact on failure.

## Acceptance
- Workflow pushed; first run triggered; check with `gh run list --branch overnight --limit 1` and
  `gh run watch <id>` (or poll `gh run view <id>`). Fix Windows-only failures it reveals (these are real bugs the
  Linux sandbox could not see, e.g. ctypes structure sizes, clipboard calls). If `gh` is unavailable or Actions are
  disabled for the repo, record it in docs/OVERNIGHT_LOG.md and continue: the workflow file still helps later.
