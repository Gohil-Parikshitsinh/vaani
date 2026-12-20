"""Tests for vaani.dictation.ollama_client.OllamaLLM against a fake local HTTP server
(stdlib http.server, same pattern as tests/test_chat.py) -- no real network, no real model."""
from __future__ import annotations

import json
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from vaani.dictation.interfaces import LLMError, LLMTimeout
from vaani.dictation.ollama_client import OllamaLLM

_SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass  # keep test output quiet

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length)) if length else {}
        self.server.requests.append(body)
        status, payload = self.server.responder(body)
        self._respond(status, payload)

    def do_GET(self):
        status, payload = self.server.responder({"_method": "GET", "_path": self.path})
        self._respond(status, payload)

    def _respond(self, status, payload):
        if payload == "__raw_malformed__":
            data = b"not json at all"
        elif payload == "__raw_truncated_utf8__":
            data = b"\xc3"  # a lone UTF-8 continuation-expecting byte with no continuation
        else:
            data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)


def _start_server(responder):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    server.responder = responder
    # A slow responder may still be writing when the client gives up after a timeout and
    # closes the socket -- that's expected in the timeout test, not a real server error.
    server.handle_error = lambda *a: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _chat_ok(content: str):
    def responder(body):
        return 200, {"message": {"role": "assistant", "content": content}, "done": True}
    return responder


def _chat_slow(delay: float, content: str):
    def responder(body):
        time.sleep(delay)
        return 200, {"message": {"role": "assistant", "content": content}, "done": True}
    return responder


def _chat_404():
    def responder(body):
        return 404, {"error": "model not found"}
    return responder


def _chat_malformed_json():
    def responder(body):
        return 200, "__raw_malformed__"
    return responder


def _chat_truncated_utf8():
    def responder(body):
        return 200, "__raw_truncated_utf8__"
    return responder


def _tags(models):
    def responder(req):
        return 200, {"models": models}
    return responder


def _unused_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class RequestShapeTests(unittest.TestCase):
    def test_request_body_shape(self) -> None:
        server = _start_server(_chat_ok('{"text": "hello"}'))
        try:
            llm = OllamaLLM("test-model", url=f"http://127.0.0.1:{server.server_port}")
            llm.complete(
                [{"role": "user", "content": "hi"}], schema=_SCHEMA, timeout_s=2.0
            )
        finally:
            server.shutdown()
            server.server_close()
        body = server.requests[0]
        self.assertEqual(body["model"], "test-model")
        self.assertEqual(body["stream"], False)
        self.assertEqual(body["format"], _SCHEMA)
        self.assertEqual(body["keep_alive"], "10m")
        self.assertEqual(body["options"]["temperature"], 0)
        self.assertEqual(body["options"]["num_predict"], 400)
        self.assertEqual(body["messages"], [{"role": "user", "content": "hi"}])

    def test_custom_keep_alive_and_num_predict(self) -> None:
        server = _start_server(_chat_ok('{"text": "hello"}'))
        try:
            llm = OllamaLLM(
                "test-model",
                url=f"http://127.0.0.1:{server.server_port}",
                keep_alive="5m",
                num_predict=100,
            )
            llm.complete([{"role": "user", "content": "hi"}], schema=_SCHEMA, timeout_s=2.0)
        finally:
            server.shutdown()
            server.server_close()
        body = server.requests[0]
        self.assertEqual(body["keep_alive"], "5m")
        self.assertEqual(body["options"]["num_predict"], 100)


class CompleteTests(unittest.TestCase):
    def test_returns_message_content(self) -> None:
        server = _start_server(_chat_ok('{"text": "cleaned up text"}'))
        try:
            llm = OllamaLLM("test-model", url=f"http://127.0.0.1:{server.server_port}")
            result = llm.complete([{"role": "user", "content": "hi"}], schema=_SCHEMA, timeout_s=2.0)
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(result, '{"text": "cleaned up text"}')

    def test_timeout_raises_llm_timeout(self) -> None:
        server = _start_server(_chat_slow(0.5, '{"text": "too slow"}'))
        try:
            llm = OllamaLLM("test-model", url=f"http://127.0.0.1:{server.server_port}")
            with self.assertRaises(LLMTimeout):
                llm.complete([{"role": "user", "content": "hi"}], schema=_SCHEMA, timeout_s=0.1)
        finally:
            server.shutdown()
            server.server_close()

    def test_404_gives_pull_instruction(self) -> None:
        server = _start_server(_chat_404())
        try:
            llm = OllamaLLM("missing-model", url=f"http://127.0.0.1:{server.server_port}")
            with self.assertRaises(LLMError) as ctx:
                llm.complete([{"role": "user", "content": "hi"}], schema=_SCHEMA, timeout_s=2.0)
        finally:
            server.shutdown()
            server.server_close()
        self.assertIn("ollama pull missing-model", str(ctx.exception))

    def test_unreachable_port_raises_llm_error(self) -> None:
        # Connecting to a closed loopback port is refused immediately on Linux (an
        # OSError, classified as LLMError "unreachable"), but on some Windows
        # environments (observed on GitHub's windows-latest runners) the connection
        # attempt is silently dropped instead of refused and the call times out before
        # the OS ever reports a refusal -- a real platform/network difference, not a
        # bug in the classification logic below. Both outcomes mean "nothing is there"
        # from the caller's point of view, so accept either; just confirm we get one of
        # exactly these two LLM errors, never an unhandled exception or a success.
        llm = OllamaLLM("test-model", url=f"http://127.0.0.1:{_unused_port()}")
        with self.assertRaises(LLMError) as ctx:
            llm.complete([{"role": "user", "content": "hi"}], schema=_SCHEMA, timeout_s=1.0)
        if isinstance(ctx.exception, LLMTimeout):
            self.assertIn("timed out", str(ctx.exception))
        else:
            self.assertIn("unreachable", str(ctx.exception))

    def test_malformed_json_raises_llm_error(self) -> None:
        server = _start_server(_chat_malformed_json())
        try:
            llm = OllamaLLM("test-model", url=f"http://127.0.0.1:{server.server_port}")
            with self.assertRaises(LLMError) as ctx:
                llm.complete([{"role": "user", "content": "hi"}], schema=_SCHEMA, timeout_s=2.0)
        finally:
            server.shutdown()
            server.server_close()
        self.assertNotIsInstance(ctx.exception, LLMTimeout)

    def test_truncated_utf8_response_raises_llm_error(self) -> None:
        # A response body cut off mid multi-byte UTF-8 character (plausible here, since
        # dictated/command text is routinely Devanagari/Gujarati) makes json.loads() raise
        # UnicodeDecodeError directly rather than JSONDecodeError -- regression test for a
        # bug where that slipped past the except clause and crashed the caller.
        server = _start_server(_chat_truncated_utf8())
        try:
            llm = OllamaLLM("test-model", url=f"http://127.0.0.1:{server.server_port}")
            with self.assertRaises(LLMError) as ctx:
                llm.complete([{"role": "user", "content": "hi"}], schema=_SCHEMA, timeout_s=2.0)
        finally:
            server.shutdown()
            server.server_close()
        self.assertNotIsInstance(ctx.exception, LLMTimeout)

    def test_missing_message_content_raises_llm_error(self) -> None:
        server = _start_server(lambda body: (200, {"done": True}))
        try:
            llm = OllamaLLM("test-model", url=f"http://127.0.0.1:{server.server_port}")
            with self.assertRaises(LLMError):
                llm.complete([{"role": "user", "content": "hi"}], schema=_SCHEMA, timeout_s=2.0)
        finally:
            server.shutdown()
            server.server_close()


class AvailableTests(unittest.TestCase):
    def test_true_when_model_listed(self) -> None:
        server = _start_server(_tags([{"name": "llama3.2:3b"}, {"name": "mistral:latest"}]))
        try:
            llm = OllamaLLM("llama3.2:3b", url=f"http://127.0.0.1:{server.server_port}")
            self.assertTrue(llm.available())
        finally:
            server.shutdown()
            server.server_close()

    def test_false_when_model_not_listed(self) -> None:
        server = _start_server(_tags([{"name": "mistral:latest"}]))
        try:
            llm = OllamaLLM("llama3.2:3b", url=f"http://127.0.0.1:{server.server_port}")
            self.assertFalse(llm.available())
        finally:
            server.shutdown()
            server.server_close()

    def test_false_when_unreachable(self) -> None:
        llm = OllamaLLM("llama3.2:3b", url=f"http://127.0.0.1:{_unused_port()}")
        self.assertFalse(llm.available())


class WarmupTests(unittest.TestCase):
    def test_warmup_returns_elapsed_seconds(self) -> None:
        server = _start_server(_chat_ok('{"text": "pong"}'))
        try:
            llm = OllamaLLM("test-model", url=f"http://127.0.0.1:{server.server_port}")
            elapsed = llm.warmup(timeout_s=5.0)
        finally:
            server.shutdown()
            server.server_close()
        self.assertIsInstance(elapsed, float)
        self.assertGreaterEqual(elapsed, 0.0)


if __name__ == "__main__":
    unittest.main()
