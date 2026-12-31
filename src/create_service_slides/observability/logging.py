"""Structured JSON logging compatible with Google Cloud Logging and OpenTelemetry.

All application modules use ``get_structured_logger`` rather than raw ``print``
statements. Every emitted log entry is a single JSON object containing
``timestamp``, ``severity``, ``service``, ``trace_id``, ``span_id``,
``event_type``, and PII-redacted ``metadata``.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from .pii_redactor import PIIRedactor, get_pii_redactor


def _current_trace_context() -> tuple[str | None, str | None]:
    """Read active OpenTelemetry trace_id and span_id if available."""
    try:
        from opentelemetry import trace  # type: ignore[import-untyped]

        span = trace.get_current_span()
        ctx = span.get_span_context() if span else None
        if ctx and ctx.is_valid:
            return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"
    except Exception:  # noqa: BLE001
        pass
    return None, None


class StructuredJsonFormatter(logging.Formatter):
    """Formats Python log records as Cloud Logging-compatible JSON with PII redaction."""

    def __init__(
        self,
        *,
        service_name: str = "create-service-slides",
        redactor: PIIRedactor | None = None,
    ) -> None:
        super().__init__()
        self._service_name = service_name
        self._redactor = redactor or get_pii_redactor()

    def format(self, record: logging.LogRecord) -> str:
        trace_id, span_id = _current_trace_context()
        raw_message = record.getMessage()
        clean_message = self._redactor.redact_text(raw_message).redacted_text

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "severity": record.levelname,
            "service": self._service_name,
            "logger": record.name,
            "message": clean_message,
            "event_type": getattr(record, "event_type", "application_log"),
            "trace_id": getattr(record, "trace_id", None) or trace_id,
            "span_id": getattr(record, "span_id", None) or span_id,
        }

        agent_name = getattr(record, "agent_name", None)
        if agent_name:
            payload["agent_name"] = agent_name

        session_id = getattr(record, "session_id", None)
        if session_id:
            payload["session_id"] = session_id

        metadata = getattr(record, "metadata", None)
        if metadata is not None:
            payload["metadata"] = self._redactor.redact_value(metadata)

        if record.exc_info:
            payload["exception"] = self._redactor.redact_text(
                self.formatException(record.exc_info)
            ).redacted_text

        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(
    *,
    level: str = "INFO",
    service_name: str = "create-service-slides",
    redactor: PIIRedactor | None = None,
) -> logging.Logger:
    """Configure root structured JSON logging handler idempotently."""
    pkg_logger = logging.getLogger("create_service_slides")
    pkg_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    pkg_logger.propagate = False

    formatter = StructuredJsonFormatter(
        service_name=service_name,
        redactor=redactor,
    )
    if not pkg_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(formatter)
        pkg_logger.addHandler(handler)
    else:
        for handler in pkg_logger.handlers:
            handler.setFormatter(formatter)

    return pkg_logger


def get_structured_logger(name: str) -> logging.Logger:
    """Return a namespaced logger inheriting the structured JSON formatter."""
    if not name.startswith("create_service_slides"):
        name = f"create_service_slides.{name}"
    return logging.getLogger(name)
