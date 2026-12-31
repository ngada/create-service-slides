"""Tests for BibleGateway NRSVA scripture retrieval and guided error recovery."""

from __future__ import annotations

from create_service_slides.tools.bible_gateway import (
    fetch_biblegateway_nrsva_passage,
    parse_biblegateway_html,
)


def test_fetch_cached_nrsva_psalm_and_reading() -> None:
    psalm = fetch_biblegateway_nrsva_passage("Psalm 80:1-7, 17-19", allow_live_fetch=False)
    assert psalm["status"] == "success"
    assert psalm["version"] == "NRSVA"
    assert "version=NRSVA" in psalm["source_url"]
    assert psalm["served_from_cache"] is True
    assert psalm["verses"][0]["verse_number"] == "1"
    assert psalm["verses"][-1]["verse_number"] == "19"


def test_rejects_non_nrsva_translation() -> None:
    res = fetch_biblegateway_nrsva_passage("Mark 13:24-37", version="KJV")
    assert res["status"] == "error"
    assert res["error_code"] == "INVALID_SCRIPTURE_REQUEST"
    assert "NRSVA" in res["recovery_instructions"]


def test_misspelled_book_returns_guided_recovery_suggestions() -> None:
    res = fetch_biblegateway_nrsva_passage("Isiah 61:1-4", allow_live_fetch=False)
    assert res["status"] == "error"
    assert res["error_code"] == "UNKNOWN_BIBLE_BOOK"
    assert "Isaiah 61:1-4" in res["suggested_alternatives"]
    assert "Isaiah" in res["recovery_instructions"]


def test_parse_biblegateway_html_strips_footnotes_and_keeps_verses() -> None:
    sample_html = """
    <div class="passage-text">
      <h3>Editorial Heading</h3>
      <p>
        <span class="text"><sup class="versenum">1</sup>The LORD is my shepherd.<sup class="footnote">[a]</sup></span>
        <span class="text"><sup class="versenum">2</sup>He leads me beside still waters.</span>
      </p>
      <div class="footnotes"><p>Footnote text to strip</p></div>
    </div>
    """
    verses = parse_biblegateway_html(sample_html)
    assert len(verses) == 2
    assert verses[0].verse_number == "1"
    assert "[a]" not in verses[0].text
    assert "Footnote text" not in verses[0].text
    assert verses[1].verse_number == "2"
