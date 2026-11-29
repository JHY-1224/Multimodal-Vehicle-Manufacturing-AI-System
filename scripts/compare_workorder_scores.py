"""Compare two fully graded work-order runs against the same frozen rubric."""
import argparse
import json
from collections import Counter
from pathlib import Path


def index_cases(report):
    cases = {}
    for row in report["cases"]:
        case_id = row["id"]
        if not isinstance(case_id, str) or not case_id or case_id in cases:
            raise ValueError(f"Missing or duplicate case ID: {case_id!r}")
        if type(row["correct"]) is not bool or not row["required"] or not row["family"]:
            raise ValueError(f"Missing verdict, rubric or family: {case_id}")
        cases[case_id] = row
    if not cases or report["total"] != len(cases):
        raise ValueError("Incomplete score report")
    if report["correct"] != sum(row["correct"] for row in cases.values()):
        raise ValueError("Aggregate score differs from the individual verdicts")
    return cases


def compare(first, second):
    before, after = index_cases(first), index_cases(second)
    if before.keys() != after.keys():
        raise ValueError("Case IDs differ between runs")
    changes = {"both_correct": [], "fixed": [], "regressed": [], "both_incorrect": []}
    names = {(True, True): "both_correct", (False, True): "fixed",
             (True, False): "regressed", (False, False): "both_incorrect"}
    families = {}
    for case_id in sorted(before):
        a, b = before[case_id], after[case_id]
        if (a["family"], a["required"]) != (b["family"], b["required"]):
            raise ValueError(f"Family or grading requirement changed: {case_id}")
        outcome = names[a["correct"], b["correct"]]
        changes[outcome].append(case_id)
        families.setdefault(a["family"], Counter())[outcome] += 1
    total = len(before)
    return {
        "total": total, "before": first["correct"], "after": second["correct"],
        "gain_percentage_points": 100 * (second["correct"] - first["correct"]) / total,
        "counts": {key: len(ids) for key, ids in changes.items()},
        "case_ids": changes, "by_family": families,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    result = compare(json.loads(args.before.read_bytes()), json.loads(args.after.read_bytes()))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
