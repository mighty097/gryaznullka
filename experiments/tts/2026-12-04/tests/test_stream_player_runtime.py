# ruff: noqa: E501  # Embedded JavaScript harness is intentionally kept verbatim.

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parents[1] / "ui" / "qwen_stream_player.html"

NODE_HARNESS = r"""
const vm = require('node:vm');
const script = require('node:fs').readFileSync(0, 'utf8');
const scenario = process.argv[1];
const elements = new Map();
for (const id of ['text','speaker','maxTokens','temperature','interval','instruct','start','stop','status']) {
  elements.set(id, {value: ({text:'こんにちは',speaker:'serena',maxTokens:'128',temperature:'0.7',interval:'0.5',instruct:'short'}[id] || ''), disabled:false, textContent:'', handlers:{}});
}
for (const element of elements.values()) {
  element.addEventListener = (event, handler) => { element.handlers[event] = handler; };
}
elements.get('stop').disabled = true;
global.document = {getElementById: id => elements.get(id)};
let atobCalls = 0;
const decodeBase64 = global.atob.bind(global);
global.atob = value => { atobCalls++; return decodeBase64(value); };
const sources = [];
let reader;
let fetchSignal;
let fetchCalls = 0;
let requestPayload;
class FakeAudioContext {
  constructor(){this.currentTime=1;this.destination={};}
  async resume(){if(scenario==='resume-fail')throw new Error('audio context resume failed');}
  createBuffer(channels,frames,sampleRate){return {duration:frames/sampleRate,getChannelData:()=>new Float32Array(frames)};}
  createBufferSource(){
    const source={started:false,stopped:false,disconnected:false,
      connect(){}, start(){this.started=true;}, stop(){this.stopped=true;},
      disconnect(){this.disconnected=true;}, handlers:{}, addEventListener(name,fn){this.handlers[name]=fn;}};
    sources.push(source); return source;
  }
}
global.AudioContext = FakeAudioContext;
const chunk = {type:'chunk',format:'pcm_s16le',audio_b64:'AQIDBA==',frames:2,channels:1,sample_rate:24000};
const done = {type:'done',meta:{first_chunk_seconds:0.1,audio_seconds:0.01}};
const enc = value => new TextEncoder().encode(JSON.stringify(value)+'\n');
global.fetch = async (_url, options) => {
  fetchCalls++; fetchSignal=options.signal;
  requestPayload=JSON.parse(options.body);
  if(scenario==='network-error')throw new TypeError('network offline');
  if(scenario==='http-error')return {ok:false,status:503,headers:{get:()=> 'application/x-ndjson'},body:{getReader:()=>{throw new Error('HTTP error body must not be read');}}};
  if(scenario==='missing-body')return {ok:true,status:200,headers:{get:()=> 'application/x-ndjson'},body:null};
  let queue;
  if(scenario==='success' || scenario==='stop-after-done' || scenario==='restart-after-done') queue=[enc(chunk),enc(done)];
  else if(scenario==='malformed') queue=[enc({...chunk,audio_b64:'AQI='}),enc(done)];
  else if(scenario==='bad-base64') queue=[enc({...chunk,audio_b64:'%%%not-base64%%%'}),enc(done)];
  else if(scenario==='base64-size-mismatch') queue=[enc({...chunk,audio_b64:'A'.repeat(1000000)}),enc(done)];
  else if(scenario==='bad-format') queue=[enc({...chunk,format:'wav'}),enc(done)];
  else if(scenario==='queue-overflow') queue=[enc({...chunk,frames:24000*31,audio_b64:'%%%invalid-base64%%%'}),enc(done)];
  else if(scenario==='no-done') queue=[enc(chunk)];
  else if(scenario==='no-chunks') queue=[enc(done)];
  else if(scenario==='duplicate-done') queue=[enc(done),enc(done)];
  else if(scenario==='chunk-after-done') queue=[enc(done),enc(chunk)];
  else if(scenario==='unknown-event') queue=[enc({type:'mystery'}),enc(done)];
  else if(scenario==='stop') queue=[enc(chunk)];
  else if(scenario==='late-chunk-after-stop') queue=[];
  else if(scenario==='read-error') queue=[enc(chunk)];
  else queue=[enc(done)];
  let pendingResolve=null;
  reader={cancelled:false,reads:0,
    async read(){
      this.reads++;
      if(queue.length)return {value:queue.shift(),done:false};
      if(scenario==='read-error')throw new TypeError('socket reset');
      if(scenario==='stop' || scenario==='late-chunk-after-stop')return await new Promise(resolve=>{pendingResolve=resolve;});
      return {done:true};
    },
    async cancel(){this.cancelled=true;if(pendingResolve)pendingResolve(scenario==='late-chunk-after-stop'?{value:enc(chunk),done:false}:{done:true});}
  };
  return {ok:true,status:200,headers:{get:()=>scenario==='bad-content-type'?'text/plain':'application/x-ndjson; charset=utf-8'},body:{getReader:()=>reader}};
};
vm.runInThisContext(script);
const start=elements.get('start').handlers.click, stop=elements.get('stop').handlers.click;
if(!start||!stop)throw new Error('page event handlers were not registered');
(async()=>{
  if(scenario==='stop'){
    const task=start();
    for(let i=0;i<100 && (!reader || !reader.reads || !sources.length);i++)await new Promise(r=>setTimeout(r,1));
    if(!sources.length)throw new Error('PCM chunk was not scheduled before stop test');
    stop();
    await task;
    if(!reader.cancelled || !fetchSignal.aborted || !sources.every(x=>x.stopped))throw new Error('stop did not cancel reader, abort fetch and stop queued audio');
    if(elements.get('status').textContent.includes('Ошибка:'))throw new Error('user stop was incorrectly reported as a stream failure');
  } else if(scenario==='late-chunk-after-stop') {
    const task=start();
    for(let i=0;i<100 && (!reader || !reader.reads);i++)await new Promise(r=>setTimeout(r,1));
    if(!reader || !reader.reads || sources.length)throw new Error('late-chunk race was not staged');
    stop();
    await task;
    if(sources.length)throw new Error('a chunk resolving after Stop was scheduled for playback');
    if(!fetchSignal.aborted || !reader.cancelled)throw new Error('late-chunk Stop did not cancel the request');
  } else {
    await start();
  }
  if(scenario==='success'){
    if(!sources.length || !sources[0].started || sources[0].stopped)throw new Error('valid PCM was not scheduled');
    if(!elements.get('status').textContent.includes('Генерация завершена'))throw new Error('done event was not handled');
    if(requestPayload.settings.speaker!=='serena' || 'instruct' in requestPayload.settings)throw new Error('default speaker or unsupported instruct setting is incorrect');
    if(elements.get('stop').disabled)throw new Error('stop button must remain available while queued audio is playing');
    sources[0].handlers.ended();
    if(!elements.get('stop').disabled)throw new Error('stop button must disable after playback ends');
  }
  if(scenario==='stop-after-done'){
    if(elements.get('stop').disabled)throw new Error('stop button was disabled while completed stream audio remained queued');
    stop();
    if(!sources.every(x=>x.stopped) || !elements.get('stop').disabled)throw new Error('stop after stream completion did not clear scheduled audio');
  }
  if(scenario==='restart-after-done'){
    const previous=sources[0];
    await start();
    const current=sources[1];
    if(!previous.stopped || !previous.disconnected || !current || !current.started || current.stopped)throw new Error('restart did not replace the previous queued playback');
    previous.handlers.ended();
    if(elements.get('stop').disabled)throw new Error('late ended event from previous playback disabled Stop for the new stream');
    stop();
    if(!current.stopped)throw new Error('Stop did not cancel playback after a restart');
  }
  if(scenario==='resume-fail' && fetchCalls!==0)throw new Error('fetch should not run when AudioContext resume fails');
  if(scenario==='malformed' && sources.length!==0)throw new Error('malformed PCM was scheduled');
  if(scenario==='bad-base64' && sources.length!==0)throw new Error('invalid base64 PCM was scheduled');
  if(scenario==='base64-size-mismatch' && (!elements.get('status').textContent.includes('Размер base64') || atobCalls!==0))throw new Error('oversized base64 payload was decoded before its declared PCM length was checked');
  if(scenario==='bad-format' && !elements.get('status').textContent.includes('Неподдерживаемый формат'))throw new Error('unsupported PCM format was not rejected');
  if(scenario==='queue-overflow' && !elements.get('status').textContent.includes('превысила 30 секунд'))throw new Error('oversized PCM queue was not rejected before base64 decoding');
  if(scenario==='bad-content-type' && !elements.get('status').textContent.includes('неожиданный Content-Type'))throw new Error('unexpected content type was not rejected');
  if(scenario==='no-done' && !elements.get('status').textContent.includes('без события done'))throw new Error('missing done was not rejected');
  if(scenario==='duplicate-done' && !elements.get('status').textContent.includes('повторное событие done'))throw new Error('duplicate done was not rejected');
  if(scenario==='unknown-event' && !elements.get('status').textContent.includes('Неизвестный тип события'))throw new Error('unknown event was not rejected');
  if(scenario==='http-error' && !elements.get('status').textContent.includes('HTTP 503'))throw new Error('HTTP failure was not reported');
  if(scenario==='network-error' && !elements.get('status').textContent.includes('network offline'))throw new Error('fetch network failure was not reported');
  if(scenario==='missing-body' && !elements.get('status').textContent.includes('не содержит потокового тела'))throw new Error('missing response body was not reported');
  if(scenario==='read-error' && (!sources.length || !sources.every(x=>x.stopped)))throw new Error('reader failure did not stop already queued audio');
  if(scenario==='no-chunks' && !elements.get('status').textContent.includes('без PCM-чанков'))throw new Error('empty successful stream was accepted');
  if(scenario==='chunk-after-done' && !elements.get('status').textContent.includes('после события done'))throw new Error('chunk after done was accepted');
  if(!elements.get('start').disabled && (scenario==='success' || scenario==='stop-after-done' || elements.get('stop').disabled))process.stdout.write('PASS '+scenario+'\n');
  else throw new Error('controls were not restored in finally');
})().catch(error=>{console.error(error.stack||error);process.exitCode=1;});
"""


@pytest.mark.parametrize(
    "scenario",
    [
        "success",
        "stop",
        "stop-after-done",
        "late-chunk-after-stop",
        "restart-after-done",
        "resume-fail",
        "malformed",
        "bad-base64",
        "base64-size-mismatch",
        "bad-format",
        "queue-overflow",
        "bad-content-type",
        "no-done",
        "duplicate-done",
        "unknown-event",
        "http-error",
        "network-error",
        "missing-body",
        "read-error",
        "no-chunks",
        "chunk-after-done",
    ],
)
def test_stream_player_executes_protocol_and_cancellation_paths(scenario: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for browser-script runtime checks")
    page = PAGE.read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", page, flags=re.DOTALL)
    assert len(scripts) == 1
    assert "<option selected>serena</option>" in page
    assert 'id="instruct"' not in page
    result = subprocess.run(
        [node, "-e", NODE_HARNESS, scenario],
        input=scripts[0],
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"PASS {scenario}" in result.stdout
