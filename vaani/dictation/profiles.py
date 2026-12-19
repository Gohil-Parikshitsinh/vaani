"""Tone profiles: how the LLM post-processor (1F) should shape cleaned-up text, and which
tone an active window maps to, so dictation sounds right for the app in focus without the
user having to say so."""
from __future__ import annotations

import dataclasses
from typing import Mapping


@dataclasses.dataclass(frozen=True)
class Profile:
    """One tone the post-processor can be asked to write in."""

    name: str
    use_llm: bool
    instructions: str


PROFILES: dict[str, Profile] = {
    "neutral": Profile(
        name="neutral",
        use_llm=True,
        instructions=(
            "Write with clear, standard punctuation and capitalization. Keep the speaker's "
            "own wording and level of formality; do not add or remove meaning."
        ),
    ),
    "formal": Profile(
        name="formal",
        use_llm=True,
        instructions=(
            "Write in complete, professional sentences suitable for business correspondence. "
            "Avoid slang and contractions where it reads more formally without them. Do not "
            "add a greeting or a sign-off that the speaker did not dictate."
        ),
    ),
    "casual": Profile(
        name="casual",
        use_llm=True,
        instructions=(
            "Keep a light touch: short sentences, the speaker's informal words and "
            "contractions as said. Do not force capitalization at the start of every "
            "sentence the way a formal document would -- casual chat messages often stay "
            "lowercase, and that is fine here."
        ),
    ),
    "verbatim": Profile(
        name="verbatim",
        use_llm=False,
        instructions=(
            "Code editors and terminals: never touch the text beyond whitespace collapsing. "
            "The LLM is never called for this profile."
        ),
    ),
}

# Case-insensitive executable-name -> profile-name mapping. Keys are the full executable
# file name (as Windows' foreground-window lookup would report it), lower-cased.
_APP_PROFILE: dict[str, str] = {
    # formal: e-mail clients
    "outlook.exe": "formal",
    "olk.exe": "formal",
    "thunderbird.exe": "formal",
    # casual: chat apps
    "whatsapp.exe": "casual",
    "whatsapp.root.exe": "casual",
    "telegram.exe": "casual",
    "slack.exe": "casual",
    "discord.exe": "casual",
    # verbatim: code editors, terminals, IDEs
    "code.exe": "verbatim",
    "cursor.exe": "verbatim",
    "windowsterminal.exe": "verbatim",
    "cmd.exe": "verbatim",
    "powershell.exe": "verbatim",
    "pwsh.exe": "verbatim",
    "pycharm64.exe": "verbatim",
    "idea64.exe": "verbatim",
    "devenv.exe": "verbatim",
    # neutral: general writing surfaces and browsers (the site in a browser tab is
    # unknown to us, so we deliberately stay neutral rather than guess)
    "winword.exe": "neutral",
    "notepad.exe": "neutral",
    "obsidian.exe": "neutral",
    "notion.exe": "neutral",
    "chrome.exe": "neutral",
    "msedge.exe": "neutral",
    "firefox.exe": "neutral",
}


def profile_for_app(process_name: str | None, overrides: Mapping[str, str] | None = None) -> Profile:
    """Resolve the tone profile for the app currently in focus.

    `process_name` is matched case-insensitively against the built-in table above.
    `overrides` (e.g. user settings) are checked first and win over the built-in table.
    Unknown or `None` process names fall back to "neutral".
    """
    key = process_name.strip().lower() if process_name else None

    if key and overrides:
        for override_name, profile_name in overrides.items():
            if override_name.strip().lower() == key:
                return PROFILES[profile_name]

    if key and key in _APP_PROFILE:
        return PROFILES[_APP_PROFILE[key]]

    return PROFILES["neutral"]
