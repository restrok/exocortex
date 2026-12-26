"""Structured logging and request correlation context for Exocortex."""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace

request_id_var: ContextVar[str] = ContextVar("exocortex_request_id", default="")


def get_request_id() -> str:
    """Return the active request correlation ID or an empty string."""
    return request_id_var.get()


def set_request_id(value: str) -> Token[str]:
    """Bind a request correlation ID for the current execution context."""
    return request_id_var.set(value)


def reset_request_id(token: Token[str]) -> None:
    """Restore the previous request correlation ID."""
    request_id_var.reset(token)


class JsonLogFormatter(logging.Formatter):
    """Emit compact single-line JSON logs with request and trace correlation."""

    def format(self, record: logging.LogRecord) -> str:
        """Serialize one log record as a JSON string."""
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        req_id = get_request_id()
        if req_id:
            payload["request_id"] = req_id

        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            payload["trace_id"] = format(span_context.trace_id, "032x")
            payload["span_id"] = format(span_context.span_id, "016x")

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(fmt: str = "text", level: str = "INFO") -> None:
    """Configure root logging in either text or structured JSON format."""
    resolved_level = getattr(logging, level.upper(), logging.INFO)
    handler = logging.StreamHandler()
    if fmt.strip().lower() == "json":
        handler.setFormatter(JsonLogFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(resolved_level)
