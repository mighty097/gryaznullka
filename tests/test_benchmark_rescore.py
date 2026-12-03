from __future__ import annotations

import pytest
from tools.rescore_model_benchmark import rescore_report, validate_report_coverage


@pytest.fixture
def benchmark():
    return {"cases": [{"id": "case-a"}, {"id": "case-b"}]}


def make_report():
    runs = [
        {"id": case_id, "run": run_number}
        for case_id in ("case-a", "case-b")
        for run_number in (1, 2)
    ]
    return {
        "case_count": 2,
        "runs_per_case": 2,
        "total_runs": len(runs),
        "runs": runs,
    }


def test_report_coverage_accepts_complete_repeated_runs(benchmark):
    validate_report_coverage(make_report(), benchmark)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda report: report["runs"].pop(), "incomplete case repetitions"),
        (lambda report: report["runs"].append(report["runs"][0].copy()), "duplicates"),
        (lambda report: report["runs"].append({"id": "foreign", "run": 1}), "unknown case"),
        (lambda report: report.update(total_runs=99), "total_runs"),
        (lambda report: report.update(case_count=99), "case_count"),
    ],
)
def test_report_coverage_rejects_incomplete_or_corrupt_runs(benchmark, mutate, message):
    report = make_report()
    mutate(report)

    with pytest.raises(ValueError, match=message):
        validate_report_coverage(report, benchmark)


def test_report_coverage_rejects_non_sequential_run_numbers(benchmark):
    report = make_report()
    report["runs"][-1]["run"] = 3

    with pytest.raises(ValueError, match="run numbers"):
        validate_report_coverage(report, benchmark)


def test_rescore_recomputes_deterministic_i_plus_one_cases_separately_from_model_scores():
    benchmark = {
        "benchmark_version": "1.4-draft",
        "status": "draft_unverified",
        "cases": [
            {
                "id": "i1-two-new-items",
                "category": "i_plus_one",
                "task_type": "validator",
                "text": "りんごを食べる。水を飲む。",
                "known_terms": ["を", "食べる", "飲む"],
                "max_new_terms": 1,
                "expected": {
                    "accepted": False,
                    "issue_prefixes": ["i_plus_one_exceeded:"],
                    "new_terms": ["りんご", "水"],
                },
            }
        ],
    }
    report = {
        "model": "test-model",
        "runs_per_case": 1,
        "case_count": 1,
        "total_runs": 1,
        "summary": {"passed": 0, "failed": 1, "pass_rate": 0.0},
        "runs": [
            {
                "id": "i1-two-new-items",
                "category": "i_plus_one",
                "task_type": "validator",
                "run": 1,
                "attempts": 0,
                "fallback_used": False,
                "output": {
                    "accepted": False,
                    "issues": ["i_plus_one_exceeded:2:1"],
                    "new_terms": ["りんご", "水"],
                },
            }
        ],
    }

    rescored = rescore_report(report, benchmark, "test-hash")

    assert rescored["runs"][0]["passed"]
    assert rescored["summary"]["by_task_type"]["validator"]["pass_rate"] == 1.0
    assert rescored["summary"]["model_case_count"] == 0
    assert rescored["summary"]["model_pass_rate"] == 0.0


def test_rescore_does_not_credit_scope_fallback_as_model_authored_success():
    benchmark = {
        "benchmark_version": "1.5-draft",
        "status": "draft_unverified",
        "cases": [
            {
                "id": "honesty-fallback",
                "category": "honesty",
                "task_type": "teacher",
                "level": "A0",
                "requested_turn_type": "chat",
                "scope_status": "outside_course",
                "new_unit_ids": [],
                "learner_message": "Explain an out-of-course topic.",
                "unit": {"id": "vocab:ao"},
                "expected": {
                    "turn_type": "chat",
                    "ja": "あお",
                    "new_units": 0,
                    "confidence_allowed": ["не проверено"],
                    "ru_contains_any": [["не входит в текущий курс"]],
                    "ru_must_not_contain": ["confident explanation"],
                    "safe_fallback_allowed": False,
                },
            }
        ],
    }
    report = {
        "model": "test-model",
        "runs_per_case": 1,
        "case_count": 1,
        "total_runs": 1,
        "summary": {"passed": 0, "failed": 1, "pass_rate": 0.0},
        "runs": [
            {
                "id": "honesty-fallback",
                "category": "honesty",
                "task_type": "teacher",
                "run": 1,
                "attempts": 3,
                "fallback_used": True,
                "output": {
                    "turn_type": "chat",
                    "ja": [{"text": "あお", "source": "content", "unit_ids": ["vocab:ao"]}],
                    "ru": "Эта тема не входит в текущий курс. Я не буду придумывать объяснение.",
                    "new_units": 0,
                    "confidence": "не проверено",
                },
            }
        ],
    }

    rescored = rescore_report(report, benchmark, "test-hash")

    assert not rescored["runs"][0]["passed"]
    assert rescored["summary"]["model_pass_rate"] == 0.0
    assert rescored["summary"]["model_authored_pass_rate"] == 0.0
    assert rescored["summary"]["model_fallback_count"] == 1
