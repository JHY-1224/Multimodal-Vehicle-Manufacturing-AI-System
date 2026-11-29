import pytest

from scripts.compare_workorder_scores import compare


def report(marks):
    return {"total": len(marks), "correct": sum(marks), "cases": [
        {"id": str(i), "family": "膜厚", "required": "列出有效测点", "correct": mark}
        for i, mark in enumerate(marks)
    ]}


def test_paired_score_retains_regressions_when_totals_match():
    first = report([False, True, True, False])
    second = report([True, False, True, False])
    second["cases"].reverse()
    result = compare(first, second)
    assert result["gain_percentage_points"] == 0
    assert result["case_ids"] == {
        "both_correct": ["2"], "regressed": ["1"], "fixed": ["0"], "both_incorrect": ["3"]}


@pytest.mark.parametrize(("key", "value"), [("id", "0"), ("id", "new"),
                                            ("correct", 1), ("required", "另一标准")])
def test_incomparable_reports_fail(key, value):
    first, second = report([True, False]), report([True, False])
    second["cases"][1][key] = value
    with pytest.raises(ValueError):
        compare(first, second)
