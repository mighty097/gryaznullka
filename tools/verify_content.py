#!/usr/bin/env python3
"""Run the deterministic offline content verifier and persist machine statuses."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from japanese_sensei.content_verification import verify_content, write_report  # noqa: E402
from japanese_sensei.paths import default_data_dir  # noqa: E402


def _dictionary_default() -> Path:
    candidates = (
        default_data_dir() / "dictionaries" / "jmdict.sqlite",
        PROJECT_ROOT / "data" / "dictionaries" / "jmdict.sqlite",
        PROJECT_ROOT.parent / "japanese-sensei" / "data" / "dictionaries" / "jmdict.sqlite",
    )
    return next((path for path in candidates if path.is_file()), candidates[0])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="verify and persist machine status stamps"
    )
    parser.add_argument("--source", type=Path, default=PROJECT_ROOT / "content" / "levels")
    parser.add_argument("--dictionary-db", type=Path, default=_dictionary_default())
    parser.add_argument(
        "--report", type=Path, default=PROJECT_ROOT / "content" / "verification_report.json"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="write report but do not modify YAML statuses"
    )
    args = parser.parse_args(argv)
    try:
        report = verify_content(
            args.source,
            args.dictionary_db,
            apply_status=not args.dry_run,
        )
        write_report(report, args.report)
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f"verification failed: {exc}", file=sys.stderr)
        return 2

    summary = report["summary"]
    print("level | units machine_verified/total | phrases machine_verified/total")
    levels = sorted({unit["level"] for unit in report["units"]})
    for level in levels:
        units = [unit for unit in report["units"] if unit["level"] == level]
        passed_units = sum(unit["status"] == "machine_verified" for unit in units)
        phrases = [phrase for unit in units for phrase in unit["patterns"]]
        passed_phrases = sum(phrase["status"] == "machine_verified" for phrase in phrases)
        print(f"{level} | {passed_units}/{len(units)} | {passed_phrases}/{len(phrases)}")
    print("failure histogram:")
    print(json.dumps(report["failure_histogram"], ensure_ascii=False, sort_keys=True))
    print(
        "A0/A1 totals: "
        f"units {summary['units_machine_verified']}/{summary['units_total']}; "
        f"phrases {summary['phrases_machine_verified']}/{summary['phrases_total']}"
    )
    print(f"report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
