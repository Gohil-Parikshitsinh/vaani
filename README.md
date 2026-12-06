# Vaani: wake-word voice assistant (prototype)

Say the wake word, then a command ("open Chrome", "search for python tutorials", "wake up").
Everything runs offline: openWakeWord (wake word), faster-whisper (speech to text), rule-based
intent parsing in English/Hindi/Gujarati, with an optional Ollama fallback.

## Run

    python -m venv .venv
    .venv\Scripts\activate          # Windows  (macOS/Linux: source .venv/bin/activate)
    pip install -r requirements.txt
    python -m vaani

First run downloads the wake-word and Whisper models. Try `VAANI_DRY_RUN=1 python -m vaani`
to print actions without launching anything.

## Commands

- Apps and sites: "open Chrome", "open calculator", "open YouTube", "क्रोम खोलो", "ક્રોમ ખોલો"
- Search: "search for python tutorials", "search YouTube for lofi", "play lofi on YouTube"
- Maths (answer is printed and spoken): "1 plus 1", "1+2+5+8+9", "add 1 2 5 8 9",
  "twenty one times three", "100 divided by 4", "2 to the power of 10"
- System: "volume up", "volume down", "mute", "lock the computer", "what time is it", "wake up"
- Chained: "open Chrome and search YouTube for lofi", "open calculator then open YouTube"
- Q&A: anything else ("who wrote the Ramayana", "what's a good pasta recipe") is sent to a local
  Ollama model and the reply is spoken sentence by sentence, with a few turns of memory so
  follow-ups like "and when was it written" work. Needs Ollama installed and running:

      winget install Ollama.Ollama
      ollama pull llama3.2:3b

  If Ollama isn't running, Vaani says so instead of crashing. `VAANI_DRY_RUN=1` never calls the
  model -- it just prints what would have been asked.

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| VAANI_WAKE | hey_jarvis | built-in model name, or path to a custom .onnx (e.g. a "donna" model) |
| VAANI_WHISPER | small | tiny / base / small / medium |
| VAANI_LANG | auto | force en / hi / gu if auto-detect misfires |
| VAANI_MIN_RMS | 350 | raise it if background noise keeps the capture going |
| VAANI_OLLAMA | unset | e.g. llama3.2:3b to handle commands the rules miss |
| VAANI_CHAT | llama3.2:3b | Ollama model used to answer free-form questions |
| VAANI_REPLY_LANG | English | language the assistant replies in for Q&A |
| VAANI_SPEAK | 1 | 0 = don't speak maths answers / the time / Q&A replies aloud |
| VAANI_DRY_RUN | 0 | 1 = print instead of run (never calls Ollama for Q&A) |

## Notes

- Built-in wake words are "hey jarvis", "alexa", "hey mycroft". "Donna" needs a custom model
  (openWakeWord has a training notebook), then set VAANI_WAKE to its .onnx path.
- Vaani only opens things listed in `vaani/apps.py` (add yours in an `apps.json`). Spoken text is
  never run as a command.
- "Wake screen" works only when the computer is on (display asleep). It can't power on a machine
  that is off or suspended. On Linux it needs X11.
- Tests: `python tests/test_intent.py`, `python tests/test_chat.py` (the latter uses a fake local
  HTTP server, not real Ollama)
