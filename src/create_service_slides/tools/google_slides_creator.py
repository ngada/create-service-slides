"""Human-in-the-Loop gated Google Slides deck creator targeting My Drive root.

Copies the configured church Google Slides template (or imports the bundled
sanitized template ``templates/worship_template_sanitized.pptx`` as native
Google Slides) directly into the running user's **My Drive home directory**
(omitting ``parents`` so it never writes directly into the church Shared Drive),
applies ``presentations.batchUpdate``, populates speaker notes (including
Birthdays on Slide 19 & Slide 32), and returns the clickable Slides URL.

Supports both:
- **Live Google Drive + Slides API** (when ``GOOGLE_SLIDES_DRY_RUN=false``)
  using either OAuth Desktop Client credentials (``GOOGLE_OAUTH_CREDENTIALS_PATH``)
  or Google Application Default Credentials (``gcloud auth application-default login``).
- **Deterministic Dry-Run Backend** (when ``GOOGLE_SLIDES_DRY_RUN=true`` in
  offline demos, unit tests, and GitHub Actions CI).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from create_service_slides.config.settings import (
    AppSettings,
    extract_slides_id,
    get_settings,
)
from create_service_slides.observability.logging import get_structured_logger
from create_service_slides.observability.tracing import start_span
from create_service_slides.schemas import (
    CompiledSlidesPlanOutput,
    CreateGoogleSlidesInput,
    CreateGoogleSlidesOutput,
    SlideDeckSpec,
    ToolErrorResponse,
)

logger = get_structured_logger("tools.google_slides_creator")

_GOOGLE_SCOPES = (
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/presentations",
)


def _safe_slides_object_id(raw_id: str) -> str:
    """Ensure every objectId satisfies Google Slides API rules (5-50 safe chars)."""
    cleaned = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in raw_id)
    if len(cleaned) < 5:
        cleaned = f"sl_{cleaned}_id"
    if len(cleaned) > 48:
        digest = hashlib.sha1(cleaned.encode("utf-8")).hexdigest()[:8]
        cleaned = f"{cleaned[:39]}_{digest}"
    return cleaned


def _build_confirmation_prompt(
    spec: SlideDeckSpec,
    plan: CompiledSlidesPlanOutput,
    template_source: str,
    dry_run: bool,
) -> str:
    """Format a clear Human-in-the-Loop summary shown before mutating Google Drive."""
    mode_label = (
        "DRY-RUN PREVIEW (no real Drive file will be created; set GOOGLE_SLIDES_DRY_RUN=false in .env for live Google Slides)"
        if dry_run
        else "LIVE GOOGLE SLIDES (will create a real Google Slides presentation in your My Drive root)"
    )
    warnings_block = (
        "\n".join(f"  - {w}" for w in plan.follow_up_warnings)
        if plan.follow_up_warnings
        else "  - None"
    )
    return (
        f"Ready to create Google Slides presentation '{spec.deck_title}'?\n"
        f"- Mode: {mode_label}\n"
        f"- Destination: My Drive root (your Google Drive home directory)\n"
        f"- Template source: {template_source}\n"
        f"- Total slides: {plan.total_slides}\n"
        f"- Holy Communion slides (23-27 & 29): "
        f"{'INCLUDED' if plan.communion_included else 'OMITTED'}\n"
        f"- Birthdays (Slide 19 notes + Slide 32): "
        f"{f'INCLUDED ({len(spec.birthdays)})' if plan.birthdays_included else 'OMITTED'}\n"
        f"- Google Slides API batchUpdate operations: {plan.batch_request_count}\n"
        f"- Follow-up items:\n{warnings_block}\n\n"
        "Please confirm to proceed."
    )


def _load_google_credentials(settings: AppSettings) -> Any:
    """Resolve Google OAuth user credentials or Application Default Credentials."""
    scopes = list(_GOOGLE_SCOPES)
    # 1. Desktop OAuth flow if user supplied `GOOGLE_OAUTH_CREDENTIALS_PATH`
    if settings.google_oauth_credentials_path:
        from google.auth.transport.requests import Request  # type: ignore[import-untyped]
        from google.oauth2.credentials import Credentials  # type: ignore[import-untyped]
        from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore[import-untyped]

        token_path = Path(
            settings.google_oauth_token_path
            or str(settings.project_root / ".local_state" / "google_token.json")
        )
        token_path.parent.mkdir(parents=True, exist_ok=True)
        creds = None
        if token_path.is_file():
            creds = Credentials.from_authorized_user_file(str(token_path), scopes)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    settings.google_oauth_credentials_path, scopes
                )
                creds = flow.run_local_server(port=0)
            token_path.write_text(creds.to_json(), encoding="utf-8")
        return creds

    # 2. Application Default Credentials (`gcloud auth application-default login`)
    import google.auth  # type: ignore[import-untyped]

    creds, _ = google.auth.default(scopes=scopes)
    if settings.gcp_project_id and hasattr(creds, "with_quota_project"):
        creds = creds.with_quota_project(settings.gcp_project_id)
    return creds


def _execute_dry_run(
    *,
    spec: SlideDeckSpec,
    plan: CompiledSlidesPlanOutput,
    template_source: str,
    output_dir: Path,
) -> tuple[str, str]:
    """Persist a verifiable Google Slides batchUpdate manifest without live OAuth."""
    output_dir.mkdir(parents=True, exist_ok=True)
    presentation_id = f"dryrun_{uuid.uuid4().hex[:16]}"
    presentation_url = f"https://docs.google.com/presentation/d/{presentation_id}/edit"
    manifest_path = output_dir / f"{presentation_id}.json"
    manifest = {
        "presentation_id": presentation_id,
        "presentation_url": presentation_url,
        "deck_title": spec.deck_title,
        "destination": "My Drive root (parents omitted in Drive files.copy/create)",
        "template_source": template_source,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "communion_included": plan.communion_included,
        "birthdays_included": plan.birthdays_included,
        "deleted_template_slides": plan.deleted_template_slides,
        "total_slides": plan.total_slides,
        "batch_request_count": plan.batch_request_count,
        "batch_requests": plan.batch_requests,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return presentation_id, presentation_url


def _execute_live_google_slides(
    *,
    spec: SlideDeckSpec,
    plan: CompiledSlidesPlanOutput,
    template_slides_id: str | None,
    settings: AppSettings,
) -> tuple[str, str, int]:
    """Copy or import the Worship Template into My Drive root and run batchUpdate."""
    from googleapiclient.discovery import build  # type: ignore[import-untyped]
    from googleapiclient.http import MediaFileUpload  # type: ignore[import-untyped]

    creds = _load_google_credentials(settings)
    drive = build("drive", "v3", credentials=creds, cache_discovery=False)
    slides = build("slides", "v1", credentials=creds, cache_discovery=False)

    if template_slides_id:
        # Omitting `parents` places the copied deck directly into the user's My Drive root
        copied = (
            drive.files()
            .copy(
                fileId=template_slides_id,
                supportsAllDrives=True,
                body={"name": spec.deck_title},
                fields="id",
            )
            .execute()
        )
        presentation_id = str(copied["id"])
    else:
        media = MediaFileUpload(
            str(settings.sanitized_template_pptx),
            mimetype="application/vnd.openxmlformats-officedocument.presentationml.presentation",
            resumable=True,
        )
        created = (
            drive.files()
            .create(
                body={
                    "name": spec.deck_title,
                    "mimeType": "application/vnd.google-apps.presentation",
                },
                media_body=media,
                fields="id",
            )
            .execute()
        )
        presentation_id = str(created["id"])

    # Fetch original template slide IDs so we can preserve key artwork slides or clean up placeholders
    pres = slides.presentations().get(presentationId=presentation_id).execute()
    real_slides = pres.get("slides", [])
    real_id_by_num = {idx + 1: str(s["objectId"]) for idx, s in enumerate(real_slides)}

    # When cloning a live church template, preserve branded cover (3), Word artwork (14),
    # Giving details (21), and The Grace (31) verbatim so logos/bank details stay untouched!
    preserve_nums: set[int] = set()
    if template_slides_id:
        preserve_nums = {n for n in (3, 14, 21, 31) if n in real_id_by_num}
    preserved_gen_ids = {
        f"gen_{s.slide_id}"
        for s in spec.slides
        if s.template_slide_number in preserve_nums
    }

    # Build sanitized Pass 1 requests (create new slides first, then delete replaced template slides)
    oid_map: dict[str, str] = {}

    def _map_id(raw_id: str) -> str:
        if raw_id not in oid_map:
            oid_map[raw_id] = _safe_slides_object_id(raw_id)
        return oid_map[raw_id]

    pass1_requests: list[dict[str, Any]] = []
    notes_by_page_id: dict[str, str] = {}

    for req in plan.batch_requests:
        if "deleteObject" in req:
            continue  # Handled cleanly below using real presentation objectIds

        if "insertText" in req and str(req["insertText"]["objectId"]).endswith("_notes_body"):
            raw_oid = str(req["insertText"]["objectId"])
            page_raw = raw_oid.removesuffix("_notes_body")
            notes_by_page_id[_map_id(page_raw)] = str(req["insertText"]["text"])
            continue

        # Skip generating duplicate slides for preserved live-template slides
        req_str = json.dumps(req)
        if any(pid in req_str for pid in preserved_gen_ids):
            continue

        # Normalize objectIds cleanly to satisfy Google Slides API 5-50 char limits
        cloned = json.loads(req_str)
        op_name = next(iter(cloned.keys()))
        body = cloned[op_name]
        if "objectId" in body:
            body["objectId"] = _map_id(str(body["objectId"]))
        if "elementProperties" in body and "pageObjectId" in body["elementProperties"]:
            body["elementProperties"]["pageObjectId"] = _map_id(
                str(body["elementProperties"]["pageObjectId"])
            )
        pass1_requests.append(cloned)

    # Delete all un-preserved template placeholder slides (after creating new slides so deck is never empty)
    for slide_num, real_oid in real_id_by_num.items():
        if slide_num not in preserve_nums:
            pass1_requests.append({"deleteObject": {"objectId": real_oid}})

    # Reorder preserved live-template slides into their exact sequence positions
    for idx, slide in enumerate(spec.slides):
        if slide.template_slide_number in preserve_nums:
            real_oid = real_id_by_num[slide.template_slide_number]
            pass1_requests.append(
                {
                    "updateSlidesPosition": {
                        "slideObjectIds": [real_oid],
                        "insertionIndex": idx,
                    }
                }
            )

    applied_count = 0
    if pass1_requests:
        slides.presentations().batchUpdate(
            presentationId=presentation_id,
            body={"requests": pass1_requests},
        ).execute()
        applied_count += len(pass1_requests)

    # Pass 2: Populate Birthdays speaker notes on real created slide notes shapes
    if notes_by_page_id:
        updated_pres = slides.presentations().get(presentationId=presentation_id).execute()
        pass2_requests: list[dict[str, Any]] = []
        for s in updated_pres.get("slides", []):
            pid = str(s.get("objectId", ""))
            if pid in notes_by_page_id:
                notes_oid = (
                    s.get("slideProperties", {})
                    .get("notesPage", {})
                    .get("notesProperties", {})
                    .get("speakerNotesObjectId")
                )
                if notes_oid:
                    pass2_requests.append(
                        {
                            "insertText": {
                                "objectId": str(notes_oid),
                                "insertionIndex": 0,
                                "text": notes_by_page_id[pid],
                            }
                        }
                    )
        if pass2_requests:
            slides.presentations().batchUpdate(
                presentationId=presentation_id,
                body={"requests": pass2_requests},
            ).execute()
            applied_count += len(pass2_requests)

    presentation_url = f"https://docs.google.com/presentation/d/{presentation_id}/edit"
    return presentation_id, presentation_url, applied_count


def create_worship_google_slides_deck(
    deck_spec: dict[str, Any],
    compiled_plan: dict[str, Any],
    template_slides_url: str | None = None,
    human_approved: bool = False,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Create the church worship Google Slides deck in the user's My Drive root.

    **Human-in-the-Loop (HITL) Protected Action:** This tool is wrapped with
    ADK ``FunctionTool(..., require_confirmation=True)`` AND performs an
    explicit in-code confirmation check (``human_approved`` or ADK
    ``tool_context.tool_confirmation.confirmed``). Execution pauses and returns
    a structured preview prompt until the human explicitly approves creating
    the Google Slides deck.

    Once approved:
    - If ``template_slides_url`` (or ``WORSHIP_TEMPLATE_SLIDES_URL`` from Secret
      Manager / `.env`) is set, copies that Google Slides template directly into
      the running user's **My Drive home directory** (never directly into a
      Shared Drive), preserving branded slides (cover, artwork, giving, The Grace).
    - Otherwise, imports the bundled sanitized template
      (``templates/worship_template_sanitized.pptx``) into My Drive root as a
      native Google Slides presentation.
    - Executes the compiled ``presentations.batchUpdate`` requests, populates
      Birthdays speaker notes on Slide 19 and Slide 32, and returns the
      clickable Google Slides URL.

    Args:
        deck_spec: Validated ``SlideDeckSpec`` JSON dictionary.
        compiled_plan: Output from ``compile_google_slides_batch_requests``.
        template_slides_url: Optional override URL for a live Google Slides
            template. Defaults to ``WORSHIP_TEMPLATE_SLIDES_URL`` setting.
        human_approved: Explicit human approval flag (set automatically when
            confirmed via the Web Chatbot Approval Card or ADK ToolConfirmation).
        tool_context: ADK ``ToolContext`` injected automatically by the runner.

    Returns:
        JSON-serializable dict matching ``CreateGoogleSlidesOutput`` (either
        ``status="pending_confirmation"`` when paused at the HITL gate, or
        ``status="created"`` with the Google Slides URL) or ``ToolErrorResponse``.
    """
    with start_span("tool.create_worship_google_slides_deck"):
        try:
            validated = CreateGoogleSlidesInput(
                deck_spec=SlideDeckSpec.model_validate(deck_spec),
                compiled_plan=CompiledSlidesPlanOutput.model_validate(compiled_plan),
                template_slides_url=template_slides_url,
                human_approved=human_approved,
            )
        except Exception as exc:  # noqa: BLE001
            return ToolErrorResponse(
                error_code="INVALID_CREATE_SLIDES_INPUT",
                message=f"Invalid inputs to create_worship_google_slides_deck: {exc}",
                recovery_instructions=(
                    "Run `validate_slide_deck_compliance` and "
                    "`compile_google_slides_batch_requests` first, then pass their "
                    "outputs to `create_worship_google_slides_deck`."
                ),
            ).model_dump()

        settings = get_settings()
        live_template_id = extract_slides_id(
            validated.template_slides_url or settings.worship_template_slides_url
        )
        template_source = (
            "Google Slides Template (configured runtime ID)"
            if live_template_id
            else f"Bundled sanitized template ({settings.sanitized_template_pptx.name})"
        )

        # Explicit Human-in-the-Loop confirmation check (ADK ToolConfirmation OR explicit flag)
        adk_confirmed = bool(
            getattr(getattr(tool_context, "tool_confirmation", None), "confirmed", False)
        )
        if not (validated.human_approved or adk_confirmed):
            prompt = _build_confirmation_prompt(
                validated.deck_spec,
                validated.compiled_plan,
                template_source,
                settings.google_slides_dry_run,
            )
            logger.info(
                "Paused at Human-in-the-Loop confirmation gate before creating Google Slides",
                extra={
                    "event_type": "hitl_confirmation_required",
                    "metadata": {
                        "deck_title": validated.deck_spec.deck_title,
                        "total_slides": validated.compiled_plan.total_slides,
                        "communion_included": validated.compiled_plan.communion_included,
                        "birthdays_included": validated.compiled_plan.birthdays_included,
                        "dry_run": settings.google_slides_dry_run,
                    },
                },
            )
            return CreateGoogleSlidesOutput(
                status="pending_confirmation",
                deck_title=validated.deck_spec.deck_title,
                template_source=template_source,
                dry_run=settings.google_slides_dry_run,
                communion_included=validated.compiled_plan.communion_included,
                birthdays_included=validated.compiled_plan.birthdays_included,
                follow_up_warnings=validated.compiled_plan.follow_up_warnings,
                confirmation_prompt=prompt,
            ).model_dump()

        try:
            if settings.google_slides_dry_run:
                pres_id, pres_url = _execute_dry_run(
                    spec=validated.deck_spec,
                    plan=validated.compiled_plan,
                    template_source=template_source,
                    output_dir=settings.project_root / ".local_state" / "dry_run_decks",
                )
                applied_count = validated.compiled_plan.batch_request_count
            else:
                pres_id, pres_url, applied_count = _execute_live_google_slides(
                    spec=validated.deck_spec,
                    plan=validated.compiled_plan,
                    template_slides_id=live_template_id,
                    settings=settings,
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Failed to create Google Slides presentation",
                extra={
                    "event_type": "google_slides_creation_error",
                    "metadata": {"error_type": type(exc).__name__},
                },
            )
            return ToolErrorResponse(
                error_code="GOOGLE_SLIDES_API_ERROR",
                message=f"Google Slides creation failed ({type(exc).__name__}): {exc}",
                recovery_instructions=(
                    "Verify Google Drive & Slides OAuth credentials (`GOOGLE_OAUTH_CREDENTIALS_PATH` "
                    "or `gcloud auth application-default login` with Drive/Slides scopes and an enabled "
                    "GCP quota project), or set `GOOGLE_SLIDES_DRY_RUN=true` for offline preview."
                ),
            ).model_dump()

        logger.info(
            "Worship Google Slides deck created in My Drive root",
            extra={
                "event_type": "google_slides_created",
                "metadata": {
                    "presentation_id": pres_id,
                    "deck_title": validated.deck_spec.deck_title,
                    "dry_run": settings.google_slides_dry_run,
                    "applied_requests": applied_count,
                },
            },
        )
        return CreateGoogleSlidesOutput(
            status="created",
            presentation_id=pres_id,
            presentation_url=pres_url,
            deck_title=validated.deck_spec.deck_title,
            template_source=template_source,
            dry_run=settings.google_slides_dry_run,
            applied_request_count=applied_count,
            communion_included=validated.compiled_plan.communion_included,
            birthdays_included=validated.compiled_plan.birthdays_included,
            follow_up_warnings=validated.compiled_plan.follow_up_warnings,
        ).model_dump()
