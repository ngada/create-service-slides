"""Tests for the Conversational Web Chatbot orchestrator and HITL approval flow."""

from __future__ import annotations

import asyncio
from pathlib import Path

from create_service_slides.config.settings import AppSettings
from create_service_slides.web.orchestrator import ChatbotSessionOrchestrator

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLES_DIR = PROJECT_ROOT / "data" / "sample_oos"


def test_chatbot_greeting_upload_hitl_pause_and_approve_flow(tmp_path: Path) -> None:
    settings = AppSettings(
        project_root=PROJECT_ROOT,
        worship_songs_dir=PROJECT_ROOT / "data" / "song_library",
        bible_cache_dir=PROJECT_ROOT / "data" / "bible_cache",
        google_slides_dry_run=True,
        memory_db_path=tmp_path / "memory.db",
        upload_temp_dir=tmp_path / "uploads",
    )
    orchestrator = ChatbotSessionOrchestrator(settings)

    state, greeting = orchestrator.create_session()
    assert "build the slides for your church service" in greeting.lower()
    assert "birthdays" in greeting.lower()
    assert "order of service" in greeting.lower()
    assert "bible reader" in greeting.lower()
    assert "notices" in greeting.lower()

    upload_res = orchestrator.attach_uploaded_docx(
        state.session_id,
        saved_path=SAMPLES_DIR / "sunday_with_communion.docx",
        original_filename="sunday_with_communion.docx",
    )
    assert upload_res["status"] == "uploaded"
    assert upload_res["parsed_summary"]["has_communion"] is True

    async def _run_chat() -> None:
        # Turn 1: provide service date, birthday, reader, and notice -> pauses at HITL gate!
        turn = await orchestrator.handle_message(
            state.session_id,
            "Date is 06/12/26. Birthdays: Alex Smith (6 Dec). Bible reader: Sam Patel. Notices: Coffee after service",
        )
        assert turn["status"] == "pending_confirmation"
        assert turn["confirmation"]["communion_included"] is True
        assert turn["confirmation"]["birthdays_included"] is True
        assert turn["confirmation"]["destination"].startswith("My Drive root")

        # Turn 2: approve creation via HITL confirmation card
        created = await orchestrator.confirm_creation(state.session_id, approved=True)
        assert created["status"] == "created"
        assert "docs.google.com/presentation/d/" in created["result"]["presentation_url"]
        assert created["result"]["communion_included"] is True
        assert created["result"]["birthdays_included"] is True
        await orchestrator.memory_consolidator.drain()

    asyncio.run(_run_chat())
    assert orchestrator.memory_consolidator.completed_jobs == 1
