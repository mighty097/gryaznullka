"""Re-evaluate saved raw model outputs against the current benchmark rubric."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

try:
    from .run_model_benchmark import (
        evaluate_feedback_output,
        evaluate_teacher_output,
        evaluate_validator_output,
        validate_benchmark_dataset,
    )
except ImportError:  # Support direct execution as `python tools/rescore_model_benchmark.py`.
    from run_model_benchmark import (
        evaluate_feedback_output,
        evaluate_teacher_output,
        evaluate_validator_output,
        validate_benchmark_dataset,
    )


def validate_report_coverage(report: dict[str, Any], benchmark: dict[str, Any]) -> None:
    """Reject incomplete, duplicated or foreign runs before calculating a score."""
    runs = report.get("runs")
    if not isinstance(runs, list) or not runs:
        raise ValueError("benchmark report must contain a non-empty runs list")

    known_ids = {case["id"] for case in benchmark["cases"]}
    observed_ids: set[str] = set()
    run_numbers: dict[str, set[int]] = defaultdict(set)
    counts: Counter[str] = Counter()
    for result in runs:
        case_id = result.get("id")
        if case_id not in known_ids:
            raise ValueError(f"benchmark report contains unknown case id: {case_id!r}")
        run_number = result.get("run")
        if type(run_number) is not int or run_number < 1:
            raise ValueError(f"benchmark run {case_id!r} has an invalid run number")
        if run_number in run_numbers[case_id]:
            raise ValueError(f"benchmark report duplicates {case_id!r} run {run_number}")
        run_numbers[case_id].add(run_number)
        observed_ids.add(case_id)
        counts[case_id] += 1

    expected_runs = report.get("runs_per_case")
    if type(expected_runs) is not int or expected_runs < 1:
        raise ValueError("benchmark report must declare a positive runs_per_case")
    if any(count != expected_runs for count in counts.values()):
        incomplete = {case_id: count for case_id, count in counts.items() if count != expected_runs}
        raise ValueError(f"benchmark report has incomplete case repetitions: {incomplete}")
    expected_numbers = set(range(1, expected_runs + 1))
    if any(numbers != expected_numbers for numbers in run_numbers.values()):
        raise ValueError("benchmark run numbers must cover 1..runs_per_case for every case")

    case_count = report.get("case_count")
    if type(case_count) is not int or case_count != len(observed_ids):
        raise ValueError(
            f"benchmark case_count does not match observed cases: "
            f"declared={case_count!r}, observed={len(observed_ids)}"
        )
    if report.get("total_runs") != len(runs):
        raise ValueError(
            f"benchmark total_runs does not match run records: "
            f"declared={report.get('total_runs')!r}, observed={len(runs)}"
        )


def rescore_report(
    report: dict[str, Any], benchmark: dict[str, Any], benchmark_sha256: str
) -> dict[str, Any]:
    validate_benchmark_dataset(benchmark)
    validate_report_coverage(report, benchmark)
    cases = {case["id"]: case for case in benchmark["cases"]}
    for result in report["runs"]:
        case = cases[result["id"]]
        output = result.get("output") or {}
        if case["task_type"] == "teacher":
            result["checks"] = evaluate_teacher_output(
                case["expected"], output, bool(result.get("fallback_used"))
            )
        elif case["task_type"] == "feedback":
            result["checks"] = evaluate_feedback_output(
                case["expected"],
                output,
                set(case["allowed_corrections"]),
                bool(result.get("fallback_used")),
            )
        else:
            result["checks"] = evaluate_validator_output(case["expected"], output)
        result["passed"] = all(result["checks"].values())

    total = len(report["runs"])
    passed = sum(bool(result["passed"]) for result in report["runs"])
    categories: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for result in report["runs"]:
        categories[result["category"]].append(result)
    category_summary = {}
    for category, results in sorted(categories.items()):
        category_passed = sum(bool(result["passed"]) for result in results)
        category_summary[category] = {
            "passed": category_passed,
            "failed": len(results) - category_passed,
            "pass_rate": round(category_passed / len(results), 4),
        }
    task_type_summary = {}
    for task_type in sorted({result["task_type"] for result in report["runs"]}):
        task_results = [result for result in report["runs"] if result["task_type"] == task_type]
        task_passed = sum(bool(result["passed"]) for result in task_results)
        task_type_summary[task_type] = {
            "passed": task_passed,
            "failed": len(task_results) - task_passed,
            "pass_rate": round(task_passed / len(task_results), 4),
        }
    model_results = [result for result in report["runs"] if result["task_type"] != "validator"]
    model_first_attempts = [result for result in model_results if result.get("attempts") == 1]
    json_contract_records = [
        result.get("metrics", {}).get("json_contract")
        for result in model_results
        if isinstance(result.get("metrics", {}).get("json_contract"), dict)
    ]
    model_authored_passed = sum(
        bool(result["passed"]) and not result.get("fallback_used") for result in model_results
    )

    report["original_summary"] = report.get("original_summary", report["summary"])
    report["summary"] = {
        **report["summary"],
        "passed": passed,
        "failed": total - passed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "first_attempt_passed": sum(
            bool(result["passed"]) and result.get("attempts") == 1 for result in report["runs"]
        ),
        "first_attempt_pass_rate": round(
            sum(bool(result["passed"]) for result in model_first_attempts) / len(model_results),
            4,
        )
        if model_results
        else 0.0,
        "by_category": category_summary,
        "by_task_type": task_type_summary,
        "model_case_count": len(model_results),
        "model_passed": sum(bool(result["passed"]) for result in model_results),
        "model_pass_rate": round(
            sum(bool(result["passed"]) for result in model_results) / len(model_results), 4
        )
        if model_results
        else 0.0,
        "model_authored_passed": model_authored_passed,
        "model_authored_pass_rate": round(model_authored_passed / len(model_results), 4)
        if model_results
        else 0.0,
        "model_fallback_count": sum(bool(result.get("fallback_used")) for result in model_results),
        "model_first_attempt_passed": sum(
            bool(result["passed"]) for result in model_first_attempts
        ),
        "model_first_attempt_pass_rate": round(
            sum(bool(result["passed"]) for result in model_first_attempts) / len(model_results),
            4,
        )
        if model_results
        else 0.0,
        "json_contract_recorded_runs": len(json_contract_records),
        "json_contract_any_valid_runs": sum(
            bool(item.get("any_valid")) for item in json_contract_records
        ),
        "json_contract_first_response_valid_runs": sum(
            item.get("first_response_valid") is True for item in json_contract_records
        ),
    }
    report["rescored_with"] = "current benchmark rubric"
    report["rescored_benchmark_sha256"] = benchmark_sha256
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path, help="saved result JSON with raw outputs")
    parser.add_argument("--benchmark", type=Path, default=Path("eval/benchmark_v1.yaml"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    benchmark_text = args.benchmark.read_text(encoding="utf-8")
    benchmark = yaml.safe_load(benchmark_text)
    digest = hashlib.sha256(benchmark_text.encode("utf-8")).hexdigest()
    report = json.loads(args.result.read_text(encoding="utf-8"))
    rescored = rescore_report(report, benchmark, digest)
    output = args.output or args.result.with_name(args.result.stem + "_rescored.json")
    output.write_text(json.dumps(rescored, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = rescored["summary"]
    print(
        f"{rescored['model']}: {summary['passed']}/{len(rescored['runs'])} "
        f"({summary['pass_rate']:.1%})"
    )
    print(f"Results: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
