"""Tests for vaani.friendly_errors (Phase 7B).

`friendly_message()` matches on an exception's type NAME (not `isinstance`), so these
tests build small local exception classes named exactly like the real ones
(`vaani.desktop.interfaces.AudioError`/`HotkeyError`) rather than importing the real
classes -- proving the matching itself works without needing vaani.desktop at all, and
confirming (via a second set of tests using the REAL classes) that the names still line
up with what the real code actually raises.
"""
from __future__ import annotations

import unittest

from vaani.friendly_errors import friendly_inject_failure, friendly_message


class AudioError(Exception):
    """Named exactly like vaani.desktop.interfaces.AudioError -- friendly_message()
    matches by type name alone (see its docstring), so this local fake needs no import of
    the real, Windows/sounddevice-adjacent module."""


class HotkeyError(Exception):
    """Named exactly like vaani.desktop.interfaces.HotkeyError -- see AudioError above."""


class LocalEntryNotFoundError(OSError):
    """Named like huggingface_hub's real download-failure exception -- matched by type
    name alone (see friendly_message()'s docstring), so this fake needs no real
    huggingface_hub/faster_whisper install."""


class FriendlyMessageAudioTests(unittest.TestCase):
    def test_no_input_device(self) -> None:
        exc = AudioError("no input device matching 'usb'; available input devices: ")
        message = friendly_message(exc)
        self.assertIsNotNone(message)
        self.assertIn("No microphone was found", message)

    def test_device_unavailable(self) -> None:
        exc = AudioError("could not open microphone: Error opening InputStream: Device unavailable")
        message = friendly_message(exc)
        self.assertIn("No microphone was found", message)

    def test_device_in_use(self) -> None:
        exc = AudioError("could not open microphone: [Errno -9985] Device in use")
        message = friendly_message(exc)
        self.assertIn("in use by another app", message)

    def test_audclnt_device_in_use(self) -> None:
        exc = AudioError("PaErrorCode -9999: AUDCLNT_E_DEVICE_IN_USE")
        message = friendly_message(exc)
        self.assertIn("in use by another app", message)

    def test_unrecognized_audio_error_returns_none(self) -> None:
        exc = AudioError("something completely different went wrong")
        self.assertIsNone(friendly_message(exc))


class FriendlyMessageHotkeyTests(unittest.TestCase):
    def test_set_windows_hook_failure(self) -> None:
        exc = HotkeyError("SetWindowsHookExW failed: Access is denied. (error 5)")
        message = friendly_message(exc)
        self.assertIsNotNone(message)
        self.assertIn("hotkey", message.lower())

    def test_unrelated_hotkey_error_returns_none(self) -> None:
        # e.g. the chord-overlap validation error -- a config mistake, not "Windows
        # refused the hook"; friendly_message() intentionally leaves this one alone (its
        # own message, "chord X overlaps chord Y", is already clear).
        exc = HotkeyError("'dictate' and 'command' chords overlap: both use ctrl+win")
        self.assertIsNone(friendly_message(exc))


class FriendlyMessageWhisperDownloadTests(unittest.TestCase):
    def test_local_entry_not_found_by_type_name(self) -> None:
        exc = LocalEntryNotFoundError("Cannot find the requested files in the disk cache")
        message = friendly_message(exc)
        self.assertIsNotNone(message)
        self.assertIn("Could not download the Whisper speech model", message)

    def test_huggingface_mentioned_in_message(self) -> None:
        exc = OSError("We couldn't connect to huggingface.co to download the model")
        message = friendly_message(exc)
        self.assertIsNotNone(message)
        self.assertIn("Could not download the Whisper speech model", message)

    def test_unrelated_oserror_returns_none(self) -> None:
        exc = OSError("disk full")
        self.assertIsNone(friendly_message(exc))


class FriendlyMessageUnrecognizedTests(unittest.TestCase):
    def test_plain_value_error_returns_none(self) -> None:
        self.assertIsNone(friendly_message(ValueError("bad input")))

    def test_plain_runtime_error_returns_none(self) -> None:
        self.assertIsNone(friendly_message(RuntimeError("whatever")))


class FriendlyInjectFailureTests(unittest.TestCase):
    def test_elevated_window(self) -> None:
        message = friendly_inject_failure(
            "SendInput sent 0/4 events (GetLastError=5); often caused by UIPI or the "
            "foreground app running elevated"
        )
        self.assertIsNotNone(message)
        self.assertIn("administrator", message.lower())
        self.assertIn("clipboard", message.lower())

    def test_uipi_only_mention(self) -> None:
        message = friendly_inject_failure("blocked by UIPI")
        self.assertIsNotNone(message)

    def test_none_error_returns_none(self) -> None:
        self.assertIsNone(friendly_inject_failure(None))

    def test_empty_error_returns_none(self) -> None:
        self.assertIsNone(friendly_inject_failure(""))

    def test_unrelated_error_returns_none(self) -> None:
        self.assertIsNone(friendly_inject_failure("SendInput sent 2/4 events (GetLastError=87)"))


class RealExceptionTypeNamesLineUpTests(unittest.TestCase):
    """Confirms the real exception classes friendly_message() is meant to recognize are
    still named exactly what this module matches against -- catches a future rename of
    AudioError/HotkeyError silently breaking the matching."""

    def test_real_audio_error_name(self) -> None:
        from vaani.desktop.interfaces import AudioError

        self.assertEqual(AudioError.__name__, "AudioError")
        message = friendly_message(AudioError("no input device matching 'x'; available input devices: "))
        self.assertIsNotNone(message)

    def test_real_hotkey_error_name(self) -> None:
        from vaani.desktop.interfaces import HotkeyError

        self.assertEqual(HotkeyError.__name__, "HotkeyError")
        message = friendly_message(HotkeyError("SetWindowsHookExW failed: boom (error 1)"))
        self.assertIsNotNone(message)


if __name__ == "__main__":
    unittest.main()
