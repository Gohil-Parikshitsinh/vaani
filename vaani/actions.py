"""Execute an Action on the current OS. Subprocess calls use argument lists, never a shell string."""
import datetime
import shutil
import subprocess
import sys
import webbrowser

from . import apps, chat, config
from .intent import Action
from .speak import speak

OS = "windows" if sys.platform.startswith("win") else "mac" if sys.platform == "darwin" else "linux"


def _run(cmd):
    if config.DRY_RUN:
        return f"[dry-run] {cmd}"
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=(OS != "windows"))
    return None


def open_app(key):
    spec = apps.APPS[key]
    target = spec.get(OS)
    if not target:
        return f"{key} isn't configured for {OS}"
    if OS == "windows":
        return _run(["cmd", "/c", "start", "", target]) or f"Opening {key}"
    if OS == "mac":
        return _run(["open", "-a", target]) or f"Opening {key}"
    for exe in target:  # linux: first executable that exists
        path = shutil.which(exe)
        if path:
            return _run([path]) or f"Opening {key}"
    return f"{key} isn't installed (looked for {', '.join(target)})" if target else f"{key} isn't configured for linux"


def open_url(url):
    if config.DRY_RUN:
        return f"[dry-run] browser -> {url}"
    webbrowser.open(url)
    return f"Opening {url}"


def wake_screen():
    if config.DRY_RUN:
        return "[dry-run] wake screen"
    if OS == "windows":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x00000002)  # ES_DISPLAY_REQUIRED
        ctypes.windll.user32.mouse_event(0x0001, 1, 0, 0, 0)  # tiny mouse nudge wakes the display
        ctypes.windll.user32.mouse_event(0x0001, -1, 0, 0, 0)
    elif OS == "mac":
        subprocess.Popen(["caffeinate", "-u", "-t", "2"])
    else:
        subprocess.Popen(["xset", "dpms", "force", "on"])  # X11 only; Wayland blocks this
    return "Screen on"


def volume(kind):
    if config.DRY_RUN:
        return f"[dry-run] volume {kind}"
    if OS != "windows":
        return "Volume control only works on Windows for now"
    import ctypes
    vk, presses = {"up": (0xAF, 5), "down": (0xAE, 5), "mute": (0xAD, 1)}[kind]  # each press = 2%
    for _ in range(presses):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)  # key up
    return "Volume " + kind


def lock():
    if config.DRY_RUN:
        return "[dry-run] lock computer"
    if OS == "windows":
        import ctypes
        ctypes.windll.user32.LockWorkStation()
    elif OS == "mac":
        subprocess.Popen(["pmset", "displaysleepnow"])
    else:
        subprocess.Popen(["loginctl", "lock-session"])
    return "Locking the computer"


def ask(text):
    if config.DRY_RUN:
        return f"[dry-run] ask the assistant: {text}"
    return chat.answer(text)


def execute(action: Action):
    n = action.name
    if n == "open_app":
        return open_app(action.arg)
    if n in ("open_url", "search_web"):
        return open_url(action.arg)
    if n == "wake_screen":
        return wake_screen()
    if n == "volume":
        return volume(action.arg)
    if n == "lock":
        return lock()
    if n == "calculate":
        speak(action.speech)
        return action.arg
    if n == "tell_time":
        msg = datetime.datetime.now().strftime("It is %I:%M %p on %A, %d %B")
        speak(msg)
        return msg
    if n == "ask":
        return ask(action.arg)
    return f"I don't know how to open '{action.arg}'" if n == "unknown" else "Not understood"
