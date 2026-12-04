#!/usr/bin/env python3
"""Local SBV2 JP-Extra voice tuning UI. Isolated from Japanese Sensei source."""
from __future__ import annotations
import io, json, os, sys, time, threading
from datetime import datetime
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LAB = Path('/tmp/japanese-sensei-audio-lab')
SRC = LAB / 'sbv2-mac'
VOICE = LAB / 'sbv2-model-assets' / 'jvnv-F1-jp'
BERT = LAB / 'sbv2-model-assets' / 'bert-deberta-v2-large-japanese-char-wwm'
OUT = Path(__file__).parent / 'output'
WEB = Path(__file__).parent / 'index.html'
PORT = int(os.environ.get('SBV2_PORT', '8765'))
STYLES = ['Neutral', 'Happy', 'Angry', 'Disgust', 'Fear', 'Sad', 'Surprise']
DEFAULTS = {
    'style': 'Neutral', 'style_weight': 0.65,
    'sdp_ratio': 0.15, 'noise': 0.35, 'noise_w': 0.55,
    'length': 0.92, 'pitch_scale': 1.0, 'intonation_scale': 0.85,
    'line_split': False, 'split_interval': 0.25,
}

sys.path.insert(0, str(SRC))
import numpy as np
import soundfile as sf
import torch
from style_bert_vits2.tts_model import TTSModel
from style_bert_vits2.constants import Languages
from style_bert_vits2.nlp import bert_models

print('[SBV2JE] Initializing MPS runtime...', flush=True)
if not torch.backends.mps.is_available():
    raise SystemExit('MPS is unavailable; refusing silent CPU fallback')
torch.set_num_threads(4)
bert_t0 = time.perf_counter()
bert_models.load_model(Languages.JP, str(BERT)).to(device='mps', dtype=torch.float32)
bert_models.load_tokenizer(Languages.JP, str(BERT))
print(f'[SBV2JE] BERT ready in {time.perf_counter()-bert_t0:.2f}s', flush=True)
tts = TTSModel(
    model_path=VOICE / 'jvnv-F1-jp_e160_s14000.safetensors',
    config_path=VOICE / 'config.json',
    style_vec_path=VOICE / 'style_vectors.npy',
    device='mps',
)
t0 = time.perf_counter(); tts.load()
print(f'[SBV2JE] TTS ready in {time.perf_counter()-t0:.2f}s', flush=True)
print('[SBV2JE] styles:', json.dumps(tts.style2id, ensure_ascii=False), flush=True)
lock = threading.Lock()


def synth(text: str, cfg: dict):
    if not text.strip(): raise ValueError('Введите текст')
    if len(text) > 500: raise ValueError('Для интерактивного теста ограничение — 500 символов')
    style = cfg.get('style', DEFAULTS['style'])
    if style not in STYLES: raise ValueError('Unknown style')
    vals = {}
    ranges = {
        'style_weight': (0, 2), 'sdp_ratio': (0, 1), 'noise': (0, 1.5),
        'noise_w': (0, 1.5), 'length': (0.55, 1.6),
        'pitch_scale': (0.8, 1.2), 'intonation_scale': (0.5, 1.5),
        'split_interval': (0, 2),
    }
    for key, (lo, hi) in ranges.items():
        v = float(cfg.get(key, DEFAULTS[key]))
        if not lo <= v <= hi: raise ValueError(f'{key} outside {lo}..{hi}')
        vals[key] = v
    t0 = time.perf_counter()
    with lock:
        sr, audio = tts.infer(
            text=text, language=Languages.JP, speaker_id=0,
            style=style, style_weight=vals['style_weight'],
            sdp_ratio=vals['sdp_ratio'], noise=vals['noise'], noise_w=vals['noise_w'],
            length=vals['length'], pitch_scale=vals['pitch_scale'],
            intonation_scale=vals['intonation_scale'], line_split=bool(cfg.get('line_split', False)),
            split_interval=vals['split_interval'],
        )
    wall = time.perf_counter() - t0
    audio = np.asarray(audio).reshape(-1)
    buf = io.BytesIO(); sf.write(buf, audio, int(sr), format='WAV', subtype='PCM_16')
    duration = len(audio) / int(sr)
    wav_bytes = buf.getvalue()
    filename = datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '_' + style.lower() + '.wav'
    (OUT / filename).write_bytes(wav_bytes)
    meta = {'style': style, 'sample_rate': int(sr), 'audio_seconds': round(duration, 3),
            'generation_seconds': round(wall, 3), 'rtf': round(wall / duration, 3) if duration else None,
            'bytes': len(wav_bytes), 'device': 'Apple MPS', 'saved_as': filename}
    return wav_bytes, meta

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): print('[HTTP]', fmt % args, flush=True)
    def _json(self, status, data):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(raw))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        if self.path in ('/', '/index.html'):
            raw = WEB.read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(raw))); self.end_headers(); self.wfile.write(raw)
        elif self.path == '/health':
            self._json(200, {'ready': True, 'model':'Style-Bert-VITS2 JP-Extra / jvnv-F1-jp', 'device':'MPS', 'styles':STYLES, 'defaults':DEFAULTS, 'language':'JP only'})
        else: self._json(404, {'error':'not found'})
    def do_POST(self):
        if self.path != '/synthesize': return self._json(404, {'error':'not found'})
        try:
            n = int(self.headers.get('Content-Length','0'))
            if n > 100_000: return self._json(413, {'error':'request too large'})
            req = json.loads(self.rfile.read(n))
            wav, meta = synth(str(req.get('text','')), req.get('settings',{}))
            self.send_response(200); self.send_header('Content-Type','audio/wav'); self.send_header('Content-Length',str(len(wav)))
            self.send_header('X-SBV2-Meta', json.dumps(meta)); self.send_header('X-SBV2-Filename', meta['saved_as']); self.send_header('Access-Control-Expose-Headers','X-SBV2-Meta, X-SBV2-Filename'); self.end_headers(); self.wfile.write(wav)
        except Exception as e:
            self._json(400, {'error':f'{type(e).__name__}: {e}'})

print(f'[SBV2JE] UI: http://127.0.0.1:{PORT}', flush=True)
ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()
