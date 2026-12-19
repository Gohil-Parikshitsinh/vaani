"""Settings. Override any of them with environment variables."""
import os

SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms at 16 kHz; the frame size openWakeWord expects

# Wake word: a built-in openWakeWord model name ("hey_jarvis", "alexa", "hey_mycroft")
# or a path to a custom .onnx model (e.g. a "hey vaani" model you trained).
WAKE_MODEL = os.getenv("VAANI_WAKE", "hey_jarvis")
WAKE_THRESHOLD = float(os.getenv("VAANI_WAKE_THRESHOLD", "0.5"))

# Speech-to-text
WHISPER_MODEL = os.getenv("VAANI_WHISPER", "small")  # tiny / base / small / medium
LANGUAGE = os.getenv("VAANI_LANG") or None  # "en", "hi", "gu" or None for auto-detect

# Command capture (after the wake word)
MIN_RMS = float(os.getenv("VAANI_MIN_RMS", "350"))  # raise in noisy rooms
SILENCE_S = 0.9  # stop after this much silence once speech has started
START_TIMEOUT_S = 4.0  # give up if nothing is said after the wake word
MAX_COMMAND_S = 8.0

# Optional local LLM fallback for commands the rules don't understand
OLLAMA_MODEL = os.getenv("VAANI_OLLAMA")  # e.g. "llama3.2:3b"; unset = disabled
OLLAMA_URL = os.getenv("VAANI_OLLAMA_URL", "http://localhost:11434")

# Free-form Q&A ("ask" action): anything that isn't a recognized command goes here
CHAT_MODEL = os.getenv("VAANI_CHAT", "llama3.2:3b")
REPLY_LANG = os.getenv("VAANI_REPLY_LANG", "English")
CHAT_MEMORY_S = 180  # forget the conversation after this many seconds of silence

# Speak results aloud (maths answers, the time)
SPEAK = os.getenv("VAANI_SPEAK", "1") == "1"

# Print what would run instead of running it
DRY_RUN = os.getenv("VAANI_DRY_RUN") == "1"
