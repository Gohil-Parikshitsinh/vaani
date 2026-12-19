# Overnight log

Autonomous run on branch `overnight`, started from `origin/dev` at commit `3f9f6e1`. Owner is asleep;
this log is written as each part finishes so a new session can resume (see docs/prompts/30-OVERNIGHT-MASTER.md,
section RESUME). Baseline before any work: 488 unittest tests passed, 8 skipped; `python tests/test_intent.py` OK.

## Phases
- [x] P0 CI on Windows
- [ ] P3 Voice edit commands
- [ ] P4 Benchmark harness
- [ ] P5 Local backend service
- [ ] P6 Desktop app (Tauri + React)
- [ ] P7 Polish, packaging and hand-off

## P0: CI on Windows
- [x] `.github/workflows/ci.yml`, `requirements-dev.txt`, `docs/CI.md`: done (8f75b2e), +0 tests
  (no Python behavior changed, only workflow/docs files). `python-windows` and `python-linux` jobs run the
  full suite, `test_intent.py`, and `--help` checks for both CLIs on push/PR to overnight/dev/main plus
  manual dispatch. No model downloads in CI (VAANI_TEST_WHISPER/VAANI_TEST_MIC stay unset). Commented
  placeholder for the Phase 6 `desktop-app-windows` job.
- First CI run (both jobs) FAILED on exactly the kind of bug CI exists to catch: a pre-existing test
  (`test_models_available_false_without_faster_whisper` in `tests/test_dictation_whisper_backend.py`)
  assumed `faster_whisper` is never actually installed in the test environment -- true in this sandbox, but
  false in CI, which really does `pip install -r requirements.txt` (and `faster-whisper` is a listed
  dependency), so `models_available()` correctly returned `True` and the test's assumption, not the code,
  was wrong. Fixed by patching `importlib.util.find_spec` to return `None` within the test instead of
  relying on the ambient environment lacking the package. Full suite re-run (488 passed, 8 skipped) before
  pushing the fix.
- Second CI run surfaced a genuine Windows-only networking difference (`python-linux` passed, `python-windows`
  failed): `test_unreachable_port_raises_llm_error` in `tests/test_dictation_ollama.py` connects to a closed
  loopback port expecting an immediate refusal (Linux: instant `ConnectionRefusedError` -> `LLMError`
  "unreachable"). On the Windows runner the connection attempt was silently dropped and the call timed out
  instead (`LLMTimeout`) -- `ollama_client.py`'s classification logic is correct either way, this is a real
  platform/network behavior difference, not a code bug. Fixed the test to accept either outcome (both mean
  "nothing is there"). Proactively applied the same hardening to `tests/test_chat.py`'s analogous
  `test_unreachable_server_does_not_crash` (same risk, worse: its default 120s timeout would have made a hit
  slow as well as failing; forced to a short timeout for that test).
- CI status: GREEN on both `python-windows` and `python-linux` as of commit `db3d05e`. P0 fully done.
