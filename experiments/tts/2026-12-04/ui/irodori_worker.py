#!/usr/bin/env python3
"""Persistent JSONL worker for Irodori-TTS-500M-v3 on Apple MPS."""

from __future__ import annotations

import glob
import json
import os
import pathlib
import sys
import time
from datetime import datetime

BASE = pathlib.Path(__file__).resolve().parent
LAB = pathlib.Path("/tmp/japanese-sensei-audio-lab")
SRC = LAB / "irodori-src"
OUT = BASE / "output" / "irodori"
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(SRC))

protocol = sys.stdout
sys.stdout = sys.stderr
import torch  # noqa: E402
from irodori_tts.inference_runtime import (  # noqa: E402
    InferenceRuntime,
    RuntimeKey,
    SamplingRequest,
    save_wav,
)

matches = glob.glob(
    os.path.expanduser(
        "~/.cache/huggingface/hub/models--Aratako--Irodori-TTS-500M-v3/snapshots/*/model.safetensors"
    )
)
if not matches or not pathlib.Path(matches[0]).is_file():
    raise SystemExit("Irodori-TTS-500M-v3 checkpoint is not present in the local HF cache")
checkpoint = pathlib.Path(matches[0])
if not torch.backends.mps.is_available():
    raise SystemExit("Apple MPS is unavailable; refusing CPU fallback")
load_start = time.perf_counter()
runtime = InferenceRuntime.from_key(
    RuntimeKey(
        checkpoint=str(checkpoint),
        model_device="mps",
        codec_device="mps",
        model_precision="fp32",
        codec_precision="fp32",
    )
)
model_load_seconds = time.perf_counter() - load_start
print(
    json.dumps(
        {
            "type": "ready",
            "model": "Aratako/Irodori-TTS-500M-v3",
            "checkpoint_bytes": checkpoint.stat().st_size,
            "load_seconds": round(model_load_seconds, 4),
            "device": "Apple MPS",
            "supports_reference_audio": bool(runtime.model_cfg.use_speaker_condition_resolved),
            "supports_caption": bool(runtime.model_cfg.use_caption_condition),
            "supports_duration_prediction": bool(runtime.model_cfg.use_duration_predictor),
        }
    ),
    file=protocol,
    flush=True,
)

for raw in sys.stdin:
    try:
        req = json.loads(raw)
        text = str(req.get("text", "")).strip()
        settings = req.get("settings") or {}
        if not text or len(text) > 5000:
            raise ValueError("Текст должен содержать от 1 до 5000 символов")
        ref_id = req.get("reference_id")
        ref_path = None
        if ref_id:
            candidate = (BASE / "references" / pathlib.Path(str(ref_id)).name).resolve()
            if candidate.parent != (BASE / "references").resolve() or not candidate.is_file():
                raise ValueError("Файл голосового образца не найден")
            ref_path = str(candidate)
        num_steps = int(settings.get("num_steps", 40))
        duration_scale = float(settings.get("duration_scale", 1.0))
        cfg_scale_text = float(settings.get("cfg_scale_text", 3.0))
        seed = int(settings.get("seed", 20261204))
        schedule = str(settings.get("t_schedule_mode", "linear"))
        sway = float(settings.get("sway_coeff", -1.0))
        if not 1 <= num_steps <= 100:
            raise ValueError("num_steps вне диапазона 1..100")
        if not 0.5 <= duration_scale <= 2.0:
            raise ValueError("duration_scale вне диапазона 0.5..2.0")
        if not 0.1 <= cfg_scale_text <= 12.0:
            raise ValueError("cfg_scale_text вне диапазона 0.1..12")
        if schedule not in ("linear", "sway"):
            raise ValueError("Неизвестный timestep schedule")
        start = time.perf_counter()
        result = runtime.synthesize(
            SamplingRequest(
                text=text,
                ref_wav=ref_path,
                no_ref=ref_path is None,
                num_steps=num_steps,
                duration_scale=duration_scale,
                cfg_scale_text=cfg_scale_text,
                seed=seed,
                t_schedule_mode=schedule,
                sway_coeff=sway,
            )
        )
        wall = time.perf_counter() - start
        audio = result.audio
        duration = float(audio.shape[-1]) / int(result.sample_rate)
        filename = (
            datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            + ("_reference" if ref_path else "_default")
            + ".wav"
        )
        path = OUT / filename
        save_wav(path, audio, result.sample_rate)
        meta = {
            "engine": "Irodori-TTS",
            "model": "Aratako/Irodori-TTS-500M-v3",
            "voice_reference": bool(ref_path),
            "generation_seconds": round(wall, 4),
            "model_total_to_decode_seconds": round(float(result.total_to_decode), 4),
            "stage_timings": {name: round(float(sec), 4) for name, sec in result.stage_timings},
            "audio_seconds": round(duration, 4),
            "rtf": round(wall / duration, 4) if duration else None,
            "speed_factor": round(duration / wall, 4) if wall else None,
            "sample_rate": int(result.sample_rate),
            "channels": int(audio.shape[0]) if audio.ndim > 1 else 1,
            "device": "Apple MPS",
            "saved_as": str(path.relative_to(BASE)),
            "seed": result.used_seed,
            "settings": settings,
        }
        print(
            json.dumps({"ok": True, "meta": meta, "wav_path": str(path)}), file=protocol, flush=True
        )
    except Exception as exc:
        print(
            json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}),
            file=protocol,
            flush=True,
        )
