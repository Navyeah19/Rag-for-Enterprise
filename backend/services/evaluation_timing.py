"""Per-request stage timing collection used by benchmark and live evaluation."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from functools import wraps
from threading import Lock
from time import perf_counter
from typing import Any, Callable, Iterator


class StageTimings:
    def __init__(self) -> None:
        self.values: dict[str, float] = {}
        self._lock = Lock()

    def add(self, name: str, seconds: float) -> None:
        with self._lock:
            self.values[name] = self.values.get(name, 0.0) + max(0.0, seconds)

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            return {name: round(seconds * 1000.0, 3) for name, seconds in self.values.items()}


_CURRENT: ContextVar[StageTimings | None] = ContextVar("evaluation_stage_timings", default=None)


@contextmanager
def collect_stage_timings(timings: StageTimings | None = None) -> Iterator[StageTimings]:
    tracker = timings or StageTimings()
    token = _CURRENT.set(tracker)
    try:
        yield tracker
    finally:
        _CURRENT.reset(token)


@contextmanager
def timing_span(name: str) -> Iterator[None]:
    tracker = _CURRENT.get()
    if tracker is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        tracker.add(name, perf_counter() - started)


def timed_stage(name: str):
    """Decorate a synchronous pipeline stage with its current request timer."""
    def decorate(function: Callable[..., Any]):
        @wraps(function)
        def wrapped(*args: Any, **kwargs: Any):
            with timing_span(name):
                return function(*args, **kwargs)
        return wrapped
    return decorate


def current_timings() -> dict[str, float]:
    tracker = _CURRENT.get()
    return tracker.snapshot() if tracker else {}


def copy_timing_context():
    """Copy the active timing context before dispatching to a worker thread."""
    return copy_context()


def capture_stage_timings(function: Callable[..., Any]) -> Callable[..., Any]:
    """Ensure a production RAG entry point always returns its measured spans.

    Existing outer collectors (for example benchmark workers) remain the owner
    of their timing context. Normal chat calls get a collector here so the same
    timing spans are not silently lost when no router explicitly opened one.
    """
    @wraps(function)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if _CURRENT.get() is not None:
            return function(*args, **kwargs)
        with collect_stage_timings() as tracker:
            result = function(*args, **kwargs)
        if isinstance(result, dict):
            timings = {**tracker.snapshot(), **(result.get("timings") or {})}
            return {**result, "timings": timings}
        return result

    return wrapped
