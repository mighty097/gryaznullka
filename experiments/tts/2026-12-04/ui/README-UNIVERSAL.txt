Japanese Sensei — Universal Voice Lab

Open the multi-engine panel:
  http://127.0.0.1:8767

Required local backends:
  1) SBV2JE backend on 8766 (existing server.py, Python 3.11 env)
  2) Universal router on 8767 (universal_server.py, Python 3.12 qwen-mlx env)

Start SBV2JE only if it is not already running:
  cd /Users/mighty093/Downloads/SBV2JE-Voice-Lab
  SBV2_PORT=8766 /tmp/japanese-sensei-audio-lab/sbv2-env/bin/python server.py

Start the universal router:
  cd /Users/mighty093/Downloads/SBV2JE-Voice-Lab
  VOICE_LAB_PORT=8767 /tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python universal_server.py

Open http://127.0.0.1:8767. Stop the universal router with Ctrl+C. The router stops its active model worker on shutdown.

Engines exposed:
- Style-Bert-VITS2 JVNV-F1 JP-Extra: Japanese only; 7 trained styles; style_weight, length, pitch_scale, intonation_scale, sdp_ratio, noise, noise_w.
- Qwen3-TTS 1.7B CustomVoice 6-bit: Japanese, Russian, English and 7 other languages; 9 built-in speakers; natural-language delivery instruction; temperature, max_tokens, top_k, top_p, repetition_penalty, seed; optional chunked API generation.
- Irodori-TTS 500M v3: Japanese; optional WAV/FLAC reference audio for speaker conditioning; num_steps, duration_scale, cfg_scale_text, timestep schedule, sway coefficient, seed. This v3 checkpoint does not support caption conditioning.

Memory management:
The router keeps only one Qwen/Irodori worker active and stops it when another engine is selected. SBV2JE remains in its existing separate backend process. The UI always receives a complete WAV. Qwen chunked mode measures first-chunk latency but the browser does not receive live chunks yet.

Profiles:
Exported JSON stores model-specific inference settings. It does not contain model weights or uploaded reference audio. A reference audio file must be uploaded again after importing an Irodori profile.

All models and model weights stay in their existing local caches. This lab is separate from the Japanese Sensei source tree and learner database.
