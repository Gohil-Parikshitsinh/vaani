"""Engine: Phase 5B's controllable wrapper around `DictationApp` (Phase 2F/3D).

`DictationApp` already owns the hotkey listener, the microphone, the injector and one
`DictationSession`, and already requires a single controller thread to touch them (see its
own module docstring) -- Engine does not reimplement any of that. It only adds what 5C's
API server needs to drive the proven app over HTTP/WebSocket instead of a blocking CLI:

- `start()`/`stop()`/`restart()` run `DictationApp.run()` on a background thread Engine
  owns, and report back a `status()` any other thread can poll safely (every read is taken
  under one lock; see the FINAL REPORT's note on thread safety for 5C).
- `pause()`/`resume()`: see `_PausableHotkey` below for exactly how "hotkey ignored while
  paused" is implemented and why.
- An event bus: `DictationApp`'s `on_event` hook (added in `vaani/desktop/app.py` for this
  part -- `StateEvent`/`MicLevelEvent`/`CommandResultEvent`) and `DictationSession`'s own,
  pre-existing one (`vaani.dictation.types`' `SpeakingEvent`/`PartialEvent`/`FinalEvent`/
  `ErrorEvent`, wired through by `real_factory` passing the *same* callback to both
  `build_session(on_event=...)` and `DictationApp(..., on_event=...)`) are fanned out to
  `subscribe()`rs through bounded, thread-safe queues that drop the OLDEST event when full
  (see `_SubscriberQueue`) -- a slow or absent subscriber can never block the engine thread.
- `devices()`: lazy `sounddevice` import, never at module import time (see `_list_input_devices`).

`real_factory` is the default, real wiring (Win32 hotkey/injector/window, `sounddevice`
microphone, Whisper, Ollama) -- the same components `vaani/desktop/app.py`'s own `main()`
uses for `python -m vaani dictate`, just settings-dict-driven instead of argparse-driven, so
Engine is a second, controllable entry point onto the exact same stack, not a parallel
implementation of it. Like `main()`'s own Windows-only pieces, none of it is importable
*and callable* on Linux, so it is never invoked by this part's tests -- tests pass their own
`factory` built entirely from `tests/desktop_fakes.py` + `tests/fakes.py`.
"""
from __future__ import annotations

import dataclasses
import logging
import threading
import time
from collections import deque
from typing import Any, Callable, Mapping

from vaani.desktop.app import (
    CommandResultEvent,
    DictationApp,
    MicLevelEvent,
    StateEvent,
)
from vaani.desktop.interfaces import HotkeyEvent, HotkeyListener
from vaani.desktop.settings import DesktopSettings
from vaani.dictation.config import DictationConfig
from vaani.dictation.types import ErrorEvent, FinalEvent
from vaani.friendly_errors import friendly_message
from vaani.logging_setup import transcripts_enabled
from vaani.server.store import HistoryStore, SettingsStore, dictionary_path

logger = logging.getLogger(__name__)

# Engine-level lifecycle states (distinct from DictationApp's own idle/dictating/processing/
# stopped StateEvent vocabulary -- see `_compute_state_locked`).
_ENGINE_STOPPED = "stopped"
_ENGINE_RUNNING = "running"
_ENGINE_ERROR = "error"

# How long stop()/restart() wait for DictationApp.run() to return before giving up (it is
# designed to return quickly -- stop() just signals should_stop and closes the hotkey/audio/
# session -- so this is a generous upper bound, not an expected wait).
_STOP_JOIN_TIMEOUT_S = 10.0

# Default bound on each subscriber's event queue (see `_SubscriberQueue`).
_DEFAULT_SUBSCRIBER_MAXSIZE = 256


# ---------------------------------------------------------------------------------------
# pause()/resume(): "hotkey ignored while paused"
# ---------------------------------------------------------------------------------------


class _PausableHotkey:
    """Wraps a real (or fake) `HotkeyListener` so `Engine.pause()` can make `DictationApp`
    see no new PRESS at all while paused, without `DictationApp` needing any pause concept
    of its own.

    Decision (see docs/DECISIONS.md, "P5B: pause/resume"): a wrapping layer that drops
    events before they reach `DictationApp`, rather than adding pause/resume to
    `DictationApp` itself. `DictationApp` already depends only on the `HotkeyListener`
    Protocol (start/stop/running), not a concrete class, specifically so a different
    implementation can be swapped in -- this is exactly that, and it keeps 5B's whole
    pause/resume feature in one small, independently testable class instead of adding a new
    state to `DictationApp`'s own `_State` enum (which Phase 2/3 already use for the
    dictate/command chords and which 5C never touches directly).

    Only PRESS is dropped while paused: a RELEASE/CANCEL for an utterance that was already
    in progress when `pause()` was called is still delivered, so pausing mid-dictation
    cannot strand `DictationApp` in `DICTATING`/`COMMAND_CAPTURING` forever with no way to
    end it. A new PRESS while paused is simply never forwarded -- not logged as "ignored"
    (unlike the already-dictating case) since, from `DictationApp`'s point of view, nothing
    happened at all.
    """

    def __init__(self, inner: HotkeyListener, is_paused: Callable[[], bool]) -> None:
        self._inner = inner
        self._is_paused = is_paused
        self._callback: Callable[..., None] | None = None

    def start(self, callback: Callable[..., None]) -> None:
        self._callback = callback
        self._inner.start(self._dispatch)

    def _dispatch(self, event: HotkeyEvent, chord: str = "dictate") -> None:
        if self._is_paused() and event is HotkeyEvent.PRESS:
            return
        if self._callback is not None:
            self._callback(event, chord)

    def stop(self) -> None:
        self._inner.stop()

    @property
    def running(self) -> bool:
        return self._inner.running


# ---------------------------------------------------------------------------------------
# bounded, thread-safe, drop-oldest subscriber queues
# ---------------------------------------------------------------------------------------


class _SubscriberQueue:
    """One subscriber's bounded event queue.

    Backed by `collections.deque(maxlen=...)`, whose own `append()` already drops the
    OLDEST element (the opposite end from the one being appended to) once the deque is
    full -- exactly the "drop oldest, never newest, never block" contract this needs, so
    there is no new eviction logic to get wrong. A lock only serializes concurrent
    `put()`s (the engine thread and `DictationSession`'s own streaming-transcriber worker
    thread can both emit events -- see the module docstring) and wakes a blocked `get()`.
    """

    def __init__(self, maxsize: int = _DEFAULT_SUBSCRIBER_MAXSIZE) -> None:
        if maxsize <= 0:
            raise ValueError(f"maxsize must be positive, got {maxsize}")
        self._deque: deque = deque(maxlen=maxsize)
        self._cv = threading.Condition()
        self._closed = False

    def put(self, item: Any) -> None:
        """Never blocks, never raises: appends, dropping the oldest item if full."""
        with self._cv:
            self._deque.append(item)
            self._cv.notify_all()

    def get(self, timeout: float | None = None) -> Any:
        """The oldest still-queued item, or `None` on timeout/if closed with nothing left."""
        with self._cv:
            if not self._deque and not self._closed:
                self._cv.wait(timeout=timeout)
            if not self._deque:
                return None
            return self._deque.popleft()

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self._cv.notify_all()

    def __len__(self) -> int:
        with self._cv:
            return len(self._deque)


@dataclasses.dataclass
class Subscription:
    """A handle `subscribe()` returns: `id` for `unsubscribe()`, `queue` to read events from."""

    id: int
    queue: _SubscriberQueue


# ---------------------------------------------------------------------------------------
# device listing
# ---------------------------------------------------------------------------------------


def _devices_from_query(infos: list[Mapping[str, Any]], default_index: int) -> list[dict]:
    """Pure part of `devices()`: input-capable devices only (same `max_input_channels > 0`
    rule as `vaani.desktop.audio.resolve_device`), each tagged with whether it is the
    default input device. Testable without `sounddevice` by passing synthetic query results.
    """
    result = []
    for i, info in enumerate(infos):
        if info.get("max_input_channels", 0) <= 0:
            continue
        result.append(
            {"index": i, "name": info.get("name", f"device {i}"), "default": i == default_index}
        )
    return result


def _list_input_devices() -> list[dict]:
    """The real device listing: lazy `sounddevice` import (never at module import time, and
    never reached by this part's tests, which monkeypatch this whole function instead)."""
    import sounddevice as sd  # lazy -- see the module docstring

    infos = sd.query_devices()
    try:
        default_index = sd.default.device[0]
    except Exception:  # pragma: no cover - best-effort only, platform/config dependent
        default_index = -1
    return _devices_from_query(infos, default_index)


# ---------------------------------------------------------------------------------------
# the real factory
# ---------------------------------------------------------------------------------------


def real_factory(
    settings: Mapping[str, Any],
    *,
    on_event: Callable[[object], None],
    log: Callable[..., None],
    is_paused: Callable[[], bool],
) -> tuple[DictationApp, dict[str, Any]]:
    """Build a real `DictationApp` from an `effective()`-shaped settings dict (see
    `vaani.server.store.SettingsStore`) -- the Windows/hardware/Ollama wiring `python -m
    vaani dictate`'s own `main()` does, reused here instead of duplicated, just driven by a
    settings dict instead of `argparse.Namespace`. Every Windows-only/hardware import stays
    inside this function, never at module import time, so this module stays importable (if
    not callable) on Linux, like `vaani/desktop/app.py`'s own `main()`.

    Returns `(app, info)`; `info` carries the handful of facts `Engine.status()` needs that
    `DictationApp` has no public getter for (Phase 3D's `_build_commands()` already accepts
    the same trade-off for `commands_enabled`/`commands_disabled_reason` -- see its own
    docstring -- for the same reason: `build_session()` does not expose the LLM object it
    built internally, so whether the LLM actually ended up available has to be checked again
    here, not read back out of the session).
    """
    from vaani.desktop.audio import MicrophoneSource
    from vaani.desktop.hotkey import WindowsHotkeyListener
    from vaani.desktop.inject import WindowsInjector
    from vaani.desktop.window import WindowsForegroundApp
    from vaani.dictation.ollama_client import OllamaLLM
    from vaani.dictation.pipeline import build_session

    desktop_settings = DesktopSettings(
        hotkey=settings["hotkey"],
        hotkey_mode=settings["hotkey_mode"],
        command_hotkey=settings["command_hotkey"],
        mic_device=settings["mic_device"],
        beeps=settings["beeps"],
    )
    config = DictationConfig(
        language=settings["language"],
        llm_enabled=settings["llm_enabled"],
        llm_model=settings["llm_model"],
        llm_timeout_s=settings["llm_timeout_s"],
        llm_fewshot=settings.get("llm_fewshot", DictationConfig.llm_fewshot),
        llm_min_words=settings.get("llm_min_words", DictationConfig.llm_min_words),
        dictionary_path=str(dictionary_path()),
    )

    # `info` is created before build_session() because the LLM outcome arrives through
    # on_llm_ready -- on a background thread when AI clean-up is on (see build_session's
    # background_llm). Engine keeps this same dict object as `self._info` and status() reads
    # it, so the flip from "loading" to available/unavailable shows up without a restart.
    # `llm_loading` starts True when clean-up is enabled and on_llm_ready always fires
    # exactly once, so it can never be left stuck on True.
    info: dict[str, Any] = {
        "model": settings["whisper_model"],
        "mic": settings["mic_device"] or "default",
        "llm_available": False,
        "llm_loading": bool(settings["llm_enabled"]),
    }

    def _on_llm_ready(active: bool, reason: str) -> None:
        info["llm_available"] = active
        info["llm_loading"] = False
        log(f"status: llm_available={active} ({reason})")

    session = build_session(
        config,
        whisper_model=settings["whisper_model"],
        use_llm=settings["llm_enabled"],
        llm_model=settings["llm_model"],
        warmup=True,
        on_event=on_event,
        log=log,
        # Ready to dictate as soon as Whisper is warm; Ollama's warm-up (tens of seconds on
        # a CPU the first time) and speed probe happen in the background.
        background_llm=True,
        on_llm_ready=_on_llm_ready,
    )

    if not settings["commands_enabled"]:
        selection = None
        command_transformer = None
        commands_available = False
        commands_disabled_reason = "disabled (commands_enabled=False)"
    else:
        from vaani.commands import CommandTransformer
        from vaani.desktop.selection import WindowsSelection

        selection = WindowsSelection(desktop_settings)
        cmd_llm = OllamaLLM(settings["llm_model"])
        if cmd_llm.available():
            command_transformer = CommandTransformer(cmd_llm)
            commands_available = True
            commands_disabled_reason = None
        else:
            command_transformer = None
            commands_available = False
            commands_disabled_reason = "Ollama not running"

    hotkey = _PausableHotkey(WindowsHotkeyListener(desktop_settings), is_paused)
    audio = MicrophoneSource(desktop_settings)
    injector = WindowsInjector(desktop_settings)
    foreground = WindowsForegroundApp()

    def _log_text(text: str) -> None:
        # 7B: kept separate from `log` (which Engine._log forwards to `logger.info`, and
        # so can end up in the rotating log file) -- this is the ONLY path transcript/
        # instruction text can reach `logging` from the server, and only at DEBUG, and
        # only when the owner opted in (`--debug --log-text`, see vaani.logging_setup).
        if transcripts_enabled():
            logger.debug("text: %r", text)

    app = DictationApp(
        session,
        hotkey,
        audio,
        injector,
        foreground,
        desktop_settings,
        selection=selection,
        command_transformer=command_transformer,
        commands_enabled=commands_available,
        commands_disabled_reason=commands_disabled_reason,
        log=log,
        log_text=_log_text,
        on_event=on_event,
    )

    info["commands_available"] = commands_available
    info["commands_disabled_reason"] = commands_disabled_reason
    return app, info


# ---------------------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------------------


class Engine:
    """Runs a `DictationApp` (built by `factory`) on a background thread and exposes
    control (`start`/`stop`/`restart`/`pause`/`resume`), observability (`status`,
    `subscribe`/`unsubscribe`) and `devices()` to a different thread/process (5C's API
    server) -- never touching `DictationApp`/`DictationSession` from any thread but the one
    `DictationApp.run()` itself owns, exactly as `DictationSession` requires.

    Every public method takes `self._lock` for its state reads/writes, so `status()` (and
    `start`/`stop`/`pause`/`resume`) are safe to call from any thread, including a thread
    that is not the engine's own background one -- see the FINAL REPORT for what is NOT yet
    covered by this (the factory() call itself, and `DictationApp.run()`'s own internals,
    are intentionally outside this lock; see `stop()`'s own comment on the start/stop race).
    """

    def __init__(
        self,
        settings_store: SettingsStore,
        history_store: HistoryStore,
        *,
        factory: Callable[..., tuple[DictationApp, dict[str, Any]]] = real_factory,
    ) -> None:
        self._settings_store = settings_store
        self._history_store = history_store
        self._factory = factory

        self._lock = threading.Lock()
        self._engine_phase = _ENGINE_STOPPED
        self._app_state = "stopped"
        self._last_error: str | None = None
        self._info: dict[str, Any] = {}
        self._app: DictationApp | None = None
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._restart_pending = False
        self._paused_event = threading.Event()

        self._subs_lock = threading.Lock()
        self._subscribers: dict[int, _SubscriberQueue] = {}
        self._next_sub_id = 1

    # -- lifecycle ------------------------------------------------------------------------

    def start(self) -> None:
        """Idempotent: a no-op if already running or starting. Returns immediately --
        building the real session (loading Whisper, warming it up) and running the app
        happen on the background thread, not here; poll `status()` for progress.

        The whole check-then-create-then-start sequence runs under one lock acquisition
        (including `thread.start()` itself -- cheap and non-blocking, just schedules the OS
        thread) so two concurrent callers can never both pass the "not already running"
        check: the previous version released the lock between creating the Thread object
        and calling `.start()` on it, during which another `start()` call would see
        `self._thread is not None` but `.is_alive()` still `False` (not yet started) and
        spawn a second thread too, each building its own DictationApp instance fighting
        over the same hotkey/microphone (found by independent review, reproduced with
        concurrent real OS threads)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                if self._stopping and self._app is None:
                    # A stop() arrived while that thread was still inside factory()
                    # (loading Whisper can take a while). It will notice `_stopping` and
                    # exit as soon as factory() returns; queue this start for then instead
                    # of silently doing nothing (restart() = stop() + start() lands here).
                    self._restart_pending = True
                    self._last_error = None
                    self._engine_phase = _ENGINE_RUNNING
                    self._app_state = "starting"
                return
            self._restart_pending = False
            self._last_error = None
            self._engine_phase = _ENGINE_RUNNING
            self._app_state = "starting"
            self._stopping = False
            thread = threading.Thread(target=self._start_and_run, daemon=True, name="vaani-engine")
            self._thread = thread
            thread.start()

    def _start_and_run(self) -> None:
        try:
            settings = self._settings_store.effective()
            app, info = self._factory(
                settings,
                on_event=self._on_app_event,
                log=self._log,
                is_paused=self._paused_event.is_set,
            )
        except Exception as exc:
            logger.exception("Engine factory failed")
            message = friendly_message(exc)
            with self._lock:
                self._last_error = message if message is not None else f"could not start: {exc}"
                self._engine_phase = _ENGINE_ERROR
                self._app_state = "stopped"
            return

        with self._lock:
            aborted = self._stopping
            if not aborted:
                self._app = app
                self._info = info
        if aborted:
            # stop() arrived while factory() was running: never start dictation now (the
            # old code did, while status already said "stopped"/"error").
            try:
                app.stop()
            except Exception:
                logger.exception("DictationApp.stop() after an aborted start-up failed")
            self._finish_aborted_start()
            return

        try:
            app.run()  # blocks until stop() (or an internal give-up) -- see DictationApp.run()
        except Exception as exc:  # pragma: no cover - DictationApp.run() already catches its
            # own KeyboardInterrupt and always reaches its own stop() in a finally; this is
            # only a last-resort guard so a truly unexpected exception cannot leave Engine's
            # own bookkeeping out of sync with reality.
            logger.exception("DictationApp.run() raised")
            message = friendly_message(exc)
            with self._lock:
                self._last_error = message if message is not None else f"engine crashed: {exc}"
                self._engine_phase = _ENGINE_ERROR
        else:
            with self._lock:
                if self._stopping:
                    self._engine_phase = _ENGINE_STOPPED
                else:
                    # run() returned on its own (e.g. the 3-consecutive-audio-errors give-up
                    # in vaani/desktop/app.py) -- Engine never called stop(), so this was not
                    # a deliberate shutdown.
                    self._engine_phase = _ENGINE_ERROR
                    if self._last_error is None:
                        self._last_error = "dictation app stopped unexpectedly"
                self._app_state = "stopped"

    def _finish_aborted_start(self) -> None:
        """Runs on the engine thread after a start-up that stop() cancelled mid-factory().
        Clears the bookkeeping and, if a start()/restart() was queued meanwhile, starts a
        fresh thread (after dropping `self._thread`, which is this thread, so start()'s
        is-alive check doesn't refuse)."""
        with self._lock:
            restart = self._restart_pending
            self._restart_pending = False
            if self._thread is threading.current_thread():
                self._thread = None
            self._app = None
            if not restart:
                self._engine_phase = _ENGINE_STOPPED
                self._app_state = "stopped"
        if restart:
            self.start()

    def stop(self) -> None:
        """Idempotent. If the engine thread is still inside `factory()` (loading models),
        does not wait for it: that thread sees `_stopping` as soon as factory() returns,
        never starts dictation, and exits by itself (see `_start_and_run`). Otherwise calls
        `DictationApp.stop()` and joins the background thread.

        `_stopping` is set and `_app` read under ONE lock acquisition, and `_start_and_run`
        checks `_stopping` and publishes `_app` under one too, so exactly one side handles
        the app: either the engine thread sees the stop and aborts, or stop() sees the app.
        """
        with self._lock:
            self._stopping = True
            self._restart_pending = False
            thread = self._thread
            app = self._app

        if app is None and thread is not None and thread.is_alive():
            with self._lock:
                self._engine_phase = _ENGINE_STOPPED
                self._app_state = "stopped"
            return

        if app is not None:
            try:
                app.stop()
            except Exception:
                logger.exception("DictationApp.stop() failed")
        if thread is not None:
            thread.join(timeout=_STOP_JOIN_TIMEOUT_S)

        with self._lock:
            if thread is not None and thread.is_alive():
                # The background thread did not actually finish within the bounded wait
                # (join() can only wait, never force a thread to stop) -- found by
                # independent review: the old code unconditionally reset bookkeeping to
                # "stopped" here regardless of whether the thread really had, so a
                # subsequent start() saw self._thread is None and happily spawned a second
                # DictationApp while the first was still alive, both fighting over the
                # same hotkey/microphone. Leaving self._thread set to the still-alive
                # thread (not cleared) is what matters: start()'s own
                # `self._thread.is_alive()` check then correctly refuses to spawn another
                # one. Surface this as an error state rather than silently claiming
                # "stopped" when it provably is not.
                self._engine_phase = _ENGINE_ERROR
                self._last_error = (
                    f"the dictation thread did not stop within {_STOP_JOIN_TIMEOUT_S:.0f}s "
                    "and may still be running; restarting the whole app may be needed"
                )
                self._app_state = "stopped"
            else:
                self._engine_phase = _ENGINE_STOPPED
                self._app_state = "stopped"
                self._app = None
                self._thread = None

    def restart(self) -> None:
        self.stop()
        self.start()

    def pause(self) -> None:
        """Sets the flag `_PausableHotkey` checks; safe to call whether or not the engine
        is running (it only has an observable effect once it is)."""
        self._paused_event.set()

    def resume(self) -> None:
        self._paused_event.clear()

    # -- status ---------------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Safe to call from any thread (including one that is not the engine's own
        background thread -- see the class docstring)."""
        settings = self._settings_store.effective()
        with self._lock:
            state = self._compute_state_locked()
            llm_available = bool(self._info.get("llm_available", False))
            llm_loading = bool(self._info.get("llm_loading", False))
            commands_available = bool(self._info.get("commands_available", False))
            last_error = self._last_error
        return {
            "state": state,
            "model": settings.get("whisper_model"),
            "llm_available": llm_available,
            "llm_loading": llm_loading,
            "commands_available": commands_available,
            "last_error": last_error,
            "mic": settings.get("mic_device") or "default",
        }

    def _compute_state_locked(self) -> str:
        """Assumes `self._lock` is held."""
        if self._engine_phase == _ENGINE_STOPPED:
            return "stopped"
        if self._engine_phase == _ENGINE_ERROR:
            return "error"
        if self._paused_event.is_set():
            return "paused"
        return self._app_state or "starting"

    # -- devices --------------------------------------------------------------------------

    def devices(self) -> list[dict]:
        return _list_input_devices()

    # -- event bus --------------------------------------------------------------------------

    def subscribe(self, maxsize: int = _DEFAULT_SUBSCRIBER_MAXSIZE) -> Subscription:
        queue_ = _SubscriberQueue(maxsize)
        with self._subs_lock:
            sub_id = self._next_sub_id
            self._next_sub_id += 1
            self._subscribers[sub_id] = queue_
        return Subscription(id=sub_id, queue=queue_)

    def unsubscribe(self, subscription: Subscription | int) -> None:
        sub_id = subscription.id if isinstance(subscription, Subscription) else subscription
        with self._subs_lock:
            queue_ = self._subscribers.pop(sub_id, None)
        if queue_ is not None:
            queue_.close()

    def _on_app_event(self, event: object) -> None:
        """The one callback passed to both `DictationApp(on_event=...)` and
        `build_session(on_event=...)` (see the module docstring) -- may run on either the
        controller thread or `StreamingTranscriber`'s own worker thread (partial events)."""
        with self._lock:
            if isinstance(event, StateEvent):
                self._app_state = event.state
            elif isinstance(event, ErrorEvent):
                self._last_error = f"{event.code}: {event.message}"
            # MicLevelEvent/CommandResultEvent/PartialEvent/SpeakingEvent/FinalEvent: no
            # status() field tracks these directly; they only go out on the event bus below.

        if isinstance(event, FinalEvent):
            self._record_history(event.result)

        payload = event.to_dict() if hasattr(event, "to_dict") else {"type": "unknown"}
        self._fan_out(payload)

    def _record_history(self, result) -> None:
        """Every completed utterance's `FinalEvent` (dictation or a voice-edit command's
        verbatim instruction capture alike -- see docs/DECISIONS.md, "P5B: history scope")
        is stored. `app` is always `None` for now: `FinalEvent` carries no foreground-app
        info today (a risk/open question for 5C, noted in the FINAL REPORT)."""
        try:
            self._history_store.add(
                raw_text=result.raw_text,
                final_text=result.final_text,
                app=None,
                language=result.language,
                path=result.path.value if hasattr(result.path, "value") else result.path,
                timings=result.timings_ms,
            )
        except Exception:
            logger.exception("HistoryStore.add() failed for a FinalEvent; dropping it")

    def _fan_out(self, payload: dict) -> None:
        with self._subs_lock:
            queues = list(self._subscribers.values())
        for queue_ in queues:
            queue_.put(payload)

    def _log(self, message: str, *args: object) -> None:
        logger.info(message, *args)


__all__ = [
    "CommandResultEvent",
    "Engine",
    "MicLevelEvent",
    "StateEvent",
    "Subscription",
    "real_factory",
]
