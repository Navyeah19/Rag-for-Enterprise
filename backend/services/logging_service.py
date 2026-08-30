"""Structured application logging configuration."""

import json
import logging

_SKIP_KEYS = {
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
    "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
    "created", "msecs", "relativeCreated", "thread", "threadName",
    "processName", "process", "taskName", "message",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key.startswith("_") or key in _SKIP_KEYS:
                continue
            payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    # Wire the structured handler on the loggers that emit operational events
    # (retrieval pipeline + provider/LLM/embedding timing) so one console/JSON
    # stream shows the whole request lifecycle.
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    for name in (
        "backend.services.hybrid_search",
        "backend.services.providers.ollama",
        "backend.services.llm_service",
        "backend.services.embedding_service",
    ):
        logger = logging.getLogger(name)
        if logger.handlers:
            continue
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
