"""Tests for vaani.server.engine.Engine (Phase 5B).

Entirely fakes -- no real hotkey/mic/Win32/Whisper/Ollama anywhere in this file.
`Engine`'s `factory` hook is the seam: every test builds a real `DictationApp` (and, for
most tests, a real `DictationSession`) wired to `tests/desktop_fakes.py` +
`tests/fakes.py`'s fakes, exactly like `tests/test_desktop_app.py`'s own harness, so the
event bus / status() / pause-resume logic under test runs against the real app it wraps.
"""
from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from tests.desktop_fakes import FakeAudioSource, FakeForegroundApp, FakeHotkey, FakeInjector
from tests.fakes import FakeClock, FakeTranscriber, FakeVAD

import vaani.server.engine as engine_module
from vaani.commands import Command, CommandKind, TransformResult
from vaani.desktop.app import DictationApp, _NullBeeper
from vaani.desktop.interfaces import AppInfo, HotkeyEvent
from vaani.desktop.settings import DesktopSettings
from vaani.dictation.config import DictationConfig
from vaani.dictation.pipeline import DictationSession
from vaani.dictation.postprocess import PostProcessor
from vaani.dictation.types import FRAME_SAMPLES
from vaani.server.engine import (
    Engine,
    _devices_from_query,
    _PausableHotkey,
    _SubscriberQueue,
    real_factory,
)
from vaani.server.store import HistoryStore, SettingsStore


# -- helpers --------------------------------------------------------------------------------


def _speech_vad_script(lead_silence: int = 3, speech: int = 10, trail_silence: int = 20) -> list[float]:
    return [0.1] * lead_silence + [0.9] * speech + [0.05] * trail_silence


def _frames(n: int) -> list[np.ndarray]:
    frame = np.zeros(FRAME_SAMPLES, dtype=np.int16)
    return [frame.copy() for _ in range(n)]


def _wait_until(predicate, timeout: float = 2.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class _RecordingSession(DictationSession):
    """A real DictationSession (fake-backed vad/transcriber/postprocessor) that also
    records feed()/begin() calls, mirroring tests/test_desktop_app.py's own
    RecordingSession, so pause/resume and throttling tests can assert on them directly."""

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


class _FakeSelection:
    def __init__(self, text: str | None) -> None:
        self._text = text
        self.calls = 0

    def copy_selection(self, timeout_s: float = 0.6) -> str | None:
        self.calls += 1
        return self._text


class _FakeCommandTransformer:
    def __init__(self, result: TransformResult) -> None:
        self._result = result
        self.calls: list[tuple[Command, str]] = []

    def apply(self, command: Command, selected_text: str) -> TransformResult:
        self.calls.append((command, selected_text))
        return self._result


class _FailingAudioSource:
    """Raises AudioError from read() every call -- for the "3 consecutive errors stop the
    app" path, exercised here to prove Engine notices the unsolicited stop (see
    ErrorPathTests)."""

    def __init__(self) -> None:
        self.overflows = 0

    def open(self) -> None:
        pass

    def start_capture(self) -> None:
        pass

    def stop_capture(self) -> None:
        pass

    def read(self, timeout_s: float):
        from vaani.desktop.interfaces import AudioError

        raise AudioError("device disconnected")

    def close(self) -> None:
        pass


def _make_fake_factory(
    *,
    vad_script: list[float] | None = None,
    transcriber_script=("hello world",),
    llm=None,
    apps: list[AppInfo] | None = None,
    frames: list[np.ndarray] | None = None,
    audio=None,
    commands_enabled: bool = False,
    selection=None,
    command_transformer=None,
    app_clock=None,
):
    """Returns (factory, bag): `bag` is filled in with the fakes/real objects the factory
    built, once `Engine.start()` has actually called it, so tests can fire hotkey events
    and inspect calls without Engine exposing its internal `DictationApp` as public API."""
    bag: dict = {}

    def factory(settings, *, on_event, log, is_paused):
        config = DictationConfig()
        vad = FakeVAD(vad_script if vad_script is not None else _speech_vad_script())
        transcriber = FakeTranscriber(list(transcriber_script))
        postprocessor = PostProcessor(llm, config=config, dictionary=None, clock=FakeClock())
        session = _RecordingSession(
            vad=vad,
            transcriber=transcriber,
            postprocessor=postprocessor,
            config=config,
            dictionary=None,
            on_event=on_event,
            clock=FakeClock(step=0.001),
        )
        hotkey = FakeHotkey()
        pausable = _PausableHotkey(hotkey, is_paused)
        real_audio = audio if audio is not None else FakeAudioSource(frames=list(frames or []))
        injector = FakeInjector()
        foreground = FakeForegroundApp(
            apps if apps is not None else [AppInfo(exe="notepad.exe", title="Notepad", pid=1, elevated=False)]
        )
        desktop_settings = DesktopSettings()
        app_kwargs: dict = dict(
            selection=selection,
            command_transformer=command_transformer,
            commands_enabled=commands_enabled,
            beeper=_NullBeeper(),
            log=log,
            on_event=on_event,
        )
        if app_clock is not None:
            app_kwargs["clock"] = app_clock
        app = DictationApp(session, pausable, real_audio, injector, foreground, desktop_settings, **app_kwargs)
        bag.update(hotkey=hotkey, audio=real_audio, injector=injector, session=session, app=app)
        info = {
            "model": "small",
            "mic": "default",
            "llm_available": llm is not None,
            "commands_available": commands_enabled,
        }
        return app, info

    return factory, bag


class _EngineHarness:
    """Builds an Engine over a temp SettingsStore/HistoryStore, starts it with a fake
    factory, and tears it down."""

    def __init__(self, test: unittest.TestCase, factory, bag: dict) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.settings_store = SettingsStore(Path(self._tmp.name) / "settings.json")
        self.history_store = HistoryStore(Path(self._tmp.name) / "history.db")
        self.engine = Engine(self.settings_store, self.history_store, factory=factory)
        self.bag = bag
        self._test = test
        test.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        self.engine.stop()
        self.history_store.close()
        self._tmp.cleanup()

    def start_and_wait(self) -> None:
        self.engine.start()
        self._test.assertTrue(_wait_until(lambda: "hotkey" in self.bag))
        self._test.assertTrue(_wait_until(lambda: self.engine.status()["state"] == "idle"))


# -- lifecycle ------------------------------------------------------------------------------


class LifecycleTests(unittest.TestCase):
    def test_initial_state_is_stopped(self) -> None:
        factory, bag = _make_fake_factory()
        harness = _EngineHarness(self, factory, bag)
        status = harness.engine.status()
        self.assertEqual(status["state"], "stopped")
        self.assertIsNone(status["last_error"])

    def test_start_transitions_to_idle_and_builds_the_app_once(self) -> None:
        factory, bag = _make_fake_factory()
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()
        status = harness.engine.status()
        self.assertEqual(status["state"], "idle")
        self.assertEqual(status["model"], "small")
        self.assertEqual(status["mic"], "default")

    def test_start_is_idempotent(self) -> None:
        factory, bag = _make_fake_factory()
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()
        harness.engine.start()  # should not rebuild / replace the running app
        time.sleep(0.05)
        self.assertEqual(harness.bag["hotkey"].start_calls, 1)

    def test_stop_returns_to_stopped(self) -> None:
        factory, bag = _make_fake_factory()
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()
        harness.engine.stop()
        self.assertEqual(harness.engine.status()["state"], "stopped")
        self.assertEqual(bag["hotkey"].stop_calls, 1)

    def test_restart_rebuilds_the_app(self) -> None:
        factory, bag = _make_fake_factory()
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()
        first_hotkey = bag["hotkey"]
        harness.engine.restart()
        self.assertTrue(_wait_until(lambda: bag["hotkey"] is not first_hotkey))
        self.assertTrue(_wait_until(lambda: harness.engine.status()["state"] == "idle"))

    def test_dictation_cycle_transitions_through_dictating_and_processing(self) -> None:
        factory, bag = _make_fake_factory(frames=_frames(len(_speech_vad_script())))
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()

        bag["hotkey"].fire(HotkeyEvent.PRESS)
        self.assertTrue(_wait_until(lambda: harness.engine.status()["state"] == "dictating"))
        bag["hotkey"].fire(HotkeyEvent.RELEASE)
        self.assertTrue(_wait_until(lambda: bag["injector"].calls))
        self.assertTrue(_wait_until(lambda: harness.engine.status()["state"] == "idle"))


# -- pause/resume ---------------------------------------------------------------------------


class PauseResumeTests(unittest.TestCase):
    def test_status_reports_paused(self) -> None:
        factory, bag = _make_fake_factory()
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()
        harness.engine.pause()
        self.assertEqual(harness.engine.status()["state"], "paused")
        harness.engine.resume()
        self.assertEqual(harness.engine.status()["state"], "idle")

    def test_press_is_dropped_while_paused(self) -> None:
        factory, bag = _make_fake_factory(frames=_frames(len(_speech_vad_script())))
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()
        harness.engine.pause()

        bag["hotkey"].fire(HotkeyEvent.PRESS)
        time.sleep(0.1)  # nothing should happen; there is no event to wait for
        self.assertEqual(bag["session"].begin_calls, 0)
        self.assertEqual(harness.engine.status()["state"], "paused")

    def test_press_works_again_after_resume(self) -> None:
        factory, bag = _make_fake_factory(frames=_frames(len(_speech_vad_script())))
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()
        harness.engine.pause()
        harness.engine.resume()

        bag["hotkey"].fire(HotkeyEvent.PRESS)
        self.assertTrue(_wait_until(lambda: bag["session"].begin_calls == 1))
        bag["hotkey"].fire(HotkeyEvent.RELEASE)
        self.assertTrue(_wait_until(lambda: bag["injector"].calls))

    def test_release_of_an_already_in_progress_dictation_still_works_while_paused(self) -> None:
        # Pausing mid-dictation must not strand the app in DICTATING forever: only PRESS is
        # dropped, so the matching RELEASE still ends the utterance that was already running.
        factory, bag = _make_fake_factory(frames=_frames(len(_speech_vad_script())))
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()

        bag["hotkey"].fire(HotkeyEvent.PRESS)
        self.assertTrue(_wait_until(lambda: harness.engine.status()["state"] == "dictating"))
        harness.engine.pause()
        bag["hotkey"].fire(HotkeyEvent.RELEASE)
        self.assertTrue(_wait_until(lambda: bag["injector"].calls))


# -- event bus --------------------------------------------------------------------------------


class SubscriberQueueUnitTests(unittest.TestCase):
    def test_drops_oldest_when_full(self) -> None:
        q = _SubscriberQueue(maxsize=3)
        for i in range(5):
            q.put(i)
        self.assertEqual(len(q), 3)
        self.assertEqual([q.get(timeout=0) for _ in range(3)], [2, 3, 4])

    def test_put_never_blocks_or_raises_when_full(self) -> None:
        q = _SubscriberQueue(maxsize=1)
        q.put("a")
        q.put("b")  # must not raise queue.Full or block
        self.assertEqual(q.get(timeout=0), "b")

    def test_get_times_out_when_empty(self) -> None:
        q = _SubscriberQueue(maxsize=4)
        t0 = time.monotonic()
        result = q.get(timeout=0.05)
        self.assertIsNone(result)
        self.assertGreaterEqual(time.monotonic() - t0, 0.04)

    def test_rejects_non_positive_maxsize(self) -> None:
        with self.assertRaises(ValueError):
            _SubscriberQueue(maxsize=0)


class EventBusTests(unittest.TestCase):
    def test_subscriber_receives_state_events_as_dicts(self) -> None:
        factory, bag = _make_fake_factory()
        harness = _EngineHarness(self, factory, bag)
        sub = harness.engine.subscribe()
        harness.start_and_wait()

        seen_states = []
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and len(seen_states) < 1:
            item = sub.queue.get(timeout=0.2)
            if item is not None and item.get("type") == "state":
                seen_states.append(item["state"])
        self.assertIn("idle", seen_states)

    def test_unsubscribe_stops_delivery(self) -> None:
        factory, bag = _make_fake_factory()
        harness = _EngineHarness(self, factory, bag)
        sub = harness.engine.subscribe()
        harness.start_and_wait()
        harness.engine.unsubscribe(sub)
        harness.engine.pause()
        harness.engine.resume()
        # Draining whatever arrived before unsubscribe; nothing new should ever show up
        # (the queue was closed, and Engine's own subscriber dict no longer has it).
        with harness.engine._subs_lock:  # internal check: truly removed, not just closed
            self.assertNotIn(sub.id, harness.engine._subscribers)

    def test_two_subscribers_each_get_their_own_copy(self) -> None:
        factory, bag = _make_fake_factory(frames=_frames(len(_speech_vad_script())))
        harness = _EngineHarness(self, factory, bag)
        sub_a = harness.engine.subscribe()
        sub_b = harness.engine.subscribe()
        harness.start_and_wait()

        bag["hotkey"].fire(HotkeyEvent.PRESS)
        bag["hotkey"].fire(HotkeyEvent.RELEASE)
        self.assertTrue(_wait_until(lambda: bag["injector"].calls))

        def _has_final(sub) -> bool:
            items = []
            while True:
                item = sub.queue.get(timeout=0.1)
                if item is None:
                    break
                items.append(item)
                if item.get("type") == "final":
                    return True
            return False

        self.assertTrue(_has_final(sub_a))
        self.assertTrue(_has_final(sub_b))

    def test_mic_level_events_are_throttled(self) -> None:
        clock = FakeClock(step=0.03)  # ~ one real microphone frame (32ms) per tick
        n_frames = 40
        factory, bag = _make_fake_factory(frames=_frames(n_frames), app_clock=clock)
        harness = _EngineHarness(self, factory, bag)
        sub = harness.engine.subscribe()
        harness.start_and_wait()

        bag["hotkey"].fire(HotkeyEvent.PRESS)
        self.assertTrue(_wait_until(lambda: len(bag["session"].feed_threads) == n_frames))
        bag["hotkey"].fire(HotkeyEvent.RELEASE)
        self.assertTrue(_wait_until(lambda: bag["injector"].calls))

        mic_levels = []
        while True:
            item = sub.queue.get(timeout=0.1)
            if item is None:
                break
            if item.get("type") == "mic_level":
                mic_levels.append(item)
        self.assertGreater(len(mic_levels), 0)
        self.assertLess(len(mic_levels), n_frames)

    def test_command_result_event_on_success(self) -> None:
        transformer = _FakeCommandTransformer(TransformResult(text="done", ok=True, reason=None, ms=1.0))
        factory, bag = _make_fake_factory(
            transcriber_script=("rewrite this formally",),
            frames=_frames(len(_speech_vad_script())),
            commands_enabled=True,
            selection=_FakeSelection("hello"),
            command_transformer=transformer,
        )
        harness = _EngineHarness(self, factory, bag)
        sub = harness.engine.subscribe()
        harness.start_and_wait()

        bag["hotkey"].fire(HotkeyEvent.PRESS, "command")
        self.assertTrue(_wait_until(lambda: harness.engine.status()["state"] == "dictating"))
        bag["hotkey"].fire(HotkeyEvent.RELEASE, "command")
        self.assertTrue(_wait_until(lambda: bag["injector"].calls))

        results = []
        while True:
            item = sub.queue.get(timeout=0.1)
            if item is None:
                break
            if item.get("type") == "command_result":
                results.append(item)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"])
        self.assertEqual(results[0]["kind"], CommandKind.REWRITE.value)

    def test_command_result_event_on_failure_leaves_reason(self) -> None:
        transformer = _FakeCommandTransformer(
            TransformResult(text="hello", ok=False, reason="LLM not running: start Ollama", ms=0.0)
        )
        factory, bag = _make_fake_factory(
            transcriber_script=("rewrite this formally",),
            frames=_frames(len(_speech_vad_script())),
            commands_enabled=True,
            selection=_FakeSelection("hello"),
            command_transformer=transformer,
        )
        harness = _EngineHarness(self, factory, bag)
        sub = harness.engine.subscribe()
        harness.start_and_wait()

        bag["hotkey"].fire(HotkeyEvent.PRESS, "command")
        self.assertTrue(_wait_until(lambda: harness.engine.status()["state"] == "dictating"))
        bag["hotkey"].fire(HotkeyEvent.RELEASE, "command")
        self.assertTrue(_wait_until(lambda: harness.engine.status()["state"] == "idle"))

        results = []
        while True:
            item = sub.queue.get(timeout=0.2)
            if item is None:
                break
            if item.get("type") == "command_result":
                results.append(item)
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["ok"])
        self.assertEqual(results[0]["reason"], "LLM not running: start Ollama")
        self.assertEqual(bag["injector"].calls, [])  # never paste a failed transform


# -- history ----------------------------------------------------------------------------------


class HistoryTests(unittest.TestCase):
    def test_final_dictation_is_stored_in_history(self) -> None:
        factory, bag = _make_fake_factory(
            transcriber_script=("hello world",), frames=_frames(len(_speech_vad_script()))
        )
        harness = _EngineHarness(self, factory, bag)
        harness.start_and_wait()

        bag["hotkey"].fire(HotkeyEvent.PRESS)
        bag["hotkey"].fire(HotkeyEvent.RELEASE)
        self.assertTrue(_wait_until(lambda: bag["injector"].calls))
        self.assertTrue(_wait_until(lambda: len(harness.history_store) == 1))

        entries = harness.history_store.list()
        self.assertEqual(len(entries), 1)
        self.assertIn("world", entries[0]["final_text"].lower())
        self.assertIsNone(entries[0]["app"])

    def test_a_broken_history_store_does_not_break_the_event_bus(self) -> None:
        class _BrokenHistoryStore:
            def add(self, **kwargs):
                raise RuntimeError("disk full")

        factory, bag = _make_fake_factory(frames=_frames(len(_speech_vad_script())))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_store = SettingsStore(Path(tmp.name) / "settings.json")
        engine = Engine(settings_store, _BrokenHistoryStore(), factory=factory)
        self.addCleanup(engine.stop)
        sub = engine.subscribe()
        engine.start()
        self.assertTrue(_wait_until(lambda: "hotkey" in bag))
        self.assertTrue(_wait_until(lambda: engine.status()["state"] == "idle"))

        bag["hotkey"].fire(HotkeyEvent.PRESS)
        bag["hotkey"].fire(HotkeyEvent.RELEASE)
        self.assertTrue(_wait_until(lambda: bag["injector"].calls))

        got_final = False
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not got_final:
            item = sub.queue.get(timeout=0.2)
            if item is not None and item.get("type") == "final":
                got_final = True
        self.assertTrue(got_final)


# -- errors -------------------------------------------------------------------------------------


class ErrorPathTests(unittest.TestCase):
    def test_three_consecutive_audio_errors_are_reported_as_an_engine_error(self) -> None:
        factory, bag = _make_fake_factory(audio=_FailingAudioSource())
        harness = _EngineHarness(self, factory, bag)
        sub = harness.engine.subscribe()
        harness.start_and_wait()

        # Each PRESS starts a fresh utterance that immediately aborts on the audio error
        # (see vaani/desktop/app.py's _MAX_AUDIO_ERROR_STREAK); after the third in a row the
        # app gives up and stops itself, which Engine must notice and report as "error", not
        # a deliberate "stopped" (it never called stop() itself). Firing the next PRESS only
        # once the previous one's own abort-error has actually been observed (rather than
        # just polling status() for "idle", which can flip back to idle before a same-thread
        # synchronous abort is fully done) avoids a queued-too-fast PRESS being ignored as
        # "already dictating" before the controller has even processed the one before it.
        total = 0

        def _drain_new_audio_errors() -> int:
            count = 0
            while True:
                item = sub.queue.get(timeout=0.05)
                if item is None:
                    break
                if item.get("type") == "error" and item.get("code") == "audio_error":
                    count += 1
            return count

        for i in range(3):
            bag["hotkey"].fire(HotkeyEvent.PRESS)

            def _reached(target: int = i + 1) -> bool:
                nonlocal total
                total += _drain_new_audio_errors()
                return total >= target

            self.assertTrue(_wait_until(_reached))

        self.assertTrue(_wait_until(lambda: harness.engine.status()["state"] == "error", timeout=3.0))
        status = harness.engine.status()
        self.assertIsNotNone(status["last_error"])

    def test_factory_failure_is_reported_as_error_without_raising(self) -> None:
        def _broken_factory(settings, *, on_event, log, is_paused):
            raise RuntimeError("could not load model")

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_store = SettingsStore(Path(tmp.name) / "settings.json")
        history_store = HistoryStore(Path(tmp.name) / "history.db")
        self.addCleanup(history_store.close)
        engine = Engine(settings_store, history_store, factory=_broken_factory)
        self.addCleanup(engine.stop)

        engine.start()  # must not raise, even though the factory does
        self.assertTrue(_wait_until(lambda: engine.status()["state"] == "error"))
        self.assertIn("could not load model", engine.status()["last_error"])

    def test_factory_failure_recognized_by_friendly_errors_is_translated(self) -> None:
        """7B: when the factory's exception is one of vaani.friendly_errors'
        recognized cases (matched by type name -- see its own module docstring),
        `last_error` is the friendly, actionable line instead of the raw `str(exc)`."""

        class AudioError(Exception):
            pass

        def _broken_factory(settings, *, on_event, log, is_paused):
            raise AudioError("no input device matching 'x'; available input devices: ")

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_store = SettingsStore(Path(tmp.name) / "settings.json")
        history_store = HistoryStore(Path(tmp.name) / "history.db")
        self.addCleanup(history_store.close)
        engine = Engine(settings_store, history_store, factory=_broken_factory)
        self.addCleanup(engine.stop)

        engine.start()
        self.assertTrue(_wait_until(lambda: engine.status()["state"] == "error"))
        self.assertIn("No microphone was found", engine.status()["last_error"])


# -- start()/stop() race-condition regressions (found by independent review) ----------------


class StartStopRaceRegressionTests(unittest.TestCase):
    """Reproduces the two bugs an independent review found in Engine.start()/stop(): a
    check-then-create-then-start TOCTOU race in start(), and stop() unconditionally
    resetting bookkeeping to "stopped" even when the background thread provably had not
    finished within its bounded join()."""

    def _build_engine(self, factory) -> tuple[Engine, tempfile.TemporaryDirectory]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_store = SettingsStore(Path(tmp.name) / "settings.json")
        history_store = HistoryStore(Path(tmp.name) / "history.db")
        self.addCleanup(history_store.close)
        engine = Engine(settings_store, history_store, factory=factory)
        return engine, tmp

    def test_concurrent_start_calls_only_build_the_app_once(self) -> None:
        # Before the fix, start() released the lock between creating the Thread object and
        # calling .start() on it; a concurrent start() in that window saw self._thread set
        # but not yet alive, failed the "already running" guard, and called factory() again,
        # building a second DictationApp that would fight the first over the same
        # hotkey/microphone. Shrinking the interpreter's switch interval widens that window
        # so the race reproduces reliably instead of needing thousands of trials.
        call_count = 0
        count_lock = threading.Lock()
        release = threading.Event()

        class _SlowApp:
            def run(self) -> None:
                release.wait(timeout=5.0)

            def stop(self) -> None:
                release.set()

        def factory(settings, *, on_event, log, is_paused):
            nonlocal call_count
            with count_lock:
                call_count += 1
            info = {"model": "small", "mic": "default", "llm_available": False, "commands_available": False}
            return _SlowApp(), info

        engine, _tmp = self._build_engine(factory)
        self.addCleanup(release.set)
        self.addCleanup(engine.stop)

        old_interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-7)
        try:
            threads = [threading.Thread(target=engine.start) for _ in range(20)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=2.0)
        finally:
            sys.setswitchinterval(old_interval)

        self.assertTrue(_wait_until(lambda: call_count >= 1, timeout=2.0))
        time.sleep(0.2)  # give a buggy second factory() call time to happen, if it would
        self.assertEqual(call_count, 1)

    def test_stop_reports_error_and_refuses_duplicate_start_when_thread_will_not_die(self) -> None:
        # Before the fix, stop() unconditionally reset bookkeeping to "stopped" and cleared
        # self._thread/self._app after its bounded join() timed out, regardless of whether
        # the background thread had actually finished -- so a subsequent start() saw
        # self._thread as None and happily spawned a second DictationApp while the first
        # was still alive and running.
        run_calls = 0
        run_calls_lock = threading.Lock()
        release = threading.Event()

        class _HangingApp:
            def run(self) -> None:
                nonlocal run_calls
                with run_calls_lock:
                    run_calls += 1
                release.wait()  # never set by stop(): simulates a run() loop that does not
                # return promptly (e.g. stuck on a blocking read), so the bounded join() in
                # Engine.stop() times out while the thread is still alive.

            def stop(self) -> None:
                pass  # deliberately does not unblock run()

        def factory(settings, *, on_event, log, is_paused):
            info = {"model": "small", "mic": "default", "llm_available": False, "commands_available": False}
            return _HangingApp(), info

        engine, _tmp = self._build_engine(factory)
        self.addCleanup(release.set)

        with patch.object(engine_module, "_STOP_JOIN_TIMEOUT_S", 0.2):
            engine.start()
            self.assertTrue(_wait_until(lambda: run_calls == 1))

            engine.stop()

            status = engine.status()
            self.assertEqual(status["state"], "error")
            self.assertIn("did not stop", status["last_error"])

            # The still-alive thread must not have been forgotten: a subsequent start() has
            # to refuse to spawn a second app rather than silently doubling up.
            engine.start()
            time.sleep(0.2)
            self.assertEqual(run_calls, 1)

        release.set()
        self.assertTrue(_wait_until(lambda: not engine._thread.is_alive(), timeout=2.0))


class StopDuringStartupTests(unittest.TestCase):
    """The owner's screen: pressing Restart while the engine was still loading models left
    it in 'error: the dictation thread did not stop within 10s', and dictation then started
    anyway behind that error while a second Restart could never take effect. Now a stop
    during factory() is handled by the engine thread when factory() returns, and a start or
    restart issued meanwhile is queued for then."""

    def _engine(self, factory):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        history_store = HistoryStore(Path(tmp.name) / "history.db")
        self.addCleanup(history_store.close)
        engine = Engine(SettingsStore(Path(tmp.name) / "settings.json"), history_store, factory=factory)
        self.addCleanup(engine.stop)
        return engine

    def _slow_factory(self):
        """factory() blocks until `loaded` is set (like Whisper/Ollama still loading)."""
        loaded = threading.Event()
        built: list = []

        class _App:
            def __init__(self) -> None:
                self.ran = threading.Event()
                self.stopped = threading.Event()

            def run(self) -> None:
                self.ran.set()
                self.stopped.wait(5)

            def stop(self) -> None:
                self.stopped.set()

        def factory(settings, *, on_event, log, is_paused):
            loaded.wait(5)
            app = _App()
            built.append(app)
            return app, {"model": "small", "mic": "default", "llm_available": False, "commands_available": False}

        self.addCleanup(loaded.set)
        return factory, loaded, built

    def test_stop_while_loading_returns_at_once_and_never_starts_dictation(self) -> None:
        factory, loaded, built = self._slow_factory()
        engine = self._engine(factory)
        engine.start()
        started = time.monotonic()
        engine.stop()
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(engine.status()["state"], "stopped")
        self.assertIsNone(engine.status()["last_error"])

        loaded.set()
        self.assertTrue(_wait_until(lambda: len(built) == 1))
        self.assertTrue(_wait_until(lambda: built[0].stopped.is_set()))
        self.assertFalse(built[0].ran.is_set())
        self.assertEqual(engine.status()["state"], "stopped")

    def test_restart_while_loading_starts_a_fresh_engine_once_loading_finishes(self) -> None:
        factory, loaded, built = self._slow_factory()
        engine = self._engine(factory)
        engine.start()
        engine.restart()
        status = engine.status()
        self.assertEqual(status["state"], "starting")
        self.assertIsNone(status["last_error"])

        loaded.set()
        # First app (built from the old settings) is discarded unrun; a second is built and runs.
        self.assertTrue(_wait_until(lambda: len(built) == 2, timeout=3.0))
        self.assertFalse(built[0].ran.is_set())
        self.assertTrue(_wait_until(lambda: built[1].ran.is_set(), timeout=3.0))
        self.assertNotEqual(engine.status()["state"], "error")

    def test_stop_after_a_queued_restart_cancels_it(self) -> None:
        factory, loaded, built = self._slow_factory()
        engine = self._engine(factory)
        engine.start()
        engine.restart()
        engine.stop()
        loaded.set()
        self.assertTrue(_wait_until(lambda: len(built) == 1))
        time.sleep(0.3)
        self.assertEqual(len(built), 1)
        self.assertEqual(engine.status()["state"], "stopped")


# -- settings reflection --------------------------------------------------------------------


class SettingsReflectionTests(unittest.TestCase):
    def test_status_reflects_settings_store_even_when_stopped(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_store = SettingsStore(Path(tmp.name) / "settings.json")
        history_store = HistoryStore(Path(tmp.name) / "history.db")
        self.addCleanup(history_store.close)
        settings_store.patch({"whisper_model": "tiny", "mic_device": "USB Mic"})

        factory, _bag = _make_fake_factory()
        engine = Engine(settings_store, history_store, factory=factory)
        self.addCleanup(engine.stop)

        status = engine.status()
        self.assertEqual(status["state"], "stopped")
        self.assertEqual(status["model"], "tiny")
        self.assertEqual(status["mic"], "USB Mic")


# -- devices ------------------------------------------------------------------------------------


class DevicesTests(unittest.TestCase):
    def test_devices_from_query_filters_and_tags_default(self) -> None:
        infos = [
            {"name": "Speakers", "max_input_channels": 0},
            {"name": "Built-in Mic", "max_input_channels": 2},
            {"name": "USB Mic", "max_input_channels": 1},
        ]
        result = _devices_from_query(infos, default_index=2)
        self.assertEqual(
            result,
            [
                {"index": 1, "name": "Built-in Mic", "default": False},
                {"index": 2, "name": "USB Mic", "default": True},
            ],
        )

    def test_engine_devices_delegates_to_list_input_devices(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_store = SettingsStore(Path(tmp.name) / "settings.json")
        history_store = HistoryStore(Path(tmp.name) / "history.db")
        self.addCleanup(history_store.close)
        factory, _bag = _make_fake_factory()
        engine = Engine(settings_store, history_store, factory=factory)
        self.addCleanup(engine.stop)

        sentinel = [{"index": 0, "name": "Fake Mic", "default": True}]
        import vaani.server.engine as engine_module

        original = engine_module._list_input_devices
        engine_module._list_input_devices = lambda: sentinel
        try:
            self.assertEqual(engine.devices(), sentinel)
        finally:
            engine_module._list_input_devices = original

    def test_sounddevice_is_never_imported_by_this_module(self) -> None:
        self.assertNotIn("sounddevice", sys.modules)


# -- factory default / wiring ------------------------------------------------------------------


class FactoryDefaultTests(unittest.TestCase):
    def test_default_factory_is_real_factory(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings_store = SettingsStore(Path(tmp.name) / "settings.json")
        history_store = HistoryStore(Path(tmp.name) / "history.db")
        self.addCleanup(history_store.close)
        engine = Engine(settings_store, history_store)
        self.addCleanup(engine.stop)
        self.assertIs(engine._factory, real_factory)


class RealFactoryLlmProbeStatusTests(unittest.TestCase):
    """7A: `real_factory()` must reflect build_session()'s startup speed probe (a
    probe-triggered LLM disable) through the same `llm_available` flag `GET /status`
    already exposes, the same way "Ollama not running" already does -- see
    `vaani/server/engine.py`'s `real_factory` and `docs/API.md`'s `llm_available`.

    `real_factory` itself is otherwise untested directly (it needs the real Win32 hotkey/
    audio/inject/foreground/Ollama stack `build_session`/`WindowsForegroundApp` etc. pull
    in): `WindowsForegroundApp` (the one piece that unconditionally raises off Windows) and
    `build_session`/`OllamaLLM` are faked here just enough to exercise this one readback.
    """

    def _settings(self, **overrides) -> dict:
        settings = {
            "hotkey": "ctrl+win", "hotkey_mode": "hold", "command_hotkey": "right_alt",
            "mic_device": None, "beeps": True, "language": None, "llm_enabled": True,
            "llm_model": "llama3.2:3b", "llm_timeout_s": 1.5, "whisper_model": "small",
            "commands_enabled": False,
        }
        settings.update(overrides)
        return settings

    def _run_real_factory(self, *, llm_enabled: bool = True):
        """Runs real_factory with build_session faked; returns (info, captured build_session
        kwargs). The test fires `on_llm_ready` itself, the way build_session's background
        warm-up thread would once its Ollama warm-up and speed probe finish."""
        captured: dict = {}

        class _FakeSession:
            llm_active = False

        def fake_build_session(config, **kwargs):
            captured.update(kwargs)
            return _FakeSession()

        with patch("vaani.desktop.window.WindowsForegroundApp", return_value=object()), \
             patch("vaani.dictation.pipeline.build_session", fake_build_session):
            _app, info = real_factory(
                self._settings(llm_enabled=llm_enabled),
                on_event=lambda event: None,
                log=lambda *a, **k: None,
                is_paused=lambda: False,
            )
        return info, captured

    def test_llm_is_warmed_up_in_the_background(self) -> None:
        _info, captured = self._run_real_factory()
        self.assertTrue(captured["background_llm"])
        self.assertTrue(callable(captured["on_llm_ready"]))

    def test_reports_loading_until_the_background_check_finishes(self) -> None:
        info, captured = self._run_real_factory()
        self.assertTrue(info["llm_loading"])
        self.assertFalse(info["llm_available"])
        captured["on_llm_ready"](True, "speed test 900 ms")
        self.assertFalse(info["llm_loading"])
        self.assertTrue(info["llm_available"])

    def test_probe_disabled_llm_reports_unavailable(self) -> None:
        info, captured = self._run_real_factory()
        captured["on_llm_ready"](False, "a 4000 ms test took longer than the 1500 ms limit")
        self.assertFalse(info["llm_loading"])
        self.assertFalse(info["llm_available"])

    def test_clean_up_turned_off_never_reports_loading(self) -> None:
        info, _captured = self._run_real_factory(llm_enabled=False)
        self.assertFalse(info["llm_loading"])
        self.assertFalse(info["llm_available"])

    def test_llm_tuning_settings_reach_dictation_config(self) -> None:
        captured = {}

        class _FakeSession:
            llm_active = False

        def fake_build_session(config, **kwargs):
            captured["config"] = config
            return _FakeSession()

        class _FakeOllama:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def available(self, timeout_s: float = 1.0) -> bool:
                return False

        with patch("vaani.desktop.window.WindowsForegroundApp", return_value=object()), \
             patch("vaani.dictation.ollama_client.OllamaLLM", _FakeOllama), \
             patch("vaani.dictation.pipeline.build_session", fake_build_session):
            real_factory(
                self._settings(llm_fewshot=0, llm_min_words=15),
                on_event=lambda event: None,
                log=lambda *a, **k: None,
                is_paused=lambda: False,
            )
        self.assertEqual(captured["config"].llm_fewshot, 0)
        self.assertEqual(captured["config"].llm_min_words, 15)


class RealFactoryLogTextTests(unittest.TestCase):
    """7B: `real_factory()`'s internal `_log_text` closure (wired into the `DictationApp`
    it builds as `log_text=`) must only ever call `logger.debug` -- never `logger.info` or
    higher -- and only when `vaani.logging_setup.transcripts_enabled()` says so. This is
    the one path transcript/instruction text can reach `logging` from the server at all
    (see vaani/server/engine.py's own comment at the closure's definition)."""

    def _build_app(self):
        class _FakeOllama:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def available(self, timeout_s: float = 1.0) -> bool:
                return False  # commands/LLM availability irrelevant to this test

        class _FakeSession:
            llm_active = False

        settings = {
            "hotkey": "ctrl+win", "hotkey_mode": "hold", "command_hotkey": "right_alt",
            "mic_device": None, "beeps": True, "language": None, "llm_enabled": False,
            "llm_model": "llama3.2:3b", "llm_timeout_s": 1.5, "whisper_model": "small",
            "commands_enabled": False,
        }
        with patch("vaani.desktop.window.WindowsForegroundApp", return_value=object()), \
             patch("vaani.dictation.ollama_client.OllamaLLM", _FakeOllama), \
             patch("vaani.dictation.pipeline.build_session", return_value=_FakeSession()):
            app, _info = real_factory(
                settings, on_event=lambda event: None, log=lambda *a, **k: None, is_paused=lambda: False,
            )
        return app

    def test_text_not_logged_when_transcripts_disabled(self) -> None:
        app = self._build_app()
        with patch("vaani.server.engine.transcripts_enabled", return_value=False), \
             patch.object(engine_module.logger, "debug") as debug_mock:
            app._log_text("a private dictated sentence")
        debug_mock.assert_not_called()

    def test_text_logged_at_debug_only_when_transcripts_enabled(self) -> None:
        app = self._build_app()
        with patch("vaani.server.engine.transcripts_enabled", return_value=True), \
             patch.object(engine_module.logger, "debug") as debug_mock, \
             patch.object(engine_module.logger, "info") as info_mock:
            app._log_text("a private dictated sentence")
        debug_mock.assert_called_once_with("text: %r", "a private dictated sentence")
        info_mock.assert_not_called()


class PausableHotkeyUnitTests(unittest.TestCase):
    def test_drops_press_only_while_paused(self) -> None:
        inner = FakeHotkey()
        paused = threading.Event()
        wrapper = _PausableHotkey(inner, paused.is_set)
        calls = []
        wrapper.start(lambda event, chord="dictate": calls.append((event, chord)))

        inner.fire(HotkeyEvent.PRESS)
        paused.set()
        inner.fire(HotkeyEvent.PRESS)  # dropped
        inner.fire(HotkeyEvent.RELEASE)  # still delivered even while paused
        paused.clear()
        inner.fire(HotkeyEvent.PRESS)

        self.assertEqual(
            calls,
            [
                (HotkeyEvent.PRESS, "dictate"),
                (HotkeyEvent.RELEASE, "dictate"),
                (HotkeyEvent.PRESS, "dictate"),
            ],
        )

    def test_stop_and_running_delegate_to_inner(self) -> None:
        inner = FakeHotkey()
        wrapper = _PausableHotkey(inner, lambda: False)
        wrapper.start(lambda event, chord="dictate": None)
        self.assertTrue(wrapper.running)
        wrapper.stop()
        self.assertFalse(wrapper.running)
        self.assertEqual(inner.stop_calls, 1)


if __name__ == "__main__":
    unittest.main()
