"""Tests for 3-tier Worship Song lookup including automatic public web fallback."""

from __future__ import annotations

from pathlib import Path

from create_service_slides.tools.song_library import search_worship_song_lyrics

SONG_LIB_DIR = Path(__file__).resolve().parents[1] / "data" / "song_library"


def test_tier1_inline_docx_lyrics_take_priority() -> None:
    res = search_worship_song_lyrics(
        title="Christ, Be Our Light",
        inline_lyrics=[
            "Christ, be our light!",
            "Shine in our hearts.",
            "Shine through the darkness.",
            "Shine in your church gathered today.",
        ],
    )
    assert res["status"] == "success"
    assert res["source_tier"] == "inline_docx"
    assert len(res["stanzas"]) == 1
    assert res["needs_manual_lyrics"] is False


def test_tier2_local_library_lookup_by_hymn_code() -> None:
    res = search_worship_song_lyrics(
        title="Holy, Holy, Holy",
        hymnbook="R&S",
        number="34",
        library_dir=str(SONG_LIB_DIR),
        allow_web_fallback=False,
    )
    assert res["status"] == "success"
    assert res["source_tier"] == "local_library"
    assert len(res["stanzas"]) >= 2


def test_tier3_public_internet_fallback_when_no_library_provided() -> None:
    fake_search_html = '<a href="/text/joy_to_the_world_the_lord_is_come">Joy to the World</a>'
    fake_lyrics_html = """
    <html><body>
      <div id="text">
        <p>1 Joy to the world, the Lord is come!<br/>Let earth receive her King;<br/>
        Let every heart prepare him room,<br/>And heaven and nature sing.</p>
        <p>2 Joy to the earth, the Saviour reigns!<br/>Let all their songs employ;<br/>
        While fields and floods, rocks, hills, and plains<br/>Repeat the sounding joy.</p>
      </div>
    </body></html>
    """

    def _mock_http_get(url: str) -> str:
        if "/search" in url:
            return fake_search_html
        return fake_lyrics_html

    # Notice library_dir=None -> automatically searches public internet!
    res = search_worship_song_lyrics(
        title="Joy to the World",
        hymnbook="R&S",
        number="135",
        library_dir=None,
        allow_web_fallback=True,
        http_get=_mock_http_get,
    )
    assert res["status"] == "success"
    assert res["source_tier"] == "web_search"
    assert res["source_url"] == "https://hymnary.org/text/joy_to_the_world_the_lord_is_come"
    assert len(res["stanzas"]) == 2
    assert "Joy to the world, the Lord is come!" in res["stanzas"][0][0]


def test_guided_todo_fallback_when_offline_and_not_found() -> None:
    res = search_worship_song_lyrics(
        title="Obscure Unpublished Song",
        library_dir=None,
        allow_web_fallback=False,
    )
    assert res["status"] == "success"
    assert res["source_tier"] == "todo_placeholder"
    assert res["needs_manual_lyrics"] is True
    assert res["warning"] is not None
