"""Tests for vaani.logging_setup (Phase 7B).

Real filesystem (a tempdir via VAANI_HOME -- the real %LOCALAPPDATA%\\Vaani\\logs folder is
never touched), real `logging`/`threading` modules; no fakes needed since both are already
hermetic standard-library pieces. Every test tears down the handler it installed and
restores `threading.excepthook` so this file never leaks global logging/threading state
into any other test module.
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from vaani.logging_setup import (
    BACKUP_COUNT,
    MAX_BYTES,
    log_dir,
    log_path,
    setup_logging,
    transcripts_enabled,
)


class _LoggingSetupTestCase(unittest.TestCase):
    """Points VAANI_HOME at a fresh tempdir, and always removes whatever handler
    `setup_logging()` installed on the root logger plus restores `threading.excepthook`,
    so this test file can never affect any other one."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("VAANI_HOME")
        os.environ["VAANI_HOME"] = self._tmp.name
        self._old_root_level = logging.getLogger().level
        self._old_excepthook = threading.excepthook

    def tearDown(self) -> None:
        root = logging.getLogger()
        for handler in list(root.handlers):
            if getattr(handler, "_vaani_logging_setup", False):
                root.removeHandler(handler)
                handler.close()
        root.setLevel(self._old_root_level)
        threading.excepthook = self._old_excepthook
        if self._old_home is None:
            os.environ.pop("VAANI_HOME", None)
        else:
            os.environ["VAANI_HOME"] = self._old_home
        self._tmp.cleanup()

    @property
    def home(self) -> Path:
        return Path(self._tmp.name)

    def _read_log(self) -> str:
        path = log_path()
        return path.read_text(encoding="utf-8") if path.exists() else ""


class LogDirTests(_LoggingSetupTestCase):
    def test_vaani_home_override_wins(self) -> None:
        self.assertEqual(log_dir(), self.home / "logs")

    def test_log_path_is_vaani_log_under_log_dir(self) -> None:
        self.assertEqual(log_path(), self.home / "logs" / "vaani.log")

    def test_no_vaani_home_falls_back_to_platform_default(self) -> None:
        os.environ.pop("VAANI_HOME", None)
        try:
            path = log_dir()
        finally:
            os.environ["VAANI_HOME"] = self._tmp.name
        if os.name == "nt":
            self.assertEqual(path.parent.name, "Vaani")
            self.assertEqual(path.name, "logs")
        else:
            self.assertEqual(path, Path.home() / ".config" / "vaani" / "logs")

    def test_windows_branch_reads_localappdata_not_appdata(self) -> None:
        # log_dir() must read %LOCALAPPDATA%, never %APPDATA% (that is
        # vaani.server.store.app_data_dir()'s own env var, for a different, roaming
        # folder -- see this module's docstring). Patching os.name to "nt" on a real
        # POSIX box makes pathlib refuse to instantiate a WindowsPath at all (Python
        # itself blocks that), so the Windows branch's own env-var choice is checked via
        # source inspection instead -- a real Windows run (this project's Windows CI job)
        # exercises the branch itself end to end.
        import inspect

        source = inspect.getsource(log_dir)
        nt_branch = source.split('os.name == "nt"', 1)[1]
        self.assertIn("LOCALAPPDATA", nt_branch)
        self.assertNotIn("os.environ.get(\"APPDATA\"", nt_branch)


class SetupLoggingFileTests(_LoggingSetupTestCase):
    def test_creates_log_dir_and_file(self) -> None:
        setup_logging()
        logging.getLogger("vaani.test").info("hello")
        self.assertTrue(log_path().exists())
        self.assertIn("hello", self._read_log())

    def test_rotation_is_five_files_of_one_megabyte(self) -> None:
        handler = setup_logging()
        self.assertEqual(handler.maxBytes, MAX_BYTES)
        self.assertEqual(handler.backupCount, BACKUP_COUNT)
        self.assertEqual(MAX_BYTES, 1_000_000)
        self.assertEqual(BACKUP_COUNT, 4)  # + the active file itself = 5 files total

    def test_default_level_is_info_debug_lines_are_dropped(self) -> None:
        setup_logging(debug=False)
        logger = logging.getLogger("vaani.test.level")
        logger.debug("a debug line nobody should see")
        logger.info("an info line everyone should see")
        content = self._read_log()
        self.assertNotIn("a debug line nobody should see", content)
        self.assertIn("an info line everyone should see", content)

    def test_debug_true_lets_debug_lines_through(self) -> None:
        setup_logging(debug=True)
        logging.getLogger("vaani.test.level2").debug("now visible")
        self.assertIn("now visible", self._read_log())

    def test_calling_twice_does_not_duplicate_handlers_or_lines(self) -> None:
        setup_logging()
        setup_logging()
        logging.getLogger("vaani.test.dup").info("only once")
        content = self._read_log()
        self.assertEqual(content.count("only once"), 1)


class TranscriptPrivacyTests(_LoggingSetupTestCase):
    """The core 7B privacy guarantee, checked as an actual log-file read, not just that
    the right level/flag was passed somewhere."""

    def test_transcripts_disabled_by_default(self) -> None:
        setup_logging()
        self.assertFalse(transcripts_enabled())

    def test_debug_alone_does_not_enable_transcripts(self) -> None:
        setup_logging(debug=True, log_text=False)
        self.assertFalse(transcripts_enabled())

    def test_log_text_true_is_reflected(self) -> None:
        setup_logging(debug=True, log_text=True)
        self.assertTrue(transcripts_enabled())

    def test_a_transcript_only_reaches_the_file_with_both_debug_and_log_text(self) -> None:
        # Mirrors exactly how vaani/server/engine.py's real_factory()._log_text and
        # vaani/desktop/app.py wire transcript text: gated on transcripts_enabled(), only
        # ever logged at DEBUG.
        secret = "the quick brown fox -- a private dictated sentence"

        def _maybe_log_text(text: str) -> None:
            if transcripts_enabled():
                logging.getLogger("vaani.test.transcript").debug("text: %s", text)

        # debug=False, log_text=False (the real default): nothing reaches the file.
        setup_logging(debug=False, log_text=False)
        _maybe_log_text(secret)
        self.assertNotIn(secret, self._read_log())

        # debug=True, log_text=False: still nothing -- log_text is a second, independent
        # gate, not implied by --debug.
        setup_logging(debug=True, log_text=False)
        _maybe_log_text(secret)
        self.assertNotIn(secret, self._read_log())

        # debug=True AND log_text=True: now it appears, and only at DEBUG.
        setup_logging(debug=True, log_text=True)
        _maybe_log_text(secret)
        content = self._read_log()
        self.assertIn(secret, content)
        for line in content.splitlines():
            if secret in line:
                self.assertIn("DEBUG", line)


class ThreadExceptHookTests(_LoggingSetupTestCase):
    def test_unhandled_exception_in_a_thread_is_logged(self) -> None:
        setup_logging(debug=True)

        def _boom() -> None:
            raise RuntimeError("kaboom from a background thread")

        thread = threading.Thread(target=_boom, name="vaani-test-thread")
        thread.start()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())

        deadline = time.monotonic() + 2.0
        content = ""
        while time.monotonic() < deadline:
            content = self._read_log()
            if "kaboom from a background thread" in content:
                break
            time.sleep(0.02)

        self.assertIn("unhandled exception in thread", content)
        self.assertIn("vaani-test-thread", content)
        self.assertIn("kaboom from a background thread", content)

    def test_original_default_hook_still_runs(self) -> None:
        # setup_logging() must not swallow the original threading.excepthook (stderr
        # visibility is still useful when there IS a console) -- it should add logging,
        # not replace the default behavior outright.
        calls = []
        original = threading.__excepthook__
        try:
            threading.__excepthook__ = lambda args: calls.append(args)
            setup_logging()

            def _boom() -> None:
                raise RuntimeError("boom")

            thread = threading.Thread(target=_boom)
            thread.start()
            thread.join(timeout=5)
            self.assertEqual(len(calls), 1)
        finally:
            threading.__excepthook__ = original


if __name__ == "__main__":
    unittest.main()
