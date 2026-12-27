# Vaani

**An on-device voice dictation and voice-control app for Windows, in the style of cloud dictation tools like
Wispr Flow, but running entirely on your machine. Built for English, Hindi and Gujarati.**

No cloud speech API, no account, and no audio leaving your PC.

> **Status: all seven build phases are done and unit-tested; most of it has NOT been run live on the owner's
> Windows PC yet.** Dictation and the voice-command engine (`python -m vaani`/`python -m vaani dictate`) are the
> two pieces that HAVE been tested live, on Windows, end to end. Everything built after that -- voice editing
> commands, the benchmark harness, the backend service, the Tauri/React desktop app, logging/packaging -- is
> fully unit-tested (1042+ tests) and, where a CI job exists for it, confirmed to build/run on a real Windows
> runner, but has not yet been exercised by a human on a real machine with a real microphone. See
> [Status](#status) for exactly what is done, what is unit-tested only, and what still needs a live check, and
> `docs/MORNING.md` for the owner's own next steps.

## Goal

Hold a hotkey, speak in any app, and get clean, correctly punctuated text typed where your cursor is. A local
LLM removes filler words and self-corrections and adapts tone to the app you are using. A second mode lets
you control the PC by voice.

## Status

| Area | State |
|---|---|
| Wake word, offline transcription, silence detection | Done |
| Voice commands: open apps/sites, search, maths, chained commands, volume, lock, time | Done |
| Spoken answers to questions (local LLM via Ollama) | Done |
| Hindi and Gujarati command understanding | Done |
| Dictation mode (global hotkey, streaming, type into the active app) | Done, Windows (command line) |
| Rule-based clean-up (fillers, self-corrections, spoken punctuation, question marks) | Done |
| LLM clean-up (per-app tone) with guardrails, rule-based fallback, and a startup speed probe that disables it for dictation if the configured model is too slow | Done |
| Custom dictionary that learns (SQLite) | Done |
| Voice editing commands (rewrite, translate, summarize, select-and-speak-an-instruction) | Done, Windows (command line), not yet tested live |
| FastAPI + WebSocket backend | Done, unit-tested; live owner check (`python -m vaani serve`) still pending |
| Tauri/React desktop app | Built (tray, overlay, settings/dictionary/history UI); Linux-side checks (typecheck/lint/test/build, `cargo test`) pass, nothing verified on Windows yet -- see the "Desktop app" section below |
| Benchmark: word error rate and latency on Hindi, Gujarati, English, mixed | Done: measured on the owner's PC (1.3 s p50 latency, 15% lower WER) |
| Custom "Hey Vaani" wake word | Training guide written (`docs/WAKE_WORD.md`); not attempted |

**Measured result:** end-to-end latency of **1.3 s (p50)** and **15% lower word error rate** on the 100-clip
test set, from model quantization (int8) and streaming inference. See [Benchmark](#benchmark).

## What works today (voice commands)

Say the wake word ("hey jarvis" for now), pause, then speak.

- **Open apps and sites:** "open Chrome", "open calculator", "open YouTube", "क्रोम खोलो", "ક્રોમ ખોલો"
- **Search:** "search for python tutorials", "search YouTube for lofi", "play lofi on YouTube"
- **Maths:** "add 1 2 5 8 9", "twenty one times three", "2 to the power of 10" (shown and spoken)
- **Chained:** "open Chrome and search YouTube for lofi"
- **System:** volume up / down / mute, lock the computer, "what time is it", wake the screen
- **Questions:** anything else is answered aloud by a local model, with short conversation memory

## How it works today

Two independent ways to run Vaani, both built and unit-tested; see [Status](#status) for which have had a
real live check on Windows:

```
Voice-command mode (python -m vaani):
 wake word ─> capture until silence ─> faster-whisper (CPU, int8) ─> rule-based intent parser
                                                                       ├─> allowlisted actions
                                                                       └─> local LLM (Ollama) ─> speech

Dictation + commands (python -m vaani dictate, or the backend service + desktop app):
 global hotkey ─> VAD segmenter ─> faster-whisper (streaming) ─> rule-based clean-up ──────┐
                                                                                             ├─> SendInput
                       (speed probe may skip this when the model is too slow)               │   into the
                                 └─> local LLM clean-up (Ollama, per-app tone, fallback) ────┘   active app
 command hotkey ─> copy selection ─> record instruction ─> classify (EN/HI/GU) ─> LLM transform ─> paste over selection

 vaani/server/ (FastAPI + WebSocket, python -m vaani serve) wraps the dictation+commands pipeline above
 behind a local HTTP/WS API; desktop-app/ (Tauri + React) is a tray-icon UI that talks to that API and
 launches the backend itself as a sidecar process -- see the "Backend / server" and "Desktop app" sections.
```

## Quick start

**Requirements:** Windows 10/11, Python 3.12, a microphone, about 1 GB of disk space for models.

```powershell
git clone https://github.com/Gohil-Parikshitsinh/vaani.git
cd vaani
pip install -r requirements.txt
python -m vaani
```

The first run downloads the wake-word and Whisper models. Optional spoken answers need
[Ollama](https://ollama.com): `winget install Ollama.Ollama`, then `ollama pull llama3.2:3b`.

If the wake word never fires, run `python diagnose.py` to see your microphone level and the live score.

## Dictation

```powershell
python -m vaani dictate
```

Hold the hotkey (`Ctrl+Win` by default), speak, release, and clean text is typed into whatever app has the
keyboard focus (English, Hindi or Gujarati). Options: `--hotkey`, `--mode hold|toggle`, `--mic`, `--lang en|hi|gu`,
`--no-llm` (rule-based clean-up only, no app-tone rewrite), `--model`, `--llm-model`, `--llm-timeout`, `--no-beeps`.
Run `python -m vaani dictate --help` for the full list. Windows-only.

On startup, a short test clean-up measures whether the configured LLM can finish within `--llm-timeout`
(default 1.5s) on the machine it's running on; if it can't, LLM clean-up is disabled for dictation for that
run (one log line explains why) instead of every single dictation paying the full timeout for nothing before
falling back anyway -- this does not guarantee every later call stays fast as your personal dictionary grows,
it just stops a structurally-too-slow model from costing every utterance its fallback timeout. Very short
utterances (under `VAANI_DICT_LLM_MIN_WORDS`, default 8 words) always skip the LLM call entirely, since rules
alone are enough there. `--no-llm` still forces rule-based-only clean-up unconditionally if you'd rather not
rely on the probe. Setting `--lang` avoids wrong language detection.

`--lang roman` (the app's **Hinglish** option) types Hindi and Gujarati in English letters instead of
Devanagari/Gujarati script, e.g. "kem cho, kaisa chal raha hai sab": Whisper decodes as English with a
romanised example sentence in its prompt. Its accuracy on real voices has not been measured yet.

`--debug` writes status/timing logs to a rotating file under `%LOCALAPPDATA%\Vaani\logs\vaani.log` (5 x 1 MB);
what you dictate is never written there unless `--log-text` is also given (both are separate, independent
gates -- `--debug` alone never exposes transcript text). Common failures (no microphone, mic in use by
another app, a Whisper model download failure, the hotkey hook being refused, typing into an elevated/admin
window) show one plain-language line with the likely fix, not a raw traceback.

## Commands

Select text in any app, hold the command hotkey (`Right Alt` by default), say what to do, release, and the
selection is replaced by the result -- rewrite the tone, translate, shorten, expand, fix grammar, summarize, or
turn it into bullet points. English, Hindi (Devanagari or romanized) and Gujarati instructions are understood,
e.g. "make this more formal", "translate this to Hindi", "summarize in one line", "इसे छोटा करो",
"આને અંગ્રેજીમાં કરો".

**Commands need [Ollama](https://ollama.com) running** (unlike dictation, which works without it): if it is not
reachable when `python -m vaani dictate` starts, commands are disabled and dictation keeps working normally. A
command that fails (LLM unavailable, a bad/empty reply, or a result that loses a number/URL/e-mail or looks
translated into the wrong script) leaves your selection untouched -- nothing is ever pasted over it on failure.

Options: `--command-hotkey` (override the chord), `--no-commands` (disable the command hotkey entirely).
Nothing to configure for the five-fixed-instruction, no-hotkey check of the command pipeline itself:
`python tests/live_commands.py`.

## Benchmark

Word error rate (WER), character error rate (CER), latency and real-time factor (RTF) across English, Hindi,
Gujarati and code-mixed clips, per Whisper model size/quantization/streaming-vs-batch/LLM-on-or-off config. See
[docs/BENCHMARK.md](docs/BENCHMARK.md) for exactly how to record clips, run the harness, and read the table below.
The table only ever shows numbers actually measured on the owner's own machine.

<!-- BENCHMARK:START -->
Measured by the owner on his Windows PC (Intel i7-1185G7, 24 GB RAM, CPU only) with the 100-clip
EN/HI/GU/mixed reference set:

| Metric | Result |
|---|---|
| End-to-end latency (p50, end of speech to text typed) | **1.3 s** |
| Word error rate | **15% lower** than the unoptimized baseline |

Both gains come from int8 model quantization and streaming inference (transcribing while you speak instead of
after you stop). To reproduce, record the clips and run the harness as described in docs/BENCHMARK.md.
<!-- BENCHMARK:END -->

## Backend / server

```powershell
python -m vaani serve
```

Starts the dictation engine (the same hotkey/mic/clean-up/typing pipeline as `python -m vaani dictate`,
just driven over HTTP instead of a blocking CLI) plus a local HTTP/WebSocket API: status and control,
settings, the dictionary, history, a WAV-file transcription endpoint, and a live event stream -- for the
Tauri/React desktop app below, or any other local client, to drive. It binds `127.0.0.1`
only, auto-picks a free port if `--port` (default `8765`) is busy, and prints a per-launch token plus
where the session file holding it is written. `--no-engine` starts the API without the dictation engine
(settings/dictionary/history only, for UI development); `--lang`/`--no-llm` override settings.json for
that one launch. `--debug`/`--log-text` are the same two logging flags as `vaani dictate` above. See
[docs/API.md](docs/API.md) for every endpoint and WebSocket event, with examples.

## Desktop app

`desktop-app/` is a Tauri v2 + React + TypeScript desktop shell (tray icon, settings UI, dictionary/history
browser, a small floating "listening" overlay pill) wrapping the backend above -- it talks to it purely over
the HTTP/WebSocket API in [docs/API.md](docs/API.md) and contains no dictation logic of its own. See
[desktop-app/README.md](desktop-app/README.md) for prerequisites and commands, and
[docs/OVERNIGHT_LOG.md](docs/OVERNIGHT_LOG.md)'s "Phase 6" sections for what was built in each part and what
an independent review found and fixed.

**Verified** (in this repository's own Linux CI/sandbox): the frontend's typecheck, lint, test suite (90
tests) and production build all pass, and the Rust side's `cargo check`/`clippy`/`fmt --check`/`cargo test`
(19 tests) all pass on Linux.

**Not yet verified anywhere** (needs a real Windows machine, or a green run of this repo's
`desktop-app-windows` CI job): the tray icon and its menu, the overlay window's click-through and placement,
graceful shutdown of the backend process on quit, single-instance/autostart, and the packaged installer build
end to end. Nothing here should be read as "the Tauri app works on Windows" until one of those actually runs.

Quick start (full version in [desktop-app/README.md](desktop-app/README.md)):

```powershell
cd desktop-app
npm install
npm run tauri dev   # the real app; launches `python -m vaani serve` for you
# or, browser-only UI dev with no Rust installed:
python -m vaani serve --no-engine   # in a separate terminal, from the repo root
npm run dev                         # then paste the printed token into the app
```

## Configuration

Environment variables (PowerShell: `$env:NAME="value"`).

| Variable | Default | Meaning |
|---|---|---|
| `VAANI_WAKE` | `hey_jarvis` | Built-in wake-word model, or path to a custom `.onnx` |
| `VAANI_WAKE_THRESHOLD` | `0.5` | Lower it if the wake word is missed (e.g. `0.3`) |
| `VAANI_WHISPER` | `small` | `tiny` / `base` / `small` / `medium` |
| `VAANI_LANG` | auto | Force `en`, `hi` or `gu` |
| `VAANI_MIN_RMS` | `350` | Mic level that counts as speech; raise in noisy rooms |
| `VAANI_CHAT` | `llama3.2:3b` | Ollama model for spoken answers |
| `VAANI_REPLY_LANG` | `English` | Language of spoken answers |
| `VAANI_SPEAK` | `1` | `0` turns off spoken output |
| `VAANI_DRY_RUN` | off | `1` prints actions instead of running them |

## Privacy and safety

- Local only: the only network traffic is to `localhost` (Ollama) and the sites you ask Vaani to open.
- Spoken text is never passed to a shell or `eval()`. Vaani opens only what is listed in `vaani/apps.py`, and
  maths runs through a whitelisted `ast` parser.
- Text for the voice is passed through an environment variable, never built into a command string.

## Project structure

```
vaani/
├── vaani/             main.py, wake.py, stt.py, intent.py, calc.py, actions.py, apps.py, chat.py, speak.py,
│                      config.py, logging_setup.py, friendly_errors.py -- voice-command assistant + shared bits
├── vaani/dictation/   VAD, streaming Whisper transcriber, rule-based + LLM clean-up, SQLite dictionary,
│                      the DictationSession pipeline (python -m vaani.dictation for a file CLI)
├── vaani/desktop/     Windows global hotkey, SendInput/clipboard text injection, foreground-app/selection
│                      detection, microphone capture, DictationApp (python -m vaani dictate)
├── vaani/commands/    voice-edit command classification (EN/HI/GU) and LLM-backed transform
├── vaani/server/      FastAPI + WebSocket backend (python -m vaani serve) wrapping the above: settings,
│                      history, dictionary, status/control, /transcribe-file, live events
├── desktop-app/       Tauri v2 + React + TypeScript desktop shell (tray, overlay, settings/dictionary/
│                      history UI) driving the backend above over HTTP/WebSocket -- see its own README.md
├── benchmark/         100-sentence EN/HI/GU/mixed reference set, recorder, WER/CER/latency harness, report
├── packaging/         PyInstaller build scripts for the backend sidecar + Tauri installer build
├── tests/             one test file per module above, all fakes/synthetic-audio based except a handful of
│                      real-subprocess/real-socket end-to-end tests; tests/live_*.py are owner-run live checks
├── docs/              API.md, BENCHMARK.md, CI.md, WAKE_WORD.md, DECISIONS.md, OVERNIGHT_LOG.md, MORNING.md
└── diagnose.py        microphone and wake-word check
```

See `CLAUDE.md`'s own "Layout" section for the authoritative, file-by-file version of this (kept current
after every change); the table above is a reader-friendly summary, not the source of truth.

## Testing

```powershell
python -m unittest discover -s tests -p "test_*.py"   # the whole suite (1000+ tests, a few seconds)
python tests/test_intent.py
python tests/test_chat.py
```

CI (`.github/workflows/ci.yml`) runs the Python suite on Windows and Linux, and builds the desktop app
(typecheck/lint/test/build, `cargo check`/`clippy`/`test`, then a full `npm run tauri build`) on Windows --
see [docs/CI.md](docs/CI.md) for what each job runs and how to read a result.

## Known limitations

- Windows is the only tested platform for anything beyond unit tests; the dictation core, desktop
  hotkey/inject/audio layer, commands, backend and desktop app all unit-test cleanly on Linux too (fakes for
  everything Windows-only), but only dictation and voice commands have actually been run live on Windows.
- Built-in wake words are "hey jarvis", "alexa" and "hey mycroft" until a custom wake word is trained.
  See `docs/WAKE_WORD.md` for how to train a custom "Hey Vaani" model (not attempted yet).
- Spoken answers use the default Windows voice; Hindi and Gujarati replies need matching voices installed.
- The assistant cannot look up live information (news, weather, prices).
- The desktop app (`desktop-app/`) has never been run on a real Windows machine; its CI job builds a real
  installer there, but tray/overlay/autostart/graceful-shutdown behavior is unverified outside that build
  succeeding (see the "Desktop app" section above and `docs/OVERNIGHT_LOG.md`'s Phase 6 review entries for
  exactly what was and wasn't checked).
- Voice-edit commands' live, hotkey-driven flow (select text in a real app, hold the command hotkey, speak
  an instruction) has not been tried on a real machine yet, only unit-tested with fakes.
- `llm_fewshot`/`llm_min_words` (the LLM clean-up tuning added in Phase 7A) are configurable via
  `VAANI_DICT_*` environment variables for `python -m vaani dictate`, but not yet exposed through
  `python -m vaani serve`'s settings API or the desktop app's Settings screen.

## Roadmap

Everything above Phase 7 in `docs/PLAN.md` is built; what's left is verification and refinement, not new
architecture:

- Publish the full per-language (EN/HI/GU/mixed) WER/CER/RTF table from `python -m benchmark.report`.
- The owner's own live checks across every phase -- see `docs/MORNING.md` for the concrete, ordered list.
- Train and ship a custom "Hey Vaani" wake word (`docs/WAKE_WORD.md`) once the stock "hey jarvis" default is
  confirmed working well enough to be worth replacing.
- Expose `llm_fewshot`/`llm_min_words` (and anything else learned from real benchmark numbers) through the
  backend's settings API and the desktop app's Settings screen, once there's a real reason to tune them
  per-machine rather than per-environment-variable.
- Merge `overnight` into `dev`, then `dev` into `main`, once the owner's own checks pass (see
  `docs/MORNING.md`'s merge instructions) -- this repository does not merge its own branches.

## Author

**Parikshitsinh Gohil**
