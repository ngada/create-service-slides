"""Tests for XML-accurate Order of Service `.docx` parsing."""

from __future__ import annotations

from pathlib import Path

from create_service_slides.tools.docx_parser import parse_order_of_service_docx

SAMPLES_DIR = Path(__file__).resolve().parents[1] / "data" / "sample_oos"


def test_parse_standard_non_communion_resolves_strong_emphasis_and_override() -> None:
    result = parse_order_of_service_docx(
        str(SAMPLES_DIR / "sunday_standard_no_communion.docx")
    )
    assert result["status"] == "success"
    assert result["has_communion"] is False
    assert result["detected_sermon_title"] == "Walking in Watchful Hope"
    assert len(result["detected_hymns"]) == 3
    refs = [s["reference"] for s in result["detected_scriptures"]]
    assert "Psalm 80:1-7, 17-19" in refs
    assert "Mark 13:24-37" in refs

    # Verify StrongEmphasis character style resolved as bold congregation speech
    refrain_paras = [
        p for p in result["paragraphs"] if "God will restore us" in p["full_text"]
    ]
    assert len(refrain_paras) == 2
    assert all(p["has_bold_speech"] for p in refrain_paras)

    # Verify StrongEmphasis overridden by <w:b val="false"/> resolved as non-bold host speech
    opening_para = next(
        p for p in result["paragraphs"] if "Creator of morning light" in p["full_text"]
    )
    host_run = next(r for r in opening_para["runs"] if "Creator of morning light" in r["text"])
    amen_run = next(r for r in opening_para["runs"] if "Amen." in r["text"])
    assert host_run["is_bold"] is False
    assert amen_run["is_bold"] is True


def test_parse_advent_multi_reading_and_canticle() -> None:
    result = parse_order_of_service_docx(
        str(SAMPLES_DIR / "advent_multi_reading_canticle.docx")
    )
    assert result["status"] == "success"
    assert result["has_communion"] is False
    scriptures = {s["reference"]: s for s in result["detected_scriptures"]}
    assert scriptures["Luke 1:46-54"]["kind"] == "canticle"
    assert scriptures["Luke 1:46-54"]["read_together"] is True
    assert "Isaiah 61:1-4, 8-11" in scriptures
    assert "Luke 4:16-20" in scriptures
    assert any(h["inline_lyrics"] for h in result["detected_hymns"])


def test_parse_communion_sunday_detects_communion() -> None:
    result = parse_order_of_service_docx(
        str(SAMPLES_DIR / "sunday_with_communion.docx")
    )
    assert result["status"] == "success"
    assert result["has_communion"] is True
    assert len(result["communion_evidence"]) >= 1


def test_parse_missing_file_returns_guided_error(tmp_path: Path) -> None:
    result = parse_order_of_service_docx(str(tmp_path / "missing.docx"))
    assert result["status"] == "error"
    assert result["error_code"] == "DOCX_FILE_NOT_FOUND"
    assert "upload" in result["recovery_instructions"].lower()


def test_parse_corrupted_docx_returns_guided_error(tmp_path: Path) -> None:
    bad_file = tmp_path / "broken.docx"
    bad_file.write_text("not a zip archive", encoding="utf-8")
    result = parse_order_of_service_docx(str(bad_file))
    assert result["status"] == "error"
    assert result["error_code"] == "CORRUPTED_DOCX_ARCHIVE"
    assert ".docx" in result["recovery_instructions"]
