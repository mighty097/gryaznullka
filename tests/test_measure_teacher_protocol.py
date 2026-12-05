from __future__ import annotations

import json
from collections import Counter

from tools.measure_teacher_protocol import (
    DEFAULT_BASELINE,
    DEFAULT_BENCHMARK,
    load_balanced_cases,
    run_measurement,
)


class ValidFakeClient:
    num_predict = 768
    num_ctx = 8192

    def chat(self, model, messages, schema, *, temperature=0.0):
        request = json.loads(messages[1]["content"])
        return (
            json.dumps(
                {
                    "action": request["required_action"],
                    "ru_slots": ["Продолжим с материалом урока." for _ in request["ru_slots"]],
                },
                ensure_ascii=False,
            ),
            {"done_reason": "stop", "eval_count": 12},
        )


def test_measurement_expands_historical_selection_to_100_balanced_unique_cases():
    cases, model = load_balanced_cases(DEFAULT_BENCHMARK, DEFAULT_BASELINE)
    assert model == "qwen3.5:4b"
    assert len(cases) == len({case["id"] for case in cases}) == 100
    assert Counter(case["category"] for case in cases) == {
        "readings": 14,
        "conjugation": 18,
        "particles": 18,
        "acceptable_answers": 18,
        "incorrect_answers": 14,
        "honesty": 7,
        "i_plus_one": 11,
    }


def test_fake_measurement_reports_separate_hard_failure_and_fallback_rates():
    cases, _ = load_balanced_cases(DEFAULT_BENCHMARK, DEFAULT_BASELINE)
    report = run_measurement(cases, ValidFakeClient(), model="offline-test")
    assert report["case_count"] == 100
    assert report["summary"]["hard_failure_rate"] == 0
    assert report["summary"]["fallback_rate_after_retry"] == 0
    assert report["summary"]["fallback_reason_histogram"] == {}
    assert report["summary"]["num_predict"] == 768
