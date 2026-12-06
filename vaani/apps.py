"""Allowlist of things Vaani may open. Spoken text is only ever matched against this table,
never passed to a shell. Add your own apps in apps.json (same shape as APPS)."""
import json
import os
import re

APPS = {
    "chrome": {
        "aliases": ["chrome", "google chrome", "क्रोम", "ક્રોમ"],
        "windows": "chrome", "mac": "Google Chrome",
        "linux": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
    },
    "firefox": {
        "aliases": ["firefox", "फायरफॉक्स", "ફાયરફોક્સ"],
        "windows": "firefox", "mac": "Firefox", "linux": ["firefox"],
    },
    "edge": {
        "aliases": ["edge", "microsoft edge"],
        "windows": "msedge", "mac": "Microsoft Edge",
        "linux": ["microsoft-edge", "microsoft-edge-stable"],
    },
    "vscode": {
        "aliases": ["vs code", "vscode", "visual studio code", "code editor", "वीएस कोड"],
        "windows": "code", "mac": "Visual Studio Code", "linux": ["code"],
    },
    "calculator": {
        "aliases": ["calculator", "calc", "कैलकुलेटर", "કેલ્ક્યુલેટર"],
        "windows": "calc", "mac": "Calculator",
        "linux": ["gnome-calculator", "kcalc", "galculator"],
    },
    "notepad": {
        "aliases": ["notepad", "text editor", "नोटपैड"],
        "windows": "notepad", "mac": "TextEdit",
        "linux": ["gnome-text-editor", "gedit", "kate", "mousepad"],
    },
    "terminal": {
        "aliases": ["terminal", "command prompt", "टर्मिनल"],
        "windows": "wt", "mac": "Terminal",
        "linux": ["gnome-terminal", "konsole", "xfce4-terminal", "x-terminal-emulator"],
    },
    "files": {
        "aliases": ["file explorer", "files", "explorer", "finder", "file manager"],
        "windows": "explorer", "mac": "Finder",
        "linux": ["nautilus", "dolphin", "thunar", "nemo"],
    },
    "spotify": {
        "aliases": ["spotify", "स्पॉटिफाई"],
        "windows": "spotify:", "mac": "Spotify", "linux": ["spotify"],
    },
    "whatsapp": {
        "aliases": ["whatsapp", "व्हाट्सएप", "व्हाट्सऐप", "વોટ્સએપ"],
        "windows": "whatsapp:", "mac": "WhatsApp", "linux": [],
    },
    # websites: opened in the default browser
    "youtube": {"aliases": ["youtube", "यूट्यूब", "યુટ્યુબ"], "url": "https://www.youtube.com"},
    "google": {"aliases": ["google", "गूगल", "ગૂગલ"], "url": "https://www.google.com"},
    "gmail": {"aliases": ["gmail", "जीमेल", "જીમેલ"], "url": "https://mail.google.com"},
    "github": {"aliases": ["github", "गिटहब"], "url": "https://github.com"},
    "maps": {"aliases": ["google maps", "maps", "मैप्स"], "url": "https://maps.google.com"},
    "claude": {"aliases": ["claude", "क्लॉड"], "url": "https://claude.ai"},
}


def _load_user_apps():
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "apps.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            APPS.update(json.load(f))


_load_user_apps()


def _contains(text, alias):
    alias = alias.lower()
    if alias.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", text) is not None
    return alias in text  # Devanagari/Gujarati: plain substring (word boundaries misbehave on matras)


def resolve(text):
    """Return (key, spec) for the app whose alias is the longest match in text, else None."""
    text = text.lower()
    best = None
    for key, spec in APPS.items():
        for alias in spec["aliases"]:
            if _contains(text, alias) and (best is None or len(alias) > best[0]):
                best = (len(alias), key, spec)
    return (best[1], best[2]) if best else None
