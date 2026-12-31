"""FastAPI Web Chatbot server for Church Service Slide Builder."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from create_service_slides.config.settings import AppSettings, get_settings
from create_service_slides.observability import get_structured_logger, start_span

from .orchestrator import ChatbotSessionOrchestrator

logger = get_structured_logger("web.app")
_STATIC_DIR = Path(__file__).resolve().parent / "static"


class ChatMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=4000)


class ConfirmDeckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool


def create_web_app(settings: AppSettings | None = None) -> FastAPI:
    """Build and configure the FastAPI conversational chatbot application."""
    cfg = settings or get_settings()
    cfg.upload_temp_dir.mkdir(parents=True, exist_ok=True)
    orchestrator = ChatbotSessionOrchestrator(cfg)

    api = FastAPI(
        title="Church Service Slide Builder — Conversational Assistant",
        version="0.1.0",
        description=(
            "Conversational chatbot UI backed by ADK-Python agents to generate "
            "weekly church worship Google Slides decks in My Drive."
        ),
    )
    api.state.orchestrator = orchestrator

    if _STATIC_DIR.is_dir():
        api.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @api.get("/")
    async def index() -> FileResponse:
        return FileResponse(str(_STATIC_DIR / "index.html"))

    @api.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": cfg.otel_service_name,
            "models": cfg.model_router.summary(),
            "dry_run": cfg.google_slides_dry_run,
        }

    @api.post("/api/sessions")
    async def start_session() -> dict[str, Any]:
        with start_span("http.post_sessions"):
            state, greeting = orchestrator.create_session()
            return {
                "session_id": state.session_id,
                "greeting": greeting,
                "checklist": state.checklist_status(),
            }

    @api.post("/api/sessions/{session_id}/upload")
    async def upload_order_of_service(
        session_id: str,
        file: Annotated[UploadFile, File(...)],
    ) -> dict[str, Any]:
        with start_span("http.upload_docx", attributes={"session.id": session_id}):
            filename = Path(file.filename or "order_of_service.docx").name
            if not filename.lower().endswith(".docx"):
                raise HTTPException(
                    status_code=400,
                    detail="Only Microsoft Word (.docx) files are accepted.",
                )
            session_dir = cfg.upload_temp_dir / session_id
            session_dir.mkdir(parents=True, exist_ok=True)
            dest = session_dir / filename
            with dest.open("wb") as out:
                shutil.copyfileobj(file.file, out)

            try:
                return orchestrator.attach_uploaded_docx(
                    session_id, saved_path=dest, original_filename=filename
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/use-sample/{sample_name}")
    async def use_synthetic_sample(session_id: str, sample_name: str) -> dict[str, Any]:
        """Attach a bundled 100% synthetic `.docx` sample for quick demos."""
        safe_name = Path(sample_name).name
        sample_path = cfg.project_root / "data" / "sample_oos" / safe_name
        if not sample_path.is_file():
            raise HTTPException(status_code=404, detail=f"Sample '{safe_name}' not found.")
        try:
            return orchestrator.attach_uploaded_docx(
                session_id, saved_path=sample_path, original_filename=safe_name
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/message")
    async def post_message(
        session_id: str, body: ChatMessageRequest
    ) -> dict[str, Any]:
        try:
            return await orchestrator.handle_message(session_id, body.message)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/sessions/{session_id}/confirm")
    async def confirm_deck(
        session_id: str, body: ConfirmDeckRequest
    ) -> dict[str, Any]:
        try:
            return await orchestrator.confirm_creation(
                session_id, approved=body.approved
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return api


app = create_web_app()


def run_server() -> None:
    """CLI entrypoint launching the conversational Web Chatbot UI via Uvicorn."""
    import uvicorn  # type: ignore[import-untyped]

    cfg = get_settings()
    logger.info(
        "Starting Church Service Slide Builder Web Chatbot UI",
        extra={
            "event_type": "web_server_start",
            "metadata": {"host": cfg.web_host, "port": cfg.web_port},
        },
    )
    uvicorn.run(
        "create_service_slides.web.app:app",
        host=cfg.web_host,
        port=cfg.web_port,
        reload=False,
    )
