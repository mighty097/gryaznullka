from __future__ import annotations
import csv, json, pathlib, resource, sys, time, glob, os

LAB = pathlib.Path('/tmp/japanese-sensei-audio-lab')
SRC = LAB / 'irodori-src'
sys.path.insert(0, str(SRC))
import torch
from irodori_tts.inference_runtime import InferenceRuntime, RuntimeKey, SamplingRequest, save_wav

MODEL_ID = 'Aratako/Irodori-TTS-500M-v3'
OUT = LAB / 'results' / 'irodori-tts-500m'
OUT.mkdir(parents=True, exist_ok=True)
rows = json.loads((LAB / 'a0_tts_20.json').read_text(encoding='utf-8'))
if len(rows) != 20:
    raise SystemExit(f'Expected 20 top-level A0 rows, got {len(rows)}')

matches = glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--Aratako--Irodori-TTS-500M-v3/snapshots/*/model.safetensors'))
if not matches or not pathlib.Path(matches[0]).is_file():
    raise SystemExit('Irodori checkpoint is not yet complete in HF cache; refusing to start another download')
checkpoint = pathlib.Path(matches[0])  # preserve .safetensors suffix; resolve() hides it in HF blob name
print('ENV', json.dumps({'torch':torch.__version__, 'mps_built':torch.backends.mps.is_built(), 'mps_available':torch.backends.mps.is_available(), 'checkpoint':str(checkpoint), 'checkpoint_bytes':checkpoint.stat().st_size}, ensure_ascii=False), flush=True)

load_start = time.perf_counter()
runtime = InferenceRuntime.from_key(RuntimeKey(checkpoint=str(checkpoint), model_device='mps', codec_device='mps', model_precision='fp32', codec_precision='fp32'))
load_seconds = time.perf_counter() - load_start
print('MODEL_LOADED', json.dumps({'load_seconds':round(load_seconds,4), 'model_device':str(runtime.model_device), 'codec_device':str(runtime.codec_device)}, ensure_ascii=False), flush=True)

results=[]
for i,row in enumerate(rows,1):
    start=time.perf_counter()
    result=runtime.synthesize(SamplingRequest(text=row['tts'], no_ref=True, seed=20261204+i))
    wall=time.perf_counter()-start
    audio=result.audio
    audio_seconds=float(audio.shape[-1])/int(result.sample_rate)
    wav=OUT/f'{i:02d}_{pathlib.Path(row["source"]).stem}.wav'
    save_wav(wav,audio,result.sample_rate)
    rec={
      'index':i,'source':row['source'],'text':row['tts'],'seed':result.used_seed,
      'wall_seconds':round(wall,4),'model_total_to_decode_seconds':round(float(result.total_to_decode),4),
      'stage_timings':{name:round(float(sec),4) for name,sec in result.stage_timings},
      'audio_seconds':round(audio_seconds,4),'rtf_wall':round(wall/audio_seconds,4) if audio_seconds else None,
      'sample_rate':int(result.sample_rate),'channels':int(audio.shape[0]) if audio.ndim>1 else 1,
      'wav':str(wav),'wav_bytes':wav.stat().st_size,
    }
    results.append(rec)
    print('ROW',json.dumps(rec,ensure_ascii=False),flush=True)

summary={
 'model':MODEL_ID,'checkpoint':str(checkpoint),'checkpoint_bytes':checkpoint.stat().st_size,
 'runtime':'PyTorch MPS','torch':torch.__version__,'model_precision':'fp32','codec_precision':'fp32',
 'model_device':'mps','codec_device':'mps','speaker_conditioning':'none',
 'load_seconds':round(load_seconds,4),'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
 'rows':results,
 'avg_wall_seconds':round(sum(x['wall_seconds'] for x in results)/len(results),4),
 'avg_audio_seconds':round(sum(x['audio_seconds'] for x in results)/len(results),4),
 'avg_rtf_wall':round(sum(x['rtf_wall'] for x in results if x['rtf_wall'] is not None)/len(results),4),
}
(OUT/'results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
with (OUT/'results.csv').open('w',newline='',encoding='utf-8') as f:
    writer=csv.DictWriter(f,fieldnames=['index','source','text','seed','wall_seconds','model_total_to_decode_seconds','audio_seconds','rtf_wall','sample_rate','channels','wav','wav_bytes'])
    writer.writeheader()
    for x in results: writer.writerow({k:x.get(k) for k in writer.fieldnames})
print('SUMMARY',json.dumps({k:v for k,v in summary.items() if k!='rows'},ensure_ascii=False),flush=True)
