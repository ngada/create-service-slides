"""Executable golden dataset evaluation runner for CI regression gating."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from create_service_slides.config.settings import get_settings
from create_service_slides.observability.logging import configure_logging, get_structured_logger
from create_service_slides.schemas import (
    BIRTHDAYS_SLIDE_NUMBER,
    COMMUNION_SLIDE_NUMBERS,
    CONGREGATION_TEXT_HEX,
    GUIDE_SLIDE_NUMBER,
    THE_GRACE_BG_HEX,
    BirthdayEntry,
    FetchScriptureOutput,
    ParseOrderOfServiceOutput,
    SearchSongLyricsOutput,
)
from create_service_slides.tools import (
    build_slide_deck_spec,
    compile_google_slides_batch_requests,
    create_worship_google_slides_deck,
    fetch_biblegateway_nrsva_passage,
    parse_order_of_service_docx,
    search_worship_song_lyrics,
    validate_slide_deck_compliance,
)

logger = get_structured_logger("evals.run_evals")


def evaluate_golden_dataset(dataset_path: Path | None = None) -> dict[str, Any]:
    """Run all golden regression scenarios and return a structured scorecard."""
    settings = get_settings()
    path = dataset_path or (settings.project_root / "evals" / "golden_dataset.json")
    dataset = json.loads(path.read_text(encoding="utf-8"))

    results: list[dict[str, Any]] = []
    passed_count = 0

    for case in dataset["cases"]:
        case_id = case["id"]
        failures: list[str] = []
        docx_path = settings.project_root / case["docx_fixture"]
        expected = case["expected"]

        parsed_raw = parse_order_of_service_docx(str(docx_path))
        if parsed_raw.get("status") != "success":
            failures.append(f"parse_order_of_service_docx failed: {parsed_raw}")
            results.append({"id": case_id, "passed": False, "failures": failures})
            continue
        parsed = ParseOrderOfServiceOutput.model_validate(parsed_raw)

        if parsed.has_communion != expected["has_communion"]:
            failures.append(
                f"Expected has_communion={expected['has_communion']}, got {parsed.has_communion}"
            )
        if len(parsed.detected_hymns) < expected["min_hymn_count"]:
            failures.append(
                f"Expected >= {expected['min_hymn_count']} hymns, got {len(parsed.detected_hymns)}"
            )

        scriptures: dict[str, FetchScriptureOutput] = {}
        for ref in parsed.detected_scriptures:
            raw_s = fetch_biblegateway_nrsva_passage(
                ref.reference, "NRSVA", allow_live_fetch=False
            )
            if raw_s.get("status") == "success":
                scriptures[ref.reference] = FetchScriptureOutput.model_validate(raw_s)

        for req_ref in expected["required_scriptures"]:
            if req_ref not in scriptures:
                failures.append(f"Missing required NRSVA scripture: {req_ref}")

        songs: dict[str, SearchSongLyricsOutput] = {}
        sample_lib = str(settings.project_root / "data" / "song_library")
        for hymn in parsed.detected_hymns:
            raw_song = search_worship_song_lyrics(
                hymn.title,
                hymn.hymnbook,
                hymn.number,
                hymn.inline_lyrics,
                library_dir=sample_lib,
                allow_web_fallback=False,
            )
            if raw_song.get("status") == "success":
                songs[hymn.title] = SearchSongLyricsOutput.model_validate(raw_song)

        birthdays = [BirthdayEntry(**b) for b in case.get("birthdays", [])]
        deck_spec = build_slide_deck_spec(
            parsed_oos=parsed,
            service_date=case["service_date"],
            scriptures_by_ref=scriptures,
            songs_by_title=songs,
            birthdays=birthdays,
            bible_reader=case.get("bible_reader"),
            notices=case.get("notices"),
        )
        spec_dict = deck_spec.model_dump()
        compliance = validate_slide_deck_compliance(spec_dict)
        if compliance["passed"] != expected["compliance_passed"]:
            failures.append(f"Compliance check failed: {compliance['issues']}")

        present_nums = {
            s.template_slide_number for s in deck_spec.slides if s.template_slide_number
        }
        if expected["guide_slide_deleted"] and GUIDE_SLIDE_NUMBER not in deck_spec.deleted_template_slides:
            failures.append("Slide 1 (Guide) was not marked for deletion.")

        if expected["communion_slides_present"]:
            for num in COMMUNION_SLIDE_NUMBERS:
                if num not in present_nums or num in deck_spec.deleted_template_slides:
                    failures.append(f"Expected Communion Slide {num} retained.")
        else:
            for num in COMMUNION_SLIDE_NUMBERS:
                if num in present_nums or num not in deck_spec.deleted_template_slides:
                    failures.append(f"Expected Communion Slide {num} deleted.")

        if expected["birthdays_slide_present"]:
            if BIRTHDAYS_SLIDE_NUMBER not in present_nums:
                failures.append("Expected Birthday Slide 32 retained.")
            if expected.get("intercession_notes_include_birthdays"):
                intercession = [s for s in deck_spec.slides if s.section_type == "intercession"]
                if not any("Birthdays:" in (s.speaker_notes or "") for s in intercession):
                    failures.append("Slide 19 speaker notes missing Birthdays section.")
        else:
            if BIRTHDAYS_SLIDE_NUMBER in present_nums or BIRTHDAYS_SLIDE_NUMBER not in deck_spec.deleted_template_slides:
                failures.append("Expected Birthday Slide 32 deleted.")

        if expected["requires_blue_congregation_runs"]:
            has_blue = any(
                r.color_hex == CONGREGATION_TEXT_HEX and r.bold
                for s in deck_spec.slides
                for r in s.body_runs
            )
            if not has_blue:
                failures.append("No Blue Bold (#0000FF) congregation runs found.")

        if expected["requires_superscript_verses"]:
            has_sup = any(
                r.superscript for s in deck_spec.slides for r in s.body_runs
            )
            if not has_sup:
                failures.append("No superscript scripture verse runs found.")

        if expected["requires_purple_grace_slide"]:
            has_purple = any(
                s.section_type == "the_grace" and s.background_hex == THE_GRACE_BG_HEX
                for s in deck_spec.slides
            )
            if not has_purple:
                failures.append("Missing Purple (#7030A0) The Grace slide.")

        compiled = compile_google_slides_batch_requests(spec_dict)
        hitl_pause = create_worship_google_slides_deck(
            deck_spec=spec_dict, compiled_plan=compiled, human_approved=False
        )
        if hitl_pause["status"] != "pending_confirmation":
            failures.append("HITL gate failed to pause before creating Google Slides.")

        case_passed = len(failures) == 0
        if case_passed:
            passed_count += 1
        results.append(
            {
                "id": case_id,
                "passed": case_passed,
                "slide_count": len(deck_spec.slides),
                "batch_request_count": compiled["batch_request_count"],
                "failures": failures,
            }
        )

    scorecard = {
        "suite_name": dataset["suite_name"],
        "total_cases": len(results),
        "passed_cases": passed_count,
        "pass_rate": round(passed_count / max(1, len(results)), 4),
        "all_passed": passed_count == len(results),
        "results": results,
    }
    logger.info(
        "Completed golden dataset evaluation suite",
        extra={"event_type": "eval_suite_completed", "metadata": scorecard},
    )
    return scorecard


def main() -> int:
    configure_logging()
    scorecard = evaluate_golden_dataset()
    return 0 if scorecard["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
