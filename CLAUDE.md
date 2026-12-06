# Vaani
Offline voice assistant for Windows (Python 3.12). Two planned modes in one app:
1. Assistant mode (built): wake word "hey jarvis" -> record command -> faster-whisper (CPU, int8)
   -> rule-based intent parser (English/Hindi/Gujarati) -> allowlisted actions.
2. Dictation mode (NOT built): hold a hotkey, speak, LLM (Ollama) cleans the text, type it into
   the active app. Shares the same audio capture and Whisper code.

## Layout
vaani/vaani/: wake.py, main.py (loop), stt.py, intent.py, calc.py, actions.py, speak.py, apps.py, config.py
tests/test_intent.py, diagnose.py (mic + wake score check)

## Rules
- Spoken text is never passed to a shell or eval(). Only open things listed in apps.py.
  Maths uses ast with a whitelist (calc.py). Keep it that way.
- Run on CPU (device="cpu"); CUDA libs are not installed.
- Settings come from environment variables in config.py. VAANI_DRY_RUN=1 prints instead of acting.
- Run tests: python tests/test_intent.py. Add a test for every new command.
- Machine: i7-1185G7, 24 GB RAM, Windows. Whisper "small" int8 is the default.
- Resume claims (latency, WER) must come from real measurements, never guesses.

## Next
Dictation mode, then Tauri/React tray UI, then measure latency and word error rate.