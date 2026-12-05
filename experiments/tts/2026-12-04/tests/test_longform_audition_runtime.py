from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

# ruff: noqa: E501  # Embedded JavaScript harness is intentionally kept verbatim.

PAGE = Path(__file__).resolve().parents[1] / "ui" / "qwen06b-longform-audition.html"

NODE_HARNESS = r"""
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(0, 'utf8');
const storage = new Map();
const phraseIds = ['greeting','self_intro','class_question','where_question','daily_routine','weekend','request','understanding','restaurant','plans','reason','past','invitation','directions','weather','closing'];
function makeDocument() {
  const fields = new Map();
  const ratings = [];
  const notesFields = [];
  const items = [];
  for (const id of phraseIds) {
    const item = {dataset:{phrase:id}, querySelector(selector) {
      if(selector==='.phrase')return {textContent:`Phrase ${id}, Japanese text`};
      const match = selector.match(/data-(rating|notes)="([^"]+)"/);
      return match ? fields.get(`${match[1]}|${match[2]}`) : null;
    }};
    items.push(item);
    for (const label of ['A','B']) {
      const rating = {value:'',dataset:{rating:`${id}:${label}`},focused:false,focus(){this.focused=true;}};
      const notes = {value:'',dataset:{notes:`${id}:${label}`}};
      fields.set(`rating|${id}:${label}`,rating);
      fields.set(`notes|${id}:${label}`,notes);
      ratings.push(rating);
      notesFields.push(notes);
    }
  }
  const progress={textContent:''}, save={textContent:''}, button={onclick:null};
  const listeners={};
  const doc={
    getElementById(id){return ({progress,save,export:button})[id];},
    querySelectorAll(selector){return selector==='[data-rating]'?ratings:selector==='[data-notes]'?notesFields:selector==='.item'?items:[];},
    querySelector(selector){const match=selector.match(/data-(rating|notes)="([^"]+)"/);return match?fields.get(`${match[1]}|${match[2]}`):null;},
    addEventListener(name,fn){listeners[name]=fn;},
    createElement(tag){if(tag!=='a')throw new Error('unexpected element '+tag);return {click(){download=this.download;},href:'',download:''};}
  };
  return {doc,fields,ratings,notesFields,items,listeners,progress,save,button};
}
class FakeBlob {constructor(parts,options){this.parts=parts;this.options=options;}}
function boot(storageWriteFails=false) {
  const dom=makeDocument();
  let download=''; let revoked=''; let blob;
  const context={document:dom.doc,localStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>{if(storageWriteFails)throw new Error('quota exceeded');storage.set(k,v);}},
    Blob:class extends FakeBlob {constructor(parts,options){super(parts,options);blob=this;}},
    URL:{createObjectURL:()=> 'blob:ratings',revokeObjectURL:url=>{revoked=url;}},
    setTimeout:fn=>{fn();return 1;},
  };
  dom.doc.createElement=tag=>({href:'',download:'',click(){download=this.download;}});
  vm.createContext(context); vm.runInContext(source,context);
  return { ...dom, getDownload:()=>download, getBlob:()=>blob, getRevoked:()=>revoked };
}
const first=boot();
first.button.onclick();
if(first.getDownload()!=='')throw new Error('incomplete ratings must not export');
if(!first.save.textContent.includes('32'))throw new Error('incomplete export reason was not shown');
first.ratings[0].value='9';
first.listeners.input({target:first.ratings[0]});
if(first.progress.textContent!=='Оценок: 0/32')throw new Error('invalid score must not count toward progress');
first.button.onclick();
if(first.getDownload()!=='')throw new Error('out-of-range ratings must not export');
if(!first.ratings[0].focused)throw new Error('first invalid rating was not focused');
first.ratings[0].value='';
for (const field of first.ratings) {
  field.value='4';
  first.listeners.input({target:field});
}
const special=first.fields.get('notes|greeting:A');
special.value='clear, "natural"\nsecond line';
first.listeners.input({target:special});
if(first.progress.textContent!=='Оценок: 32/32')throw new Error('progress count is wrong');
const saved=JSON.parse(storage.values().next().value);
if(!Object.keys(saved).some(k=>k==='rating|greeting:A') || !Object.keys(saved).some(k=>k==='notes|greeting:A'))throw new Error('rating/note were not persisted');

const restored=boot();
if(restored.fields.get('rating|greeting:A').value!=='4')throw new Error('rating was not restored');
if(restored.fields.get('notes|greeting:A').value!==special.value)throw new Error('note was not restored');
if(restored.progress.textContent!=='Оценок: 32/32')throw new Error('restored progress is wrong');
restored.button.onclick();
const csv=restored.getBlob().parts.join('');
if(!csv.startsWith('\ufeff"phrase_id"'))throw new Error('CSV UTF-8 BOM/header missing');
let quoted=false,records=1;
for(let i=0;i<csv.length;i++){
  if(csv[i]==='"' && quoted && csv[i+1]==='"'){i++;continue;}
  if(csv[i]==='"')quoted=!quoted;
  else if(csv[i]==='\n' && !quoted)records++;
}
if(records!==33)throw new Error('CSV must contain one header and 32 variants');
if(!csv.includes('"clear, ""natural""\nsecond line"'))throw new Error('CSV quoting/newline escaping failed');
if(restored.getDownload()!=='qwen06b-longform-ratings.csv')throw new Error('CSV filename is wrong');
if(restored.getRevoked()!=='blob:ratings')throw new Error('temporary download URL was not revoked');
const damaged=boot();
for(const field of damaged.ratings)field.value='3';
damaged.fields.delete('notes|greeting:A');
damaged.notesFields.splice(0,1);
damaged.button.onclick();
if(damaged.getDownload()!=='')throw new Error('incomplete DOM pair must not export');
if(!damaged.save.textContent.includes('структура эксперимента повреждена'))throw new Error('incomplete DOM structure was not diagnosed');
storage.set('qwen06b-longform-blind-ratings-2026-12-05',JSON.stringify({'rating|greeting:A':'9','notes|greeting:A':'kept','bad|selector"]':'ignored'}));
const damagedStorage=boot();
if(damagedStorage.fields.get('rating|greeting:A').value!=='')throw new Error('invalid stored rating must be ignored');
if(damagedStorage.fields.get('notes|greeting:A').value!=='kept')throw new Error('valid note beside corrupt data was not restored');
storage.set('qwen06b-longform-blind-ratings-2026-12-05',JSON.stringify({'rating|greeting:A':'4','notes|greeting:A':17,'unknown|greeting:A':'ignored'}));
const partialStorage=boot();
if(partialStorage.fields.get('rating|greeting:A').value!=='4')throw new Error('valid rating beside invalid fields was not restored');
if(partialStorage.fields.get('notes|greeting:A').value!=='')throw new Error('non-string note was restored');
storage.set('qwen06b-longform-blind-ratings-2026-12-05','{broken');
const brokenStorage=boot();
if(!brokenStorage.save.textContent.includes('повреждены'))throw new Error('malformed localStorage was not reported');
brokenStorage.ratings[0].value='5';
brokenStorage.listeners.input({target:brokenStorage.ratings[0]});
const recoveredStorage=boot();
if(recoveredStorage.fields.get('rating|greeting:A').value!=='5')throw new Error('editing after malformed localStorage did not recover autosave');
if(recoveredStorage.progress.textContent!=='Оценок: 1/32')throw new Error('recovered progress did not count the valid rating');
const quota=boot(true);
quota.ratings.forEach(field=>field.value='2');
quota.listeners.input({target:quota.ratings[0]});
if(!quota.save.textContent.includes('Автосохранение недоступно'))throw new Error('localStorage write failure was not reported');
quota.listeners.input({target:quota.fields.get('notes|greeting:A')});
quota.button.onclick();
if(quota.getDownload()!=='qwen06b-longform-ratings.csv')throw new Error('CSV export must remain available when localStorage writes fail');
process.stdout.write('PASS persistence/restore/CSV export (32 variants)\n');
"""


def test_longform_audition_saves_restores_and_exports_csv() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for browser-script runtime checks")
    page = PAGE.read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", page, flags=re.DOTALL)
    assert len(scripts) == 1
    result = subprocess.run(
        [node, "-e", NODE_HARNESS],
        input=scripts[0],
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS persistence/restore/CSV export (32 variants)" in result.stdout


def test_blind_page_contains_sixteen_balanced_serena_ryan_pairs() -> None:
    page = PAGE.read_text(encoding="utf-8")
    sections = re.findall(
        r"<section class='item' data-phrase='([^']+)'>(.*?)(?=<section class='item' data-phrase=|<div class=\"toolbar\")",
        page,
        flags=re.DOTALL,
    )
    assert len(sections) == 16
    assert len({phrase_id for phrase_id, _ in sections}) == 16
    a_positions = {"serena": 0, "ryan": 0}
    for phrase_id, section in sections:
        clips = re.findall(
            r"<h3>Вариант ([AB])</h3><audio controls preload='none' src='/longform-audition/audio/[^']+_(serena|ryan)_r1\.wav'",
            section,
        )
        assert len(clips) == 2, phrase_id
        assert {label for label, _ in clips} == {"A", "B"}, phrase_id
        assert {speaker for _, speaker in clips} == {"serena", "ryan"}, phrase_id
        a_positions[next(speaker for label, speaker in clips if label == "A")] += 1
    assert a_positions == {"serena": 8, "ryan": 8}
