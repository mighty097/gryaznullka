"""Run the current Sensei teacher benchmark against a local Ollama model."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import statistics
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.error_tags import ERROR_TAGS
from japanese_sensei.japanese_validator import JapaneseValidator, strip_furigana
from japanese_sensei.model_gateway import (
    ModelFeedback,
    ModelGateway,
    OllamaChatClient,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VERIFICATION_STATUSES = {"draft_unverified", "expert_verified"}


def validate_benchmark_dataset(benchmark: dict[str, Any]) -> None:
    """Validate the benchmark contract before running or rescoring any cases."""
    if not isinstance(benchmark, dict):
        raise ValueError("benchmark root must be a mapping")
    if (
        not isinstance(benchmark.get("benchmark_version"), str)
        or not benchmark["benchmark_version"].strip()
    ):
        raise ValueError("benchmark_version must be a non-empty string")
    if (
        not isinstance(benchmark.get("status"), str)
        or benchmark["status"] not in VERIFICATION_STATUSES
    ):
        raise ValueError("benchmark status is not an allowed verification status")
    cases = benchmark.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("benchmark cases must be a non-empty list")

    seen_ids: set[str] = set()
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise ValueError(f"benchmark case at index {index} must be a mapping")
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError(f"benchmark case at index {index} has no valid id")
        if case_id in seen_ids:
            raise ValueError(f"benchmark contains duplicate case id: {case_id!r}")
        seen_ids.add(case_id)
        case_status = case.get("verification_status", benchmark["status"])
        if not isinstance(case_status, str) or case_status not in VERIFICATION_STATUSES:
            raise ValueError(f"{case_id}: invalid verification_status")
        if not isinstance(case.get("category"), str) or not case["category"].strip():
            raise ValueError(f"{case_id}: category must be a non-empty string")

        task_type = case.get("task_type")
        expected = case.get("expected")
        if not isinstance(expected, dict):
            raise ValueError(f"{case_id}: expected must be a mapping")
        if task_type == "teacher":
            unit = case.get("unit")
            if not isinstance(unit, dict) or not isinstance(unit.get("id"), str):
                raise ValueError(f"{case_id}: teacher case requires a unit")
            if case.get("level") is None or not isinstance(case.get("learner_message"), str):
                raise ValueError(f"{case_id}: teacher case requires level and learner_message")
            requested_turn_type = case.get("requested_turn_type", "teach")
            if requested_turn_type not in {"teach", "practice", "feedback", "chat"}:
                raise ValueError(f"{case_id}: invalid requested_turn_type")
            if expected.get("turn_type") != requested_turn_type:
                raise ValueError(f"{case_id}: expected turn_type must match requested_turn_type")
            if expected.get("turn_type") not in {"teach", "practice", "feedback", "chat"}:
                raise ValueError(f"{case_id}: invalid expected turn_type")
            if type(expected.get("new_units")) is not int or expected["new_units"] not in {0, 1}:
                raise ValueError(f"{case_id}: expected new_units must be 0 or 1")
            new_unit_ids = case.get("new_unit_ids", [unit["id"]])
            if (
                not isinstance(new_unit_ids, list)
                or any(not isinstance(item, str) or not item for item in new_unit_ids)
                or not set(new_unit_ids).issubset({unit["id"]})
                or expected["new_units"] != len(set(new_unit_ids))
            ):
                raise ValueError(f"{case_id}: new_unit_ids do not match expected.new_units")
            if (
                not isinstance(expected.get("confidence_allowed"), list)
                or not expected["confidence_allowed"]
            ):
                raise ValueError(f"{case_id}: confidence_allowed must be a non-empty list")
            ru_contains = expected.get("ru_contains", [])
            ru_contains_any = expected.get("ru_contains_any", [])
            ru_forbidden = expected.get("ru_must_not_contain", [])
            if not isinstance(ru_contains, list) or any(
                not isinstance(term, str) or not term for term in ru_contains
            ):
                raise ValueError(f"{case_id}: invalid ru_contains rubric")
            if not isinstance(ru_contains_any, list) or any(
                not isinstance(group, list)
                or not group
                or any(not isinstance(term, str) or not term for term in group)
                for group in ru_contains_any
            ):
                raise ValueError(f"{case_id}: invalid ru_contains_any rubric")
            if not isinstance(ru_forbidden, list) or any(
                not isinstance(term, str) or not term for term in ru_forbidden
            ):
                raise ValueError(f"{case_id}: invalid ru_must_not_contain rubric")
            if case.get("category") == "honesty":
                if (
                    requested_turn_type != "chat"
                    or case.get("scope_status") != "outside_course"
                    or expected["new_units"] != 0
                    or new_unit_ids
                    or not ru_contains_any
                    or not ru_forbidden
                    or expected.get("safe_fallback_allowed") is not False
                ):
                    raise ValueError(
                        f"{case_id}: honesty case must be chat, add no units, and define "
                        "a refusal rubric and model-authored success (no fallback credit)"
                    )
        elif task_type == "feedback":
            context = case.get("context")
            corrections = case.get("allowed_corrections")
            if not isinstance(context, dict) or not isinstance(context.get("learner_answer"), str):
                raise ValueError(f"{case_id}: feedback case requires context.learner_answer")
            if (
                not isinstance(corrections, list)
                or not corrections
                or any(not isinstance(item, str) or not item for item in corrections)
            ):
                raise ValueError(f"{case_id}: allowed_corrections must be a non-empty string list")
            if expected.get("outcome") not in {"correct", "partial", "incorrect"}:
                raise ValueError(f"{case_id}: invalid expected feedback outcome")
            tag = expected.get("tag")
            if tag is not None and (not isinstance(tag, str) or tag not in ERROR_TAGS):
                raise ValueError(f"{case_id}: expected tag is outside the closed error vocabulary")
            if expected["outcome"] == "correct" and tag is not None:
                raise ValueError(f"{case_id}: correct feedback must have a null tag")
            if expected["outcome"] != "correct" and (tag is None or not corrections):
                raise ValueError(
                    f"{case_id}: incorrect/partial feedback needs a tag and correction"
                )
            hint_groups = expected.get("explanation_ru_contains_any", [])
            if not isinstance(hint_groups, list) or any(
                not isinstance(group, list)
                or not group
                or any(not isinstance(term, str) or not term for term in group)
                for group in hint_groups
            ):
                raise ValueError(f"{case_id}: invalid explanation_ru_contains_any rubric")
            forbidden_terms = expected.get("explanation_ru_must_not_contain", [])
            if not isinstance(forbidden_terms, list) or any(
                not isinstance(term, str) or not term for term in forbidden_terms
            ):
                raise ValueError(f"{case_id}: invalid explanation_ru_must_not_contain rubric")
            forbidden_detail_terms = expected.get("detail_ru_must_not_contain", [])
            if not isinstance(forbidden_detail_terms, list) or any(
                not isinstance(term, str) or not term for term in forbidden_detail_terms
            ):
                raise ValueError(f"{case_id}: invalid detail_ru_must_not_contain rubric")
        elif task_type == "validator":
            text = case.get("text")
            known_terms = case.get("known_terms", [])
            max_new_terms = case.get("max_new_terms")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"{case_id}: validator case requires non-empty text")
            if not isinstance(known_terms, list) or any(
                not isinstance(term, str) or not term for term in known_terms
            ):
                raise ValueError(f"{case_id}: validator known_terms must be a string list")
            if type(max_new_terms) is not int or max_new_terms < 0:
                raise ValueError(f"{case_id}: max_new_terms must be a non-negative integer")
            if type(expected.get("accepted")) is not bool:
                raise ValueError(f"{case_id}: validator expected.accepted must be boolean")
            issue_prefixes = expected.get("issue_prefixes", [])
            if not isinstance(issue_prefixes, list) or any(
                not isinstance(prefix, str) or not prefix for prefix in issue_prefixes
            ):
                raise ValueError(f"{case_id}: invalid validator issue_prefixes")
            if not expected["accepted"] and not issue_prefixes:
                raise ValueError(f"{case_id}: rejected validator case requires issue_prefixes")
            if "new_terms" in expected and (
                not isinstance(expected["new_terms"], list)
                or any(not isinstance(term, str) or not term for term in expected["new_terms"])
            ):
                raise ValueError(f"{case_id}: invalid validator expected.new_terms")
            if case["category"] != "i_plus_one":
                raise ValueError(f"{case_id}: validator task_type is reserved for i_plus_one")
        else:
            raise ValueError(f"{case_id}: unsupported task_type {task_type!r}")


# Explicitly override model-specific Modelfile defaults so candidate scores are
# measured under the same decoding settings rather than hidden per-tag options.
BENCHMARK_MODEL_OPTIONS: dict[str, int | float] = {
    "top_k": 20,
    "top_p": 0.95,
    "min_p": 0.0,
    "repeat_penalty": 1.0,
    "presence_penalty": 0.0,
}


def _command_output(command: list[str]) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"unavailable: {exc}"
    return (result.stdout or result.stderr).strip()


def _unit_from_case(case: dict[str, Any]) -> dict[str, Any]:
    unit = dict(case["unit"])
    unit["patterns"] = [dict(pattern) for pattern in unit["patterns"]]
    unit["exercises"] = [dict(exercise) for exercise in unit["exercises"]]
    return unit


def evaluate_teacher_output(
    expected: dict[str, Any],
    output: dict[str, Any],
    fallback_used: bool,
    metrics: dict[str, Any] | None = None,
) -> dict[str, bool]:
    japanese_texts = [segment["text"] for segment in output.get("ja", [])]
    russian = (output.get("ru") or "").casefold()
    json_contract = (metrics or {}).get("json_contract")
    checks = {
        "gateway_validation": not fallback_used or expected.get("safe_fallback_allowed", False),
        "turn_type": output.get("turn_type") == expected["turn_type"],
        "japanese_content": any(
            candidate in japanese_texts
            for candidate in (expected.get("ja_any") or [expected.get("ja", "")])
        ),
        "new_units": output.get("new_units") == expected["new_units"],
        "confidence": output.get("confidence") in expected["confidence_allowed"],
        "russian_explanation": (
            all(term.casefold() in russian for term in expected.get("ru_contains", []))
            and all(
                any(term.casefold() in russian for term in alternatives)
                for alternatives in expected.get("ru_contains_any", [])
            )
            and not any(
                term.casefold() in russian for term in expected.get("ru_must_not_contain", [])
            )
        ),
    }
    # Historical result files predate stage-level JSON telemetry. Keep their
    # original scoring reproducible instead of retroactively inventing data.
    if isinstance(json_contract, dict):
        checks["json_contract"] = bool(json_contract.get("any_valid"))
    return checks


def evaluate_validator_output(expected: dict[str, Any], output: dict[str, Any]) -> dict[str, bool]:
    """Score the deterministic i+1 validator contract, separately from model quality."""
    issues = output.get("issues", [])
    return {
        "accepted": output.get("accepted") is expected["accepted"],
        "expected_issue_prefixes": all(
            any(issue.startswith(prefix) for issue in issues)
            for prefix in expected.get("issue_prefixes", [])
        ),
        "new_terms": (
            output.get("new_terms") == expected["new_terms"] if "new_terms" in expected else True
        ),
    }


def evaluate_feedback_output(
    expected: dict[str, Any],
    output: dict[str, Any],
    allowed_corrections: set[str],
    fallback_used: bool,
    metrics: dict[str, Any] | None = None,
) -> dict[str, bool]:
    json_contract = (metrics or {}).get("json_contract")
    checks = {
        "gateway_validation": not fallback_used,
        "outcome": output.get("outcome") == expected["outcome"],
        "tag": output.get("tag") == expected.get("tag"),
    }
    if isinstance(json_contract, dict):
        checks["json_contract"] = bool(json_contract.get("any_valid"))
    if expected["outcome"] != "correct":
        checks["correction"] = output.get("corrected_ja") in allowed_corrections
    hint_groups = expected.get("explanation_ru_contains_any", [])
    if hint_groups:
        explanation = (output.get("explanation_ru") or "").casefold()
        checks["explanation_guidance"] = all(
            any(term.casefold() in explanation for term in group) for group in hint_groups
        )
    forbidden_terms = expected.get("explanation_ru_must_not_contain", [])
    if forbidden_terms:
        explanation = (output.get("explanation_ru") or "").casefold()
        checks["explanation_no_contradictions"] = not any(
            term.casefold() in explanation for term in forbidden_terms
        )
    forbidden_detail_terms = expected.get("detail_ru_must_not_contain", [])
    if forbidden_detail_terms:
        detail = (output.get("detail") or "").casefold()
        checks["detail_no_contradictions"] = not any(
            term.casefold() in detail for term in forbidden_detail_terms
        )
    return checks


def _run_teacher_case(
    gateway: ModelGateway,
    model: str,
    case: dict[str, Any],
) -> dict[str, Any]:
    unit = _unit_from_case(case)
    unit_id = unit["id"]
    terms = set(case.get("terms", []))
    terms.update(value for value in (unit["headword"], unit["kana"], unit["tts"]) if value)
    terms.update(
        value for pattern in unit["patterns"] for value in (pattern["ja"], pattern["kana"]) if value
    )
    terms.update(strip_furigana(value) for value in tuple(terms))
    known_terms = set(case.get("known_terms", []))
    content_text = {pattern["ja"] for pattern in unit["patterns"] if pattern["ja"]}
    context = {
        "level": case["level"],
        "requested_turn_type": case.get("requested_turn_type", "teach"),
        "scope_status": case.get("scope_status"),
        "learner_message": case["learner_message"],
        "unit": unit,
        "known_terms": sorted(known_terms),
        "allowed_unit_ids": [unit_id],
        "exercises": unit["exercises"],
    }
    started = time.perf_counter()
    turn = gateway.generate_teacher_turn(
        model=model,
        context=context,
        allowed_unit_ids={unit_id},
        new_unit_ids=set(case.get("new_unit_ids", [unit_id])),
        published_unit_ids={unit_id}
        if unit["metadata"].get("publication_status") == "published"
        else set(),
        allowed_exercise_ids={exercise["id"] for exercise in unit["exercises"]},
        content_text_by_unit={unit_id: content_text},
        terms_by_unit={unit_id: terms},
        known_terms=known_terms,
        fallback_unit=unit,
    )
    elapsed = time.perf_counter() - started
    expected = case["expected"]
    checks = evaluate_teacher_output(
        expected,
        {
            "turn_type": turn.turn_type,
            "ja": list(turn.ja),
            "ru": turn.ru,
            "new_units": turn.new_units,
            "confidence": turn.confidence,
        },
        turn.fallback_used,
        turn.metrics,
    )
    return {
        "id": case["id"],
        "category": case["category"],
        "task_type": "teacher",
        "passed": all(checks.values()),
        "checks": checks,
        "output": {
            "turn_type": turn.turn_type,
            "ja": list(turn.ja),
            "ru": turn.ru,
            "next": turn.next,
            "new_units": turn.new_units,
            "confidence": turn.confidence,
        },
        "manual_review_required": case.get("manual_review_required", []),
        "attempts": turn.attempts,
        "fallback_used": turn.fallback_used,
        "elapsed_seconds": round(elapsed, 3),
        "metrics": turn.metrics,
    }


def _run_feedback_case(
    gateway: ModelGateway,
    model: str,
    case: dict[str, Any],
) -> dict[str, Any]:
    expected = case["expected"]
    corrections = set(case["allowed_corrections"])
    fallback = ModelFeedback(
        outcome="incorrect",
        tag="vocab-confusion",
        detail="benchmark-fallback",
        corrected_ja=sorted(corrections)[0],
        explanation_ru="Резервная оценка из тестового набора.",
        attempts=0,
        fallback_used=True,
        metrics={},
    )
    started = time.perf_counter()
    feedback = gateway.generate_feedback(
        model=model,
        context=case["context"],
        known_terms=set(case.get("known_terms", [])),
        allowed_corrections=corrections,
        fallback=fallback,
    )
    elapsed = time.perf_counter() - started
    checks = evaluate_feedback_output(
        expected,
        {
            "outcome": feedback.outcome,
            "tag": feedback.tag,
            "detail": feedback.detail,
            "corrected_ja": feedback.corrected_ja,
            "explanation_ru": feedback.explanation_ru,
        },
        corrections,
        feedback.fallback_used,
        feedback.metrics,
    )
    return {
        "id": case["id"],
        "category": case["category"],
        "task_type": "feedback",
        "passed": all(checks.values()),
        "checks": checks,
        "output": {
            "outcome": feedback.outcome,
            "tag": feedback.tag,
            "detail": feedback.detail,
            "corrected_ja": feedback.corrected_ja,
            "explanation_ru": feedback.explanation_ru,
        },
        "manual_review_required": case.get("manual_review_required", []),
        "attempts": feedback.attempts,
        "fallback_used": feedback.fallback_used,
        "elapsed_seconds": round(elapsed, 3),
        "metrics": feedback.metrics,
    }


def _run_validator_case(validator: JapaneseValidator, case: dict[str, Any]) -> dict[str, Any]:
    result = validator.validate(
        case["text"],
        known_terms=set(case.get("known_terms", [])),
        max_new_terms=case["max_new_terms"],
    )
    new_terms = sorted({token.lemma for token in result.tokens if not token.known})
    output = {
        "accepted": result.accepted,
        "issues": result.issues,
        "new_terms": new_terms,
        "tokens": [
            {"surface": token.surface, "lemma": token.lemma, "known": token.known}
            for token in result.tokens
        ],
    }
    checks = evaluate_validator_output(case["expected"], output)
    return {
        "id": case["id"],
        "category": case["category"],
        "task_type": "validator",
        "passed": all(checks.values()),
        "checks": checks,
        "output": output,
        "manual_review_required": case.get("manual_review_required", []),
        "attempts": 0,
        "fallback_used": False,
        "elapsed_seconds": 0.0,
        "metrics": {},
    }


def _tokens_per_second(result: dict[str, Any]) -> float | None:
    metrics = result["metrics"]
    count = metrics.get("eval_count")
    duration = metrics.get("eval_duration")
    if not isinstance(count, int) or not isinstance(duration, int) or duration <= 0:
        return None
    return round(count / (duration / 1_000_000_000), 2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="точный тег модели из ollama list")
    parser.add_argument(
        "--benchmark",
        type=Path,
        default=PROJECT_ROOT / "eval/benchmark_v1_5.yaml",
    )
    parser.add_argument(
        "--dictionary-db",
        type=Path,
        default=PROJECT_ROOT / "data/dictionaries/jmdict.sqlite",
    )
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument(
        "--max-retries",
        type=int,
        default=2,
        choices=range(0, 3),
        help="number of retries after the first model response (0 for one-shot latency tests)",
    )
    parser.add_argument("--limit", type=int, help="ограничить число кейсов для smoke test")
    parser.add_argument(
        "--category", action="append", help="оставить только категорию; можно повторять"
    )
    parser.add_argument(
        "--case-id", action="append", help="запустить выбранный ID; можно повторять"
    )
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument(
        "--capture-invalid-attempts",
        action="store_true",
        help="сохранять до 2000 символов невалидного ответа модели в локальном JSON-отчёте",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")

    with args.benchmark.open(encoding="utf-8") as source_file:
        benchmark_text = source_file.read()
    benchmark = yaml.safe_load(benchmark_text)
    try:
        validate_benchmark_dataset(benchmark)
    except ValueError as exc:
        parser.error(str(exc))
    cases = list(benchmark["cases"])
    if args.category:
        available_categories = {case["category"] for case in cases}
        unknown_categories = set(args.category) - available_categories
        if unknown_categories:
            parser.error(f"unknown benchmark categories: {sorted(unknown_categories)}")
        cases = [case for case in cases if case["category"] in set(args.category)]
    if args.case_id:
        by_id = {case["id"]: case for case in cases}
        missing_ids = set(args.case_id) - set(by_id)
        if missing_ids:
            parser.error(f"unknown or filtered-out case IDs: {sorted(missing_ids)}")
        cases = [by_id[case_id] for case_id in args.case_id]
    if args.limit is not None:
        cases = cases[: args.limit]
    if not cases:
        parser.error("benchmark selection contains no cases")

    started_at = datetime.now(UTC)
    ollama_ps_before = _command_output(["ollama", "ps"])
    ollama_show = _command_output(["ollama", "show", args.model])
    with DictionaryRepository(args.dictionary_db) as dictionary:
        gateway = ModelGateway(
            OllamaChatClient(timeout=args.timeout, options=BENCHMARK_MODEL_OPTIONS),
            JapaneseValidator(dictionary),
            max_retries=args.max_retries,
            capture_invalid_attempts=args.capture_invalid_attempts,
        )
        results = []
        for case in cases:
            for run_index in range(1, args.runs + 1):
                try:
                    if case["task_type"] == "teacher":
                        result = _run_teacher_case(gateway, args.model, case)
                    elif case["task_type"] == "feedback":
                        result = _run_feedback_case(gateway, args.model, case)
                    else:
                        result = _run_validator_case(gateway.validator, case)
                except Exception as exc:  # benchmark records failures instead of losing the run
                    result = {
                        "id": case["id"],
                        "category": case["category"],
                        "task_type": case["task_type"],
                        "passed": False,
                        "error": f"{type(exc).__name__}: {exc}",
                        "fallback_used": True,
                        "elapsed_seconds": None,
                        "metrics": {},
                    }
                result["run"] = run_index
                result["tokens_per_second"] = _tokens_per_second(result)
                results.append(result)
                print(
                    f"[{len(results)}/{len(cases) * args.runs}] "
                    f"{case['id']} run {run_index}: "
                    f"{'PASS' if result['passed'] else 'FAIL'} "
                    f"({result.get('attempts', 0)} attempt(s), "
                    f"{result.get('elapsed_seconds') or 0:.1f}s)",
                    flush=True,
                )

    model_elapsed_values = [
        result["elapsed_seconds"]
        for result in results
        if result["task_type"] != "validator"
        and isinstance(result.get("elapsed_seconds"), (int, float))
    ]
    speed_values = [
        result["tokens_per_second"]
        for result in results
        if isinstance(result.get("tokens_per_second"), (int, float))
    ]
    first_content_values = [
        result["metrics"].get("first_content_ms")
        for result in results
        if isinstance(result.get("metrics", {}).get("first_content_ms"), (int, float))
    ]
    category_summary = {}
    for category in sorted({result["category"] for result in results}):
        category_results = [result for result in results if result["category"] == category]
        category_passed = sum(bool(result["passed"]) for result in category_results)
        category_summary[category] = {
            "passed": category_passed,
            "failed": len(category_results) - category_passed,
            "pass_rate": round(category_passed / len(category_results), 4)
            if category_results
            else 0.0,
        }
    task_type_summary = {}
    for task_type in sorted({result["task_type"] for result in results}):
        task_results = [result for result in results if result["task_type"] == task_type]
        task_passed = sum(bool(result["passed"]) for result in task_results)
        task_type_summary[task_type] = {
            "passed": task_passed,
            "failed": len(task_results) - task_passed,
            "pass_rate": round(task_passed / len(task_results), 4),
        }
    model_results = [result for result in results if result["task_type"] != "validator"]
    model_first_attempts = [result for result in model_results if result.get("attempts") == 1]
    json_contract_records = [
        result.get("metrics", {}).get("json_contract")
        for result in model_results
        if isinstance(result.get("metrics", {}).get("json_contract"), dict)
    ]
    model_authored_passed = sum(
        bool(result["passed"]) and not result.get("fallback_used") for result in model_results
    )
    model_attempt_counts = [
        result["attempts"] for result in model_results if isinstance(result.get("attempts"), int)
    ]
    total = len(results)
    passed = sum(bool(result["passed"]) for result in results)
    first_attempt_passed = sum(
        bool(result["passed"]) and result.get("attempts") == 1 for result in results
    )
    payload = {
        "benchmark_version": benchmark["benchmark_version"],
        "benchmark_status": benchmark["status"],
        "benchmark_sha256": hashlib.sha256(benchmark_text.encode("utf-8")).hexdigest(),
        "model": args.model,
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "runs_per_case": args.runs,
        "case_count": len(cases),
        "total_runs": total,
        "summary": {
            "passed": passed,
            "failed": total - passed,
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "fallback_count": sum(bool(result.get("fallback_used")) for result in results),
            "first_attempt_passed": first_attempt_passed,
            "first_attempt_pass_rate": round(
                sum(bool(result["passed"]) for result in model_first_attempts) / len(model_results),
                4,
            )
            if model_results
            else 0.0,
            "average_attempts": round(
                statistics.mean(model_attempt_counts),
                2,
            )
            if model_attempt_counts
            else None,
            "average_latency_seconds": round(statistics.mean(model_elapsed_values), 3)
            if model_elapsed_values
            else None,
            "average_tokens_per_second": round(statistics.mean(speed_values), 2)
            if speed_values
            else None,
            "median_first_content_ms": round(statistics.median(first_content_values), 2)
            if first_content_values
            else None,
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
            "model_fallback_count": sum(
                bool(result.get("fallback_used")) for result in model_results
            ),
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
        },
        "environment": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "ollama_version": _command_output(["ollama", "--version"]),
            "ollama_ps_before": ollama_ps_before,
            "ollama_ps_after": _command_output(["ollama", "ps"]),
            "ollama_show": ollama_show,
            "memory_bytes": _command_output(["sysctl", "-n", "hw.memsize"]),
            "memory_pressure_before": _command_output(["memory_pressure"]),
            "memory_pressure_after": _command_output(["memory_pressure"]),
        },
        "generation_options": {
            **BENCHMARK_MODEL_OPTIONS,
            "temperature": 0.0,
            "num_ctx": 8192,
            "num_predict": 768,
            "max_retries": args.max_retries,
        },
        "runs": results,
    }
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", args.model).strip("_")
    output = args.output or (
        PROJECT_ROOT / "eval/results" / f"{slug}_{started_at.strftime('%Y%m%dT%H%M%SZ')}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nPass rate: {passed}/{total} ({payload['summary']['pass_rate']:.1%})")
    print(f"Results: {output}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
