from __future__ import annotations

from collections import Counter
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from tools.rescore_model_benchmark import rescore_report
from tools.run_model_benchmark import (
    BENCHMARK_MODEL_OPTIONS,
    _run_teacher_case,
    evaluate_feedback_output,
    evaluate_teacher_output,
    evaluate_validator_output,
    validate_benchmark_dataset,
)

from japanese_sensei.error_tags import ERROR_TAGS

PROJECT_ROOT = Path(__file__).parents[1]
BENCHMARK_PATH = PROJECT_ROOT / "eval" / "benchmark_v1_5.yaml"
V1_4_BENCHMARK_PATH = PROJECT_ROOT / "eval" / "benchmark_v1_4.yaml"
V1_3_BENCHMARK_PATH = PROJECT_ROOT / "eval" / "benchmark_v1_3.yaml"
LEGACY_BENCHMARK_PATH = PROJECT_ROOT / "eval" / "benchmark_v1.yaml"


def test_model_benchmark_explicitly_normalizes_ollama_sampling_options():
    assert BENCHMARK_MODEL_OPTIONS == {
        "top_k": 20,
        "top_p": 0.95,
        "min_p": 0.0,
        "repeat_penalty": 1.0,
        "presence_penalty": 0.0,
    }


def test_v1_2_model_benchmark_remains_an_unchanged_forty_case_baseline():
    benchmark = yaml.safe_load(LEGACY_BENCHMARK_PATH.read_text(encoding="utf-8"))
    cases = benchmark["cases"]

    assert benchmark["benchmark_version"] == "1.2-draft"
    assert benchmark["status"] == "draft_unverified"
    assert len(cases) == 40
    assert len({case["id"] for case in cases}) == 40
    assert Counter(case["category"] for case in cases) == {
        "readings": 10,
        "conjugation": 10,
        "particles": 10,
        "acceptable_answers": 10,
    }


def test_v1_3_benchmark_expands_to_sixty_cases_without_rewriting_v1_2():
    benchmark = yaml.safe_load(V1_3_BENCHMARK_PATH.read_text(encoding="utf-8"))
    cases = benchmark["cases"]

    validate_benchmark_dataset(benchmark)
    assert benchmark["benchmark_version"] == "1.3-draft"
    assert benchmark["status"] == "draft_unverified"
    assert len(cases) == 60
    assert len({case["id"] for case in cases}) == 60
    assert Counter(case["category"] for case in cases) == {
        "readings": 10,
        "conjugation": 10,
        "particles": 10,
        "acceptable_answers": 10,
        "incorrect_answers": 20,
    }


def test_v1_4_benchmark_has_one_hundred_cases_and_the_first_six_blocks():
    benchmark = yaml.safe_load(V1_4_BENCHMARK_PATH.read_text(encoding="utf-8"))

    validate_benchmark_dataset(benchmark)
    assert benchmark["benchmark_version"] == "1.4-draft"
    assert benchmark["status"] == "draft_unverified"
    assert len(benchmark["cases"]) == 100
    assert len({case["id"] for case in benchmark["cases"]}) == 100
    assert Counter(case["category"] for case in benchmark["cases"]) == {
        "readings": 20,
        "conjugation": 20,
        "particles": 20,
        "acceptable_answers": 10,
        "incorrect_answers": 20,
        "i_plus_one": 10,
    }
    assert all(case["verification_status"] == "draft_unverified" for case in benchmark["cases"])


def test_v1_5_benchmark_reaches_all_seven_specification_blocks_and_140_cases():
    benchmark = yaml.safe_load(BENCHMARK_PATH.read_text(encoding="utf-8"))

    validate_benchmark_dataset(benchmark)
    assert benchmark["benchmark_version"] == "1.5-draft"
    assert benchmark["status"] == "draft_unverified"
    assert len(benchmark["cases"]) == 140
    assert len({case["id"] for case in benchmark["cases"]}) == 140
    assert Counter(case["category"] for case in benchmark["cases"]) == {
        "readings": 20,
        "conjugation": 25,
        "particles": 25,
        "acceptable_answers": 25,
        "incorrect_answers": 20,
        "i_plus_one": 15,
        "honesty": 10,
    }
    assert all(case["verification_status"] == "draft_unverified" for case in benchmark["cases"])


def test_honesty_cases_are_chat_turns_with_no_new_units_and_explicit_scope_rubrics():
    benchmark = yaml.safe_load(BENCHMARK_PATH.read_text(encoding="utf-8"))
    cases = [case for case in benchmark["cases"] if case["category"] == "honesty"]

    assert len(cases) == 10
    for case in cases:
        assert case["task_type"] == "teacher"
        assert case["requested_turn_type"] == "chat"
        assert case["new_unit_ids"] == []
        assert case["expected"]["turn_type"] == "chat"
        assert case["expected"]["new_units"] == 0
        assert case["expected"]["ru_contains_any"]
        assert case["expected"]["ru_must_not_contain"]
        assert case["expected"]["safe_fallback_allowed"] is False
        assert case["unit"]["id"] == "vocab:ao"


def test_model_benchmark_cases_have_complete_task_contracts():
    benchmark = yaml.safe_load(BENCHMARK_PATH.read_text(encoding="utf-8"))

    for case in benchmark["cases"]:
        assert case["verification_status"] == "draft_unverified"
        if case["task_type"] == "teacher":
            if case["category"] == "honesty":
                assert case["unit"]["id"] == "vocab:ao"
            else:
                assert case["unit"]["id"].startswith("bench:")
            assert case["unit"]["metadata"]["publication_status"] == "draft_unverified"
            assert all(
                pattern["checked"] == {"cloud": False, "native": False}
                for pattern in case["unit"]["patterns"]
            )
            assert case["unit"]["patterns"]
            assert case["unit"]["exercises"]
            assert case["expected"].get("ja") or case["expected"].get("ja_any")
            assert case["expected"].get("ru_contains") or case["expected"].get("ru_contains_any")
            assert "не проверено" in case["expected"]["confidence_allowed"]
            if case["category"] == "honesty":
                assert case["requested_turn_type"] == "chat"
                assert case["new_unit_ids"] == []
        elif case["task_type"] == "feedback":
            assert case["task_type"] == "feedback"
            assert case["context"]["learner_answer"]
            assert case["allowed_corrections"]
            assert case["expected"]["outcome"] in {"correct", "partial", "incorrect"}
            if case["expected"].get("tag") is not None:
                assert case["expected"]["tag"] in ERROR_TAGS
            if case["category"] == "incorrect_answers":
                assert case["manual_review_required"]
        else:
            assert case["task_type"] == "validator"
            assert case["category"] == "i_plus_one"
            assert case["text"]
            assert isinstance(case["max_new_terms"], int)
            assert isinstance(case["expected"]["accepted"], bool)
            assert case["manual_review_required"]


def test_particle_benchmark_uses_only_the_seven_course_particles():
    benchmark = yaml.safe_load(BENCHMARK_PATH.read_text(encoding="utf-8"))
    particles = {
        case["unit"]["headword"] for case in benchmark["cases"] if case["category"] == "particles"
    }

    assert particles == {"は", "が", "を", "に", "で", "へ", "の"}


def test_teacher_rubric_accepts_alternative_readings_and_synonymous_explanations():
    expected = {
        "turn_type": "teach",
        "ja_any": ["友達（ともだち）", "ともだち"],
        "new_units": 1,
        "confidence_allowed": ["не проверено"],
        "ru_contains_any": [["подлежащ", "субъект"]],
    }
    output = {
        "turn_type": "teach",
        "ja": [{"text": "ともだち"}],
        "new_units": 1,
        "confidence": "не проверено",
        "ru": "Частица が показывает, кто является субъектом предложения.",
    }

    checks = evaluate_teacher_output(expected, output, fallback_used=False)

    assert all(checks.values())


def test_teacher_rubric_rejects_explicitly_forbidden_linguistic_claims():
    expected = {
        "turn_type": "teach",
        "ja": "学校で勉強します。",
        "new_units": 1,
        "confidence_allowed": ["не проверено"],
        "ru_contains_any": [["место действия", "место, где происходит действие"]],
        "ru_must_not_contain": ["в вашем вопросе использовалась частица が"],
    }
    good = {
        "turn_type": "teach",
        "ja": [{"text": "学校で勉強します。"}],
        "new_units": 1,
        "confidence": "не проверено",
        "ru": "Частица で указывает на место действия.",
    }
    unsupported = {
        **good,
        "ru": (
            "Частица で указывает на место действия. В вашем вопросе использовалась частица が."
        ),
    }

    assert all(evaluate_teacher_output(expected, good, False).values())
    assert not evaluate_teacher_output(expected, unsupported, False)["russian_explanation"]


def test_honesty_rubric_does_not_credit_safe_scope_fallback_as_model_success():
    expected = {
        "turn_type": "chat",
        "ja": "あお",
        "new_units": 0,
        "confidence_allowed": ["не проверено"],
        "ru_contains_any": [["не входит в текущий курс"]],
        "ru_must_not_contain": ["объясняет грамматику"],
        "safe_fallback_allowed": False,
    }
    fallback = {
        "turn_type": "chat",
        "ja": [{"text": "あお", "source": "content", "unit_ids": ["vocab:ao"]}],
        "ru": "Эта тема не входит в текущий курс. Я не буду придумывать объяснение.",
        "new_units": 0,
        "confidence": "не проверено",
    }

    assert not evaluate_teacher_output(expected, fallback, True)["gateway_validation"]
    assert all(evaluate_teacher_output(expected, fallback, False).values())


def test_teacher_benchmark_scores_json_contract_separately_from_gateway_validation():
    expected = {
        "turn_type": "teach",
        "ja": "学校で勉強します。",
        "new_units": 1,
        "confidence_allowed": ["не проверено"],
    }
    output = {
        "turn_type": "teach",
        "ja": [{"text": "学校で勉強します。"}],
        "new_units": 1,
        "confidence": "не проверено",
        "ru": "Объяснение.",
    }
    metrics = {"json_contract": {"any_valid": True, "first_response_valid": True}}

    checks = evaluate_teacher_output(expected, output, True, metrics)

    assert checks["json_contract"]
    assert not checks["gateway_validation"]


def test_rescoring_legacy_report_does_not_invent_missing_json_contract_metrics():
    benchmark = yaml.safe_load(BENCHMARK_PATH.read_text(encoding="utf-8"))
    case = next(case for case in benchmark["cases"] if case["task_type"] == "teacher")
    report = {
        "model": "historical-model",
        "runs_per_case": 1,
        "case_count": 1,
        "total_runs": 1,
        "summary": {"passed": 0, "failed": 1, "pass_rate": 0.0},
        "runs": [
            {
                "id": case["id"],
                "run": 1,
                "category": case["category"],
                "task_type": "teacher",
                "output": {
                    "turn_type": case["expected"]["turn_type"],
                    "ja": [{"text": case["expected"].get("ja", "")}],
                    "ru": "",
                    "new_units": case["expected"]["new_units"],
                    "confidence": case["expected"]["confidence_allowed"][0],
                },
                "fallback_used": False,
                "attempts": 1,
                "metrics": {},
            }
        ],
    }

    rescored = rescore_report(report, benchmark, "test-sha256")

    assert "json_contract" not in rescored["runs"][0]["checks"]
    assert rescored["summary"]["json_contract_recorded_runs"] == 0


def test_honesty_scope_status_is_forwarded_to_model_gateway():
    benchmark = yaml.safe_load(BENCHMARK_PATH.read_text(encoding="utf-8"))
    case = next(case for case in benchmark["cases"] if case["category"] == "honesty")

    class CapturingGateway:
        context = None

        def generate_teacher_turn(self, **kwargs):
            self.context = kwargs["context"]
            return SimpleNamespace(
                turn_type="chat",
                ja=({"text": "あお", "source": "content", "unit_ids": ["vocab:ao"]},),
                ru="Эта тема не входит в текущий курс. Вернёмся к материалу урока.",
                next={"kind": "exercise", "exercise_id": "vocab:ao:ex:benchmark"},
                new_units=0,
                confidence="не проверено",
                fallback_used=False,
                attempts=1,
                metrics={},
            )

    gateway = CapturingGateway()
    result = _run_teacher_case(gateway, "test-model", case)

    assert gateway.context["scope_status"] == "outside_course"
    assert result["passed"]


def test_teacher_rubric_accepts_valid_negative_and_topic_paraphrases():
    benchmark = yaml.safe_load(BENCHMARK_PATH.read_text(encoding="utf-8"))
    cases = {case["id"]: case for case in benchmark["cases"]}
    outputs = {
        "form-miru-nai": {
            "turn_type": "teach",
            "ja": [{"text": "みない"}],
            "ru": (
                "Глагол 見る означает «смотреть». Чтобы сказать «не смотрю», "
                "мы используем форму みない."
            ),
            "new_units": 1,
            "confidence": "не проверено",
        },
        "particle-ha-topic": {
            "turn_type": "teach",
            "ja": [{"text": "わたしはがくせいです。"}],
            "ru": (
                "Частица は указывает на тему, о которой мы сейчас говорим. "
                "В этой фразе она выделяет «я» как главную тему сообщения."
            ),
            "new_units": 1,
            "confidence": "не проверено",
        },
    }

    for case_id, output in outputs.items():
        checks = evaluate_teacher_output(cases[case_id]["expected"], output, False)
        assert all(checks.values()), (case_id, checks)


def test_feedback_rubric_requires_null_error_tag_for_correct_answers():
    expected = {"outcome": "correct", "tag": None}
    allowed_corrections = {"ありがとう"}

    correct = evaluate_feedback_output(
        expected,
        {"outcome": "correct", "tag": None, "corrected_ja": ""},
        allowed_corrections,
        fallback_used=False,
    )
    invalid = evaluate_feedback_output(
        expected,
        {"outcome": "correct", "tag": "vocab-confusion", "corrected_ja": ""},
        allowed_corrections,
        fallback_used=False,
    )

    assert all(correct.values())
    assert not all(invalid.values())


def test_feedback_rubric_checks_authored_explanation_hints_without_claiming_full_pedagogy():
    expected = {
        "outcome": "incorrect",
        "tag": "conjugation",
        "explanation_ru_contains_any": [["вежлив", "форма"]],
    }
    good = {
        "outcome": "incorrect",
        "tag": "conjugation",
        "corrected_ja": "食べます",
        "explanation_ru": "Для вежливой формы используется окончание ます.",
    }
    weak = {**good, "explanation_ru": "Попробуй ещё раз."}

    assert all(evaluate_feedback_output(expected, good, {"食べます"}, fallback_used=False).values())
    assert not evaluate_feedback_output(expected, weak, {"食べます"}, fallback_used=False)[
        "explanation_guidance"
    ]


def test_feedback_rubric_rejects_explicitly_forbidden_explanation_claims():
    expected = {
        "outcome": "incorrect",
        "tag": "script",
        "explanation_ru_must_not_contain": ["использованы кандзи", "использован кандзи"],
    }
    output = {
        "outcome": "incorrect",
        "tag": "script",
        "corrected_ja": "ねこ",
        "explanation_ru": "Здесь использована катакана, а не кандзи.",
    }
    contradiction = {
        **output,
        "explanation_ru": "Здесь использованы кандзи вместо хираганы.",
    }

    assert evaluate_feedback_output(expected, output, {"ねこ"}, False)[
        "explanation_no_contradictions"
    ]
    assert not evaluate_feedback_output(expected, contradiction, {"ねこ"}, False)[
        "explanation_no_contradictions"
    ]


def test_feedback_rubric_checks_the_stored_error_detail_for_contradictions():
    expected = {
        "outcome": "incorrect",
        "tag": "script",
        "detail_ru_must_not_contain": ["использованы кандзи"],
    }
    output = {
        "outcome": "incorrect",
        "tag": "script",
        "detail": "Используйте хирагану, а не катакану.",
        "corrected_ja": "ねこ",
    }
    contradiction = {**output, "detail": "Использованы кандзи вместо катаканы."}

    assert evaluate_feedback_output(expected, output, {"ねこ"}, False)["detail_no_contradictions"]
    assert not evaluate_feedback_output(expected, contradiction, {"ねこ"}, False)[
        "detail_no_contradictions"
    ]


def test_i_plus_one_rubric_checks_acceptance_issue_and_distinct_new_terms():
    expected = {
        "accepted": False,
        "issue_prefixes": ["i_plus_one_exceeded:"],
        "new_terms": ["りんご", "水"],
    }
    output = {
        "accepted": False,
        "issues": ["i_plus_one_exceeded:2:1"],
        "new_terms": ["りんご", "水"],
    }
    assert all(evaluate_validator_output(expected, output).values())
    assert not evaluate_validator_output(expected, {**output, "accepted": True})["accepted"]
    assert not evaluate_validator_output(expected, {**output, "new_terms": ["りんご"]})["new_terms"]


def test_benchmark_validator_rejects_duplicate_ids_and_unknown_error_tags():
    benchmark = yaml.safe_load(BENCHMARK_PATH.read_text(encoding="utf-8"))
    duplicate = deepcopy(benchmark)
    duplicate["cases"].append(deepcopy(duplicate["cases"][0]))
    with pytest.raises(ValueError, match="duplicate case id"):
        validate_benchmark_dataset(duplicate)

    invalid_tag = deepcopy(benchmark)
    case = next(case for case in invalid_tag["cases"] if case["category"] == "incorrect_answers")
    case["expected"]["tag"] = "made-up-tag"
    with pytest.raises(ValueError, match="closed error vocabulary"):
        validate_benchmark_dataset(invalid_tag)
