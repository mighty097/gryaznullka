# TTS model research — 2026-12-04

## Scope and reproducibility

This package records local experiments on a MacBook Pro M1 Pro (16 GB unified memory), Apple Silicon. The lab is isolated from Japanese Sensei source and learner data. Model weights are not included; only generated audio, code for the local tuning panel, metrics, and test descriptions are included.

RTF is defined consistently here as **generation wall time / final audio duration**. RTF below 1.0 means faster than real time; above 1.0 means slower. The reciprocal is shown as speed factor. Model load time is reported separately from synthesis time. First-chunk latency is not the same metric as complete-WAV RTF.

## Confirmed local engines

| Engine | Languages | Voice controls | Runtime |
|---|---|---|---|
| Style-Bert-VITS2 JVNV-F1 JP-Extra | Japanese | 7 trained styles, style weight, length, pitch, intonation, SDP/noise | PyTorch / Apple MPS |
| Qwen3-TTS 1.7B CustomVoice 6-bit | Japanese, Russian, English + Chinese, German, Italian, Portuguese, Spanish, Korean, French | 9 built-in speakers, natural-language delivery instruction, sampling controls | MLX / Apple Silicon |
| Irodori-TTS 500M v3 | Japanese | reference-audio voice conditioning, sampling steps, duration scale, text CFG, schedule | PyTorch / Apple MPS |

AivisSpeech Engine 1.3.1 and AIVMX `morioki` archives are present, but installation and inference were not verified. Irodori v4.1 MLX cache entries are incomplete and have not generated audio. Haas-ja is an ASR model, not TTS. Japanese LLMs such as Nemotron and Sarashina are not TTS engines.

## Japanese station benchmark: Qwen vs Irodori

Both models generated the same four phrases. The original package mistakenly placed Irodori copies in `audio/qwen-ja`; the original Qwen outputs were recovered from the local experiment result directory and are now stored in `audio/qwen-ja/`. The mislabeled copies are preserved under `audio/qwen-ja-mislabeled-irodori-copies/` and must not be used as Qwen samples. The Qwen JSON now points to the corrected WAVs and records their SHA256 values.

1. 次は、池袋です。
2. ドアが閉まります。ご注意ください。
3. 新宿でお乗り換えです。
4. まもなく、電車がまいります。

| Metric | Qwen3-TTS 1.7B (Ono_Anna) | Irodori-TTS 500M v3 (no reference) |
|---|---:|---:|
| Model load | 18.31 s | 16.26 s |
| Mean synthesis | 1.96 s | 4.07 s |
| Mean audio | 2.80 s | 3.56 s |
| Mean RTF | 0.723 | 1.170 |

For this test set Qwen completed faster than real time on average; Irodori v3 was slower than real time at its 40-step configuration. These are performance results, not a naturalness ranking. The two models use different sample rates (24 kHz vs 48 kHz) and different speaker conditioning.

The four corrected Qwen WAVs have 24 kHz sample rate and byte sizes matching the Qwen benchmark JSON (88,364; 192,044; 99,884; 157,484). The Irodori WAVs remain 48 kHz. The performance figures below remain sourced from the original run logs; listening comparisons should use the corrected Qwen files, not the archived duplicates.

## Qwen3-TTS Russian and English

Model: `mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit`; speaker `serena`; 3 phrases per language; temperature 0.9, max_tokens 2048, top_k 50, top_p 1.0, repetition_penalty 1.05. All outputs are 24 kHz mono PCM16.

| Language | Clips | Mean audio | Mean generation | Mean RTF | Mean speed factor |
|---|---:|---:|---:|---:|---:|
| Russian | 3 | 4.99 s | 2.71 s | 0.546 | 1.85× |
| English | 3 | 3.60 s | 1.76 s | 0.495 | 2.04× |

This confirms that the installed Qwen checkpoint synthesizes both languages faster than real time on this Mac. Pronunciation quality, accent, stress, and naturalness still require listening. No independent RU/EN ASR validation was run.

## Qwen chunked generation probe

The Qwen API was run with `stream=True`, `streaming_interval=0.5` on a Russian station phrase. It emitted 10 chunks. First chunk arrived in 0.690 s after the already-loaded worker accepted the request. The worker cold-start/model-load time was 3.503 s; cold click-to-first-chunk is therefore approximately 4.194 s in this run. Complete generation took 2.733 s for 4.48 s audio (RTF 0.610).

**Important:** the model API emits chunks, but the current web panel collects them and returns one complete WAV after generation. Browser live playback of chunks is not implemented.


## Qwen built-in speaker sweep

Nine built-in speakers were synthesized with the same Japanese phrase `次は、池袋。池袋です。`, language Japanese, identical sampling settings and seed 20261230. All nine WAV files are in `../audio/qwen-speaker-sweep/`.

| Speaker | Generation | Audio | RTF |
|---|---:|---:|---:|
| serena | 2.222 s | 3.04 s | 0.731 |
| vivian | 1.992 s | 3.60 s | 0.553 |
| ono_anna | 2.478 s | 4.80 s | 0.516 |
| sohee | 2.316 s | 4.48 s | 0.517 |
| aiden | 1.813 s | 2.80 s | 0.647 |
| ryan | 2.589 s | 4.64 s | 0.558 |
| uncle_fu | 2.876 s | 5.52 s | 0.521 |
| eric | 2.487 s | 4.88 s | 0.510 |
| dylan | 1.540 s | 3.20 s | 0.481 |

Mean RTF: 0.559. This is a timing comparison, not a voice-quality ranking. The worker was reloaded for some rows (see `model_load_seconds` in the CSV/JSON); the panel was also being accessed during this period, so treat these files primarily as a listening set rather than a clean benchmark of cold-start latency.

## Irodori sampling-step sweep

Same Japanese text, same seed, no reference audio. The sweep changes only `num_steps` and schedule:

| Steps / schedule | Generation | Audio | RTF | Speed factor |
|---|---:|---:|---:|---:|
| 40 / linear | 4.732 s | 3.48 s | 1.360 | 0.74× |
| 20 / linear | 2.050 s | 3.48 s | 0.589 | 1.70× |
| 10 / linear | 1.367 s | 3.48 s | 0.393 | 2.55× |
| 6 / linear | 1.178 s | 3.48 s | 0.339 | 2.95× |
| 6 / sway | 1.586 s | 3.48 s | 0.456 | 2.19× |


Reducing Irodori v3 from 40 to 6 linear steps moved this one phrase from slower-than-real-time to about 2.95× real-time. This is a promising speed/quality trade-off to listen to, **not** evidence that the lower-step output preserves naturalness or pronunciation. The Sway schedule at 6 steps was slower than linear in this run.

## SBV2JE style sweep

Test phrase: `次は、池袋。池袋です。`. Seven trained styles at style_weight 0.65, plus four additional Neutral weights (0.25, 0.50, 0.85, 1.20) are recorded in the JSON metadata. **Only nine WAVs are present in the published audio directory:** seven styles plus Neutral weights 0.25 and 0.50. WAVs for Neutral weights 0.85 and 1.20 are missing from the package and cannot be auditioned from this artifact set.

- RTF mean for the 9 WAVs actually present: approximately 0.424
- RTF median for the 9 WAVs actually present: 0.462
- RTF range for the 9 WAVs actually present: 0.311–0.635
- The 11-row JSON metadata includes two additional runs (Neutral weights 0.85 and 1.20) whose WAV files are absent from the published audio directory.

The user previously disliked the JVNV-F1 Neutral voice; the label `Neutral` is not a quality guarantee. No style is selected as the winner.

## Intelligibility / accuracy checks

Kotoba Whisper v2.0 Q5_0 transcribed the eight Japanese Qwen/Irodori station clips. Normalized hiragana CER was 0.0 for all eight. This only checks lexical text agreement; it does not measure pitch accent, timing, prosody, timbre, or naturalness. RU/EN CER is not available in this package because no independent multilingual ASR run was performed.

## User listening feedback

Previously supplied user feedback: Qwen3-TTS and Irodori-TTS sounded more pleasant/natural than SBV2JE Neutral; SBV2JE Neutral was described as unpleasant and later as sounding as if the female voice were dying. This is subjective feedback about the listened-to clips, not a generalized model benchmark. The user has not yet selected a preferred voice or style from the new comparison outputs.

## Universal tuning UI

The folder `../ui/` contains the universal local web panel and model-specific workers. A detailed expert handoff, limitations register, provenance notes and recommended validation plan are in [`EXPERT_HANDOFF_AUDIT_2026-12-04.md`](EXPERT_HANDOFF_AUDIT_2026-12-04.md). The panel exposes only real controls per checkpoint. It can compare SBV2JE styles and Qwen built-in speakers, accept reference WAV/FLAC for Irodori v3, play/download WAVs, and export/import JSON profiles. It does not modify Japanese Sensei source or learner data.

Run instructions: see `../../README-UNIVERSAL.txt` in the lab root. The current lab server endpoints are local-only: SBV2JE backend `127.0.0.1:8766`, universal panel `127.0.0.1:8767`.


## Publication boundary

This package is being placed on the separate branch `tts-research-2026-12-04` at the repository owner's explicit request for expert review. It is not merged into `main` and does not change the existing source-only publication note, repository licence, or upstream model licences. Generated WAVs are included as research samples; review each upstream model's terms before any further redistribution. No model checkpoints, private reference recordings, credentials, learner databases, or virtual environments are included.

## Known limitations and next work

- Human listening ratings are pending; no model is declared best.
- RU/EN pronunciation and naturalness need independent review; CER was not run for these languages.
- Qwen chunked API timing was measured, but the browser still receives a full WAV after generation.
- Irodori 6/10/20-step outputs need listening before choosing a faster default.
- AivisSpeech and Irodori v4.1 remain unverified locally.
- No model checkpoints, virtual environments, caches, uploaded reference audio, secrets, or learner databases are included.
