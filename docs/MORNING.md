# Good morning -- what happened overnight

Branch `overnight`, built autonomously while you slept, following `docs/prompts/30-OVERNIGHT-MASTER.md`.
Everything below is accurate as of commit `9944705` (`git log -1` on `overnight` to confirm you're reading
the same state). This file is the practical, "what do I actually do" version; `docs/OVERNIGHT_LOG.md` is the
full, blow-by-blow build log if you want the detail behind any line here, and `docs/DECISIONS.md` is every
judgment call made in your absence, with alternatives considered and why.

## 1. What was built, one line per phase

- **P0 -- CI on Windows**: `.github/workflows/ci.yml` now runs the whole test suite on a real Windows
  runner, not just Linux. Two real Windows-only bugs it immediately found (`ctypes` struct sizes, a
  CI-hang from a real synthetic Ctrl+C) are fixed.
- **Phase 3 -- Voice edit commands**: a second hotkey (`Right Alt` by default) lets you select text, speak
  an instruction ("make this more formal", "translate to Hindi", ...), and have the LLM rewrite it in
  place. English, Hindi and Gujarati instructions understood.
- **Phase 4 -- Benchmark harness**: a 100-sentence EN/HI/GU/mixed reference set, a guided recorder, and
  WER/CER/latency/RTF measurement tooling. **No real numbers exist yet** -- nobody has recorded the clips.
- **Phase 5 -- Backend service**: `python -m vaani serve` -- the same dictation engine, now behind a local
  FastAPI + WebSocket API (`docs/API.md`) instead of only a blocking CLI, for the desktop app (and anything
  else) to drive.
- **Phase 6 -- Desktop app**: `desktop-app/`, a Tauri v2 + React + TypeScript app -- tray icon, a floating
  "Listening..." overlay, and Home/Settings/Dictionary/History/About screens, all talking to the Phase 5
  backend. It launches and supervises the backend itself as a background process.
- **Phase 7 -- Polish and packaging**: the LLM clean-up now probes its own speed at startup and backs off
  automatically if it's too slow for your machine, instead of making every dictation pay a timeout for
  nothing; rotating log files (`%LOCALAPPDATA%\Vaani\logs\vaani.log`) and plain-language error messages for
  the common failures (no mic, mic in use, model download failure, hotkey refused, admin window); a
  PyInstaller build of the backend wired into the desktop app as a packaged installer; a training guide for
  a custom "Hey Vaani" wake word (not attempted -- see `docs/WAKE_WORD.md`).

Every phase went through the same process: built, full test suite run, then a **fresh, independent review**
(an agent that didn't write the code, looking specifically for bugs unit tests with fakes can't catch) before
moving on. The reviews found and fixed real bugs along the way -- see "Known issues and decisions" below for
the short version, `docs/OVERNIGHT_LOG.md` for the full account of each.

**Test/CI status as of this commit**: 1042 Python tests pass (`python -m unittest discover -s tests -p
"test_*.py"`), plus `test_intent.py`/`test_chat.py`. The desktop app's own suite: 90 frontend (Vitest) + 19
Rust (`cargo test`) tests pass. All three CI jobs (`python-windows`, `python-linux`, `desktop-app-windows`)
were green on the commit just before this one (`36e5c69`); **check the Actions tab for this exact commit
(`9944705`) before trusting that it still is** -- the desktop app's Tauri build was still running when this
file was written.

## 2. What was verified, and how -- vs. what needs your PC

**Verified here, in an unattended Linux sandbox with no microphone, no Windows, no display:**
- Every pure-logic test (VAD, cleanup, dictionary, protocol parsing, benchmark metrics, server API, Rust
  sidecar logic, etc.) via fakes/synthetic audio -- this is most of the test suite.
- Everything the real `python-windows` CI job covers: the real Win32 ctypes structs, the real keyboard hook,
  clipboard access, foreground-window detection -- these run on an actual Windows GitHub Actions runner,
  not this sandbox, so they're real Windows confirmation, just not *your* Windows PC.
- The desktop app's frontend (typecheck/lint/test/build) and Rust side (`cargo check`/`clippy`/`test`) on
  Linux, and the **full Tauri build + installer, on a real Windows runner** (`desktop-app-windows` CI job).

**NOT verified anywhere yet -- needs your PC specifically:**
- Dictation and voice commands (`python -m vaani`, `python -m vaani dictate`) themselves ARE already
  confirmed working live on your machine from earlier phases (Phase 2) -- that hasn't changed; new on top
  of it tonight, not yet tried live: the LLM speed probe's real behavior on your CPU, the new log files, the
  friendly error messages actually triggering correctly for a real failure.
- Voice edit commands' live, hotkey-driven flow (select real text in a real app, hold `Right Alt`, speak) --
  only unit-tested with fakes so far.
- The backend service (`python -m vaani serve`) running for real and being reachable from a browser.
- The desktop app's tray icon, overlay window, graceful shutdown, single-instance behavior, and autostart --
  the Tauri build itself is confirmed to succeed on Windows CI, but nobody has run the resulting app.
- Recording the benchmark clips and getting a single real WER/CER/latency number.

## 3. Quick check (about 10 minutes, nothing new to install if you already have Python/Ollama)

```powershell
git fetch
git checkout overnight
git pull
pip install -r requirements.txt
python -m vaani dictate --no-llm --lang en
```

Hold `Ctrl+Win`, speak, release, check the text lands correctly. Then, with Ollama running
(`ollama pull llama3.2:3b` if you haven't), try a voice edit command: select some text, hold `Right Alt`,
say "make this more formal", release.

Then, no Rust/Node needed, check the backend + browser UI:

```powershell
python -m vaani serve
```

Note the port it prints, open `http://127.0.0.1:<port>/health` in a browser -- should show
`{"ok": true, "version": "0.1.0"}`. For the actual desktop UI without installing Rust:

```powershell
cd desktop-app
npm install
npm run dev
```

(Needs Node.js, any current LTS.) Open the printed `http://localhost:5173` URL, then either append
`?token=<token>&port=<port>` from `python -m vaani serve`'s own printed session file, or paste the three
values into the app's own "Connect to the backend" form.

## 4. Full app check (needs Rust + Node, about 20-30 minutes the first time)

Install [Rust via rustup](https://rustup.rs/) and Node.js (any current LTS) if you don't have them, then:

```powershell
cd desktop-app
npm install
npm run tauri dev
```

This launches the real Tauri app -- it starts the backend for you (no need to run `python -m vaani serve`
separately), shows the tray icon, and the overlay should appear while dictating. This is the one thing in
this whole list that NOTHING in the sandbox could actually exercise -- please pay attention to: does the
tray menu work (Open Vaani / Pause-Resume / Language / Quit)? Does the overlay show/hide correctly without
stealing keyboard focus from whatever app you're dictating into? Does Quit actually stop the backend
process cleanly (check Task Manager for a lingering `python`/`vaani-backend` process after quitting)?

Alternatively, skip building locally and download the installer CI already built: go to the repo's
**Actions** tab, find the latest `desktop-app-windows` run for this branch, and download its
`vaani-desktop-windows` artifact (or from the command line: `gh run list --branch overnight`, then
`gh run download <run-id> --name vaani-desktop-windows`). **It is unsigned** -- Windows SmartScreen will
warn about it; "More info" -> "Run anyway" to proceed, same as any unsigned installer.

To build that installer yourself instead of downloading CI's:

```powershell
pip install -r requirements.txt -r requirements-build.txt
.\packaging\build_all.ps1
```

## 5. Known issues and decisions taken

Every genuinely ambiguous call made overnight is in `docs/DECISIONS.md` (date, decision, alternatives
considered, why) -- too many to repeat here, but a few worth knowing about specifically:

- **Two real bugs an independent review found and fixed in the desktop app** before you ever touch it: the
  overlay window would have stolen keyboard focus every time dictation started (now fixed), and the
  Windows graceful-shutdown mechanism for the backend process would almost certainly have been a no-op in
  a real release build (now fixed, but flagged as the one Rust fix this sandbox could never compile-check
  itself -- the Windows CI run is what actually proves it).
- **The LLM speed probe** (Phase 7A) prevents the common case -- a model that's structurally too slow for
  your CPU costing every single dictation its fallback timeout -- but it isn't a lifetime guarantee that
  every later call stays fast as your personal dictionary grows (each real clean-up call's prompt grows
  with matched dictionary terms; the probe's own test call doesn't). The per-call timeout/fallback still
  protects correctness either way.
- **`llm_fewshot`/`llm_min_words`** (new LLM tuning knobs) only work via `VAANI_DICT_*` environment
  variables on `python -m vaani dictate` today, not through the backend's settings API or the desktop app's
  Settings screen yet -- deliberate scope, not a bug.
- **Logging privacy**: `--debug` alone never writes what you dictate to the log file; `--log-text` is a
  separate, second switch that must also be on. This is enforced by one specific code path, not by the
  logging framework itself -- a future change elsewhere in the codebase that logs an exception message
  carrying real text would bypass it; nothing like that exists today (checked by hand), but it's a
  structural risk worth knowing about rather than assuming is impossible forever.
- **The packaged backend sidecar's exact placement** (whether the Tauri installer really puts the backend's
  supporting files next to its `.exe` the way the code assumes) could not be confirmed from this sandbox at
  all -- Tauri's own documentation site wasn't reachable. The `desktop-app-windows` CI job's `npm run tauri
  build` step is the first real test of this; if the packaged app can't find its own backend, this is the
  first place to look (`desktop-app/src-tauri/tauri.conf.json`'s `bundle.externalBin`/`resources`).

## 6. How to merge, once you're satisfied

```powershell
git checkout dev
git merge overnight
git push
```

Then, whenever you're ready to ship it further:

```powershell
git checkout main
git merge dev
git push
```

Nothing was pushed to `dev` or `main` overnight -- only to `overnight`, exactly as instructed. If something
above doesn't work the way this file says, that's real, useful information: open an issue or just tell
Claude Code what broke, with whatever error you saw, and the next session can dig in with that as a
starting point rather than guessing.

