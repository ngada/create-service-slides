"""XML-accurate parser for weekly Order of Service Microsoft Word (`.docx`) files.

Unlike naive `python-docx` checks that only inspect direct `run.bold` flags,
this parser inspects `word/document.xml` and `word/styles.xml` directly to
resolve effective bold state across:
1. Explicit run `<w:b>` and `<w:b w:val="false"/>` overrides
2. Run character styles `<w:rStyle>` (e.g., `StrongEmphasis`)
3. Paragraph style `<w:pStyle>` bold inheritance (walking `basedOn` chains)
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from create_service_slides.observability.logging import get_structured_logger
from create_service_slides.observability.tracing import start_span
from create_service_slides.schemas import (
    DocxParagraph,
    DocxTextRun,
    HymnReference,
    ParseOrderOfServiceInput,
    ParseOrderOfServiceOutput,
    ScriptureReference,
    ToolErrorResponse,
)

logger = get_structured_logger("tools.docx_parser")

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_NS = {"w": _W_NS}

_COMMUNION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bholy\s+communion\b", re.IGNORECASE),
    re.compile(r"\bcommunion\b", re.IGNORECASE),
    re.compile(r"\blord['’]s\s+supper\b", re.IGNORECASE),
    re.compile(r"\beucharist\b", re.IGNORECASE),
    re.compile(r"\bbreaking\s+of\s+(?:the\s+)?bread\b", re.IGNORECASE),
)

_HYMN_LINE_RE = re.compile(
    r"(?i)^(?:closing\s+)?(?:hymns?/songs?|hymn|song|chorus)\s*[:\-–]?\s*(.*)$"
)
_HYMN_CODE_TITLE_RE = re.compile(
    r"^(?P<book>R&S|RS|SSB|SB|MP|CH4|SF|HP|StF)\s*(?P<num>\d+[a-zA-Z]?)\s*(?:[–\-:\t ]+\s*(?P<title>.+))?$",
    re.IGNORECASE,
)
_SERMON_RE = re.compile(
    r"(?i)^sermon\s*[:\-–]+\s*[\"“”']?(?P<title>.+?)[\"“”']?\s*$"
)
_PSALM_LINE_RE = re.compile(
    r"(?i)^(?:psalm(?:\s+reading)?|mary['’]s\s+song|canticle)\s*[:\-–]?\s*(?P<rest>.+)$"
)
_READING_HEADER_RE = re.compile(
    r"(?i)^(?:scripture\s+readings?|bible\s+readings?|readings?)\s*[:\-–]?\s*(?P<rest>.*)$"
)
_SCRIPTURE_REF_RE = re.compile(
    r"\b(?P<book>(?:[1-3]\s+)?(?:Genesis|Exodus|Leviticus|Numbers|Deuteronomy|Joshua|Judges|Ruth|"
    r"Samuel|Kings|Chronicles|Ezra|Nehemiah|Esther|Job|Psalms?|Proverbs|Ecclesiastes|"
    r"Song\s+of\s+Solomon|Song\s+of\s+Songs|Isaiah|Jeremiah|Lamentations|Ezekiel|Daniel|"
    r"Hosea|Joel|Amos|Obadiah|Jonah|Micah|Nahum|Habakkuk|Zephaniah|Haggai|Zechariah|Malachi|"
    r"Matthew|Mark|Luke|John|Acts|Romans|Corinthians|Galatians|Ephesians|Philippians|"
    r"Colossians|Thessalonians|Timothy|Titus|Philemon|Hebrews|James|Peter|Jude|Revelation))"
    r"\s+(?P<verses>\d+\s*:\s*\d+(?:\s*[–\-]\s*\d+)?(?:\s*,\s*\d+(?:\s*[–\-]\s*\d+)?)*)",
    re.IGNORECASE,
)


def _attr(elem: ET.Element, local_name: str) -> str | None:
    return elem.attrib.get(f"{{{_W_NS}}}{local_name}")


def _parse_bool_toggle(el: ET.Element | None) -> bool | None:
    """Interpret OOXML toggle property (`<w:b/>` -> True, `<w:b w:val="false"/>` -> False)."""
    if el is None:
        return None
    val = _attr(el, "val")
    if val is None:
        return True
    return val.strip().lower() not in {"0", "false", "off", "none"}


def _load_style_bold_maps(zf: zipfile.ZipFile) -> tuple[dict[str, bool], dict[str, bool]]:
    """Parse `word/styles.xml` resolving inherited bold properties for paragraph & character styles."""
    if "word/styles.xml" not in zf.namelist():
        return {}, {}

    root = ET.fromstring(zf.read("word/styles.xml"))
    raw_bold: dict[str, bool | None] = {}
    based_on: dict[str, str] = {}
    style_type: dict[str, str] = {}

    for st in root.findall(".//w:style", _NS):
        sid = _attr(st, "styleId")
        if not sid:
            continue
        style_type[sid] = _attr(st, "type") or ""
        b_el = st.find("./w:rPr/w:b", _NS)
        raw_bold[sid] = _parse_bool_toggle(b_el)
        parent = st.find("./w:basedOn", _NS)
        if parent is not None:
            parent_id = _attr(parent, "val")
            if parent_id:
                based_on[sid] = parent_id

    def resolve(sid: str, seen: set[str] | None = None) -> bool:
        visited = seen or set()
        if sid in visited:
            return False
        visited.add(sid)
        if raw_bold.get(sid) is not None:
            return bool(raw_bold[sid])
        if sid in based_on:
            return resolve(based_on[sid], visited)
        # Word / LibreOffice built-in Strong / StrongEmphasis character styles default bold
        return sid.lower() in {"strong", "strongemphasis"}

    para_styles = {
        sid: resolve(sid)
        for sid, stype in style_type.items()
        if stype == "paragraph"
    }
    char_styles = {
        sid: resolve(sid)
        for sid, stype in style_type.items()
        if stype == "character"
    }
    # Ensure LibreOffice StrongEmphasis resolves bold even if omitted from styles.xml
    char_styles.setdefault("StrongEmphasis", True)
    char_styles.setdefault("Strong", True)
    return para_styles, char_styles


def _extract_paragraphs(docx_path: Path) -> list[DocxParagraph]:
    """Read `word/document.xml` and produce structured paragraphs with resolved runs."""
    with zipfile.ZipFile(docx_path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("Archive is missing required 'word/document.xml' part.")
        para_bold_map, char_bold_map = _load_style_bold_maps(zf)
        doc_root = ET.fromstring(zf.read("word/document.xml"))

    body = doc_root.find("w:body", _NS)
    if body is None:
        return []

    paragraphs: list[DocxParagraph] = []
    idx = 0
    for child in body:
        local_tag = child.tag.split("}")[-1]
        if local_tag != "p":
            continue

        pstyle_el = child.find("./w:pPr/w:pStyle", _NS)
        pstyle = _attr(pstyle_el, "val") if pstyle_el is not None else None
        pstyle_name = pstyle or "Normal"
        p_bold_default = para_bold_map.get(pstyle_name, False)

        # Also inspect paragraph-level rPr bold if present
        p_rpr_b = _parse_bool_toggle(child.find("./w:pPr/w:rPr/w:b", _NS))
        if p_rpr_b is not None:
            p_bold_default = p_rpr_b

        runs: list[DocxTextRun] = []
        for elem in child:
            etag = elem.tag.split("}")[-1]
            if etag == "r":
                rpr = elem.find("w:rPr", _NS)
                rstyle_name: str | None = None
                effective_bold = p_bold_default
                effective_italic = False

                if rpr is not None:
                    rstyle_el = rpr.find("w:rStyle", _NS)
                    if rstyle_el is not None:
                        rstyle_name = _attr(rstyle_el, "val")
                        if rstyle_name and rstyle_name in char_bold_map:
                            effective_bold = char_bold_map[rstyle_name]
                        elif rstyle_name and rstyle_name.lower() in {
                            "strong",
                            "strongemphasis",
                        }:
                            effective_bold = True

                    explicit_b = _parse_bool_toggle(rpr.find("w:b", _NS))
                    if explicit_b is not None:
                        effective_bold = explicit_b

                    explicit_i = _parse_bool_toggle(rpr.find("w:i", _NS))
                    if explicit_i is not None:
                        effective_italic = explicit_i

                chunks: list[str] = []
                for sub in elem:
                    stag = sub.tag.split("}")[-1]
                    if stag == "t" and sub.text:
                        chunks.append(sub.text)
                    elif stag == "br":
                        chunks.append("\n")
                    elif stag == "tab":
                        chunks.append("\t")
                txt = "".join(chunks)
                if txt:
                    # Merge adjacent runs with identical styling to keep payloads clean
                    if (
                        runs
                        and runs[-1].is_bold == effective_bold
                        and runs[-1].is_italic == effective_italic
                        and runs[-1].character_style == rstyle_name
                    ):
                        runs[-1] = DocxTextRun(
                            text=runs[-1].text + txt,
                            is_bold=effective_bold,
                            is_italic=effective_italic,
                            character_style=rstyle_name,
                        )
                    else:
                        runs.append(
                            DocxTextRun(
                                text=txt,
                                is_bold=effective_bold,
                                is_italic=effective_italic,
                                character_style=rstyle_name,
                            )
                        )
            elif etag == "hyperlink":
                htext = "".join(t.text or "" for t in elem.findall(".//w:t", _NS))
                if htext:
                    runs.append(
                        DocxTextRun(
                            text=htext,
                            is_bold=p_bold_default,
                            is_italic=False,
                        )
                    )

        full_text = "".join(r.text for r in runs).strip()
        if not full_text:
            continue

        has_bold_speech = any(r.is_bold and r.text.strip() for r in runs)
        paragraphs.append(
            DocxParagraph(
                index=idx,
                style_name=pstyle_name,
                full_text=full_text,
                runs=runs,
                has_bold_speech=has_bold_speech,
            )
        )
        idx += 1

    return paragraphs


def _parse_hymn_item(raw_item: str, position_index: int) -> HymnReference | None:
    cleaned = " ".join(raw_item.strip().split())
    if not cleaned:
        return None
    m = _HYMN_CODE_TITLE_RE.match(cleaned)
    if m:
        book = m.group("book").upper()
        if book == "RS":
            book = "R&S"
        number = m.group("num")
        title = (m.group("title") or f"{book} {number}").strip(" –-:")
        return HymnReference(
            hymnbook=book,
            number=number,
            title=title,
            position_index=position_index,
        )
    return HymnReference(
        hymnbook=None,
        number=None,
        title=cleaned.strip(" –-:"),
        position_index=position_index,
    )


def _extract_liturgical_metadata(
    paragraphs: list[DocxParagraph],
) -> tuple[bool, list[str], str | None, list[HymnReference], list[ScriptureReference]]:
    """Extract Communion status, sermon title, ordered hymns, and scripture references."""
    communion_evidence: list[str] = []
    sermon_title: str | None = None
    hymns: list[HymnReference] = []
    scriptures: list[ScriptureReference] = []
    seen_refs: set[str] = set()

    for p_idx, para in enumerate(paragraphs):
        text = para.full_text
        for pattern in _COMMUNION_PATTERNS:
            if pattern.search(text):
                communion_evidence.append(text[:120])
                break

        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for line_i, line in enumerate(lines):
            # Sermon title
            sm = _SERMON_RE.match(line)
            if sm and sermon_title is None:
                sermon_title = sm.group("title").strip()
                continue

            # Hymns / Songs / Chorus
            hm = _HYMN_LINE_RE.match(line)
            if hm:
                rest = hm.group(1).strip()
                if rest:
                    # Handle multi-line "Hymns/songs \tMP 47 ...\nSB 124 ..."
                    candidate_lines = [rest]
                    if line_i + 1 < len(lines):
                        for next_ln in lines[line_i + 1 :]:
                            if _HYMN_CODE_TITLE_RE.match(next_ln):
                                candidate_lines.append(next_ln)
                            else:
                                break
                    for cand in candidate_lines:
                        parsed = _parse_hymn_item(cand, position_index=p_idx)
                        if parsed is not None:
                            hymns.append(parsed)
                else:
                    # Inline lyrics immediately following a bare "Hymn:" or "Chorus" header
                    inline: list[str] = []
                    for follow in paragraphs[p_idx + 1 : p_idx + 14]:
                        ft = follow.full_text.strip()
                        if (
                            _PSALM_LINE_RE.match(ft)
                            or _READING_HEADER_RE.match(ft)
                            or _SERMON_RE.match(ft)
                            or _HYMN_LINE_RE.match(ft)
                            or ft.lower().startswith("notices")
                            or ft.startswith("---")
                        ):
                            break
                        inline.append(ft)
                    if inline:
                        hymns.append(
                            HymnReference(
                                title=inline[0].rstrip(".,!"),
                                inline_lyrics=inline,
                                position_index=p_idx,
                            )
                        )
                continue

            # Psalm or Canticle (e.g., "Psalm Reading: Psalm 80:1-7, 17-19" or "Mary's song: Luke 1:46-54")
            pm = _PSALM_LINE_RE.match(line)
            if pm:
                for ref_m in _SCRIPTURE_REF_RE.finditer(line):
                    raw_verses = re.sub(r"\s+", "", ref_m.group("verses")).replace("–", "-")
                    norm_verses = re.sub(r",", ", ", raw_verses)
                    ref_str = f"{ref_m.group('book').strip()} {norm_verses}"
                    if ref_str.lower() not in seen_refs:
                        seen_refs.add(ref_str.lower())
                        is_canticle = "mary" in line.lower() or "canticle" in line.lower()
                        label = "Mary's Song" if "mary" in line.lower() else None
                        scriptures.append(
                            ScriptureReference(
                                reference=ref_str,
                                kind="canticle" if is_canticle else "psalm",
                                read_together=True,
                                label=label,
                            )
                        )
                continue

            # Bible / Scripture readings (may list multiple readings on consecutive lines)
            rm = _READING_HEADER_RE.match(line)
            if rm:
                block = "\n".join(lines[line_i:])
                for ref_m in _SCRIPTURE_REF_RE.finditer(block):
                    raw_verses = re.sub(r"\s+", "", ref_m.group("verses")).replace("–", "-")
                    norm_verses = re.sub(r",", ", ", raw_verses)
                    ref_str = f"{ref_m.group('book').strip()} {norm_verses}"
                    if ref_str.lower() not in seen_refs:
                        seen_refs.add(ref_str.lower())
                        scriptures.append(
                            ScriptureReference(
                                reference=ref_str,
                                kind="reading",
                                read_together=False,
                            )
                        )
                continue

    return (
        bool(communion_evidence),
        communion_evidence,
        sermon_title,
        hymns,
        scriptures,
    )


def parse_order_of_service_docx(docx_path: str) -> dict[str, Any]:
    """Parse a weekly church Order of Service Microsoft Word (`.docx`) file.

    Reads the `.docx` OOXML structure directly (`word/document.xml` and
    `word/styles.xml`) to accurately resolve effective bold formatting across
    inline `<w:b>` tags, character styles (`StrongEmphasis`), and paragraph
    style inheritance. Non-bold spoken text corresponds to the Host (rendered
    Black `#000000`), while bold spoken text corresponds to the Congregation
    (rendered Blue Bold `#0000FF`).

    Also detects whether Holy Communion is included (governing Template Slides
    23-27 and 29), extracts all hymns/songs in order, detects Psalms/canticles
    and Bible readings, and extracts the sermon title.

    Args:
        docx_path: Local filesystem path to the uploaded `.docx` Order of
            Service file. Must end with `.docx`.

    Returns:
        A strict JSON-serializable dictionary matching either
        ``ParseOrderOfServiceOutput`` on success or ``ToolErrorResponse`` with
        actionable ``recovery_instructions`` on failure.
    """
    with start_span("tool.parse_order_of_service_docx"):
        try:
            validated = ParseOrderOfServiceInput(docx_path=docx_path)
        except Exception as exc:  # noqa: BLE001
            return ToolErrorResponse(
                error_code="INVALID_DOCX_INPUT",
                message=f"Invalid docx_path argument: {exc}",
                recovery_instructions=(
                    "Provide a non-empty local path to a `.docx` file uploaded "
                    "by the user and retry."
                ),
            ).model_dump()

        path = Path(validated.docx_path)
        if not path.exists() or not path.is_file():
            return ToolErrorResponse(
                error_code="DOCX_FILE_NOT_FOUND",
                message=f"Order of Service file was not found at '{path.name}'.",
                recovery_instructions=(
                    "Ask the user to upload their weekly Order of Service `.docx` "
                    "file via the chatbot upload button, then retry with the "
                    "uploaded file path."
                ),
            ).model_dump()

        if path.suffix.lower() != ".docx":
            return ToolErrorResponse(
                error_code="UNSUPPORTED_DOCUMENT_FORMAT",
                message=f"Expected a '.docx' Microsoft Word file, got '{path.suffix}'.",
                recovery_instructions=(
                    "Ask the user to save or export their Order of Service as a "
                    "`.docx` document (Word 2007+ format) and upload it again."
                ),
            ).model_dump()

        try:
            paragraphs = _extract_paragraphs(path)
        except (zipfile.BadZipFile, ET.ParseError, ValueError) as exc:
            logger.warning(
                "Corrupted or unreadable .docx uploaded",
                extra={
                    "event_type": "docx_parse_error",
                    "metadata": {"filename": path.name, "error_type": type(exc).__name__},
                },
            )
            return ToolErrorResponse(
                error_code="CORRUPTED_DOCX_ARCHIVE",
                message=f"Could not read OOXML content from '{path.name}': {exc}",
                recovery_instructions=(
                    "The uploaded file is not a valid `.docx` archive (it may be "
                    "an older binary `.doc` file renamed to `.docx`). Ask the user "
                    "to re-save it in Word or Google Docs as `.docx` and re-upload."
                ),
            ).model_dump()

        if not paragraphs:
            return ToolErrorResponse(
                error_code="EMPTY_ORDER_OF_SERVICE",
                message=f"The uploaded document '{path.name}' contains no readable text.",
                recovery_instructions=(
                    "Confirm with the user that they uploaded the completed weekly "
                    "Order of Service rather than a blank template."
                ),
            ).model_dump()

        (
            has_communion,
            communion_evidence,
            sermon_title,
            hymns,
            scriptures,
        ) = _extract_liturgical_metadata(paragraphs)

        output = ParseOrderOfServiceOutput(
            source_filename=path.name,
            paragraph_count=len(paragraphs),
            has_communion=has_communion,
            communion_evidence=communion_evidence,
            detected_sermon_title=sermon_title,
            detected_hymns=hymns,
            detected_scriptures=scriptures,
            paragraphs=paragraphs,
        )
        return output.model_dump()
