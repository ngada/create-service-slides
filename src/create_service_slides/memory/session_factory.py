"""Persistent ADK SessionService factory (SQLite/Postgres or Vertex AI)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from create_service_slides.config.settings import AppSettings
from create_service_slides.observability.logging import get_structured_logger

logger = get_structured_logger("memory.session_factory")


def create_session_service(settings: AppSettings) -> Any:
    """Instantiate a persistent ADK session service matching runtime configuration.

    Priority:
    1. ``VertexAiSessionService`` when ``USE_VERTEX_AI_SESSIONS=true``.
    2. ``DatabaseSessionService`` backed by SQLite (local) or Cloud SQL Postgres.
    3. ``InMemorySessionService`` fallback only if optional DB drivers are absent.
    """
    if settings.use_vertex_ai_sessions and settings.gcp_project_id:
        try:
            from google.adk.sessions import VertexAiSessionService  # type: ignore[import-untyped]

            logger.info(
                "Initializing VertexAiSessionService for persistent session state",
                extra={
                    "event_type": "session_service_init",
                    "metadata": {"backend": "vertex_ai", "location": settings.gcp_location},
                },
            )
            return VertexAiSessionService(
                project=settings.gcp_project_id,
                location=settings.gcp_location,
                agent_engine_id=settings.vertex_agent_engine_id or None,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "VertexAiSessionService unavailable; falling back to DatabaseSessionService",
                extra={
                    "event_type": "session_service_fallback",
                    "metadata": {"error_type": type(exc).__name__},
                },
            )

    if settings.database_url.startswith("sqlite"):
        # Ensure local parent directory exists for file-backed SQLite sessions
        raw_path = settings.database_url.split("///", maxsplit=1)[-1]
        if raw_path and raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)

    try:
        from google.adk.sessions import DatabaseSessionService  # type: ignore[import-untyped]

        logger.info(
            "Initializing DatabaseSessionService for persistent session state",
            extra={
                "event_type": "session_service_init",
                "metadata": {"backend": "database"},
            },
        )
        return DatabaseSessionService(db_url=settings.database_url)
    except Exception as exc:  # noqa: BLE001
        from google.adk.sessions import InMemorySessionService  # type: ignore[import-untyped]

        logger.warning(
            "DatabaseSessionService unavailable; using InMemorySessionService",
            extra={
                "event_type": "session_service_fallback",
                "metadata": {"error_type": type(exc).__name__},
            },
        )
        return InMemorySessionService()
