#!/usr/bin/env python3
"""Re-run the Irodori-TTS-500M-v3 step sweep through the Universal Voice Lab API."""
import base64,csv,json,pathlib,time,urllib.request
OUT=pathlib.Path('irodori-step-sweep');OUT.mkdir(parents=True,exist_ok=True)
text='次は、池袋。池袋です。'
cases=[('40_linear',40,'linear'),('20_linear',20,'linear'),('10_linear',10,'linear'),('6_linear',6,'linear'),('6_sway',6,'sway')]
rows=[]
for name,steps,schedule in cases:
 p={'engine':'irodori','text':text,'settings':{'num_steps':steps,'duration_scale':1.0,'cfg_scale_text':3.0,'t_schedule_mode':schedule,'sway_coeff':-1.0,'seed':20261220},'reference_id':None}
 req=urllib.request.Request('http://127.0.0.1:8767/synthesize',data=json.dumps(p,ensure_ascii=False).encode(),headers={'Content-Type':'application/json'})
 t=time.perf_counter()
 with urllib.request.urlopen(req,timeout=180) as r: wav=r.read();meta=json.loads(base64.b64decode(r.headers['X-Voice-Meta']))
 path=OUT/(name+'.wav');path.write_bytes(wav)
 rows.append({'variant':name,'num_steps':steps,'schedule':schedule,'generation_seconds':meta['generation_seconds'],'audio_seconds':meta['audio_seconds'],'rtf':meta['rtf'],'speed_factor':meta['speed_factor'],'wav':str(path)})
 print(json.dumps(rows[-1],ensure_ascii=False))
(OUT/'results.json').write_text(json.dumps({'model':'Aratako/Irodori-TTS-500M-v3','text':text,'seed':20261220,'variants':rows},ensure_ascii=False,indent=2)+'\n')
