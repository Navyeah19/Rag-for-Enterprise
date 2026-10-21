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
        self.counts: dict[str, int] = {}
        self._lock = Lock()

    def add(self, name: str, seconds: float) -> None:
        with self._lock:
            self.values[name] = self.values.get(name, 0.0) + max(0.0, seconds)

    def add_count(self, name: str, delta: int = 1) -> None:
        with self._lock:
            self.counts[name] = self.counts.get(name, 0) + delta

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            result: dict[str, float] = {name: round(seconds * 1000.0, 3) for name, seconds in self.values.items()}
            for count_name, count_value in self.counts.items():
                result[f"counts_{count_name}"] = float(count_value)
            return result


_CURRENT: ContextVar[StageTimings | None] = ContextVar("evaluation_stage_timings", default=None)
_CURRENT_COUNTS: ContextVar[StageTimings | None] = ContextVar("evaluation_stage_counts", default=None)


@contextmanager
def collect_stage_timings(timings: StageTimings | None = None) -> Iterator[StageTimings]:
    tracker = timings or StageTimings()
    token = _CURRENT.set(tracker)
    counts_token = _CURRENT_COUNTS.set(tracker)
    try:
        yield tracker
    finally:
        _CURRENT.reset(token)
        _CURRENT_COUNTS.reset(counts_token)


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


def add_timing_count(name: str, delta: int = 1) -> None:
    tracker = _CURRENT_COUNTS.get()
    if tracker is None:
        tracker = _CURRENT.get()
    if tracker is not None:
        tracker.add_count(name, delta)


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


def current_counts() -> dict[str, int]:
    tracker = _CURRENT_COUNTS.get()
    if tracker is None:
        tracker = _CURRENT.get()
    if tracker is None:
        return {}
    with tracker._lock:
        return dict(tracker.counts)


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
