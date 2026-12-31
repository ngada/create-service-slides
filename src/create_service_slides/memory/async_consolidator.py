"""Asynchronous background memory consolidation preventing UI blocking.

Expensive post-turn memory extraction, PII scrubbing, hymn-rotation updates,
and SQLite/Memory Bank persistence run on detached background ``asyncio.Task``s
so the Web Chatbot UI and ADK runner return immediately to the user.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from create_service_slides.observability.logging import get_structured_logger
from create_service_slides.observability.tracing import start_span

from .store import PersistentChurchMemoryStore

logger = get_structured_logger("memory.async_consolidator")


@dataclass(frozen=True)
class MemoryConsolidationJob:
    """Payload describing a background memory consolidation task."""

    session_id: str
    service_date: str
    sermon_title: str
    has_communion: bool
    hymns: list[str] = field(default_factory=list)
    scriptures: list[str] = field(default_factory=list)
    raw_notes: str = ""
    preferences: dict[str, Any] = field(default_factory=dict)


class AsyncMemoryConsolidator:
    """Dispatches memory consolidation jobs onto background asyncio tasks."""

    def __init__(self, store: PersistentChurchMemoryStore) -> None:
        self._store = store
        self._pending_tasks: set[asyncio.Task[int]] = set()
        self.completed_jobs: int = 0
        self.failed_jobs: int = 0

    def enqueue(self, job: MemoryConsolidationJob) -> asyncio.Task[int]:
        """Schedule memory consolidation asynchronously without blocking caller."""
        task = asyncio.create_task(
            self._run_job(job),
            name=f"memory-consolidate-{job.session_id}",
        )
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)
        logger.info(
            "Scheduled background memory consolidation task",
            extra={
                "event_type": "memory_consolidation_scheduled",
                "session_id": job.session_id,
                "metadata": {
                    "service_date": job.service_date,
                    "hymn_count": len(job.hymns),
                    "scripture_count": len(job.scriptures),
                },
            },
        )
        return task

    async def _run_job(self, job: MemoryConsolidationJob) -> int:
        with start_span(
            "memory.async_consolidate",
            attributes={
                "session.id": job.session_id,
                "service.date": job.service_date,
                "service.has_communion": job.has_communion,
            },
        ):
            try:
                # Offload blocking SQLite/DLP I/O to a worker thread so the event loop stays responsive
                record_id = await asyncio.to_thread(self._persist_sync, job)
                self.completed_jobs += 1
                logger.info(
                    "Background memory consolidation completed",
                    extra={
                        "event_type": "memory_consolidation_completed",
                        "session_id": job.session_id,
                        "metadata": {
                            "record_id": record_id,
                            "service_date": job.service_date,
                        },
                    },
                )
                return record_id
            except Exception as exc:  # noqa: BLE001
                self.failed_jobs += 1
                logger.error(
                    "Background memory consolidation failed",
                    extra={
                        "event_type": "memory_consolidation_failed",
                        "session_id": job.session_id,
                        "metadata": {"error_type": type(exc).__name__},
                    },
                )
                raise

    def _persist_sync(self, job: MemoryConsolidationJob) -> int:
        for key, value in job.preferences.items():
            self._store.set_preference(key, value)
        return self._store.record_service_summary(
            service_date=job.service_date,
            sermon_title=job.sermon_title or "Untitled Sermon",
            has_communion=job.has_communion,
            hymns=job.hymns,
            scriptures=job.scriptures,
            summary_text=job.raw_notes,
        )

    async def drain(self, *, timeout_seconds: float = 10.0) -> None:
        """Await all in-flight background tasks cleanly (used in tests & shutdown)."""
        if not self._pending_tasks:
            return
        await asyncio.wait_for(
            asyncio.gather(*list(self._pending_tasks), return_exceptions=True),
            timeout=timeout_seconds,
        )
