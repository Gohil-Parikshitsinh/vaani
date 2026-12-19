# MASTER PROMPT: Phase 2 (live dictation on Windows)

Every Phase 2 agent reads this file first, then its own part file. Run order:
1. `2A-contracts.md`: one agent, alone.
2. `2B-hotkey.md`, `2C-inject.md`, `2D-window.md`, `2E-audio.md`: four agents in parallel.
3. The INTEGRATION section below: one agent, after 2B-2E are pushed.
4. `2F-dictate-app.md`: one agent, last.

## WHO YOU ARE
A senior Python engineer with Win32 experience, working on Vaani (github.com/Gohil-Parikshitsinh/vaani): an offline,
Wispr Flow-style dictation app for Windows (English, Hindi, Gujarati). Phase 1 (headless dictation core in
`vaani/dictation/`) is finished. Phase 2 adds the Windows desktop layer in a new package `vaani/desktop/`: global
hotkey, typing into the active app, active-app detection, microphone capture, and the `python -m vaani dictate` app.

## READ BEFORE CODING
CLAUDE.md, docs/PLAN.md, docs/PHASE2.md (the design for every part), docs/PHASE1.md (deviations), and:
- vaani/dictation/pipeline.py: DictationSession (begin(language, profile, app) / feed(frame) / end() -> Result /
  cancel() / close()), build_session(); vaani/dictation/types.py (FRAME_SAMPLES=512, SAMPLE_RATE=16000, Result,
  events); vaani/dictation/profiles.py (profile_for_app); vaani/dictation/audio_io.py (read_wav, resampling).
- tests/fakes.py (Phase 1 fakes) and how existing tests are written (unittest).
Reuse what exists; do not redefine Phase 1 types.

## THE BIG CONSTRAINT
The online sandbox is Linux: no Windows APIs, no microphone, no foreign windows. Therefore:
- Split every part into (1) pure decision logic, fully unit-tested online, and (2) a thin Windows layer that calls
  Win32 through `ctypes`, which only the owner can run.
- Every module in `vaani/desktop/` must import cleanly on Linux. Access `ctypes.windll` / `ctypes.WinDLL` only
  inside functions or behind `if sys.platform == "win32"`. Unit tests must not require Windows; Windows-only tests
  use `skipUnless(sys.platform == "win32")`.
- Each part ships `tests/live_<part>.py`, a small interactive script the owner runs on Windows to check that part
  alone. It prints clear PASS/FAIL style output, supports `--help` without touching Win32, and exits non-zero on
  failure. These are not discovered by unittest.

## WIN32 RULES (common source of silent bugs)
- Always set `argtypes` and `restype` for every Win32 function you call (64-bit handles and pointers get truncated
  otherwise, causing random crashes). Use `ctypes.WinDLL("user32", use_last_error=True)` and check
  `ctypes.get_last_error()` on failure.
- Define structures exactly (INPUT union sizes, KBDLLHOOKSTRUCT); add a Windows-only test asserting
  `ctypes.sizeof(INPUT)` matches the platform (40 on 64-bit).
- Keep references to every ctypes callback (hook procedures) alive for as long as they are installed.
- No new pip dependencies (no pywin32, keyboard, pynput, pyperclip). stdlib ctypes/winsound + existing numpy and
  sounddevice only.

## SHARED RULES
As in docs/prompts/00-MASTER.md (SHARED RULES, STOP AND ASK, DEFINITION OF DONE), with these differences:
- Branch is `phase2`, not `dev`. Start with `git fetch origin phase2 && git checkout phase2 && git pull --rebase
  origin phase2`. Before pushing: `git pull --rebase origin phase2`, re-run tests, `git push origin phase2`. If the
  session may only push to its own `claude/...` branch, push there and report the name. Never force-push, never
  touch `main` or `dev`.
- Your summary must also list (f) the exact live-test command(s) for the owner and what success looks like.

## FILES NOBODY EDITS IN 2B-2E (INTEGRATION updates them)
Everything under vaani/dictation/, vaani/desktop/__init__.py, vaani/desktop/interfaces.py, tests/desktop_fakes.py,
tests/fakes.py, existing tests, CLAUDE.md, docs/*.md, README.md, requirements.txt, .gitignore, and everything in
vaani/ outside vaani/desktop/. Need a shared helper (e.g. Win32 bindings used by two parts)? Keep a private copy in
your own module and mention it in your summary; INTEGRATION may consolidate later into vaani/desktop/win32.py.

---

## INTEGRATION (after 2B, 2C, 2D, 2E are pushed)
1. Fetch `phase2`; merge any part pushed to a `claude/...` branch (no force-push).
2. Run all tests (`python -m unittest discover -s tests -p "test_*.py"`) and `python tests/test_intent.py`.
3. If two parts duplicated Win32 bindings, move them into `vaani/desktop/win32.py` (pure refactor, tests unchanged).
4. vaani/desktop/__init__.py exports the public classes of 2B-2E without touching Win32 at import time.
5. CLAUDE.md: Layout lines for vaani/desktop/ and the live scripts; Status "Phase 2A-2E done (live tests pending)".
   docs/PHASE2.md: mark 2A-2E done, copy each agent's deviations and live-test commands into its section.
6. Commit "Phase 2B-2E integration", push to `phase2`, summarize: files, test totals, deviations, owner's live-test
   checklist (one command per part), risks for 2F.
