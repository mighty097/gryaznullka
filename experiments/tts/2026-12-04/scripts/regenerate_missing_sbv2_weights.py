"""Regenerate the two Neutral style-weight WAVs missing from the first package."""

from __future__ import annotations

import json
import time
import urllib.request
import wave
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
TEXT = "次は、池袋。池袋です。"
VARIANTS = (("10_Neutral-weight-0_85.wav", 0.85), ("11_Neutral-weight-1_20.wav", 1.20))


def main() -> int:
    output = EXPERIMENT / "audio/sbv2-style-sweep"
    output.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for filename, weight in VARIANTS:
        destination = output / filename
        if destination.exists():
            print(f"SKIP existing {destination}", flush=True)
            continue
        payload = {
            "text": TEXT,
            "settings": {
                "style": "Neutral",
                "style_weight": weight,
                "sdp_ratio": 0.15,
                "noise": 0.35,
                "noise_w": 0.55,
                "length": 0.92,
                "pitch_scale": 1.0,
                "intonation_scale": 0.85,
                "line_split": False,
            },
        }
        request = urllib.request.Request(
            "http://127.0.0.1:8766/synthesize",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started = time.perf_counter()
        with urllib.request.urlopen(request, timeout=180) as response:
            audio = response.read()
            metadata = json.loads(response.headers.get("X-SBV2-Meta", "{}"))
        elapsed = time.perf_counter() - started
        if len(audio) < 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
            raise RuntimeError(f"Invalid WAV returned for {filename}")
        destination.write_bytes(audio)
        with wave.open(str(destination), "rb") as wav:
            info = {
                "sample_rate": wav.getframerate(),
                "channels": wav.getnchannels(),
                "frames": wav.getnframes(),
            }
        row = {
            "file": filename,
            "label": f"Neutral-weight-{weight:.2f}",
            "style": "Neutral",
            "style_weight": weight,
            "settings": payload["settings"],
            "generation_seconds": metadata.get("generation_seconds"),
            "request_seconds": round(elapsed, 4),
            "audio_seconds": metadata.get("audio_seconds"),
            "rtf": metadata.get("rtf"),
            "bytes": len(audio),
            "device": metadata.get("device"),
            **info,
        }
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    report_path = EXPERIMENT / "reports/sbv2je-missing-weight-regeneration.json"
    report_path.write_text(
        json.dumps({"text": TEXT, "rows": rows}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
