"""Tests for the Phase 5D CLI: `vaani/server/__main__.py` and `vaani/__main__.py`'s
`serve` routing.

Three layers, cheapest/most-isolated first:
- `_find_available_port`/`_write_session_file`: pure-ish helpers, tested directly with real
  sockets/temp files (no server, no engine).
- `MainWiringTests`: calls `vaani.server.__main__.main()` in-process with `Engine`,
  `create_app` and `uvicorn.run` all replaced by fakes/mocks (so no real engine/Win32/
  Whisper/network is ever touched), to check the CLI's own wiring: argument parsing,
  env-var-based CLI overrides, `--no-engine`, port/session-file/token plumbing, and that
  cleanup runs on a normal return.
- `SubprocessCliTests`: real subprocesses (`python -m vaani serve --help` /
  `python -m vaani.server --help`), confirming `--help` is instant and never imports a
  heavy dependency, and one real end-to-end run (`--port 0 --no-engine`) hitting the real
  `/health`/`/status` endpoints over an actual socket and then sending SIGTERM, to exercise
  the port-auto-pick / session.json / graceful-shutdown path that is hardest to fake.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from vaani.server import __main__ as server_main

_ENV_OVERRIDE_VARS = ("VAANI_DICT_LANGUAGE", "VAANI_DICT_LLM_ENABLED")


class FindAvailablePortTests(unittest.TestCase):
    def test_returns_the_preferred_port_when_free(self) -> None:
        # Bind-and-release first to get a port known free *right now*, then ask for exactly
        # that port back.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            free_port = probe.getsockname()[1]
        self.assertEqual(server_main._find_available_port(free_port), free_port)

    def test_picks_a_different_port_when_the_requested_one_is_busy(self) -> None:
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        busy_port = holder.getsockname()[1]
        try:
            chosen = server_main._find_available_port(busy_port)
            self.assertNotEqual(chosen, busy_port)
            self.assertGreater(chosen, 0)
        finally:
            holder.close()

    def test_preferred_port_zero_returns_a_real_assigned_port(self) -> None:
        chosen = server_main._find_available_port(0)
        self.assertGreater(chosen, 0)


class WriteSessionFileTests(unittest.TestCase):
    def test_writes_token_host_port(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            server_main._write_session_file(path, token="abc123", host="127.0.0.1", port=8765)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(
                payload, {"token": "abc123", "host": "127.0.0.1", "port": 8765}
            )

    def test_creates_parent_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "dir" / "session.json"
            server_main._write_session_file(path, token="t", host="127.0.0.1", port=1)
            self.assertTrue(path.exists())

    @unittest.skipIf(sys.platform == "win32", "chmod bits are not meaningful on Windows")
    def test_restricts_permissions_to_owner_on_posix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            server_main._write_session_file(path, token="t", host="127.0.0.1", port=1)
            mode = path.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)

    def test_concurrent_rewrite_never_exposes_a_torn_or_missing_file(self) -> None:
        """A restart means `session.json` already exists from the previous launch, so
        `_write_session_file` must replace it atomically (temp file + `os.replace()`,
        matching `SettingsStore._write_atomic()`'s own pattern) rather than truncating it
        in place -- otherwise a reader polling for the server to come up (e.g. the desktop
        app) can observe an empty or invalid-JSON file mid-write. Reproduced with a single
        writer thread and a single reader thread hammering the same path (the independent
        review's own reproduction needed no more than that to see ~87% torn/invalid-JSON
        reads against the old plain-`write_text` version) for a short, fixed wall-clock
        budget rather than a fixed iteration count, so this test's own running time does
        not depend on the host's CPU/disk speed -- a slow or contended CI runner simply
        completes fewer iterations in the same budget, instead of the test running far
        longer (or appearing to hang) there than it does locally.
        """
        import threading

        budget_s = 1.0
        # The reader has its own hard deadline, independent of `stop` -- so even if the
        # writer thread dies early (e.g. an unretried transient error), the reader still
        # exits on its own schedule instead of spinning forever. Both threads are daemons
        # as a second line of defense: a bug here should fail this one test, never hang the
        # whole suite (found the hard way -- see docs/OVERNIGHT_LOG.md's "P5 review-fix
        # push" entries for the CI timeouts this test caused before both fixes landed).
        reader_deadline_s = budget_s + 5.0

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            server_main._write_session_file(path, token="initial", host="127.0.0.1", port=1)

            stop = threading.Event()
            errors: list[str] = []

            def writer() -> None:
                try:
                    deadline = time.monotonic() + budget_s
                    i = 0
                    while time.monotonic() < deadline:
                        server_main._write_session_file(
                            path, token=f"token-{i}", host="127.0.0.1", port=1000 + i
                        )
                        i += 1
                finally:
                    stop.set()

            def reader() -> None:
                deadline = time.monotonic() + reader_deadline_s
                while not stop.is_set() and time.monotonic() < deadline:
                    try:
                        raw = path.read_text(encoding="utf-8")
                    except (FileNotFoundError, PermissionError):
                        # A transient miss (file not there yet) or a Windows sharing
                        # violation (read raced an in-flight os.replace()) -- neither is
                        # the bug this test looks for, which is a read that *succeeds* but
                        # returns empty/torn/invalid content.
                        continue
                    if raw == "":
                        errors.append("read an empty file")
                        continue
                    try:
                        payload = json.loads(raw)
                    except json.JSONDecodeError:
                        errors.append(f"read invalid JSON: {raw!r}")
                        continue
                    if set(payload) != {"token", "host", "port"}:
                        errors.append(f"read incomplete payload: {payload!r}")

            writer_thread = threading.Thread(target=writer, daemon=True)
            reader_thread = threading.Thread(target=reader, daemon=True)
            reader_thread.start()
            writer_thread.start()

            writer_thread.join(timeout=budget_s + 10.0)
            self.assertFalse(writer_thread.is_alive(), "writer thread did not finish in time")
            reader_thread.join(timeout=reader_deadline_s + 5.0)
            self.assertFalse(reader_thread.is_alive(), "reader thread did not finish in time")

            self.assertEqual(errors, [])

    def test_replace_retries_past_a_transient_permission_error(self) -> None:
        """Windows' `MoveFileExW` (what `os.replace()` calls) can fail with
        `ERROR_ACCESS_DENIED` while some other handle has the destination open without
        `FILE_SHARE_DELETE` -- a transient condition (a reader polling the file at the
        exact wrong instant), not a real failure. `_write_session_file` must retry past a
        few of these rather than propagate the first one, so a legitimate restart on
        Windows cannot fail just because a client happened to be reading `session.json` at
        that moment.
        """
        real_replace = server_main.os.replace
        calls = {"n": 0}

        def flaky_replace(src, dst):
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError("simulated transient sharing violation")
            return real_replace(src, dst)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            with mock.patch.object(server_main.os, "replace", side_effect=flaky_replace):
                server_main._write_session_file(path, token="t", host="127.0.0.1", port=1)
            self.assertEqual(calls["n"], 3)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload, {"token": "t", "host": "127.0.0.1", "port": 1})

    def test_replace_gives_up_after_the_retry_budget_and_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            with mock.patch.object(
                server_main.os, "replace", side_effect=PermissionError("stuck")
            ), mock.patch.object(server_main, "_REPLACE_RETRY_BUDGET_S", 0.05):
                with self.assertRaises(PermissionError):
                    server_main._write_session_file(path, token="t", host="127.0.0.1", port=1)
            # the failed attempt's temp file must not be left behind
            self.assertEqual(list(Path(tmp).glob(".session-*.tmp")), [])


class ArgParserTests(unittest.TestCase):
    def test_defaults(self) -> None:
        args = server_main._build_arg_parser().parse_args([])
        self.assertEqual(args.port, server_main.DEFAULT_PORT)
        self.assertFalse(args.no_engine)
        self.assertIsNone(args.lang)
        self.assertFalse(args.no_llm)

    def test_parses_all_flags(self) -> None:
        args = server_main._build_arg_parser().parse_args(
            ["--port", "9999", "--no-engine", "--lang", "hi", "--no-llm"]
        )
        self.assertEqual(args.port, 9999)
        self.assertTrue(args.no_engine)
        self.assertEqual(args.lang, "hi")
        self.assertTrue(args.no_llm)

    def test_bad_lang_choice_is_a_usage_error(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            server_main._build_arg_parser().parse_args(["--lang", "fr"])
        self.assertEqual(ctx.exception.code, 2)


class _FakeRouter:
    def __init__(self) -> None:
        self.on_startup: list = []
        self.on_shutdown: list = []


class _FakeApp:
    def __init__(self) -> None:
        self.router = _FakeRouter()


class MainWiringTests(unittest.TestCase):
    """`main()` with `Engine`/`create_app`/`uvicorn` all faked out: checks the CLI's own
    logic (env-var overrides, --no-engine, session file, cleanup-on-return) without ever
    touching a real engine, Win32 API or network listener."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        # `main()` really calls `vaani.logging_setup.setup_logging()` (Phase 7B), which
        # attaches a real `RotatingFileHandler` to the root logger -- opened against a
        # file under `self._tmp.name`/`logs/`. That handler is never closed by `main()`
        # itself (by design: it needs to keep logging for the lifetime of the process),
        # so it is still open, holding the file, when this test's own `self._tmp.cleanup()`
        # tries to remove that same directory. On POSIX, deleting an open file succeeds
        # anyway (the inode just stays alive until the last handle closes); on Windows it
        # does not -- `shutil.rmtree()` raises `PermissionError: [WinError 32]` -- found by
        # a real Windows CI run, not reproducible on Linux/this sandbox at all. Closing and
        # removing the handler here, registered so it runs (LIFO `addCleanup` order)
        # BEFORE `self._tmp.cleanup()`, avoids the whole class of problem rather than only
        # this one path -- same pattern `tests/test_logging_setup.py`'s own
        # `_LoggingSetupTestCase.tearDown()` already uses for its own, more direct tests of
        # `setup_logging()`.
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self._close_logging_handlers)
        self._env_patch = mock.patch.dict(os.environ, {"VAANI_HOME": self._tmp.name})
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        for var in _ENV_OVERRIDE_VARS:
            os.environ.pop(var, None)
        self.addCleanup(self._clear_override_vars)

    @staticmethod
    def _close_logging_handlers() -> None:
        root = logging.getLogger()
        for handler in list(root.handlers):
            if getattr(handler, "_vaani_logging_setup", False):
                root.removeHandler(handler)
                handler.close()

    def _clear_override_vars(self) -> None:
        for var in _ENV_OVERRIDE_VARS:
            os.environ.pop(var, None)

    def _patched_main(self):
        """A context manager stack patching Engine/create_app/uvicorn; yields
        (fake_engine_instance, fake_app, fake_uvicorn_run)."""
        fake_engine_instance = mock.Mock(name="engine")
        fake_engine_cls = mock.Mock(return_value=fake_engine_instance)
        fake_app = _FakeApp()
        fake_create_app = mock.Mock(return_value=fake_app)
        fake_uvicorn = types.SimpleNamespace(run=mock.Mock(name="uvicorn.run"))

        stack = [
            mock.patch("vaani.server.engine.Engine", fake_engine_cls),
            mock.patch("vaani.server.api.create_app", fake_create_app),
            mock.patch.dict(sys.modules, {"uvicorn": fake_uvicorn}),
        ]
        for patcher in stack:
            patcher.start()
            self.addCleanup(patcher.stop)
        return fake_engine_instance, fake_app, fake_uvicorn.run

    def test_no_engine_never_calls_engine_start(self) -> None:
        fake_engine, _app, _run = self._patched_main()
        rc = server_main.main(["--port", "0", "--no-engine"])
        self.assertEqual(rc, 0)
        fake_engine.start.assert_not_called()

    def test_without_no_engine_calls_engine_start(self) -> None:
        fake_engine, _app, _run = self._patched_main()
        rc = server_main.main(["--port", "0"])
        self.assertEqual(rc, 0)
        fake_engine.start.assert_called_once()

    def test_lang_and_no_llm_become_cli_override_environment_variables(self) -> None:
        self._patched_main()
        server_main.main(["--port", "0", "--no-engine", "--lang", "hi", "--no-llm"])
        self.assertEqual(os.environ.get("VAANI_DICT_LANGUAGE"), "hi")
        self.assertEqual(os.environ.get("VAANI_DICT_LLM_ENABLED"), "false")

    def test_no_lang_no_llm_leaves_override_vars_unset(self) -> None:
        self._patched_main()
        server_main.main(["--port", "0", "--no-engine"])
        self.assertNotIn("VAANI_DICT_LANGUAGE", os.environ)
        self.assertNotIn("VAANI_DICT_LLM_ENABLED", os.environ)

    def test_uvicorn_run_is_called_bound_to_127_0_0_1(self) -> None:
        _engine, _app, run = self._patched_main()
        server_main.main(["--port", "0", "--no-engine"])
        run.assert_called_once()
        _app_arg, kwargs = run.call_args.args, run.call_args.kwargs
        self.assertEqual(kwargs["host"], "127.0.0.1")
        self.assertIsInstance(kwargs["port"], int)

    def test_session_file_is_registered_on_startup_not_written_before_serving(self) -> None:
        """`session.json` must not exist before the ASGI app's own startup phase runs (a
        client must never be able to read a session file for a server that might not end
        up listening) -- so `main()` itself, before handing off to `uvicorn.run()`, must
        NOT have written it yet; only once something actually runs the registered
        `on_startup` hook (the real `uvicorn`/ASGI lifespan, here simulated by the fake
        `uvicorn.run`) does it appear."""
        _engine, fake_app, run = self._patched_main()
        session_path = Path(self._tmp.name) / server_main.SESSION_FILENAME

        seen = {}

        def _simulate_asgi_lifespan(*_args, **_kwargs):
            seen["existed_before_startup_hooks"] = session_path.exists()
            for hook in fake_app.router.on_startup:
                hook()
            seen["existed_after_startup_hooks"] = session_path.exists()
            if session_path.exists():
                seen["payload"] = json.loads(session_path.read_text(encoding="utf-8"))

        run.side_effect = _simulate_asgi_lifespan

        server_main.main(["--port", "0", "--no-engine"])

        self.assertFalse(seen["existed_before_startup_hooks"])
        self.assertTrue(seen["existed_after_startup_hooks"])
        payload = seen["payload"]
        self.assertIn("token", payload)
        self.assertTrue(len(payload["token"]) > 10)
        self.assertEqual(payload["host"], "127.0.0.1")
        self.assertIsInstance(payload["port"], int)
        # Cleanup (registered on the fake app's router.on_shutdown AND run as a fallback in
        # main()'s own `finally`) removes the file once uvicorn.run() returns.
        self.assertFalse(session_path.exists(), "session.json must be removed on clean shutdown")

    def test_on_startup_hook_is_registered_on_the_app(self) -> None:
        _engine, fake_app, _run = self._patched_main()
        server_main.main(["--port", "0", "--no-engine"])
        self.assertEqual(len(fake_app.router.on_startup), 1)

    def test_cleanup_stops_the_engine_and_is_registered_on_the_app_shutdown_list(self) -> None:
        fake_engine, fake_app, _run = self._patched_main()
        server_main.main(["--port", "0", "--no-engine"])
        fake_engine.stop.assert_called_once()
        # The same cleanup must also be reachable via the ASGI app's own shutdown-handler
        # list, since that -- not code after uvicorn.run() -- is what actually runs on a
        # real Ctrl+C/SIGTERM (see the module's own comment on signal re-raising).
        self.assertEqual(len(fake_app.router.on_shutdown), 1)

    def test_cleanup_is_idempotent_if_run_twice(self) -> None:
        fake_engine, fake_app, _run = self._patched_main()
        server_main.main(["--port", "0", "--no-engine"])
        fake_engine.stop.assert_called_once()
        # Calling the registered shutdown hook again (as the real ASGI lifespan would, in
        # addition to main()'s own fallback `finally`) must not stop() the engine twice.
        fake_app.router.on_shutdown[0]()
        fake_engine.stop.assert_called_once()


class SubprocessCliTests(unittest.TestCase):
    """End-to-end checks in a clean interpreter, mirroring
    `tests/test_desktop_app.py`'s `SubprocessCliTests` for `python -m vaani dictate`."""

    def _run_help(self, module_name: str, argv: list[str]) -> subprocess.CompletedProcess:
        script = (
            "import sys\n"
            f"sys.path.insert(0, {_REPO_ROOT!r})\n"
            f"sys.argv = [{module_name!r}] + {argv!r}\n"
            "import runpy\n"
            "code = 0\n"
            "try:\n"
            f"    runpy.run_module({module_name!r}, run_name='__main__')\n"
            "except SystemExit as exc:\n"
            "    code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)\n"
            "heavy = ('faster_whisper', 'onnxruntime', 'sounddevice', 'uvicorn', 'fastapi')\n"
            "loaded = [m for m in heavy if m in sys.modules]\n"
            "print('HEAVY:' + ','.join(loaded))\n"
            "sys.exit(code)\n"
        )
        return subprocess.run(
            [sys.executable, "-I", "-c", script], capture_output=True, text=True, timeout=30
        )

    def test_vaani_serve_help_exits_cleanly_without_heavy_imports(self) -> None:
        result = self._run_help("vaani", ["serve", "--help"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("backend", result.stdout.lower())
        marker_lines = [l for l in result.stdout.splitlines() if l.startswith("HEAVY:")]
        self.assertEqual(marker_lines, ["HEAVY:"], result.stdout)

    def test_vaani_server_module_help_exits_cleanly_without_heavy_imports(self) -> None:
        result = self._run_help("vaani.server", ["--help"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("backend", result.stdout.lower())
        marker_lines = [l for l in result.stdout.splitlines() if l.startswith("HEAVY:")]
        self.assertEqual(marker_lines, ["HEAVY:"], result.stdout)

    def test_dictate_and_plain_help_are_unaffected(self) -> None:
        # Narrow regression check: adding the `serve` subcommand must not change
        # `dictate --help`'s own exit code/behavior (full coverage of that is
        # tests/test_desktop_app.py's own job, not duplicated here).
        result = self._run_help("vaani", ["dictate", "--help"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_real_server_end_to_end_port_autopick_session_file_and_shutdown(self) -> None:
        """The one real-process test: `--port 0 --no-engine` on a real socket, real
        `/health`/`/status`, then SIGTERM -- exercising port auto-pick, session.json and
        graceful shutdown together, which fakes cannot stand in for."""
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["VAANI_HOME"] = tmp
            env["PYTHONPATH"] = _REPO_ROOT
            session_path = Path(tmp) / "session.json"
            # On POSIX, Popen.terminate() sends a real SIGTERM, which uvicorn's own signal
            # handler catches for a graceful shutdown. On Windows, Popen.terminate() calls
            # TerminateProcess() directly -- an abrupt kill that bypasses Python's signal
            # module entirely, so no handler (graceful or otherwise) ever runs, and
            # uvicorn does not treat SIGTERM as a real signal there anyway (os.kill(...,
            # SIGTERM) on Windows is itself just TerminateProcess). Windows' actual
            # catchable "please shut down" signal is CTRL_BREAK_EVENT (uvicorn's own
            # HANDLED_SIGNALS adds signal.SIGBREAK specifically for this), which requires
            # the child to run in its own process group (CREATE_NEW_PROCESS_GROUP) --
            # otherwise send_signal would also hit this test process itself.
            extra_kwargs = {}
            if sys.platform == "win32":
                extra_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            with subprocess.Popen(
                [sys.executable, "-u", "-m", "vaani", "serve", "--port", "0", "--no-engine"],
                cwd=_REPO_ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                **extra_kwargs,
            ) as proc:
                try:
                    deadline = time.monotonic() + 20.0
                    payload = None
                    while time.monotonic() < deadline:
                        if session_path.exists():
                            try:
                                payload = json.loads(session_path.read_text(encoding="utf-8"))
                                break
                            except (json.JSONDecodeError, OSError):
                                pass
                        if proc.poll() is not None:
                            break
                        time.sleep(0.1)
                    self.assertIsNotNone(
                        payload,
                        f"session.json never appeared; process output so far: {proc.stdout}",
                    )
                    port = payload["port"]
                    token = payload["token"]

                    # `session.json` existing only means the ASGI "startup" lifespan phase
                    # has begun (see vaani/server/__main__.py's own comment on why) -- the
                    # socket may not be accepting connections for another instant, so the
                    # very first request gets a short, bounded retry on connection-refused,
                    # exactly as any real client waiting for a just-spawned server should
                    # (and as docs/API.md tells one to).
                    health = self._get_retrying(f"http://127.0.0.1:{port}/health")
                    self.assertEqual(health["ok"], True)

                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        self._get(f"http://127.0.0.1:{port}/status")
                    self.assertEqual(ctx.exception.code, 401)

                    status = self._get(
                        f"http://127.0.0.1:{port}/status",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(status["state"], "stopped")
                finally:
                    if sys.platform == "win32":
                        proc.send_signal(signal.CTRL_BREAK_EVENT)
                    else:
                        proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:  # pragma: no cover - defensive only
                        proc.kill()
                        proc.wait(timeout=5)

            self.assertFalse(
                session_path.exists(), "session.json must be removed after a clean shutdown"
            )

    @staticmethod
    def _get(url: str, *, headers: dict | None = None) -> dict:
        request = urllib.request.Request(url, headers=headers or {})
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    @classmethod
    def _get_retrying(cls, url: str, *, attempts: int = 20, delay_s: float = 0.1) -> dict:
        last_error: OSError | None = None
        for _ in range(attempts):
            try:
                return cls._get(url)
            except urllib.error.URLError as exc:
                last_error = exc
                time.sleep(delay_s)
        raise AssertionError(f"could not connect to {url} after {attempts} attempts") from last_error


if __name__ == "__main__":
    unittest.main()
