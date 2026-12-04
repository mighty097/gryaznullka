from __future__ import annotations
import csv, json, pathlib, resource, time, importlib.metadata
import mlx, mlx.core as mx
import numpy as np
import soundfile as sf
from mlx_audio.tts.utils import load_model

LAB=pathlib.Path('/tmp/japanese-sensei-audio-lab')
OUT=LAB/'results'/'qwen3-tts-1.7b-6bit-ru-en'
OUT.mkdir(parents=True,exist_ok=True)
MODEL='mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit'
SPEAKER='serena'
CASES=[
 ('ru','01_greeting','Здравствуйте. Добро пожаловать на урок японского языка.'),
 ('ru','02_station','Следующая станция — Икэбукуро. Икэбукуро.'),
 ('ru','03_instruction','Пожалуйста, внимательно послушайте фразу и повторите её вслух.'),
 ('en','04_greeting','Hello. Welcome to your Japanese lesson.'),
 ('en','05_station','The next station is Ikebukuro. Ikebukuro.'),
 ('en','06_instruction','Please listen carefully to the phrase and repeat it aloud.'),
]
LANG={'ru':'Russian','en':'English'}
t0=time.perf_counter(); model=load_model(MODEL); load=time.perf_counter()-t0
langs=model.get_supported_languages(); speakers=model.get_supported_speakers()
if not all(x in [v.lower() for v in langs] for x in ['russian','english']):
 raise RuntimeError(f'RU/EN missing from supported languages: {langs}')
if SPEAKER not in [v.lower() for v in speakers]: raise RuntimeError(f'Speaker {SPEAKER} missing: {speakers}')
print('MODEL_READY',json.dumps({'model':MODEL,'speaker':SPEAKER,'languages':langs,'load_seconds':round(load,4),'mlx':importlib.metadata.version('mlx'),'mlx_audio':importlib.metadata.version('mlx-audio')},ensure_ascii=False),flush=True)
rows=[]
for i,(code,name,text) in enumerate(CASES,1):
 mx.random.seed(20261204+i)
 start=time.perf_counter()
 generated=list(model.generate_custom_voice(text=text,speaker=SPEAKER,language=LANG[code]))
 wall=time.perf_counter()-start
 if not generated: raise RuntimeError(f'No generated audio for {name}')
 item=generated[-1]; audio=np.asarray(item.audio); sr=int(item.sample_rate)
 if audio.size==0 or sr<=0: raise RuntimeError(f'Invalid audio for {name}: shape={audio.shape}, sr={sr}')
 duration=len(audio)/sr
 wav=OUT/f'{name}.wav'; sf.write(wav,audio,sr,subtype='PCM_16')
 rec={'id':name,'language':LANG[code],'text':text,'speaker':SPEAKER,'seed':20261204+i,'wall_seconds':round(wall,4),'model_processing_seconds':round(float(item.processing_time_seconds),4),'audio_seconds':round(duration,4),'rtf_wall':round(wall/duration,4),'rtf_model':round(float(item.real_time_factor),4),'sample_rate':sr,'channels':1 if audio.ndim==1 else int(audio.shape[1]),'peak_memory_gb':round(float(item.peak_memory_usage),3),'wav':str(wav),'wav_bytes':wav.stat().st_size}
 rows.append(rec); print('ROW',json.dumps(rec,ensure_ascii=False),flush=True)
summary={'model':MODEL,'runtime':'mlx-audio','mlx':importlib.metadata.version('mlx'),'mlx_audio':importlib.metadata.version('mlx-audio'),'speaker':SPEAKER,'load_seconds':round(load,4),'languages':['Russian','English'],'peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,'peak_mlx_memory_gb':round(float(mx.get_peak_memory()/1e9),3),'rows':rows}
for lang in ['Russian','English']:
 group=[x for x in rows if x['language']==lang]
 summary[lang.lower()]={'count':len(group),'avg_wall_seconds':round(sum(x['wall_seconds'] for x in group)/len(group),4),'avg_audio_seconds':round(sum(x['audio_seconds'] for x in group)/len(group),4),'avg_rtf_wall':round(sum(x['rtf_wall'] for x in group)/len(group),4),'avg_rtf_model':round(sum(x['rtf_model'] for x in group)/len(group),4)}
(OUT/'results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
with (OUT/'results.csv').open('w',newline='',encoding='utf-8') as f:
 fields=['id','language','text','speaker','seed','wall_seconds','model_processing_seconds','audio_seconds','rtf_wall','rtf_model','sample_rate','channels','peak_memory_gb','wav','wav_bytes']
 w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
print('SUMMARY',json.dumps({k:v for k,v in summary.items() if k!='rows'},ensure_ascii=False),flush=True)
