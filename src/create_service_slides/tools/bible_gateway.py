"""BibleGateway NRSVA scripture retrieval tool with offline cache & guided errors.

Strictly retrieves passages in **New Revised Standard Version, Anglicised
(`NRSVA`)** from ``https://www.biblegateway.com/passage/?search=...&version=NRSVA``,
stripping footnotes and cross-references while preserving verse numbers for
superscript rendering on church worship slides.
"""

from __future__ import annotations

import difflib
import json
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from create_service_slides.config.settings import get_settings
from create_service_slides.observability.logging import get_structured_logger
from create_service_slides.observability.tracing import start_span
from create_service_slides.schemas import (
    FetchScriptureInput,
    FetchScriptureOutput,
    ScriptureVerse,
    ToolErrorResponse,
)

logger = get_structured_logger("tools.bible_gateway")

BIBLEGATEWAY_BASE_URL = "https://www.biblegateway.com/passage/"

# Canonical 66 books for spelling validation & guided recovery suggestions
CANONICAL_BOOKS: tuple[str, ...] = (
    "Genesis", "Exodus", "Leviticus", "Numbers", "Deuteronomy", "Joshua",
    "Judges", "Ruth", "1 Samuel", "2 Samuel", "1 Kings", "2 Kings",
    "1 Chronicles", "2 Chronicles", "Ezra", "Nehemiah", "Esther", "Job",
    "Psalm", "Psalms", "Proverbs", "Ecclesiastes", "Song of Solomon",
    "Isaiah", "Jeremiah", "Lamentations", "Ezekiel", "Daniel", "Hosea",
    "Joel", "Amos", "Obadiah", "Jonah", "Micah", "Nahum", "Habakkuk",
    "Zephaniah", "Haggai", "Zechariah", "Malachi",
    "Matthew", "Mark", "Luke", "John", "Acts", "Romans",
    "1 Corinthians", "2 Corinthians", "Galatians", "Ephesians", "Philippians",
    "Colossians", "1 Thessalonians", "2 Thessalonians", "1 Timothy", "2 Timothy",
    "Titus", "Philemon", "Hebrews", "James", "1 Peter", "2 Peter",
    "1 John", "2 John", "3 John", "Jude", "Revelation",
)

_BOOK_ALIASES: dict[str, str] = {
    "ps": "Psalm",
    "psa": "Psalm",
    "psalms": "Psalm",
    "song of songs": "Song of Solomon",
    "1 cor": "1 Corinthians",
    "2 cor": "2 Corinthians",
    "matt": "Matthew",
    "mk": "Mark",
    "lk": "Luke",
    "jn": "John",
    "isa": "Isaiah",
    "rom": "Romans",
    "rev": "Revelation",
}

_REF_SPLIT_RE = re.compile(
    r"^\s*(?P<book>(?:[1-3]\s+)?[A-Za-z][A-Za-z\s]+?)\s+(?P<rest>\d+(?:\s*:\s*\d+(?:\s*[–\-]\s*\d+)?(?:\s*,\s*\d+(?:\s*[–\-]\s*\d+)?)*)?)\s*$"
)


def _normalize_cache_key(reference: str) -> str:
    cleaned = reference.lower().replace("–", "-").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s*:\s*", ":", cleaned)
    cleaned = re.sub(r"\s*-\s*", "-", cleaned)
    cleaned = re.sub(r"\s*,\s*", ",", cleaned)
    return cleaned


def _validate_and_normalize_reference(
    raw_ref: str,
) -> tuple[str | None, ToolErrorResponse | None]:
    """Validate book spelling and verse syntax; return guided error on typos."""
    match = _REF_SPLIT_RE.match(raw_ref.replace("–", "-"))
    if not match:
        return None, ToolErrorResponse(
            error_code="MALFORMED_SCRIPTURE_REFERENCE",
            message=f"Could not parse Bible reference '{raw_ref}'.",
            recovery_instructions=(
                "Provide a standard Bible reference in the format '<Book> <Chapter>:<Verses>', "
                "such as 'Psalm 80:1-7, 17-19' or 'Mark 13:24-37', and retry."
            ),
            suggested_alternatives=["Psalm 80:1-7, 17-19", "Mark 13:24-37"],
        )

    raw_book = " ".join(match.group("book").split())
    rest = re.sub(r"\s*:\s*", ":", match.group("rest").strip())
    rest = re.sub(r"\s*-\s*", "-", rest)
    rest = re.sub(r"\s*,\s*", ", ", rest)

    canonical_lookup = {b.lower(): b for b in CANONICAL_BOOKS}
    lower_book = raw_book.lower()
    if lower_book in _BOOK_ALIASES:
        book = _BOOK_ALIASES[lower_book]
    elif lower_book in canonical_lookup:
        book = canonical_lookup[lower_book]
    else:
        close = difflib.get_close_matches(raw_book, CANONICAL_BOOKS, n=3, cutoff=0.6)
        suggestions = [f"{b} {rest}" for b in close]
        return None, ToolErrorResponse(
            error_code="UNKNOWN_BIBLE_BOOK",
            message=f"Bible book '{raw_book}' was not recognized.",
            recovery_instructions=(
                f"Check for a spelling typo in '{raw_book}'. "
                + (
                    f"Retry using one of the suggested alternatives: {', '.join(suggestions)}."
                    if suggestions
                    else "Ask the user to confirm the exact Bible book name and reference."
                )
            ),
            suggested_alternatives=suggestions,
        )

    return f"{book} {rest}", None


class _FallbackBibleGatewayHTMLParser(HTMLParser):
    """Stdlib HTML parser extracting BibleGateway verses if BeautifulSoup is absent."""

    def __init__(self) -> None:
        super().__init__()
        self._in_passage = False
        self._passage_depth = 0
        self._skip_depth = 0
        self._in_versenum = False
        self._current_num = "1"
        self._buffers: list[tuple[str, list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        if not self._in_passage and "passage-text" in cls:
            self._in_passage = True
            self._passage_depth = 1
            return
        if not self._in_passage:
            return
        self._passage_depth += 1

        if tag in {"h1", "h2", "h3", "h4"} or any(
            skip in cls for skip in ("footnote", "crossreference", "footnotes", "passage-other-trans")
        ):
            self._skip_depth += 1
            return

        if self._skip_depth == 0 and ("versenum" in cls or "chapternum" in cls):
            self._in_versenum = True

    def handle_endtag(self, tag: str) -> None:
        if not self._in_passage:
            return
        if self._in_versenum and tag in {"sup", "span"}:
            self._in_versenum = False
        if self._skip_depth > 0:
            self._skip_depth -= 1
        self._passage_depth -= 1
        if self._passage_depth <= 0:
            self._in_passage = False

    def handle_data(self, data: str) -> None:
        if not self._in_passage or self._skip_depth > 0:
            return
        if self._in_versenum:
            digits = re.sub(r"\D+", "", data)
            if digits:
                self._current_num = digits
                self._buffers.append((self._current_num, []))
            return
        cleaned = data
        if cleaned.strip():
            if not self._buffers:
                self._buffers.append((self._current_num, []))
            self._buffers[-1][1].append(cleaned)

    def get_verses(self) -> list[ScriptureVerse]:
        verses: list[ScriptureVerse] = []
        for num, chunks in self._buffers:
            text = " ".join("".join(chunks).split())
            if text:
                verses.append(ScriptureVerse(verse_number=num, text=text))
        return verses


def parse_biblegateway_html(html: str) -> list[ScriptureVerse]:
    """Extract clean superscript verse numbers and verse text from BibleGateway HTML."""
    try:
        from bs4 import BeautifulSoup  # type: ignore[import-untyped]

        soup = BeautifulSoup(html, "html.parser")
        container = soup.select_one("div.passage-text") or soup
        # Remove footnotes, cross-refs, editorial headings, and copyright footers
        for junk in container.select(
            "sup.footnote, sup.crossreference, div.footnotes, div.crossrefs, "
            "div.publisher-info-bottom, h3, h4, a.full-chap-link"
        ):
            junk.decompose()

        verses: list[ScriptureVerse] = []
        current_num: str | None = None
        current_parts: list[str] = []

        for span in container.select("span.text"):
            vnum_el = span.select_one("sup.versenum")
            chap_el = span.select_one("span.chapternum")
            if vnum_el is not None:
                if current_num and current_parts:
                    verses.append(
                        ScriptureVerse(
                            verse_number=current_num,
                            text=" ".join("".join(current_parts).split()),
                        )
                    )
                current_num = re.sub(r"\D+", "", vnum_el.get_text()) or "1"
                vnum_el.decompose()
                current_parts = [span.get_text(" ", strip=False)]
            elif chap_el is not None:
                if current_num and current_parts:
                    verses.append(
                        ScriptureVerse(
                            verse_number=current_num,
                            text=" ".join("".join(current_parts).split()),
                        )
                    )
                current_num = "1"
                chap_el.decompose()
                current_parts = [span.get_text(" ", strip=False)]
            else:
                if current_num is None:
                    current_num = "1"
                current_parts.append(" " + span.get_text(" ", strip=False))

        if current_num and current_parts:
            text = " ".join("".join(current_parts).split())
            if text:
                verses.append(ScriptureVerse(verse_number=current_num, text=text))

        if verses:
            return verses
    except ImportError:
        pass

    fallback = _FallbackBibleGatewayHTMLParser()
    fallback.feed(html)
    return fallback.get_verses()


def _load_from_cache(normalized_ref: str, cache_dir: Path) -> list[ScriptureVerse] | None:
    cache_file = cache_dir / "nrsva_passages.json"
    if not cache_file.is_file():
        return None
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    target_key = _normalize_cache_key(normalized_ref)
    for key, raw_verses in data.items():
        if _normalize_cache_key(key) == target_key:
            return [ScriptureVerse(**v) for v in raw_verses]
    return None


def _http_get_html(url: str, *, timeout_seconds: float = 12.0) -> str:
    headers = {
        "User-Agent": (
            "CreateServiceSlidesBot/0.1 (+https://github.com/ngada/create-service-slides)"
        )
    }
    try:
        import httpx  # type: ignore[import-untyped]

        with httpx.Client(timeout=timeout_seconds, follow_redirects=True) as client:
            resp = client.get(url, headers=headers)
            resp.raise_for_status()
            return resp.text
    except ImportError:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:  # noqa: S310
            return resp.read().decode("utf-8", errors="replace")


def fetch_biblegateway_nrsva_passage(
    reference: str,
    version: str = "NRSVA",
    allow_live_fetch: bool = True,
    *,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Fetch a Bible passage from BibleGateway in NRSVA translation.

    Strictly enforces the church Worship Template rule requiring
    **New Revised Standard Version, Anglicised (`NRSVA`)** from BibleGateway.
    Checks the local offline NRSVA fixture cache first for deterministic CI and
    speed, then queries ``https://www.biblegateway.com/passage/`` over HTTPS.
    Returns structured verses with clean superscript verse numbers, or a
    guided ``ToolErrorResponse`` with spelling suggestions on invalid references.

    Args:
        reference: Bible reference string (e.g., ``"Psalm 80:1-7, 17-19"``,
            ``"Isaiah 61:1-4, 8-11"``, ``"Mark 13:24-37"``, ``"Luke 1:46-54"``).
        version: Must be ``"NRSVA"`` (New Revised Standard Version, Anglicised).
        allow_live_fetch: Whether to query BibleGateway over HTTPS when the
            passage is not in the local cache. Defaults to ``True``.
        cache_dir: Optional override for the local NRSVA cache directory.

    Returns:
        JSON-serializable dict matching ``FetchScriptureOutput`` on success or
        ``ToolErrorResponse`` with recovery instructions on failure.
    """
    with start_span(
        "tool.fetch_biblegateway_nrsva_passage",
        attributes={"scripture.reference": reference, "scripture.version": version},
    ):
        try:
            validated = FetchScriptureInput(
                reference=reference,
                version=version.upper(),  # type: ignore[arg-type]
                allow_live_fetch=allow_live_fetch,
            )
        except Exception as exc:  # noqa: BLE001
            return ToolErrorResponse(
                error_code="INVALID_SCRIPTURE_REQUEST",
                message=f"Invalid scripture request: {exc}",
                recovery_instructions=(
                    "Ensure `version` is strictly 'NRSVA' (New Revised Standard "
                    "Version, Anglicised) and `reference` is a valid passage like "
                    "'Mark 13:24-37'."
                ),
            ).model_dump()

        normalized_ref, ref_err = _validate_and_normalize_reference(validated.reference)
        if ref_err is not None or normalized_ref is None:
            return (ref_err or ToolErrorResponse(
                error_code="UNKNOWN_REFERENCE_ERROR",
                message="Could not normalize scripture reference.",
                recovery_instructions="Retry with a canonical '<Book> <Ch>:<Verses>' reference.",
            )).model_dump()

        query_params = urllib.parse.urlencode(
            {"search": normalized_ref, "version": "NRSVA"}
        )
        source_url = f"{BIBLEGATEWAY_BASE_URL}?{query_params}"

        resolved_cache_dir = cache_dir or get_settings().bible_cache_dir
        cached = _load_from_cache(normalized_ref, resolved_cache_dir)
        if cached:
            return FetchScriptureOutput(
                reference=normalized_ref,
                version="NRSVA",
                source_url=source_url,
                served_from_cache=True,
                verses=cached,
            ).model_dump()

        if not validated.allow_live_fetch:
            return ToolErrorResponse(
                error_code="SCRIPTURE_NOT_IN_OFFLINE_CACHE",
                message=(
                    f"Passage '{normalized_ref}' (NRSVA) was not found in the local "
                    "cache and live network fetch is disabled."
                ),
                recovery_instructions=(
                    "Enable `allow_live_fetch=True` to retrieve the passage live "
                    "from BibleGateway, or add the NRSVA passage to `data/bible_cache/`."
                ),
            ).model_dump()

        try:
            html = _http_get_html(source_url)
            verses = parse_biblegateway_html(html)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "BibleGateway live lookup failed",
                extra={
                    "event_type": "biblegateway_fetch_error",
                    "metadata": {
                        "reference": normalized_ref,
                        "error_type": type(exc).__name__,
                    },
                },
            )
            return ToolErrorResponse(
                error_code="BIBLEGATEWAY_NETWORK_ERROR",
                message=f"Could not fetch '{normalized_ref}' (NRSVA) from BibleGateway.",
                recovery_instructions=(
                    "Check network connectivity to biblegateway.com or ask the user "
                    "to paste the NRSVA passage directly so slides can still be built."
                ),
            ).model_dump()

        if not verses:
            return ToolErrorResponse(
                error_code="PASSAGE_NOT_FOUND",
                message=(
                    f"BibleGateway returned no verses for '{normalized_ref}' in NRSVA. "
                    "The chapter or verse range may be out of bounds."
                ),
                recovery_instructions=(
                    "Double-check the chapter and verse numbers in the Order of Service "
                    "against the book's actual length, or ask the user to verify the reference."
                ),
            ).model_dump()

        return FetchScriptureOutput(
            reference=normalized_ref,
            version="NRSVA",
            source_url=source_url,
            served_from_cache=False,
            verses=verses,
        ).model_dump()
