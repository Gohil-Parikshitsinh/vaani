"""Stdlib-only Ollama client for the dictation LLM post-processor (1F).

Separate from vaani/chat.py (the assistant's streaming Q&A client): this one wants a
single non-streaming, schema-constrained reply with a short, dictation-specific timeout
budget, not a long streamed conversation. Both talk to the same local Ollama server, so
the urllib error-handling shape is deliberately similar, but nothing is imported between
them -- they can fail/timeout independently and belong to different app modes.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from vaani.dictation.interfaces import LLMError, LLMTimeout


class OllamaLLM:
    """Implements the dictation-core `LLM` protocol against a local Ollama server."""

    def __init__(
        self,
        model: str = "llama3.2:3b",
        *,
        url: str = "http://localhost:11434",
        keep_alive: str = "10m",
        num_predict: int = 400,
    ) -> None:
        self.model = model
        self.url = url.rstrip("/")
        self.keep_alive = keep_alive
        self.num_predict = num_predict

    def complete(self, messages: list[dict[str, str]], *, schema: dict, timeout_s: float) -> str:
        """POST /api/chat with stream=false and a JSON schema; return message.content."""
        body = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": schema,
            "keep_alive": self.keep_alive,
            "options": {"temperature": 0, "num_predict": self.num_predict},
        }
        data = self._post("/api/chat", body, timeout_s)
        try:
            return data["message"]["content"]
        except (KeyError, TypeError) as e:
            raise LLMError(f"ollama response missing message.content: {data!r}") from e

    def warmup(self, timeout_s: float = 60) -> float:
        """Send a tiny request so Ollama loads the model before the first real dictation.

        Returns the elapsed seconds. Raises LLMError/LLMTimeout like complete() -- it is
        the caller's choice whether a failed warmup is fatal or just logged.
        """
        start = time.perf_counter()
        self.complete(
            [{"role": "user", "content": "ping"}],
            schema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
            timeout_s=timeout_s,
        )
        return time.perf_counter() - start

    def available(self, timeout_s: float = 1.0) -> bool:
        """True if Ollama answers /api/tags within timeout_s and lists this model."""
        try:
            data = self._get("/api/tags", timeout_s)
        except LLMError:
            return False
        models = data.get("models", []) if isinstance(data, dict) else []
        names: set[str] = set()
        for m in models:
            if not isinstance(m, dict):
                continue
            for key in ("name", "model"):
                value = m.get(key)
                if isinstance(value, str):
                    names.add(value)
        if self.model in names:
            return True
        # Ollama tag names often carry an explicit ":latest"/":tag" suffix even when the
        # caller asked for the bare name, and vice versa -- compare the base name too.
        bases = {name.split(":", 1)[0] for name in names}
        return self.model.split(":", 1)[0] in bases

    # -- internals --------------------------------------------------------------------

    def _post(self, path: str, body: dict, timeout_s: float) -> dict:
        req = urllib.request.Request(
            self.url + path, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        return self._send(req, timeout_s)

    def _get(self, path: str, timeout_s: float) -> dict:
        req = urllib.request.Request(self.url + path)
        return self._send(req, timeout_s)

    def _send(self, req: urllib.request.Request, timeout_s: float) -> dict:
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise LLMError(f"model not installed: run ollama pull {self.model}") from e
            raise LLMError(f"ollama http error: {e.code} {e.reason}") from e
        except TimeoutError as e:
            raise LLMTimeout(f"ollama timed out after {timeout_s}s: {e}") from e
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                raise LLMTimeout(f"ollama timed out after {timeout_s}s: {e}") from e
            raise LLMError(f"ollama unreachable: {e}") from e
        except OSError as e:
            raise LLMError(f"ollama unreachable: {e}") from e
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            # UnicodeDecodeError (e.g. a response truncated mid multi-byte UTF-8 character --
            # routine here, since dictated/command text is often Devanagari/Gujarati) is a
            # ValueError like JSONDecodeError, but json.loads() raises it directly rather than
            # wrapping it, so it must be caught explicitly or it would propagate uncaught.
            raise LLMError(f"ollama returned invalid JSON: {e}") from e
