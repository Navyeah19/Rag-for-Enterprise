"""Provider reliability primitives shared by every LLM call.

The provider quotas are shared by live chat and benchmark evaluation, so the
service needs one place that (a) bounds simultaneous calls, (b) retries only
failures that can clear, (c) honours ``Retry-After``, and (d) stops calling a
provider that keeps failing. This module owns those primitives; the policy
itself lives in :mod:`backend.services.llm_service`.
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime

from backend.config import settings
from backend.services.providers.base import ProviderError, ProviderErrorCode

logger = logging.getLogger(__name__)

_QUOTA_MARKERS = (
    "monthly usage limit",
    "usage limit",
    "usage credits",
    "quota",
    "billing",
    "upgrade for higher limits",
    "credit balance",
)

_AUTH_MARKERS = (
    "unauthorized",
    "invalid api key",
    "incorrect api key",
    "authentication",
    "permission denied",
)


def looks_like_quota_exhaustion(text: str) -> bool:
    """True when a 429 body describes a plan/quota cap, not a burst limit."""
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _QUOTA_MARKERS)


def looks_like_auth_failure(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _AUTH_MARKERS)


def parse_retry_after(response=None, body: str = "") -> float | None:
    """Return a bounded wait in seconds from ``Retry-After`` or the body text.

    Ollama Cloud sometimes reports the wait inside the JSON error and omits
    the header, so both sources are checked.
    """
    raw = None
    if response is not None:
        try:
            raw = response.headers.get("Retry-After")
        except Exception:
            raw = None
    if raw:
        try:
            seconds = float(raw)
            return max(0.0, min(seconds, 900.0))
        except (TypeError, ValueError):
            try:
                target = parsedate_to_datetime(str(raw))
                seconds = target.timestamp() - time.time()
                return max(0.0, min(seconds, 900.0))
            except Exception:
                pass

    lowered = (body or "").lower()
    import re

    for pattern in (
        r"retry[- ]after[^0-9]{0,10}(\d+(?:\.\d+)?)",
        r"try again in\s+(\d+(?:\.\d+)?)\s*(?:second|sec)",
        r"try again in\s+(\d+(?:\.\d+)?)\s*(?:minute|min)",
        r"reset(?:s)? in\s+(\d+(?:\.\d+)?)\s*(?:second|sec|minute|min)",
    ):
        match = re.search(pattern, lowered)
        if match:
            seconds = float(match.group(1))
            if "minute" in match.group(0) or "min" in match.group(0).split()[-1]:
                seconds *= 60.0
            return max(0.0, min(seconds, 900.0))
    return None


def classify_rate_limited_response(response, body: str = "") -> ProviderError:
    """Map an HTTP 429 to a typed permanent-quota or temporary-rate error."""
    detail = (body or "")[:400]
    retry_after = parse_retry_after(response, detail)
    if looks_like_quota_exhaustion(detail):
        return ProviderError(
            f"Ollama quota exhausted (HTTP 429): {detail}",
            code=ProviderErrorCode.QUOTA_EXHAUSTED,
            retryable=False,
            retry_after=retry_after,
            fallback_eligible=True,
        )
    return ProviderError(
        f"Ollama returned HTTP 429 (rate limited): {detail}",
        code=ProviderErrorCode.RATE_LIMITED,
        retryable=True,
        retry_after=retry_after,
        fallback_eligible=True,
    )


def classify_http_failure(status_code: int, body: str) -> ProviderError:
    """Map a non-2xx provider response to a typed error with retry semantics."""
    detail = (body or "")[:400]
    if status_code == 429:
        return classify_rate_limited_response(None, detail)
    if status_code == 402 or looks_like_quota_exhaustion(detail):
        return ProviderError(
            f"Ollama quota exhausted (HTTP {status_code}): {detail}",
            code=ProviderErrorCode.QUOTA_EXHAUSTED,
            retryable=False,
            fallback_eligible=True,
        )
    if status_code in (401, 403) or looks_like_auth_failure(detail):
        return ProviderError(
            f"Ollama authentication failed (HTTP {status_code}): {detail}",
            code=ProviderErrorCode.AUTHENTICATION_ERROR,
            retryable=False,
            fallback_eligible=False,
        )
    if status_code in (404, 410):
        return ProviderError(
            f"Ollama model unavailable (HTTP {status_code}): {detail}",
            code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
            retryable=False,
            fallback_eligible=True,
        )
    if status_code >= 500:
        return ProviderError(
            f"Ollama HTTP {status_code}: {detail}",
            code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
            retryable=True,
        )
    return ProviderError(
        f"Ollama HTTP {status_code}: {detail}",
        code=ProviderErrorCode.INVALID_REQUEST,
        retryable=False,
        fallback_eligible=False,
    )


@dataclass
class _Stats:
    calls: int = 0
    successes: int = 0
    failures: int = 0
    retries: int = 0
    rate_limited: int = 0
    quota_exhausted: int = 0
    fallback_used: int = 0
    fallback_success: int = 0
    circuit_rejections: int = 0
    queue_timeouts: int = 0
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def incr(self, name: str, amount: int = 1) -> None:
        with self._lock:
            setattr(self, name, getattr(self, name) + amount)

    def snapshot(self) -> dict:
        with self._lock:
            return {
                key: getattr(self, key)
                for key in (
                    "calls",
                    "successes",
                    "failures",
                    "retries",
                    "rate_limited",
                    "quota_exhausted",
                    "fallback_used",
                    "fallback_success",
                    "circuit_rejections",
                    "queue_timeouts",
                )
            }


stats = _Stats()


def reset_llm_stats() -> None:
    with stats._lock:
        for key in stats.snapshot():
            setattr(stats, key, 0)


def snapshot_llm_stats() -> dict:
    return stats.snapshot()


class ConcurrencyGate:
    """Bounded admission for provider calls; waits instead of failing fast."""

    def __init__(self, limit: int):
        self._limit = max(1, int(limit))
        self._semaphore = threading.BoundedSemaphore(self._limit)
        self._lock = threading.Lock()

    @property
    def limit(self) -> int:
        return self._limit

    @contextmanager
    def slot(self, timeout: float, *, label: str = "llm"):
        acquired = self._semaphore.acquire(timeout=max(0.0, float(timeout)))
        if not acquired:
            stats.incr("queue_timeouts")
            raise ProviderError(
                f"{label} request queue timed out after {timeout:g}s",
                code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            )
        try:
            yield
        finally:
            self._semaphore.release()


@dataclass
class _CircuitState:
    consecutive_failures: int = 0
    opened_until: float = 0.0
    probe_in_flight: bool = False


class CircuitBreaker:
    """Per-target breaker: opens after repeated failures, then probes once."""

    def __init__(self, failure_threshold: int, cooldown_seconds: float):
        self._threshold = max(1, int(failure_threshold))
        self._cooldown = max(0.001, float(cooldown_seconds))
        self._states: dict[str, _CircuitState] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            state = self._states.setdefault(key, _CircuitState())
            if state.opened_until <= 0:
                return True
            if now < state.opened_until:
                stats.incr("circuit_rejections")
                return False
            if state.probe_in_flight:
                stats.incr("circuit_rejections")
                return False
            state.probe_in_flight = True
            return True

    def record_success(self, key: str) -> None:
        with self._lock:
            state = self._states.setdefault(key, _CircuitState())
            state.consecutive_failures = 0
            state.opened_until = 0.0
            state.probe_in_flight = False

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            state = self._states.setdefault(key, _CircuitState())
            state.consecutive_failures += 1
            was_probe = state.probe_in_flight
            state.probe_in_flight = False
            if was_probe or state.consecutive_failures >= self._threshold:
                state.opened_until = now + self._cooldown
                logger.warning(
                    "llm_circuit_opened",
                    extra={
                        "target": key,
                        "failures": state.consecutive_failures,
                        "cooldown_seconds": self._cooldown,
                    },
                )

    def is_open(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            state = self._states.get(key)
            return bool(state and state.opened_until > now)

    def reset(self) -> None:
        with self._lock:
            self._states.clear()


_gate: ConcurrencyGate | None = None
_benchmark_gate: ConcurrencyGate | None = None
_breaker: CircuitBreaker | None = None
_gate_lock = threading.Lock()


def get_llm_gate() -> ConcurrencyGate:
    global _gate
    if _gate is None:
        with _gate_lock:
            if _gate is None:
                _gate = ConcurrencyGate(settings.llm_max_concurrency)
    return _gate


def get_benchmark_gate() -> ConcurrencyGate:
    global _benchmark_gate
    if _benchmark_gate is None:
        with _gate_lock:
            if _benchmark_gate is None:
                _benchmark_gate = ConcurrencyGate(settings.llm_benchmark_max_concurrency)
    return _benchmark_gate


def get_circuit_breaker() -> CircuitBreaker:
    global _breaker
    if _breaker is None:
        with _gate_lock:
            if _breaker is None:
                _breaker = CircuitBreaker(
                    settings.llm_circuit_failure_threshold,
                    settings.llm_circuit_cooldown_seconds,
                )
    return _breaker


def reset_reliability_state() -> None:
    """Rebuild gates/breaker from current settings (tests and reconfiguration)."""
    global _gate, _benchmark_gate, _breaker
    with _gate_lock:
        _gate = None
        _benchmark_gate = None
        _breaker = None
    reset_llm_stats()


def retry_delay_for(attempt: int, exc: Exception, base_delay: float) -> float:
    """Exponential backoff with jitter, overridden by a provider hint."""
    hinted = getattr(exc, "retry_after", None)
    if hinted is not None:
        return max(0.0, min(float(hinted), settings.llm_retry_max_delay_seconds * 4))
    from random import uniform

    exponential = base_delay * (2 ** max(0, attempt - 1))
    capped = min(exponential, settings.llm_retry_max_delay_seconds)
    jitter = uniform(0.0, max(0.0, settings.llm_retry_jitter_seconds))
    return max(0.0, capped + jitter)


def friendly_llm_message(code: str | None) -> str:
    if code == ProviderErrorCode.QUOTA_EXHAUSTED:
        return settings.llm_quota_exhausted_message
    if code == ProviderErrorCode.RATE_LIMITED:
        return settings.llm_rate_limit_message
    return settings.llm_error_message
