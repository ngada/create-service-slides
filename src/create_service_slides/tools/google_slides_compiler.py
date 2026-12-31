"""Deterministic slide deck planner and Google Slides API batchUpdate compiler.

Converts a parsed Order of Service, fetched NRSVA scriptures, resolved songs,
birthdays, reader name, and notices into:
1. A schema-validated, auto-paginated ``SlideDeckSpec`` honoring every rule
   in the 32-slide Worship Template.
2. Exact Google Slides API v1 ``presentations.batchUpdate`` requests (including
   ``deleteObject`` for omitted template slides, ``createSlide`` / ``insertText``
   / ``updateTextStyle`` with RGB ``#0000FF`` / ``#000000`` and superscript
   verse numbers, and speaker notes updates for Birthdays).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from create_service_slides.config.settings import get_settings
from create_service_slides.observability.tracing import start_span
from create_service_slides.schemas import (
    BIRTHDAYS_SLIDE_NUMBER,
    COMMUNION_SLIDE_NUMBERS,
    CONGREGATION_TEXT_HEX,
    DEFAULT_BG_HEX,
    DEFAULT_FONT_FAMILY,
    GUIDE_SLIDE_NUMBER,
    HOST_TEXT_HEX,
    INTERCESSION_SLIDE_NUMBER,
    TARGET_BODY_FONT_PT,
    THE_GRACE_BG_HEX,
    THE_GRACE_SLIDE_NUMBER,
    THE_GRACE_TEXT_HEX,
    THE_LORDS_PRAYER_SLIDE_NUMBER,
    BirthdayEntry,
    CompiledSlidesPlanOutput,
    DocxParagraph,
    FetchScriptureOutput,
    ParseOrderOfServiceOutput,
    SearchSongLyricsOutput,
    SlideDeckSpec,
    SlideSpec,
    SpeakerRole,
    StyledRunSpec,
    ToolErrorResponse,
)

_MAX_LITURGY_CHARS_PER_SLIDE = 290
_MAX_SCRIPTURE_CHARS_PER_SLIDE = 295

_STRUCTURAL_HEADER_RE = re.compile(
    r"(?i)^(?:"
    r"call\s+to\s+worship|opening\s+prayer|prayer\s+of\s+(?:approach|adoration|confession|dedication)|"
    r"words?\s+of\s+assurance|assurance(?:\s+of\s+pardon)?|the\s+lord['’]s\s+prayer|"
    r"notices?|intercessory\s+prayers?|prayers?\s+of\s+intercession|"
    r"offertory(?:\s*[/&]\s*dedication)?|offertory\s+and\s+dedication|"
    r"(?:\d+\.\s*)?benediction|commission\s*&\s*blessing|"
    r"prelude\s+and\s+entry\s+of\s+the\s+bible|welcome|"
    r"lighting\s+of\s+the.*candle.*|advent\s+candle.*|candle\s*-?\s*\d+.*|"
    r"reader\s+(?:one|two|\d+)\s*:?|congregation\s*:?|host\s*:?|leader\s*:?|"
    r"(?:closing\s+)?(?:hymns?/songs?|hymn|song|chorus|verse\s*\d+)\s*[:\-–]?.*|"
    r"psalm\s+reading\s*:?.*|mary['’]s\s+song\s*:?.*|scripture\s+readings?\s*:?.*|"
    r"bible\s+readings?\s*:?.*|sermon\s*[:\-–]?.*|holy\s+communion|communion|"
    r"light\s+the\s+.*candle.*"
    r")$"
)

# Exact liturgical text of Template Slides 23-27 & 29 for Communion Sundays
_COMMUNION_TEMPLATE_SLIDES: tuple[tuple[int, str, list[tuple[str, SpeakerRole]]], ...] = (
    (23, "Holy Communion", []),
    (
        24,
        "Holy Communion",
        [
            ("INVITATION\n", SpeakerRole.HOST),
            ("INSTITUTION NARRATIVE, THANKSGIVING\n", SpeakerRole.HOST),
            ("SHARING OF BREAD AND WINE", SpeakerRole.HOST),
        ],
    ),
    (
        25,
        "Holy Communion",
        [
            ("Lift up your hearts.\n", SpeakerRole.HOST),
            ("We lift them to the Lord.\n", SpeakerRole.CONGREGATION),
            ("Let us give thanks to the Lord our God.\n", SpeakerRole.HOST),
            ("It is right to give our thanks and praise.\n", SpeakerRole.CONGREGATION),
            (
                "Therefore with all your people in heaven and on earth we sing the triumphant hymn of your glory.",
                SpeakerRole.HOST,
            ),
        ],
    ),
    (
        26,
        "Holy Communion",
        [
            ("Holy, holy, holy Lord,\n", SpeakerRole.CONGREGATION),
            ("God of power and might,\n", SpeakerRole.CONGREGATION),
            ("heaven and earth are full of your glory.\n", SpeakerRole.CONGREGATION),
            ("Hosanna in the highest.\n", SpeakerRole.CONGREGATION),
            ("Blessed is he who comes in the name of the Lord.\n", SpeakerRole.HOST),
            ("Hosanna in the highest.", SpeakerRole.CONGREGATION),
        ],
    ),
    (
        27,
        "Holy Communion",
        [
            ("Let us proclaim the mystery of faith:\n", SpeakerRole.HOST),
            ("Christ has died.\n", SpeakerRole.CONGREGATION),
            ("Christ is risen.\n", SpeakerRole.CONGREGATION),
            ("Christ will come again.\n", SpeakerRole.CONGREGATION),
            ("The peace of the Lord be always with you.\n", SpeakerRole.HOST),
            ("Peace be with you.", SpeakerRole.CONGREGATION),
        ],
    ),
    (
        29,
        "Holy Communion",
        [
            ("INVITATION\n", SpeakerRole.HOST),
            ("INSTITUTION NARRATIVE, THANKSGIVING\n", SpeakerRole.HOST),
            ("SHARING OF BREAD AND WINE", SpeakerRole.HOST),
        ],
    ),
)


def _hex_to_slides_rgb(hex_color: str) -> dict[str, float]:
    """Convert `#RRGGBB` to Google Slides API normalized `{red, green, blue}` floats."""
    cleaned = hex_color.lstrip("#")
    r = int(cleaned[0:2], 16) / 255.0
    g = int(cleaned[2:4], 16) / 255.0
    b = int(cleaned[4:6], 16) / 255.0
    rgb: dict[str, float] = {}
    if r > 0:
        rgb["red"] = round(r, 4)
    if g > 0:
        rgb["green"] = round(g, 4)
    if b > 0:
        rgb["blue"] = round(b, 4)
    return rgb


def _make_run(
    text: str,
    *,
    speaker: SpeakerRole = SpeakerRole.HOST,
    font_size_pt: int = TARGET_BODY_FONT_PT,
    superscript: bool = False,
    color_override: str | None = None,
    bold_override: bool | None = None,
) -> StyledRunSpec:
    is_cong = speaker == SpeakerRole.CONGREGATION
    color = color_override or (CONGREGATION_TEXT_HEX if is_cong else HOST_TEXT_HEX)
    bold = bold_override if bold_override is not None else is_cong
    return StyledRunSpec(
        text=text,
        color_hex=color,
        bold=bold,
        superscript=superscript,
        font_size_pt=font_size_pt,
        font_family=DEFAULT_FONT_FAMILY,
        speaker=speaker,
    )


def _is_structural_line(text: str) -> bool:
    stripped = text.strip()
    if not stripped or stripped.startswith("---"):
        return True
    return bool(_STRUCTURAL_HEADER_RE.match(stripped))


def _runs_from_docx_paragraph(
    para: DocxParagraph, *, force_congregation: bool = False
) -> list[StyledRunSpec]:
    """Convert a parsed `.docx` paragraph into styled Host/Congregation runs."""
    styled: list[StyledRunSpec] = []
    for run in para.runs:
        raw = run.text
        if not raw.strip():
            # Keep single newline / space separators without turning whitespace bold blue
            if styled and ("\n" in raw or " " in raw):
                styled.append(
                    _make_run("\n" if "\n" in raw else " ", speaker=SpeakerRole.HOST)
                )
            continue

        # Strip leading structural header lines embedded in the same paragraph
        lines = raw.split("\n")
        kept_lines: list[str] = []
        for ln in lines:
            if _is_structural_line(ln):
                continue
            kept_lines.append(ln)
        cleaned = "\n".join(kept_lines).strip()
        if not cleaned:
            continue

        # Stage directions in italics (e.g., "*Light the candle*") are omitted from spoken slide body
        if run.is_italic and cleaned.lower().startswith(("- light ", "light the ")):
            continue

        speaker = (
            SpeakerRole.CONGREGATION
            if (force_congregation or run.is_bold)
            else SpeakerRole.HOST
        )
        styled.append(_make_run(cleaned + "\n", speaker=speaker))
    return styled


def _paginate_runs(
    runs: list[StyledRunSpec], *, max_chars: int = _MAX_LITURGY_CHARS_PER_SLIDE
) -> list[list[StyledRunSpec]]:
    """Split styled runs into slide-sized chunks without exceeding 40 pt char limits."""
    pages: list[list[StyledRunSpec]] = []
    current: list[StyledRunSpec] = []
    current_len = 0

    for run in runs:
        # Break oversized single runs cleanly at sentence boundaries
        segments = [run.text]
        if len(run.text) > max_chars:
            sentences = re.split(r"(?<=[.!?])\s+", run.text.strip())
            segments = [s + "\n" for s in sentences if s.strip()]

        for seg in segments:
            if current and current_len + len(seg) > max_chars:
                pages.append(current)
                current = []
                current_len = 0
            current.append(run.model_copy(update={"text": seg}))
            current_len += len(seg)

    if current:
        pages.append(current)
    return pages


def _paginate_scripture_slides(
    *,
    passage: FetchScriptureOutput,
    is_psalm_or_canticle: bool,
    title_label: str | None,
    reader_name: str,
    slide_prefix: str,
) -> list[SlideSpec]:
    """Paginate NRSVA verses into 40 pt slides with superscript verse numbers."""
    speaker = SpeakerRole.CONGREGATION if is_psalm_or_canticle else SpeakerRole.HOST
    section_type = "psalm_or_canticle" if is_psalm_or_canticle else "scripture_reading"
    slide_title = f"{title_label}: {passage.reference}" if title_label else passage.reference
    subtitle = None if is_psalm_or_canticle else f"Read By {reader_name}"

    pages: list[list[StyledRunSpec]] = []
    current: list[StyledRunSpec] = []
    current_chars = 0

    for verse in passage.verses:
        v_cost = len(verse.verse_number) + len(verse.text) + 2
        if current and current_chars + v_cost > _MAX_SCRIPTURE_CHARS_PER_SLIDE:
            pages.append(current)
            current = []
            current_chars = 0
        current.append(
            _make_run(verse.verse_number, speaker=speaker, superscript=True)
        )
        current.append(_make_run(f" {verse.text}\n", speaker=speaker))
        current_chars += v_cost

    if current:
        pages.append(current)

    # Append standard closing liturgy on final slide of Bible readings (matching Template Slide 16)
    if not is_psalm_or_canticle and pages:
        closing_runs = [
            _make_run("This is the word of the Lord.\n", speaker=SpeakerRole.HOST, font_size_pt=39),
            _make_run("Thanks be to God.", speaker=SpeakerRole.CONGREGATION, font_size_pt=39),
        ]
        last_len = sum(len(r.text) for r in pages[-1])
        if last_len + 60 <= _MAX_SCRIPTURE_CHARS_PER_SLIDE + 40:
            pages[-1].extend(closing_runs)
        else:
            pages.append(closing_runs)

    slides: list[SlideSpec] = []
    for idx, page_runs in enumerate(pages, 1):
        slides.append(
            SlideSpec(
                slide_id=f"{slide_prefix}_{idx}",
                template_slide_number=12 if is_psalm_or_canticle else (16 if idx == len(pages) else 15),
                section_type=section_type,  # type: ignore[arg-type]
                title=slide_title,
                subtitle=subtitle,
                background_hex=DEFAULT_BG_HEX,
                body_runs=page_runs,
                scripture_version="NRSVA",
            )
        )
    return slides


def build_slide_deck_spec(
    *,
    parsed_oos: ParseOrderOfServiceOutput,
    service_date: str,
    scriptures_by_ref: dict[str, FetchScriptureOutput],
    songs_by_title: dict[str, SearchSongLyricsOutput],
    birthdays: list[BirthdayEntry] | None = None,
    bible_reader: str | None = None,
    notices: list[str] | None = None,
    church_display_name: str = "Riverside Community Church",
) -> SlideDeckSpec:
    """Assemble a complete, compliant ``SlideDeckSpec`` from intake & enrichment outputs."""
    birthday_list = birthdays or []
    reader = (bible_reader or "").strip() or "[READER TBD]"
    notice_list = [n.strip() for n in (notices or []) if n.strip()]
    follow_ups: list[str] = []

    if reader == "[READER TBD]":
        follow_ups.append("Bible reader name not provided yet (marked '[READER TBD]').")
    if not notice_list:
        follow_ups.append("Weekly notices not provided yet (marked '[Notices TBD]').")

    # Deleted template slides: always Slide 1 (Guide); Slides 23-27 & 29 iff no Communion; Slide 32 iff no Birthdays
    deleted_slides: list[int] = [GUIDE_SLIDE_NUMBER]
    if not parsed_oos.has_communion:
        deleted_slides.extend(COMMUNION_SLIDE_NUMBERS)
    if not birthday_list:
        deleted_slides.append(BIRTHDAYS_SLIDE_NUMBER)
    deleted_slides = sorted(set(deleted_slides))

    hymn_summary_lines: list[str] = []
    for hymn in parsed_oos.detected_hymns:
        code = hymn.display_code
        hymn_summary_lines.append(f"{code}    {hymn.title}".strip())

    slides: list[SlideSpec] = []

    # Slide 2: Hymns for today
    hymn_index_runs = [
        _make_run("Hymns for today\n", speaker=SpeakerRole.HOST, font_size_pt=36, bold_override=True)
    ]
    for line in hymn_summary_lines or ["[No hymns listed in Order of Service]"]:
        hymn_index_runs.append(_make_run(line + "\n", speaker=SpeakerRole.HOST, font_size_pt=36))
    slides.append(
        SlideSpec(
            slide_id="hymns_for_today",
            template_slide_number=2,
            section_type="hymns_index",
            title="Hymns for today",
            body_runs=hymn_index_runs,
        )
    )

    # Slide 3 & 4: Welcome cover + Greetings
    slides.append(
        SlideSpec(
            slide_id="welcome_cover",
            template_slide_number=3,
            section_type="welcome",
            title=f"Welcome to {church_display_name} Service",
            subtitle="The service will begin shortly",
        )
    )
    slides.append(
        SlideSpec(
            slide_id="greetings_and_welcome",
            template_slide_number=4,
            section_type="greetings",
            title="Greetings and Welcome",
        )
    )

    # Classify liturgy paragraphs into buckets while preserving responsive formatting
    liturgy_runs_by_section: dict[str, list[StyledRunSpec]] = {
        "call_to_worship": [],
        "opening_and_confession": [],
        "assurance": [],
        "candle": [],
        "offertory": [],
        "benediction": [],
    }
    current_bucket = "call_to_worship"
    lords_prayer_early = False
    seen_late_section = False

    for para in parsed_oos.paragraphs:
        first_line = para.full_text.splitlines()[0].strip().lower()
        if "call to worship" in first_line:
            current_bucket = "call_to_worship"
        elif any(k in first_line for k in ("opening prayer", "prayer of approach", "prayer of adoration", "prayer of confession")):
            current_bucket = "opening_and_confession"
        elif "assurance" in first_line:
            current_bucket = "assurance"
        elif "candle" in first_line or "reader one" in first_line:
            current_bucket = "candle"
        elif first_line.startswith(("the lord's prayer", "the lord’s prayer", "lord's prayer", "lord’s prayer")):
            if not seen_late_section:
                lords_prayer_early = True
            continue
        elif any(k in first_line for k in ("notices", "bible reading", "scripture reading", "sermon", "communion")):
            seen_late_section = True
            continue
        elif "offertory" in first_line:
            seen_late_section = True
            current_bucket = "offertory"
        elif "benediction" in first_line or "blessing" in first_line:
            seen_late_section = True
            current_bucket = "benediction"
        elif any(k in first_line for k in ("hymn", "song", "psalm", "intercess", "mary")):
            continue

        force_cong = first_line.startswith("congregation")
        runs = _runs_from_docx_paragraph(para, force_congregation=force_cong)
        if runs:
            liturgy_runs_by_section[current_bucket].extend(runs)

    # Call to Worship (Slides 5-6)
    slides.append(
        SlideSpec(
            slide_id="call_to_worship_title",
            template_slide_number=5,
            section_type="call_to_worship",
            title="Call to Worship",
        )
    )
    for idx, page in enumerate(_paginate_runs(liturgy_runs_by_section["call_to_worship"]), 1):
        slides.append(
            SlideSpec(
                slide_id=f"call_to_worship_body_{idx}",
                template_slide_number=6,
                section_type="call_to_worship",
                title="Call to Worship",
                body_runs=page,
            )
        )

    # Opening / Adoration & Confession Prayers (Slide 8)
    slides.append(
        SlideSpec(
            slide_id="prayer_adoration_confession_title",
            template_slide_number=8,
            section_type="prayer",
            title="Prayer of Adoration & Confession",
        )
    )
    for idx, page in enumerate(_paginate_runs(liturgy_runs_by_section["opening_and_confession"]), 1):
        slides.append(
            SlideSpec(
                slide_id=f"prayer_adoration_confession_{idx}",
                template_slide_number=8,
                section_type="prayer",
                title="Prayer of Adoration & Confession",
                body_runs=page,
            )
        )

    # Assurance of Pardon (Slide 9)
    assurance_pages = _paginate_runs(liturgy_runs_by_section["assurance"])
    if assurance_pages:
        for idx, page in enumerate(assurance_pages, 1):
            slides.append(
                SlideSpec(
                    slide_id=f"assurance_of_pardon_{idx}",
                    template_slide_number=9,
                    section_type="assurance",
                    title="Assurance of Pardon",
                    body_runs=page,
                )
            )
    else:
        slides.append(
            SlideSpec(
                slide_id="assurance_of_pardon_1",
                template_slide_number=9,
                section_type="assurance",
                title="Assurance of Pardon",
            )
        )

    # Early Lord's Prayer placement if placed right after Assurance in the .docx
    if lords_prayer_early:
        slides.append(
            SlideSpec(
                slide_id="lords_prayer_early",
                template_slide_number=THE_LORDS_PRAYER_SLIDE_NUMBER,
                section_type="lords_prayer",
                title="The Lord’s Prayer",
            )
        )

    # Sharing of Peace / Advent Candle Lighting (Slide 10)
    candle_pages = _paginate_runs(liturgy_runs_by_section["candle"])
    slides.append(
        SlideSpec(
            slide_id="peace_candle_title",
            template_slide_number=10,
            section_type="peace_or_candle",
            title="Sharing of Christ’s Peace",
            subtitle="Lighting a Candle of Peace",
        )
    )
    for idx, page in enumerate(candle_pages, 1):
        slides.append(
            SlideSpec(
                slide_id=f"peace_candle_body_{idx}",
                template_slide_number=10,
                section_type="peace_or_candle",
                title="Lighting the Candle",
                body_runs=page,
            )
        )

    # Hymns & Worship Songs (Slide 7 title + 40 pt lyrics slides)
    for h_idx, hymn in enumerate(parsed_oos.detected_hymns, 1):
        resolved = songs_by_title.get(hymn.title)
        slides.append(
            SlideSpec(
                slide_id=f"song_{h_idx}_title",
                template_slide_number=7,
                section_type="song_title",
                title="Song",
                subtitle=f"{hymn.title}\n{hymn.display_code}".strip(),
            )
        )
        if resolved is not None:
            if resolved.warning:
                follow_ups.append(resolved.warning)
            for s_idx, stanza in enumerate(resolved.stanzas, 1):
                slides.append(
                    SlideSpec(
                        slide_id=f"song_{h_idx}_stanza_{s_idx}",
                        template_slide_number=7,
                        section_type="song_lyrics",
                        title=resolved.title,
                        body_runs=[
                            _make_run("\n".join(stanza), speaker=SpeakerRole.HOST)
                        ],
                    )
                )

    # Psalm / Canticle (Slide 12)
    psalms = [s for s in parsed_oos.detected_scriptures if s.kind in {"psalm", "canticle"}]
    readings = [s for s in parsed_oos.detected_scriptures if s.kind == "reading"]

    for p_idx, psalm_ref in enumerate(psalms, 1):
        passage = scriptures_by_ref.get(psalm_ref.reference)
        if passage is not None:
            slides.extend(
                _paginate_scripture_slides(
                    passage=passage,
                    is_psalm_or_canticle=True,
                    title_label=psalm_ref.label,
                    reader_name=reader,
                    slide_prefix=f"psalm_{p_idx}",
                )
            )

    # Notices (Slide 13)
    notices_runs = [
        _make_run(f"• {item}\n", speaker=SpeakerRole.HOST, font_size_pt=36)
        for item in (notice_list or ["[Notices TBD]"])
    ]
    slides.append(
        SlideSpec(
            slide_id="notices",
            template_slide_number=13,
            section_type="notices",
            title="Notices",
            body_runs=notices_runs,
        )
    )

    # Listening for God's Word + Bible Reading(s) (Slides 14-16)
    slides.append(
        SlideSpec(
            slide_id="listening_for_gods_word",
            template_slide_number=14,
            section_type="word_divider",
            title="Listening for God’s Word",
        )
    )
    for r_idx, reading_ref in enumerate(readings, 1):
        passage = scriptures_by_ref.get(reading_ref.reference)
        if passage is not None:
            slides.extend(
                _paginate_scripture_slides(
                    passage=passage,
                    is_psalm_or_canticle=False,
                    title_label=None,
                    reader_name=reader,
                    slide_prefix=f"reading_{r_idx}",
                )
            )

    # Sermon (Slide 17)
    sermon_title = parsed_oos.detected_sermon_title or "[Sermon Title]"
    slides.append(
        SlideSpec(
            slide_id="sermon_title",
            template_slide_number=17,
            section_type="sermon",
            title=f'Sermon: “{sermon_title}”',
        )
    )

    # Prayers of Intercession (Slide 19) with Birthdays speaker notes!
    birthday_notes: str | None = None
    if birthday_list:
        lines = ["Birthdays:"] + [f"- {b.name} ({b.date})" for b in birthday_list]
        birthday_notes = "\n".join(lines)

    slides.append(
        SlideSpec(
            slide_id="prayers_of_intercession",
            template_slide_number=INTERCESSION_SLIDE_NUMBER,
            section_type="intercession",
            title="Prayers of Intercession",
            speaker_notes=birthday_notes,
        )
    )

    # Offertory & Dedication + Giving + Offertory Prayer (Slides 20-22)
    slides.append(
        SlideSpec(
            slide_id="offertory_dedication",
            template_slide_number=20,
            section_type="offertory",
            title="Offertory & Dedication",
        )
    )
    slides.append(
        SlideSpec(
            slide_id="church_giving_details",
            template_slide_number=21,
            section_type="giving",
            title="Church Giving Details",
        )
    )
    offertory_pages = _paginate_runs(liturgy_runs_by_section["offertory"])
    if offertory_pages:
        for idx, page in enumerate(offertory_pages, 1):
            slides.append(
                SlideSpec(
                    slide_id=f"offertory_prayer_{idx}",
                    template_slide_number=22,
                    section_type="offertory",
                    title="Offertory Prayer",
                    body_runs=page,
                )
            )
    else:
        slides.append(
            SlideSpec(
                slide_id="offertory_prayer_1",
                template_slide_number=22,
                section_type="offertory",
                title="Offertory Prayer",
            )
        )

    # Conditional Holy Communion Slides 23-27, The Lord's Prayer (28), and intentional return Slide 29!
    if parsed_oos.has_communion:
        for t_num, title, pairs in _COMMUNION_TEMPLATE_SLIDES:
            if t_num == 29 and not lords_prayer_early:
                slides.append(
                    SlideSpec(
                        slide_id="lords_prayer_standard",
                        template_slide_number=THE_LORDS_PRAYER_SLIDE_NUMBER,
                        section_type="lords_prayer",
                        title="The Lord’s Prayer",
                    )
                )
            slides.append(
                SlideSpec(
                    slide_id=f"communion_slide_{t_num}",
                    template_slide_number=t_num,
                    section_type="communion",
                    title=title,
                    body_runs=[_make_run(txt, speaker=spk) for txt, spk in pairs],
                )
            )
    elif not lords_prayer_early:
        slides.append(
            SlideSpec(
                slide_id="lords_prayer_standard",
                template_slide_number=THE_LORDS_PRAYER_SLIDE_NUMBER,
                section_type="lords_prayer",
                title="The Lord’s Prayer",
            )
        )

    # Commission & Blessing / Benediction (Slide 30)
    benediction_pages = _paginate_runs(liturgy_runs_by_section["benediction"])
    if benediction_pages:
        for idx, page in enumerate(benediction_pages, 1):
            slides.append(
                SlideSpec(
                    slide_id=f"benediction_{idx}",
                    template_slide_number=30,
                    section_type="benediction",
                    title="Commission & Blessing",
                    body_runs=page,
                )
            )
    else:
        slides.append(
            SlideSpec(
                slide_id="benediction_1",
                template_slide_number=30,
                section_type="benediction",
                title="Commission & Blessing",
            )
        )

    # The Grace (Slide 31 — Purple #7030A0 background, white text)
    slides.append(
        SlideSpec(
            slide_id="the_grace",
            template_slide_number=THE_GRACE_SLIDE_NUMBER,
            section_type="the_grace",
            title="The Grace",
            background_hex=THE_GRACE_BG_HEX,
            body_runs=[
                _make_run(
                    "May the grace of our Lord Jesus Christ, and the love of God, "
                    "and the fellowship of the Holy Spirit be with us all, now and evermore. Amen!",
                    speaker=SpeakerRole.CONGREGATION,
                    font_size_pt=48,
                    color_override=THE_GRACE_TEXT_HEX,
                    bold_override=True,
                )
            ],
        )
    )

    # Celebrations / Happy Birthday (Slide 32 — retained ONLY when birthdays provided)
    if birthday_list:
        slides.append(
            SlideSpec(
                slide_id="celebrations_birthdays",
                template_slide_number=BIRTHDAYS_SLIDE_NUMBER,
                section_type="celebrations",
                title="Celebrations",
                subtitle="Happy Birthday!!!!",
                speaker_notes=birthday_notes,
            )
        )

    return SlideDeckSpec(
        deck_title=f"[Worship] {service_date}",
        service_date=service_date,
        has_communion=parsed_oos.has_communion,
        birthdays=birthday_list,
        bible_reader=reader,
        notices=notice_list,
        hymn_summary_lines=hymn_summary_lines,
        deleted_template_slides=deleted_slides,
        slides=slides,
        follow_up_warnings=follow_ups,
    )


def _load_template_slide_ids(blueprint_path: Path | None = None) -> dict[int, str]:
    path = blueprint_path or get_settings().template_blueprint_json
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {int(item["slide_number"]): str(item["object_id"]) for item in raw.get("slides", [])}
    return {i: f"template_slide_{i}" for i in range(1, 33)}


def compile_google_slides_batch_requests(
    deck_spec: dict[str, Any],
    *,
    blueprint_path: Path | None = None,
) -> dict[str, Any]:
    """Compile a validated ``SlideDeckSpec`` into Google Slides API batchUpdate JSON.

    Generates exact Google Slides API v1 ``presentations.batchUpdate`` requests:
    - ``deleteObject`` calls removing Slide 1 (Guide), Communion Slides 23-27 & 29
      when ``has_communion`` is False, and Slide 32 when no birthdays are provided.
    - ``createSlide`` + ``createShape`` + ``insertText`` + ``updateTextStyle``
      requests applying exact Arial font sizes (>= 36 pt / 40 pt), RGB colors
      (``#0000FF`` bold for Congregation, ``#000000`` for Host, ``#FFFFFF`` on
      ``#7030A0`` for *The Grace*), and ``SUPERSCRIPT`` baseline offsets on
      Bible verse numbers.
    - ``updatePageProperties`` for slide backgrounds and speaker notes text
      updates for Slide 19 and Slide 32 birthdays.

    Args:
        deck_spec: Validated ``SlideDeckSpec`` JSON dictionary.
        blueprint_path: Optional override path to ``template_blueprint.json``.

    Returns:
        JSON-serializable dict matching ``CompiledSlidesPlanOutput`` (or
        ``ToolErrorResponse`` on schema validation failure).
    """
    with start_span("tool.compile_google_slides_batch_requests"):
        try:
            spec = SlideDeckSpec.model_validate(deck_spec)
        except Exception as exc:  # noqa: BLE001
            return ToolErrorResponse(
                error_code="INVALID_DECK_SPEC_FOR_COMPILE",
                message=f"Could not compile Google Slides requests: {exc}",
                recovery_instructions=(
                    "Ensure `deck_spec` passed `validate_slide_deck_compliance` "
                    "and matches the `SlideDeckSpec` schema before compiling."
                ),
            ).model_dump()

        template_ids = _load_template_slide_ids(blueprint_path)
        requests: list[dict[str, Any]] = []

        # 1. Delete excluded template slides (Slide 1 Guide, optional Communion, optional Birthdays)
        for slide_num in spec.deleted_template_slides:
            obj_id = template_ids.get(slide_num, f"template_slide_{slide_num}")
            requests.append({"deleteObject": {"objectId": obj_id}})

        # 2. Emit structured creation & styling requests for every slide in the deck
        for idx, slide in enumerate(spec.slides):
            page_id = f"gen_{slide.slide_id}"
            title_box_id = f"{page_id}_title"
            body_box_id = f"{page_id}_body"

            requests.append(
                {
                    "createSlide": {
                        "objectId": page_id,
                        "insertionIndex": idx,
                        "slideLayoutReference": {"predefinedLayout": "BLANK"},
                    }
                }
            )
            requests.append(
                {
                    "updatePageProperties": {
                        "objectId": page_id,
                        "pageProperties": {
                            "pageBackgroundFill": {
                                "solidFill": {
                                    "color": {
                                        "rgbColor": _hex_to_slides_rgb(
                                            slide.background_hex
                                        )
                                    }
                                }
                            }
                        },
                        "fields": "pageBackgroundFill.solidFill.color",
                    }
                }
            )

            # Title + optional subtitle textbox
            if slide.title or slide.subtitle:
                title_text = slide.title
                if slide.subtitle:
                    title_text = f"{slide.title}\n{slide.subtitle}".strip()
                title_color = (
                    THE_GRACE_TEXT_HEX
                    if slide.section_type == "the_grace"
                    else HOST_TEXT_HEX
                )
                requests.extend(
                    [
                        {
                            "createShape": {
                                "objectId": title_box_id,
                                "shapeType": "TEXT_BOX",
                                "elementProperties": {
                                    "pageObjectId": page_id,
                                    "size": {
                                        "width": {"magnitude": 660, "unit": "PT"},
                                        "height": {"magnitude": 95, "unit": "PT"},
                                    },
                                    "transform": {
                                        "scaleX": 1,
                                        "scaleY": 1,
                                        "translateX": 30,
                                        "translateY": 24,
                                        "unit": "PT",
                                    },
                                },
                            }
                        },
                        {
                            "insertText": {
                                "objectId": title_box_id,
                                "insertionIndex": 0,
                                "text": title_text,
                            }
                        },
                        {
                            "updateTextStyle": {
                                "objectId": title_box_id,
                                "textRange": {"type": "ALL"},
                                "style": {
                                    "fontFamily": DEFAULT_FONT_FAMILY,
                                    "fontSize": {
                                        "magnitude": 44 if slide.section_type != "the_grace" else 58,
                                        "unit": "PT",
                                    },
                                    "bold": True,
                                    "foregroundColor": {
                                        "opaqueColor": {
                                            "rgbColor": _hex_to_slides_rgb(title_color)
                                        }
                                    },
                                },
                                "fields": "fontFamily,fontSize,bold,foregroundColor",
                            }
                        },
                    ]
                )
                # Reader attribution subtitle uses 22 pt matching Template Slides 15-16
                if slide.subtitle and slide.section_type == "scripture_reading":
                    sub_start = len(slide.title) + 1
                    requests.append(
                        {
                            "updateTextStyle": {
                                "objectId": title_box_id,
                                "textRange": {
                                    "type": "FIXED_RANGE",
                                    "startIndex": sub_start,
                                    "endIndex": len(title_text),
                                },
                                "style": {
                                    "fontFamily": DEFAULT_FONT_FAMILY,
                                    "fontSize": {"magnitude": 22, "unit": "PT"},
                                    "bold": False,
                                },
                                "fields": "fontFamily,fontSize,bold",
                            }
                        }
                    )

            # Body runs with exact per-run Host/Congregation styling and superscript verses
            if slide.body_runs:
                full_body = "".join(r.text for r in slide.body_runs)
                requests.extend(
                    [
                        {
                            "createShape": {
                                "objectId": body_box_id,
                                "shapeType": "TEXT_BOX",
                                "elementProperties": {
                                    "pageObjectId": page_id,
                                    "size": {
                                        "width": {"magnitude": 660, "unit": "PT"},
                                        "height": {"magnitude": 380, "unit": "PT"},
                                    },
                                    "transform": {
                                        "scaleX": 1,
                                        "scaleY": 1,
                                        "translateX": 30,
                                        "translateY": 125,
                                        "unit": "PT",
                                    },
                                },
                            }
                        },
                        {
                            "insertText": {
                                "objectId": body_box_id,
                                "insertionIndex": 0,
                                "text": full_body,
                            }
                        },
                    ]
                )
                cursor = 0
                for run in slide.body_runs:
                    run_len = len(run.text)
                    if run_len == 0:
                        continue
                    style_payload: dict[str, Any] = {
                        "fontFamily": run.font_family,
                        "fontSize": {"magnitude": run.font_size_pt, "unit": "PT"},
                        "bold": run.bold,
                        "italic": run.italic,
                        "foregroundColor": {
                            "opaqueColor": {
                                "rgbColor": _hex_to_slides_rgb(run.color_hex)
                            }
                        },
                        "baselineOffset": "SUPERSCRIPT" if run.superscript else "NONE",
                    }
                    requests.append(
                        {
                            "updateTextStyle": {
                                "objectId": body_box_id,
                                "textRange": {
                                    "type": "FIXED_RANGE",
                                    "startIndex": cursor,
                                    "endIndex": cursor + run_len,
                                },
                                "style": style_payload,
                                "fields": "fontFamily,fontSize,bold,italic,foregroundColor,baselineOffset",
                            }
                        }
                    )
                    cursor += run_len

            # Speaker notes update metadata (applied to Slide 19 & Slide 32 notes shape)
            if slide.speaker_notes:
                requests.append(
                    {
                        "insertText": {
                            "objectId": f"{page_id}_notes_body",
                            "insertionIndex": 0,
                            "text": slide.speaker_notes,
                        }
                    }
                )

        return CompiledSlidesPlanOutput(
            deck_title=spec.deck_title,
            total_slides=len(spec.slides),
            deleted_template_slides=spec.deleted_template_slides,
            communion_included=spec.has_communion,
            birthdays_included=bool(spec.birthdays),
            batch_request_count=len(requests),
            batch_requests=requests,
            follow_up_warnings=spec.follow_up_warnings,
        ).model_dump()
