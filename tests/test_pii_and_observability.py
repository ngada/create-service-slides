"""Tests for PII redaction, structured JSON logging, Intent/Outcome plugin, and OTel tracing."""

from __future__ import annotations

import asyncio
import io
import json
import logging
from types import SimpleNamespace

from create_service_slides.observability.logging import StructuredJsonFormatter
from create_service_slides.observability.pii_redactor import PIIRedactor
from create_service_slides.observability.plugin import ObservabilityTracingPlugin
from create_service_slides.observability.tracing import configure_tracing, start_span


def test_pii_redactor_scrubs_bank_details_emails_phones_and_birthdays() -> None:
    redactor = PIIRedactor()
    sensitive = (
        "Contact volunteer@example.org or +44 7700 900123. "
        "Sort Code: 12-34-56 Account Number: 12345678. "
        "Read By Alex Smith.\nBirthdays: Alex Smith (13 Dec), Jordan Lee (15 Dec)"
    )
    res = redactor.redact_text(sensitive)
    assert res.redaction_count >= 5
    assert "volunteer@example.org" not in res.redacted_text
    assert "7700 900123" not in res.redacted_text
    assert "12-34-56" not in res.redacted_text
    assert "12345678" not in res.redacted_text
    assert "Alex Smith" not in res.redacted_text
    assert "[REDACTED_EMAIL]" in res.redacted_text
    assert "[REDACTED_SORT_CODE]" in res.redacted_text
    assert "[REDACTED_ACCOUNT_NUMBER]" in res.redacted_text
    assert "[REDACTED_BIRTHDAYS]" in res.redacted_text


def test_structured_json_formatter_outputs_valid_json_with_redacted_pii() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredJsonFormatter(service_name="test-service"))
    test_logger = logging.getLogger("test_structured_json_logger")
    test_logger.handlers = [handler]
    test_logger.setLevel(logging.INFO)
    test_logger.propagate = False

    test_logger.info(
        "Email admin@example.com with sort code 11-22-33",
        extra={
            "event_type": "tool_intent",
            "agent_name": "order_of_service_intake_agent",
            "metadata": {"birthdays": [{"name": "Alex Smith", "date": "13 Dec"}]},
        },
    )

    payload = json.loads(stream.getvalue().strip())
    assert payload["service"] == "test-service"
    assert payload["severity"] == "INFO"
    assert payload["event_type"] == "tool_intent"
    assert "admin@example.com" not in payload["message"]
    assert "11-22-33" not in payload["message"]
    assert "Alex Smith" not in json.dumps(payload)


def test_observability_plugin_logs_paired_intent_and_outcome() -> None:
    stream = io.StringIO()
    plugin_logger = logging.getLogger("create_service_slides.observability.plugin")
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredJsonFormatter())
    plugin_logger.handlers = [handler]
    plugin_logger.setLevel(logging.INFO)
    plugin_logger.propagate = False

    plugin = ObservabilityTracingPlugin()
    tool = SimpleNamespace(name="fetch_biblegateway_nrsva_passage")
    ctx = SimpleNamespace(
        agent_name="scripture_fetcher_agent",
        session=SimpleNamespace(id="sess_123"),
    )

    async def _run() -> None:
        await plugin.before_tool_callback(
            tool=tool,
            tool_args={"reference": "Psalm 80:1-7", "email": "secret@example.com"},
            tool_context=ctx,
        )
        await plugin.after_tool_callback(
            tool=tool,
            tool_args={"reference": "Psalm 80:1-7"},
            tool_context=ctx,
            result={"status": "success", "verses": []},
        )

    asyncio.run(_run())
    lines = [json.loads(line) for line in stream.getvalue().strip().splitlines()]
    assert len(lines) == 2
    assert lines[0]["event_type"] == "tool_intent"
    assert lines[0]["metadata"]["tool_name"] == "fetch_biblegateway_nrsva_passage"
    assert "secret@example.com" not in json.dumps(lines[0])
    assert lines[1]["event_type"] == "tool_outcome"
    assert lines[1]["metadata"]["outcome_status"] == "success"
    assert lines[1]["metadata"]["latency_ms"] >= 0.0


def test_opentelemetry_tracing_captures_nested_spans() -> None:
    exporter = configure_tracing(
        service_name="create-service-slides-test",
        enable_in_memory_exporter=True,
    )
    if exporter is None:
        return  # OpenTelemetry optional when running pure stdlib checks
    exporter.clear()
    with start_span("root.request", attributes={"session.id": "s1"}):
        with start_span("child.tool", attributes={"tool.name": "parse_docx"}):
            pass
    spans = exporter.get_finished_spans()
    names = [s.name for s in spans]
    assert "child.tool" in names
    assert "root.request" in names
    child = next(s for s in spans if s.name == "child.tool")
    root = next(s for s in spans if s.name == "root.request")
    assert child.context.trace_id == root.context.trace_id
    assert child.parent.span_id == root.context.span_id
