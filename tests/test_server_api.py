"""Tests for vaani.server.api (Phase 5C): the FastAPI app factory `create_app`.

Entirely fakes for the engine -- a small `FakeEngine` test double implements the public
surface `create_app` actually calls (`start`/`stop`/`restart`/`pause`/`resume`/`status`/
`devices`/`subscribe`/`unsubscribe`), recording every call so handlers can be asserted
against without a real `DictationApp`/Win32/Whisper/Ollama anywhere in this file. Real
`SettingsStore`/`HistoryStore` (5A) and a real, in-memory `vaani.dictation.dictionary.
Dictionary` back the other endpoints -- these are already unit-tested elsewhere, so this
file is only about the HTTP/WebSocket layer api.py adds on top of them.

`/transcribe-file` patches `vaani.server.api.build_session` with a fake built from
`tests/fakes.py`'s `FakeVAD`/`FakeTranscriber`/`FakeLLM`, the same pattern
`tests/test_dictation_cli.py` uses for the file CLI -- never a real Whisper model.

WebSocket test approach: FastAPI's `TestClient.websocket_connect` (an in-process ASGI
transport) rather than a real `uvicorn` thread + external WebSocket client -- see
docs/DECISIONS.md, "P5C: WebSocket test approach", for why (the installed `httpx` has no
WebSocket support, and the part file's own fallback explicitly prefers `TestClient` over a
new `websockets` dependency).
"""
from __future__ import annotations

import collections
import contextlib
import dataclasses
import io
import json
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from tests.fakes import FakeLLM, FakeTranscriber, FakeVAD, silence, tone

from vaani.dictation.config import DictationConfig
from vaani.dictation.dictionary import Dictionary
from vaani.dictation.pipeline import DictationSession
from vaani.dictation.postprocess import PostProcessor
from vaani.dictation.types import SAMPLE_RATE

from vaani.server import api
from vaani.server.store import HistoryStore, SettingsStore

TOKEN = "test-token-123"


# ---------------------------------------------------------------------------------------
# FakeEngine: the same shape as vaani.server.engine.Engine's public surface
# ---------------------------------------------------------------------------------------


class _FakeSubscriberQueue:
    """Minimal stand-in for Engine's `_SubscriberQueue`: just enough for api.py's own
    `.queue.get(timeout=...)` usage -- not the drop-oldest bound, which is 5B's own
    concern and already tested in tests/test_server_engine.py."""

    def __init__(self) -> None:
        self._deque: collections.deque = collections.deque()
        self._cv = threading.Condition()

    def put(self, item: Any) -> None:
        with self._cv:
            self._deque.append(item)
            self._cv.notify_all()

    def get(self, timeout: float | None = None) -> Any:
        with self._cv:
            if not self._deque:
                self._cv.wait(timeout=timeout)
            if not self._deque:
                return None
            return self._deque.popleft()


class _FakeSubscription:
    def __init__(self, sub_id: int, queue: _FakeSubscriberQueue) -> None:
        self.id = sub_id
        self.queue = queue


class FakeEngine:
    """Records every call; `status()`/`devices()` return whatever was configured.
    `publish()` is a test-only helper that fans a payload out to every current
    subscriber, standing in for Engine's own real event bus."""

    def __init__(
        self,
        *,
        status: dict | None = None,
        devices: list[dict] | None = None,
        status_raises: Exception | None = None,
    ) -> None:
        self._status = status if status is not None else {
            "state": "stopped",
            "model": "small",
            "llm_available": False,
            "commands_available": False,
            "last_error": None,
            "mic": "default",
        }
        self._devices = devices if devices is not None else []
        self._status_raises = status_raises
        self.start_calls = 0
        self.stop_calls = 0
        self.restart_calls = 0
        self.pause_calls = 0
        self.resume_calls = 0
        self._subs: dict[int, _FakeSubscriberQueue] = {}
        self._next_id = 1

    def start(self) -> None:
        self.start_calls += 1

    def stop(self) -> None:
        self.stop_calls += 1

    def restart(self) -> None:
        self.restart_calls += 1

    def pause(self) -> None:
        self.pause_calls += 1

    def resume(self) -> None:
        self.resume_calls += 1

    def status(self) -> dict:
        if self._status_raises is not None:
            raise self._status_raises
        return dict(self._status)

    def devices(self) -> list[dict]:
        return list(self._devices)

    def subscribe(self, maxsize: int = 256) -> _FakeSubscription:
        queue = _FakeSubscriberQueue()
        sub_id = self._next_id
        self._next_id += 1
        self._subs[sub_id] = queue
        return _FakeSubscription(sub_id, queue)

    def unsubscribe(self, subscription: _FakeSubscription) -> None:
        self._subs.pop(subscription.id, None)

    def publish(self, payload: dict) -> None:
        for queue in self._subs.values():
            queue.put(payload)


# ---------------------------------------------------------------------------------------
# app-building helper
# ---------------------------------------------------------------------------------------


class _ApiTestCase(unittest.TestCase):
    """Base class: a fresh app (real SettingsStore/HistoryStore on a tempfile, in-memory
    Dictionary) and a fresh FakeEngine per test."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.settings_store = SettingsStore(path=Path(self._tmpdir.name) / "settings.json")
        self.history_store = HistoryStore(":memory:")
        self.addCleanup(self.history_store.close)
        self.engine = FakeEngine()
        # TestClient (unless used as a context manager) never runs the app's lifespan, so
        # create_app's own on_shutdown close() never fires here -- close every Dictionary
        # this factory hands out directly instead of relying on that.
        self._dictionaries: list[Dictionary] = []
        self.app = api.create_app(
            self.engine,
            TOKEN,
            settings_store=self.settings_store,
            history_store=self.history_store,
            dictionary_factory=self._make_dictionary,
        )
        self.client = TestClient(self.app)

    def _make_dictionary(self) -> Dictionary:
        dictionary = Dictionary(":memory:")
        self._dictionaries.append(dictionary)
        self.addCleanup(dictionary.close)
        return dictionary

    def auth(self, token: str = TOKEN) -> dict:
        return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------------------
# health / auth / CORS
# ---------------------------------------------------------------------------------------


class HealthTests(_ApiTestCase):
    def test_health_needs_no_auth(self) -> None:
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True, "version": api.API_VERSION})


class AuthTests(_ApiTestCase):
    def test_missing_header_is_401(self) -> None:
        resp = self.client.get("/status")
        self.assertEqual(resp.status_code, 401)
        body = resp.json()
        self.assertEqual(body["error"], "unauthorized")
        self.assertIn("detail", body)

    def test_wrong_token_is_401(self) -> None:
        resp = self.client.get("/status", headers=self.auth("not-the-token"))
        self.assertEqual(resp.status_code, 401)

    def test_malformed_header_is_401(self) -> None:
        resp = self.client.get("/status", headers={"Authorization": TOKEN})  # no "Bearer "
        self.assertEqual(resp.status_code, 401)

    def test_correct_token_is_accepted(self) -> None:
        resp = self.client.get("/status", headers=self.auth())
        self.assertEqual(resp.status_code, 200)


class CorsTests(_ApiTestCase):
    def test_allowed_origin_gets_cors_header(self) -> None:
        resp = self.client.get("/health", headers={"Origin": "http://localhost:5173"})
        self.assertEqual(resp.headers.get("access-control-allow-origin"), "http://localhost:5173")

    def test_disallowed_origin_gets_no_cors_header(self) -> None:
        resp = self.client.get("/health", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-origin", resp.headers)

    def test_custom_allowed_origins_parameter(self) -> None:
        app = api.create_app(
            FakeEngine(),
            TOKEN,
            settings_store=self.settings_store,
            history_store=self.history_store,
            allowed_origins=["https://example.test"],
            dictionary_factory=self._make_dictionary,
        )
        client = TestClient(app)
        resp = client.get("/health", headers={"Origin": "https://example.test"})
        self.assertEqual(resp.headers.get("access-control-allow-origin"), "https://example.test")
        resp2 = client.get("/health", headers={"Origin": "http://localhost:5173"})
        self.assertNotIn("access-control-allow-origin", resp2.headers)


# ---------------------------------------------------------------------------------------
# engine status / control
# ---------------------------------------------------------------------------------------


class EngineControlTests(_ApiTestCase):
    def test_status_passes_through(self) -> None:
        resp = self.client.get("/status", headers=self.auth())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["state"], "stopped")

    def test_start_stop_restart_pause_resume_call_engine(self) -> None:
        for action, counter in (
            ("start", "start_calls"),
            ("stop", "stop_calls"),
            ("restart", "restart_calls"),
            ("pause", "pause_calls"),
            ("resume", "resume_calls"),
        ):
            resp = self.client.post(f"/engine/{action}", headers=self.auth())
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertEqual(getattr(self.engine, counter), 1, action)

    def test_engine_actions_need_auth(self) -> None:
        resp = self.client.post("/engine/start")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(self.engine.start_calls, 0)

    def test_devices_passthrough(self) -> None:
        self.engine._devices = [{"index": 0, "name": "Mic", "default": True}]
        resp = self.client.get("/devices", headers=self.auth())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"devices": [{"index": 0, "name": "Mic", "default": True}]})

    def test_unexpected_engine_exception_becomes_generic_500(self) -> None:
        engine = FakeEngine(status_raises=RuntimeError("/secret/path/leaked"))
        app = api.create_app(
            engine,
            TOKEN,
            settings_store=self.settings_store,
            history_store=self.history_store,
            dictionary_factory=self._make_dictionary,
        )
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.get("/status", headers=self.auth())
        self.assertEqual(resp.status_code, 500)
        body = resp.json()
        self.assertEqual(body["error"], "internal_error")
        self.assertNotIn("/secret/path/leaked", body["detail"])
        self.assertNotIn("RuntimeError", body["detail"])


# ---------------------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------------------


class SettingsTests(_ApiTestCase):
    def test_get_settings_returns_defaults(self) -> None:
        resp = self.client.get("/settings", headers=self.auth())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), self.settings_store.load())

    def test_patch_valid_change_round_trips(self) -> None:
        resp = self.client.patch("/settings", headers=self.auth(), json={"llm_enabled": False})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertFalse(body["settings"]["llm_enabled"])
        self.assertFalse(body["needs_restart"])
        # persisted:
        self.assertFalse(self.settings_store.load()["llm_enabled"])

    def test_patch_restart_field_reports_needs_restart(self) -> None:
        resp = self.client.patch("/settings", headers=self.auth(), json={"whisper_model": "medium"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["needs_restart"])

    def test_patch_unknown_field_is_4xx_not_500(self) -> None:
        resp = self.client.patch("/settings", headers=self.auth(), json={"no_such_field": 1})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "bad_request")

    def test_patch_invalid_value_is_4xx_not_500(self) -> None:
        resp = self.client.patch("/settings", headers=self.auth(), json={"hotkey_mode": "bogus"})
        self.assertEqual(resp.status_code, 400)

    def test_patch_non_object_body_is_400(self) -> None:
        resp = self.client.patch("/settings", headers=self.auth(), json=[1, 2, 3])
        self.assertEqual(resp.status_code, 400)

    def test_settings_need_auth(self) -> None:
        resp = self.client.get("/settings")
        self.assertEqual(resp.status_code, 401)


# ---------------------------------------------------------------------------------------
# dictionary
# ---------------------------------------------------------------------------------------


class DictionaryTests(_ApiTestCase):
    def test_add_list_remove_round_trip(self) -> None:
        resp = self.client.post("/dictionary", headers=self.auth(), json={"term": "Parikshitsinh"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"added": "Parikshitsinh"})

        resp = self.client.get("/dictionary", headers=self.auth())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"terms": ["Parikshitsinh"]})

        resp = self.client.delete(
            "/dictionary", headers=self.auth(), params={"term": "Parikshitsinh"}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"removed": "Parikshitsinh"})

        resp = self.client.get("/dictionary", headers=self.auth())
        self.assertEqual(resp.json(), {"terms": []})

    def test_remove_missing_term_is_404(self) -> None:
        resp = self.client.delete("/dictionary", headers=self.auth(), params={"term": "nobody"})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["error"], "not_found")

    def test_add_without_term_is_400(self) -> None:
        resp = self.client.post("/dictionary", headers=self.auth(), json={"language": "en"})
        self.assertEqual(resp.status_code, 400)

    def test_add_invalid_term_is_400_not_500(self) -> None:
        resp = self.client.post("/dictionary", headers=self.auth(), json={"term": ""})
        self.assertEqual(resp.status_code, 400)

    def test_dictionary_needs_auth(self) -> None:
        resp = self.client.get("/dictionary")
        self.assertEqual(resp.status_code, 401)


# ---------------------------------------------------------------------------------------
# history
# ---------------------------------------------------------------------------------------


class HistoryTests(_ApiTestCase):
    def test_list_delete_one_and_clear(self) -> None:
        id1 = self.history_store.add(raw_text="hello", final_text="Hello.")
        id2 = self.history_store.add(raw_text="world", final_text="World.")

        resp = self.client.get("/history", headers=self.auth())
        self.assertEqual(resp.status_code, 200)
        entries = resp.json()["entries"]
        self.assertEqual([e["id"] for e in entries], [id2, id1])  # most-recent-first

        resp = self.client.delete(f"/history/{id1}", headers=self.auth())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"deleted": id1})

        resp = self.client.delete(f"/history/{id1}", headers=self.auth())
        self.assertEqual(resp.status_code, 404)

        resp = self.client.delete("/history", headers=self.auth())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"cleared": True})
        self.assertEqual(self.history_store.list(), [])

    def test_history_query_filter(self) -> None:
        self.history_store.add(raw_text="a", final_text="find me please")
        self.history_store.add(raw_text="b", final_text="not a match")
        resp = self.client.get("/history", headers=self.auth(), params={"query": "find me"})
        entries = resp.json()["entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["final_text"], "find me please")

    def test_bad_limit_is_4xx_not_500(self) -> None:
        resp = self.client.get("/history", headers=self.auth(), params={"limit": -1})
        self.assertEqual(resp.status_code, 400)

    def test_history_needs_auth(self) -> None:
        resp = self.client.get("/history")
        self.assertEqual(resp.status_code, 401)


# ---------------------------------------------------------------------------------------
# /transcribe-file
# ---------------------------------------------------------------------------------------


def _good_llm(text: str) -> str:
    return json.dumps({"text": text})


def _make_fake_build_session(transcriber_script, llm_responses):
    def _fake_build_session(
        config=None, *, whisper_model="small", use_llm=True, llm_model=None,
        warmup=False, on_event=None, log=print,
    ):
        # llm_min_words=0: this fake build_session feeds a short scripted transcript
        # ("hello from the test") through a test that expects the LLM path; the real
        # default (8) would reroute it to the rules path instead. Applied via
        # dataclasses.replace() (not just a fallback default) because /transcribe-file
        # always passes a concrete config built from settings, never None.
        config = config if config is not None else DictationConfig()
        config = dataclasses.replace(config, llm_min_words=0)
        vad = FakeVAD([0.1, 0.1, 0.1] + [0.9] * 10 + [0.05] * 60)
        transcriber = FakeTranscriber(list(transcriber_script))
        llm = FakeLLM(list(llm_responses)) if use_llm else None
        dictionary = Dictionary(":memory:")
        postprocessor = PostProcessor(llm, config=config, dictionary=dictionary)
        return DictationSession(
            vad=vad, transcriber=transcriber, postprocessor=postprocessor,
            config=config, dictionary=dictionary, on_event=on_event,
        )

    return _fake_build_session


def _tiny_wav_bytes() -> bytes:
    audio = np.concatenate([tone(1.0), silence(1.0)])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio.tobytes())
    return buf.getvalue()


class TranscribeFileTests(_ApiTestCase):
    def test_happy_path(self) -> None:
        fake_build = _make_fake_build_session(
            ["hello from the test"], [_good_llm("Hello from the test.")]
        )
        with mock.patch.object(api, "build_session", fake_build):
            resp = self.client.post(
                "/transcribe-file",
                headers=self.auth(),
                files={"file": ("clip.wav", io.BytesIO(_tiny_wav_bytes()), "audio/wav")},
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["raw_text"], "hello from the test")
        self.assertEqual(body["final_text"], "Hello from the test.")
        self.assertEqual(body["path"], "llm")
        self.assertIn("timings_ms", body)

    def test_size_limit_rejected(self) -> None:
        oversized = io.BytesIO(b"0" * (api.MAX_TRANSCRIBE_FILE_BYTES + 1))
        resp = self.client.post(
            "/transcribe-file",
            headers=self.auth(),
            files={"file": ("big.wav", oversized, "audio/wav")},
        )
        self.assertEqual(resp.status_code, 413)
        self.assertEqual(resp.json()["error"], "payload_too_large")

    def test_invalid_wav_is_400_without_leaking_a_path(self) -> None:
        resp = self.client.post(
            "/transcribe-file",
            headers=self.auth(),
            files={"file": ("not-a-wav.wav", io.BytesIO(b"this is not a wav file"), "audio/wav")},
        )
        self.assertEqual(resp.status_code, 400)
        detail = resp.json()["detail"]
        self.assertNotIn("/", detail)
        self.assertNotIn("\\", detail)
        self.assertNotIn(".wav", detail)

    def test_needs_auth(self) -> None:
        resp = self.client.post(
            "/transcribe-file",
            files={"file": ("clip.wav", io.BytesIO(_tiny_wav_bytes()), "audio/wav")},
        )
        self.assertEqual(resp.status_code, 401)


# ---------------------------------------------------------------------------------------
# WebSocket /events
# ---------------------------------------------------------------------------------------


def _recv_json(ws: Any, timeout_s: float = 60.0) -> Any:
    """`ws.receive_json()` with a bounded wall-clock timeout.

    Starlette's `WebSocketTestSession.receive()` blocks forever on an `anyio` portal call
    into the background event-loop thread with no timeout parameter of its own -- under
    severe CPU contention (reproduced locally by pinning the whole test run to one CPU
    core with `taskset -c 0`), that background thread can simply take a very long time to
    get scheduled, and a test calling the raw method directly then hangs for as long as the
    contention lasts, which on a loaded/shared CI runner can exceed the whole job's
    `timeout-minutes` safety net rather than failing this one test.

    The timeout itself needs its own safety margin, twice now: a real (not artificially
    throttled) Windows CI run hit a 10s timeout here once with no other sign of
    contention; raising it to 30s, a separate real Linux CI run (this branch's CI was
    unusually busy that night, with a Windows Tauri build running concurrently in the
    same workflow) still hit 30s, with the whole 975-test suite itself taking ~52s
    instead of its usual ~22s -- real evidence of genuine host contention, not a logic
    bug in the server code under test. 60s is still comfortably bounded relative to the
    `python-windows`/`python-linux` jobs' own 15/10-minute budgets (even every one of the
    six `EventsWebSocketTests` hitting the full timeout would use well under half of
    either budget) while giving real, occasionally-contended CI hosts enough headroom to
    actually finish the round trip instead of being flagged as a false failure.

    Runs the call on a plain `daemon=True` thread (not a `concurrent.futures.
    ThreadPoolExecutor`: its context manager's `__exit__`/the interpreter-exit `atexit`
    hook both call `shutdown(wait=True)`, which blocks on the very same stuck worker thread
    we are trying to time out past -- found the hard way, by this exact hang surviving the
    first version of this helper) and polls a `queue.Queue` with the timeout instead, so a
    stuck call is simply abandoned (the daemon thread never blocks process exit) rather
    than re-hanging this helper itself. Confirmed equally well-behaved under normal
    (uncontended) conditions, where this call is indistinguishable from the raw one."""
    import queue

    result_queue: queue.Queue = queue.Queue(maxsize=1)

    def _run() -> None:
        try:
            result_queue.put(("ok", ws.receive_json()))
        except BaseException as exc:  # noqa: BLE001 - relayed to the caller's thread
            result_queue.put(("error", exc))

    threading.Thread(target=_run, daemon=True).start()
    try:
        kind, value = result_queue.get(timeout=timeout_s)
    except queue.Empty:
        raise AssertionError(f"ws.receive_json() did not return within {timeout_s}s") from None
    if kind == "error":
        raise value
    return value


def _wait_for_subscriber(engine, timeout_s: float = 10.0) -> None:
    """First-message auth has no acknowledgement frame: the server reads and checks the
    token, and only then subscribes to the engine. Publishing right after `send_text(token)`
    can therefore race ahead of the subscription and be delivered to nobody, which made
    the test wait forever (seen once on Linux CI, 2026-12-20). Wait until the server has
    actually subscribed before publishing."""
    deadline = time.monotonic() + timeout_s
    while not engine._subs:
        if time.monotonic() > deadline:
            raise AssertionError("server never subscribed to the engine's events")
        time.sleep(0.01)


class EventsWebSocketTests(_ApiTestCase):
    def test_query_token_auth_and_event_delivery(self) -> None:
        with self.client.websocket_connect(f"/events?token={TOKEN}") as ws:
            self.engine.publish({"type": "state", "state": "idle"})
            message = _recv_json(ws)
        self.assertEqual(message, {"type": "state", "state": "idle"})

    def test_wrong_query_token_is_rejected_before_accept(self) -> None:
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/events?token=wrong"):
                pass

    def test_missing_token_then_bad_first_message_is_rejected(self) -> None:
        with self.client.websocket_connect("/events") as ws:
            ws.send_text("not-the-token")
            with self.assertRaises(WebSocketDisconnect):
                _recv_json(ws)

    def test_first_message_auth_fallback_accepts_plain_token(self) -> None:
        with self.client.websocket_connect("/events") as ws:
            ws.send_text(TOKEN)
            _wait_for_subscriber(self.engine)
            self.engine.publish({"type": "mic_level", "level": 123.0})
            message = _recv_json(ws)
        self.assertEqual(message, {"type": "mic_level", "level": 123.0})

    def test_first_message_auth_fallback_accepts_json_token(self) -> None:
        with self.client.websocket_connect("/events") as ws:
            ws.send_text(json.dumps({"token": TOKEN}))
            _wait_for_subscriber(self.engine)
            self.engine.publish({"type": "partial", "segment_id": 1, "text": "hi"})
            message = _recv_json(ws)
        self.assertEqual(message, {"type": "partial", "segment_id": 1, "text": "hi"})

    def test_client_ping_does_not_break_the_connection(self) -> None:
        with self.client.websocket_connect(f"/events?token={TOKEN}") as ws:
            ws.send_text("ping")  # an unexpected, non-auth client frame once connected
            self.engine.publish({"type": "state", "state": "dictating"})
            message = _recv_json(ws)
        self.assertEqual(message, {"type": "state", "state": "dictating"})


if __name__ == "__main__":
    unittest.main()
