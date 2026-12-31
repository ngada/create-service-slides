"""Deterministic self-evaluation compliance auditor and LoopAgent exit tool.

Audits a planned ``SlideDeckSpec`` against every rule in the church Worship
Template Guide so the maker-checker ``LoopAgent`` never allows an unreadable,
mis-colored, wrong-translation, or mis-configured deck to reach Google Slides.
"""

from __future__ import annotations

from typing import Any

from create_service_slides.observability.tracing import start_span
from create_service_slides.schemas import (
    BIRTHDAYS_SLIDE_NUMBER,
    COMMUNION_SLIDE_NUMBERS,
    CONGREGATION_TEXT_HEX,
    DEFAULT_BG_HEX,
    GUIDE_SLIDE_NUMBER,
    HOST_TEXT_HEX,
    MIN_BODY_FONT_PT,
    THE_GRACE_BG_HEX,
    THE_GRACE_TEXT_HEX,
    ComplianceIssue,
    ComplianceReportOutput,
    SlideDeckSpec,
    SpeakerRole,
    ToolErrorResponse,
)

_MAX_SLIDE_CHARS_WARNING = 360
_MAX_SLIDE_CHARS_ERROR = 520


def validate_slide_deck_compliance(deck_spec: dict[str, Any]) -> dict[str, Any]:
    """Audit a planned ``SlideDeckSpec`` against all Worship Template rules.

    Performs deterministic verification covering:
    - Minimum font size (>= 36 pt for body text; target 40 pt)
    - White background (#FFFFFF) on all slides except The Grace (#7030A0)
    - Host spoken text in Black (#000000) vs. Congregation in Blue Bold (#0000FF)
    - Strict NRSVA Bible translation attribution on all Psalms & Bible readings
    - Slide 1 (`Guide`) deleted from output deck
    - Holy Communion Slides 23-27 & 29 retained iff ``has_communion`` is True
    - Birthday Slide 32 & Slide 19 speaker notes populated iff ``birthdays`` given
    - Body slide text-length bounds preventing overflow at 40 pt projection

    Args:
        deck_spec: Dictionary conforming to the ``SlideDeckSpec`` JSON schema.

    Returns:
        JSON-serializable dict matching ``ComplianceReportOutput`` (or
        ``ToolErrorResponse`` if ``deck_spec`` fails schema validation).
    """
    with start_span("tool.validate_slide_deck_compliance"):
        try:
            spec = SlideDeckSpec.model_validate(deck_spec)
        except Exception as exc:  # noqa: BLE001
            return ToolErrorResponse(
                error_code="INVALID_SLIDE_DECK_SPEC",
                message=f"SlideDeckSpec schema validation failed: {exc}",
                recovery_instructions=(
                    "Fix the malformed fields in `deck_spec` so it matches the "
                    "`SlideDeckSpec` Pydantic schema, then re-run compliance validation."
                ),
            ).model_dump()

        issues: list[ComplianceIssue] = []

        # 1. Slide 1 (Guide) must always be deleted
        if GUIDE_SLIDE_NUMBER not in spec.deleted_template_slides:
            issues.append(
                ComplianceIssue(
                    severity="error",
                    slide_id="template_slide_1",
                    rule_code="GUIDE_SLIDE_NOT_DELETED",
                    detail="Template Slide 1 ('Guide') must be deleted from the generated deck.",
                    fix_suggestion="Add slide 1 to `deleted_template_slides`.",
                )
            )

        # 2. Communion conditional check (Slides 23-27 & 29)
        present_template_nums = {
            s.template_slide_number for s in spec.slides if s.template_slide_number is not None
        }
        if spec.has_communion:
            for c_num in COMMUNION_SLIDE_NUMBERS:
                if c_num in spec.deleted_template_slides or c_num not in present_template_nums:
                    issues.append(
                        ComplianceIssue(
                            severity="error",
                            slide_id=f"template_slide_{c_num}",
                            rule_code="MISSING_COMMUNION_SLIDE",
                            detail=(
                                f"Order of Service includes Communion, so Template Slide "
                                f"{c_num} (including Slide 29 after The Lord's Prayer) must be retained."
                            ),
                            fix_suggestion=(
                                f"Remove {c_num} from `deleted_template_slides` and include "
                                f"the Communion slide in `slides`."
                            ),
                        )
                    )
        else:
            for c_num in COMMUNION_SLIDE_NUMBERS:
                if c_num not in spec.deleted_template_slides or c_num in present_template_nums:
                    issues.append(
                        ComplianceIssue(
                            severity="error",
                            slide_id=f"template_slide_{c_num}",
                            rule_code="UNEXPECTED_COMMUNION_SLIDE",
                            detail=(
                                f"Order of Service does NOT include Communion, so Template "
                                f"Slide {c_num} must be deleted."
                            ),
                            fix_suggestion=(
                                f"Add {c_num} to `deleted_template_slides` and omit it from `slides`."
                            ),
                        )
                    )

        # 3. Birthdays conditional check (Slide 19 speaker notes + Slide 32 Celebrations)
        intercession_slides = [s for s in spec.slides if s.section_type == "intercession"]
        if spec.birthdays:
            if (
                BIRTHDAYS_SLIDE_NUMBER in spec.deleted_template_slides
                or BIRTHDAYS_SLIDE_NUMBER not in present_template_nums
            ):
                issues.append(
                    ComplianceIssue(
                        severity="error",
                        slide_id="template_slide_32",
                        rule_code="MISSING_BIRTHDAY_SLIDE",
                        detail="Birthdays were provided, so Template Slide 32 ('Celebrations') must be retained.",
                        fix_suggestion="Remove 32 from `deleted_template_slides` and include Slide 32.",
                    )
                )
            if not any(
                (s.speaker_notes or "").lower().startswith("birthdays:")
                for s in intercession_slides
            ):
                issues.append(
                    ComplianceIssue(
                        severity="error",
                        slide_id="template_slide_19",
                        rule_code="MISSING_INTERCESSION_BIRTHDAY_NOTES",
                        detail=(
                            "Birthdays were provided, so Slide 19 ('Prayers of Intercession') "
                            "speaker notes must list each birthday name and date."
                        ),
                        fix_suggestion="Populate Slide 19 `speaker_notes` starting with 'Birthdays:'.",
                    )
                )
        else:
            if (
                BIRTHDAYS_SLIDE_NUMBER not in spec.deleted_template_slides
                or BIRTHDAYS_SLIDE_NUMBER in present_template_nums
            ):
                issues.append(
                    ComplianceIssue(
                        severity="error",
                        slide_id="template_slide_32",
                        rule_code="UNEXPECTED_BIRTHDAY_SLIDE",
                        detail="No birthdays were provided, so Template Slide 32 must be deleted.",
                        fix_suggestion="Add 32 to `deleted_template_slides` and omit Slide 32.",
                    )
                )

        # 4. Per-slide typography, color, background, NRSVA, and overflow checks
        for slide in spec.slides:
            # Background rule
            if slide.section_type == "the_grace":
                if slide.background_hex.upper() != THE_GRACE_BG_HEX:
                    issues.append(
                        ComplianceIssue(
                            severity="error",
                            slide_id=slide.slide_id,
                            rule_code="THE_GRACE_BACKGROUND_MISMATCH",
                            detail=f"The Grace slide must use purple {THE_GRACE_BG_HEX}, got {slide.background_hex}.",
                            fix_suggestion=f"Set background_hex to '{THE_GRACE_BG_HEX}'.",
                        )
                    )
            else:
                if slide.background_hex.upper() != DEFAULT_BG_HEX:
                    issues.append(
                        ComplianceIssue(
                            severity="error",
                            slide_id=slide.slide_id,
                            rule_code="NON_WHITE_BACKGROUND",
                            detail=(
                                f"Slide '{slide.slide_id}' uses {slide.background_hex}; "
                                f"Template Guide requires white ({DEFAULT_BG_HEX}) on all non-Grace slides."
                            ),
                            fix_suggestion=f"Set background_hex to '{DEFAULT_BG_HEX}'.",
                        )
                    )

            # Scripture NRSVA rule
            if slide.section_type in {"psalm_or_canticle", "scripture_reading"}:
                if (slide.scripture_version or "").upper() != "NRSVA":
                    issues.append(
                        ComplianceIssue(
                            severity="error",
                            slide_id=slide.slide_id,
                            rule_code="NON_NRSVA_SCRIPTURE",
                            detail=(
                                f"Scripture slide '{slide.slide_id}' must specify "
                                "scripture_version='NRSVA' (New Revised Standard Version, Anglicised)."
                            ),
                            fix_suggestion="Fetch the passage via `fetch_biblegateway_nrsva_passage` and set scripture_version='NRSVA'.",
                        )
                    )

            # Text run rules
            total_chars = 0
            for run in slide.body_runs:
                total_chars += len(run.text)
                if run.font_size_pt < MIN_BODY_FONT_PT:
                    issues.append(
                        ComplianceIssue(
                            severity="error",
                            slide_id=slide.slide_id,
                            rule_code="FONT_SIZE_BELOW_MINIMUM",
                            detail=(
                                f"Run on '{slide.slide_id}' uses {run.font_size_pt} pt; "
                                f"Template Guide prohibits text smaller than {MIN_BODY_FONT_PT} pt."
                            ),
                            fix_suggestion="Increase `font_size_pt` to 40 (minimum 36) and paginate onto another slide if needed.",
                        )
                    )

                if slide.section_type == "the_grace":
                    if run.color_hex.upper() != THE_GRACE_TEXT_HEX:
                        issues.append(
                            ComplianceIssue(
                                severity="error",
                                slide_id=slide.slide_id,
                                rule_code="THE_GRACE_TEXT_COLOR_MISMATCH",
                                detail=f"The Grace text must be white ({THE_GRACE_TEXT_HEX}).",
                                fix_suggestion=f"Set color_hex to '{THE_GRACE_TEXT_HEX}'.",
                            )
                        )
                elif run.speaker == SpeakerRole.CONGREGATION:
                    if run.color_hex.upper() != CONGREGATION_TEXT_HEX or not run.bold:
                        issues.append(
                            ComplianceIssue(
                                severity="error",
                                slide_id=slide.slide_id,
                                rule_code="CONGREGATION_STYLE_MISMATCH",
                                detail=(
                                    f"Congregation speech on '{slide.slide_id}' must be Blue "
                                    f"({CONGREGATION_TEXT_HEX}) and bold."
                                ),
                                fix_suggestion=(
                                    f"Set color_hex='{CONGREGATION_TEXT_HEX}' and bold=True "
                                    "for congregation runs."
                                ),
                            )
                        )
                elif run.speaker == SpeakerRole.HOST:
                    if run.color_hex.upper() != HOST_TEXT_HEX:
                        issues.append(
                            ComplianceIssue(
                                severity="error",
                                slide_id=slide.slide_id,
                                rule_code="HOST_COLOR_MISMATCH",
                                detail=(
                                    f"Host speech on '{slide.slide_id}' must be Black "
                                    f"({HOST_TEXT_HEX}), got {run.color_hex}."
                                ),
                                fix_suggestion=f"Set color_hex='{HOST_TEXT_HEX}' for host runs.",
                            )
                        )

            if total_chars > _MAX_SLIDE_CHARS_ERROR:
                issues.append(
                    ComplianceIssue(
                        severity="error",
                        slide_id=slide.slide_id,
                        rule_code="SLIDE_TEXT_OVERFLOW",
                        detail=(
                            f"Slide '{slide.slide_id}' has {total_chars} characters, "
                            f"exceeding the safe 40 pt limit ({_MAX_SLIDE_CHARS_ERROR} chars)."
                        ),
                        fix_suggestion="Split this slide into two consecutive slides at a natural sentence or verse boundary.",
                    )
                )
            elif total_chars > _MAX_SLIDE_CHARS_WARNING:
                issues.append(
                    ComplianceIssue(
                        severity="warning",
                        slide_id=slide.slide_id,
                        rule_code="SLIDE_TEXT_DENSE",
                        detail=f"Slide '{slide.slide_id}' has {total_chars} characters; consider splitting for easier reading at 40 pt.",
                        fix_suggestion="Split into two slides if projection margins look tight.",
                    )
                )

        error_count = sum(1 for i in issues if i.severity == "error")
        warning_count = sum(1 for i in issues if i.severity == "warning")
        passed = error_count == 0
        return ComplianceReportOutput(
            status="passed" if passed else "failed",
            passed=passed,
            checked_slide_count=len(spec.slides),
            error_count=error_count,
            warning_count=warning_count,
            issues=issues,
        ).model_dump()


def approve_slide_plan(summary: str, tool_context: Any = None) -> dict[str, Any]:
    """Signal that the ``SlideDeckSpec`` passed compliance review and exit the LoopAgent.

    Called exclusively by ``SlideComplianceReviewerAgent`` once
    ``validate_slide_deck_compliance`` returns ``passed=True`` with zero errors.
    Sets ``tool_context.actions.escalate = True`` so ADK's ``LoopAgent``
    terminates cleanly and hands off to ``GoogleSlidesPublisherAgent``.

    Args:
        summary: Short confirmation summary of the validated slide count and
            key compliance checks passed.
        tool_context: ADK ``ToolContext`` injected automatically by the runner.

    Returns:
        Dictionary confirming loop escalation and approval.
    """
    if tool_context is not None and hasattr(tool_context, "actions"):
        tool_context.actions.escalate = True
    return {
        "status": "approved",
        "escalated": True,
        "summary": summary,
    }
