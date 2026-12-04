"""Evaluate Japanese Parakeet CoreML on the exact 20 A0 phrases from both TTS engines."""

from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
SOURCE = EXPERIMENT / "reports/a0-tts-asr-comparison.json"


def normalize(text: str, converter: Any) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    hiragana = "".join(
        item.get("hira", item.get("orig", "")) for item in converter.convert(normalized)
    )
    return re.sub(r"[^ぁ-ゖー]", "", hiragana)


def levenshtein(left: str, right: str) -> int:
    previous = list(range(len(right) + 1))
    for row_index, left_char in enumerate(left, 1):
        current = [row_index]
        for column_index, right_char in enumerate(right, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[column_index] + 1,
                    previous[column_index - 1] + (left_char != right_char),
                )
            )
        previous = current
    return previous[-1]


def main() -> int:
    from pykakasi import kakasi
    from tools.parakeet_coreml_asr import ParakeetJapaneseCTC

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model-dir",
        type=Path,
        default=Path("/tmp/japanese-sensei-audio-lab/parakeet-0.6b-ja-coreml"),
    )
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument(
        "--compute-units", choices=("all", "cpu_and_ane", "cpu_only"), default="all"
    )
    parser.add_argument(
        "--output-json", type=Path, default=EXPERIMENT / "reports/parakeet-a0-evaluation.json"
    )
    parser.add_argument(
        "--output-csv", type=Path, default=EXPERIMENT / "reports/parakeet-a0-evaluation.csv"
    )
    args = parser.parse_args()
    source_rows = json.loads(SOURCE.read_text(encoding="utf-8"))["a0_content"]["rows"]
    if not 1 <= args.limit <= len(source_rows):
        raise SystemExit(f"--limit must be 1..{len(source_rows)}")

    print("Loading Parakeet CoreML components…", flush=True)
    model = ParakeetJapaneseCTC(args.model_dir, compute_units=args.compute_units)
    converter = kakasi()
    rows: list[dict[str, Any]] = []
    started = time.perf_counter()
    for synthesizer in ("qwen", "irodori"):
        folder = "a0-qwen-ja" if synthesizer == "qwen" else "a0-irodori-ja"
        for index, item in enumerate(source_rows[: args.limit], 1):
            audio_path = (
                EXPERIMENT / "audio" / folder / f"{index:02d}_{Path(item['source']).stem}.wav"
            )
            expected_norm = normalize(item["text"], converter)
            try:
                result = model.transcribe(audio_path)
                observed_norm = normalize(result["text"], converter)
                edits = levenshtein(expected_norm, observed_norm)
                row = {
                    "synthesizer": synthesizer,
                    "source": item["source"],
                    "expected": item["text"],
                    "transcript": result["text"],
                    "expected_norm": expected_norm,
                    "observed_norm": observed_norm,
                    "char_edits": edits,
                    "cer": round(edits / max(1, len(expected_norm)), 4),
                    "audio_seconds": result["audio_seconds"],
                    "inference_seconds": result["inference_seconds"],
                    "rtf_wall": result["rtf_wall"],
                    "status": "ok",
                    "error": None,
                    "wav": audio_path.relative_to(EXPERIMENT).as_posix(),
                }
            except ValueError as exc:
                if "fixed window is 15.0s" not in str(exc):
                    raise
                row = {
                    "synthesizer": synthesizer,
                    "source": item["source"],
                    "expected": item["text"],
                    "transcript": None,
                    "expected_norm": expected_norm,
                    "observed_norm": None,
                    "char_edits": None,
                    "cer": None,
                    "audio_seconds": None,
                    "inference_seconds": None,
                    "rtf_wall": None,
                    "status": "unsupported_duration",
                    "error": str(exc),
                    "wav": audio_path.relative_to(EXPERIMENT).as_posix(),
                }
            rows.append(row)
            print(
                json.dumps(
                    {
                        key: row[key]
                        for key in (
                            "synthesizer",
                            "source",
                            "expected",
                            "transcript",
                            "cer",
                            "inference_seconds",
                        )
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )

    by_synthesizer = {}
    for synthesizer in ("qwen", "irodori"):
        subset = [row for row in rows if row["synthesizer"] == synthesizer]
        evaluated = [row for row in subset if row["cer"] is not None]
        cers = [row["cer"] for row in evaluated]
        walls = [row["inference_seconds"] for row in evaluated]
        by_synthesizer[synthesizer] = {
            "count": len(subset),
            "evaluated_count": len(evaluated),
            "unsupported_duration_count": sum(
                row["status"] == "unsupported_duration" for row in subset
            ),
            "mean_cer": round(statistics.mean(cers), 4) if cers else None,
            "median_cer": round(statistics.median(cers), 4) if cers else None,
            "exact_match_count": sum(value == 0 for value in cers),
            "exact_match_rate": round(sum(value == 0 for value in cers) / len(cers), 4)
            if cers
            else None,
            "mean_inference_seconds": round(statistics.mean(walls), 4) if walls else None,
            "median_inference_seconds": round(statistics.median(walls), 4) if walls else None,
            "mean_rtf_wall": round(statistics.mean(row["rtf_wall"] for row in evaluated), 4)
            if evaluated
            else None,
        }
    report = {
        "schema_version": 1,
        "model": "FluidInference/parakeet-0.6b-ja-coreml",
        "source_model": "nvidia/parakeet-tdt_ctc-0.6b-ja",
        "license": "CC-BY-4.0",
        "compute_units": args.compute_units,
        "model_load_seconds": round(model.load_seconds, 4),
        "total_inference_wall_seconds": round(time.perf_counter() - started, 4),
        "input_kind": "synthetic A0 TTS audio; not novice recordings",
        "normalization": (
            "NFKC → pykakasi hiragana → remove punctuation/whitespace; CER is lexical only"
        ),
        "summary": by_synthesizer,
        "rows": rows,
    }
    report_path = args.output_json
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    csv_path = args.output_csv
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(
        json.dumps(
            {"summary": by_synthesizer, "model_load_seconds": model.load_seconds},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
