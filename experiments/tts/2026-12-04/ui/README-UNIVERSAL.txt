Japanese Sensei — Universal Voice Lab

Open the multi-engine panel:
  http://127.0.0.1:8767

Required local backends:
  1) SBV2JE backend on 8766 (existing server.py, Python 3.11 env)
  2) Universal router on 8767 (universal_server.py, Python 3.12 qwen-mlx env)

Start SBV2JE only if it is not already running:
  cd <LOCAL_HOME>/Downloads/SBV2JE-Voice-Lab
  SBV2_PORT=8766 /tmp/japanese-sensei-audio-lab/sbv2-env/bin/python server.py

Start the universal router:
  cd <LOCAL_HOME>/Downloads/SBV2JE-Voice-Lab
  VOICE_LAB_PORT=8767 /tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python universal_server.py

Open http://127.0.0.1:8767. Stop the universal router with Ctrl+C. The router stops its active model worker on shutdown.

Engines exposed:
- Style-Bert-VITS2 JVNV-F1 JP-Extra: Japanese only; 7 trained styles; style_weight, length, pitch_scale, intonation_scale, sdp_ratio, noise, noise_w.
- Qwen3-TTS CustomVoice: default 1.7B 6-bit; can be switched to 0.6B 4-bit with `SENSEI_QWEN_TTS_MODEL_ID`. Japanese, Russian, English and other supported languages; 9 built-in speakers. Style instructions are supported by 1.7B but not by 0.6B.
- With the 0.6B streaming server on port 8770, `/speaker-audition` serves the blinded four-speaker comparison (Ono Anna, Serena, Uncle Fu, Ryan). The full-stack drill on port 8774 lets the user switch among those four speakers; Kotoba content verification remains enabled.
- Irodori-TTS 500M v3: Japanese; optional WAV/FLAC reference audio for speaker conditioning; num_steps, duration_scale, cfg_scale_text, timestep schedule, sway coefficient, seed. This v3 checkpoint does not support caption conditioning.

Memory management:
The router keeps only one Qwen/Irodori worker active and stops it when another engine is selected. SBV2JE remains in its existing separate backend process. `/synthesize` returns a complete WAV; `/synthesize-stream` sends incremental PCM16 chunks using the MLX streaming decoder as close-delimited NDJSON (`Connection: close`). The response ends at TCP EOF; clients should not half-close their request side while still expecting the response. `/stream-player` plays those chunks in the browser as they arrive.

Profiles:
Exported JSON stores model-specific inference settings. It does not contain model weights or uploaded reference audio. A reference audio file must be uploaded again after importing an Irodori profile.

All models and model weights stay in their existing local caches. This lab is separate from the Japanese Sensei source tree and learner database.

Real-time candidate (separate server on port 8770):

```bash
cd <LOCAL_HOME>/Projects/gryaznullka
SENSEI_QWEN_TTS_MODEL_ID='mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit' \
VOICE_LAB_PRELOAD_ENGINE=qwen VOICE_LAB_PORT=8770 \
  /tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python \
  experiments/tts/2026-12-04/ui/universal_server.py
```

The preload keeps cold model loading out of the first user turn. Current full-stack repeat drill: `http://127.0.0.1:8774/`. The 0.6B checkpoint is selected provisionally for latency, not for final voice quality; see `reports/qwen-streaming-model-selection-2026-12-05.json`.

Low-level PCM player update (2026-12-05): `/stream-player` defaults to Serena and does not expose `instruct` for the 0.6B model (that checkpoint has no style-instruction control). It tracks scheduled AudioBufferSourceNodes and stops them when the request is cancelled or fails; it cancels the stream reader, validates NDJSON content type and PCM format/dimensions, rejects unknown/duplicate/missing terminal events, and caps queued audio at 30 seconds. Ten Node-driven runtime tests cover the protocol and cleanup paths. Interactive Firefox playback and physical audible onset still require a human browser/speaker check.

The full-stack repeat page on port 8774 now also cancels the stream reader on stop, treats manual cancellation separately from stream failure, validates PCM and terminal events, bounds the playback queue to 30 seconds, and keeps Stop available while scheduled audio is still playing after synthesis has ended. Its backend path remains covered by the dedicated Python tests; this is not a new microphone or Firefox acceptance result.

Streaming disconnect handling (2026-12-05): the 8770 server waits on the raw worker stdout pipe and downstream TCP socket together, without a polling loop or watcher thread. Streaming worker stdout has a 180-second per-record idle timeout. The 8774 proxy similarly waits on its upstream socket and browser socket, preserves its 180-second upstream inactivity timeout, and reassembles partial NDJSON lines. The 8770 upstream response is close-delimited rather than HTTP-chunked so partial body reads do not block inside the HTTP chunk parser; 8774 still sends a chunked response to the browser and writes its terminal chunk only while the browser remains connected. Both stream routes use `Connection: close`. TCP request-side EOF is treated as cancellation; a client that deliberately half-closes its write side while continuing to read is not supported by this stream contract.
