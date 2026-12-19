"""Phase 7B: one place that turns on rotating-file logging for Vaani's two long-running
entry points, `python -m vaani dictate` (`vaani/desktop/app.py`) and `python -m vaani
serve` (`vaani/server/__main__.py`). The one-shot file CLI (`python -m vaani.dictation`)
and any `--help`/argument-error exit never call `setup_logging()` -- there is no reason
to write a log file for a two-second run, and this module is only imported after
argument parsing in both entry points (same "no heavy imports before argparse"
discipline `vaani/server/__main__.py` already documents for itself).

Log location: `log_dir()` mirrors `vaani.server.store.app_data_dir()`'s shape (same
`VAANI_HOME` override, same non-Windows fallback) but under `%LOCALAPPDATA%` instead of
`%APPDATA%` -- logs are machine-local, disposable data (like a cache), not the
roaming settings/session files `app_data_dir()` is for, so they get their own sibling
root on real Windows. `VAANI_HOME` (set by every test, and usable by an owner who wants
both folders in one place) overrides both to the same base, just a `logs/` subfolder of
it, so it stays testable here without a real Windows machine.

Privacy (the whole point of this being an offline, on-device app): transcript text must
never reach the log file at INFO level or above. Two independent gates enforce this --
not just "the level happens to be high enough" -- see `transcripts_enabled()`:
1. `setup_logging(debug=...)` controls the root logger's *level*; DEBUG-level calls are
   dropped before even reaching a handler unless `debug=True`.
2. `log_text` is a SEPARATE switch, independent of `debug`. Callers that might log
   transcript text (`vaani/desktop/app.py`'s `_log_summary`/command-instruction log line)
   only do so through a dedicated callback gated on `transcripts_enabled()`, never through
   the same channel as ordinary status/timing messages -- so a bug that accidentally
   turns on `--debug` alone can never newly expose transcript text.
Both must be true for any transcript text to end up in the file, and even then only at
DEBUG.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import threading
from pathlib import Path

LOG_FILENAME = "vaani.log"
# 5 files x 1 MB: the active file plus 4 rotated backups.
MAX_BYTES = 1_000_000
BACKUP_COUNT = 4

# Marks a handler this module installed, so a second setup_logging() call (tests calling
# it more than once, or `--debug` toggled across a restart within one process) replaces
# it instead of piling up duplicate handlers that would each write every line again.
_HANDLER_MARKER = "_vaani_logging_setup"

_log_text_enabled = False


def log_dir() -> Path:
    """`%LOCALAPPDATA%\\Vaani\\logs` on Windows, `~/.config/vaani/logs` elsewhere;
    `VAANI_HOME` overrides both to `<VAANI_HOME>/logs` (tests must always set this, never
    the real folder -- same convention as `vaani.server.store.app_data_dir()`)."""
    override = os.environ.get("VAANI_HOME")
    if override:
        return Path(override) / "logs"
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "Vaani" / "logs"
        return Path.home() / "AppData" / "Local" / "Vaani" / "logs"
    return Path.home() / ".config" / "vaani" / "logs"


def log_path() -> Path:
    return log_dir() / LOG_FILENAME


def transcripts_enabled() -> bool:
    """Whether a caller holding a `log_text`-style callback (see the module docstring)
    should actually emit transcript text. False until `setup_logging(log_text=True)` has
    been called."""
    return _log_text_enabled


def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
    """Installed as `threading.excepthook` by `setup_logging()` -- Python's own default
    hook already prints an uncaught thread exception to stderr, but that is easy to miss
    (no console at all when run as a background service, or a console nobody is watching)
    and is never persisted anywhere. This logs it too (so it reaches the rotating file),
    then still calls the original default hook so stderr behavior is unchanged."""
    name = args.thread.name if args.thread is not None else "?"
    logging.getLogger("vaani.threads").error(
        "unhandled exception in thread %r", name,
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )
    threading.__excepthook__(args)


def setup_logging(*, debug: bool = False, log_text: bool = False) -> logging.handlers.RotatingFileHandler:
    """Attach a rotating file handler (`MAX_BYTES` x `BACKUP_COUNT` + 1 active file) to the
    root logger, set its level (`DEBUG` if `debug` else `INFO`), record `log_text` for
    `transcripts_enabled()`, and install the thread-exception hook. Idempotent: calling it
    again (e.g. a restart within one process) replaces the previous handler rather than
    adding a second one.
    """
    global _log_text_enabled
    _log_text_enabled = log_text

    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _HANDLER_MARKER, False):
            root.removeHandler(existing)
            existing.close()

    handler = logging.handlers.RotatingFileHandler(
        str(path), maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    setattr(handler, _HANDLER_MARKER, True)
    root.addHandler(handler)
    root.setLevel(logging.DEBUG if debug else logging.INFO)

    threading.excepthook = _thread_excepthook
    return handler


__all__ = [
    "BACKUP_COUNT",
    "LOG_FILENAME",
    "MAX_BYTES",
    "log_dir",
    "log_path",
    "setup_logging",
    "transcripts_enabled",
]
