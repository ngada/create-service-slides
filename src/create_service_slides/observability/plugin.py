"""ADK Observability & Tracing Plugin capturing Intent vs. Outcome and spans.

Implements Google ADK's ``BasePlugin`` lifecycle hooks so every agent turn and
tool invocation automatically emits:
1. Structured JSON ``tool_intent`` logs BEFORE tool execution (redacted args).
2. Structured JSON ``tool_outcome`` logs AFTER tool execution (status, latency,
   and redacted outcome summary).
3. Linked OpenTelemetry spans across agents and tools.
"""

from __future__ import annotations

import time
from typing import Any

from .logging import get_structured_logger
from .pii_redactor import PIIRedactor, get_pii_redactor
from .tracing import get_tracer

try:
    from google.adk.plugins.base_plugin import BasePlugin  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - allows offline stdlib inspection
    class BasePlugin:  # type: ignore[no-redef]
        def __init__(self, name: str) -> None:
            self.name = name


logger = get_structured_logger("observability.plugin")


class ObservabilityTracingPlugin(BasePlugin):
    """Records Intent-before-Action, Outcome-after-Action, and OTel spans."""

    def __init__(
        self,
        *,
        name: str = "observability_tracing_plugin",
        redactor: PIIRedactor | None = None,
    ) -> None:
        super().__init__(name=name)
        self._redactor = redactor or get_pii_redactor()
        self._tracer = get_tracer("create_service_slides.adk")
        self._active_tool_timers: dict[str, tuple[float, Any]] = {}
        self._active_agent_spans: dict[str, tuple[float, Any]] = {}

    @staticmethod
    def _context_ids(ctx: Any) -> tuple[str, str]:
        agent_name = getattr(ctx, "agent_name", None) or "unknown_agent"
        session = getattr(ctx, "session", None)
        session_id = getattr(session, "id", None) or getattr(ctx, "invocation_id", "unknown")
        return str(agent_name), str(session_id)

    async def before_agent_callback(
        self, *, agent: Any, callback_context: Any
    ) -> Any:
        agent_name = getattr(agent, "name", "unknown_agent")
        _, session_id = self._context_ids(callback_context)
        span = self._tracer.start_span(f"adk.agent.{agent_name}")
        span.set_attribute("agent.name", agent_name)
        span.set_attribute("session.id", session_id)
        key = f"{session_id}:{agent_name}"
        self._active_agent_spans[key] = (time.monotonic(), span)

        logger.info(
            "Agent turn started",
            extra={
                "event_type": "agent_intent",
                "agent_name": agent_name,
                "session_id": session_id,
                "metadata": {"intended_action": f"execute_agent:{agent_name}"},
            },
        )
        return None

    async def after_agent_callback(
        self, *, agent: Any, callback_context: Any
    ) -> Any:
        agent_name = getattr(agent, "name", "unknown_agent")
        _, session_id = self._context_ids(callback_context)
        key = f"{session_id}:{agent_name}"
        started = self._active_agent_spans.pop(key, None)
        latency_ms = 0.0
        if started is not None:
            t0, span = started
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            span.set_attribute("agent.latency_ms", latency_ms)
            span.end()

        logger.info(
            "Agent turn completed",
            extra={
                "event_type": "agent_outcome",
                "agent_name": agent_name,
                "session_id": session_id,
                "metadata": {"status": "completed", "latency_ms": latency_ms},
            },
        )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name, session_id = self._context_ids(tool_context)
        redacted_args = self._redactor.redact_value(tool_args)

        span = self._tracer.start_span(f"adk.tool.{tool_name}")
        span.set_attribute("tool.name", tool_name)
        span.set_attribute("agent.name", agent_name)
        span.set_attribute("session.id", session_id)
        key = f"{session_id}:{agent_name}:{tool_name}"
        self._active_tool_timers[key] = (time.monotonic(), span)

        logger.info(
            f"Tool intent recorded for {tool_name}",
            extra={
                "event_type": "tool_intent",
                "agent_name": agent_name,
                "session_id": session_id,
                "metadata": {
                    "tool_name": tool_name,
                    "intended_action": f"invoke:{tool_name}",
                    "arguments": redacted_args,
                },
            },
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],  # noqa: ARG002
        tool_context: Any,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name, session_id = self._context_ids(tool_context)
        key = f"{session_id}:{agent_name}:{tool_name}"
        started = self._active_tool_timers.pop(key, None)

        latency_ms = 0.0
        outcome_status = (
            result.get("status", "success") if isinstance(result, dict) else "success"
        )
        if started is not None:
            t0, span = started
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            span.set_attribute("tool.latency_ms", latency_ms)
            span.set_attribute("tool.status", str(outcome_status))
            span.end()

        redacted_result = self._redactor.redact_value(result)
        summary_keys = (
            list(redacted_result.keys()) if isinstance(redacted_result, dict) else []
        )
        logger.info(
            f"Tool outcome recorded for {tool_name}",
            extra={
                "event_type": "tool_outcome",
                "agent_name": agent_name,
                "session_id": session_id,
                "metadata": {
                    "tool_name": tool_name,
                    "outcome_status": outcome_status,
                    "latency_ms": latency_ms,
                    "result_keys": summary_keys,
                    "error_code": (
                        redacted_result.get("error_code")
                        if isinstance(redacted_result, dict)
                        else None
                    ),
                },
            },
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],  # noqa: ARG002
        tool_context: Any,
        error: Exception,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name, session_id = self._context_ids(tool_context)
        key = f"{session_id}:{agent_name}:{tool_name}"
        started = self._active_tool_timers.pop(key, None)

        latency_ms = 0.0
        if started is not None:
            t0, span = started
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            span.record_exception(error)
            span.set_attribute("tool.status", "exception")
            span.end()

        logger.error(
            f"Tool execution error in {tool_name}",
            extra={
                "event_type": "tool_outcome",
                "agent_name": agent_name,
                "session_id": session_id,
                "metadata": {
                    "tool_name": tool_name,
                    "outcome_status": "exception",
                    "latency_ms": latency_ms,
                    "error_type": type(error).__name__,
                },
            },
        )
        return {
            "status": "error",
            "error_code": "UNEXPECTED_TOOL_EXCEPTION",
            "message": f"Tool '{tool_name}' encountered an unexpected {type(error).__name__}.",
            "recovery_instructions": (
                "Inspect the arguments passed to this tool, verify all required inputs "
                "match the JSON schema, and retry or ask the user to verify their input."
            ),
            "suggested_alternatives": [],
            "retryable": True,
        }
