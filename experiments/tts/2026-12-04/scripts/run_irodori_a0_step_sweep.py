"""Run Irodori 6/10-step synthesis on the exact 20 A0 TTS strings via the lab API."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import statistics
import time
import urllib.request
import wave
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
SOURCE = EXPERIMENT / "reports/a0-tts-asr-comparison.json"


def synthesize(
    base_url: str, text: str, steps: int, seed: int, timeout: float
) -> tuple[bytes, dict[str, Any], float]:
    payload = {
        "engine": "irodori",
        "text": text,
        "settings": {
            "num_steps": steps,
            "duration_scale": 1.0,
            "cfg_scale_text": 3.0,
            "t_schedule_mode": "linear",
            "sway_coeff": -1.0,
            "seed": seed,
        },
    }
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/synthesize",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=timeout) as response:
        audio = response.read()
        encoded_meta = response.headers.get("X-Voice-Meta")
    elapsed = time.perf_counter() - started
    if not encoded_meta:
        raise RuntimeError("Voice Lab response is missing X-Voice-Meta")
    metadata = json.loads(base64.b64decode(encoded_meta).decode("utf-8"))
    if len(audio) < 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise RuntimeError("Voice Lab returned an invalid WAV")
    return audio, metadata, elapsed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8767")
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument(
        "--remeasure-unmeasured",
        action="store_true",
        help="re-run existing WAVs that have no timing; preserve the original if hashes differ",
    )
    args = parser.parse_args()
    content = json.loads(SOURCE.read_text(encoding="utf-8"))["a0_content"]["rows"]
    if len(content) != 20 or not 1 <= args.limit <= 20:
        raise SystemExit("The source must contain exactly 20 A0 rows; --limit must be 1..20")

    output_root = EXPERIMENT / "audio/irodori-a0-steps"
    output_root.mkdir(parents=True, exist_ok=True)
    report_path = EXPERIMENT / "reports/irodori-a0-step-sweep.json"
    previous_rows: dict[tuple[int, str], dict[str, Any]] = {}
    if report_path.is_file():
        previous = json.loads(report_path.read_text(encoding="utf-8"))
        previous_rows = {
            (int(item["steps"]), str(item["source"])): item
            for item in previous.get("rows", [])
            if isinstance(item, dict) and item.get("steps") and item.get("source")
        }
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for steps in (6, 10):
        target = output_root / str(steps)
        target.mkdir(parents=True, exist_ok=True)
        for index, row in enumerate(content[: args.limit], 1):
            stem = Path(row["source"]).stem
            destination = target / f"{index:02d}_{stem}.wav"
            if destination.exists():
                previous_row = previous_rows.get((steps, row["source"]))
                if previous_row and previous_row.get("generation_seconds") is not None:
                    results.append({**previous_row, "status": "preserved_existing_timed_result"})
                    print(
                        f"PRESERVE existing/timed {destination.relative_to(EXPERIMENT)}", flush=True
                    )
                    continue
                if args.remeasure_unmeasured:
                    seed = 20261204 + index
                    print(
                        f"[remeasure {steps} steps] {index}/{args.limit} {row['source']}",
                        flush=True,
                    )
                    try:
                        wav_bytes, metadata, request_seconds = synthesize(
                            args.url, row["text"], steps, seed, args.timeout
                        )
                        generated_hash = hashlib.sha256(wav_bytes).hexdigest()
                        existing_hash = hashlib.sha256(destination.read_bytes()).hexdigest()
                        if generated_hash == existing_hash:
                            measured_destination = destination
                            status = "remeasured_same_audio_hash"
                        else:
                            measured_destination = destination.with_name(
                                f"{destination.stem}_remeasured{destination.suffix}"
                            )
                            if measured_destination.exists():
                                raise FileExistsError(
                                    "re-measured audio destination exists; refusing overwrite"
                                )
                            measured_destination.write_bytes(wav_bytes)
                            status = "remeasured_audio_hash_differs_original"
                        with wave.open(str(measured_destination), "rb") as wav:
                            wav_info = {
                                "sample_rate": wav.getframerate(),
                                "channels": wav.getnchannels(),
                                "frames": wav.getnframes(),
                                "sample_width_bytes": wav.getsampwidth(),
                            }
                        record = {
                            "index": index,
                            "source": row["source"],
                            "text": row["text"],
                            "steps": steps,
                            "schedule": "linear",
                            "seed": seed,
                            "status": status,
                            "generation_seconds": metadata.get("generation_seconds"),
                            "request_seconds": round(request_seconds, 4),
                            "audio_seconds": metadata.get("audio_seconds"),
                            "rtf_wall": metadata.get("rtf"),
                            "model_load_seconds": metadata.get("model_load_seconds"),
                            "device": metadata.get("device"),
                            "wav": measured_destination.relative_to(EXPERIMENT).as_posix(),
                            "wav_bytes": measured_destination.stat().st_size,
                            "sha256": generated_hash
                            if generated_hash == existing_hash
                            else hashlib.sha256(measured_destination.read_bytes()).hexdigest(),
                            **wav_info,
                        }
                        results.append(record)
                        print(json.dumps(record, ensure_ascii=False), flush=True)
                    except Exception as exc:  # retain all successes if one input fails
                        errors.append(
                            {
                                "source": row["source"],
                                "steps": str(steps),
                                "error": f"{type(exc).__name__}: {exc}",
                            }
                        )
                        print(f"ERROR {row['source']} ({steps}): {errors[-1]['error']}", flush=True)
                    continue
                # The first smoke run created row 1 before the full run. Its
                # timing record was not retained, so preserve the WAV and mark
                # the missing timing instead of silently omitting the sample.
                with wave.open(str(destination), "rb") as wav:
                    wav_info = {
                        "sample_rate": wav.getframerate(),
                        "channels": wav.getnchannels(),
                        "frames": wav.getnframes(),
                        "sample_width_bytes": wav.getsampwidth(),
                    }
                results.append(
                    {
                        "index": index,
                        "source": row["source"],
                        "text": row["text"],
                        "steps": steps,
                        "schedule": "linear",
                        "seed": 20261204 + index,
                        "status": "existing_smoke_artifact_timing_not_retained",
                        "generation_seconds": None,
                        "request_seconds": None,
                        "audio_seconds": round(wav_info["frames"] / wav_info["sample_rate"], 4),
                        "rtf_wall": None,
                        "model_load_seconds": None,
                        "device": "Apple MPS",
                        "wav": destination.relative_to(EXPERIMENT).as_posix(),
                        "wav_bytes": destination.stat().st_size,
                        "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
                        **wav_info,
                    }
                )
                print(
                    f"PRESERVE existing/unmeasured {destination.relative_to(EXPERIMENT)}",
                    flush=True,
                )
                continue
            seed = 20261204 + index
            print(f"[{steps} steps] {index}/{args.limit} {row['source']}", flush=True)
            try:
                wav_bytes, metadata, request_seconds = synthesize(
                    args.url, row["text"], steps, seed, args.timeout
                )
                destination.write_bytes(wav_bytes)
                with wave.open(str(destination), "rb") as wav:
                    wav_info = {
                        "sample_rate": wav.getframerate(),
                        "channels": wav.getnchannels(),
                        "frames": wav.getnframes(),
                        "sample_width_bytes": wav.getsampwidth(),
                    }
                record = {
                    "index": index,
                    "source": row["source"],
                    "text": row["text"],
                    "steps": steps,
                    "schedule": "linear",
                    "seed": seed,
                    "generation_seconds": metadata.get("generation_seconds"),
                    "request_seconds": round(request_seconds, 4),
                    "audio_seconds": metadata.get("audio_seconds"),
                    "rtf_wall": metadata.get("rtf"),
                    "model_load_seconds": metadata.get("model_load_seconds"),
                    "device": metadata.get("device"),
                    "wav": destination.relative_to(EXPERIMENT).as_posix(),
                    "wav_bytes": len(wav_bytes),
                    "sha256": hashlib.sha256(wav_bytes).hexdigest(),
                    **wav_info,
                }
                results.append(record)
                print(json.dumps(record, ensure_ascii=False), flush=True)
            except Exception as exc:  # retain all successes if one input fails
                errors.append(
                    {
                        "source": row["source"],
                        "steps": str(steps),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
                print(f"ERROR {row['source']} ({steps}): {errors[-1]['error']}", flush=True)

    timed_rows = [
        row
        for row in results
        if isinstance(row.get("generation_seconds"), (int, float))
        and isinstance(row.get("rtf_wall"), (int, float))
    ]
    summary = {}
    for steps in (6, 10):
        subset = [row for row in results if row.get("steps") == steps]
        timed = [
            row
            for row in subset
            if isinstance(row.get("generation_seconds"), (int, float))
            and isinstance(row.get("rtf_wall"), (int, float))
        ]
        generation = [float(row["generation_seconds"]) for row in timed]
        rtf_values = [float(row["rtf_wall"]) for row in timed]
        summary[str(steps)] = {
            "audio_count": len(subset),
            "timed_count": len(timed),
            "unmeasured_count": len(subset) - len(timed),
            "mean_generation_seconds": round(statistics.mean(generation), 4)
            if generation
            else None,
            "median_generation_seconds": round(statistics.median(generation), 4)
            if generation
            else None,
            "mean_rtf_wall": round(statistics.mean(rtf_values), 4) if rtf_values else None,
            "max_generation_seconds": round(max(generation), 4) if generation else None,
        }
    report = {
        "schema_version": 1,
        "model": "Aratako/Irodori-TTS-500M-v3",
        "runtime": "existing local Voice Lab worker; PyTorch MPS fp32",
        "source": (
            "the 20 exact A0 tts values read from project YAML and recorded in "
            "a0-tts-asr-comparison.json"
        ),
        "conditions": {
            "steps": [6, 10],
            "schedule": "linear",
            "duration_scale": 1.0,
            "cfg_scale_text": 3.0,
            "same_seed_per_source_across_step_counts": True,
        },
        "completed_audio_files": len(results),
        "timed_count": len(timed_rows),
        "unmeasured_count": len(results) - len(timed_rows),
        "summary": summary,
        "errors": errors,
        "rows": results,
    }
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    csv_path = EXPERIMENT / "reports/irodori-a0-step-sweep.csv"
    fields = [
        "index",
        "source",
        "text",
        "steps",
        "schedule",
        "seed",
        "generation_seconds",
        "request_seconds",
        "audio_seconds",
        "rtf_wall",
        "model_load_seconds",
        "sample_rate",
        "channels",
        "wav",
        "wav_bytes",
        "sha256",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: row.get(key) for key in fields} for row in results)
    print(f"\nCompleted {len(results)}; errors {len(errors)}")
    print(f"JSON: {report_path}")
    print(f"CSV: {csv_path}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
