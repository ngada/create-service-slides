"""3-tier Worship Song & Hymn lyrics lookup with automatic public web fallback.

Resolution order:
1. **Tier 1 (`inline_docx`)**: Lyrics already embedded in the Order of Service `.docx`.
2. **Tier 2 (`local_library`)**: Local worship song library folder when configured
   (matched by hymnbook+number such as ``R&S 67`` or fuzzy song title).
3. **Tier 3 (`web_search`)**: Automatic public internet search fallback (querying
   public hymn repositories such as Hymnary.org) whenever no hymn library
   location is configured or a hymn is absent from the library.
4. **Guided fallback (`todo_placeholder`)**: If unavailable offline or copyright-
   restricted, returns structured recovery guidance and a flagged TODO stanza.
"""

from __future__ import annotations

import difflib
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from create_service_slides.config.settings import get_settings
from create_service_slides.observability.logging import get_structured_logger
from create_service_slides.observability.tracing import start_span
from create_service_slides.schemas import (
    SearchSongLyricsInput,
    SearchSongLyricsOutput,
    SongSourceTier,
    ToolErrorResponse,
)

logger = get_structured_logger("tools.song_library")

HYMNARY_SEARCH_URL = "https://hymnary.org/search"
_MAX_LINES_PER_SONG_SLIDE = 5


def _paginate_lines_into_stanzas(
    lines: list[str], *, max_lines: int = _MAX_LINES_PER_SONG_SLIDE
) -> list[list[str]]:
    """Split raw lyrics lines into readable 40 pt slide stanzas (4-5 lines each)."""
    stanzas: list[list[str]] = []
    current: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            if current:
                stanzas.append(current)
                current = []
            continue
        current.append(line)
        if len(current) >= max_lines:
            stanzas.append(current)
            current = []
    if current:
        stanzas.append(current)
    return stanzas


def _normalize_title(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _search_local_library(
    *,
    library_dir: Path,
    title: str,
    hymn_code: str,
) -> tuple[str, list[list[str]]] | None:
    """Search JSON or `.txt` hymn files in ``library_dir`` by code or fuzzy title."""
    if not library_dir.exists() or not library_dir.is_dir():
        return None

    catalog: list[dict[str, Any]] = []
    catalog_json = library_dir / "catalog.json"
    if catalog_json.is_file():
        loaded = json.loads(catalog_json.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            catalog.extend(loaded)

    for txt_file in sorted(library_dir.glob("*.txt")):
        lines = txt_file.read_text(encoding="utf-8").splitlines()
        catalog.append(
            {
                "title": txt_file.stem.replace("_", " ").replace("-", " ").title(),
                "codes": [],
                "stanzas": _paginate_lines_into_stanzas(lines),
            }
        )

    if not catalog:
        return None

    norm_code = _normalize_title(hymn_code)
    norm_title = _normalize_title(title)

    # Exact hymnbook code match first (e.g., "R&S 67" / "SSB 126")
    if norm_code:
        for entry in catalog:
            codes = [_normalize_title(c) for c in entry.get("codes", [])]
            if norm_code in codes:
                return str(entry["title"]), entry["stanzas"]

    # Exact or fuzzy title match
    title_map = {_normalize_title(str(e["title"])): e for e in catalog}
    if norm_title in title_map:
        matched = title_map[norm_title]
        return str(matched["title"]), matched["stanzas"]

    close = difflib.get_close_matches(norm_title, list(title_map.keys()), n=1, cutoff=0.72)
    if close:
        matched = title_map[close[0]]
        return str(matched["title"]), matched["stanzas"]

    return None


def _default_http_get(url: str, *, timeout_seconds: float = 10.0) -> str:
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


def parse_hymnary_search_results(search_html: str) -> str | None:
    """Extract the first `/text/...` hymn lyrics link from Hymnary.org search HTML."""
    match = re.search(r'href="(/text/[a-zA-Z0-9_\-]+)"', search_html)
    if match:
        return f"https://hymnary.org{match.group(1)}"
    return None


def parse_hymnary_lyrics_html(lyrics_html: str) -> list[list[str]]:
    """Extract clean public-domain hymn stanzas from a Hymnary.org text page."""
    try:
        from bs4 import BeautifulSoup  # type: ignore[import-untyped]

        soup = BeautifulSoup(lyrics_html, "html.parser")
        container = (
            soup.select_one("div#text")
            or soup.select_one("div.authority_text")
            or soup
        )
        stanzas: list[list[str]] = []
        for para in container.select("p"):
            raw_lines = [
                re.sub(r"^\d+\s+", "", ln.strip())
                for ln in para.get_text("\n").splitlines()
                if ln.strip()
            ]
            # Filter out navigation/copyright boilerplate
            if not raw_lines or any(
                skip in " ".join(raw_lines).lower()
                for skip in ("copyright", "hymnary.org", "public domain", "tune:")
            ):
                continue
            stanzas.extend(_paginate_lines_into_stanzas(raw_lines))
        if stanzas:
            return stanzas
    except ImportError:
        pass

    # Lightweight regex fallback for `<div id="text">...<p>...</p></div>`
    block_match = re.search(
        r'<div[^>]+id="text"[^>]*>(.*?)</div>', lyrics_html, re.IGNORECASE | re.DOTALL
    )
    segment = block_match.group(1) if block_match else lyrics_html
    paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", segment, re.IGNORECASE | re.DOTALL)
    stanzas = []
    for p in paragraphs:
        text = re.sub(r"<br\s*/?>", "\n", p, flags=re.IGNORECASE)
        text = re.sub(r"<[^>]+>", "", text)
        raw_lines = [
            re.sub(r"^\d+\s+", "", ln.strip())
            for ln in text.splitlines()
            if ln.strip()
        ]
        if raw_lines:
            stanzas.extend(_paginate_lines_into_stanzas(raw_lines))
    return stanzas


def _search_public_web_lyrics(
    title: str,
    *,
    http_get: Callable[[str], str] | None = None,
) -> tuple[str, list[list[str]]] | None:
    """Search public hymn repositories (Hymnary.org) for hymn lyrics over HTTPS."""
    fetcher = http_get or _default_http_get
    query = urllib.parse.urlencode({"qu": title})
    search_url = f"{HYMNARY_SEARCH_URL}?{query}"
    search_html = fetcher(search_url)
    lyrics_url = parse_hymnary_search_results(search_html)
    if not lyrics_url:
        return None
    lyrics_html = fetcher(lyrics_url)
    stanzas = parse_hymnary_lyrics_html(lyrics_html)
    if not stanzas:
        return None
    return lyrics_url, stanzas


def search_worship_song_lyrics(
    title: str,
    hymnbook: str | None = None,
    number: str | None = None,
    inline_lyrics: list[str] | None = None,
    library_dir: str | None = None,
    allow_web_fallback: bool = True,
    *,
    http_get: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Resolve worship song or hymn lyrics across inline, library, and web tiers.

    Follows a 3-tier lookup strategy:
    1. If ``inline_lyrics`` were included inside the `.docx` Order of Service,
       paginates them directly into 40 pt slide stanzas.
    2. If a hymn library directory is configured (via ``library_dir`` or
       ``WORSHIP_SONGS_DIR``), searches by hymnbook code + number (e.g.,
       ``R&S 67``) or fuzzy title match.
    3. If no hymn library location is provided—or the hymn is not found in the
       library—automatically searches public hymn sources on the internet
       (Hymnary.org) to retrieve public-domain lyrics cleanly.
    4. If lyrics remain unavailable (e.g., modern copyrighted chorus offline),
       returns a flagged ``todo_placeholder`` slide and clear operator warning
       instead of crashing.

    Args:
        title: Song or hymn title (e.g., ``"Holy, Holy, Holy"`` or
            ``"Joy to the World"``).
        hymnbook: Optional hymnbook code (e.g., ``"R&S"``, ``"SSB"``, ``"MP"``).
        number: Optional hymn number string (e.g., ``"67"``, ``"135"``).
        inline_lyrics: Optional lines extracted directly from the `.docx`.
        library_dir: Optional local hymn library folder path. When omitted,
            falls back directly to public internet search.
        allow_web_fallback: Enables automatic internet search when library is
            unconfigured or missing the song. Defaults to ``True``.
        http_get: Optional HTTP getter injected for deterministic unit testing.

    Returns:
        JSON-serializable dict matching ``SearchSongLyricsOutput`` (or
        ``ToolErrorResponse`` on invalid schema inputs).
    """
    with start_span(
        "tool.search_worship_song_lyrics",
        attributes={"song.title": title, "song.hymnbook": hymnbook or ""},
    ):
        try:
            validated = SearchSongLyricsInput(
                title=title,
                hymnbook=hymnbook,
                number=number,
                inline_lyrics=inline_lyrics or [],
                library_dir=library_dir,
                allow_web_fallback=allow_web_fallback,
            )
        except Exception as exc:  # noqa: BLE001
            return ToolErrorResponse(
                error_code="INVALID_SONG_SEARCH_INPUT",
                message=f"Invalid song search arguments: {exc}",
                recovery_instructions=(
                    "Provide a non-empty hymn `title` (and optional `hymnbook` / "
                    "`number`) and retry."
                ),
            ).model_dump()

        hymn_code = " ".join(p for p in (validated.hymnbook, validated.number) if p).strip()

        # Tier 1: Inline .docx lyrics
        if validated.inline_lyrics:
            stanzas = _paginate_lines_into_stanzas(validated.inline_lyrics)
            return SearchSongLyricsOutput(
                title=validated.title,
                hymn_code=hymn_code,
                source_tier=SongSourceTier.INLINE_DOCX,
                stanzas=stanzas,
            ).model_dump()

        # Tier 2: Configured local hymn library (only when location is provided!)
        settings = get_settings()
        resolved_dir = (
            Path(validated.library_dir)
            if validated.library_dir
            else settings.worship_songs_dir
        )
        if resolved_dir is not None:
            local_match = _search_local_library(
                library_dir=resolved_dir,
                title=validated.title,
                hymn_code=hymn_code,
            )
            if local_match is not None:
                matched_title, stanzas = local_match
                return SearchSongLyricsOutput(
                    title=matched_title,
                    hymn_code=hymn_code,
                    source_tier=SongSourceTier.LOCAL_LIBRARY,
                    stanzas=stanzas,
                ).model_dump()

        # Tier 3: Automatic public internet lyrics search fallback
        if validated.allow_web_fallback:
            try:
                web_match = _search_public_web_lyrics(validated.title, http_get=http_get)
                if web_match is not None:
                    source_url, stanzas = web_match
                    logger.info(
                        "Resolved hymn lyrics via public internet fallback",
                        extra={
                            "event_type": "song_web_search_hit",
                            "metadata": {
                                "title": validated.title,
                                "source_url": source_url,
                                "stanza_count": len(stanzas),
                            },
                        },
                    )
                    return SearchSongLyricsOutput(
                        title=validated.title,
                        hymn_code=hymn_code,
                        source_tier=SongSourceTier.WEB_SEARCH,
                        source_url=source_url,
                        stanzas=stanzas,
                    ).model_dump()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Public internet hymn search failed; inserting TODO placeholder",
                    extra={
                        "event_type": "song_web_search_error",
                        "metadata": {
                            "title": validated.title,
                            "error_type": type(exc).__name__,
                        },
                    },
                )

        # Guided graceful fallback: keep pipeline green & flag for human operator
        return SearchSongLyricsOutput(
            title=validated.title,
            hymn_code=hymn_code,
            source_tier=SongSourceTier.TODO_PLACEHOLDER,
            stanzas=[
                [
                    f"[TODO: Insert lyrics for '{validated.title}'",
                    f"({hymn_code or 'No hymnbook code'}) from Worship Folder]",
                ]
            ],
            needs_manual_lyrics=True,
            warning=(
                f"Lyrics for '{validated.title}' were not found in the configured "
                "hymn library or public web search. A flagged TODO slide was "
                "inserted so you can paste lyrics from your Worship folder."
            ),
        ).model_dump()
