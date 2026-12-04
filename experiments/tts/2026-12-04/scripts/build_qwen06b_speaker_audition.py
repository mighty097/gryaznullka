"""Generate and build a blinded four-speaker audition set for Qwen 0.6B."""

# The embedded HTML/JS template intentionally uses long source lines.
# ruff: noqa: E501

from __future__ import annotations

import base64
import csv
import html
import json
import random
import re
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
OUT = EXPERIMENT / "audio/qwen06b-speaker-sweep"
REPORT = EXPERIMENT / "reports/qwen06b-speaker-sweep-2026-12-05.json"
KEY = EXPERIMENT / "reports/qwen06b-speaker-audition-key.json"
PAGE = EXPERIMENT / "ui/qwen06b-speaker-audition.html"
BASE_URL = "http://127.0.0.1:8770"
MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit"
SPEAKERS = ("ono_anna", "serena", "uncle_fu", "ryan")
PHRASES = (
    ("greeting", "こんにちは。"),
    ("thanks", "ありがとうございます。"),
    ("self_intro", "私は学生です。"),
    ("book", "これは本です。"),
    ("blue", "あおです。"),
    ("face", "かおです。"),
    ("above", "つくえのうえです。"),
    ("station", "次は、池袋。池袋です。"),
    ("question", "これは何ですか。"),
    ("farewell", "また明日。"),
)
EXPECTED_VARIANTS = {
    "blue": ("あおです。", "青です。"),
    "face": ("かおです。", "顔です。"),
    "above": ("つくえのうえです。", "机の上です。"),
}
SEED = 20261205
ASR_URL = "http://127.0.0.1:8769/inference"


def normalize_japanese(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    return re.sub(r"[\s、。，．！？!?・「」『』（）()]+", "", value)


def character_error_rate(reference: str, hypothesis: str) -> float:
    previous = list(range(len(hypothesis) + 1))
    for i, left in enumerate(reference, 1):
        current = [i]
        for j, right in enumerate(hypothesis, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[j] + 1,
                    previous[j - 1] + (left != right),
                )
            )
        previous = current
    return previous[-1] / max(1, len(reference))


def transcribe_wav(path: Path) -> tuple[str, float]:
    boundary = "----QwenSpeakerSweepBoundary"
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
        f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
        "Content-Type: audio/wav\r\n\r\n".encode()
    )
    body.extend(path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        ASR_URL,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=90) as response:
        result = json.loads(response.read().decode("utf-8"))
    transcript = result.get("text")
    if not isinstance(transcript, str):
        raise RuntimeError(f"ASR response has no text field for {path.name}")
    return transcript.strip(), round(time.perf_counter() - started, 4)


def request_json(path: str, payload: dict | None = None) -> tuple[dict, bytes | None, dict]:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    request = urllib.request.Request(
        BASE_URL + path,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        headers = dict(response.headers.items())
        body = response.read()
    if path == "/health":
        return json.loads(body), None, headers
    return {}, body, headers


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    previous_rows = {}
    if REPORT.is_file():
        previous = json.loads(REPORT.read_text(encoding="utf-8"))
        previous_rows = {
            (row.get("phrase_id"), row.get("speaker")): row
            for row in previous.get("rows", [])
            if isinstance(row, dict)
        }
    health, _, _ = request_json("/health")
    if not health.get("ready") or health.get("active_worker") != "qwen":
        raise SystemExit(f"Qwen server is not ready: {health}")

    rows = []
    for phrase_index, (phrase_id, text) in enumerate(PHRASES, 1):
        for speaker in SPEAKERS:
            target = OUT / f"{phrase_index:02d}_{phrase_id}_{speaker}.wav"
            if target.exists() and target.stat().st_size > 44:
                previous_row = previous_rows.get((phrase_id, speaker), {})
                rows.append(
                    {
                        **previous_row,
                        "phrase_index": phrase_index,
                        "phrase_id": phrase_id,
                        "text": text,
                        "speaker": speaker,
                        "wav": str(target.relative_to(EXPERIMENT)),
                        "wav_bytes": target.stat().st_size,
                        "reused": True,
                    }
                )
                continue
            started = time.perf_counter()
            _, wav, headers = request_json(
                "/synthesize",
                {
                    "engine": "qwen",
                    "text": text,
                    "settings": {
                        "language": "Japanese",
                        "speaker": speaker,
                        "temperature": 0.7,
                        "max_tokens": 256,
                        "top_k": 50,
                        "top_p": 0.9,
                        "repetition_penalty": 1.1,
                        "seed": SEED + phrase_index,
                    },
                },
            )
            if not wav or not wav.startswith(b"RIFF"):
                raise RuntimeError(f"Invalid WAV response for {phrase_id}/{speaker}")
            target.write_bytes(wav)
            meta_raw = base64.b64decode(headers["X-Voice-Meta"])
            meta = json.loads(meta_raw)
            row = {
                "phrase_index": phrase_index,
                "phrase_id": phrase_id,
                "text": text,
                "speaker": speaker,
                "generation_seconds": meta.get("generation_seconds"),
                "audio_seconds": meta.get("audio_seconds"),
                "rtf": meta.get("rtf"),
                "first_chunk_seconds": meta.get("first_chunk_seconds"),
                "wav": str(target.relative_to(EXPERIMENT)),
                "wav_bytes": len(wav),
                "http_seconds": round(time.perf_counter() - started, 4),
                "reused": False,
            }
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)

    for row in rows:
        path = EXPERIMENT / row["wav"]
        transcript, asr_seconds = transcribe_wav(path)
        actual = normalize_japanese(transcript)
        expected_variants = tuple(
            normalize_japanese(value)
            for value in EXPECTED_VARIANTS.get(row["phrase_id"], (row["text"],))
        )
        row["asr_transcript"] = transcript
        row["asr_seconds"] = asr_seconds
        row["asr_allowed_variants"] = list(expected_variants)
        row["asr_exact_match"] = actual in expected_variants
        row["asr_cer"] = round(
            min(character_error_rate(expected, actual) for expected in expected_variants), 4
        )
        print(
            json.dumps(
                {
                    "asr": row["phrase_id"],
                    "speaker": row["speaker"],
                    "transcript": transcript,
                    "exact": row["asr_exact_match"],
                    "cer": row["asr_cer"],
                    "seconds": asr_seconds,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    speaker_summary = {}
    for speaker in SPEAKERS:
        speaker_rows = [row for row in rows if row["speaker"] == speaker]
        speaker_summary[speaker] = {
            "clips": len(speaker_rows),
            "asr_exact_matches": sum(bool(row["asr_exact_match"]) for row in speaker_rows),
            "mean_cer": round(
                sum(float(row["asr_cer"]) for row in speaker_rows) / len(speaker_rows), 4
            ),
            "mean_generation_seconds": round(
                sum(float(row.get("generation_seconds") or 0) for row in speaker_rows)
                / len(speaker_rows),
                4,
            ),
            "mean_audio_seconds": round(
                sum(float(row.get("audio_seconds") or 0) for row in speaker_rows)
                / len(speaker_rows),
                4,
            ),
        }

    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "model": MODEL,
        "server_health": health,
        "speakers": list(SPEAKERS),
        "phrases": [{"id": k, "text": v} for k, v in PHRASES],
        "settings": {
            "language": "Japanese",
            "temperature": 0.7,
            "max_tokens": 256,
            "top_k": 50,
            "top_p": 0.9,
            "repetition_penalty": 1.1,
            "seed_base": SEED,
        },
        "rows": rows,
        "kotoba_whisper_v2_q5_0": {
            "endpoint": ASR_URL,
            "normalization": "NFKC; whitespace and Japanese punctuation removed; listed kana/kanji variants accepted",
            "allowed_kanji_variants": EXPECTED_VARIANTS,
            "speaker_summary": speaker_summary,
            "scope_note": "Synthetic TTS-to-ASR diagnostic only; not a human pronunciation score or independent native-speaker review.",
        },
        "scope_note": "Same 0.6B checkpoint and sampling settings; generation timings are operational observations, not voice-quality scores. Human ratings are collected separately.",
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (REPORT.with_suffix(".csv")).open("w", newline="", encoding="utf-8") as handle:
        fields = [
            "phrase_index",
            "phrase_id",
            "text",
            "speaker",
            "generation_seconds",
            "audio_seconds",
            "rtf",
            "first_chunk_seconds",
            "http_seconds",
            "asr_transcript",
            "asr_seconds",
            "asr_exact_match",
            "asr_cer",
            "wav",
            "wav_bytes",
            "reused",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: row.get(key) for key in fields} for row in rows)

    rng = random.Random(SEED)
    key_items, sections = [], []
    for phrase_index, (phrase_id, text) in enumerate(PHRASES, 1):
        variants = list(SPEAKERS)
        rng.shuffle(variants)
        clips, cards = [], []
        for label, speaker in zip("ABCD", variants, strict=True):
            audio = f"/speaker-audition/audio/{phrase_index:02d}_{phrase_id}_{speaker}.wav"
            clips.append({"label": label, "speaker": speaker, "audio": audio})
            cards.append(
                "<section class='clip'><h3>Вариант " + label + "</h3>"
                f"<audio controls preload='none' src='{html.escape(audio, quote=True)}'></audio>"
                f"<label>Оценка 1–5<input type='number' min='1' max='5' step='1' data-rating='{phrase_index}:{label}'></label>"
                f"<label>Заметки<textarea rows='2' data-notes='{phrase_index}:{label}' placeholder='Произношение, естественность, тембр, ритм…'></textarea></label></section>"
            )
        key_items.append(
            {"item": phrase_index, "phrase_id": phrase_id, "text": text, "clips": clips}
        )
        sections.append(
            f"<details{' open' if phrase_index == 1 else ''}><summary>{phrase_index:02d}. {html.escape(text)}</summary>"
            "<p>Одна фраза — четыре голоса. Порядок перемешан; названия голосов скрыты.</p>"
            f"<div class='clips'>{''.join(cards)}</div></details>"
        )
    KEY.write_text(
        json.dumps({"seed": SEED, "model": MODEL, "items": key_items}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    PAGE.write_text(HTML.replace("__SECTIONS__", "\n".join(sections)), encoding="utf-8")
    print(f"Created {len(rows)} clips; report={REPORT}; page={PAGE}")
    return 0


HTML = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Qwen 0.6B — слепое сравнение голосов</title><style>
body{font:16px/1.5 system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#202124;background:#fafafa}h1{font-size:1.55rem}p{color:#444}details{background:white;border:1px solid #ddd;border-radius:10px;padding:.9rem 1rem;margin:1rem 0}summary{cursor:pointer;font-weight:650}.clips{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:1rem}.clip{border:1px solid #ddd;border-radius:8px;padding:.8rem}.clip h3{margin:.1rem 0 .6rem}.clip audio{width:100%}label{display:block;font-size:.9rem;margin:.7rem 0}input,textarea{display:block;box-sizing:border-box;margin-top:.25rem;padding:.45rem;border:1px solid #bbb;border-radius:5px;font:inherit}input{max-width:5rem}.toolbar{position:sticky;bottom:0;background:#fafaf0;padding:1rem 0;border-top:1px solid #ddd}button{padding:.65rem 1rem;border:0;border-radius:7px;background:#222;color:white;font:inherit;cursor:pointer}
</style></head><body><h1>Qwen 0.6B — сравнение четырёх голосов</h1><p>40 записей: 10 японских фраз × 4 голоса. В каждой строке варианты A–D перемешаны. Слушайте по возможности в случайном порядке; оценивайте естественность, чёткость японского, ритм и приятность тембра. Все клипы созданы одной моделью Qwen 0.6B с одинаковыми параметрами.</p><p>Оценка субъективная. Эта проверка не заменяет оценку носителем языка и отдельную проверку точности произношения.</p>__SECTIONS__<div class="toolbar"><p id="progress">Оценок: 0/40</p><p id="save">Оценки автоматически сохраняются в этом браузере. Экспортируйте CSV после заполнения.</p><button id="export">Экспортировать CSV</button></div><script>
const key='qwen06b-speaker-blind-ratings-2026-12-05';const progress=document.getElementById('progress'),save=document.getElementById('save');function update(){const n=[...document.querySelectorAll('[data-rating]')].filter(x=>x.value.trim()).length;progress.textContent=`Оценок: ${n}/40`;}try{const data=JSON.parse(localStorage.getItem(key)||'{}');for(const [k,v] of Object.entries(data)){const [kind,id]=k.split('|');const el=[...document.querySelectorAll(`[data-${kind}]`)].find(x=>x.dataset[kind]===id);if(el)el.value=String(v);}save.textContent='Предыдущие оценки восстановлены.';}catch(e){save.textContent='Не удалось восстановить сохранённые оценки.';}document.addEventListener('input',e=>{const el=e.target,kind=el.dataset.rating?'rating':el.dataset.notes?'notes':null;if(!kind)return;try{const data=JSON.parse(localStorage.getItem(key)||'{}');data[`${kind}|${el.dataset[kind]}`]=el.value;localStorage.setItem(key,JSON.stringify(data));save.textContent='Изменения сохранены локально.';}catch(err){save.textContent='Автосохранение недоступно — экспортируйте CSV.';}update();});update();document.getElementById('export').onclick=()=>{const rows=[['item','phrase','variant','rating','notes']];document.querySelectorAll('details').forEach((section,i)=>{const phrase=section.querySelector('summary').textContent.trim();for(const label of 'ABCD'){const rating=section.querySelector(`[data-rating="${i+1}:${label}"]`).value;const notes=section.querySelector(`[data-notes="${i+1}:${label}"]`).value;rows.push([i+1,phrase,label,rating,notes]);}});const csv=rows.map(r=>r.map(v=>'"'+String(v??'').replaceAll('"','""')+'"').join(',')).join('\n');const blob=new Blob(['\ufeff'+csv],{type:'text/csv;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='qwen06b-speaker-ratings.csv';a.click();URL.revokeObjectURL(url);};
</script></body></html>"""


if __name__ == "__main__":
    raise SystemExit(main())
