"""Text-to-speech using what the OS already has (no extra packages)."""
import os
import shutil
import subprocess
import sys

from . import config

_MD_CHARS = str.maketrans("", "", "*_`#>")


def speak(text, wait=False):
    """Speak text aloud. wait=True blocks until done, so sentences spoken back to back
    (e.g. a streamed chat answer) play in order instead of overlapping."""
    if not config.SPEAK or config.DRY_RUN or not text:
        return
    safe = text.translate(_MD_CHARS).strip()[:600]
    if not safe:
        return
    run = subprocess.run if wait else subprocess.Popen
    if sys.platform.startswith("win"):
        # The text travels through an env var, never into the PowerShell command string,
        # so it can never be parsed as code.
        env = dict(os.environ, VAANI_SAY=safe)
        ps = ("Add-Type -AssemblyName System.Speech; "
              "(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($env:VAANI_SAY)")
        run(["powershell", "-NoProfile", "-Command", ps], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=0x08000000)  # CREATE_NO_WINDOW
    elif sys.platform == "darwin":
        run(["say", safe])
    elif shutil.which("espeak"):
        run(["espeak", safe.lstrip("-")])  # a leading "-" would otherwise look like a flag
