"""Tests for SlideDeckSpec compliance self-eval and Google Slides batchUpdate compilation."""

from __future__ import annotations

from pathlib import Path

from create_service_slides.schemas import (
    BIRTHDAYS_SLIDE_NUMBER,
    COMMUNION_SLIDE_NUMBERS,
    GUIDE_SLIDE_NUMBER,
    BirthdayEntry,
    FetchScriptureOutput,
    ParseOrderOfServiceOutput,
    SearchSongLyricsOutput,
)
from create_service_slides.tools import (
    build_slide_deck_spec,
    compile_google_slides_batch_requests,
    fetch_biblegateway_nrsva_passage,
    parse_order_of_service_docx,
    search_worship_song_lyrics,
    validate_slide_deck_compliance,
)

SAMPLES_DIR = Path(__file__).resolve().parents[1] / "data" / "sample_oos"
SONG_LIB_DIR = Path(__file__).resolve().parents[1] / "data" / "song_library"


def _build_deck(
    fixture_name: str,
    *,
    service_date: str = "29/11/26",
    birthdays: list[BirthdayEntry] | None = None,
    bible_reader: str | None = "Sam Patel",
    notices: list[str] | None = None,
):
    parsed = ParseOrderOfServiceOutput.model_validate(
        parse_order_of_service_docx(str(SAMPLES_DIR / fixture_name))
    )
    scriptures = {}
    for ref in parsed.detected_scriptures:
        raw = fetch_biblegateway_nrsva_passage(ref.reference, "NRSVA", allow_live_fetch=False)
        if raw.get("status") == "success":
            scriptures[ref.reference] = FetchScriptureOutput.model_validate(raw)
    songs = {}
    for hymn in parsed.detected_hymns:
        raw = search_worship_song_lyrics(
            hymn.title,
            hymn.hymnbook,
            hymn.number,
            hymn.inline_lyrics,
            library_dir=str(SONG_LIB_DIR),
            allow_web_fallback=False,
        )
        if raw.get("status") == "success":
            songs[hymn.title] = SearchSongLyricsOutput.model_validate(raw)
    return build_slide_deck_spec(
        parsed_oos=parsed,
        service_date=service_date,
        scriptures_by_ref=scriptures,
        songs_by_title=songs,
        birthdays=birthdays,
        bible_reader=bible_reader,
        notices=notices,
    )


def test_non_communion_no_birthdays_passes_compliance_and_deletes_expected_slides() -> None:
    spec = _build_deck("sunday_standard_no_communion.docx")
    report = validate_slide_deck_compliance(spec.model_dump())
    assert report["passed"] is True
    assert report["error_count"] == 0
    assert GUIDE_SLIDE_NUMBER in spec.deleted_template_slides
    assert BIRTHDAYS_SLIDE_NUMBER in spec.deleted_template_slides
    for num in COMMUNION_SLIDE_NUMBERS:
        assert num in spec.deleted_template_slides

    compiled = compile_google_slides_batch_requests(spec.model_dump())
    assert compiled["status"] == "success"
    assert compiled["communion_included"] is False
    assert compiled["birthdays_included"] is False
    deleted_ids = {
        req["deleteObject"]["objectId"]
        for req in compiled["batch_requests"]
        if "deleteObject" in req
    }
    assert "template_slide_1" in deleted_ids
    assert "template_slide_23" in deleted_ids
    assert "template_slide_29" in deleted_ids
    assert "template_slide_32" in deleted_ids


def test_communion_sunday_retains_slides_23_to_27_and_slide_29() -> None:
    spec = _build_deck("sunday_with_communion.docx", service_date="06/12/26")
    report = validate_slide_deck_compliance(spec.model_dump())
    assert report["passed"] is True
    present_nums = {s.template_slide_number for s in spec.slides}
    for num in COMMUNION_SLIDE_NUMBERS:
        assert num in present_nums
        assert num not in spec.deleted_template_slides

    # Verify Slide 29 follows The Lord's Prayer (Slide 28) in liturgical flow
    slide_order = [s.template_slide_number for s in spec.slides if s.template_slide_number in {27, 28, 29}]
    assert slide_order == [27, 28, 29]


def test_birthdays_populate_slide_19_notes_and_retain_slide_32() -> None:
    spec = _build_deck(
        "advent_multi_reading_canticle.docx",
        service_date="13/12/26",
        birthdays=[BirthdayEntry(name="Alex Smith", date="13 Dec")],
        notices=["Choir rehearsal Thursday 7pm"],
    )
    report = validate_slide_deck_compliance(spec.model_dump())
    assert report["passed"] is True
    assert BIRTHDAYS_SLIDE_NUMBER not in spec.deleted_template_slides
    intercession = next(s for s in spec.slides if s.section_type == "intercession")
    assert "Birthdays:" in (intercession.speaker_notes or "")
    assert "Alex Smith (13 Dec)" in (intercession.speaker_notes or "")


def test_compliance_validator_catches_font_too_small_and_wrong_color() -> None:
    spec = _build_deck("sunday_standard_no_communion.docx")
    mutated = spec.model_dump()
    # Violate font minimum (< 36 pt) and congregation color rule
    for slide in mutated["slides"]:
        if slide["body_runs"]:
            slide["body_runs"][0]["font_size_pt"] = 24
            slide["body_runs"][0]["speaker"] = "congregation"
            slide["body_runs"][0]["color_hex"] = "#FF0000"
            slide["body_runs"][0]["bold"] = False
            break
    report = validate_slide_deck_compliance(mutated)
    assert report["passed"] is False
    codes = {issue["rule_code"] for issue in report["issues"]}
    assert "FONT_SIZE_BELOW_MINIMUM" in codes
    assert "CONGREGATION_STYLE_MISMATCH" in codes
