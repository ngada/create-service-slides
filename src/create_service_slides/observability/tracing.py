"""OpenTelemetry distributed tracing setup for end-to-end request correlation.

Links spans from FastAPI chatbot intake through the ADK Coordinator, parallel
enrichment agents, compliance loop, and every tool call. Supports OTLP / Google
Cloud Trace export in production and in-memory span capture in unit tests.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

_TRACING_CONFIGURED = False
_IN_MEMORY_EXPORTER: Any | None = None


class _NoOpSpan:
    """Fallback span when OpenTelemetry packages are absent."""

    def set_attribute(self, key: str, value: Any) -> None:  # noqa: ARG002
        return None

    def record_exception(self, exc: BaseException) -> None:  # noqa: ARG002
        return None

    def set_status(self, status: Any) -> None:  # noqa: ARG002
        return None

    def end(self) -> None:
        return None

    def __enter__(self) -> _NoOpSpan:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class _NoOpTracer:
    def start_as_current_span(
        self, name: str, attributes: dict[str, Any] | None = None  # noqa: ARG002
    ) -> _NoOpSpan:
        return _NoOpSpan()

    def start_span(
        self, name: str, attributes: dict[str, Any] | None = None  # noqa: ARG002
    ) -> _NoOpSpan:
        return _NoOpSpan()


def configure_tracing(
    *,
    service_name: str = "create-service-slides",
    otlp_endpoint: str | None = None,
    enable_in_memory_exporter: bool = False,
) -> Any | None:
    """Initialize OpenTelemetry TracerProvider with OTLP or in-memory exporter.

    Returns the ``InMemorySpanExporter`` when ``enable_in_memory_exporter=True``
    so tests can directly assert parent-child span trees and attributes.
    """
    global _TRACING_CONFIGURED, _IN_MEMORY_EXPORTER

    try:
        from opentelemetry import trace  # type: ignore[import-untyped]
        from opentelemetry.sdk.resources import Resource  # type: ignore[import-untyped]
        from opentelemetry.sdk.trace import TracerProvider  # type: ignore[import-untyped]
        from opentelemetry.sdk.trace.export import (  # type: ignore[import-untyped]
            BatchSpanProcessor,
            SimpleSpanProcessor,
        )
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # type: ignore[import-untyped]
            InMemorySpanExporter,
        )
    except ImportError:
        return None

    if not _TRACING_CONFIGURED:
        resource = Resource.create({"service.name": service_name})
        provider = TracerProvider(resource=resource)

        if otlp_endpoint:
            try:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # type: ignore[import-untyped]
                    OTLPSpanExporter,
                )

                provider.add_span_processor(
                    BatchSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint))
                )
            except ImportError:
                pass

        if enable_in_memory_exporter:
            _IN_MEMORY_EXPORTER = InMemorySpanExporter()
            provider.add_span_processor(SimpleSpanProcessor(_IN_MEMORY_EXPORTER))

        trace.set_tracer_provider(provider)
        _TRACING_CONFIGURED = True
    elif enable_in_memory_exporter:
        existing_provider = trace.get_tracer_provider()
        if _IN_MEMORY_EXPORTER is None:
            _IN_MEMORY_EXPORTER = InMemorySpanExporter()
            if hasattr(existing_provider, "add_span_processor"):
                existing_provider.add_span_processor(
                    SimpleSpanProcessor(_IN_MEMORY_EXPORTER)
                )

    return _IN_MEMORY_EXPORTER


def get_tracer(name: str = "create_service_slides") -> Any:
    """Return an OpenTelemetry tracer (or a safe no-op tracer if unavailable)."""
    try:
        from opentelemetry import trace  # type: ignore[import-untyped]

        return trace.get_tracer(name)
    except ImportError:
        return _NoOpTracer()


@contextmanager
def start_span(
    span_name: str,
    *,
    attributes: dict[str, Any] | None = None,
    tracer_name: str = "create_service_slides",
) -> Iterator[Any]:
    """Context manager opening a traced OpenTelemetry span with safe attributes."""
    tracer = get_tracer(tracer_name)
    with tracer.start_as_current_span(span_name) as span:
        if attributes:
            for k, v in attributes.items():
                if v is not None:
                    span.set_attribute(k, str(v) if not isinstance(v, (bool, int, float)) else v)
        yield span
