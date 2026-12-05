#!/usr/bin/env python3
"""Measure Russian-slot protocol reliability on 100 balanced benchmark cases.

This diagnostic measures JSON/slot failures and deterministic fallback use only.
It does not score Japanese correctness, pedagogy, naturalness, or native review.
No live model is contacted unless --live is explicitly supplied.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from japanese_sensei.model_gateway import OllamaChatClient  # noqa: E402
from japanese_sensei.teacher.protocol import (  # noqa: E402
    RussianSlot,
    TeacherTurnPlan,
    compose_turn,
)

DEFAULT_BENCHMARK = ROOT / "eval" / "benchmark_v1_5.yaml"
DEFAULT_BASELINE = ROOT / "eval" / "results" / "qwen3_5_4b_voice_shortlist_40_20261204.json"
_JAPANESE_RE = re.compile(
    "["
    "\\u3040-\\u30ff\\u31f0-\\u31ff\\u3400-\\u4dbf\\u4e00-\\u9fff"
    "\\uf900-\\ufaff\\uff66-\\uff9d\\U00020000-\\U0002fa1f"
    "]+"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _safe_learner_message(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return "Ученик просит объяснение по материалу урока."
    sanitized = _JAPANESE_RE.sub("", value)
    return " ".join(sanitized.split())


def load_balanced_cases(
    benchmark_path: Path, baseline_path: Path
) -> tuple[list[dict[str, Any]], str]:
    benchmark = yaml.safe_load(benchmark_path.read_text(encoding="utf-8"))
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    rows = benchmark.get("cases") if isinstance(benchmark, dict) else None
    runs = baseline.get("runs") if isinstance(baseline, dict) else None
    if not isinstance(rows, list) or not isinstance(runs, list) or len(runs) != 40:
        raise ValueError("Expected the existing 40-case v1.5 baseline and benchmark cases")
    by_id = {row.get("id"): row for row in rows if isinstance(row, dict)}
    selected: list[dict[str, Any]] = []
    for run in runs:
        case_id = run.get("id") if isinstance(run, dict) else None
        case = by_id.get(case_id)
        if case is None:
            raise ValueError(f"Baseline case {case_id!r} is missing from benchmark v1.5")
        selected.append(case)
    if len({case["id"] for case in selected}) != 40:
        raise ValueError("The historical 40-case selection contains duplicate IDs")
    target_categories = {
        "readings": 14,
        "conjugation": 18,
        "particles": 18,
        "acceptable_answers": 18,
        "incorrect_answers": 14,
        "honesty": 7,
        "i_plus_one": 11,
    }
    counts = Counter(case.get("category") for case in selected)
    if any(counts[key] > value for key, value in target_categories.items()):
        raise ValueError("The historical 40-case category balance has changed")
    selected_ids = {case["id"] for case in selected}
    for category, target in target_categories.items():
        remaining = sorted(
            (
                case
                for case in rows
                if isinstance(case, dict)
                and case.get("category") == category
                and case.get("id") not in selected_ids
            ),
            key=lambda case: case["id"],
        )
        needed = target - counts[category]
        if len(remaining) < needed:
            raise ValueError(f"Not enough benchmark cases in category {category!r}")
        selected.extend(remaining[:needed])
    if (
        len(selected) != 100
        or dict(Counter(case.get("category") for case in selected)) != target_categories
    ):
        raise ValueError("The expanded 100-case selection is not balanced as specified")
    return selected, str(baseline.get("model", "unknown"))


def run_measurement(
    cases: list[dict[str, Any]],
    client: OllamaChatClient,
    *,
    model: str,
) -> dict[str, Any]:
    started = datetime.now(UTC)
    runs: list[dict[str, Any]] = []
    hard_failures = 0
    fallback_reason_histogram: Counter[str] = Counter()
    instruction_lengths: list[int] = []
    for case in cases:
        instruction = (
            "Кратко и естественно ответь по-русски на реплику ученика: "
            f"{_safe_learner_message(case.get('learner_message'))}. "
            "Пиши только по-русски и не придумывай языковые факты. "
            "Напиши ровно одно или два коротких предложения."
        )
        plan = TeacherTurnPlan(
            action="explain",
            allowed_actions=("explain",),
            parts=(
                RussianSlot(
                    id="reply",
                    instruction=instruction,
                    fallback_text="Продолжим с материалом текущего урока.",
                ),
            ),
            allowed_units={},
            allowed_grammar_ids=set(),
            validator=None,
            model=model,
        )
        instruction_lengths.append(len(instruction))
        segments = compose_turn(plan, client)
        fallback_used = any(segment.status == "fallback" for segment in segments)
        run_fallback_reasons = (
            list(plan.metrics.get("failure_reasons", [])[-1:])
            if plan.metrics.get("fallback_used")
            else []
        )
        run_fallback_reasons.extend(["gate_failure"] * int(plan.metrics.get("gate_failures", 0)))
        if fallback_used and not run_fallback_reasons:
            run_fallback_reasons.append("invalid_json")
        fallback_reason_histogram.update(run_fallback_reasons)
        run_hard_failure = any(
            (segment.lang == "ru" and _JAPANESE_RE.search(segment.text) is not None)
            or (
                segment.lang == "ja"
                and (segment.source not in {"bank", "template", "gated"} or not segment.unit_ids)
            )
            for segment in segments
        )
        hard_failures += int(run_hard_failure)
        runs.append(
            {
                "id": case["id"],
                "category": case.get("category"),
                "task_type": case.get("task_type"),
                "attempts": plan.metrics.get("attempts", 0),
                "first_attempt_valid": plan.metrics.get("first_attempt_valid", False),
                "fallback_used": fallback_used,
                "slot_errors": plan.metrics.get("slot_errors", []),
                "failure_reasons": plan.metrics.get("failure_reasons", []),
                "gate_failures": plan.metrics.get("gate_failures", 0),
                "fallback_reasons": run_fallback_reasons,
                "hard_failure": run_hard_failure,
                "slot_instruction_chars": len(instruction),
                "ollama_metrics": plan.metrics.get("client_metrics", {}),
                "wall_time_ms": round(float(plan.metrics.get("wall_time_ms", 0.0)), 3),
                "output_segments": [
                    {"lang": segment.lang, "source": segment.source, "status": segment.status}
                    for segment in segments
                ],
            }
        )
    finished = datetime.now(UTC)
    fallback_count = sum(run["fallback_used"] for run in runs)
    first_attempt_failures = sum(not run["first_attempt_valid"] for run in runs)
    return {
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "model": model,
        "case_count": len(runs),
        "summary": {
            "first_attempt_failures": first_attempt_failures,
            "first_attempt_failure_rate": first_attempt_failures / len(runs) if runs else 0.0,
            "fallback_count_after_retry": fallback_count,
            "fallback_rate_after_retry": fallback_count / len(runs) if runs else 0.0,
            "hard_failure_count": hard_failures,
            "hard_failure_rate": hard_failures / len(runs) if runs else 0.0,
            "fallback_reason_histogram": dict(sorted(fallback_reason_histogram.items())),
            "mean_slot_instruction_chars": round(
                sum(instruction_lengths) / len(instruction_lengths), 1
            )
            if instruction_lengths
            else 0,
            "max_slot_instruction_chars": max(instruction_lengths, default=0),
            "num_predict": client.num_predict,
            "num_ctx": client.num_ctx,
            "fallback_quality_target": 0.05,
        },
        "measurement_scope": (
            "Russian JSON-slot contract only; Japanese snippets were removed from learner prompts. "
            "No Japanese correctness, pedagogy, or naturalness scoring."
        ),
        "runs": runs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="call the local Ollama model")
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument("--benchmark", type=Path, default=DEFAULT_BENCHMARK)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.live:
        print("SKIPPED: pass --live to call the local Ollama model; no request was made.")
        return 0
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    try:
        cases, baseline_model = load_balanced_cases(args.benchmark, args.baseline)
        report = run_measurement(
            cases,
            OllamaChatClient(base_url=args.ollama_url, timeout=args.timeout, num_predict=768),
            model=args.model,
        )
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    report["source"] = {
        "benchmark": str(args.benchmark.relative_to(ROOT)),
        "benchmark_sha256": _sha256(args.benchmark),
        "baseline": str(args.baseline.relative_to(ROOT)),
        "baseline_sha256": _sha256(args.baseline),
        "baseline_model": baseline_model,
    }
    output = args.output or ROOT / "eval" / "results" / (
        f"teacher_protocol_100_{datetime.now().date().isoformat()}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = report["summary"]
    print(f"Cases: {report['case_count']}")
    print(f"First-attempt failures: {summary['first_attempt_failures']}")
    print(f"Fallback after retry: {summary['fallback_count_after_retry']}")
    print(f"Fallback rate: {summary['fallback_rate_after_retry']:.1%}")
    print(f"Hard failures: {summary['hard_failure_count']} ({summary['hard_failure_rate']:.1%})")
    print(f"Fallback reasons: {summary['fallback_reason_histogram']}")
    print(
        "Slot instruction chars: "
        f"mean={summary['mean_slot_instruction_chars']}, "
        f"max={summary['max_slot_instruction_chars']}"
    )
    print(f"Ollama num_predict: {summary['num_predict']}")
    print(f"Report: {output}")
    return 1 if summary["hard_failure_rate"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
