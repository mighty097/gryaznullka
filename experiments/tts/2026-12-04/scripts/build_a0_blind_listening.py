"""Build a randomized, model-label-hidden listening page for the 20 A0 TTS rows."""

from __future__ import annotations

import html
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
SOURCE = EXPERIMENT / "reports/a0-tts-asr-comparison.json"
STEP_SWEEP = EXPERIMENT / "reports/irodori-a0-step-sweep.json"
SEED = 20261204


def main() -> int:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))["a0_content"]["rows"]
    sweep_rows = json.loads(STEP_SWEEP.read_text(encoding="utf-8")).get("rows", [])
    sweep_audio = {
        (int(item["steps"]), item["source"]): item["wav"]
        for item in sweep_rows
        if isinstance(item, dict) and item.get("steps") and item.get("source") and item.get("wav")
    }
    rng = random.Random(SEED)
    key_rows = []
    html_rows = []
    for index, row in enumerate(source, 1):
        stem = Path(row["source"]).stem
        variants = [
            ("Qwen 1.7B · Ono_Anna", f"audio/a0-qwen-ja/{index:02d}_{stem}.wav"),
            ("Irodori · 40 steps", f"audio/a0-irodori-ja/{index:02d}_{stem}.wav"),
            (
                "Irodori · 10 steps",
                sweep_audio.get(
                    (10, row["source"]), f"audio/irodori-a0-steps/10/{index:02d}_{stem}.wav"
                ),
            ),
            (
                "Irodori · 6 steps",
                sweep_audio.get(
                    (6, row["source"]), f"audio/irodori-a0-steps/6/{index:02d}_{stem}.wav"
                ),
            ),
        ]
        rng.shuffle(variants)
        mapping = []
        players = []
        for label, (engine, path) in zip(("A", "B", "C", "D"), variants, strict=True):
            mapping.append({"label": label, "engine": engine, "audio": path})
            players.append(
                "<section class='clip'>"
                f"<h3>Образец {label}</h3>"
                f"<audio controls preload='none' src='../{html.escape(path, quote=True)}'></audio>"
                f"<label>Общая оценка (1–5)<input type='number' "
                f"min='1' max='5' step='1' data-rating='{index}:{label}'></label>"
                f"<label>Заметки<textarea rows='2' data-notes='{index}:{label}' "
                "placeholder='Произношение, естественность, ритм…'></textarea></label>"
                "</section>"
            )
        key_rows.append(
            {"item": index, "source": row["source"], "text": row["text"], "clips": mapping}
        )
        open_attr = " open" if index == 1 else ""
        html_rows.append(
            f"<details{open_attr}><summary>{index:02d}. {html.escape(row['text'])} "
            f"<span>({html.escape(row['source'])})</span></summary>"
            "<p class='instruction'>Слушайте образцы A–D в любом порядке. Движки не подписаны.</p>"
            f"<div class='clips'>{''.join(players)}</div></details>"
        )

    key_path = EXPERIMENT / "reports/a0-blind-listening-key.json"
    key_path.write_text(
        json.dumps(
            {
                "seed": SEED,
                "method": "deterministic per-item shuffle; engine labels hidden in the HTML UI",
                "items": key_rows,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    page = (
        """<!doctype html>
<html lang="ru">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>A0 — слепое прослушивание TTS</title>
<style>
body{font:16px/1.5 system-ui,-apple-system,sans-serif;max-width:1100px;
margin:2rem auto;padding:0 1rem;color:#202124;background:#fafafa}
h1{font-size:1.6rem}
p{color:#444}
.instruction{margin:.4rem 0 1rem}
details{background:white;border:1px solid #ddd;border-radius:10px;
padding:.9rem 1rem;margin:1rem 0}
summary{cursor:pointer;font-weight:650}
summary span{font-weight:400;color:#666;font-size:.9rem}
.clips{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:1rem}
.clip{border:1px solid #e1e1e1;border-radius:8px;padding:.8rem}
.clip h3{margin:.1rem 0 .6rem}
.clip audio{width:100%}
label{display:block;font-size:.9rem;margin:.7rem 0}
input,textarea{display:block;width:100%;box-sizing:border-box;margin-top:.25rem;
padding:.45rem;border:1px solid #bbb;border-radius:5px;font:inherit}
input{max-width:6rem}
button{padding:.65rem 1rem;border:0;border-radius:7px;background:#222;
color:white;font:inherit;cursor:pointer}
.toolbar{position:sticky;bottom:0;background:#fafaf0;padding:1rem 0;
border-top:1px solid #ddd}
</style></head><body>
<h1>A0 — слепое сравнение японского TTS</h1>
<p>В каждой строке четыре записи одной и той же фразы: A–D. Порядок
перемешан отдельно для каждой фразы. Оценивайте разборчивость,
естественность, произношение и ритм. Названия движков не показываются.</p>
<p>Короткие отдельные кана могут звучать неестественно даже у хорошего
синтезатора. Сравнивайте варианты внутри каждой строки, а не только
отдельные клипы.</p>
"""
        + "\n".join(html_rows)
        + """
<div class="toolbar">
<p id="progress">Оценок заполнено: 0/80</p>
<p id="save-status">Оценки автоматически сохраняются в этом браузере.
Экспортируйте CSV как резервную копию.</p>
<button id="export">Экспортировать оценки в CSV</button>
</div>
<script>
const storageKey='japanese-sensei-a0-tts-blind-ratings-2026-12-04';
const progress=document.getElementById('progress');
const saveStatus=document.getElementById('save-status');
function updateProgress(){
 const rated=[...document.querySelectorAll('input[data-rating]')]
  .filter(field=>field.value.trim()!=='').length;
 progress.textContent=`Оценок заполнено: ${rated}/80`;
}
try{
 const saved=JSON.parse(localStorage.getItem(storageKey)||'{}');
 for(const [key,value] of Object.entries(saved)){
  const split=key.indexOf(':');
  const kind=key.slice(0,split),id=key.slice(split+1);
  const selector=kind==='rating'?'data-rating':'data-notes';
  const field=[...document.querySelectorAll(`[${selector}]`)]
   .find(item=>item.getAttribute(selector)===id);
  if(field)field.value=String(value);
 }
 saveStatus.textContent='Сохранённые оценки восстановлены из этого браузера.';
}catch(error){
 saveStatus.textContent='Автовосстановление недоступно; экспортируйте CSV регулярно.';
}
document.addEventListener('input',event=>{
 const field=event.target;
 const kind=field.dataset.rating?'rating':field.dataset.notes?'notes':null;
 if(!kind)return;
 try{
  const saved=JSON.parse(localStorage.getItem(storageKey)||'{}');
  saved[`${kind}:${field.dataset[kind]}`]=field.value;
  localStorage.setItem(storageKey,JSON.stringify(saved));
  saveStatus.textContent='Последние изменения сохранены в браузере.';
 }catch(error){
  saveStatus.textContent='Автосохранение недоступно; экспортируйте CSV вручную.';
 }
 updateProgress();
});
updateProgress();
document.getElementById('export').addEventListener('click',()=>{
 const rows=[['item','kana_or_phrase','clip','rating_1_to_5','notes']];
 document.querySelectorAll('details').forEach((section,i)=>{
  const phrase=section.querySelector('summary').childNodes[0].textContent.trim();
  ['A','B','C','D'].forEach(label=>{
   const rating=section.querySelector(`[data-rating="${i+1}:${label}"]`).value;
   const notes=section.querySelector(`[data-notes="${i+1}:${label}"]`).value;
   rows.push([i+1,phrase,label,rating,notes]);
  });
 });
 const csv=rows.map(row=>row.map(v=>
  '"'+String(v??'').replaceAll('"','""')+'"'
 ).join(',')).join('\\n');
 const blob=new Blob(['\\ufeff'+csv],{type:'text/csv;charset=utf-8'});
 const url=URL.createObjectURL(blob);
 const a=document.createElement('a');a.href=url;
 a.download='a0-tts-blind-ratings.csv';a.click();
 URL.revokeObjectURL(url);
});
</script></body></html>
"""
    )
    page_path = EXPERIMENT / "ui/a0-blind-listen.html"
    page_path.write_text(page, encoding="utf-8")
    print(f"Listening page: {page_path}")
    print(f"Answer key: {key_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
