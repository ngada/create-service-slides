"""Conversational session orchestrator powering the Web Chatbot UI.

Guides the user through multi-turn slot filling (Order of Service `.docx`,
service date, birthdays, Bible reader, notices), enforces guardrails and
compaction, invokes the parallel retrieval & compliance pipeline, pauses at
the Human-in-the-Loop approval gate, and triggers background async memory
consolidation upon Google Slides creation.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from create_service_slides.config.settings import AppSettings, get_settings
from create_service_slides.memory import (
    AsyncMemoryConsolidator,
    MemoryConsolidationJob,
    PersistentChurchMemoryStore,
    SlidingWindowContextCompactor,
)
from create_service_slides.memory.compaction import ChatTurn
from create_service_slides.observability import (
    configure_logging,
    configure_tracing,
    get_pii_redactor,
    get_structured_logger,
    start_span,
)
from create_service_slides.plugins import PolicyAndGuardrailPlugin
from create_service_slides.prompts import CHATBOT_OPENING_GREETING
from create_service_slides.schemas import (
    BirthdayEntry,
    FetchScriptureOutput,
    ParseOrderOfServiceOutput,
    SearchSongLyricsOutput,
)
from create_service_slides.tools import (
    build_slide_deck_spec,
    compile_google_slides_batch_requests,
    create_worship_google_slides_deck,
    fetch_biblegateway_nrsva_passage,
    parse_order_of_service_docx,
    search_worship_song_lyrics,
    validate_slide_deck_compliance,
)

logger = get_structured_logger("web.orchestrator")

_DATE_RE = re.compile(
    r"\b(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*(?:\s+\d{2,4})?)\b",
    re.IGNORECASE,
)
_READER_RE = re.compile(
    r"(?i)(?:bible\s+reader|reader)\s*(?:is|:|-)\s*([A-Za-z][A-Za-z\s.'-]{1,50}?)(?=[,;.\n]|$)"
)
_NOTICES_RE = re.compile(r"(?i)notices?\s*[:\-]\s*(.+?)(?=\n|$)")
_BIRTHDAYS_BLOCK_RE = re.compile(r"(?i)birthdays?\s*[:\-]\s*(.+?)(?=\n|reader|notices|$)")
_BIRTHDAY_PAIR_RE = re.compile(
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s*(?:\(|-|on\s+)(\d{1,2}\s*[A-Za-z]{3,9}|\d{1,2}/\d{1,2})\)?"
)


@dataclass
class ChatSessionState:
    """In-session conversational state tracking slots, turns, and pending HITL action."""

    session_id: str
    turns: list[ChatTurn] = field(default_factory=list)
    docx_path: str | None = None
    docx_filename: str | None = None
    service_date: str | None = None
    birthdays: list[BirthdayEntry] = field(default_factory=list)
    birthdays_answered: bool = False
    bible_reader: str | None = None
    notices: list[str] = field(default_factory=list)
    pending_deck_spec: dict[str, Any] | None = None
    pending_compiled_plan: dict[str, Any] | None = None
    pending_confirmation_payload: dict[str, Any] | None = None
    last_created_deck: dict[str, Any] | None = None

    def checklist_status(self) -> dict[str, Any]:
        return {
            "order_of_service_uploaded": bool(self.docx_path),
            "order_of_service_filename": self.docx_filename,
            "service_date": self.service_date,
            "birthdays_count": len(self.birthdays),
            "birthdays_answered": self.birthdays_answered,
            "bible_reader": self.bible_reader or "[READER TBD]",
            "notices_count": len(self.notices),
            "awaiting_confirmation": self.pending_confirmation_payload is not None,
        }


class ChatbotSessionOrchestrator:
    """Coordinates conversational slot filling, ADK tool pipeline, HITL, and async memory."""

    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or get_settings()
        self.redactor = get_pii_redactor(
            project_id=self.settings.gcp_project_id,
            enable_cloud_dlp=self.settings.enable_cloud_dlp,
        )
        configure_logging(
            level=self.settings.log_level,
            service_name=self.settings.otel_service_name,
            redactor=self.redactor,
        )
        configure_tracing(
            service_name=self.settings.otel_service_name,
            otlp_endpoint=self.settings.otel_exporter_otlp_endpoint,
        )
        self.guardrails = PolicyAndGuardrailPlugin(
            model_armor_template=self.settings.model_armor_template_name,
            allowed_upload_roots=(
                self.settings.upload_temp_dir,
                self.settings.project_root / "data" / "sample_oos",
            ),
        )
        self.compactor = SlidingWindowContextCompactor(
            max_token_budget=6000,
            recent_turns_to_keep=6,
        )
        self.memory_store = PersistentChurchMemoryStore(
            self.settings.memory_db_path,
            redactor=self.redactor,
        )
        self.memory_consolidator = AsyncMemoryConsolidator(self.memory_store)
        self._sessions: dict[str, ChatSessionState] = {}

    def create_session(self) -> tuple[ChatSessionState, str]:
        """Start a new chatbot session and return the proactive opening greeting."""
        session_id = uuid.uuid4().hex[:12]
        state = ChatSessionState(session_id=session_id)
        state.turns.append(ChatTurn(role="assistant", content=CHATBOT_OPENING_GREETING))
        self._sessions[session_id] = state
        logger.info(
            "Created new web chatbot session",
            extra={"event_type": "session_created", "session_id": session_id},
        )
        return state, CHATBOT_OPENING_GREETING

    def get_session(self, session_id: str) -> ChatSessionState:
        if session_id not in self._sessions:
            raise KeyError(f"Unknown session_id: {session_id}")
        return self._sessions[session_id]

    def attach_uploaded_docx(
        self, session_id: str, *, saved_path: Path, original_filename: str
    ) -> dict[str, Any]:
        """Attach an uploaded `.docx` Order of Service to the session with guardrail validation."""
        state = self.get_session(session_id)
        decision = self.guardrails.evaluate_tool_call(
            "parse_order_of_service_docx", {"docx_path": str(saved_path)}
        )
        if not decision.allowed:
            return {
                "status": "error",
                "message": decision.reason,
                "checklist": state.checklist_status(),
            }

        parsed = parse_order_of_service_docx(str(saved_path))
        if parsed.get("status") != "success":
            return {
                "status": "error",
                "message": parsed.get("message", "Could not parse uploaded .docx."),
                "recovery_instructions": parsed.get("recovery_instructions", ""),
                "checklist": state.checklist_status(),
            }

        state.docx_path = str(saved_path)
        state.docx_filename = original_filename
        hymn_count = len(parsed.get("detected_hymns", []))
        scripture_count = len(parsed.get("detected_scriptures", []))
        communion_text = "Yes (Slides 23-27 & 29 will be included)" if parsed["has_communion"] else "No (Slides 23-27 & 29 will be omitted)"

        reply = (
            f"Got it! I parsed **{original_filename}** ({parsed['paragraph_count']} sections):\n"
            f"- Hymns/songs found: {hymn_count}\n"
            f"- Scripture passages (NRSVA): {scripture_count}\n"
            f"- Holy Communion detected: {communion_text}\n"
        )
        if not state.service_date:
            reply += (
                "\nNow please tell me the **date of the service** (e.g., `29/11/26`), "
                "plus any **birthdays** (name + date, or 'no birthdays'), **Bible reader**, "
                "and **notices** if you have them."
            )
        state.turns.append(ChatTurn(role="assistant", content=reply))
        return {
            "status": "uploaded",
            "reply": reply,
            "parsed_summary": {
                "hymns": hymn_count,
                "scriptures": scripture_count,
                "has_communion": parsed["has_communion"],
                "sermon_title": parsed.get("detected_sermon_title"),
            },
            "checklist": state.checklist_status(),
        }

    def _extract_slots_from_message(self, state: ChatSessionState, text: str) -> None:
        """Extract service date, birthdays, reader name, and notices from free-form chat."""
        lower = text.lower()

        if not state.service_date:
            dm = _DATE_RE.search(text)
            if dm:
                state.service_date = dm.group(1).strip()

        if re.search(r"\bno\s+birthdays?\b|\bbirthdays?\s*[:\-]?\s*none\b", lower):
            state.birthdays = []
            state.birthdays_answered = True
        else:
            b_block = _BIRTHDAYS_BLOCK_RE.search(text)
            search_target = b_block.group(1) if b_block else text
            matches = _BIRTHDAY_PAIR_RE.findall(search_target)
            if matches:
                for name, dt in matches:
                    entry = BirthdayEntry(name=name.strip(), date=dt.strip())
                    if entry not in state.birthdays:
                        state.birthdays.append(entry)
                state.birthdays_answered = True

        rm = _READER_RE.search(text)
        if rm:
            candidate = rm.group(1).strip()
            if candidate.lower() not in {"tbd", "unknown", "none", "not yet"}:
                state.bible_reader = candidate

        nm = _NOTICES_RE.search(text)
        if nm:
            raw_notices = nm.group(1).strip()
            if raw_notices.lower() not in {"none", "no notices", "tbd", "not yet"}:
                items = [
                    item.strip(" -•")
                    for item in re.split(r"[;|\n]", raw_notices)
                    if item.strip(" -•")
                ]
                for item in items:
                    if item not in state.notices:
                        state.notices.append(item)

    async def handle_message(self, session_id: str, message: str) -> dict[str, Any]:
        """Process a user chat turn through guardrails, compaction, tools, and HITL gate."""
        state = self.get_session(session_id)
        with start_span(
            "web.handle_message",
            attributes={"session.id": session_id},
        ):
            # 1. Policy & prompt-injection guardrail
            decision = self.guardrails.evaluate_user_prompt(message)
            if not decision.allowed:
                logger.warning(
                    "Chat message blocked by guardrail",
                    extra={
                        "event_type": "guardrail_blocked",
                        "session_id": session_id,
                        "metadata": {"rule_id": decision.rule_id},
                    },
                )
                return {
                    "status": "blocked",
                    "reply": decision.reason,
                    "checklist": state.checklist_status(),
                }

            state.turns.append(ChatTurn(role="user", content=message))
            compacted = self.compactor.compact(state.turns)
            if compacted.compacted_turn_count > 0:
                logger.info(
                    "Compacted chat history for token efficiency",
                    extra={
                        "event_type": "history_compacted",
                        "session_id": session_id,
                        "metadata": {
                            "compacted_turns": compacted.compacted_turn_count,
                            "estimated_tokens": compacted.estimated_tokens,
                        },
                    },
                )

            # 2. Extract conversational slots
            self._extract_slots_from_message(state, message)

            # Check for missing required inputs before invoking the full slide pipeline
            missing: list[str] = []
            if not state.docx_path:
                missing.append("Upload the weekly **Order of Service (.docx)**")
            if not state.service_date:
                missing.append("Provide the **date of the service** (e.g., `29/11/26`)")

            if missing:
                reply = (
                    "Thanks! Before I build the slides, I still need:\n"
                    + "\n".join(f"- {m}" for m in missing)
                    + "\n\n*(Birthdays, Bible reader, and notices are optional—you can share them now or say 'none'.)*"
                )
                state.turns.append(ChatTurn(role="assistant", content=reply))
                return {
                    "status": "collecting_info",
                    "reply": reply,
                    "checklist": state.checklist_status(),
                }

            # 3. Run Intake + Parallel Asset Enrichment + Layout + Compliance + Slides Compiler
            return await self._prepare_deck_for_confirmation(state)

    async def _prepare_deck_for_confirmation(
        self, state: ChatSessionState
    ) -> dict[str, Any]:
        """Run multi-step tool pipeline and pause at HITL confirmation gate."""
        assert state.docx_path is not None and state.service_date is not None

        parsed_raw = parse_order_of_service_docx(state.docx_path)
        if parsed_raw.get("status") != "success":
            reply = (
                f"I hit an issue reading your Order of Service: {parsed_raw.get('message')}\n"
                f"{parsed_raw.get('recovery_instructions', '')}"
            )
            state.turns.append(ChatTurn(role="assistant", content=reply))
            return {
                "status": "error",
                "reply": reply,
                "checklist": state.checklist_status(),
            }
        parsed = ParseOrderOfServiceOutput.model_validate(parsed_raw)

        # Parallel enrichment (mirrors ADK AssetEnrichmentParallelAgent)
        async def _fetch_all_scriptures() -> dict[str, FetchScriptureOutput]:
            results: dict[str, FetchScriptureOutput] = {}
            for ref in parsed.detected_scriptures:
                raw = await asyncio.to_thread(
                    fetch_biblegateway_nrsva_passage, ref.reference, "NRSVA"
                )
                if raw.get("status") == "success":
                    results[ref.reference] = FetchScriptureOutput.model_validate(raw)
            return results

        async def _fetch_all_songs() -> dict[str, SearchSongLyricsOutput]:
            results: dict[str, SearchSongLyricsOutput] = {}
            for hymn in parsed.detected_hymns:
                raw = await asyncio.to_thread(
                    search_worship_song_lyrics,
                    hymn.title,
                    hymn.hymnbook,
                    hymn.number,
                    hymn.inline_lyrics,
                    str(self.settings.worship_songs_dir)
                    if self.settings.worship_songs_dir
                    else None,
                    True,
                )
                if raw.get("status") == "success":
                    results[hymn.title] = SearchSongLyricsOutput.model_validate(raw)
            return results

        scriptures_by_ref, songs_by_title = await asyncio.gather(
            _fetch_all_scriptures(),
            _fetch_all_songs(),
        )

        # Build & self-validate SlideDeckSpec
        deck_spec = build_slide_deck_spec(
            parsed_oos=parsed,
            service_date=state.service_date,
            scriptures_by_ref=scriptures_by_ref,
            songs_by_title=songs_by_title,
            birthdays=state.birthdays,
            bible_reader=state.bible_reader,
            notices=state.notices,
        )
        spec_dict = deck_spec.model_dump()
        compliance = validate_slide_deck_compliance(spec_dict)
        if not compliance.get("passed"):
            reply = (
                "My compliance reviewer flagged issues before creating slides:\n"
                + "\n".join(
                    f"- {i['rule_code']}: {i['detail']}"
                    for i in compliance.get("issues", [])
                )
            )
            state.turns.append(ChatTurn(role="assistant", content=reply))
            return {
                "status": "compliance_failed",
                "reply": reply,
                "compliance": compliance,
                "checklist": state.checklist_status(),
            }

        compiled = compile_google_slides_batch_requests(spec_dict)
        # Invoke HITL tool with human_approved=False -> triggers explicit confirmation pause
        hitl_pause = create_worship_google_slides_deck(
            deck_spec=spec_dict,
            compiled_plan=compiled,
            human_approved=False,
        )

        state.pending_deck_spec = spec_dict
        state.pending_compiled_plan = compiled
        state.pending_confirmation_payload = {
            "deck_title": hitl_pause["deck_title"],
            "destination": hitl_pause["destination"],
            "template_source": hitl_pause["template_source"],
            "total_slides": compiled["total_slides"],
            "batch_request_count": compiled["batch_request_count"],
            "communion_included": hitl_pause["communion_included"],
            "birthdays_included": hitl_pause["birthdays_included"],
            "hymn_sources": {
                title: {
                    "tier": song.source_tier.value,
                    "source_url": song.source_url,
                }
                for title, song in songs_by_title.items()
            },
            "follow_up_warnings": hitl_pause.get("follow_up_warnings", []),
            "confirmation_prompt": hitl_pause.get("confirmation_prompt", ""),
        }

        reply = hitl_pause.get(
            "confirmation_prompt",
            "Slide plan validated! Please confirm to create the Google Slides deck.",
        )
        state.turns.append(ChatTurn(role="assistant", content=reply))
        return {
            "status": "pending_confirmation",
            "reply": reply,
            "confirmation": state.pending_confirmation_payload,
            "compliance": compliance,
            "checklist": state.checklist_status(),
        }

    async def confirm_creation(
        self, session_id: str, *, approved: bool
    ) -> dict[str, Any]:
        """Handle user Approve/Cancel decision on the HITL confirmation card."""
        state = self.get_session(session_id)
        if not state.pending_deck_spec or not state.pending_compiled_plan:
            return {
                "status": "error",
                "reply": "There is no slide deck waiting for confirmation right now.",
                "checklist": state.checklist_status(),
            }

        if not approved:
            state.pending_confirmation_payload = None
            reply = (
                "No problem—I cancelled creating the Google Slides deck. "
                "Tell me what you'd like to change (birthdays, notices, Bible reader, or upload a revised `.docx`)."
            )
            state.turns.append(ChatTurn(role="assistant", content=reply))
            return {
                "status": "cancelled",
                "reply": reply,
                "checklist": state.checklist_status(),
            }

        created = create_worship_google_slides_deck(
            deck_spec=state.pending_deck_spec,
            compiled_plan=state.pending_compiled_plan,
            human_approved=True,
        )
        if created.get("status") != "created":
            reply = (
                f"Could not create Google Slides deck: {created.get('message', 'Unknown error')}\n\n"
                f"How to fix: {created.get('recovery_instructions', '')}"
            )
            state.turns.append(ChatTurn(role="assistant", content=reply))
            return {
                "status": "error",
                "reply": reply,
                "error": created,
                "checklist": state.checklist_status(),
            }

        state.last_created_deck = created
        state.pending_confirmation_payload = None

        # Dispatch non-blocking background memory consolidation (scrubs PII automatically)
        self.memory_consolidator.enqueue(
            MemoryConsolidationJob(
                session_id=session_id,
                service_date=state.service_date or "unknown",
                sermon_title=next(
                    (
                        s["title"]
                        for s in state.pending_deck_spec.get("slides", [])
                        if s.get("section_type") == "sermon"
                    ),
                    "Untitled Sermon",
                ),
                has_communion=bool(state.pending_deck_spec.get("has_communion")),
                hymns=list(state.pending_deck_spec.get("hymn_summary_lines", [])),
                scriptures=[
                    s["title"]
                    for s in state.pending_deck_spec.get("slides", [])
                    if s.get("section_type") in {"psalm_or_canticle", "scripture_reading"}
                ],
                raw_notes=(
                    f"Reader: {state.bible_reader or 'TBD'}. "
                    f"Birthdays: {', '.join(b.name for b in state.birthdays) or 'none'}."
                ),
                preferences={"bible_version": "NRSVA", "target_font_pt": 40},
            )
        )

        dry_note = " *(dry-run preview mode)*" if created.get("dry_run") else ""
        reply = (
            f"Done! Created **{created['deck_title']}**{dry_note} in your **My Drive home directory**.\n\n"
            f"- Google Slides link: {created['presentation_url']}\n"
            f"- Applied Slides API operations: {created['applied_request_count']}\n"
            f"- Next step: {created['next_step_instructions']}"
        )
        state.turns.append(ChatTurn(role="assistant", content=reply))
        return {
            "status": "created",
            "reply": reply,
            "result": created,
            "checklist": state.checklist_status(),
        }
