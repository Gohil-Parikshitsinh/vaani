"""Tests for chat.py against a fake local Ollama server (stdlib http.server -- no real network,
no real model). Streams NDJSON chunks the way Ollama's /api/chat does."""
import json
import os
import socket
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ["VAANI_DRY_RUN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from vaani import actions, chat, config, intent  # noqa: E402


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass  # keep test output quiet

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        self.server.requests.append(body)
        status, chunks = self.server.responder(body)
        self.send_response(status)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        for chunk in chunks:
            self.wfile.write((json.dumps(chunk) + "\n").encode())
            self.wfile.flush()


def _start_server(responder):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    server.responder = responder
    # A slow responder may still be writing when the client gives up after a timeout and closes
    # the socket -- that's expected in test_timeout_... below, not a real server error.
    server.handle_error = lambda *a: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _streamed(*pieces):
    def responder(body):
        chunks = [{"message": {"role": "assistant", "content": p}, "done": False} for p in pieces]
        chunks.append({"message": {"role": "assistant", "content": ""}, "done": True})
        return 200, chunks
    return responder


def _slow(delay, *pieces):
    def responder(body):
        time.sleep(delay)  # stall before sending anything, so the client's socket read times out
        chunks = [{"message": {"role": "assistant", "content": p}, "done": False} for p in pieces]
        chunks.append({"message": {"role": "assistant", "content": ""}, "done": True})
        return 200, chunks
    return responder


def _unused_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ChatTests(unittest.TestCase):
    def setUp(self):
        chat._history.clear()
        chat._last_turn = 0.0
        self._url, self._model = config.OLLAMA_URL, config.CHAT_MODEL

    def tearDown(self):
        config.OLLAMA_URL, config.CHAT_MODEL = self._url, self._model

    def test_sentence_splitting_does_not_break_on_decimals(self):
        server = _start_server(_streamed(
            "Paris is the ", "capital of France. ", "It has ", "about 2.1 million people."))
        config.OLLAMA_URL = f"http://127.0.0.1:{server.server_port}"
        config.CHAT_MODEL = "test-model"
        sents = list(chat.sentences("what is the capital of france"))
        server.shutdown()
        server.server_close()
        self.assertEqual(sents, ["Paris is the capital of France.", "It has about 2.1 million people."])

    def test_message_structure_and_followup_memory(self):
        server = _start_server(_streamed("Paris is the capital of France. "))
        config.OLLAMA_URL = f"http://127.0.0.1:{server.server_port}"
        config.CHAT_MODEL = "test-model"
        list(chat.sentences("what is the capital of france"))
        first_messages = server.requests[0]["messages"]
        self.assertEqual(first_messages[0]["role"], "system")
        self.assertEqual(first_messages[-1], {"role": "user", "content": "what is the capital of france"})

        list(chat.sentences("when was it founded"))
        server.shutdown()
        server.server_close()
        followup_messages = server.requests[1]["messages"]
        self.assertEqual(followup_messages[-1], {"role": "user", "content": "when was it founded"})
        contents = [m["content"] for m in followup_messages]
        self.assertIn("what is the capital of france", contents)  # earlier turn carried over
        self.assertTrue(any("Paris" in c for c in contents))

    def test_model_not_found_gives_pull_instruction(self):
        server = _start_server(lambda body: (404, []))
        config.OLLAMA_URL = f"http://127.0.0.1:{server.server_port}"
        config.CHAT_MODEL = "missing-model"
        with self.assertRaises(chat.ChatError) as ctx:
            list(chat.sentences("hello"))
        server.shutdown()
        server.server_close()
        self.assertIn("ollama pull missing-model", ctx.exception.spoken)

    def test_unreachable_server_does_not_crash(self):
        # Connecting to a closed loopback port is refused immediately on Linux, but on
        # some Windows environments (observed on GitHub's windows-latest runners) it is
        # silently dropped instead and the call times out -- a real platform/network
        # difference, not a chat.py bug. Force a short timeout so that, if this run
        # hits that case, the test fails fast (in well under a second) rather than
        # waiting the full chat.TIMEOUT_S (120s) before asserting; accept either
        # message, since both mean "nothing is there" to the caller.
        config.OLLAMA_URL = f"http://127.0.0.1:{_unused_port()}"
        config.CHAT_MODEL = "test-model"
        old_timeout = chat.TIMEOUT_S
        chat.TIMEOUT_S = 1.0
        try:
            with self.assertRaises(chat.ChatError) as ctx:
                list(chat.sentences("hello"))
        finally:
            chat.TIMEOUT_S = old_timeout
        if "taking too long" in ctx.exception.spoken:
            pass  # timed out instead of refusing -- acceptable, see comment above
        else:
            self.assertIn("Can't reach Ollama", ctx.exception.spoken)

    def test_timeout_gives_a_different_message_than_unreachable(self):
        server = _start_server(_slow(0.5, "hello"))
        config.OLLAMA_URL = f"http://127.0.0.1:{server.server_port}"
        config.CHAT_MODEL = "test-model"
        old_timeout = chat.TIMEOUT_S
        chat.TIMEOUT_S = 0.1  # don't actually wait 120s in a test
        try:
            with self.assertRaises(chat.ChatError) as ctx:
                list(chat.sentences("hello"))
        finally:
            chat.TIMEOUT_S = old_timeout
            server.shutdown()
            server.server_close()
        self.assertIn("taking too long", ctx.exception.spoken)
        self.assertNotIn("Can't reach Ollama", ctx.exception.spoken)

    def test_dry_run_never_calls_the_model(self):
        config.OLLAMA_URL = f"http://127.0.0.1:{_unused_port()}"  # would fail if ever contacted
        config.DRY_RUN = True
        result = actions.execute(intent.Action("ask", "anything"))
        self.assertEqual(result, "[dry-run] ask the assistant: anything")


if __name__ == "__main__":
    unittest.main()
