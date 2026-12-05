#!/usr/bin/env python3
# ruff: noqa: E501  # Embedded HTML/CSS/JS is intentionally kept as a literal template.
"""Build a blind Serena-vs-Ryan audition page from the long-form report."""

from __future__ import annotations

import html
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
REPORT = EXPERIMENT / "reports/qwen06b-longform-serena-ryan-2026-12-05.json"
KEY = EXPERIMENT / "reports/qwen06b-longform-audition-key.json"
PAGE = EXPERIMENT / "ui/qwen06b-longform-audition.html"
SEED = 20261205

HTML = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Длинные японские реплики — слепое сравнение</title>
<style>
body{font:16px/1.5 system-ui,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;color:#202124;background:#fafafa}
h1{font-size:1.55rem}p{color:#444}.item{background:white;border:1px solid #ddd;border-radius:10px;padding:1rem;margin:1rem 0}
.clips{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:1rem}.clip{border:1px solid #ddd;border-radius:8px;padding:.8rem}
audio{width:100%}label{display:block;margin:.7rem 0;font-size:.92rem}input,textarea{font:inherit;box-sizing:border-box;max-width:100%;padding:.4rem;border:1px solid #bbb;border-radius:5px}
textarea{width:100%}.toolbar{position:sticky;bottom:0;background:#fafaf0;padding:1rem 0;border-top:1px solid #ddd}button{padding:.7rem 1rem;border:0;border-radius:7px;background:#222;color:white;font:inherit;cursor:pointer}
</style></head><body>
<h1>Длинные японские реплики — слепое сравнение</h1>
<p>Сравнивайте A и B внутри каждой фразы. Оценивайте естественность, ритм, переходы между предложениями, вопросительную интонацию и отсутствие обрывов. Названия голосов скрыты; порядок вариантов перемешан независимо для каждой фразы.</p>
<p>Это субъективная оценка двух синтетических голосов, а не проверка правильности японского носителем языка. Оценки сохраняются только в этом браузере; экспортируйте CSV после прослушивания.</p>
__ITEMS__
<div class="toolbar"><p id="progress">Оценок: 0/32</p><p id="save">Автосохранение локально.</p><button id="export">Экспортировать CSV</button></div>
<script>
const key='qwen06b-longform-blind-ratings-2026-12-05';
const progress=document.getElementById('progress'),save=document.getElementById('save');
function validRating(value){return /^[1-5]$/.test(String(value??'').trim());}
function readSavedData(){const raw=localStorage.getItem(key);if(!raw)return {};const data=JSON.parse(raw);if(!data||typeof data!=='object'||Array.isArray(data))throw new Error('Некорректный формат localStorage');return data;}
function fieldSelector(kind,id){return /^(rating|notes)$/.test(kind)&&/^[a-z0-9_]+:[AB]$/.test(id)?`[data-${kind}="${id}"]`:null;}
function update(){const n=[...document.querySelectorAll('[data-rating]')].filter(x=>validRating(x.value)).length;progress.textContent=`Оценок: ${n}/32`;}
let storageNeedsRecovery=false;
try{const data=readSavedData();for(const [k,v] of Object.entries(data)){const split=k.indexOf('|');if(split<1||typeof v!=='string')continue;const kind=k.slice(0,split),id=k.slice(split+1),selector=fieldSelector(kind,id);if(!selector)continue;if(kind==='rating'&&!validRating(v))continue;const el=document.querySelector(selector);if(el)el.value=v;}save.textContent='Предыдущие оценки восстановлены (некорректные записи пропущены).';}catch(e){storageNeedsRecovery=true;save.textContent='Не удалось восстановить оценки: данные localStorage повреждены. Новые оценки можно сохранить заново.';}
document.addEventListener('input',e=>{const el=e.target;if(!el.dataset.rating&&!el.dataset.notes)return;try{const data=storageNeedsRecovery?{}:readSavedData();data[`${el.dataset.rating?'rating':'notes'}|${el.dataset.rating||el.dataset.notes}`]=el.value;localStorage.setItem(key,JSON.stringify(data));storageNeedsRecovery=false;save.textContent='Изменения сохранены локально.';}catch(err){save.textContent='Автосохранение недоступно — проверьте localStorage и экспортируйте CSV.';}update();});
update();document.getElementById('export').onclick=()=>{const items=[...document.querySelectorAll('.item')],ratings=[...document.querySelectorAll('[data-rating]')],notes=[...document.querySelectorAll('[data-notes]')],ids=items.map(item=>item.dataset.phrase);if(items.length!==16||ratings.length!==32||notes.length!==32||new Set(ids).size!==16||ids.some(id=>!/^[a-z0-9_]+$/.test(id))){save.textContent='Экспорт остановлен: структура эксперимента повреждена (ожидаются 16 фраз и 32 пары полей).';return;}const ratingMap=new Map(ratings.map(el=>[el.dataset.rating,el])),notesMap=new Map(notes.map(el=>[el.dataset.notes,el]));if(ratingMap.size!==32||notesMap.size!==32){save.textContent='Экспорт остановлен: найдены повторяющиеся поля оценки или заметок.';return;}const rows=[['phrase_id','phrase','variant','rating','notes']];let firstInvalid=null;for(const item of items){const id=item.dataset.phrase,phraseNode=item.querySelector('.phrase');if(!phraseNode){save.textContent='Экспорт остановлен: у фразы отсутствует текст.';return;}for(const label of ['A','B']){const rating=ratingMap.get(`${id}:${label}`),note=notesMap.get(`${id}:${label}`);if(!rating||!note){save.textContent=`Экспорт остановлен: неполная пара полей для ${id}:${label}.`;return;}if(!validRating(rating.value)&&!firstInvalid)firstInvalid=rating;rows.push([id,phraseNode.textContent,label,rating.value,note.value]);}}if(firstInvalid){const invalid=ratings.filter(x=>!validRating(x.value));save.textContent=`Экспорт остановлен: требуется ещё ${invalid.length} корректных оценок от 1 до 5.`;firstInvalid.focus();return;}const csv=rows.map(r=>r.map(v=>'"'+String(v??'').replaceAll('"','""')+'"').join(',')).join('\n');const blob=new Blob(['\ufeff'+csv],{type:'text/csv;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='qwen06b-longform-ratings.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
</script></body></html>"""


def main() -> int:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    rng = random.Random(SEED)
    key_items = []
    sections = []
    for phrase in report["phrases"]:
        rows = [
            row
            for row in report["rows"]
            if row["phrase_id"] == phrase["id"] and row["repeat_index"] == 1
        ]
        if {row["speaker"] for row in rows} != {"serena", "ryan"}:
            raise SystemExit(f"Missing primary audio pair for {phrase['id']}")
        rng.shuffle(rows)
        clips = []
        cards = []
        for label, row in zip(("A", "B"), rows, strict=True):
            filename = Path(row["wav"]).name
            audio_url = f"/longform-audition/audio/{filename}"
            clips.append({"label": label, "speaker": row["speaker"], "audio": audio_url})
            cards.append(
                f"<section class='clip'><h3>Вариант {label}</h3>"
                f"<audio controls preload='none' src='{html.escape(audio_url, quote=True)}'></audio>"
                f"<label>Оценка 1–5<input type='number' min='1' max='5' step='1' data-rating='{phrase['id']}:{label}'></label>"
                f"<label>Заметки<textarea rows='2' data-notes='{phrase['id']}:{label}' placeholder='Интонация, паузы, ритм, обрывы…'></textarea></label></section>"
            )
        key_items.append({"phrase_id": phrase["id"], "text": phrase["text"], "clips": clips})
        sections.append(
            f"<section class='item' data-phrase='{phrase['id']}'><h2 class='phrase'>{html.escape(phrase['text'])}</h2>"
            f"<div class='clips'>{''.join(cards)}</div></section>"
        )
    KEY.write_text(
        json.dumps(
            {"seed": SEED, "report": str(REPORT.relative_to(ROOT)), "items": key_items},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    PAGE.write_text(HTML.replace("__ITEMS__", "\n".join(sections)), encoding="utf-8")
    print(f"Created blind page for {len(key_items)} phrases: {PAGE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
