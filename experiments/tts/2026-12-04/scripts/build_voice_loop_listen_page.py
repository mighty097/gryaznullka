"""Build a local HTML index for the Qwen voice-loop diagnostic WAVs."""

from __future__ import annotations

import html
import json
import statistics
from pathlib import Path

EXPERIMENT = Path(__file__).resolve().parents[1]
REPORTS = EXPERIMENT / "reports"
OUTPUT = EXPERIMENT / "ui/voice-loop-listen.html"
RUNS = [
    ("Buffered baseline · 512 tokens", "voice-loop-results-qwen3.5-4b-20261204-run2.json"),
    ("Warmed · 64 tokens", "voice-loop-results-qwen3.5-4b-20261204-optimized.json"),
    ("Single-scenario smoke · 64 tokens", "voice-loop-smoke-qwen3.5-4b.json"),
    ("Independent repeat · 64 tokens", "voice-loop-qwen3.5-4b-10-scenarios.json"),
]


def fmt(value: object, suffix: str = "s") -> str:
    if not isinstance(value, (int, float)):
        return "—"
    return f"{value:.2f}{suffix}"


def main() -> int:
    asr_by_wav = {}
    asr_path = REPORTS / "voice-loop-qwen-asr-check.json"
    if asr_path.is_file():
        asr_report = json.loads(asr_path.read_text(encoding="utf-8"))
        asr_by_wav = {row["wav"]: row for row in asr_report.get("rows", [])}

    sections = []
    total = 0
    for label, filename in RUNS:
        path = REPORTS / filename
        if not path.is_file():
            continue
        report = json.loads(path.read_text(encoding="utf-8"))
        rows = report.get("scenarios", [])
        total += len(rows)
        full_response = [
            row["end_to_first_http_audio_response_seconds"]
            for row in rows
            if isinstance(row.get("end_to_first_http_audio_response_seconds"), (int, float))
        ]
        full_median = statistics.median(full_response) if full_response else None
        cards = []
        for row in rows:
            wav = row.get("tts_wav_path")
            if not wav:
                continue
            audio_src = "../" + html.escape(wav, quote=True)
            asr = asr_by_wav.get(wav)
            asr_html = (
                "<div class='asr'>Kotoba: "
                f"{html.escape(asr['transcript'])} · CER {asr['cer']:.3f}</div>"
                if asr
                else ""
            )
            cards.append(
                "<article class='clip'>"
                f"<h3>{html.escape(row.get('id', ''))} · "
                f"{html.escape(row.get('japanese_sentence', ''))}</h3>"
                f"<div class='metrics'>audio {fmt(row.get('tts_audio_seconds'))} · "
                f"first chunk {fmt(row.get('tts_first_chunk_internal_seconds'))} · "
                f"end→chunk {fmt(row.get('end_to_first_generated_chunk_seconds'))} · "
                f"buffered response "
                f"{fmt(row.get('end_to_first_http_audio_response_seconds'))}</div>"
                f"<audio controls preload='none' src='{audio_src}'></audio>"
                f"{asr_html}</article>"
            )
        sections.append(
            "<section>"
            f"<h2>{html.escape(label)}</h2>"
            f"<p class='summary'>Scenarios: {len(rows)} · median internal first-chunk estimate: "
            f"{fmt(report.get('summary', {}).get('median_end_to_first_generated_chunk_seconds'))} "
            "· "
            f"median buffered response: {fmt(full_median)}</p>" + "\n".join(cards) + "</section>"
        )

    document = (
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Qwen voice-loop diagnostic audio</title><style>"
        "body{font:16px/1.5 system-ui,sans-serif;max-width:980px;"
        "margin:2rem auto;padding:0 1rem;color:#222}"
        "h1{font-size:1.55rem}h2{font-size:1.2rem;margin-top:2rem}"
        ".summary,.note{color:#555}"
        ".clip{border:1px solid #ccc;border-radius:9px;padding:12px;margin:10px 0}"
        ".clip h3{font-size:1rem;margin:0 0 5px}"
        ".metrics,.asr{font-size:.88rem;color:#555;margin:4px 0}"
        "audio{display:block;width:min(100%,520px);margin-top:8px}"
        "</style></head><body><h1>Qwen3.5-4B voice-loop — диагностические WAV</h1>"
        "<p class='note'>Это не выбранный голос и не слепое сравнение. Короткие A0-реплики "
        "синтезировались с разными ограничениями max_tokens; некоторые могут быть обрезаны "
        "или содержать лишнюю речь. ASR CER — только лексический фильтр, не оценка "
        "естественности или произношения.</p>"
        + "\n".join(sections)
        + f"<p class='note'>Всего клипов: {total}. "
        "Все аудиофайлы хранятся локально в пакете исследования.</p></body></html>\n"
    )
    OUTPUT.write_text(document, encoding="utf-8")
    print(f"Wrote {OUTPUT} with {total} clips")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
