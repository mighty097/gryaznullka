#!/usr/bin/env python3
"""Measure long-form Qwen 0.6B streaming speech for Serena and Ryan."""

from __future__ import annotations

import csv
import json
import math
import statistics
import time
import urllib.request
import wave
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
OUTPUT = EXPERIMENT / "audio/qwen06b-longform-serena-ryan"
REPORT = EXPERIMENT / "reports/qwen06b-longform-serena-ryan-2026-12-05.json"
CSV = REPORT.with_suffix(".csv")
TTS_URL = "http://127.0.0.1:8770"
ASR_URL = "http://127.0.0.1:8769/inference"
MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit"
SPEAKERS = ("serena", "ryan")
SEED_BASE = 20261205
SETTINGS = {
    "language": "Japanese",
    "stream": True,
    "stream_chunks": True,
    "streaming_interval": 0.25,
    "temperature": 0.7,
    "max_tokens": 512,
    "top_k": 50,
    "top_p": 0.9,
    "repetition_penalty": 1.1,
}

# 16 A0–A2 utterances. Three anchor utterances are repeated once per speaker
# with the same seed to check run-to-run stability without exceeding 40 clips.
PHRASES = [
    {
        "id": "greeting",
        "text": "こんにちは。今日はいい天気ですね。",
        "kind": "multi_sentence",
        "repeat": 2,
    },
    {
        "id": "self_intro",
        "text": "はじめまして。田中です。ロシアから来ました。",
        "kind": "multi_sentence",
        "repeat": 1,
    },
    {
        "id": "class_question",
        "text": "これは何ですか。日本語の教科書ですか。",
        "kind": "question_transition",
        "repeat": 2,
    },
    {
        "id": "where_question",
        "text": "駅はどこですか。ここから近いですか。",
        "kind": "question_transition",
        "repeat": 1,
    },
    {
        "id": "daily_routine",
        "text": "毎朝七時に起きます。それから、朝ご飯を食べます。",
        "kind": "multi_sentence",
        "repeat": 1,
    },
    {
        "id": "weekend",
        "text": "日曜日は何をしますか。私は家で本を読みます。",
        "kind": "question_transition",
        "repeat": 1,
    },
    {
        "id": "request",
        "text": "すみません、もう一度ゆっくり話してください。",
        "kind": "polite_request",
        "repeat": 1,
    },
    {
        "id": "understanding",
        "text": "日本語は少し分かります。でも、漢字はまだ難しいです。",
        "kind": "multi_sentence",
        "repeat": 1,
    },
    {
        "id": "restaurant",
        "text": "水を一杯ください。それから、メニューを見せてください。",
        "kind": "polite_request",
        "repeat": 1,
    },
    {
        "id": "plans",
        "text": "明日は学校へ行きますか。それとも、家で勉強しますか。",
        "kind": "question_transition",
        "repeat": 2,
    },
    {
        "id": "reason",
        "text": "今日は少し疲れています。ですから、早く寝ます。",
        "kind": "multi_sentence",
        "repeat": 1,
    },
    {
        "id": "past",
        "text": "昨日、友達と映画を見ました。とても面白かったです。",
        "kind": "multi_sentence",
        "repeat": 1,
    },
    {
        "id": "invitation",
        "text": "週末、一緒に図書館へ行きませんか。午後は空いていますか。",
        "kind": "question_transition",
        "repeat": 1,
    },
    {
        "id": "directions",
        "text": "この道をまっすぐ行ってください。右に郵便局があります。",
        "kind": "instruction_transition",
        "repeat": 1,
    },
    {
        "id": "weather",
        "text": "明日は雨が降るでしょうか。傘を持って行ったほうがいいですか。",
        "kind": "question_transition",
        "repeat": 1,
    },
    {
        "id": "closing",
        "text": "今日はありがとうございました。また来週、ここで会いましょう。",
        "kind": "multi_sentence",
        "repeat": 1,
    },
]

ASR_ORTHOGRAPHIC_VARIANTS = {
    "daily_routine": ["毎朝7時に起きます。それから朝ごはんを食べます。"],
    "restaurant": ["水をいっぱいください。それからメニューを見せてください。"],
    "weather": [
        "明日は雨が降るでしょうか。傘を持って行ったほうがいいですか。",
        "明日は雨が降るでしょうか。傘を持っていった方がいいですか。",
        "明日は雨が降るでしょうか。傘を持っていったほうがいいですか。",
    ],
}


def normalize(text: str) -> str:
    import unicodedata

    value = unicodedata.normalize("NFKC", text)
    return "".join(
        c for c in value if not c.isspace() and c not in "、。，．！？!?「」『』（）()・…"
    )


def character_error_rate(reference: str, hypothesis: str) -> float:
    previous = list(range(len(hypothesis) + 1))
    for index, expected in enumerate(reference, 1):
        current = [index]
        for offset, actual in enumerate(hypothesis, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[offset] + 1,
                    previous[offset - 1] + (expected != actual),
                )
            )
        previous = current
    return previous[-1] / max(1, len(reference))


def transcribe(path: Path) -> tuple[str, float]:
    boundary = "----SenseiLongformBoundary"
    body = bytearray()
    for name, value in (
        ("language", "ja"),
        ("temperature", "0.0"),
        ("temperature_inc", "0.2"),
        ("response_format", "json"),
    ):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        (
            f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode()
    )
    body.extend(path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        ASR_URL,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=90) as response:
        result = json.loads(response.read().decode("utf-8"))
    transcript = result.get("text")
    if not isinstance(transcript, str):
        raise RuntimeError(f"ASR response missing text for {path.name}")
    return transcript.strip(), round(time.perf_counter() - started, 4)


def synthesize(phrase: dict, speaker: str, repeat_index: int) -> dict:
    seed = SEED_BASE + PHRASES.index(phrase) + 1
    payload = {
        "engine": "qwen",
        "text": phrase["text"],
        "settings": {**SETTINGS, "speaker": speaker, "seed": seed},
    }
    request = urllib.request.Request(
        TTS_URL + "/synthesize-stream",
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    first_chunk = None
    chunk_count = 0
    done_meta = None
    with urllib.request.urlopen(request, timeout=240) as response:
        for raw in response:
            if not raw.strip():
                continue
            event = json.loads(raw)
            if event.get("type") == "chunk":
                chunk_count += 1
                if first_chunk is None:
                    first_chunk = time.perf_counter() - started
            elif event.get("type") == "done":
                done_meta = event.get("meta")
            elif event.get("type") == "error":
                raise RuntimeError(event.get("error", "stream synthesis failed"))
    http_seconds = time.perf_counter() - started
    if not isinstance(done_meta, dict):
        raise RuntimeError(f"Missing done metadata for {phrase['id']}/{speaker}")
    relative = Path(str(done_meta.get("wav_path", "")))
    source = (EXPERIMENT / "ui" / relative).resolve()
    if (
        relative.is_absolute()
        or not source.is_relative_to((EXPERIMENT / "ui").resolve())
        or not source.is_file()
    ):
        raise RuntimeError(f"Invalid worker WAV path: {relative}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    target = OUTPUT / f"{phrase['id']}_{speaker}_r{repeat_index}.wav"
    target.write_bytes(source.read_bytes())
    transcript, asr_seconds = transcribe(target)
    expected = normalize(phrase["text"])
    actual = normalize(transcript)
    accepted = {expected}
    accepted.update(normalize(item) for item in ASR_ORTHOGRAPHIC_VARIANTS.get(phrase["id"], []))
    with wave.open(str(target), "rb") as wav_file:
        frames = wav_file.getnframes()
        sample_rate = wav_file.getframerate()
        audio_seconds = frames / sample_rate
        pcm = wav_file.readframes(frames)
        sample_width = wav_file.getsampwidth()
    if sample_width != 2:
        raise RuntimeError(f"Expected PCM16 WAV, got sample width {sample_width}")
    import array

    samples = array.array("h")
    samples.frombytes(pcm)
    if samples.itemsize != 2:
        raise RuntimeError("Unexpected PCM sample width")
    peak = max((abs(value) for value in samples), default=0) / 32768
    clipped = sum(1 for value in samples if abs(value) >= 32760)
    tail_count = min(len(samples), max(1, int(sample_rate * 0.05)))
    tail_rms = math.sqrt(sum((value / 32768) ** 2 for value in samples[-tail_count:]) / tail_count)
    return {
        "phrase_id": phrase["id"],
        "text": phrase["text"],
        "kind": phrase["kind"],
        "speaker": speaker,
        "repeat_index": repeat_index,
        "seed": seed,
        "wav": str(target.relative_to(EXPERIMENT)),
        "wav_bytes": target.stat().st_size,
        "first_network_chunk_seconds": round(first_chunk, 4) if first_chunk is not None else None,
        "http_stream_seconds": round(http_seconds, 4),
        "generation_seconds": done_meta.get("generation_seconds"),
        "worker_first_chunk_seconds": done_meta.get("first_chunk_seconds"),
        "audio_seconds": round(audio_seconds, 4),
        "rtf": round(float(done_meta.get("generation_seconds", 0)) / audio_seconds, 4)
        if audio_seconds
        else None,
        "chunk_count": chunk_count,
        "sample_rate": sample_rate,
        "peak_abs": round(peak, 6),
        "near_clip_samples": clipped,
        "last_50ms_rms": round(tail_rms, 6),
        "asr_transcript": transcript,
        "asr_seconds": asr_seconds,
        "asr_exact_match": actual == expected,
        "asr_accepted_match": actual in accepted,
        "asr_cer": round(character_error_rate(expected, actual), 4),
    }


def main() -> int:
    with urllib.request.urlopen(TTS_URL + "/health", timeout=5) as response:
        health = json.loads(response.read())
    expected_model = MODEL
    with urllib.request.urlopen(TTS_URL + "/models", timeout=5) as response:
        models = json.loads(response.read()).get("models", {})
    actual_model = models.get("qwen", {}).get("model")
    if actual_model != expected_model:
        raise SystemExit(f"Unexpected Qwen model: {actual_model!r}")
    rows = []
    for phrase in PHRASES:
        for speaker in SPEAKERS:
            for repeat_index in range(1, phrase["repeat"] + 1):
                row = synthesize(phrase, speaker, repeat_index)
                rows.append(row)
                print(
                    json.dumps(
                        {
                            k: row[k]
                            for k in (
                                "phrase_id",
                                "speaker",
                                "repeat_index",
                                "first_network_chunk_seconds",
                                "generation_seconds",
                                "audio_seconds",
                                "rtf",
                                "asr_exact_match",
                            )
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
    summary = {}
    for speaker in SPEAKERS:
        subset = [row for row in rows if row["speaker"] == speaker]
        summary[speaker] = {
            "clips": len(subset),
            "asr_exact_matches": sum(bool(row["asr_exact_match"]) for row in subset),
            "asr_accepted_matches": sum(bool(row["asr_accepted_match"]) for row in subset),
            "median_first_network_chunk_seconds": round(
                statistics.median(
                    row["first_network_chunk_seconds"]
                    for row in subset
                    if row["first_network_chunk_seconds"] is not None
                ),
                4,
            ),
            "median_generation_seconds": round(
                statistics.median(row["generation_seconds"] for row in subset), 4
            ),
            "median_audio_seconds": round(
                statistics.median(row["audio_seconds"] for row in subset), 4
            ),
            "median_rtf": round(statistics.median(row["rtf"] for row in subset), 4),
            "median_asr_cer": round(statistics.median(row["asr_cer"] for row in subset), 4),
            "near_clip_samples": sum(row["near_clip_samples"] for row in subset),
        }
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "model": MODEL,
        "server_health": health,
        "speakers": list(SPEAKERS),
        "settings": SETTINGS,
        "phrases": PHRASES,
        "asr_orthographic_variants": ASR_ORTHOGRAPHIC_VARIANTS,
        "rows": rows,
        "speaker_summary": summary,
        "scope_note": (
            "Synthetic TTS diagnostics only. ASR checks text integrity, not timbre, "
            "native pronunciation or prosody. First network chunk is not browser/physical "
            "audible onset. Peak/tail metrics are signal diagnostics, not a clipping/"
            "naturalness verdict. Three anchor phrases are repeated with identical seeds."
        ),
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fields = list(rows[0])
    with CSV.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Completed {len(rows)} clips. JSON: {REPORT}; CSV: {CSV}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
