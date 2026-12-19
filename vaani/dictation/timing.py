"""Per-stage latency tracing. This is where the resume/benchmark latency numbers come from,
so the clock is injectable and every stage boundary is explicit rather than inferred."""
from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Callable, Iterator

SPEECH_END = "speech_end"
STT_DONE = "stt_done"
CLEANUP_DONE = "cleanup_done"
INJECT_DONE = "inject_done"


class Tracer:
    """Records a wall-clock mark per named stage, in the order they occur, from a single start."""

    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self._clock = clock
        self._t0: float | None = None
        self._marks: dict[str, float] = {}
        self._order: list[str] = []

    def start(self) -> None:
        self._t0 = self._clock()
        self._marks.clear()
        self._order.clear()

    def mark(self, stage: str) -> None:
        if self._t0 is None:
            raise ValueError("Tracer.mark() called before start()")
        if stage in self._marks:
            raise ValueError(f"stage {stage!r} already marked")
        self._marks[stage] = self._clock()
        self._order.append(stage)

    def elapsed_ms(self, stage: str) -> float:
        """Milliseconds from start() to when `stage` was marked."""
        if self._t0 is None:
            raise ValueError("Tracer.elapsed_ms() called before start()")
        if stage not in self._marks:
            raise ValueError(f"stage {stage!r} was never marked")
        return (self._marks[stage] - self._t0) * 1000.0

    def report(self) -> dict[str, float]:
        """Each stage's ms since the previous marked stage (start for the first), plus total_ms."""
        if self._t0 is None:
            raise ValueError("Tracer.report() called before start()")
        result: dict[str, float] = {}
        previous = self._t0
        for stage in self._order:
            result[stage] = round((self._marks[stage] - previous) * 1000.0, 1)
            previous = self._marks[stage]
        if self._order:
            result["total_ms"] = round((self._marks[self._order[-1]] - self._t0) * 1000.0, 1)
        else:
            result["total_ms"] = 0.0
        return result

    @contextmanager
    def span(self, stage: str) -> Iterator[None]:
        """Marks `stage` on exit (even if the body raises)."""
        try:
            yield
        finally:
            self.mark(stage)
