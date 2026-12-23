"""Durable, privacy-safe model request and token usage counters."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from backend.config import settings

_LOCK = threading.RLock()
_PATH = Path(settings.data_dir) / "llm_usage.json"

DEFAULT_DAILY_LIMITS = {
    "groq": 1000,
    "gemini": 1500,
    "ollama": 500,
}


def default_daily_limit_for(provider: str) -> int:
    return DEFAULT_DAILY_LIMITS.get((provider or "").strip().lower(), 1000)


def _estimate_tokens(text: str | None) -> int:
    # A transparent fallback for providers that do not return token metadata.
    return max(0, (len(text or "") + 3) // 4)


def _read() -> dict:
    try:
        value = json.loads(_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {"days": {}}
    except (OSError, ValueError, TypeError):
        return {"days": {}}


def _write(value: dict) -> None:
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = _PATH.with_suffix(".json.tmp")
    temp.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
    os.replace(temp, _PATH)


def record_call(
    provider: str,
    model: str,
    prompt: str,
    completion: str = "",
    *,
    success: bool,
    usage: dict | None = None,
) -> None:
    """Record one provider attempt without storing prompts or generated text."""
    day = datetime.now(timezone.utc).date().isoformat()
    key = f"{provider}:{model}"
    source = "provider" if usage and usage.get("source") == "provider" else "estimated"
    input_tokens = int(usage.get("input_tokens", 0)) if source == "provider" else _estimate_tokens(prompt)
    output_tokens = int(usage.get("output_tokens", 0)) if source == "provider" else _estimate_tokens(completion)
    with _LOCK:
        data = _read()
        data.setdefault("tracking_started_at", datetime.now(timezone.utc).isoformat())
        days = data.setdefault("days", {})
        day_rows = days.setdefault(day, {})
        row = day_rows.setdefault(key, {
            "provider": provider,
            "model": model,
            "requests": 0,
            "successful_requests": 0,
            "failed_requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "exact_token_requests": 0,
            "estimated_token_requests": 0,
        })
        row["requests"] += 1
        row["successful_requests" if success else "failed_requests"] += 1
        row["input_tokens"] += input_tokens
        row["output_tokens"] += output_tokens
        row[f"{source}_token_requests"] += 1
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        # Retain a rolling year of daily totals so the file stays small.
        for old_day in list(days):
            try:
                age = (datetime.now(timezone.utc).date() - datetime.fromisoformat(old_day).date()).days
            except ValueError:
                age = 400
            if age > 365:
                del days[old_day]
        _write(data)


def set_model_limit(provider: str, model: str, daily_limit: int) -> dict:
    """Persist a configurable daily request budget for one provider/model."""
    clean_provider = (provider or "").strip().lower()
    clean_model = (model or "").strip()
    if not clean_provider or not clean_model:
        raise ValueError("Provider and model are required.")
    bounded = max(10, min(int(daily_limit), 100000))
    key = f"{clean_provider}:{clean_model}"
    with _LOCK:
        data = _read()
        limits = data.setdefault("daily_limits", {})
        limits[key] = bounded
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        _write(data)
    return {"provider": clean_provider, "model": clean_model, "daily_limit": bounded}


def snapshot() -> dict:
    """Return today and all-time totals grouped by provider/model."""
    today = datetime.now(timezone.utc).date().isoformat()
    with _LOCK:
        data = _read()
    today_rows = data.get("days", {}).get(today, {})
    daily_limits = dict(data.get("daily_limits") or {})
    totals: dict[str, dict] = {}
    for day_rows in data.get("days", {}).values():
        for key, row in day_rows.items():
            current = totals.setdefault(key, {
                "provider": row.get("provider"), "model": row.get("model"),
                "requests": 0, "successful_requests": 0, "failed_requests": 0,
                "input_tokens": 0, "output_tokens": 0,
                "exact_token_requests": 0, "estimated_token_requests": 0,
            })
            for name in ("requests", "successful_requests", "failed_requests", "input_tokens", "output_tokens", "exact_token_requests", "estimated_token_requests"):
                current[name] += int(row.get(name, 0))
    return {
        "today": sorted(today_rows.values(), key=lambda row: (row.get("provider", ""), row.get("model", ""))),
        "all_time": sorted(totals.values(), key=lambda row: (row.get("provider", ""), row.get("model", ""))),
        "daily_limits": daily_limits,
        "default_limits": DEFAULT_DAILY_LIMITS,
        "updated_at": data.get("updated_at"),
        "tracking_started_at": data.get("tracking_started_at"),
        "remaining_requests": None,
        "remaining_note": "The configured provider does not expose account quota through this app. Request counts shown here are tracked locally.",
    }
