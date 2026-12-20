"""Phase 5C: the local backend's FastAPI app (`create_app`).

`create_app` only *builds* the ASGI app -- it never starts a network listener itself.
Binding to 127.0.0.1, picking/reporting the actual port, and writing
`%APPDATA%\\Vaani\\session.json` (token + port) are 5D's job in `vaani/server/__main__.py`;
this module is importable (and its app fully testable via `TestClient`) without uvicorn
ever actually listening on a socket.

Every request (except `GET /health`) needs `Authorization: Bearer <token>`; the WebSocket
`/events` endpoint takes the token as a `?token=` query parameter, or, if that is absent,
as the connection's first message (see `_events_ws` for the exact shape accepted). CORS is
restricted to the Tauri webview origins plus the Vite dev server by default.

Design choices worth noting for 5D/future readers (also recorded in docs/DECISIONS.md):
- `create_app(engine, token, *, settings_store, history_store, allowed_origins=...,
  dictionary_factory=None)`: the part file's own sketch was `create_app(engine, token, *,
  allowed_origins)`, but `Engine` (5B) exposes no public getter for the `SettingsStore`/
  `HistoryStore` it was built with, and this module must not edit `vaani/server/engine.py`
  -- so `create_app` takes both stores directly. 5D already has to construct both to build
  `Engine` in the first place, so passing them again here costs it nothing.
- The dictionary endpoints and `/transcribe-file` each need a `Dictionary`/one-shot
  `DictationSession`; neither goes through the live `Engine`/`DictationApp` (see their own
  docstrings below for why), so this module opens its own `Dictionary(dictionary_path())`
  (overridable via `dictionary_factory`, closed on app shutdown).
- `GET /settings` returns `SettingsStore.load()` (the file+defaults layer), not
  `effective()` (which also layers in environment variables / CLI overrides): `PATCH
  /settings` only ever writes the file layer, so showing `effective()` here could show the
  user a value an env var is quietly overriding, one `PATCH` can never actually change.
  `/transcribe-file` uses `effective()` instead, since it must reflect whatever the running
  process was actually configured with.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import secrets
import tempfile
from typing import Any, Callable, Sequence

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    File,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from vaani.dictation.audio_io import read_wav
from vaani.dictation.config import DictationConfig
from vaani.dictation.dictionary import Dictionary
from vaani.dictation.pipeline import build_session
from vaani.dictation.types import frames_from_audio
from vaani.server.store import HistoryStore, SettingsStore, dictionary_path

logger = logging.getLogger(__name__)

# No project-wide version constant exists yet (see docs/DECISIONS.md, "P5C: API version
# literal"); this is a local placeholder for /health until one does.
API_VERSION = "0.1.0"

DEFAULT_ALLOWED_ORIGINS: tuple[str, ...] = (
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "http://localhost:5173",  # Vite dev server
)

# POST /transcribe-file: multipart body size limit (P5-backend.md's own 20 MB bullet).
MAX_TRANSCRIBE_FILE_BYTES = 20 * 1024 * 1024

_ERROR_NAMES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    422: "validation_error",
    500: "internal_error",
}

# WebSocket close code for "auth failed" (RFC 6455 reserves 4000-4999 for applications;
# 1008 -- policy violation -- is the closest standard code, so this module uses that
# rather than inventing an app-specific one).
_WS_AUTH_FAILED = 1008


def create_app(
    engine: Any,
    token: str,
    *,
    settings_store: SettingsStore,
    history_store: HistoryStore,
    allowed_origins: Sequence[str] = DEFAULT_ALLOWED_ORIGINS,
    dictionary_factory: Callable[[], Dictionary] | None = None,
) -> FastAPI:
    """Build the ASGI app. `engine` only needs to support the public surface
    `vaani.server.engine.Engine` documents (`start`/`stop`/`restart`/`pause`/`resume`/
    `status`/`devices`/`subscribe`/`unsubscribe`) -- tests pass a fake, never a real one.
    """
    dictionary = (dictionary_factory or (lambda: Dictionary(dictionary_path())))()

    async def _close_dictionary() -> None:
        dictionary.close()

    app = FastAPI(title="Vaani backend", version=API_VERSION, on_shutdown=[_close_dictionary])

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(allowed_origins),
        allow_methods=["*"],
        allow_headers=["*"],
        allow_credentials=False,
    )

    # -- error handling: never leak a stack trace or raw exception message -------------

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": _ERROR_NAMES.get(exc.status_code, "error"), "detail": str(exc.detail)},
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"error": "validation_error", "detail": str(exc.errors())},
        )

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        # Logged server-side only -- the response body never carries exc's own message
        # (which could contain a filesystem path or similar).
        logger.exception("unhandled exception in request handler")
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "detail": "internal server error"},
        )

    # -- auth ---------------------------------------------------------------------------

    def _require_token(request: Request) -> None:
        auth = request.headers.get("authorization", "")
        prefix = "Bearer "
        if not auth.startswith(prefix) or not secrets.compare_digest(auth[len(prefix) :], token):
            raise HTTPException(status_code=401, detail="missing or invalid bearer token")

    protected = APIRouter(dependencies=[Depends(_require_token)])

    # -- health (no auth) -----------------------------------------------------------------

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "version": API_VERSION}

    # -- engine status / control -----------------------------------------------------------

    @protected.get("/status")
    async def get_status() -> dict:
        return engine.status()

    @protected.post("/engine/start")
    async def engine_start() -> dict:
        engine.start()
        return engine.status()

    @protected.post("/engine/stop")
    async def engine_stop() -> dict:
        engine.stop()
        return engine.status()

    @protected.post("/engine/restart")
    async def engine_restart() -> dict:
        engine.restart()
        return engine.status()

    @protected.post("/engine/pause")
    async def engine_pause() -> dict:
        engine.pause()
        return engine.status()

    @protected.post("/engine/resume")
    async def engine_resume() -> dict:
        engine.resume()
        return engine.status()

    @protected.get("/devices")
    async def get_devices() -> dict:
        return {"devices": engine.devices()}

    # -- settings ---------------------------------------------------------------------------

    @protected.get("/settings")
    async def get_settings() -> dict:
        return settings_store.load()

    @protected.patch("/settings")
    async def patch_settings(request: Request) -> dict:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="request body must be a JSON object")
        try:
            new_settings, needs_restart = settings_store.patch(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"settings": new_settings, "needs_restart": needs_restart}

    # -- dictionary (vaani.dictation.dictionary.Dictionary, not the live Engine) -----------

    @protected.get("/dictionary")
    async def list_dictionary_terms(language: str | None = None) -> dict:
        return {"terms": dictionary.terms(language)}

    @protected.post("/dictionary")
    async def add_dictionary_term(request: Request) -> dict:
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("term"), str):
            raise HTTPException(status_code=400, detail="body must include a string 'term'")
        language = body.get("language")
        source = body.get("source", "manual")
        try:
            dictionary.add(body["term"], language, source)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"added": body["term"]}

    @protected.delete("/dictionary")
    async def remove_dictionary_term(term: str, language: str | None = None) -> dict:
        removed = dictionary.remove(term, language)
        if not removed:
            raise HTTPException(status_code=404, detail="term not found")
        return {"removed": term}

    # -- history ------------------------------------------------------------------------------

    @protected.get("/history")
    async def list_history(limit: int = 50, offset: int = 0, query: str | None = None) -> dict:
        try:
            entries = history_store.list(limit=limit, offset=offset, query=query)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"entries": entries}

    @protected.delete("/history/{entry_id}")
    async def delete_history_entry(entry_id: int) -> dict:
        removed = history_store.delete(entry_id)
        if not removed:
            raise HTTPException(status_code=404, detail="history entry not found")
        return {"deleted": entry_id}

    @protected.delete("/history")
    async def clear_history() -> dict:
        history_store.clear()
        return {"cleared": True}

    # -- transcribe-file: a fresh, one-shot DictationSession, never the live Engine -----------
    #
    # `/transcribe-file` must work even while the engine itself is stopped or paused (it is
    # explicitly "for testing without a mic"), so it cannot route through `engine`'s single
    # background-thread `DictationApp` at all -- it builds its own `DictationSession` via
    # `build_session()` (the same real factory `python -m vaani.dictation FILE.wav` uses),
    # feeds it the whole file as if a hotkey had been held for its entire length, and closes
    # it again. This means every call reloads Whisper (and the LLM availability check) from
    # scratch -- slow, but simple and correct, with no shared mutable state to get wrong
    # across requests; a future part can add caching if this endpoint turns out to be used
    # often (see docs/DECISIONS.md, "P5C: /transcribe-file does not cache its pipeline").

    @protected.post("/transcribe-file")
    async def transcribe_file(
        file: UploadFile = File(...),
        lang: str | None = None,
        profile: str | None = None,
    ) -> dict:
        contents = await _read_limited(file, MAX_TRANSCRIBE_FILE_BYTES)

        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(suffix=".wav")
            with os.fdopen(fd, "wb") as fh:
                fh.write(contents)

            try:
                audio = read_wav(tmp_path)
            except (ValueError, OSError) as exc:
                # read_wav()'s own message embeds the path it was given -- that path is
                # this handler's own tempfile, a filesystem detail that must never reach
                # the client (see the module's error-handling rule). Logged in full
                # server-side; the client only gets a generic, path-free reason.
                logger.info("/transcribe-file: unreadable upload (%s)", exc)
                raise HTTPException(
                    status_code=400,
                    detail="not a readable 16-bit PCM WAV file",
                ) from exc

            settings = settings_store.effective()
            config = DictationConfig(
                language=settings["language"],
                llm_enabled=settings["llm_enabled"],
                llm_model=settings["llm_model"],
                llm_timeout_s=settings["llm_timeout_s"],
                llm_fewshot=settings.get("llm_fewshot", DictationConfig.llm_fewshot),
                llm_min_words=settings.get("llm_min_words", DictationConfig.llm_min_words),
                dictionary_path=str(dictionary_path()),
            )
            try:
                session = build_session(
                    config,
                    whisper_model=settings["whisper_model"],
                    use_llm=settings["llm_enabled"],
                    llm_model=settings["llm_model"],
                    warmup=False,
                    on_event=None,
                    log=lambda *a, **k: None,
                )
            except Exception as exc:
                logger.exception("/transcribe-file: build_session failed")
                raise HTTPException(
                    status_code=500, detail="transcription pipeline unavailable"
                ) from exc

            try:
                begin_kwargs: dict[str, Any] = {"language": lang}
                if profile is not None:
                    begin_kwargs["profile"] = profile
                session.begin(**begin_kwargs)
                for frame in frames_from_audio(audio):
                    session.feed(frame)
                result = session.end()
            finally:
                session.close()
            return result.to_dict()
        finally:
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    os.remove(tmp_path)

    # -- WebSocket /events ------------------------------------------------------------------

    @app.websocket("/events")
    async def events_ws(websocket: WebSocket) -> None:
        await _run_events_ws(websocket, engine, token)

    app.include_router(protected)
    return app


async def _read_limited(upload: UploadFile, limit: int) -> bytes:
    """Reads `upload` in chunks, raising 413 as soon as `limit` is exceeded, rather than
    buffering an arbitrarily large upload fully before checking its size."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail=f"file exceeds the {limit}-byte limit")
        chunks.append(chunk)
    return b"".join(chunks)


# ---------------------------------------------------------------------------------------
# WebSocket /events: auth, then fan out Engine's already-JSON-shaped event payloads
# ---------------------------------------------------------------------------------------
#
# `Engine._on_app_event` (5B) already converts every event to a plain dict via its own
# `.to_dict()` before fanning it out to subscribers (`payload = event.to_dict() if
# hasattr(event, "to_dict") else {"type": "unknown"}`) -- every event type in
# `vaani.dictation.types` and `vaani.desktop.app` already carries a `to_dict()`. So there is
# already a "lightweight serialization helper" in the sense the part file asks for; this
# module does not need a second one, it only needs to read already-dict payloads off
# `engine.subscribe()`'s queue and call `websocket.send_json` on them.


def _extract_token_from_first_message(raw: str) -> str | None:
    """The first-message auth fallback's payload shape is this module's own choice (see
    docs/DECISIONS.md, "P5C: WebSocket first-message auth shape"): JSON `{"token": "..."}`,
    or, if the text does not parse as JSON, the raw text treated as the token itself (so a
    client that just sends the bare token string as its first frame still works)."""
    import json

    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return raw
    if isinstance(payload, dict):
        value = payload.get("token")
        return value if isinstance(value, str) else None
    return None


async def _run_events_ws(websocket: WebSocket, engine: Any, token: str) -> None:
    provided = websocket.query_params.get("token")
    if provided is not None:
        if not secrets.compare_digest(provided, token):
            await websocket.close(code=_WS_AUTH_FAILED)
            return
        await websocket.accept()
    else:
        await websocket.accept()
        try:
            first = await asyncio.wait_for(websocket.receive_text(), timeout=5.0)
        except (asyncio.TimeoutError, WebSocketDisconnect):
            await websocket.close(code=_WS_AUTH_FAILED)
            return
        first_token = _extract_token_from_first_message(first)
        if first_token is None or not secrets.compare_digest(first_token, token):
            await websocket.close(code=_WS_AUTH_FAILED)
            return

    subscription = engine.subscribe()
    try:
        await _pump_events(websocket, subscription)
    finally:
        engine.unsubscribe(subscription)


async def _pump_events(websocket: WebSocket, subscription: Any) -> None:
    """Runs until the client disconnects: one task forwards events from `subscription`'s
    queue to the socket, the other just waits for a disconnect (or any client frame, which
    is read and silently ignored -- see the module docstring's note on client pings: this
    module does not reply to a client ping/text frame, it simply never errors on one,
    which is enough for a client that only cares about the server pushing events out)."""

    async def _send_loop() -> None:
        while True:
            item = await asyncio.to_thread(subscription.queue.get, 0.5)
            if item is not None:
                await websocket.send_json(item)

    async def _recv_loop() -> None:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                return
            # Any other client frame (a ping, or anything else) is read and dropped.

    send_task = asyncio.ensure_future(_send_loop())
    recv_task = asyncio.ensure_future(_recv_loop())
    try:
        done, pending = await asyncio.wait(
            {send_task, recv_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                raise exc
    except WebSocketDisconnect:
        pass
    finally:
        for task in (send_task, recv_task):
            task.cancel()
        for task in (send_task, recv_task):
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, Exception):
                await task


__all__ = [
    "API_VERSION",
    "DEFAULT_ALLOWED_ORIGINS",
    "MAX_TRANSCRIBE_FILE_BYTES",
    "create_app",
]
