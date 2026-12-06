#!/usr/bin/env python3
"""Run reproducible multi-persona behavioral checks and write a JSON report."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from eval.behavior.rules import check_dialogue  # noqa: E402
from eval.behavior.sim_learner import simulate_suite  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dialogs", type=int, default=200, help="dialogues per character")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.dialogs < 1:
        parser.error("--dialogs must be positive")

    dialogues = simulate_suite(args.dialogs, args.seed)
    violations = [
        {
            "character_id": dialogue["character_id"],
            "seed": dialogue["seed"],
            "violations": check_dialogue(dialogue),
        }
        for dialogue in dialogues
        if check_dialogue(dialogue)
    ]
    counts = Counter(dialogue["character_id"] for dialogue in dialogues)
    fallback_counts = Counter()
    turn_counts = Counter()
    for dialogue in dialogues:
        character = dialogue["character_id"]
        for turn in dialogue["turns"]:
            turn_counts[character] += 1
            fallback_counts[character] += bool(turn.get("fallback_used"))
    fallback_rates = {
        character: {
            "fallback_turns": fallback_counts[character],
            "teacher_turns": turn_counts[character],
            "fallback_rate": round(fallback_counts[character] / turn_counts[character], 4),
        }
        for character in sorted(counts)
    }
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "seed": args.seed,
        "dialogs_per_character": args.dialogs,
        "dialogues_total": len(dialogues),
        "dialogues_by_character": dict(counts),
        "noise_injection_fallback_rate_by_character": fallback_rates,
        "violations_total": sum(len(item["violations"]) for item in violations),
        "violating_dialogues": len(violations),
        "violations": violations[:200],
        "rules": [f"R{index}" for index in range(1, 14)],
    }
    output = (
        args.output
        or ROOT / "eval" / "results" / f"behavior_{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {key: value for key, value in report.items() if key != "violations"},
            ensure_ascii=False,
            indent=2,
        )
    )
    print(f"report: {output.relative_to(ROOT) if output.is_relative_to(ROOT) else output}")
    return 0 if report["violations_total"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
