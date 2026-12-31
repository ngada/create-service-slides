"""Pytest wrapper executing the full golden dataset regression evaluation suite."""

from __future__ import annotations

from evals.run_evals import evaluate_golden_dataset


def test_golden_evaluation_suite_passes_100_percent() -> None:
    scorecard = evaluate_golden_dataset()
    assert scorecard["all_passed"] is True, f"Golden eval regressions: {scorecard['results']}"
    assert scorecard["pass_rate"] == 1.0
    assert scorecard["total_cases"] >= 3
