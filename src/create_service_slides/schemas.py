"""Strict Pydantic v2 input/output JSON schemas for all tools and agents.

Every tool boundary in `create-service-slides` validates inputs and outputs
against explicit Pydantic v2 models (`extra="forbid"`) to constrain LLM
arguments and provide deterministic, schema-validated contracts across the
multi-agent pipeline.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Exact visual palette extracted from the Worship Template
HOST_TEXT_HEX = "#000000"
CONGREGATION_TEXT_HEX = "#0000FF"
DEFAULT_BG_HEX = "#FFFFFF"
THE_GRACE_BG_HEX = "#7030A0"
THE_GRACE_TEXT_HEX = "#FFFFFF"
DEFAULT_FONT_FAMILY = "Arial"
MIN_BODY_FONT_PT = 36
TARGET_BODY_FONT_PT = 40

# Template slide indices (1-based) from the 32-slide Worship Template
GUIDE_SLIDE_NUMBER = 1
INTERCESSION_SLIDE_NUMBER = 19
COMMUNION_SLIDE_NUMBERS: tuple[int, ...] = (23, 24, 25, 26, 27, 29)
THE_LORDS_PRAYER_SLIDE_NUMBER = 28
THE_GRACE_SLIDE_NUMBER = 31
BIRTHDAYS_SLIDE_NUMBER = 32


class StrictBaseModel(BaseModel):
    """Base schema rejecting unknown fields for strict LLM contract safety."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class SpeakerRole(str, Enum):
    """Identifies who speaks a given line of liturgy on projected slides."""

    HOST = "host"
    CONGREGATION = "congregation"
    HEADING = "heading"
    STAGE_DIRECTION = "stage_direction"


class SongSourceTier(str, Enum):
    """Resolution tier from which worship hymn lyrics were obtained."""

    INLINE_DOCX = "inline_docx"
    LOCAL_LIBRARY = "local_library"
    DRIVE_LIBRARY = "drive_library"
    WEB_SEARCH = "web_search"
    TODO_PLACEHOLDER = "todo_placeholder"


class ToolErrorResponse(StrictBaseModel):
    """Guided error payload returned to the LLM with actionable recovery steps."""

    status: Literal["error"] = "error"
    error_code: str = Field(
        description="Machine-readable error identifier (e.g., INVALID_SCRIPTURE_REF)."
    )
    message: str = Field(description="Clear, human-readable summary of what went wrong.")
    recovery_instructions: str = Field(
        description=(
            "Explicit instructions telling the LLM how to recover, retry with "
            "corrected arguments, or ask the user for clarification."
        )
    )
    suggested_alternatives: list[str] = Field(
        default_factory=list,
        description="Optional candidate corrections (e.g., fuzzy-matched book or song titles).",
    )
    retryable: bool = Field(
        default=True,
        description="Whether retrying with corrected arguments is expected to succeed.",
    )


class BirthdayEntry(StrictBaseModel):
    """Represents a member birthday to add to Slide 19 notes and Slide 32."""

    name: str = Field(min_length=1, max_length=100, description="Person's name.")
    date: str = Field(
        min_length=1,
        max_length=40,
        description="Birthday date label (e.g., '29 Nov' or '13 December').",
    )


class DocxTextRun(StrictBaseModel):
    """Single formatted run extracted from `.docx` XML with resolved bold state."""

    text: str = Field(description="Run text content.")
    is_bold: bool = Field(
        description=(
            "Effective bold state resolved across explicit <w:b>, character style "
            "<w:rStyle> (e.g., StrongEmphasis), and paragraph style inheritance."
        )
    )
    is_italic: bool = Field(default=False, description="Effective italic state.")
    character_style: str | None = Field(
        default=None, description="Resolved Word character style ID if any."
    )


class DocxParagraph(StrictBaseModel):
    """Structured paragraph extracted from an Order of Service `.docx` file."""

    index: int = Field(ge=0, description="Zero-based paragraph index in document body.")
    style_name: str = Field(default="Normal", description="Paragraph style name.")
    full_text: str = Field(description="Concatenated plain text of the paragraph.")
    runs: list[DocxTextRun] = Field(
        default_factory=list,
        description="Formatted runs preserving Host (non-bold) vs. Congregation (bold).",
    )
    has_bold_speech: bool = Field(
        default=False,
        description="True if non-whitespace bold runs exist in this paragraph.",
    )


class HymnReference(StrictBaseModel):
    """Structured hymn or worship song reference extracted from the Order of Service."""

    hymnbook: str | None = Field(
        default=None,
        description="Hymnbook prefix if present (e.g., 'R&S', 'SSB', 'MP', 'SB').",
    )
    number: str | None = Field(
        default=None, description="Hymn number string (e.g., '67', '126')."
    )
    title: str = Field(min_length=1, description="Song or hymn title.")
    inline_lyrics: list[str] = Field(
        default_factory=list,
        description="Inline stanza lines if lyrics were embedded directly in the .docx.",
    )
    position_index: int = Field(
        default=0,
        ge=0,
        description="Order index where this hymn appears in the service sequence.",
    )

    @property
    def display_code(self) -> str:
        if self.hymnbook and self.number:
            return f"{self.hymnbook} {self.number}"
        return self.number or ""


class ScriptureReference(StrictBaseModel):
    """Structured Bible passage reference discovered in the Order of Service."""

    reference: str = Field(
        min_length=2,
        description="Canonical scripture reference (e.g., 'Mark 13:24-37', 'Psalm 80:1-7, 17-19').",
    )
    kind: Literal["psalm", "canticle", "reading"] = Field(
        default="reading",
        description="Determines formatting: Psalms/canticles render Blue Bold; readings render Black + closing response.",
    )
    read_together: bool = Field(
        default=False,
        description="True when the congregation reads the passage together (Blue Bold 40 pt).",
    )
    label: str | None = Field(
        default=None,
        description="Optional liturgical label (e.g., \"Mary's Song\").",
    )


class ParseOrderOfServiceInput(StrictBaseModel):
    """Input schema for ``parse_order_of_service_docx``."""

    docx_path: str = Field(
        min_length=1,
        description="Path to the uploaded or local `.docx` Order of Service file.",
    )


class ParseOrderOfServiceOutput(StrictBaseModel):
    """Output schema for ``parse_order_of_service_docx``."""

    status: Literal["success"] = "success"
    source_filename: str = Field(description="Sanitized basename of the parsed `.docx`.")
    paragraph_count: int = Field(ge=0)
    has_communion: bool = Field(
        description=(
            "True iff the Order of Service mentions Communion, Holy Communion, "
            "Lord's Supper, Eucharist, or Breaking of Bread (governs Slides 23-27 & 29)."
        )
    )
    communion_evidence: list[str] = Field(
        default_factory=list,
        description="Exact matched snippets explaining why Communion was detected.",
    )
    detected_sermon_title: str | None = Field(
        default=None, description="Sermon title extracted if explicitly labeled."
    )
    detected_hymns: list[HymnReference] = Field(
        default_factory=list,
        description="Ordered list of hymns/songs found in the document.",
    )
    detected_scriptures: list[ScriptureReference] = Field(
        default_factory=list,
        description="Ordered list of Psalms, canticles, and Bible readings found.",
    )
    paragraphs: list[DocxParagraph] = Field(
        default_factory=list,
        description="All non-empty paragraphs with resolved bold/italic runs.",
    )


class FetchScriptureInput(StrictBaseModel):
    """Input schema for ``fetch_biblegateway_nrsva_passage``."""

    reference: str = Field(
        min_length=2,
        max_length=120,
        description=(
            "Bible passage reference to retrieve (e.g., 'Psalm 80:1-7, 17-19', "
            "'Isaiah 61:1-4, 8-11', 'Mark 13:24-37')."
        ),
    )
    version: Literal["NRSVA"] = Field(
        default="NRSVA",
        description="Strictly enforced BibleGateway translation: New Revised Standard Version, Anglicised.",
    )
    allow_live_fetch: bool = Field(
        default=True,
        description="When True, falls back to live HTTPS BibleGateway lookup if not in local cache.",
    )


class ScriptureVerse(StrictBaseModel):
    """Individual verse returned by BibleGateway NRSVA lookup."""

    verse_number: str = Field(description="Verse number rendered as superscript on slides.")
    text: str = Field(min_length=1, description="Clean verse text stripped of footnotes.")


class FetchScriptureOutput(StrictBaseModel):
    """Output schema for ``fetch_biblegateway_nrsva_passage``."""

    status: Literal["success"] = "success"
    reference: str = Field(description="Normalized Bible passage reference.")
    version: Literal["NRSVA"] = "NRSVA"
    version_full_name: str = "New Revised Standard Version, Anglicised"
    source_url: str = Field(description="Canonical BibleGateway URL for provenance.")
    served_from_cache: bool = Field(default=False)
    verses: list[ScriptureVerse] = Field(min_length=1)


class SearchSongLyricsInput(StrictBaseModel):
    """Input schema for ``search_worship_song_lyrics``."""

    title: str = Field(min_length=1, max_length=180, description="Hymn or song title.")
    hymnbook: str | None = Field(
        default=None, description="Optional hymnbook code (e.g., 'R&S', 'SSB', 'MP')."
    )
    number: str | None = Field(default=None, description="Optional hymn number.")
    inline_lyrics: list[str] = Field(
        default_factory=list,
        description="Optional inline lyrics already provided inside the .docx.",
    )
    library_dir: str | None = Field(
        default=None,
        description=(
            "Optional local directory containing hymn text files. When omitted, "
            "automatically falls back to public internet hymn search."
        ),
    )
    allow_web_fallback: bool = Field(
        default=True,
        description="If True, searches public internet hymn repositories when not in library.",
    )


class SearchSongLyricsOutput(StrictBaseModel):
    """Output schema for ``search_worship_song_lyrics``."""

    status: Literal["success"] = "success"
    title: str = Field(description="Resolved hymn or song title.")
    hymn_code: str = Field(
        default="", description="Formatted hymnbook + number (e.g., 'R&S 67')."
    )
    source_tier: SongSourceTier = Field(
        description="Tier that resolved the lyrics (inline, local/Drive library, web search, or TODO)."
    )
    source_url: str | None = Field(
        default=None, description="Public web URL when resolved via internet fallback."
    )
    stanzas: list[list[str]] = Field(
        default_factory=list,
        description="Paginated stanzas (each stanza is a list of lines fitting a 40 pt slide).",
    )
    needs_manual_lyrics: bool = Field(
        default=False,
        description="True when lyrics could not be found and a TODO slide was inserted.",
    )
    warning: str | None = Field(default=None)


class StyledRunSpec(StrictBaseModel):
    """Single formatted text run on a planned Google Slide."""

    text: str = Field(description="Text content to render.")
    color_hex: str = Field(
        default=HOST_TEXT_HEX,
        description="Hex color (#000000 Host, #0000FF Congregation, #FFFFFF on The Grace).",
    )
    bold: bool = Field(default=False)
    italic: bool = Field(default=False)
    superscript: bool = Field(default=False, description="True for scripture verse numbers.")
    font_size_pt: int = Field(
        default=TARGET_BODY_FONT_PT,
        ge=20,
        le=72,
        description="Font size in points (>= 36 pt for body text, target 40 pt).",
    )
    font_family: str = Field(default=DEFAULT_FONT_FAMILY)
    speaker: SpeakerRole = Field(default=SpeakerRole.HOST)

    @field_validator("color_hex")
    @classmethod
    def _validate_hex(cls, value: str) -> str:
        v = value.strip().upper()
        if len(v) != 7 or not v.startswith("#"):
            raise ValueError(f"Invalid hex color '{value}'; expected format '#RRGGBB'.")
        int(v[1:], 16)
        return v


class SlideSpec(StrictBaseModel):
    """Blueprint for a single slide in the generated worship Google Slides deck."""

    slide_id: str = Field(min_length=1, description="Unique logical ID for batchUpdate.")
    template_slide_number: int | None = Field(
        default=None,
        ge=1,
        le=32,
        description="Source slide number in the 32-slide Worship Template if mapped.",
    )
    section_type: Literal[
        "hymns_index",
        "welcome",
        "greetings",
        "call_to_worship",
        "song_title",
        "song_lyrics",
        "prayer",
        "assurance",
        "peace_or_candle",
        "congregation_prayers",
        "psalm_or_canticle",
        "notices",
        "word_divider",
        "scripture_reading",
        "sermon",
        "interlude",
        "intercession",
        "offertory",
        "giving",
        "communion",
        "lords_prayer",
        "benediction",
        "the_grace",
        "celebrations",
    ]
    title: str = Field(default="", description="Slide header or section title.")
    subtitle: str | None = Field(
        default=None,
        description="Optional subtitle (e.g., 'Read By [READER]' at 22 pt or hymn code at 36 pt).",
    )
    background_hex: str = Field(
        default=DEFAULT_BG_HEX,
        description="#FFFFFF for all slides except The Grace (#7030A0).",
    )
    body_runs: list[StyledRunSpec] = Field(
        default_factory=list,
        description="Ordered formatted text runs forming the slide body.",
    )
    speaker_notes: str | None = Field(
        default=None,
        description="Speaker notes (used for Birthdays on Slide 19 & Slide 32).",
    )
    scripture_version: str | None = Field(
        default=None,
        description="Set to 'NRSVA' on all Psalm/Canticle and Scripture slides.",
    )


class SlideDeckSpec(StrictBaseModel):
    """Complete structured plan for a weekly church worship Google Slides deck."""

    deck_title: str = Field(
        min_length=3, description="Google Slides title, e.g. '[Worship] 29/11/26'."
    )
    service_date: str = Field(description="Service date string (DD/MM/YY).")
    has_communion: bool = Field(
        description="Controls conditional retention of Template Slides 23-27 & 29."
    )
    birthdays: list[BirthdayEntry] = Field(
        default_factory=list,
        description="Populates Slide 19 notes and conditionally retains Slide 32.",
    )
    bible_reader: str = Field(
        default="[READER TBD]", description="Name displayed in 'Read By ...' subtitles."
    )
    notices: list[str] = Field(
        default_factory=list, description="Notices rendered on Slide 13."
    )
    hymn_summary_lines: list[str] = Field(
        default_factory=list, description="Lines populated on Slide 2 ('Hymns for today')."
    )
    deleted_template_slides: list[int] = Field(
        default_factory=list,
        description="1-based template slides deleted via batchUpdate (always includes Slide 1).",
    )
    slides: list[SlideSpec] = Field(min_length=1)
    follow_up_warnings: list[str] = Field(
        default_factory=list,
        description="Actionable items for the human operator (e.g., missing lyrics, reader TBD).",
    )


class ComplianceIssue(StrictBaseModel):
    """Single defect identified by ``validate_slide_deck_compliance``."""

    severity: Literal["error", "warning"]
    slide_id: str
    rule_code: str
    detail: str
    fix_suggestion: str


class ComplianceReportOutput(StrictBaseModel):
    """Output schema for ``validate_slide_deck_compliance``."""

    status: Literal["passed", "failed"]
    passed: bool
    checked_slide_count: int = Field(ge=0)
    error_count: int = Field(ge=0)
    warning_count: int = Field(ge=0)
    issues: list[ComplianceIssue] = Field(default_factory=list)


class CompiledSlidesPlanOutput(StrictBaseModel):
    """Output schema for ``compile_google_slides_batch_requests``."""

    status: Literal["success"] = "success"
    deck_title: str
    destination: str = "My Drive root (user home directory)"
    total_slides: int = Field(ge=1)
    deleted_template_slides: list[int]
    communion_included: bool
    birthdays_included: bool
    batch_request_count: int = Field(ge=1)
    batch_requests: list[dict[str, Any]] = Field(
        description="Google Slides API v1 presentations.batchUpdate request objects."
    )
    follow_up_warnings: list[str] = Field(default_factory=list)


class CreateGoogleSlidesInput(StrictBaseModel):
    """Input schema for HITL-gated ``create_worship_google_slides_deck``."""

    deck_spec: SlideDeckSpec = Field(description="Validated worship slide deck specification.")
    compiled_plan: CompiledSlidesPlanOutput = Field(
        description="Compiled Google Slides API batchUpdate plan."
    )
    template_slides_url: str | None = Field(
        default=None,
        description=(
            "Optional live Google Slides template URL. When omitted, imports the "
            "bundled sanitized template (`templates/worship_template_sanitized.pptx`)."
        ),
    )
    human_approved: bool = Field(
        default=False,
        description="Must be True (or confirmed via ADK ToolConfirmation) before writing to Drive.",
    )


class CreateGoogleSlidesOutput(StrictBaseModel):
    """Output schema for ``create_worship_google_slides_deck``."""

    status: Literal["created", "pending_confirmation"]
    presentation_id: str | None = None
    presentation_url: str | None = None
    deck_title: str
    destination: str = "My Drive root (user home directory)"
    template_source: str
    dry_run: bool = False
    applied_request_count: int = 0
    communion_included: bool = False
    birthdays_included: bool = False
    follow_up_warnings: list[str] = Field(default_factory=list)
    confirmation_prompt: str | None = Field(
        default=None,
        description="Populated when paused at the Human-in-the-Loop confirmation gate.",
    )
    next_step_instructions: str = Field(
        default=(
            "Open the Google Slides link in your My Drive home directory, review "
            "any follow-up items, and copy/move it into the church Shared Drive."
        )
    )
