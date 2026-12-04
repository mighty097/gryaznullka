"""Run one ASR engine against the private 30-clip novice recording manifest."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
import unicodedata
import urllib.request
import wave
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
DEFAULT_MANIFEST = EXPERIMENT / "scenarios/novice-asr-30.local.json"
HAAS_SOURCE = Path("/tmp/japanese-sensei-audio-lab/haas-ja-local/src")
HAAS_MODEL = Path("/tmp/japanese-sensei-audio-lab/haas-mlx-model")
PARAKEET_MODEL = Path("/tmp/japanese-sensei-audio-lab/parakeet-0.6b-ja-coreml")


def normalize_japanese(text: str, converter: Any) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    hira = "".join(item.get("hira", item.get("orig", "")) for item in converter.convert(normalized))
    return re.sub(r"[^ぁ-ゖー]", "", hira)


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


def kotoba_transcribe(audio_path: Path, base_url: str, timeout: float) -> tuple[str, float]:
    boundary = "----SenseiNoviceASRBoundary"
    body = bytearray()
    for name, value in (("language", "ja"), ("response_format", "json")):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        (
            f'Content-Disposition: form-data; name="file"; '
            f'filename="{audio_path.name}"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode()
    )
    body.extend(audio_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/inference",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    elapsed = time.perf_counter() - started
    if not isinstance(payload.get("text"), str):
        raise RuntimeError("Kotoba whisper-server response has no string text field")
    return payload["text"].strip(), elapsed


def wav_duration(audio_path: Path) -> float:
    with wave.open(str(audio_path), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, choices=("kotoba", "parakeet", "haas"))
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--kotoba-url", default="http://127.0.0.1:8769")
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument(
        "--compute-units", choices=("all", "cpu_and_ane", "cpu_only"), default="all"
    )
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    scenarios = manifest.get("scenarios")
    if not isinstance(scenarios, list) or len(scenarios) != 30:
        parser.error("manifest must contain exactly 30 scenarios")
    resolved = []
    for scenario in scenarios:
        audio = Path(scenario["audio_path"])
        if not audio.is_absolute():
            audio = EXPERIMENT / audio
        if not audio.is_file():
            parser.error(f"recording missing for {scenario['id']}: {audio}")
        resolved.append((scenario, audio))
    if args.preflight:
        if args.engine == "kotoba":
            with urllib.request.urlopen(args.kotoba_url.rstrip("/") + "/", timeout=3):
                pass
        elif args.engine == "parakeet":
            model_dir = args.model_dir or PARAKEET_MODEL
            for name in (
                "metadata.json",
                "vocab.json",
                "Preprocessor.mlpackage/Manifest.json",
                "Encoder.mlpackage/Manifest.json",
                "CtcDecoder.mlpackage/Manifest.json",
            ):
                if not (model_dir / name).is_file():
                    parser.error(f"Parakeet asset missing: {model_dir / name}")
        elif not (args.model_dir or HAAS_MODEL).joinpath("model.safetensors").is_file():
            parser.error(f"Haas weights missing: {args.model_dir or HAAS_MODEL}")
        print(
            json.dumps(
                {"valid": True, "engine": args.engine, "recordings": len(resolved)}, indent=2
            )
        )
        return 0

    from pykakasi import kakasi

    converter = kakasi()
    model_load_seconds: float | None = None
    parakeet = None
    haas_backend = None
    haas_tokenizer = None
    if args.engine == "parakeet":
        from tools.parakeet_coreml_asr import ParakeetJapaneseCTC

        parakeet = ParakeetJapaneseCTC(
            args.model_dir or PARAKEET_MODEL, compute_units=args.compute_units
        )
        model_load_seconds = parakeet.load_seconds
    elif args.engine == "haas":
        sys.path.insert(0, str(HAAS_SOURCE))
        from haas_ja_local import load_audio, load_model, transcribe

        model_load_started = time.perf_counter()
        haas_backend, haas_tokenizer = load_model(args.model_dir or HAAS_MODEL)
        model_load_seconds = time.perf_counter() - model_load_started
        haas_load_audio = load_audio
        haas_transcribe = transcribe
        # Keep callables local without making Haas a hard dependency for other engines.
    else:
        haas_load_audio = None
        haas_transcribe = None
        with urllib.request.urlopen(args.kotoba_url.rstrip("/") + "/", timeout=3):
            pass

    rows = []
    for index, (scenario, audio_path) in enumerate(resolved, 1):
        started = time.perf_counter()
        if args.engine == "kotoba":
            transcript, inference_seconds = kotoba_transcribe(
                audio_path, args.kotoba_url, args.timeout
            )
            audio_seconds = wav_duration(audio_path)
            rtf = inference_seconds / audio_seconds if audio_seconds else None
        elif args.engine == "parakeet":
            result = parakeet.transcribe(audio_path)
            transcript = result["text"]
            inference_seconds = result["inference_seconds"]
            audio_seconds = result["audio_seconds"]
            rtf = result["rtf_wall"]
        else:
            audio = haas_load_audio(str(audio_path))
            audio_seconds = len(audio) / 16_000
            inference_started = time.perf_counter()
            result = haas_transcribe(haas_backend, haas_tokenizer, audio)
            inference_seconds = time.perf_counter() - inference_started
            transcript = result.text
            rtf = inference_seconds / audio_seconds if audio_seconds else None
        expected = normalize_japanese(scenario["reference_ja"], converter)
        observed = normalize_japanese(transcript, converter)
        edits = levenshtein(expected, observed)
        row = {
            "id": scenario["id"],
            "recording_mode": scenario.get("recording_mode"),
            "recording_prompt": scenario.get("recording_prompt"),
            "reference_full": scenario.get("reference_full"),
            "reference_ja": scenario["reference_ja"],
            "transcript": transcript,
            "expected_norm": expected,
            "observed_norm": observed,
            "char_edits": edits,
            "cer_ja_only": round(edits / max(1, len(expected)), 4),
            "inference_seconds": round(inference_seconds, 4),
            "audio_seconds": round(audio_seconds, 4) if audio_seconds is not None else None,
            "rtf_wall": round(rtf, 4) if rtf is not None else None,
            "audio_path": str(audio_path),
            "scenario_wall_seconds": round(time.perf_counter() - started, 4),
        }
        rows.append(row)
        print(
            f"[{index}/30] {row['id']} CER={row['cer_ja_only']:.3f} "
            f"ASR={row['inference_seconds']:.3f}s",
            flush=True,
        )

    by_mode = {}
    for mode in ("japanese_only", "ru_ja_mixed"):
        subset = [row for row in rows if row["recording_mode"] == mode]
        cers = [row["cer_ja_only"] for row in subset]
        by_mode[mode] = {
            "count": len(subset),
            "mean_cer_ja_only": round(statistics.mean(cers), 4) if cers else None,
            "median_cer_ja_only": round(statistics.median(cers), 4) if cers else None,
            "exact_match_count": sum(value == 0 for value in cers),
        }
    report = {
        "schema_version": 1,
        "engine": args.engine,
        "model_load_seconds": round(model_load_seconds, 4)
        if model_load_seconds is not None
        else None,
        "manifest": str(args.manifest),
        "input_kind": "user-recorded novice speech",
        "metric": "Japanese-only CER after NFKC + pykakasi hiragana normalization",
        "summary": by_mode,
        "rows": rows,
    }
    output = args.output or EXPERIMENT / f"scenarios/novice-asr-30-{args.engine}.local.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"summary": by_mode, "output": str(output)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
