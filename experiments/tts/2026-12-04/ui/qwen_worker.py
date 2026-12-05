#!/usr/bin/env python3
"""Persistent JSONL worker for the locally cached Qwen3-TTS MLX model."""

from __future__ import annotations

import base64
import gc
import json
import os
import pathlib
import sys
import time
from datetime import datetime

BASE = pathlib.Path(__file__).resolve().parent
LAB = pathlib.Path("/tmp/japanese-sensei-audio-lab")
OUT = BASE / "output" / "qwen"
OUT.mkdir(parents=True, exist_ok=True)
MODEL_ID = os.environ.get(
    "SENSEI_QWEN_TTS_MODEL_ID",
    "mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit",
)
SPEAKERS = ["serena", "vivian", "ono_anna", "sohee", "aiden", "ryan", "uncle_fu", "eric", "dylan"]
LANGUAGES = [
    "Japanese",
    "English",
    "Russian",
    "Chinese",
    "German",
    "Italian",
    "Portuguese",
    "Spanish",
    "Korean",
    "French",
]

# Keep all library/model chatter off stdout; stdout is the JSONL protocol.
protocol = sys.stdout
sys.stdout = sys.stderr
import mlx.core as mx  # noqa: E402
import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
from mlx_audio.tts.utils import load_model  # noqa: E402
from qwen_stream_metrics import (  # noqa: E402
    codec_token_counts,
    public_exception_message,
    write_exception_traceback,
)

load_start = time.perf_counter()
model = load_model(MODEL_ID)
model_load_seconds = time.perf_counter() - load_start
print(
    json.dumps(
        {
            "type": "ready",
            "model": MODEL_ID,
            "speakers": SPEAKERS,
            "languages": LANGUAGES,
            "device": "Apple MLX",
            "load_seconds": round(model_load_seconds, 4),
        }
    ),
    file=protocol,
    flush=True,
)

for raw in sys.stdin:
    stream_chunks = False
    try:
        req = json.loads(raw)
        text = str(req.get("text", "")).strip()
        settings = req.get("settings") or {}
        if not text or len(text) > 5000:
            raise ValueError("Текст должен содержать от 1 до 5000 символов")
        speaker = str(settings.get("speaker", "serena")).lower()
        if speaker not in SPEAKERS:
            raise ValueError(f"Неизвестный голос: {speaker}")
        language = str(settings.get("language", "Japanese"))
        if language.lower() not in [x.lower() for x in LANGUAGES]:
            raise ValueError(f"Неподдерживаемый язык: {language}")
        options = {
            "temperature": float(settings.get("temperature", 0.9)),
            "max_tokens": int(settings.get("max_tokens", 2048)),
            "top_k": int(settings.get("top_k", 50)),
            "top_p": float(settings.get("top_p", 1.0)),
            "repetition_penalty": float(settings.get("repetition_penalty", 1.05)),
        }
        ranges = {
            "temperature": (0.05, 2.0),
            "max_tokens": (32, 8192),
            "top_k": (1, 100),
            "top_p": (0.05, 1.0),
            "repetition_penalty": (0.5, 2.5),
        }
        for key, (lo, hi) in ranges.items():
            if not lo <= options[key] <= hi:
                raise ValueError(f"{key} вне диапазона {lo}..{hi}")
        instruct = str(settings.get("instruct", "")).strip() or None
        seed = int(settings.get("seed", 20261204))
        mx.random.seed(seed)
        streaming = bool(settings.get("stream", False))
        stream_chunks = bool(settings.get("stream_chunks", False))
        streaming_interval = float(settings.get("streaming_interval", 1.0))
        if not 0.25 <= streaming_interval <= 5.0:
            raise ValueError("streaming_interval вне диапазона 0.25..5.0")
        start = time.perf_counter()
        first_chunk_seconds = None
        if streaming:
            generated = []
            chunks = []
            for part in model.generate_custom_voice(
                text=text,
                speaker=speaker,
                language=language,
                instruct=instruct,
                stream=True,
                streaming_interval=streaming_interval,
                **options,
            ):
                if first_chunk_seconds is None:
                    first_chunk_seconds = time.perf_counter() - start
                generated.append(part)
                part_audio = np.asarray(part.audio)
                chunks.append(part_audio)
                if stream_chunks:
                    pcm = np.clip(part_audio.reshape(-1), -1.0, 1.0)
                    pcm16 = (pcm * 32767.0).astype("<i2").tobytes()
                    print(
                        json.dumps(
                            {
                                "type": "chunk",
                                "index": len(chunks) - 1,
                                "audio_b64": base64.b64encode(pcm16).decode("ascii"),
                                "sample_rate": int(part.sample_rate),
                                "channels": 1,
                                "frames": len(pcm),
                                "format": "pcm_s16le",
                            }
                        ),
                        file=protocol,
                        flush=True,
                    )
            if chunks:
                audio = np.concatenate(chunks, axis=0)
        else:
            generated = list(
                model.generate_custom_voice(
                    text=text, speaker=speaker, language=language, instruct=instruct, **options
                )
            )
            if generated:
                audio = np.asarray(generated[-1].audio)
        wall = time.perf_counter() - start
        if not generated:
            raise RuntimeError("Модель не вернула аудио")
        item = generated[-1]
        sr = int(item.sample_rate)
        if audio.size == 0 or sr <= 0:
            raise RuntimeError("Модель вернула пустой аудиобуфер")
        duration = len(audio) / sr
        token_counts = codec_token_counts(generated)
        filename = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + "_" + speaker + ".wav"
        path = OUT / filename
        sf.write(path, audio, sr, subtype="PCM_16")
        meta = {
            "engine": "Qwen3-TTS",
            "model": MODEL_ID,
            "speaker": speaker,
            "language": language,
            "instruct": instruct,
            "generation_seconds": round(wall, 4),
            "audio_seconds": round(duration, 4),
            "rtf": round(wall / duration, 4) if duration else None,
            "speed_factor": round(duration / wall, 4) if wall else None,
            "model_processing_seconds": round(
                sum(float(x.processing_time_seconds) for x in generated), 4
            ),
            "streaming": streaming,
            "streaming_interval": streaming_interval if streaming else None,
            "streaming_chunks": len(generated) if streaming else 1,
            "codec_token_count": sum(token_counts) if token_counts is not None else None,
            "codec_token_counts_per_chunk": token_counts,
            "codec_token_count_source": (
                "mlx-audio GenerationResult.token_count" if token_counts is not None else None
            ),
            "first_chunk_seconds": round(first_chunk_seconds, 4)
            if first_chunk_seconds is not None
            else None,
            "sample_rate": sr,
            "channels": 1 if audio.ndim == 1 else int(audio.shape[1]),
            "peak_memory_gb": round(float(item.peak_memory_usage), 3),
            "device": "Apple MLX",
            "saved_as": str(path.relative_to(BASE)),
            "seed": seed,
            "settings": settings,
        }
        if stream_chunks:
            print(
                json.dumps({"type": "done", "ok": True, "meta": meta, "wav_path": str(path)}),
                file=protocol,
                flush=True,
            )
        else:
            print(
                json.dumps({"ok": True, "meta": meta, "wav_path": str(path)}),
                file=protocol,
                flush=True,
            )
        del generated, audio, item
        mx.clear_cache()
        gc.collect()
    except Exception as exc:
        # Keep the browser protocol concise while retaining the complete local
        # traceback for diagnosing model/runtime failures after the request.
        write_exception_traceback(exc, sys.stderr)
        if stream_chunks:
            print(
                json.dumps({"type": "error", "error": public_exception_message(exc)}),
                file=protocol,
                flush=True,
            )
        else:
            print(
                json.dumps({"ok": False, "error": public_exception_message(exc)}),
                file=protocol,
                flush=True,
            )
