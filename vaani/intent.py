"""Turn a transcript into one of a few allowed actions. Rules first (fast, predictable,
English/Hindi/Gujarati, also romanized), optional Ollama fallback for anything else."""
import json
import re
import string
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import apps, calc, config


@dataclass
class Action:
    # open_app | open_url | search_web | wake_screen | calculate | volume | lock | tell_time | unknown
    name: str
    arg: str = ""
    speech: str = ""  # what to say aloud, if anything


_PUNCT = str.maketrans({c: " " for c in string.punctuation + "।॥…“”‘’"})

WAKE_TOKENS = {"jarvis", "donna", "hey", "ok", "okay", "जार्विस", "डोना"}
OPEN_VERBS = {
    "open", "launch", "start", "run", "show",
    "खोलो", "खोल", "खोलें", "खोलिए", "चालू", "शुरू", "चलाओ",
    "ખોલો", "ખોલ", "ચાલુ", "શરૂ",
    "kholo", "kholna", "kholiye", "kholen", "chalu", "shuru", "chalao",
}
SEARCH_VERBS = {"search", "google", "सर्च", "શોધો", "khojo", "dhundo", "ढूंढो", "खोजो"}
YOUTUBE = {"youtube", "यूट्यूब", "યુટ્યુબ"}
SCREEN_WORDS = {"screen", "display", "स्क्रीन", "સ્ક્રીન", "skrin"}
SCREEN_ON = {"on", "wake", "start", "turn", "चालू", "शुरू", "जगाओ", "ચાલુ", "chalu", "shuru"}
VOL_WORDS = {"volume", "sound", "आवाज", "आवाज़", "awaz"}
VOL_UP = {"up", "increase", "raise", "louder", "higher", "badhao", "बढ़ाओ", "बढाओ", "बढ़ा"}
VOL_DOWN = {"down", "decrease", "lower", "reduce", "quieter", "softer", "kam", "कम", "घटाओ"}
FILLERS = {
    "the", "a", "an", "app", "application", "please", "for", "me", "up", "my", "to",
    "कृपया", "ऐप", "एप", "एप्लीकेशन", "को", "करो", "कर", "दो", "दीजिए", "ખોલી", "કરો",
    "kar", "karo", "do", "ko", "about",
}


def _tokens(text):
    return text.lower().translate(_PUNCT).split()


def _search_url(base, query):
    return base + urllib.parse.quote_plus(query)


def parse(text):
    tokens = [t for t in _tokens(text) if t not in WAKE_TOKENS]
    if not tokens:
        return None
    joined = " ".join(tokens)
    tokset = set(tokens)

    # 1. system commands
    if joined in ("wake", "wake up") or (tokset & SCREEN_WORDS and tokset & SCREEN_ON):
        return Action("wake_screen")
    if "lock" in tokset:
        return Action("lock")
    if tokset & {"mute", "unmute"}:
        return Action("volume", "mute")
    if tokset & VOL_WORDS:
        if tokset & VOL_UP:
            return Action("volume", "up")
        if tokset & VOL_DOWN:
            return Action("volume", "down")
    if tokset & {"time", "date"} and tokset & {"what", "tell", "current", "today"}:
        return Action("tell_time")

    # 2. web / YouTube search ("search youtube for lofi", "play lofi on youtube")
    wants_play = "play" in tokset and "spotify" not in tokset
    if tokset & SEARCH_VERBS or wants_play:
        drop = SEARCH_VERBS | FILLERS | OPEN_VERBS | {"play", "on", "in"} | YOUTUBE
        query = " ".join(t for t in tokens if t not in drop)
        if query:
            if tokset & YOUTUBE or wants_play:
                return Action("search_web", _search_url("https://www.youtube.com/results?search_query=", query))
            return Action("search_web", _search_url("https://www.google.com/search?q=", query))

    # 3. open an app or site (also bare "chrome")
    has_verb = bool(tokset & OPEN_VERBS)
    target = " ".join(t for t in tokens if t not in OPEN_VERBS and t not in FILLERS)
    found = apps.resolve(target)
    if found:
        key, spec = found
        return Action("open_url", spec["url"]) if "url" in spec else Action("open_app", key)

    # 4. maths ("1 plus 1", "add 1 2 5 8 9"): uses the raw text because it needs + - * /
    result = calc.try_calculate(text)
    if result:
        return Action("calculate", result[0], result[1])

    if has_verb and target:
        return Action("unknown", target)
    return None


_WAKE_PREFIX = re.compile(r"^\s*(?:hey|ok|okay)?[\s,]*(?:jarvis|donna)[\s,.!]*", re.I)
_SPLIT = re.compile(r"\s*(?:,|;|\band then\b|\bthen\b|\band\b|और|फिर)\s*", re.I)

# Whisper's go-to hallucinations on silence/noise, and short acknowledgements: never sent to the LLM.
_NOISE = {"thank you", "thanks", "thanks for watching", "you", "bye", "okay", "ok", "hmm", "uh", "um"}


def parse_all(text):
    """One utterance -> list of actions. "open chrome and search youtube for lofi" -> two actions.
    Only splits when every part is understood on its own, so "search for tom and jerry" stays one.
    Anything left over that isn't a recognized command (and isn't noise) becomes a free-form
    question for the "ask" action -- "open <unknown app>" stays "unknown" and is never sent there."""
    text = _WAKE_PREFIX.sub("", text)
    parts = [p for p in _SPLIT.split(text) if p and p.strip()]
    if len(parts) > 1:
        acts = [parse(p) for p in parts]
        if all(a and a.name != "unknown" for a in acts):
            return acts
    a = parse(text)
    if a:
        return [a]
    cleaned = text.strip()
    tokens = _tokens(cleaned)
    if len(tokens) >= 2 and " ".join(tokens) not in _NOISE:
        return [Action("ask", cleaned)]
    return []


_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["open_app", "search_web", "wake_screen", "none"]},
        "target": {"type": "string"},
    },
    "required": ["action", "target"],
}


def llm_parse(text):
    """Ask a local Ollama model to map the transcript onto the same allowed actions."""
    if not config.OLLAMA_MODEL:
        return None
    body = {
        "model": config.OLLAMA_MODEL,
        "stream": False,
        "format": _SCHEMA,
        "messages": [
            {"role": "system", "content": (
                "Map the user's spoken command (English, Hindi or Gujarati) to JSON. "
                "action: open_app (target = app or website name in English), search_web "
                "(target = search query), wake_screen, or none if it is not one of those.")},
            {"role": "user", "content": text},
        ],
    }
    req = urllib.request.Request(
        config.OLLAMA_URL + "/api/chat", json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            out = json.loads(json.loads(r.read())["message"]["content"])
    except Exception:
        return None
    action, target = out.get("action"), (out.get("target") or "").strip()
    if action == "wake_screen":
        return Action("wake_screen")
    if action == "search_web" and target:
        return Action("search_web", _search_url("https://www.google.com/search?q=", target))
    if action == "open_app" and target:
        found = apps.resolve(target)  # the allowlist still decides, never the LLM
        if found:
            key, spec = found
            return Action("open_url", spec["url"]) if "url" in spec else Action("open_app", key)
    return None
