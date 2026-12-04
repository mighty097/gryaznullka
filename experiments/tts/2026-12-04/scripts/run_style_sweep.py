import json,urllib.request,pathlib,time
root=pathlib.Path(__file__).parent; out=root/'output'; out.mkdir(exist_ok=True)
text='次は、池袋。池袋です。'
base={'style_weight':0.65,'sdp_ratio':0.15,'noise':0.35,'noise_w':0.55,'length':0.92,'pitch_scale':1.0,'intonation_scale':0.85,'line_split':False}
items=[]
for style in ['Neutral','Happy','Angry','Disgust','Fear','Sad','Surprise']:
 items.append((style,style,base.copy()))
for w in [0.25,0.5,0.85,1.2]:
 cfg=base.copy(); cfg['style_weight']=w; items.append((f'Neutral-weight-{w:.2f}','Neutral',cfg))
rows=[]
for i,(label,style,cfg) in enumerate(items,1):
 cfg['style']=style
 payload=json.dumps({'text':text,'settings':cfg}).encode()
 req=urllib.request.Request('http://127.0.0.1:8766/synthesize',data=payload,headers={'Content-Type':'application/json'})
 t=time.perf_counter()
 with urllib.request.urlopen(req,timeout=120) as res:
  wav=res.read(); meta=json.loads(res.headers['X-SBV2-Meta'])
 name=f'{i:02d}_{label.replace(".","_")}.wav'; (out/name).write_bytes(wav)
 rows.append({'label':label,'settings':cfg,'file':name,**meta})
 print(json.dumps(rows[-1],ensure_ascii=False),flush=True)
(root/'style_sweep.json').write_text(json.dumps({'text':text,'results':rows},ensure_ascii=False,indent=2)+'\n')
