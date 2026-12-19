"""Tests for vaani.desktop.app.DictationApp and `python -m vaani [dictate]` (Phase 2F).

All fakes (tests/desktop_fakes.py, tests/fakes.py), no real hotkey/mic/Win32/Whisper/Ollama.
`DictationApp.run()` is exercised on a background thread -- as the real app would run it --
so the "one controller thread owns the session and the audio reads" invariant is actually
checked, not merely assumed. Tests synchronize with that thread by polling observable state
(log lines, fake call counters) rather than sleeping a fixed amount.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import numpy as np

from tests.desktop_fakes import FakeAudioSource, FakeForegroundApp, FakeHotkey, FakeInjector
from tests.fakes import FakeClock, FakeTranscriber, FakeVAD

from vaani.desktop.app import DictationApp, _NullBeeper
from vaani.desktop.interfaces import AppInfo, AudioError, HotkeyEvent, InjectError, InjectMethod, InjectResult
from vaani.desktop.settings import DesktopSettings
from vaani.dictation.config import DictationConfig
from vaani.dictation.pipeline import DictationSession
from vaani.dictation.postprocess import PostProcessor
from vaani.dictation.types import FRAME_SAMPLES

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# -- helpers --------------------------------------------------------------------------------


def _speech_vad_script(lead_silence: int = 3, speech: int = 10, trail_silence: int = 20) -> list[float]:
    """A FakeVAD probability script that closes exactly one segment while frames are fed
    (same shape as tests/test_dictation_pipeline.py's `_speech_script`)."""
    return [0.1] * lead_silence + [0.9] * speech + [0.05] * trail_silence


def _frames(n: int) -> list[np.ndarray]:
    frame = np.zeros(FRAME_SAMPLES, dtype=np.int16)
    return [frame.copy() for _ in range(n)]


class RecordingSession(DictationSession):
    """A real DictationSession (fake-backed vad/transcriber/postprocessor) that also
    records which thread called feed()/begin(), so tests can check the single-controller-
    thread invariant and count how many utterances were actually started."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.feed_threads: list[int] = []
        self.begin_calls = 0

    def begin(self, **kwargs) -> None:
        self.begin_calls += 1
        super().begin(**kwargs)

    def feed(self, frame) -> None:
        self.feed_threads.append(threading.get_ident())
        super().feed(frame)


def _make_session(
    *, vad_script: list[float] | None = None, transcriber_script=("hello world",)
) -> RecordingSession:
    config = DictationConfig()
    vad = FakeVAD(vad_script if vad_script is not None else _speech_vad_script())
    transcriber = FakeTranscriber(list(transcriber_script))
    postprocessor = PostProcessor(None, config=config, dictionary=None, clock=FakeClock())
    return RecordingSession(
        vad=vad,
        transcriber=transcriber,
        postprocessor=postprocessor,
        config=config,
        dictionary=None,
        clock=FakeClock(step=0.001),
    )


def _wait_until(predicate, timeout: float = 2.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class _FailingAudioSource:
    """Raises AudioError from read() the first `fail_times` calls, then behaves like an
    empty FakeAudioSource (no frames, nothing buffered)."""

    def __init__(self, fail_times: int) -> None:
        self._remaining = fail_times
        self.overflows = 0
        self.open_calls = 0
        self.start_calls = 0
        self.stop_calls = 0
        self.close_calls = 0

    def open(self) -> None:
        self.open_calls += 1

    def start_capture(self) -> None:
        self.start_calls += 1

    def stop_capture(self) -> None:
        self.stop_calls += 1

    def read(self, timeout_s: float):
        if self._remaining > 0:
            self._remaining -= 1
            raise AudioError("device disconnected")
        return None

    def close(self) -> None:
        self.close_calls += 1


class _FlakyInjector:
    """Raises InjectError on its first call, then succeeds -- for the "one dictation's
    error does not stop the app" test."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self._first = True

    def inject(self, text: str, *, app=None) -> InjectResult:
        self.calls.append((text, app))
        if self._first:
            self._first = False
            raise InjectError("simulated injection failure")
        return InjectResult(method=InjectMethod.TYPED, chars=len(text), elapsed_ms=0.0, error=None)


def _default_app_info(exe: str = "notepad.exe") -> AppInfo:
    return AppInfo(exe=exe, title=exe, pid=123, elevated=False)


class _AppHarness:
    """Builds a DictationApp from fakes, runs it on a background thread, and tears it
    down -- the common scaffolding for every DictationApp test below."""

    def __init__(self, test: unittest.TestCase, **overrides) -> None:
        self.logs: list[str] = []
        self.session = overrides.get("session") or _make_session(
            vad_script=overrides.get("vad_script"),
            transcriber_script=overrides.get("transcriber_script", ("hello world",)),
        )
        self.hotkey = overrides.get("hotkey") or FakeHotkey()
        self.audio = overrides.get("audio") or FakeAudioSource(frames=overrides.get("frames", []))
        self.injector = overrides.get("injector") or FakeInjector()
        self.foreground = overrides.get("foreground") or FakeForegroundApp(
            overrides.get("apps", [_default_app_info()])
        )
        self.settings = overrides.get("settings") or DesktopSettings()
        self.app = DictationApp(
            self.session,
            self.hotkey,
            self.audio,
            self.injector,
            self.foreground,
            self.settings,
            beeper=_NullBeeper(),
            log=self.logs.append,
        )
        self._test = test
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.app.run, daemon=True)
        self._thread.start()
        self._test.assertTrue(_wait_until(lambda: self.hotkey.start_calls == 1))

    def stop(self) -> None:
        self.app.stop()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def has_log_containing(self, text: str) -> bool:
        return any(text in line for line in self.logs)


# -- full cycle -----------------------------------------------------------------------------


class FullCycleTests(unittest.TestCase):
    def test_press_frames_release_injects_with_profile_from_foreground_app(self) -> None:
        # code.exe maps to the "verbatim" profile (no LLM rewrite): final text equals the
        # rule-cleaned transcript exactly, and no capitalization/period is added.
        harness = _AppHarness(
            self,
            apps=[AppInfo(exe="code.exe", title="VS Code", pid=1, elevated=False)],
            frames=_frames(len(_speech_vad_script())),
        )
        harness.start()
        try:
            harness.hotkey.fire(HotkeyEvent.PRESS)
            harness.hotkey.fire(HotkeyEvent.RELEASE)
            self.assertTrue(_wait_until(lambda: harness.injector.calls))
            self.assertTrue(_wait_until(lambda: harness.has_log_containing("timings:")))
        finally:
            harness.stop()

        self.assertEqual(len(harness.injector.calls), 1)
        text, app = harness.injector.calls[0]
        self.assertEqual(text, "hello world")  # verbatim: unchanged by the cleaner/LLM
        self.assertEqual(app.exe, "code.exe")
        self.assertTrue(harness.has_log_containing("dictated (verbatim"))
        self.assertTrue(
            any(
                "stt_wait=" in l and "cleanup=" in l and "inject=" in l and "total=" in l
                for l in harness.logs
            )
        )

        # single-controller-thread invariant: every feed() happened on the same thread,
        # and it was not the thread that fired the hotkey events (this test's own thread).
        self.assertTrue(harness.session.feed_threads)
        self.assertEqual(len(set(harness.session.feed_threads)), 1)
        self.assertNotIn(threading.get_ident(), harness.session.feed_threads)

    def test_controller_keeps_up_with_the_microphone(self) -> None:
        # Regression: the controller used to block 50 ms on the event queue before reading each
        # single frame, so it consumed fewer frames than the mic produced (one per 32 ms) and
        # streaming transcription only started after release. One loop pass must now feed every
        # frame already captured (up to the per-pass cap).
        harness = _AppHarness(self, frames=_frames(40))
        app = harness.app
        app._audio.open()
        app._handle_event(HotkeyEvent.PRESS, "dictate")
        app._loop_once()
        self.assertEqual(len(harness.session.feed_threads), 40)
        app._handle_event(HotkeyEvent.RELEASE, "dictate")
        self.assertTrue(harness.has_log_containing("audio: 1.3s"))
        app.stop()

    def test_silent_utterance_reports_a_muted_microphone(self) -> None:
        harness = _AppHarness(self, frames=_frames(30), vad_script=[0.0] * 30)
        app = harness.app
        app._audio.open()
        app._handle_event(HotkeyEvent.PRESS, "dictate")
        app._loop_once()
        app._handle_event(HotkeyEvent.RELEASE, "dictate")
        app.stop()
        self.assertTrue(harness.has_log_containing("no sound from the microphone"))
        self.assertEqual(harness.injector.calls, [])

    def test_cancel_via_tap_or_esc_injects_nothing(self) -> None:
        harness = _AppHarness(self, frames=_frames(5))
        harness.start()
        try:
            harness.hotkey.fire(HotkeyEvent.PRESS)
            harness.hotkey.fire(HotkeyEvent.CANCEL)
            self.assertTrue(_wait_until(lambda: harness.has_log_containing("cancelled")))
        finally:
            harness.stop()

        self.assertEqual(harness.injector.calls, [])

    def test_press_while_dictating_is_ignored(self) -> None:
        harness = _AppHarness(self, frames=[])  # no frames: segment never auto-closes
        harness.start()
        try:
            harness.hotkey.fire(HotkeyEvent.PRESS)
            self.assertTrue(_wait_until(lambda: harness.has_log_containing("dictating...")))
            harness.hotkey.fire(HotkeyEvent.PRESS)  # should be ignored, no overlap
            self.assertTrue(_wait_until(lambda: harness.has_log_containing("ignored")))
            harness.hotkey.fire(HotkeyEvent.CANCEL)  # clean up the open utterance
            self.assertTrue(_wait_until(lambda: harness.has_log_containing("cancelled")))
        finally:
            harness.stop()

        self.assertEqual(harness.session.begin_calls, 1)

    def test_clipboard_only_logs_admin_message(self) -> None:
        injector = FakeInjector(result_method=InjectMethod.CLIPBOARD_ONLY)
        harness = _AppHarness(
            self,
            injector=injector,
            apps=[AppInfo(exe="cmd.exe", title="Administrator: cmd", pid=1, elevated=True)],
            frames=_frames(len(_speech_vad_script())),
        )
        harness.start()
        try:
            harness.hotkey.fire(HotkeyEvent.PRESS)
            harness.hotkey.fire(HotkeyEvent.RELEASE)
            self.assertTrue(_wait_until(lambda: injector.calls))
            self.assertTrue(_wait_until(lambda: harness.has_log_containing("Admin window")))
        finally:
            harness.stop()

        self.assertTrue(harness.has_log_containing("Admin window: text copied, press Ctrl+V"))

    def test_inject_error_in_one_dictation_does_not_stop_the_app(self) -> None:
        injector = _FlakyInjector()
        harness = _AppHarness(
            self,
            injector=injector,
            transcriber_script=("first one", "second one"),
            frames=_frames(len(_speech_vad_script())),
        )
        harness.start()
        try:
            # first dictation: injector raises -- logged, app must keep running
            harness.hotkey.fire(HotkeyEvent.PRESS)
            harness.hotkey.fire(HotkeyEvent.RELEASE)
            self.assertTrue(_wait_until(lambda: len(injector.calls) == 1))
            self.assertTrue(_wait_until(lambda: harness.has_log_containing("inject error")))

            # second dictation: succeeds normally
            harness.hotkey.fire(HotkeyEvent.PRESS)
            harness.hotkey.fire(HotkeyEvent.RELEASE)
            self.assertTrue(_wait_until(lambda: len(injector.calls) == 2))
        finally:
            harness.stop()

        self.assertEqual(len(injector.calls), 2)
        self.assertEqual(injector.calls[1][0], "Second one.")  # rules path capitalizes/punctuates

    def test_three_consecutive_audio_errors_stop_the_app(self) -> None:
        audio = _FailingAudioSource(fail_times=3)
        harness = _AppHarness(self, audio=audio)
        harness.start()
        try:
            for expected_streak in (1, 2, 3):
                harness.hotkey.fire(HotkeyEvent.PRESS)
                self.assertTrue(
                    _wait_until(lambda: harness.app._audio_error_streak >= expected_streak)
                )
            self.assertTrue(_wait_until(lambda: not harness._thread.is_alive()))
        finally:
            harness.stop()

        self.assertTrue(harness.has_log_containing("errors in a row"))
        self.assertGreaterEqual(audio.close_calls, 1)

    def test_stop_closes_hotkey_audio_and_session(self) -> None:
        harness = _AppHarness(self)
        harness.start()
        harness.stop()

        self.assertEqual(harness.hotkey.stop_calls, 1)
        self.assertEqual(harness.audio.close_calls, 1)
        # DictationSession.close() is idempotent and safe to call again.
        harness.session.close()


class CommandChordNoOpTests(unittest.TestCase):
    """3A: the hotkey layer now reports a chord name, and DictationApp must not break when it
    is something other than "dictate" -- but the actual command behavior is 3D's job, so a
    command-chord PRESS/RELEASE here does nothing but log it."""

    def test_command_chord_press_and_release_are_logged_and_otherwise_inert(self) -> None:
        harness = _AppHarness(self)
        harness.start()
        try:
            harness.hotkey.fire(HotkeyEvent.PRESS, "command")
            self.assertTrue(_wait_until(lambda: harness.has_log_containing("command hotkey press")))
            harness.hotkey.fire(HotkeyEvent.RELEASE, "command")
            self.assertTrue(_wait_until(lambda: harness.has_log_containing("command hotkey release")))
        finally:
            harness.stop()

        self.assertEqual(harness.injector.calls, [])  # no dictation/injection happened
        self.assertEqual(harness.session.begin_calls, 0)

    def test_dictate_chord_still_works_normally_alongside_command_noop(self) -> None:
        harness = _AppHarness(
            self,
            apps=[AppInfo(exe="code.exe", title="VS Code", pid=1, elevated=False)],
            frames=_frames(len(_speech_vad_script())),
        )
        harness.start()
        try:
            harness.hotkey.fire(HotkeyEvent.PRESS, "command")  # no-op, ignored
            harness.hotkey.fire(HotkeyEvent.RELEASE, "command")  # no-op, ignored
            harness.hotkey.fire(HotkeyEvent.PRESS)  # default chord: "dictate"
            harness.hotkey.fire(HotkeyEvent.RELEASE)
            self.assertTrue(_wait_until(lambda: harness.injector.calls))
        finally:
            harness.stop()

        self.assertEqual(len(harness.injector.calls), 1)
        text, _app = harness.injector.calls[0]
        self.assertEqual(text, "hello world")


class MainRoutingTests(unittest.TestCase):
    """`python -m vaani` with no subcommand must still run the existing assistant; a
    `dictate` subcommand routes to the Phase 2 app; anything else is a usage error."""

    def test_plain_invocation_calls_assistant_run(self) -> None:
        import vaani.main as assistant_main

        from vaani.__main__ import main as entry_main

        with mock.patch.object(assistant_main, "run") as mock_run:
            rc = entry_main([])

        mock_run.assert_called_once_with()
        self.assertEqual(rc, 0)

    def test_unknown_subcommand_is_a_usage_error(self) -> None:
        from vaani.__main__ import main as entry_main

        rc = entry_main(["frobnicate"])
        self.assertEqual(rc, 2)

    def test_dictate_subcommand_routes_to_desktop_app(self) -> None:
        from vaani.__main__ import main as entry_main

        with mock.patch("vaani.desktop.app.main", return_value=0) as mock_dictate:
            rc = entry_main(["dictate", "--lang", "hi"])

        mock_dictate.assert_called_once_with(["--lang", "hi"])
        self.assertEqual(rc, 0)


class SubprocessCliTests(unittest.TestCase):
    """End-to-end checks of `python -m vaani ...` in a clean interpreter: --help must not
    import faster_whisper/onnxruntime/sounddevice, and an unknown top-level option is a
    defined (non-crashing) usage error, not an unhandled exception."""

    def _run(self, argv: list[str]) -> subprocess.CompletedProcess:
        script = (
            "import sys\n"
            f"sys.path.insert(0, {_REPO_ROOT!r})\n"
            f"sys.argv = ['vaani'] + {argv!r}\n"
            "import runpy\n"
            "code = 0\n"
            "try:\n"
            "    runpy.run_module('vaani', run_name='__main__')\n"
            "except SystemExit as exc:\n"
            "    code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)\n"
            "heavy = ('faster_whisper', 'onnxruntime', 'sounddevice')\n"
            "loaded = [m for m in heavy if m in sys.modules]\n"
            "print('HEAVY:' + ','.join(loaded))\n"
            "sys.exit(code)\n"
        )
        return subprocess.run(
            [sys.executable, "-I", "-c", script], capture_output=True, text=True, timeout=30
        )

    def test_dictate_help_exits_cleanly_without_heavy_imports(self) -> None:
        result = self._run(["dictate", "--help"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("dictate", result.stdout.lower())
        marker_lines = [l for l in result.stdout.splitlines() if l.startswith("HEAVY:")]
        self.assertEqual(marker_lines, ["HEAVY:"], result.stdout)

    def test_unknown_top_level_option_is_a_defined_usage_error(self) -> None:
        # `python -m vaani --help` is routed like any unrecognized subcommand (exit 2,
        # usage message) -- there is no separate top-level --help flag (see 2F summary).
        result = self._run(["--help"])
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("usage", (result.stdout + result.stderr).lower())


if __name__ == "__main__":
    unittest.main()
