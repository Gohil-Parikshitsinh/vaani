"""One dictation engine at a time (vaani/desktop/single_instance.py + DictationApp.run()).

Two backends running at once each hook Ctrl+Win and each type every dictation, which the owner
saw as "it is pasting the text two times". The real named mutex is Windows-only and is
checked live; here a fake lock proves DictationApp refuses to start without it, never opens the
microphone or the hotkey, and releases it on stop.
"""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vaani.desktop.app import DictationApp, _NullBeeper  # noqa: E402
from vaani.desktop.settings import DesktopSettings  # noqa: E402
from vaani.desktop.single_instance import AnotherInstanceError, InstanceLock  # noqa: E402
from vaani.friendly_errors import friendly_message  # noqa: E402
from tests.desktop_fakes import FakeAudioSource, FakeForegroundApp, FakeHotkey, FakeInjector  # noqa: E402
from tests.test_desktop_app import _default_app_info, _make_session, _wait_until  # noqa: E402


class FakeLock:
    def __init__(self, available: bool) -> None:
        self.available = available
        self.acquire_calls = 0
        self.release_calls = 0

    def acquire(self) -> bool:
        self.acquire_calls += 1
        return self.available

    def release(self) -> None:
        self.release_calls += 1


def _app(lock: FakeLock):
    hotkey = FakeHotkey()
    audio = FakeAudioSource(frames=[])
    app = DictationApp(
        _make_session(),
        hotkey,
        audio,
        FakeInjector(),
        FakeForegroundApp([_default_app_info()]),
        DesktopSettings(),
        beeper=_NullBeeper(),
        log=lambda *a, **k: None,
        instance_lock=lock,
    )
    return app, hotkey, audio


class SingleInstanceTests(unittest.TestCase):
    def test_second_engine_refuses_to_start_and_touches_nothing(self):
        lock = FakeLock(available=False)
        app, hotkey, audio = _app(lock)
        with self.assertRaises(AnotherInstanceError):
            app.run()
        self.assertEqual(hotkey.start_calls, 0)
        self.assertEqual(audio.open_calls, 0)

    def test_lock_is_held_while_running_and_released_on_stop(self):
        lock = FakeLock(available=True)
        app, hotkey, _audio = _app(lock)
        thread = threading.Thread(target=app.run, daemon=True)
        thread.start()
        self.assertTrue(_wait_until(lambda: hotkey.start_calls == 1))
        self.assertEqual(lock.acquire_calls, 1)
        self.assertEqual(lock.release_calls, 0)
        app.stop()
        thread.join(timeout=2)
        self.assertEqual(lock.release_calls, 1)

    def test_friendly_message_explains_the_duplicate(self):
        message = friendly_message(AnotherInstanceError("another copy"))
        self.assertIsNotNone(message)
        self.assertIn("twice", message)

    @unittest.skipIf(sys.platform == "win32", "the real mutex is checked on Windows")
    def test_real_lock_is_a_noop_off_windows(self):
        lock = InstanceLock("Local\\Vaani.Test")
        self.assertTrue(lock.acquire())
        self.assertTrue(InstanceLock("Local\\Vaani.Test").acquire())
        lock.release()
        lock.release()

    @unittest.skipUnless(sys.platform == "win32", "Win32 named mutex")
    def test_real_mutex_blocks_a_second_owner_until_released(self):
        first = InstanceLock("Local\\Vaani.Test.Mutex")
        second = InstanceLock("Local\\Vaani.Test.Mutex")
        self.assertTrue(first.acquire())
        try:
            self.assertFalse(second.acquire())
        finally:
            first.release()
        self.assertTrue(second.acquire())
        second.release()


if __name__ == "__main__":
    unittest.main()
