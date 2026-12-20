"""`python -m vaani.server`: the real entry point for the local backend service.

`python -m vaani serve ...` (`vaani/__main__.py`'s `serve` subcommand) is a thin wrapper
that delegates straight to this module's `main()` -- this module holds the actual
implementation, so `python -m vaani.server ...` and `python -m vaani serve ...` behave
identically (see docs/API.md and the module docstrings of 5A/5B/5C for why the work is
split the way it is).

This module is the one piece of Phase 5 that 5A/5B/5C explicitly left undone (see
docs/OVERNIGHT_LOG.md's 5C entry: "`create_app` does NOT generate the token or bind the
port itself, that's explicitly left to you"). It:

- builds `SettingsStore`/`HistoryStore` at the app-data folder (`vaani.server.store.
  app_data_dir()`, overridable via `VAANI_HOME`) and an `Engine` from them;
- turns `--lang`/`--no-llm` into the highest-priority layer of `SettingsStore.effective()`'s
  own documented precedence (defaults -> settings.json -> environment variables -> CLI
  flags) -- see "P5D: CLI overrides are applied as process environment variables" in
  docs/DECISIONS.md for exactly how, and why, given `Engine`'s own `effective()` call takes
  no `cli_overrides` parameter and `vaani/server/engine.py` is out of this part's file list;
- generates a random per-launch token (`secrets.token_urlsafe`), picks the actual port to
  bind (the requested one, or any free one on 127.0.0.1 if that one is busy), and writes
  `session.json` (token + host + port) so the desktop app (Phase 6) can discover how to
  connect -- removed again on a clean shutdown;
- starts the engine (unless `--no-engine`) and runs `uvicorn` bound to `127.0.0.1` only,
  stopping the engine and closing the stores on Ctrl+C/SIGTERM before exiting.

Argument parsing happens before any heavy import (`uvicorn`, `vaani.server.api`, the engine
stack) so `--help` and bad flags are instant and never load Whisper/sounddevice/Ollama --
the same rule `vaani/desktop/app.py`'s own `main()` follows for `python -m vaani dictate`.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import socket
import stat
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_PORT = 8765
SESSION_FILENAME = "session.json"
HOST = "127.0.0.1"

# How long to keep retrying os.replace() against a destination some other process/thread
# has open for reading, on Windows only -- see _replace_with_retry()'s own docstring.
_REPLACE_RETRY_BUDGET_S = 1.0
_REPLACE_RETRY_SLEEP_S = 0.02


def _replace_with_retry(src: str, dst: Path) -> None:
    """`os.replace(src, dst)`, retrying on `PermissionError` for up to
    `_REPLACE_RETRY_BUDGET_S` -- found necessary by independent review plus a real Windows
    CI failure: unlike POSIX, where `rename()`/`replace()` over an open file always
    succeeds (the old inode just keeps living until its last handle closes), Windows'
    `MoveFileExW` (what `os.replace()` calls) can fail with `ERROR_ACCESS_DENIED` if some
    other handle has the destination file open without `FILE_SHARE_DELETE` at that exact
    moment -- e.g. a client (the desktop app) polling `session.json` for the server to come
    up, reading it at the same instant a restart tries to replace it. This is a
    well-documented, transient condition (the same reason libraries like `tempfile` and
    `pip` retry Windows renames), not a sign anything is actually wrong, so a short bounded
    retry loop is the standard fix rather than a design change to the atomic-write pattern
    itself.
    """
    deadline = time.monotonic() + _REPLACE_RETRY_BUDGET_S
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(_REPLACE_RETRY_SLEEP_S)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vaani.server",
        description=(
            "Start the local backend service: the dictation engine (hotkey, microphone, "
            "typing) plus its HTTP/WebSocket API, for the desktop app (or any other client) "
            "to drive."
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"preferred port to bind on {HOST} (default: {DEFAULT_PORT}); a free port is "
        "picked automatically and reported if this one is busy",
    )
    parser.add_argument(
        "--no-engine",
        action="store_true",
        help="serve settings/dictionary/history only -- do not start the dictation engine "
        "(hotkey/microphone untouched); useful for desktop-app UI development",
    )
    parser.add_argument(
        "--lang",
        choices=("en", "hi", "gu", "roman"),
        default=None,
        help="force a language instead of auto-detect, for this launch only (overrides "
        "settings.json)",
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="disable the LLM clean-up pass for this launch only (overrides settings.json)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="write DEBUG-level logs (timings, internals) to the rotating log file "
        "(see vaani.logging_setup.log_dir()); never includes transcript text unless "
        "--log-text is also given",
    )
    parser.add_argument(
        "--log-text",
        action="store_true",
        help="with --debug, also write spoken/selected text to the log file at DEBUG "
        "level (off by default for privacy)",
    )
    return parser


def _find_available_port(preferred: int) -> int:
    """Binds a probe socket on `HOST` to `preferred` (or, if that fails because it is busy,
    to port 0 so the OS assigns any free one), then reports whatever port actually got
    bound -- always read back via `getsockname()`, including when `preferred` is itself `0`.

    This is a check-then-bind-again pattern (the probe socket is closed before `uvicorn`
    binds its own listener), so there is an inherent, unavoidable race if something else
    grabs the same port in between -- the same trade-off every "pick a free port" helper
    without a way to hand the open socket itself to the server makes; a failure there would
    surface as a clear bind error from `uvicorn` itself.
    """
    # Deliberately NOT setting SO_REUSEADDR here: on POSIX it mainly lets you rebind a
    # socket still in TIME_WAIT (irrelevant for this short-lived probe, which never
    # listens), but on Windows SO_REUSEADDR has much looser semantics -- it can let bind()
    # succeed even while another socket is ACTIVELY LISTENING on the same port, which
    # would defeat the whole point of this probe (a real Windows CI failure: with
    # SO_REUSEADDR set, a "busy" port was reported as available because bind() didn't
    # raise). Without it, bind() correctly raises OSError for an actively-busy port on
    # every platform this runs on.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((HOST, preferred))
        except OSError:
            probe.bind((HOST, 0))
        return probe.getsockname()[1]


def _write_session_file(path: Path, *, token: str, host: str, port: int) -> None:
    """Writes `session.json` ({token, host, port}) via a temp file + `os.replace()` in the
    same directory, then best-effort restricts it to owner read/write only (`chmod 0o600`):
    meaningful on POSIX, a no-op on Windows where this bit has no effect -- NTFS ACLs are not
    something `os.chmod` can set, and the official per-user `%APPDATA%` folder already keeps
    other OS user accounts out by default.

    This file is re-created on every launch, so there is no *previous launch's* content to
    protect -- but a restart still means a file from the previous launch already exists at
    this path, and a plain `path.write_text(...)` opens it with `"w"` (truncating it via
    O_TRUNC before writing a single byte of the new content): a concurrent reader (e.g. the
    desktop app polling for the server to come up) can observe an empty or torn/invalid-JSON
    file during that window, not just stale content. Found by independent review, empirically
    reproduced (~87% torn/invalid-JSON reads out of ~195k attempts with the old plain-write
    version under a concurrent writer+reader). `SettingsStore._write_atomic()` in
    `vaani/server/store.py` already uses this exact temp-file + `os.replace()` pattern for
    the same reason; this mirrors it instead of inventing a second one.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"token": token, "host": host, "port": port}
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".session-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        with contextlib.suppress(OSError):
            os.chmod(tmp_name, stat.S_IRUSR | stat.S_IWUSR)
        _replace_with_retry(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp_name)
        raise


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)

    # --- CLI overrides, applied as process environment variables -----------------------
    #
    # `SettingsStore.effective()`'s own documented precedence is defaults -> settings.json
    # -> environment variables -> CLI flags, but `Engine._start_and_run()` (5B, out of this
    # part's file list) calls `self._settings_store.effective()` with no `cli_overrides`
    # argument -- it only ever sees `os.environ`. Setting the matching `VAANI_DICT_*`
    # environment variables for this process before `Engine.start()` is the only way
    # available to this part to make `--lang`/`--no-llm` actually reach the engine without
    # editing `vaani/server/engine.py` (see docs/DECISIONS.md, "P5D: CLI overrides are
    # applied as process environment variables", for the full reasoning and alternatives
    # considered). `/transcribe-file` (api.py) also reads `effective()` with the same
    # `os.environ`, so this launch's `--lang`/`--no-llm` apply there too, consistently.
    if args.lang is not None:
        os.environ["VAANI_DICT_LANGUAGE"] = args.lang
    if args.no_llm:
        os.environ["VAANI_DICT_LLM_ENABLED"] = "false"

    # Heavy imports deferred until after argument parsing and the env-var overrides above,
    # so `--help`/a bad flag never loads Whisper/sounddevice/Ollama/uvicorn/fastapi.
    import uvicorn

    from vaani.logging_setup import setup_logging
    from vaani.store_python import real_location
    from vaani.server.api import create_app
    from vaani.server.engine import Engine
    from vaani.server.store import (
        HistoryStore,
        SettingsStore,
        app_data_dir,
        history_path,
    )

    # 7B: rotating file logging -- see vaani.logging_setup's module docstring. Set up only
    # now (after argument parsing/env overrides, before any of the heavy imports above do
    # real work) so --help/a bad flag never writes a log file.
    setup_logging(debug=args.debug, log_text=args.log_text)

    settings_store = SettingsStore()
    history_store = HistoryStore(history_path(), enabled=settings_store.history_enabled)
    engine = Engine(settings_store, history_store)

    token = secrets.token_urlsafe(32)
    port = _find_available_port(args.port)
    session_file = app_data_dir() / SESSION_FILENAME

    app = create_app(
        engine,
        token,
        settings_store=settings_store,
        history_store=history_store,
    )

    # --- session.json / the "ready" print-out, from the ASGI app's own startup phase ----
    #
    # Writing `session.json` (and printing the URL) here -- rather than a few lines earlier,
    # right after `port`/`token` are computed -- matters: a client (the desktop app, or the
    # owner's browser) can only read `session.json` once it exists, and should not see it
    # before the service built from it is actually live. Hanging this off the app's own
    # `router.on_startup` list means it only runs once the ASGI "startup" lifespan phase is
    # under way (after `create_app`'s own `Dictionary` is open) -- as close to
    # "about to start accepting connections" as a portable hook on top of `uvicorn.run()`
    # gets without reimplementing `uvicorn.Server`'s own socket-binding sequence; `uvicorn`
    # itself still only truly starts accepting connections a moment after this hook returns,
    # so a client that discovers `session.json` only an instant after it is written may
    # still need a short retry, exactly like any "wait for a subprocess server to come up"
    # client -- see docs/API.md's "Connecting" section, which says so explicitly.
    def _on_startup() -> None:
        _write_session_file(session_file, token=token, host=HOST, port=port)
        print(f"Vaani backend listening on http://{HOST}:{port}")
        print(f"Health check (no auth): http://{HOST}:{port}/health")
        print(f"Session token written to {session_file}")
        real = real_location(session_file)
        if real is not None:
            # Microsoft Store Python: Windows redirects this write into a private package
            # folder, so the path above does not exist for Explorer or the desktop app.
            print(f"  (Microsoft Store Python: the file is actually at {real})")
        if args.port != 0 and port != args.port:
            print(f"Port {args.port} was busy; using {port} instead")
        print("Press Ctrl+C to stop.")

    app.router.on_startup.append(_on_startup)

    # --- clean shutdown on Ctrl+C/SIGTERM -----------------------------------------------
    #
    # `uvicorn.run()`'s own signal handling (`Server.capture_signals()`) is graceful *inside*
    # the ASGI app -- it runs the app's lifespan "shutdown" phase (which is why `create_app`'s
    # own `_close_dictionary` on_shutdown hook already works) -- but, once that phase
    # finishes, it restores the original signal disposition and re-raises the very signal
    # that triggered the shutdown (so a process manager sees a normal SIGINT/SIGTERM exit).
    # That re-raised signal terminates the process immediately, with its default
    # (terminating) handler, from *inside* `uvicorn.run()` -- code written after
    # `uvicorn.run()` returns (a plain `try/finally` around it) never actually runs on a
    # real Ctrl+C/SIGTERM. So the engine/history-store/session.json cleanup is appended to
    # the already-built `app`'s own `router.on_shutdown` list (the same public, mutable list
    # `create_app`'s `on_shutdown=[_close_dictionary]` constructor argument populates --
    # FastAPI keeps `on_startup`/`on_shutdown` as its own backward-compatibility mechanism
    # now that Starlette itself dropped them in favor of `lifespan=`; appending to the list
    # this module only reads back, not editing `vaani/server/api.py` at all), which runs at
    # exactly the point that is guaranteed to execute before the signal is re-raised. The
    # `finally` below is kept too, as a harmless, idempotent fallback for the case
    # `uvicorn.run()` returns some other way (e.g. a future non-signal stop path).
    _cleaned_up = False

    def _cleanup() -> None:
        nonlocal _cleaned_up
        if _cleaned_up:
            return
        _cleaned_up = True
        print("Shutting down...")
        engine.stop()
        history_store.close()
        with contextlib.suppress(OSError):
            session_file.unlink()

    app.router.on_shutdown.append(_cleanup)

    if args.no_engine:
        print("--no-engine: dictation engine not started (settings/dictionary/history only)")
    else:
        engine.start()

    try:
        uvicorn.run(app, host=HOST, port=port, log_level="warning")
    except KeyboardInterrupt:  # pragma: no cover - uvicorn normally handles this itself
        pass
    finally:
        _cleanup()

    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["DEFAULT_PORT", "HOST", "SESSION_FILENAME", "main"]
