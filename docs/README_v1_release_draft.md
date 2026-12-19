<!-- RELEASE DRAFT. Publish only after dictation mode, the desktop app and the benchmark are built.
     1. Replace every {{PLACEHOLDER}} with a number you measured yourself.
     2. Every parameter below (thresholds, chunk sizes, schemas, ports) is a DESIGN TARGET: edit it so it
        matches the final code before publishing.
     3. The platform table must only say "Yes" for platforms you actually tested. -->

# Vaani

**On-device AI voice dictation agent: speak in any app, get clean text. Offline, private, multilingual
(English, Hindi, Gujarati).**

Vaani is a cross-platform, system-wide dictation agent. Hold a global hotkey, speak, and polished text is
typed into whatever application has focus. Speech recognition (Whisper) and text clean-up (a local LLM) run
entirely on your machine, so it works offline and your audio is never uploaded.

---

## Table of contents

1. [Highlights](#highlights)
2. [System architecture](#system-architecture)
3. [Audio and speech pipeline](#audio-and-speech-pipeline)
4. [LLM post-processing](#llm-post-processing)
5. [Voice command mode](#voice-command-mode)
6. [Custom dictionary](#custom-dictionary)
7. [Multilingual support](#multilingual-support)
8. [Backend API](#backend-api)
9. [Data model](#data-model)
10. [Desktop app and text injection](#desktop-app-and-text-injection)
11. [Performance engineering](#performance-engineering)
12. [Evaluation methodology and results](#evaluation-methodology-and-results)
13. [Privacy and security](#privacy-and-security)
14. [Project structure](#project-structure)
15. [Setup](#setup)
16. [Configuration](#configuration)
17. [Testing](#testing)
18. [Design decisions](#design-decisions)
19. [Limitations](#limitations)

---

## Highlights

- **System-wide dictation** through global hotkeys (hold-to-talk or toggle); works in any app that accepts text
- **Real-time audio streaming** with Silero voice activity detection and VAD-endpointed segment transcription
- **Local, offline speech-to-text** with faster-whisper (CTranslate2) using int8 quantization
- **LLM post-processing** that removes filler words, resolves self-corrections and adapts tone to the active application
- **Voice command mode:** rewrite, translate and summarize selected text by voice
- **Self-updating custom dictionary** in SQLite, fed back into both recognition and clean-up
- **English, Hindi and Gujarati**, including code-mixed speech
- **Measured performance:** {{LATENCY_P50}} s end-to-end latency (p50) and a {{WER_GAIN}}% word-error-rate reduction on a
  100-clip test set through model quantization and streaming inference

## System architecture

Vaani is split into a thin native shell and a Python inference backend that talk over a local WebSocket.

```
┌─────────────────────────── Tauri desktop app (Rust + React) ───────────────────────────┐
│  global hotkeys · microphone capture (cpal) · active-window detection · text injection  │
│  React UI: tray menu, settings, dictionary editor, history, live status                 │
└───────────────┬──────────────────────────────────────────────▲──────────────────────────┘
                │ binary PCM16 frames + JSON control           │ JSON events (vad / partial / final)
                ▼  ws://127.0.0.1:{{PORT}}/ws                   │
┌──────────────────────────── Python backend (FastAPI) ──────────────────────────────────┐
│  ring buffer ─> Silero VAD ─> segmenter ─> faster-whisper ─┬─> post-processor ─> final text │
│                                                            └─> command interpreter          │
│  Ollama client (local LLM)      Dictionary service      Metrics / latency tracer            │
└──────────────────────────────────────────┬─────────────────────────────────────────────┘
                                           ▼
                              SQLite: dictionary · settings · history
```

**Why this split:** the shell owns everything that must be native and low-latency (hotkeys, microphone, window
focus, keystroke injection), while the backend owns everything that benefits from the Python ML ecosystem
(VAD, Whisper, LLM orchestration). The WebSocket keeps both sides loosely coupled and lets the UI be
swapped without touching the models.

## Audio and speech pipeline

### 1. Capture
- Microphone audio is captured by the shell at the device rate and resampled to **16 kHz, mono, 16-bit PCM**.
- Audio is streamed to the backend in **32 ms frames (512 samples)** as binary WebSocket messages, only while the
  hotkey is active.

### 2. Voice activity detection
- **Silero VAD** (ONNX) scores each 512-sample frame for speech probability.
- A hysteresis state machine turns frame scores into speech segments:
  speech starts when probability ≥ `vad_on` ({{VAD_ON}}) and ends after `min_silence_ms` ({{MIN_SILENCE}} ms) below `vad_off`
  ({{VAD_OFF}}); `speech_pad_ms` of padding is kept on both sides so word onsets are not clipped.
- Silence is never sent to Whisper, which both saves compute and avoids Whisper's well-known hallucinations
  on silent or noisy audio.

### 3. Streaming transcription
Whisper is an encoder-decoder model designed for 30-second windows, not a native streaming model. Vaani
streams at the **segment level**:

- When VAD closes a segment, that segment is transcribed immediately, without waiting for the hotkey to be released.
- The tail of the previous segment's text is passed as the decoder prompt so punctuation, casing and
  vocabulary stay consistent across segments (`condition_on_previous_text` is controlled per segment, not globally).
- Long unbroken speech is force-split at `max_segment_s` ({{MAX_SEG}} s) on the lowest-energy frame.
- Partial text is emitted to the UI as each segment completes; the final, cleaned text is emitted once the hotkey is released.

### 4. Recognition
- **faster-whisper** on **CTranslate2** with `compute_type="int8"` on CPU (`int8_float16` when a CUDA GPU is present).
- Decoding uses `beam_size={{BEAM}}`, `temperature=0.0` (no fallback re-decoding loops, which are the main source of
  latency spikes) and the VAD-trimmed audio.
- Language is either forced from settings or auto-detected on the first segment of an utterance and then locked for
  the rest of it, which avoids per-segment language flips.
- The model is loaded once at startup and **warmed up** with a dummy inference so the first real utterance does not
  pay the load cost.

## LLM post-processing

Raw Whisper output is accurate but reads like speech. A local LLM (via Ollama) turns it into writing.

**What it does**
- Removes filler words and false starts ("um", "like", "you know", "मतलब", "એટલે")
- **Resolves self-corrections:** "meet at five, no, six pm" becomes "meet at six pm"; detection is driven by
  correction markers ("no wait", "I mean", "sorry", "नहीं नहीं", "ना ना") plus few-shot examples
- Fixes punctuation, casing, numbers and lists
- **Adapts tone to the active application** (see profiles below)

**Prompt and output contract**
- `temperature=0`, small instruction-tuned model (default `{{LLM_MODEL}}`), output constrained to a JSON schema:
  `{"text": "<cleaned text>"}` so no preamble or commentary can leak into the typed text.
- Dictionary terms relevant to the utterance are injected into the prompt as "preserve these spellings".

**Guardrails (the LLM must never change meaning)**
- Length-ratio check: output shorter than {{MIN_RATIO}}× or longer than {{MAX_RATIO}}× the input is rejected.
- Entity check: digits, URLs, e-mail addresses and dictionary terms in the input must survive in the output.
- Timeout budget of {{LLM_TIMEOUT}} ms. On any failure, timeout or rejected output, Vaani falls back to a
  deterministic **rule-based cleaner** (regex filler removal, capitalization, punctuation), so dictation never blocks on the LLM.

**Tone profiles**

| Active application (detected by process name) | Profile |
|---|---|
| Mail clients | Formal, full sentences |
| Chat apps | Casual, short, minimal punctuation |
| Code editors / terminals | Verbatim, no capitalization or punctuation rewrites |
| Documents / notes | Neutral, paragraph formatting |

Profiles are editable in settings, and the mapping from process name to profile is user-configurable.

## Voice command mode

A second hotkey records an **instruction** instead of text to type.

1. The shell copies the current selection (preserving and restoring the clipboard).
2. The spoken instruction is transcribed and sent, together with the selected text, to the command interpreter.
3. The interpreter classifies the instruction (`rewrite`, `translate`, `summarize`, with parameters such as tone,
   target language or length) using a schema-constrained LLM call.
4. The transformed text replaces the selection.

Examples: "make this more formal", "translate this to Hindi", "translate to Gujarati", "summarize in two lines".
Commands that are not understood leave the selection untouched and show a notification.

## Custom dictionary

The dictionary stores names, jargon and product terms and is used at three points:

1. **Recognition:** the most relevant terms are injected into Whisper's initial prompt / hotwords, which biases
   decoding toward correct spellings.
2. **Clean-up:** the LLM is told to preserve these spellings, and a fuzzy matcher (Levenshtein distance plus phonetic keys)
   replaces near-miss tokens in the output with dictionary terms.
3. **Learning (self-updating):** after each dictation, candidate terms (capitalized or out-of-vocabulary tokens)
   are tracked in SQLite. A term is **promoted** into the dictionary once it has been seen at least
   {{PROMOTE_N}} times, or immediately when the user adds or corrects it in the UI. Terms unused for {{DECAY_DAYS}} days
   decay in ranking.

All dictionary data stays in the local SQLite file.

## Multilingual support

| Language | Whisper code | Script handling | Notes |
|---|---|---|---|
| English | `en` | Latin | Default |
| Hindi | `hi` | Devanagari | Romanized (Hinglish) input is transliterated by the post-processor if the user selects native script |
| Gujarati | `gu` | Gujarati | Lowest-resource of the three; the benchmark reports it separately |

- **Code-mixed speech:** language is locked per utterance, and the post-processor preserves English tokens inside
  Hindi/Gujarati sentences instead of translating them.
- Evaluation applies Unicode NFC normalization and a script-aware tokenizer so Indic word boundaries and
  digit variants (Latin vs Devanagari vs Gujarati digits) do not inflate WER.

## Backend API

Local only; bound to `127.0.0.1`.

**WebSocket `/ws`**

| Direction | Message | Purpose |
|---|---|---|
| client → server | `{"type":"start","mode":"dictation","lang":"auto","app":"<process>"}` | Begin a session |
| client → server | binary PCM16 frame (512 samples) | Audio |
| client → server | `{"type":"stop"}` | Hotkey released; flush and finalize |
| server → client | `{"type":"vad","speaking":true}` | Live speech indicator |
| server → client | `{"type":"partial","text":"..."}` | Segment-level text |
| server → client | `{"type":"final","text":"...","raw":"...","timings":{...}}` | Cleaned text plus per-stage latency |
| server → client | `{"type":"error","code":"..."}` | Recoverable error |

**REST**

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Model and Ollama status |
| GET / POST / DELETE | `/dictionary` | Manage terms |
| GET / PATCH | `/settings` | Language, model size, hotkeys, tone profiles |
| GET | `/history` | Recent dictations (can be disabled) |

## Data model

```sql
CREATE TABLE dictionary (
  id          INTEGER PRIMARY KEY,
  term        TEXT NOT NULL,
  language    TEXT,
  phonetic    TEXT,                       -- phonetic key for fuzzy matching
  source      TEXT CHECK (source IN ('manual','learned')),
  seen_count  INTEGER DEFAULT 0,
  last_used   TIMESTAMP,
  UNIQUE (term, language)
);

CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE history (
  id          INTEGER PRIMARY KEY,
  created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  app         TEXT,
  language    TEXT,
  raw_text    TEXT,
  final_text  TEXT,
  latency_ms  INTEGER
);
```

## Desktop app and text injection

- **Shell:** Tauri (Rust) with a React front end. Hotkeys use the global-shortcut plugin; microphone capture uses `cpal`.
- **Active application detection** (Windows): foreground window, then process ID, then executable name, used to pick the tone profile.
- **Text injection**

| Platform | Short text | Long text / fallback | Verified |
|---|---|---|---|
| Windows | `SendInput` with `KEYEVENTF_UNICODE` | Clipboard paste (`Ctrl+V`) with clipboard save/restore | {{yes/no}} |
| macOS | `CGEvent` keyboard events (Accessibility permission) | Clipboard paste | {{yes/no}} |
| Linux (X11) | `xdotool type` | Clipboard paste | {{yes/no}} |

Unicode keystroke injection is used for Devanagari and Gujarati text, which many apps handle better than synthetic
key codes. Wayland restricts global input injection and is not supported.

## Performance engineering

**Latency definition:** time from the moment speech ends (hotkey released) to the moment the final text is
inserted into the target application.

**Latency budget (p50, {{HARDWARE}})**

| Stage | Time |
|---|---|
| VAD endpoint decision | {{T_VAD}} ms |
| Whisper transcription of the last segment | {{T_STT}} ms |
| LLM post-processing | {{T_LLM}} ms |
| Text injection | {{T_INJECT}} ms |
| **Total** | **{{LATENCY_P50}} s** |

**Optimizations**
- **Quantization:** int8 weights via CTranslate2 cut model size and CPU inference time versus fp32, with the accuracy
  cost measured in the benchmark below.
- **Streaming inference:** segments are transcribed while the user is still speaking, so only the last segment sits on the critical path.
- **Deterministic decoding:** `temperature=0` and no fallback loop remove the long-tail latency spikes.
- **Warm models:** Whisper and the LLM are loaded and warmed at startup; Ollama keeps the model resident (`keep_alive`).
- **LLM budget with fallback:** a slow LLM never delays typing because the rule-based cleaner takes over.

## Evaluation methodology and results

**Test set:** 100 clips, 3 to 15 seconds each: 25 English, 25 Hindi, 25 Gujarati, 25 code-mixed.
Recorded by {{N_SPEAKERS}} speakers on {{MIC}} in {{NOISE_CONDITIONS}}. References are hand-transcribed and double-checked.

**Metrics**
- **WER** (and CER for Hindi and Gujarati) computed with `jiwer` after the normalization described above
- **Latency:** p50 and p95, measured end-to-end as defined above
- **Real-time factor** and peak memory

**Results**

| Configuration | EN WER | HI WER | GU WER | Mixed WER | Overall WER | Latency p50 |
|---|---|---|---|---|---|---|
| `small`, fp32, batch | {{ }} | {{ }} | {{ }} | {{ }} | {{ }} | {{ }} |
| `small`, int8, batch | {{ }} | {{ }} | {{ }} | {{ }} | {{ }} | {{ }} |
| `small`, int8, streaming | {{ }} | {{ }} | {{ }} | {{ }} | {{ }} | {{ }} |
| + post-processing | {{ }} | {{ }} | {{ }} | {{ }} | {{ }} | {{ }} |

**Reproduce:** `python -m benchmark.run --set data/testset --config configs/int8_streaming.yaml`

## Privacy and security

- Audio, transcripts, the dictionary and history never leave the device; there are no cloud APIs, accounts or telemetry.
- The backend listens on `127.0.0.1` only. WebSocket connections require a per-launch token, and CORS is restricted to the app origin.
- The LLM only returns text that is typed or substituted. It cannot call tools or run commands.
- History can be disabled or cleared from settings, and all data lives in one local SQLite file.

## Project structure

```
vaani/
├── backend/
│   ├── app/
│   │   ├── server.py          FastAPI app, WebSocket session handling
│   │   ├── audio/             ring buffer, Silero VAD, segmenter
│   │   ├── stt/               faster-whisper wrapper, warm-up, language lock
│   │   ├── llm/               Ollama client, prompts, guardrails, rule-based cleaner
│   │   ├── commands/          rewrite / translate / summarize interpreter
│   │   ├── dictionary/        SQLite service, fuzzy matcher, learning
│   │   └── metrics/           per-stage latency tracer
│   └── tests/
├── desktop/
│   ├── src-tauri/             Rust: hotkeys, capture, window detection, injection
│   └── src/                   React UI
├── benchmark/                 test-set tooling, WER and latency runner
└── docs/
```

## Setup

```powershell
git clone https://github.com/Gohil-Parikshitsinh/vaani.git
cd vaani

# backend
cd backend
pip install -r requirements.txt
python -m app.server

# desktop app (new terminal)
cd desktop
npm install
npm run tauri dev
```

Install [Ollama](https://ollama.com) and run `ollama pull {{LLM_MODEL}}` for clean-up and voice commands.
Whisper models download on first run.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `model_size` | `small` | Whisper size: `tiny` / `base` / `small` / `medium` |
| `compute_type` | `int8` | CTranslate2 precision |
| `language` | `auto` | `auto`, `en`, `hi`, `gu` |
| `hotkey_dictate` | {{HOTKEY_1}} | Hold-to-talk or toggle |
| `hotkey_command` | {{HOTKEY_2}} | Voice command mode |
| `llm_model` | `{{LLM_MODEL}}` | Ollama model for clean-up and commands |
| `llm_timeout_ms` | `{{LLM_TIMEOUT}}` | Budget before the rule-based fallback |
| `history_enabled` | `true` | Store dictation history locally |

## Testing

```powershell
pytest backend/tests          # VAD segmenter, guardrails, dictionary, command parser, protocol
python -m benchmark.run ...   # accuracy and latency benchmark
```

Unit tests cover the segmenter's hysteresis, the post-processing guardrails (including the fallback path), the fuzzy
dictionary matcher, the WebSocket protocol and command classification. The LLM is replaced by a fake server in tests.

## Design decisions

- **Whisper over cloud ASR:** offline operation and privacy were hard requirements, and Whisper covers Hindi and Gujarati.
- **faster-whisper (CTranslate2) over reference Whisper:** faster CPU inference and first-class int8 support.
- **Segment-level streaming over token-level streaming:** simpler and more stable, since Whisper is not natively streaming, and it removes most of the wait.
- **Local LLM with a deterministic fallback:** keeps everything private and guarantees dictation still works when the LLM is slow or wrong.
- **Tauri over Electron:** smaller footprint and direct native access (hotkeys, input injection) from Rust.
- **WebSocket between shell and backend:** low-overhead full-duplex audio and events, and the UI stays independent of the models.

## Limitations

- Gujarati accuracy is lower than English and Hindi (see the benchmark).
- Whisper can mis-transcribe proper nouns; the dictionary reduces but does not remove this.
- Text injection into elevated (administrator) windows and some secure input fields can be blocked by the OS.
- Wayland is not supported for global input injection.

## Author

**Parikshitsinh Gohil**