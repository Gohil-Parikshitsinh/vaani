"""Phase 7B: translates the small, explicit set of real-world failures a non-technical
owner is actually likely to hit into one clear line with a fix they can follow -- instead
of a raw stack trace or a bare `str(exc)`.

Deliberately NOT a generic plugin-style error-translation framework: six named cases (see
each function's docstring for exactly which existing exception/condition it recognizes),
a short if/elif mapping, nothing more. `friendly_message()` returns `None` for anything it
does not recognize, so callers always have a safe fallback (`str(exc)`).
"""
from __future__ import annotations


def friendly_message(exc: BaseException) -> str | None:
    """A one-line, actionable explanation for `exc`, or `None` if it is not one of the
    recognized cases.

    Matches on the exception's type name (by name, not `isinstance`, so this module needs
    no import of `vaani.desktop.interfaces`/`faster_whisper`/`huggingface_hub` -- useful
    since the latter two are optional, heavy, and not even installed in every environment
    this runs in) plus, where a type alone is ambiguous, a substring of its message.
    """
    text = str(exc)
    lowered = text.lower()
    type_name = type(exc).__name__

    if type_name == "AudioError":
        message = _friendly_audio_message(lowered)
        if message is not None:
            return message

    if type_name == "AnotherInstanceError":
        # vaani.desktop.single_instance: a second dictation engine would type everything twice.
        return (
            "Another copy of Vaani is already running dictation on this PC, so this one did "
            "not start (two would type every sentence twice). Close the other one first: a "
            "terminal still running `python -m vaani serve` or `python -m vaani dictate`, or "
            "another Vaani window. If none is visible, end the leftover python.exe in Task Manager."
        )

    if type_name == "HotkeyError" and "setwindowshookexw failed" in lowered:
        # vaani.desktop.hotkey.WindowsHotkeyListener.start() raises this when
        # SetWindowsHookExW itself refuses to install the low-level keyboard hook.
        return (
            "Windows would not let Vaani set up its global hotkey (the keyboard hook was "
            "refused). This is sometimes security software blocking keyboard hooks, or "
            "another app holding an incompatible hook. Try again, try a different "
            "--hotkey, or check your antivirus's app-control/keylogger-protection settings."
        )

    if _looks_like_whisper_download_failure(type_name, lowered):
        # faster_whisper downloads its model via huggingface_hub on first use of a given
        # model size; with no internet connection and nothing cached yet, huggingface_hub
        # raises one of a few recognizable errors (its own LocalEntryNotFoundError, an
        # HTTP/connection error, or a plain OSError mentioning huggingface.co) -- see
        # vaani.dictation.whisper_backend.WhisperTranscriber.__init__.
        return (
            "Could not download the Whisper speech model -- this usually means it's the "
            "first run and there is no internet connection yet. Connect to the internet "
            "once so Vaani can download it; after that, dictation works fully offline."
        )

    return None


def _friendly_audio_message(lowered: str) -> str | None:
    """`lowered` is the lower-cased `str()` of a `vaani.desktop.interfaces.AudioError`
    (raised by `vaani.desktop.audio.MicrophoneSource.open()`/`resolve_device()`, wrapping
    whatever `sounddevice`'s PortAudio backend reported)."""
    in_use_markers = ("in use", "device_in_use", "audclnt_e_device_in_use")
    if any(marker in lowered for marker in in_use_markers):
        return (
            "The microphone seems to be in use by another app. Close any other app using "
            "it (e.g. Zoom, Teams, Voice Recorder, a browser tab with mic access) and try "
            "again."
        )
    no_device_markers = (
        "no input device", "no default input", "invalid device", "device unavailable",
    )
    if any(marker in lowered for marker in no_device_markers):
        return (
            "No microphone was found. Plug one in (or enable one under Windows Settings "
            "-> Sound -> Input) and try again."
        )
    return None


def _looks_like_whisper_download_failure(type_name: str, lowered: str) -> bool:
    if "localentrynotfound" in type_name.lower():
        return True
    download_markers = (
        "huggingface",
        "hf.co",
        "cannot find the requested files",
        "we couldn't connect to",
    )
    return any(marker in lowered for marker in download_markers)


def friendly_inject_failure(error: str | None) -> str | None:
    """A friendly translation for `vaani.desktop.interfaces.InjectResult.error` when
    `method` is `InjectMethod.FAILED` (not an exception -- `inject.py`'s `WindowsInjector.
    _type()` already returns this as a plain string, noting "often caused by UIPI or the
    foreground app running elevated" -- this recognizes exactly that case). The
    `InjectMethod.CLIPBOARD_ONLY` case (an elevated foreground app detected in advance) is
    already handled with its own friendly log line in `vaani/desktop/app.py`
    ("Admin window: text copied, press Ctrl+V") and needs no translation here.
    """
    if not error:
        return None
    lowered = error.lower()
    if "elevated" in lowered or "uipi" in lowered:
        return (
            "Could not type into that window -- it is likely running as administrator "
            "while Vaani is not (Windows blocks typing into elevated windows from a "
            "non-elevated app). The text is still on your clipboard: press Ctrl+V to "
            "paste it, or run Vaani as administrator too."
        )
    return None


__all__ = ["friendly_inject_failure", "friendly_message"]
