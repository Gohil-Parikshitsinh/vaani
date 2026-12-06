"""Free-form Q&A over a local Ollama model, for anything the rule-based intent parser
doesn't recognize as a command. Streams the reply and yields it sentence by sentence so
speak() can start talking before the whole answer has arrived. stdlib only (urllib)."""
import datetime
import json
import re
import time
import urllib.error
import urllib.request

from . import config

_SENT = re.compile(r"(.+?[.!?।])\s+")  # requires trailing whitespace: "2.1" is not a sentence end
_SYSTEM = (
    "You are Vaani, a voice assistant on the user's PC. Reply in {lang}. "
    "Answer in one to three short, plain sentences that sound natural spoken aloud: "
    "no markdown, no lists, no emojis. If a question needs live information (news, "
    "weather, prices) say briefly you can't look that up. Current date and time: {now}."
)
_HISTORY_TURNS = 6  # last 3 user/assistant exchanges
TIMEOUT_S = 120  # ollama can be slow to answer while it's still loading the model into memory

_TIMEOUT_MSG = "Ollama is taking too long to respond (the model may still be loading, try again)."
_UNREACHABLE_MSG = "Can't reach Ollama. Install it from ollama.com and make sure it is running."

_history = []  # [{"role": "user"|"assistant", "content": str}, ...]
_last_turn = 0.0


class ChatError(Exception):
    """text is a full/technical message for the console; spoken is a short one to say aloud."""

    def __init__(self, text, spoken):
        super().__init__(text)
        self.text = text
        self.spoken = spoken


def _reset_if_idle():
    global _history
    if time.time() - _last_turn > config.CHAT_MEMORY_S:
        _history = []


def _remember(question, reply):
    global _last_turn
    _history.append({"role": "user", "content": question})
    _history.append({"role": "assistant", "content": reply})
    del _history[:-_HISTORY_TURNS]
    _last_turn = time.time()


def sentences(question):
    """Stream the model's reply to `question`, yielding each finished sentence as it completes."""
    _reset_if_idle()
    now = datetime.datetime.now().strftime("%A, %d %B %Y %I:%M %p")
    system = _SYSTEM.format(lang=config.REPLY_LANG, now=now)
    messages = [{"role": "system", "content": system}] + _history[-_HISTORY_TURNS:] + [
        {"role": "user", "content": question}]
    body = {
        "model": config.CHAT_MODEL,
        "messages": messages,
        "stream": True,
        "options": {"num_predict": 160, "temperature": 0.6},
    }
    req = urllib.request.Request(
        config.OLLAMA_URL + "/api/chat", json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    buf = full = ""
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            for line in r:
                line = line.strip()
                if not line:
                    continue
                chunk = json.loads(line)
                piece = chunk.get("message", {}).get("content", "")
                if piece:
                    buf += piece
                    full += piece
                    while True:
                        m = _SENT.match(buf)
                        if not m:
                            break
                        yield m.group(1)
                        buf = buf[m.end():]
                if chunk.get("done"):
                    break
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ChatError(
                f"ollama 404: model '{config.CHAT_MODEL}' not found",
                f"Model '{config.CHAT_MODEL}' isn't installed. Run: ollama pull {config.CHAT_MODEL}")
        raise ChatError(f"ollama http error: {e}",
                         "Sorry, something went wrong talking to the local model.")
    except TimeoutError as e:
        raise ChatError(f"ollama timeout: {e}", _TIMEOUT_MSG)
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise ChatError(f"ollama timeout: {e}", _TIMEOUT_MSG)
        raise ChatError(f"ollama unreachable: {e}", _UNREACHABLE_MSG)
    except OSError as e:
        raise ChatError(f"ollama unreachable: {e}", _UNREACHABLE_MSG)

    buf = buf.strip()
    if buf:
        yield buf
    if full.strip():
        _remember(question, full.strip())


def answer(question):
    """Speak and print the model's reply sentence by sentence. Returns "" on success (nothing
    left to print), or the full error text on failure (the short, friendly form is spoken)."""
    from .speak import speak

    print("  (thinking...)")
    try:
        for sentence in sentences(question):
            sentence = sentence.strip()
            if sentence:
                print(" ", sentence)
                speak(sentence, wait=True)
        return ""
    except ChatError as e:
        speak(e.spoken, wait=True)
        return e.text
