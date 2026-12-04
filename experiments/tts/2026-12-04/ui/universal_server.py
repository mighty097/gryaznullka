#!/usr/bin/env python3
"""Local multi-engine TTS lab API; model-specific workers are loaded on demand."""
from __future__ import annotations
import base64, json, os, pathlib, subprocess, threading, time, urllib.error, urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = pathlib.Path(__file__).resolve().parent
OUT = BASE / 'output'
REFS = BASE / 'references'
LOGS = BASE / 'logs'
WEB = BASE / 'universal.html'
SBV2_URL = 'http://127.0.0.1:8766'
WORKERS = {
    'qwen': ('/tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python', BASE / 'workers' / 'qwen_worker.py'),
    'irodori': ('/tmp/japanese-sensei-audio-lab/irodori-env/bin/python', BASE / 'workers' / 'irodori_worker.py'),
}
MODELS = {
 'sbv2': {'id':'sbv2','name':'Style-Bert-VITS2 · JVNV-F1 JP-Extra','languages':['Japanese'],'default_language':'Japanese','device':'Apple MPS','controls':'sbv2','supports_reference_audio':False,'supports_compare':True,'model':'jvnv-F1-jp'},
 'qwen': {'id':'qwen','name':'Qwen3-TTS 1.7B CustomVoice · 6-bit','languages':['Japanese','Russian','English','Chinese','German','Italian','Portuguese','Spanish','Korean','French'],'default_language':'Japanese','device':'Apple MLX','controls':'qwen','speakers':['serena','vivian','ono_anna','sohee','aiden','ryan','uncle_fu','eric','dylan'],'supports_reference_audio':False,'supports_compare':True,'model':'mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit'},
 'irodori': {'id':'irodori','name':'Irodori-TTS 500M v3','languages':['Japanese'],'default_language':'Japanese','device':'Apple MPS','controls':'irodori','supports_reference_audio':True,'supports_caption':False,'supports_compare':False,'model':'Aratako/Irodori-TTS-500M-v3','note':'Поддерживает голосовой образец (reference audio). Caption/style prompt в этом checkpoint не поддерживается.'}
}
worker_lock = threading.RLock()
worker = None
worker_engine = None
worker_log = None
worker_ready = None


def stop_worker():
    global worker, worker_engine, worker_log, worker_ready
    if worker is not None:
        try:
            worker.terminate(); worker.wait(timeout=8)
        except Exception:
            try: worker.kill(); worker.wait(timeout=3)
            except Exception: pass
    worker = None; worker_engine = None; worker_ready = None
    if worker_log is not None:
        try: worker_log.close()
        except Exception: pass
    worker_log = None


def ensure_worker(engine):
    global worker, worker_engine, worker_log, worker_ready
    if worker is not None and worker.poll() is None and worker_engine == engine:
        return worker_ready
    stop_worker()
    py, script = WORKERS[engine]
    if not pathlib.Path(py).is_file() or not script.is_file():
        raise RuntimeError(f'Окружение или worker для {engine} не найден')
    worker_log = (LOGS / f'{engine}-worker.log').open('a', encoding='utf-8')
    worker = subprocess.Popen([py, str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=worker_log, text=True, bufsize=1)
    worker_engine = engine
    line = worker.stdout.readline()
    if not line:
        code = worker.poll()
        stop_worker()
        raise RuntimeError(f'{engine} worker завершился при загрузке модели (exit={code}); см. logs/{engine}-worker.log')
    try: ready = json.loads(line)
    except Exception as exc:
        stop_worker(); raise RuntimeError(f'{engine} worker вернул некорректный ready: {line[:300]}') from exc
    if ready.get('type') != 'ready':
        stop_worker(); raise RuntimeError(f'{engine} worker не готов: {ready}')
    worker_ready = ready
    return ready


def worker_synthesize(engine, payload):
    with worker_lock:
        started = worker is None or worker_engine != engine or (worker is not None and worker.poll() is not None)
        ready = ensure_worker(engine)
        if worker is None or worker.poll() is not None: raise RuntimeError(f'{engine} worker недоступен')
        worker.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n'); worker.stdin.flush()
        line = worker.stdout.readline()
        if not line:
            code = worker.poll(); stop_worker()
            raise RuntimeError(f'{engine} worker завершился во время синтеза (exit={code}); см. logs/{engine}-worker.log')
        try:
            result = json.loads(line)
        except json.JSONDecodeError as exc:
            stop_worker()
            raise RuntimeError(f'{engine} worker wrote non-protocol output; see logs/{engine}-worker.log') from exc
        if not result.get('ok'): raise RuntimeError(result.get('error','Ошибка worker'))
        result['meta']['model_loaded_this_request'] = bool(started)
        result['meta']['model_load_seconds'] = ready.get('load_seconds', 0.0) if started else 0.0
        wav_path = pathlib.Path(result['wav_path']).resolve()
        if not wav_path.is_relative_to(BASE.resolve()): raise RuntimeError('Worker returned path outside lab')
        return wav_path.read_bytes(), result['meta']


def sbv2_synthesize(payload):
    body = json.dumps({'text':payload['text'],'settings':payload.get('settings',{})}, ensure_ascii=False).encode()
    req = urllib.request.Request(SBV2_URL + '/synthesize', data=body, headers={'Content-Type':'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=180) as response:
            wav = response.read(); meta = json.loads(response.headers.get('X-SBV2-Meta','{}'))
            meta.update({'engine':'Style-Bert-VITS2','model':'jvnv-F1-jp','language':'Japanese'})
            return wav, meta
    except urllib.error.URLError as exc:
        raise RuntimeError(f'SBV2JE backend на {SBV2_URL} недоступен: {exc}') from exc


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): print('[HTTP]', fmt % args, flush=True)
    def send_json(self, status, data):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(raw))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        if self.path in ('/','/index.html'):
            raw=WEB.read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(raw))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(raw)
        elif self.path == '/models': self.send_json(200, {'models':MODELS})
        elif self.path == '/health':
            try:
                with urllib.request.urlopen(SBV2_URL+'/health',timeout=2) as r: sbv2=json.loads(r.read())
            except Exception: sbv2={'ready':False}
            self.send_json(200, {'ready':True,'server':'Universal Voice Lab','active_worker':worker_engine,'sbv2_ready':bool(sbv2.get('ready')),'models':list(MODELS)})
        else: self.send_json(404, {'error':'not found'})
    def do_POST(self):
        try:
            size=int(self.headers.get('Content-Length','0'))
            if size <= 0 or size > 15_000_000: return self.send_json(413, {'error':'request size outside allowed limit'})
            body=json.loads(self.rfile.read(size))
            if self.path == '/reference':
                raw=base64.b64decode(body.get('data',''),validate=True)
                if len(raw)>10_000_000: return self.send_json(413, {'error':'reference audio exceeds 10 MB'})
                name=str(body.get('name','reference.wav'))
                suffix=pathlib.Path(name).suffix.lower()
                if suffix not in ('.wav','.flac'): return self.send_json(400, {'error':'Используй WAV или FLAC'})
                ref_id=datetime.now().strftime('%Y%m%d_%H%M%S_%f')+suffix
                (REFS/ref_id).write_bytes(raw)
                return self.send_json(200, {'reference_id':ref_id,'bytes':len(raw),'name':pathlib.Path(name).name})
            if self.path != '/synthesize': return self.send_json(404, {'error':'not found'})
            engine=str(body.get('engine',''))
            if engine not in MODELS: return self.send_json(400, {'error':'Unknown engine'})
            text=str(body.get('text','')).strip()
            if not text: return self.send_json(400, {'error':'Введите текст'})
            if len(text)>5000: return self.send_json(400, {'error':'Текст длиннее 5000 символов'})
            if engine == 'sbv2':
                with worker_lock: stop_worker()
                wav,meta=sbv2_synthesize(body)
            else:
                wav,meta=worker_synthesize(engine,body)
            rawmeta=base64.b64encode(json.dumps(meta,ensure_ascii=False).encode()).decode()
            self.send_response(200); self.send_header('Content-Type','audio/wav'); self.send_header('Content-Length',str(len(wav))); self.send_header('X-Voice-Meta',rawmeta); self.send_header('Cache-Control','no-store'); self.send_header('Access-Control-Expose-Headers','X-Voice-Meta'); self.end_headers(); self.wfile.write(wav)
        except (BrokenPipeError, ConnectionResetError):
            print('[HTTP] client disconnected before response completed', flush=True)
        except Exception as exc:
            try: self.send_json(400, {'error':f'{type(exc).__name__}: {exc}'})
            except (BrokenPipeError, ConnectionResetError): pass

if __name__ == '__main__':
    port=int(os.environ.get('VOICE_LAB_PORT','8767'))
    print(f'[Universal Voice Lab] http://127.0.0.1:{port}',flush=True)
    try: ThreadingHTTPServer(('127.0.0.1',port),Handler).serve_forever()
    finally:
        with worker_lock: stop_worker()
