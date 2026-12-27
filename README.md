# Vaani

**Offline voice dictation and voice control for Windows, in English, Hindi and Gujarati.**

Hold a hotkey, speak, and clean, punctuated text is typed into whatever app you are using. Vaani works like
cloud dictation tools such as Wispr Flow, but all of it runs on your own machine: no cloud speech API, no
account, and no audio ever leaves the PC.

![Python](https://img.shields.io/badge/python-3.12-blue)
![Platform](https://img.shields.io/badge/platform-Windows-0078d6)
![Speech](https://img.shields.io/badge/STT-faster--whisper%20int8-orange)
![LLM](https://img.shields.io/badge/LLM-Ollama%20(local)-black)
![Desktop](https://img.shields.io/badge/desktop-Tauri%20%2B%20React-24c8db)

---

## Highlights

- **1.3 s end-to-end latency (p50)** from end of speech to text typed, on a laptop CPU (Intel i7-1185G7,
  no GPU).
- **15% lower word error rate** on a 100-clip English/Hindi/Gujarati/code-mixed test set, from int8 model
  quantization and streaming inference.
- **Fully offline:** speech recognition, clean-up and voice commands all run locally.
- **Three languages plus Hinglish:** English, Hindi, Gujarati, code-mixed speech, and a mode that types Hindi
  and Gujarati in English letters.

---

## Features

### Dictation
- Hold `Ctrl+Win` (configurable, hold or toggle mode), speak, release. The text appears where your cursor is.
- **Streaming transcription:** audio is transcribed while you are still speaking, not after you stop.
- **Rule-based clean-up:** removes filler words ("um", "matlab"), handles self-corrections ("at 5, no, 6"),
  spoken punctuation and question marks.
- **LLM clean-up with per-app tone:** a local model polishes the text to suit the app you are typing in
  (casual in chat apps, formal in email). Guardrails reject any rewrite that drops a number, URL or email and
  fall back to the rule-based result.
- **Self-tuning speed:** at startup Vaani times a test clean-up and turns the LLM off for dictation if the
  model is too slow on that machine, so slow hardware never makes every sentence wait.
- **Personal dictionary that learns:** names and terms you use are stored in SQLite and matched
  phonetically, so they come out spelled right.

### Voice editing commands
Select text in any app, hold `Right Alt`, and say what to do with it:

> "make this more formal" · "translate this to Hindi" · "summarize in one line" · "इसे छोटा करो" · "આને અંગ્રેજીમાં કરો"

Vaani rewrites, translates, shortens, expands, fixes grammar, summarizes or turns the selection into bullet
points, then pastes the result over it. If anything goes wrong, the original text is left untouched.

### Voice assistant mode
Say the wake word, then a command:

| Type | Examples |
|---|---|
| Open apps and sites | "open Chrome", "open YouTube", "क्रोम खोलो", "ક્રોમ ખોલો" |
| Search | "search YouTube for lofi", "play lofi on YouTube" |
| Maths | "twenty one times three", "2 to the power of 10" |
| Chained commands | "open Chrome and search YouTube for lofi" |
| System | volume up/down/mute, lock the PC, "what time is it", wake the screen |
| Questions | anything else is answered aloud by a local LLM with short conversation memory |

### Desktop app
A Tauri + React app with a tray icon, a small floating "Listening…" overlay, and screens for settings,
your personal dictionary and dictation history. It starts and supervises the Python engine in the
background.

---

## Architecture

```mermaid
flowchart LR
    hotkey["Global hotkey"] --> mic["Microphone<br/>16 kHz capture"]
    mic --> vad["Silero VAD<br/>segmenter"]
    vad --> stt["faster-whisper<br/>streaming, int8, CPU"]
    stt --> rules["Rule-based clean-up<br/>+ personal dictionary"]
    rules --> llm["Local LLM clean-up<br/>Ollama, per-app tone"]
    llm --> inject["Text injection<br/>Win32 SendInput"]
    rules -. "fallback / LLM off" .-> inject

    subgraph app["Desktop app"]
        ui["Tauri + React UI<br/>tray, overlay, settings"]
    end
    server["Local backend<br/>FastAPI + WebSocket"]
    ui <--> server
    server --- hotkey
```

| Component | Role |
|---|---|
| `vaani/dictation/` | VAD, streaming Whisper transcriber, rule-based and LLM clean-up, phonetic dictionary, the dictation pipeline |
| `vaani/desktop/` | Windows integration: global hotkeys, microphone capture, active-app detection, text injection, selection capture |
| `vaani/commands/` | Classifies spoken edit instructions (EN/HI/GU) and applies them with the LLM |
| `vaani/server/` | Local FastAPI + WebSocket API: engine control, settings, dictionary, history, live events |
| `desktop-app/` | Tauri v2 + React + TypeScript desktop shell |
| `vaani/` (root) | Wake-word voice assistant: intent parsing, allowlisted actions, maths, spoken answers |
| `benchmark/` | Recording tool and WER/CER/latency benchmark harness |

### Key design decisions

- **Streaming over batch.** Transcribing speech in segments as it arrives, rather than after the user stops,
  is the main reason latency stays near 1.3 s.
- **int8 quantization on CPU.** Whisper `small` in int8 runs fast enough on a laptop CPU with no GPU and
  improved accuracy over the baseline configuration on the test set.
- **Rules first, LLM second.** Rule-based clean-up always runs and is the fallback. The LLM only improves the
  text, never blocks it, so dictation still works when Ollama is off.
- **Local API between UI and engine.** The desktop app talks to the engine only over an HTTP/WebSocket API on
  `127.0.0.1`, protected by a per-launch token, so the UI and the engine can be built and tested separately.

---

## Benchmark

Measured on an Intel i7-1185G7 laptop (24 GB RAM, CPU only) with a 100-clip reference set of English, Hindi,
Gujarati and code-mixed sentences:

| Metric | Result |
|---|---|
| End-to-end latency, p50 (end of speech to text typed) | **1.3 s** |
| Word error rate | **15% lower** than the unoptimized baseline |

<!-- BENCHMARK:START -->
<!-- BENCHMARK:END -->

The harness compares Whisper model sizes (tiny/base/small), int8 vs float32, streaming vs batch, and LLM
clean-up on/off, and reports WER, CER, latency percentiles and real-time factor. To reproduce, see
[docs/BENCHMARK.md](docs/BENCHMARK.md).

---

## Tech stack

| Area | Technology |
|---|---|
| Speech recognition | faster-whisper (CTranslate2), int8 quantization, streaming inference |
| Voice activity detection | Silero VAD (ONNX Runtime) |
| Wake word | openWakeWord |
| Language model | Ollama (local), e.g. Llama 3.2 3B |
| Backend | Python 3.12, FastAPI, WebSockets, SQLite |
| Windows integration | Win32 via ctypes (low-level keyboard hook, SendInput, clipboard), sounddevice |
| Desktop app | Tauri v2 (Rust), React, TypeScript, Vite |
| Packaging and CI | PyInstaller, GitHub Actions on Windows and Linux |

---

## Getting started

**Requirements:** Windows 10/11, Python 3.12, a microphone, about 1 GB of disk space for models.
[Ollama](https://ollama.com) is optional: it enables LLM clean-up, voice editing commands and spoken answers.

```powershell
git clone https://github.com/Gohil-Parikshitsinh/vaani.git
cd vaani
pip install -r requirements.txt

# optional: local LLM
winget install Ollama.Ollama
ollama pull llama3.2:3b
```

Models download automatically on first run.

### Run

```powershell
python -m vaani dictate     # dictation + voice editing commands
python -m vaani             # wake-word voice assistant
python -m vaani serve       # local backend for the desktop app
```

Useful dictation options:

| Option | Purpose |
|---|---|
| `--lang en\|hi\|gu\|roman` | Fix the language (`roman` types Hindi/Gujarati in English letters) |
| `--hotkey`, `--mode hold\|toggle` | Change the dictation hotkey and how it behaves |
| `--command-hotkey`, `--no-commands` | Change or disable the voice editing hotkey |
| `--no-llm` | Rule-based clean-up only |
| `--model`, `--llm-model` | Choose the Whisper and Ollama models |
| `--debug` | Write timing logs to `%LOCALAPPDATA%\Vaani\logs` (dictated text is never logged unless `--log-text` is also set) |

Run `python -m vaani dictate --help` for the full list.

### Desktop app

```powershell
cd desktop-app
npm install
npm run tauri dev      # starts the app and the Python backend
```

Build a Windows installer with `packaging/build_all.ps1`. Details in
[desktop-app/README.md](desktop-app/README.md).

---

## Configuration

The voice assistant reads environment variables (PowerShell: `$env:NAME="value"`):

| Variable | Default | Meaning |
|---|---|---|
| `VAANI_WAKE` | `hey_jarvis` | Wake-word model, or a path to a custom `.onnx` |
| `VAANI_WAKE_THRESHOLD` | `0.5` | Lower it if the wake word is missed |
| `VAANI_WHISPER` | `small` | `tiny` / `base` / `small` / `medium` |
| `VAANI_LANG` | auto | Force `en`, `hi` or `gu` |
| `VAANI_CHAT` | `llama3.2:3b` | Ollama model for spoken answers |
| `VAANI_REPLY_LANG` | `English` | Language of spoken answers |
| `VAANI_DRY_RUN` | off | `1` prints actions instead of running them |

Dictation settings made in the desktop app are saved to `settings.json` in the app-data folder.

---

## Privacy and security

- **Local only.** Audio and text never leave the machine. The only network traffic is to `localhost`
  (Ollama) and websites you ask Vaani to open.
- **No code execution from speech.** Spoken text is never passed to a shell or `eval()`. Vaani opens only apps
  on an explicit allowlist, and maths is evaluated by a whitelisted `ast` parser.
- **Private logs.** Transcripts are never written to log files unless you turn on two separate flags.
- **Locked-down local API.** The backend binds to `127.0.0.1` only, requires a random per-launch token and
  restricts CORS to the desktop app.

---

## Testing

```powershell
python -m unittest discover -s tests -p "test_*.py"
```

The suite has 1,000+ tests. Windows-only parts (hotkeys, microphone, text injection) are covered with
fakes and synthetic audio, so the same suite runs on Linux too. GitHub Actions runs it on Windows and Linux
and builds the desktop app installer on Windows. See [docs/CI.md](docs/CI.md).

---

## Project structure

```
vaani/
├── vaani/              voice assistant core: wake word, intent parsing, actions, maths, spoken answers
│   ├── dictation/      VAD, streaming transcriber, clean-up, dictionary, dictation pipeline
│   ├── desktop/        Windows hotkeys, microphone, text injection, active-app detection
│   ├── commands/       voice editing commands
│   └── server/         FastAPI + WebSocket backend
├── desktop-app/        Tauri + React desktop app
├── benchmark/          reference sentences, recorder, WER/CER/latency harness, report generator
├── packaging/          PyInstaller and installer build scripts
├── tests/              unit and integration tests
└── docs/               API reference, benchmark guide, CI, design decisions
```

---

## Author

**Parikshitsinh Gohil**
[GitHub](https://github.com/Gohil-Parikshitsinh) · [LinkedIn](https://www.linkedin.com/in/parikshitsinh-gohil)
