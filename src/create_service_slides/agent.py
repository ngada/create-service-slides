"""Multi-agent ADK-Python application for Church Service Slide Builder.

Implements the complete AgentOps architecture:
- **Multi-Agent Topology**: Root Coordinator (`LlmAgent`) orchestrating
  `OrderOfServiceIntakeAgent`, `AssetEnrichmentParallelAgent` (`ParallelAgent`
  running Scripture + Song lookup concurrently), and `DeckProductionPipeline`
  (`SequentialAgent` combining a `LoopAgent` Layout↔Compliance cycle and
  HITL-gated `GoogleSlidesPublisherAgent`).
- **Strategic Model Routing**: `gemini-2.5-pro` for reasoning, planning,
  intake disambiguation, and review; `gemini-2.5-flash` for fast retrieval
  and Slides API execution.
- **Context & Memory**: ADK `EventsCompactionConfig`, `ContextCacheConfig`,
  `ResumabilityConfig`, persistent `DatabaseSessionService` /
  `VertexAiSessionService`, and background `AsyncMemoryConsolidator`.
- **Guardrails & Observability**: `PolicyAndGuardrailPlugin` (prompt-injection
  + optional Model Armor) and `ObservabilityTracingPlugin` (structured JSON
  Intent/Outcome logging, OpenTelemetry spans, and PII redaction).
- **Human-in-the-Loop**: `FunctionTool(..., require_confirmation=True)` on
  `create_worship_google_slides_deck`.

Exports both ``root_agent`` and ``app`` for seamless discovery by ``adk web``,
``adk run``, ``adk eval``, and our FastAPI Web Chatbot UI.
"""

from __future__ import annotations

from typing import Any

from create_service_slides.config import AgentRole, AppSettings, get_settings
from create_service_slides.observability import (
    ObservabilityTracingPlugin,
    configure_logging,
    configure_tracing,
    get_pii_redactor,
)
from create_service_slides.plugins import PolicyAndGuardrailPlugin
from create_service_slides.prompts import (
    COMPLIANCE_REVIEWER_CONSTITUTION,
    COORDINATOR_CONSTITUTION,
    INTAKE_CONSTITUTION,
    LAYOUT_ARCHITECT_CONSTITUTION,
    PUBLISHER_CONSTITUTION,
    SCRIPTURE_CONSTITUTION,
    SONG_CONSTITUTION,
)
from create_service_slides.tools import (
    approve_slide_plan,
    compile_google_slides_batch_requests,
    create_worship_google_slides_deck,
    fetch_biblegateway_nrsva_passage,
    parse_order_of_service_docx,
    search_worship_song_lyrics,
    validate_slide_deck_compliance,
)


def build_agent_hierarchy(settings: AppSettings | None = None) -> Any:
    """Construct the full ADK multi-agent hierarchy with strategic model routing."""
    from google.adk.agents import (  # type: ignore[import-untyped]
        LlmAgent,
        LoopAgent,
        ParallelAgent,
        SequentialAgent,
    )
    from google.adk.tools import FunctionTool  # type: ignore[import-untyped]

    cfg = settings or get_settings()
    router = cfg.model_router

    # 1. Intake Agent (Pro: disambiguates bold headers vs. congregation responses)
    intake_agent = LlmAgent(
        name=AgentRole.INTAKE.value,
        model=router.select_for_role(AgentRole.INTAKE).model_name,
        description=(
            "Parses uploaded weekly Order of Service .docx files, resolves Word "
            "bold/StrongEmphasis runs into Host vs. Congregation speech, and detects Communion."
        ),
        instruction=INTAKE_CONSTITUTION,
        tools=[FunctionTool(parse_order_of_service_docx)],
        output_key="parsed_order_of_service",
    )

    # 2. Parallel Enrichment Agents (Flash: fast concurrent scripture + song lookups)
    scripture_agent = LlmAgent(
        name=AgentRole.SCRIPTURE_FETCHER.value,
        model=router.select_for_role(AgentRole.SCRIPTURE_FETCHER).model_name,
        description=(
            "Retrieves Psalms, canticles, and Bible readings strictly in NRSVA "
            "from BibleGateway."
        ),
        instruction=SCRIPTURE_CONSTITUTION,
        tools=[FunctionTool(fetch_biblegateway_nrsva_passage)],
        output_key="fetched_scriptures",
    )

    song_lookup_agent = LlmAgent(
        name=AgentRole.SONG_LOOKUP.value,
        model=router.select_for_role(AgentRole.SONG_LOOKUP).model_name,
        description=(
            "Resolves worship hymn lyrics via inline .docx text, configured library, "
            "or automatic public internet search fallback."
        ),
        instruction=SONG_CONSTITUTION,
        tools=[FunctionTool(search_worship_song_lyrics)],
        output_key="resolved_songs",
    )

    enrichment_parallel_agent = ParallelAgent(
        name="asset_enrichment_parallel_agent",
        description="Concurrently fetches NRSVA scripture passages and resolves worship song lyrics.",
        sub_agents=[scripture_agent, song_lookup_agent],
    )

    # 3a. Maker-Checker LoopAgent (Pro: Layout Architect <-> Compliance Reviewer)
    layout_architect_agent = LlmAgent(
        name=AgentRole.LAYOUT_ARCHITECT.value,
        model=router.select_for_role(AgentRole.LAYOUT_ARCHITECT).model_name,
        description=(
            "Maps service liturgy, NRSVA scripture, songs, notices, and birthdays "
            "into a 40 pt paginated SlideDeckSpec following Template Guide rules."
        ),
        instruction=LAYOUT_ARCHITECT_CONSTITUTION,
        output_key="draft_slide_deck_spec",
    )

    compliance_reviewer_agent = LlmAgent(
        name=AgentRole.COMPLIANCE_REVIEWER.value,
        model=router.select_for_role(AgentRole.COMPLIANCE_REVIEWER).model_name,
        description=(
            "Self-evaluates the SlideDeckSpec for >=36 pt typography, Host/Congregation "
            "colors, NRSVA accuracy, Communion (Slides 23-27 & 29), and Birthday rules."
        ),
        instruction=COMPLIANCE_REVIEWER_CONSTITUTION,
        tools=[
            FunctionTool(validate_slide_deck_compliance),
            FunctionTool(approve_slide_plan),
        ],
        output_key="compliance_review_report",
    )

    pagination_loop_agent = LoopAgent(
        name="slide_pagination_loop_agent",
        description="Iterates SlideLayoutArchitectAgent and SlideComplianceReviewerAgent until compliant.",
        sub_agents=[layout_architect_agent, compliance_reviewer_agent],
        max_iterations=3,
    )

    # 3b. HITL-Gated Google Slides Publisher (Flash: deterministic API execution)
    slides_publisher_agent = LlmAgent(
        name=AgentRole.SLIDES_PUBLISHER.value,
        model=router.select_for_role(AgentRole.SLIDES_PUBLISHER).model_name,
        description=(
            "Compiles Google Slides batchUpdate requests and pauses at a Human-in-the-Loop "
            "confirmation gate before creating the deck in My Drive root."
        ),
        instruction=PUBLISHER_CONSTITUTION,
        tools=[
            FunctionTool(compile_google_slides_batch_requests),
            FunctionTool(
                create_worship_google_slides_deck,
                require_confirmation=True,
            ),
        ],
        output_key="published_google_slides",
    )

    deck_production_pipeline = SequentialAgent(
        name="deck_production_pipeline",
        description="Runs intake, parallel asset enrichment, maker-checker compliance loop, and HITL Google Slides publishing.",
        sub_agents=[
            intake_agent,
            enrichment_parallel_agent,
            pagination_loop_agent,
            slides_publisher_agent,
        ],
    )

    # Root Coordinator Agent (Pro: friendly chatbot intake & orchestration)
    coordinator = LlmAgent(
        name=AgentRole.COORDINATOR.value,
        model=router.select_for_role(AgentRole.COORDINATOR).model_name,
        description=(
            "Conversational coordinator that greets the user, collects Order of Service "
            "upload, service date, birthdays, Bible reader, and notices, and orchestrates "
            "church worship Google Slides generation."
        ),
        instruction=COORDINATOR_CONSTITUTION,
        sub_agents=[deck_production_pipeline],
    )
    return coordinator


def build_adk_app(settings: AppSettings | None = None) -> Any:
    """Construct the ADK ``App`` wiring compaction, caching, resumability, and plugins."""
    from google.adk.agents.context_cache_config import (  # type: ignore[import-untyped]
        ContextCacheConfig,
    )
    from google.adk.apps.app import (  # type: ignore[import-untyped]
        App,
        EventsCompactionConfig,
        ResumabilityConfig,
    )

    cfg = settings or get_settings()
    redactor = get_pii_redactor(
        project_id=cfg.gcp_project_id,
        enable_cloud_dlp=cfg.enable_cloud_dlp,
    )
    configure_logging(
        level=cfg.log_level,
        service_name=cfg.otel_service_name,
        redactor=redactor,
    )
    configure_tracing(
        service_name=cfg.otel_service_name,
        otlp_endpoint=cfg.otel_exporter_otlp_endpoint,
    )

    guardrail_plugin = PolicyAndGuardrailPlugin(
        model_armor_template=cfg.model_armor_template_name,
        allowed_upload_roots=(
            cfg.upload_temp_dir,
            cfg.project_root / "data" / "sample_oos",
        ),
    )
    observability_plugin = ObservabilityTracingPlugin(redactor=redactor)

    root = build_agent_hierarchy(cfg)
    return App(
        name="create_service_slides",
        root_agent=root,
        plugins=[guardrail_plugin, observability_plugin],
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=6,
            overlap_size=2,
        ),
        context_cache_config=ContextCacheConfig(
            min_tokens=2048,
            ttl_seconds=1800,
            cache_intervals=10,
        ),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )


# Standard ADK CLI discovery exports (`adk web`, `adk run`, `adk eval`)
try:
    app = build_adk_app()
    root_agent = app.root_agent
except ImportError:  # pragma: no cover - allows inspecting non-ADK utilities without google-adk installed
    app = None
    root_agent = None
