from __future__ import annotations
import csv, importlib.metadata, json, pathlib, resource, time
import mlx.core as mx
import mlx
import numpy as np
import soundfile as sf
from mlx_audio.tts.utils import load_model

LAB = pathlib.Path('/tmp/japanese-sensei-audio-lab')
OUT = LAB / 'results' / 'qwen3-tts-1.7b-6bit-seeded'
OUT.mkdir(parents=True, exist_ok=True)
MODEL_ID = 'mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit'
SPEAKER = 'Ono_Anna'
rows = json.loads((LAB / 'a0_tts_20.json').read_text(encoding='utf-8'))
if len(rows) != 20:
    raise SystemExit(f'Expected 20 top-level A0 rows, got {len(rows)}')

load_start = time.perf_counter()
model = load_model(MODEL_ID)
load_seconds = time.perf_counter() - load_start
speakers = model.get_supported_speakers()
languages = model.get_supported_languages()
print('MODEL_LOADED', json.dumps({'model':MODEL_ID,'load_seconds':round(load_seconds,4),'speakers':speakers,'languages':languages,'mlx':getattr(mlx,'__version__','unknown'),'mlx_audio':importlib.metadata.version('mlx-audio')}, ensure_ascii=False), flush=True)
if SPEAKER.lower() not in [s.lower() for s in speakers]:
    raise SystemExit(f'Required Japanese speaker {SPEAKER} unavailable; speakers={speakers}')
if 'japanese' not in [s.lower() for s in languages]:
    raise SystemExit(f'Japanese language unavailable; languages={languages}')

results=[]
for i,row in enumerate(rows,1):
    mx.random.seed(20261204 + i)
    start=time.perf_counter()
    generated=list(model.generate_custom_voice(text=row['tts'],speaker=SPEAKER,language='Japanese'))
    wall=time.perf_counter()-start
    if not generated:
        raise RuntimeError(f'No audio generated for row {i}: {row}')
    item=generated[-1]
    audio=np.asarray(item.audio)
    sr=int(item.sample_rate)
    duration=len(audio)/sr if sr else 0
    out=OUT/f'{i:02d}_{pathlib.Path(row["source"]).stem}.wav'
    sf.write(out,audio,sr)
    rec={
      'index':i,'source':row['source'],'text':row['tts'],'speaker':SPEAKER,'language':'Japanese',
      'first_synthesis':i==1,'seed':20261204+i,'wall_seconds':round(wall,4),'model_processing_seconds':round(float(item.processing_time_seconds),4),
      'audio_seconds':round(duration,4),'rtf_wall':round(wall/duration,4) if duration else None,
      'rtf_model':round(float(item.real_time_factor),4),'sample_rate':sr,'channels':1 if audio.ndim==1 else int(audio.shape[1]),
      'mlx_peak_memory_gb':round(float(item.peak_memory_usage),3),
      'wav':str(out),'wav_bytes':out.stat().st_size
    }
    results.append(rec)
    print('ROW',json.dumps(rec,ensure_ascii=False),flush=True)

summary={
 'model':MODEL_ID,'runtime':'mlx-audio','mlx':getattr(mlx,'__version__','unknown'),
 'mlx_audio':importlib.metadata.version('mlx-audio'),'speaker':SPEAKER,'language':'Japanese',
 'load_seconds':round(load_seconds,4),'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
 'mlx_peak_memory_gb':round(float(mx.get_peak_memory()/1e9),3),'rows':results,
 'avg_wall_seconds':round(sum(x['wall_seconds'] for x in results)/len(results),4),
 'avg_audio_seconds':round(sum(x['audio_seconds'] for x in results)/len(results),4),
 'avg_rtf_wall':round(sum(x['rtf_wall'] for x in results if x['rtf_wall'] is not None)/len(results),4),
 'avg_rtf_model':round(sum(x['rtf_model'] for x in results)/len(results),4),
}
(OUT/'results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
with (OUT/'results.csv').open('w',newline='',encoding='utf-8') as f:
    fields=['index','source','text','speaker','language','first_synthesis','seed','wall_seconds','model_processing_seconds','audio_seconds','rtf_wall','rtf_model','sample_rate','channels','mlx_peak_memory_gb','wav','wav_bytes']
    writer=csv.DictWriter(f,fieldnames=fields); writer.writeheader()
    for x in results: writer.writerow({k:x.get(k) for k in fields})
print('SUMMARY',json.dumps({k:v for k,v in summary.items() if k!='rows'},ensure_ascii=False),flush=True)
