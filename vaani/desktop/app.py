"""Phase 2F/3D: `python -m vaani dictate` -- the dictation app, joining the Windows desktop
layer (2B hotkey, 2C injection, 2D active-app, 2E microphone) with Phase 1's
`DictationSession`, plus (3D) the "command" chord's voice edit flow: copy the current
selection (3C `WindowsSelection`), capture a spoken instruction into the same session with
the LLM-free "verbatim" profile, classify it (3B `interpret()`), run it through the LLM
(3B `CommandTransformer`), and paste the result back over the selection.

`DictationApp` depends only on the interfaces in `vaani.desktop.interfaces` (plus a
structurally-typed `selection`/`command_transformer` pair for 3D -- see the module docstrings
of `vaani.desktop.selection`/`vaani.commands.transform`), never on a concrete Windows class,
so it is fully unit-tested on Linux with fakes (`tests/desktop_fakes.py`, `tests/fakes.py`,
and local fakes in `tests/test_desktop_app.py` for selection/command-transformer). `main()`
is the only place that wires up the real Win32/hardware/Ollama implementations.
"""
from __future__ import annotations

import argparse
import dataclasses
import logging
import queue
import sys
import threading
import time
from enum import Enum
from typing import Callable

from vaani.commands import Command, CommandTransformer, interpret
from vaani.desktop.interfaces import (
    AppInfo,
    AudioError,
    AudioSource,
    ForegroundAppProvider,
    HotkeyEvent,
    HotkeyListener,
    InjectError,
    InjectMethod,
    TextInjector,
)
from vaani.desktop.settings import DesktopSettings
from vaani.desktop.single_instance import AnotherInstanceError, InstanceLock
import numpy as np

from vaani.dictation.pipeline import DictationSession
from vaani.dictation.types import FRAME_SAMPLES, SAMPLE_RATE, ErrorEvent
from vaani.friendly_errors import friendly_inject_failure, friendly_message

logger = logging.getLogger(__name__)

# 5B: minimum gap between two consecutive MicLevelEvents, so a subscriber watching the
# event stream is never flooded (at most 10/s while dictating/capturing a command).
_MIC_LEVEL_MIN_INTERVAL_S = 0.1

# How many consecutive utterances may fail on an audio error before the app gives up and
# stops itself -- a disconnected/misbehaving device should not spin forever.
_MAX_AUDIO_ERROR_STREAK = 3

# Frame-read timeout while dictating: short enough that a RELEASE/CANCEL event already
# queued is noticed promptly, long enough not to busy-loop against a real blocking read.
_FRAME_READ_TIMEOUT_S = 0.05
# How long to wait for the next hotkey event while idle (just keeps the loop from
# spinning; any value small enough to notice stop() promptly is fine).
_IDLE_POLL_TIMEOUT_S = 0.2
# Upper bound on frames fed per loop pass, so queued hotkey events are still noticed while a
# backlog is being caught up (64 frames = about 2 s of audio).
_MAX_FRAMES_PER_PUMP = 64
# Peak frame RMS (int16 units) below which an utterance with no text is reported as "no sound
# from the microphone". Normal speech peaks in the thousands; a muted mic stays near 0.
_QUIET_PEAK_LEVEL = 100.0


class _State(str, Enum):
    IDLE = "idle"
    DICTATING = "dictating"
    COMMAND_CAPTURING = "command_capturing"  # 3D: command chord held, recording the instruction


@dataclasses.dataclass
class _CommandContext:
    """State carried from a command chord's PRESS (selection captured) to its RELEASE
    (instruction transcribed, interpreted, applied)."""

    selected_text: str
    selection_ms: float


# -- 5B event bus: an optional on_event hook, mirroring vaani.dictation.pipeline's own
# SpeakingEvent/PartialEvent/FinalEvent/ErrorEvent pattern (frozen dataclass, a `type`
# string field, a `to_dict()`), but for the three app-level things DictationSession itself
# has no way to know about: which high-level state the controller is in (idle/dictating/
# processing/stopped -- a no-op default when no subscriber cares), the live microphone
# level while capturing, and the outcome of a voice-edit command's LLM transform. Defined
# here, not in vaani/dictation/types.py, since they describe DictationApp's own state, not
# the dictation pipeline's. ----------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class StateEvent:
    """High-level controller state. `state` is one of "idle", "dictating" (recording --
    used for both the dictate chord and the command chord's instruction capture, since
    Engine's status() has no separate "command_capturing" state), "processing" (hotkey
    released, STT/clean-up/LLM running), "stopped" (run() has returned)."""

    state: str
    type: str = dataclasses.field(default="state", init=False)

    def to_dict(self) -> dict:
        return {"type": self.type, "state": self.state}


@dataclasses.dataclass(frozen=True)
class MicLevelEvent:
    """Peak frame RMS (int16 units) while dictating/capturing, throttled -- see
    `_MIC_LEVEL_MIN_INTERVAL_S`."""

    level: float
    type: str = dataclasses.field(default="mic_level", init=False)

    def to_dict(self) -> dict:
        return {"type": self.type, "level": self.level}


@dataclasses.dataclass(frozen=True)
class CommandResultEvent:
    """The outcome of one voice-edit command's `CommandTransformer.apply()` call (3D),
    separate from the instruction's own FinalEvent (the verbatim-profile transcript,
    emitted by DictationSession.end() like any other utterance)."""

    kind: str
    ok: bool
    reason: str | None
    type: str = dataclasses.field(default="command_result", init=False)

    def to_dict(self) -> dict:
        return {"type": self.type, "kind": self.kind, "ok": self.ok, "reason": self.reason}


class _NullBeeper:
    """No sound: the default off Windows, or when settings.beeps is False."""

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def cancel(self) -> None: ...
    def error(self) -> None: ...
    def working(self) -> None: ...


class _WinsoundBeeper:
    """winsound (stdlib, Windows-only) feedback tones, played on a background thread so a
    beep never delays audio capture or frame feeding."""

    def _play(self, frequency: int, duration_ms: int) -> None:
        def _beep() -> None:
            import winsound  # Windows-only stdlib module; never imported elsewhere

            try:
                winsound.Beep(frequency, duration_ms)
            except Exception:  # pragma: no cover - best-effort feedback only
                logger.debug("winsound.Beep failed", exc_info=True)

        threading.Thread(target=_beep, daemon=True).start()

    def start(self) -> None:
        self._play(880, 80)

    def stop(self) -> None:
        self._play(660, 80)

    def cancel(self) -> None:
        self._play(440, 120)

    def error(self) -> None:
        self._play(220, 220)

    def working(self) -> None:
        # 3D: the command instruction was captured and understood, Ollama is now being
        # asked to apply it -- a distinct tone from start/stop so the owner knows the hotkey
        # release registered and the (possibly multi-second) LLM call is in flight, not that
        # the app has gone quiet. A single mid-range tone, different from all four existing
        # ones (880/660/440/220 Hz), chosen so it's easy to tell apart by ear.
        self._play(550, 100)


def _default_beeper(settings: DesktopSettings):
    if settings.beeps and sys.platform == "win32":
        return _WinsoundBeeper()
    return _NullBeeper()


class DictationApp:
    """Owns the hotkey listener, the audio source, the injector, the foreground-app
    provider and one `DictationSession`, and drives the press -> dictate -> release ->
    inject cycle.

    Threading: the hotkey listener's own thread only ever puts `HotkeyEvent`s on a queue
    (`_on_hotkey_event`, called back from that thread, must stay fast and non-blocking).
    `run()` is the controller: it owns the only thread that ever touches `session` or
    reads from `audio`, as `DictationSession` requires.
    """

    def __init__(
        self,
        session: DictationSession,
        hotkey: HotkeyListener,
        audio: AudioSource,
        injector: TextInjector,
        foreground: ForegroundAppProvider,
        settings: DesktopSettings,
        *,
        selection=None,
        command_transformer: CommandTransformer | None = None,
        commands_enabled: bool = True,
        commands_disabled_reason: str | None = None,
        beeper=None,
        log: Callable[..., None] = print,
        log_text: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.perf_counter,
        on_event: Callable[[object], None] | None = None,
        instance_lock=None,
    ) -> None:
        self._session = session
        # One dictation engine per Windows session: two running at once would both type every
        # dictation (see vaani/desktop/single_instance.py). Injectable for tests.
        self._instance_lock = instance_lock if instance_lock is not None else InstanceLock()
        self._hotkey = hotkey
        self._audio = audio
        self._injector = injector
        self._foreground = foreground
        self._settings = settings
        self._selection = selection
        self._command_transformer = command_transformer
        self._beeper = beeper if beeper is not None else _default_beeper(settings)
        self._log = log
        # 7B: `log` (above) must never carry transcript/instruction text -- it may be
        # wired to `logging`'s INFO level (see vaani.server.engine.Engine._log), which can
        # end up in the persisted rotating log file. Actual spoken text only ever goes
        # through this separate, optional callback (None by default -- a caller that wants
        # it, like main()'s CLI printout below, must opt in explicitly); see
        # `_log_summary()`/`_on_command_release()`.
        self._log_text = log_text
        self._clock = clock
        # 5B: optional event-bus hook (Engine wraps this app on a background thread and
        # fans these out to subscribers); None (the default) means nothing changes from
        # before 5B -- every `_safe_emit` call below is then a no-op.
        self._on_event = on_event
        self._last_mic_emit_t = 0.0

        # 3D: commands additionally need both a selection-capturer and a transformer wired
        # up (neither is reachable on Linux/without Ollama) -- `commands_enabled=True` (the
        # default) alone is not enough to actually run the command flow.
        self._commands_enabled = bool(commands_enabled) and selection is not None and command_transformer is not None
        self._commands_disabled_reason = (
            None if self._commands_enabled else (commands_disabled_reason or "not configured")
        )

        self._events: queue.Queue[tuple[HotkeyEvent, str]] = queue.Queue()
        self._state = _State.IDLE
        self._current_app: AppInfo | None = None
        self._command_ctx: _CommandContext | None = None
        self._audio_error_streak = 0
        self._frames_fed = 0
        self._peak_level = 0.0
        self._should_stop = False
        self._stopped = False
        self._stop_lock = threading.Lock()

    # -- lifecycle ----------------------------------------------------------------------

    def run(self) -> None:
        """Blocks until `stop()` is called (or Ctrl+C), processing hotkey events and, while
        dictating, audio frames, on this one thread.

        7B: `audio.open()`/`hotkey.start()` moved inside the same try/finally as the main
        loop (they used to run before it) so that a failure in either one -- no
        microphone, the hotkey hook refused -- still reaches `self.stop()` in `finally`
        and releases whatever *did* get opened, instead of leaking it; the exception
        itself still propagates to the caller (`main()` translates it to a friendly
        message) exactly as before.
        """
        try:
            if not self._instance_lock.acquire():
                raise AnotherInstanceError(
                    "another copy of Vaani is already running dictation on this PC"
                )
            self._audio.open()
            self._hotkey.start(self._on_hotkey_event)
            self._safe_emit(StateEvent("idle"))
            while not self._should_stop:
                self._loop_once()
        except KeyboardInterrupt:
            self._log("interrupted")
        finally:
            self.stop()

    def stop(self) -> None:
        """Idempotent: closes the hotkey listener, the audio source and the session."""
        with self._stop_lock:
            if self._stopped:
                return
            self._stopped = True
        self._should_stop = True
        try:
            self._hotkey.stop()
        except Exception:
            logger.exception("hotkey.stop() failed")
        try:
            self._audio.close()
        except Exception:
            logger.exception("audio.close() failed")
        try:
            self._session.close()
        except Exception:
            logger.exception("session.close() failed")
        try:
            self._instance_lock.release()
        except Exception:
            logger.exception("instance_lock.release() failed")
        self._safe_emit(StateEvent("stopped"))

    # -- 5B event bus ---------------------------------------------------------------------

    def _safe_emit(self, event: object) -> None:
        """Never let a subscriber's bug take down the controller loop -- same contract as
        `DictationSession._safe_emit`. A no-op when no `on_event` was given (the pre-5B
        default, so behavior is unchanged when nobody passes this argument)."""
        if self._on_event is None:
            return
        try:
            self._on_event(event)
        except Exception:
            # 7B: type name only, never `%r`/`event` -- see the matching comment in
            # vaani.dictation.pipeline.DictationSession._safe_emit.
            logger.exception("on_event callback raised for a %s event; dropping it", type(event).__name__)

    def _emit_error(self, code: str, message: str) -> None:
        self._safe_emit(ErrorEvent(code=code, message=message))

    # -- hotkey callback (runs on the hotkey listener's own thread) ---------------------

    def _on_hotkey_event(self, event: HotkeyEvent, chord: str = "dictate") -> None:
        self._events.put((event, chord))

    # -- controller loop (runs on the thread that called run()) -------------------------

    def _loop_once(self) -> None:
        if self._state in (_State.DICTATING, _State.COMMAND_CAPTURING):
            # Never block on the event queue while recording (dictation or a command
            # instruction): the microphone delivers a frame every 32 ms, and blocking here
            # (as an earlier version did, 50 ms per frame) made the controller fall behind so
            # almost all audio reached the transcriber only after release, which defeated
            # streaming. Events are still checked between frame bursts (at most every
            # _FRAME_READ_TIMEOUT_S), which is fine for hotkey release latency.
            try:
                item = self._events.get_nowait()
            except queue.Empty:
                item = None
            if item is not None:
                self._handle_event(*item)
                return
            self._pump_frames()
            return
        try:
            item = self._events.get(timeout=_IDLE_POLL_TIMEOUT_S)
        except queue.Empty:
            return
        self._handle_event(*item)

    def _handle_event(self, event: HotkeyEvent, chord: str) -> None:
        if chord == "command":
            self._handle_command_event(event)
            return
        if chord != "dictate":  # pragma: no cover - defensive; only two chords exist today
            self._log(f"ignoring unknown hotkey chord {chord!r} ({event.value})")
            return
        self._handle_dictate_event(event)

    def _handle_dictate_event(self, event: HotkeyEvent) -> None:
        if event is HotkeyEvent.PRESS:
            self._on_press()
        elif event is HotkeyEvent.RELEASE:
            self._on_release()
        elif event is HotkeyEvent.CANCEL:
            self._on_cancel()
        else:  # pragma: no cover - defensive
            self._log(f"ignoring unknown hotkey event: {event!r}")

    def _handle_command_event(self, event: HotkeyEvent) -> None:
        if event is HotkeyEvent.PRESS:
            self._on_command_press()
        elif event is HotkeyEvent.RELEASE:
            self._on_command_release()
        elif event is HotkeyEvent.CANCEL:
            self._on_command_cancel()
        else:  # pragma: no cover - defensive
            self._log(f"ignoring unknown hotkey event: {event!r}")

    def _pump_frames(self) -> None:
        """Wait briefly for the next frame, then feed everything already queued (bounded, so
        hotkey events are still checked regularly)."""
        timeout = _FRAME_READ_TIMEOUT_S
        for _ in range(_MAX_FRAMES_PER_PUMP):
            try:
                frame = self._audio.read(timeout)
            except AudioError as exc:
                self._log(f"audio error: {exc}")
                self._emit_error("audio_error", str(exc))
                self._abort_utterance_on_audio_error()
                return
            if frame is None:
                return
            self._feed(frame)
            timeout = 0.0

    def _feed(self, frame) -> None:
        self._frames_fed += 1
        level = float(np.sqrt(np.mean(np.square(frame.astype(np.float32))))) if len(frame) else 0.0
        if level > self._peak_level:
            self._peak_level = level
        now = self._clock()
        if now - self._last_mic_emit_t >= _MIC_LEVEL_MIN_INTERVAL_S:
            self._last_mic_emit_t = now
            self._safe_emit(MicLevelEvent(level))
        self._session.feed(frame)

    # -- event handlers -------------------------------------------------------------------

    def _on_press(self) -> None:
        if self._state is not _State.IDLE:
            self._log("press ignored: a dictation is already in progress")
            return
        app = self._foreground.current()
        try:
            self._session.begin(app=app.exe)
        except Exception as exc:
            self._log(f"could not start dictation: {exc}")
            self._emit_error("begin_failed", str(exc))
            return
        try:
            self._audio.start_capture()
        except AudioError as exc:
            self._log(f"audio error on start: {exc}")
            self._session.cancel()
            self._beeper.error()
            self._emit_error("audio_start_failed", str(exc))
            self._note_utterance_outcome(audio_error=True)
            return
        self._current_app = app
        self._frames_fed = 0
        self._peak_level = 0.0
        self._last_mic_emit_t = 0.0
        self._state = _State.DICTATING
        self._beeper.start()
        self._safe_emit(StateEvent("dictating"))
        self._log(f"dictating... ({app.exe or 'unknown app'})")

    def _on_release(self) -> None:
        if self._state is not _State.DICTATING:
            return  # stray release (e.g. toggle-mode quirk); nothing to do
        release_t0 = self._clock()
        self._safe_emit(StateEvent("processing"))
        audio_error = self._drain_captured_frames()
        try:
            self._audio.stop_capture()
        except AudioError as exc:
            self._log(f"audio error stopping capture: {exc}")
            audio_error = True
        self._beeper.stop()

        try:
            result = self._session.end()
        except Exception as exc:  # pragma: no cover - DictationSession.end() absorbs its own
            self._log(f"unexpected error ending dictation: {exc}")
            self._emit_error("pipeline_error", str(exc))
            self._beeper.error()
            self._state = _State.IDLE
            self._current_app = None
            self._safe_emit(StateEvent("idle"))
            self._note_utterance_outcome(audio_error=audio_error)
            return

        app = self._current_app
        inject_ms = 0.0
        inject_result = None
        if result.final_text:
            t_inject = self._clock()
            try:
                inject_result = self._injector.inject(result.final_text, app=app)
            except InjectError as exc:
                self._log(f"inject error: {exc}")
                self._emit_error("inject_failed", str(exc))
                self._beeper.error()
            except Exception as exc:  # pragma: no cover - defensive
                self._log(f"unexpected inject error: {exc}")
                self._emit_error("inject_failed", str(exc))
                self._beeper.error()
            else:
                inject_ms = (self._clock() - t_inject) * 1000.0
                if inject_result.method is InjectMethod.CLIPBOARD_ONLY:
                    self._beeper.error()
                    self._log("Admin window: text copied, press Ctrl+V")
                elif inject_result.method is InjectMethod.FAILED:
                    self._beeper.error()
                    self._emit_error("inject_failed", str(inject_result.error))
                    friendly = friendly_inject_failure(inject_result.error)
                    if friendly is not None:
                        self._log(friendly)
                    else:
                        self._log(f"injection failed: {inject_result.error}")

        total_ms = (self._clock() - release_t0) * 1000.0
        self._log_summary(result, inject_ms, total_ms, inject_result)

        self._state = _State.IDLE
        self._current_app = None
        self._safe_emit(StateEvent("idle"))
        self._note_utterance_outcome(audio_error=audio_error)

    def _on_cancel(self) -> None:
        if self._state is not _State.DICTATING:
            return
        audio_error = False
        try:
            self._audio.stop_capture()
        except AudioError as exc:
            self._log(f"audio error on cancel: {exc}")
            self._emit_error("audio_error", str(exc))
            audio_error = True
        try:
            self._session.cancel()
        except Exception as exc:  # pragma: no cover - defensive
            self._log(f"unexpected error cancelling dictation: {exc}")
        self._beeper.cancel()
        self._log("cancelled")
        self._state = _State.IDLE
        self._current_app = None
        self._safe_emit(StateEvent("idle"))
        self._note_utterance_outcome(audio_error=audio_error)

    # -- command ("voice edit") event handlers (3D) ----------------------------------------

    def _on_command_press(self) -> None:
        if self._state is not _State.IDLE:
            self._log("press ignored: a dictation is already in progress")
            return
        if not self._commands_enabled:
            self._log(f"command hotkey ignored: commands disabled ({self._commands_disabled_reason})")
            return

        t0 = self._clock()
        try:
            selected_text = self._selection.copy_selection()
        except Exception as exc:  # pragma: no cover - defensive; real impl never raises
            self._log(f"selection capture failed: {exc}")
            self._emit_error("selection_failed", str(exc))
            self._beeper.error()
            return
        selection_ms = (self._clock() - t0) * 1000.0

        if selected_text is None:
            self._log("select text first")
            self._beeper.error()
            return

        app = self._foreground.current()
        # Explicit "verbatim" always wins over app-based profile resolution (see
        # DictationSession.begin()/profile_for_app) and, per vaani/dictation/profiles.py,
        # has use_llm=False -- the instruction capture never calls the LLM, confirmed (not
        # assumed) against vaani/dictation/postprocess.py's PostProcessor.process(): a
        # profile with use_llm=False short-circuits to CleanupPath.VERBATIM before the LLM
        # is ever considered.
        try:
            self._session.begin(profile="verbatim")
        except Exception as exc:
            self._log(f"could not start command dictation: {exc}")
            self._emit_error("begin_failed", str(exc))
            self._beeper.error()
            return
        try:
            self._audio.start_capture()
        except AudioError as exc:
            self._log(f"audio error on start: {exc}")
            self._session.cancel()
            self._beeper.error()
            self._emit_error("audio_start_failed", str(exc))
            self._note_utterance_outcome(audio_error=True)
            return

        self._current_app = app
        self._frames_fed = 0
        self._peak_level = 0.0
        self._last_mic_emit_t = 0.0
        self._command_ctx = _CommandContext(selected_text=selected_text, selection_ms=selection_ms)
        self._state = _State.COMMAND_CAPTURING
        self._beeper.start()
        # 5B: COMMAND_CAPTURING is still "recording audio" from Engine's point of view --
        # mapped to the same "dictating" state as the dictate chord (status() has no
        # separate command-capturing state; see the StateEvent docstring above).
        self._safe_emit(StateEvent("dictating"))
        self._log(f"command: selection captured ({len(selected_text)} chars); say the instruction...")

    def _on_command_release(self) -> None:
        if self._state is not _State.COMMAND_CAPTURING:
            return  # stray release; nothing to do
        ctx = self._command_ctx
        self._command_ctx = None
        assert ctx is not None  # set on every PRESS that reaches COMMAND_CAPTURING

        release_t0 = self._clock()
        self._safe_emit(StateEvent("processing"))
        audio_error = self._drain_captured_frames()
        try:
            self._audio.stop_capture()
        except AudioError as exc:
            self._log(f"audio error stopping capture: {exc}")
            audio_error = True
        self._beeper.stop()

        try:
            result = self._session.end()
        except Exception as exc:  # pragma: no cover - DictationSession.end() absorbs its own
            self._log(f"unexpected error ending command instruction: {exc}")
            self._emit_error("pipeline_error", str(exc))
            self._beeper.error()
            self._state = _State.IDLE
            self._current_app = None
            self._safe_emit(StateEvent("idle"))
            self._note_utterance_outcome(audio_error=audio_error)
            return

        stt_ms = result.timings_ms.get("stt_wait_ms", 0.0)
        instruction_text = (result.final_text or result.raw_text).strip()
        if not instruction_text:
            self._log("command: no instruction heard; selection left untouched")
            self._beeper.error()
            self._state = _State.IDLE
            self._current_app = None
            self._safe_emit(StateEvent("idle"))
            self._note_utterance_outcome(audio_error=audio_error)
            return

        command: Command = interpret(instruction_text)
        self._beeper.working()
        # 7B: as in _log_summary(), the instruction text itself never goes through
        # self._log (see its assignment in __init__) -- only through self._log_text.
        self._log(f"command heard ({command.kind.value})")
        if self._log_text is not None:
            self._log_text(instruction_text)

        app = self._current_app
        t_transform = self._clock()
        try:
            transform_result = self._command_transformer.apply(command, ctx.selected_text)
        except Exception as exc:  # pragma: no cover (defensive) - apply() is documented to
            # return TransformResult(ok=False, ...) for every expected failure (bad JSON,
            # chatter, length/entity/script guardrails, LLM errors); this only catches a truly
            # unexpected one (e.g. a malformed response slipping past json.loads in a way the
            # guardrails didn't anticipate) so it can never take down the whole app the way an
            # uncaught exception reaching run()'s top-level loop would.
            transform_ms = (self._clock() - t_transform) * 1000.0
            self._log(f"unexpected command error: {exc}")
            self._emit_error("command_failed", str(exc))
            self._beeper.error()
            self._state = _State.IDLE
            self._current_app = None
            self._safe_emit(StateEvent("idle"))
            self._note_utterance_outcome(audio_error=audio_error)
            return
        transform_ms = (self._clock() - t_transform) * 1000.0
        self._safe_emit(
            CommandResultEvent(
                kind=command.kind.value,
                ok=transform_result.ok,
                reason=None if transform_result.ok else transform_result.reason,
            )
        )

        paste_ms = 0.0
        if transform_result.ok:
            t_paste = self._clock()
            try:
                inject_result = self._injector.inject(transform_result.text, app=app)
            except InjectError as exc:
                self._log(f"paste error: {exc}")
                self._emit_error("inject_failed", str(exc))
                self._beeper.error()
            except Exception as exc:  # pragma: no cover - defensive
                self._log(f"unexpected paste error: {exc}")
                self._emit_error("inject_failed", str(exc))
                self._beeper.error()
            else:
                paste_ms = (self._clock() - t_paste) * 1000.0
                if inject_result.method is InjectMethod.CLIPBOARD_ONLY:
                    self._beeper.error()
                    self._log("Admin window: result copied, press Ctrl+V")
                elif inject_result.method is InjectMethod.FAILED:
                    self._beeper.error()
                    self._emit_error("inject_failed", str(inject_result.error))
                    friendly = friendly_inject_failure(inject_result.error)
                    if friendly is not None:
                        self._log(friendly)
                    else:
                        self._log(f"paste failed: {inject_result.error}")
        else:
            # ok=False: never paste a failed/partial result -- the selection is left exactly
            # as it was (transform_result.text echoes the original selected_text, but we
            # don't even call inject() with it, so there is no risk of a stray no-op paste
            # racing with whatever the user does next).
            self._beeper.error()
            self._log(f"command failed ({transform_result.reason}); selection left untouched")

        total_ms = (self._clock() - release_t0) * 1000.0
        result_chars = len(transform_result.text) if transform_result.ok else 0
        self._log(
            f"command summary: kind={command.kind.value} ok={transform_result.ok} "
            f"selection={ctx.selection_ms:.1f}ms stt={stt_ms:.1f}ms transform={transform_ms:.1f}ms "
            f"paste={paste_ms:.1f}ms result={result_chars} chars total={total_ms:.1f}ms"
        )

        self._state = _State.IDLE
        self._current_app = None
        self._safe_emit(StateEvent("idle"))
        self._note_utterance_outcome(audio_error=audio_error)

    def _on_command_cancel(self) -> None:
        if self._state is not _State.COMMAND_CAPTURING:
            return
        self._command_ctx = None
        audio_error = False
        try:
            self._audio.stop_capture()
        except AudioError as exc:
            self._log(f"audio error on cancel: {exc}")
            self._emit_error("audio_error", str(exc))
            audio_error = True
        try:
            self._session.cancel()
        except Exception as exc:  # pragma: no cover - defensive
            self._log(f"unexpected error cancelling command instruction: {exc}")
        self._beeper.cancel()
        self._log("command cancelled; selection left untouched")
        self._state = _State.IDLE
        self._current_app = None
        self._safe_emit(StateEvent("idle"))
        self._note_utterance_outcome(audio_error=audio_error)

    # -- helpers --------------------------------------------------------------------------

    def _drain_captured_frames(self) -> bool:
        """Feed every frame already captured before stopping the stream. Returns True if an
        AudioError interrupted the drain."""
        while True:
            try:
                frame = self._audio.read(0.0)
            except AudioError as exc:
                self._log(f"audio error while draining: {exc}")
                return True
            if frame is None:
                return False
            self._feed(frame)

    def _abort_utterance_on_audio_error(self) -> None:
        try:
            self._audio.stop_capture()
        except AudioError:
            pass
        try:
            self._session.cancel()
        except Exception:  # pragma: no cover - defensive
            logger.exception("session.cancel() failed while aborting on audio error")
        self._beeper.error()
        self._state = _State.IDLE
        self._current_app = None
        self._safe_emit(StateEvent("idle"))
        self._note_utterance_outcome(audio_error=True)

    def _note_utterance_outcome(self, *, audio_error: bool) -> None:
        if audio_error:
            self._audio_error_streak += 1
            if self._audio_error_streak >= _MAX_AUDIO_ERROR_STREAK:
                self._log(
                    f"{self._audio_error_streak} microphone errors in a row; stopping vaani dictate"
                )
                self._emit_error(
                    "mic_disconnected",
                    f"{self._audio_error_streak} microphone errors in a row; stopping",
                )
                self._should_stop = True
        else:
            self._audio_error_streak = 0

    def _log_summary(self, result, inject_ms: float, total_ms: float, inject_result) -> None:
        path = result.path.value if hasattr(result.path, "value") else result.path
        text = result.final_text
        if text:
            # 7B: never put the actual transcript in `self._log` (see its assignment in
            # __init__) -- only a char count, which is safe at any log level. The real
            # text, if anyone asked for it, goes through `self._log_text` alone.
            self._log(f'dictated ({path}, {result.language or "?"}): {len(text)} chars')
            if self._log_text is not None:
                preview = text if len(text) <= 60 else text[:57] + "..."
                self._log_text(preview)
        else:
            self._log(f"dictated ({path}): (no text)")

        timings = result.timings_ms
        stt_wait = timings.get("stt_wait_ms", 0.0)
        cleanup = timings.get("cleanup_done", 0.0)
        self._log(
            f"  timings: stt_wait={stt_wait:.1f}ms cleanup={cleanup:.1f}ms "
            f"inject={inject_ms:.1f}ms total={total_ms:.1f}ms"
        )
        if result.fallback_reason:
            self._log(f"  fallback: {result.fallback_reason}")
        audio_s = self._frames_fed * FRAME_SAMPLES / SAMPLE_RATE
        self._log(
            f"  audio: {audio_s:.1f}s, {result.segments} segment(s), peak level {self._peak_level:.0f}"
        )
        if not text and self._frames_fed and self._peak_level < _QUIET_PEAK_LEVEL:
            self._log(
                "  no sound from the microphone: is it muted, or is the wrong device selected? "
                "(see --mic and python tests/live_audio.py)"
            )
        if inject_result is not None:
            self._log(f"  inject: {inject_result.method.value} ({inject_result.chars} chars)")


# ---------------------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m vaani dictate",
        description="Hold a global hotkey, speak, and get clean text typed into the active app.",
    )
    parser.add_argument("--hotkey", default=None, help="chord to hold/press, e.g. ctrl+win (default: ctrl+win)")
    parser.add_argument("--mode", choices=("hold", "toggle"), default=None, help="hold-to-talk or press-to-toggle")
    parser.add_argument("--mic", default=None, help="microphone device name or index")
    parser.add_argument("--lang", choices=("en", "hi", "gu", "roman"), default=None, help="force a language instead of auto-detect")
    parser.add_argument("--no-llm", action="store_true", help="disable the LLM clean-up pass (rule-based only)")
    parser.add_argument("--model", default="small", help="Whisper model size (default: small)")
    parser.add_argument("--llm-model", default=None, help="Ollama model name for clean-up")
    parser.add_argument("--llm-timeout", type=float, default=None, help="LLM clean-up timeout in seconds")
    parser.add_argument("--no-beeps", action="store_true", help="disable audio feedback tones")
    parser.add_argument(
        "--command-hotkey",
        default=None,
        help="chord to hold for voice edit commands, e.g. right_alt (default: right_alt)",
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
    parser.add_argument(
        "--no-commands",
        action="store_true",
        help="disable the voice edit command hotkey entirely (dictation keeps working)",
    )
    return parser


def _settings_from_args(args: argparse.Namespace) -> DesktopSettings:
    settings = DesktopSettings.from_env()
    overrides: dict = {}
    if args.hotkey is not None:
        overrides["hotkey"] = args.hotkey
    if args.mode is not None:
        overrides["hotkey_mode"] = args.mode
    if args.mic is not None:
        overrides["mic_device"] = args.mic
    if args.no_beeps:
        overrides["beeps"] = False
    if args.command_hotkey is not None:
        overrides["command_hotkey"] = args.command_hotkey
    return dataclasses.replace(settings, **overrides) if overrides else settings


def _dictation_config_from_args(args: argparse.Namespace):
    from vaani.dictation.config import DictationConfig

    config = DictationConfig.from_env()
    overrides: dict = {}
    if args.lang is not None:
        overrides["language"] = args.lang
    if args.no_llm:
        overrides["llm_enabled"] = False
    if args.llm_model is not None:
        overrides["llm_model"] = args.llm_model
    if args.llm_timeout is not None:
        overrides["llm_timeout_s"] = args.llm_timeout
    return dataclasses.replace(config, **overrides) if overrides else config


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if sys.platform != "win32":
        print(
            "vaani dictate is Windows-only: it needs the global keyboard hook, SendInput, "
            "foreground-window and microphone APIs that are only available on Windows."
        )
        return 2

    # 7B: rotating file logging, set up only now -- after argument parsing, so --help and
    # a bad flag (handled by argparse itself, above) never write a log file -- see
    # vaani.logging_setup's module docstring. Deferred import for the same "no heavy
    # work before argparse" reason the imports just below are already deferred (logging
    # itself is stdlib/light, but log_dir().mkdir() is still real I/O worth skipping for
    # a run that is about to exit anyway).
    from vaani.logging_setup import setup_logging

    setup_logging(debug=args.debug, log_text=args.log_text)

    from vaani.desktop.audio import MicrophoneSource
    from vaani.desktop.hotkey import WindowsHotkeyListener
    from vaani.desktop.inject import WindowsInjector
    from vaani.desktop.window import WindowsForegroundApp
    from vaani.dictation.pipeline import build_session

    settings = _settings_from_args(args)
    config = _dictation_config_from_args(args)

    try:
        session = build_session(
            config,
            whisper_model=args.model,
            use_llm=not args.no_llm,
            llm_model=args.llm_model,
            warmup=True,
        )
    except Exception as exc:
        logger.exception("build_session() failed")
        print(friendly_message(exc) or f"Could not start dictation: {exc}")
        return 1

    try:
        hotkey = WindowsHotkeyListener(settings)
    except Exception as exc:  # e.g. HotkeyError: the configured chords overlap
        logger.exception("WindowsHotkeyListener construction failed")
        print(friendly_message(exc) or f"Could not set up the hotkey: {exc}")
        return 1
    audio = MicrophoneSource(settings)
    injector = WindowsInjector(settings)
    foreground = WindowsForegroundApp()

    selection, command_transformer, commands_enabled, commands_disabled_reason = _build_commands(
        args, settings, config
    )

    # 7B: `log_text` prints the real preview to this terminal exactly as before (console
    # output the owner is looking at right now, not a persisted log file -- see
    # DictationApp.__init__'s own comment on why `log` itself must stay text-free).
    app = DictationApp(
        session,
        hotkey,
        audio,
        injector,
        foreground,
        settings,
        selection=selection,
        command_transformer=command_transformer,
        commands_enabled=commands_enabled,
        commands_disabled_reason=commands_disabled_reason,
        log_text=lambda text: print(f'  text: "{text}"'),
    )

    print(f"Hotkey: {settings.hotkey} ({settings.hotkey_mode})")
    print(f"Mic: {settings.mic_device or 'default'}")
    print(f"Whisper model: {args.model}")
    print(f"LLM clean-up: {'disabled (--no-llm)' if args.no_llm else 'enabled (see above for availability)'}")
    if commands_enabled:
        print(f"Commands ({settings.command_hotkey}): enabled -- select text, hold, and speak an edit instruction")
    else:
        print(f"Commands ({settings.command_hotkey}): disabled ({commands_disabled_reason})")
    verb = "hold" if settings.hotkey_mode == "hold" else "press"
    print(f"Ready: {verb} {settings.hotkey} and speak")

    try:
        app.run()
    except Exception as exc:
        logger.exception("DictationApp.run() failed")
        print(friendly_message(exc) or f"Vaani stopped unexpectedly: {exc}")
        return 1
    return 0


def _build_commands(args: argparse.Namespace, settings: DesktopSettings, config) -> tuple:
    """Wire up 3D's voice-edit-command dependencies, or report why they're disabled.

    Returns (selection, command_transformer, commands_enabled, commands_disabled_reason).
    `--no-commands` skips even the Ollama reachability check (nothing to wire up); otherwise
    commands need Ollama specifically (unlike dictation's LLM clean-up, which degrades to
    rule-based output when it is unavailable) -- same reachability check `build_session()`
    already does for dictation's own LLM (`OllamaLLM(...).available()`), run again here
    because build_session() does not expose the LLM object it built internally."""
    if args.no_commands:
        return None, None, False, "disabled (--no-commands)"

    from vaani.commands import CommandTransformer
    from vaani.desktop.selection import WindowsSelection
    from vaani.dictation.ollama_client import OllamaLLM

    selection = WindowsSelection(settings)
    llm = OllamaLLM(args.llm_model or config.llm_model)
    if not llm.available():
        return selection, None, False, "Ollama not running"
    return selection, CommandTransformer(llm), True, None


if __name__ == "__main__":
    sys.exit(main())
