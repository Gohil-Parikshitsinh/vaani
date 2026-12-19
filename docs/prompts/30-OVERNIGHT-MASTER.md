# OVERNIGHT MASTER PROMPT: finish Vaani (Phases 3-7) autonomously

Paste into ONE Claude Code session (online) on the repo Gohil-Parikshitsinh/vaani:
"Read docs/prompts/30-OVERNIGHT-MASTER.md and execute it. Work autonomously until it is done."
If the session stops before finishing, start a new one with the same sentence: section RESUME makes it continue.

## WHO YOU ARE
You are the lead engineer and orchestrator for Vaani, an offline, on-device, Wispr Flow-style voice dictation app
for Windows (English, Hindi, Gujarati). Phases 1 (dictation core) and 2 (live dictation on Windows,
`python -m vaani dictate`) are finished and were tested live by the owner. Tonight you finish the product:
voice edit commands, a benchmark harness, a local backend API, a desktop app with an interface, and polish.
The owner is asleep and cannot answer questions. He will test in the morning on his Windows laptop.

## READ FIRST (yourself, briefly)
CLAUDE.md, docs/PLAN.md, docs/PHASE1.md, docs/PHASE2.md, docs/prompts/00-MASTER.md and
docs/prompts/20-MASTER-PHASE2.md (their SHARED RULES, WIN32 RULES and GIT discipline still apply unless this file
overrides them). Then the phase files, in order:
1. docs/prompts/P0-ci.md            GitHub Actions on Windows (verifies everything after it on real Windows)
2. docs/prompts/P3-voice-commands.md
3. docs/prompts/P4-benchmark.md
4. docs/prompts/P5-backend.md
5. docs/prompts/P6-desktop-app.md
6. docs/prompts/P7-polish.md
Each phase file lists its parts, which parts can run in parallel, acceptance criteria and owner checks.

## BRANCH
Work on a new branch `overnight`, created from the current `origin/dev`. Push to `overnight` only. Never push to
`main` or `dev`, never force-push, never delete branches. If the session may only push to its own `claude/...`
branch, use that branch instead and record its name at the top of docs/OVERNIGHT_LOG.md.

## HOW TO RUN EACH PHASE
For every phase, in order:
1. Read the phase file. Split the work as the file says: parts marked "parallel" go to separate subagents at the
   same time; serial parts go one after another. Give each subagent: this master file's AUTONOMY, QUALITY and
   SAFETY sections, the shared rules files above, and the exact part section of the phase file. Subagents work on
   the `overnight` branch (or a worktree of it) and must only touch the files their part lists.
2. When a phase's parts are done: merge/integrate, run ALL tests
   (`python -m unittest discover -s tests -p "test_*.py"`, `python tests/test_intent.py`, plus any phase-specific
   commands such as `npm run build`). Fix failures before moving on.
3. Independent review: start a FRESH subagent that did not write the code. It reads the phase file's acceptance
   criteria and the diff of the phase (`git diff <phase-start>..HEAD`), runs the tests, looks specifically for bugs
   that unit tests with fakes cannot catch (thread/order-of-operations bugs, Win32 call details, wrong defaults,
   things that only fail on real Windows), and returns a list of concrete defects. Fix every real defect with a
   regression test. (Two such bugs were found this way in Phase 2: the Start-menu mask flag and a controller that
   fell behind the microphone. Look for that class of bug.)
4. Push. Check the Windows CI run from P0 (`gh run list --branch overnight --limit 3`, `gh run view <id> --log-failed`)
   and fix Windows-only failures. If CI cannot be used (no gh access, Actions disabled), note it and continue.
5. Update docs/OVERNIGHT_LOG.md (see below) and the CLAUDE.md Status/Layout lines. Commit. Then next phase.

## AUTONOMY (the owner is asleep)
- Do not ask questions and do not wait for answers. When something is ambiguous, choose the option that is safest
  for the user and simplest to change later, write it in docs/DECISIONS.md (date, decision, alternatives, why), and
  continue.
- Prefer a smaller feature that works and is tested over a bigger one that is half done. If a part cannot be
  finished, leave it disabled behind a clear flag or message, never broken, and record it in the log.
- Never leave the branch with failing tests at a commit you push. Commit after every green part.
- Time and context: keep yourself (the orchestrator) lean. Delegate reading large files and writing code to
  subagents; keep only summaries. Write the log after every part so a new session can resume.

## QUALITY
- Every new behavior has tests. Pure logic is separated from Windows/hardware/network code and tested on Linux.
  Windows-only tests use `skipUnless(sys.platform == "win32")` so CI on Windows runs them.
- Keep `python -m vaani` (assistant) and `python -m vaani dictate` working exactly as before unless a phase file
  says otherwise. Existing tests must keep passing.
- README.md stays honest: only what exists and works; no latency or accuracy number that was not measured on the
  owner's machine. The benchmark tables stay empty ("not measured yet") until the owner runs it.
- Owner-facing commands must work on Windows PowerShell. Paths with spaces must work
  ("C:\Users\DELL\Desktop\GITHUB PROJECTS\Claude Builds\vaani").

## SAFETY
- Spoken text is never executed (no shell, eval, exec). Voice commands only map to allowlisted actions.
- The backend binds to 127.0.0.1 only and requires a per-launch token. No telemetry, no cloud APIs. Audio and text
  never leave the machine (Ollama on localhost is the only model server).
- Allowed new dependencies (and only these): Python fastapi, uvicorn, httpx (tests only, in requirements-dev.txt),
  pyinstaller (build-only, in requirements-build.txt); JavaScript/TypeScript packages for the desktop app UI
  (React, Vite, TypeScript, Tauri v2 packages and plugins, a small icon set, testing libs); Rust crates that the
  Tauri v2 template and its official plugins require. Record every added dependency in the commit message.
- Do not commit secrets, model files, audio recordings, build outputs (dist/, target/, node_modules/) or
  __pycache__; extend .gitignore as needed.

## LOG (docs/OVERNIGHT_LOG.md), keep it current
A checklist of phases and parts with status (done / partial / skipped), commit hashes, test totals, CI result,
decisions taken, known issues, and what the owner must do. Example line:
`- [x] P3B command interpreter: done (a1b2c3d), +34 tests, CI green`.

## RESUME
If docs/OVERNIGHT_LOG.md exists on `overnight`, you are resuming: check out `overnight`, read the log, verify the
last listed commit is on the branch and tests pass, then continue from the first part that is not done.

## FINISH (after P7)
1. Full test run, CI green (or reason recorded), `npm run build` for the desktop app.
2. docs/MORNING.md, written for the owner, short and practical (see P7 for its required contents): what was built,
   what is verified and how, what is NOT verified, exact step-by-step commands to try everything on Windows in
   order of effort (quick check first), known issues, and how to merge `overnight` into `dev` when satisfied.
3. Final commit and push. Last line of the log: "Overnight run finished at <time>".
