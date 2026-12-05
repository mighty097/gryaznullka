# TTS model research — 2026-12-04

## Scope and reproducibility

This package records local experiments on a MacBook Pro M1 Pro (16 GB unified memory), Apple Silicon. The lab is isolated from Japanese Sensei source and learner data. Model weights are not included; only generated audio, code for the local tuning panel, metrics, and test descriptions are included.

RTF is defined consistently here as **generation wall time / final audio duration**. RTF below 1.0 means faster than real time; above 1.0 means slower. The reciprocal is shown as speed factor. Model load time is reported separately from synthesis time. First-chunk latency is not the same metric as complete-WAV RTF.

## Confirmed local engines

| Engine | Languages | Voice controls | Runtime |
|---|---|---|---|
| Style-Bert-VITS2 JVNV-F1 JP-Extra | Japanese | 7 trained styles, style weight, length, pitch, intonation, SDP/noise | PyTorch / Apple MPS |
| Qwen3-TTS 1.7B CustomVoice 6-bit | Japanese, Russian, English + Chinese, German, Italian, Portuguese, Spanish, Korean, French | 9 built-in speakers, natural-language delivery instruction, sampling controls | MLX / Apple Silicon |
| Qwen3-TTS 0.6B CustomVoice 4-bit | Japanese and other checkpoint-supported languages | 9 built-in speakers; no style-instruction control in this size | MLX / Apple Silicon |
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

## Qwen 1.7B chunked generation probe (historical)

The Qwen API was run with `stream=True`, `streaming_interval=0.5` on a Russian station phrase. It emitted 10 chunks. First chunk arrived in 0.690 s after the already-loaded worker accepted the request. The worker cold-start/model-load time was 3.503 s; cold click-to-first-chunk is therefore approximately 4.194 s in this run. Complete generation took 2.733 s for 4.48 s audio (RTF 0.610).

This historical 1.7B probe measured worker-side chunk emission. The separate port-8770 streaming service and browser PCM playback path were implemented and tested later; see the 0.6B section below.

## Qwen 0.6B low-latency streaming path

The current real-time candidate is `mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit`, speaker `ono_anna`, PCM16 mono 24 kHz, streaming interval 0.25 s. The model is preloaded when the port-8770 server starts (measured preload 3.47 s), so a normal first turn does not pay model-load latency.

Three warm standalone `こんにちは。` trials produced a median client-side first PCM chunk in **0.131 s** (range 0.129–0.246 s). Median generation was 0.731 s for 1.60 s audio (RTF 0.457), with about 2.21 GB model peak memory. This is a true incremental decoder stream: the worker emits decoded PCM chunks as the codec tokens are generated, and the browser schedules each chunk without waiting for the complete WAV.

The browser full-stack drill is at `http://127.0.0.1:8774/`: Qwen stream → browser playback → post-stream Kotoba text gate → microphone → Kotoba → JapaneseValidator/JMdict. `こんにちは` passed the synthetic TTS-to-ASR gate and the synthetic WAV also passed the 16 kHz microphone-validation endpoint after resampling. `あお` was still misrecognized as `ああ`, and `青です。` as `せいです`; the drill therefore uses `こんにちは` rather than pretending short A0-word reliability is solved. The ASR gate runs after playback, so it blocks acceptance but cannot prevent an invalid prompt from being heard.

The 10-scenario synthetic voice-loop run with Qwen3.5-4B + Kotoba + Qwen 0.6B completed 10/10 with exact content matches. Median end-of-audio-file-to-first-network-PCM-chunk was **2.151 s**, p95 **2.229 s**; median ASR 0.897 s, LLM first sentence 0.362 s, and TTS first network chunk 0.871 s. Compared with the prior 1.7B run (2.717 s median / 2.898 s p95), this configuration was 20.8% faster at the median and 23.1% faster at p95. The settings differed, so this is a practical configuration comparison, not a fully isolated model-only benchmark.

These are not microphone-to-audible-response timings: the 10-scenario harness starts from completed synthetic WAVs and does not play audio through a physical speaker. During the combined LLM/ASR/TTS run system free memory reached 14%, and swap rose from 5.28 GB to 7.82 GB; the 0.6B TTS checkpoint itself is small, but the combined stack still needs memory-pressure work. Full results: `reports/qwen-streaming-model-selection-2026-12-05.json` and `reports/voice-loop-stream-qwen3.5-4b-qwen06b-20261205.json`.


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

### Qwen 0.6B live-speaker shortlist (2026-12-05)

After the user identified Serena, Uncle Fu and Ryan as additional promising voices, the same four candidates were regenerated on the actual live-stream checkpoint (`mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit`). The set contains 10 short Japanese phrases × 4 voices = 40 WAVs. Sampling settings and per-phrase seed were held constant; the listening page randomizes A–D labels independently for each phrase. Open `http://127.0.0.1:8770/speaker-audition` while the local streaming server is running. The answer key is `reports/qwen06b-speaker-audition-key.json`.

Kotoba Whisper v2 Q5_0 was also run over the 40 synthetic clips as a diagnostic. Kana/kanji equivalents were explicitly accepted for 青です, 顔です and 机の上です. Exact accepted transcript counts were Ono Anna 9/10, Serena 9/10, Ryan 8/10 and Uncle Fu 5/10. Mean generated audio duration was 4.02 s, 3.12 s, 2.83 s and 6.74 s respectively; mean generation wall time was 1.65 s, 1.22 s, 1.22 s and 2.58 s. Uncle Fu's outputs were notably longer on several phrases, and Kotoba missed multiple Uncle Fu clips. Serena and Ryan are therefore strong candidates to listen to, but this synthetic ASR result is not a voice-quality score and does not establish correct native pronunciation. Full per-clip data: `reports/qwen06b-speaker-sweep-2026-12-05.json` and `.csv`.

The full-stack repeat drill at `http://127.0.0.1:8774/` now has a speaker selector for Ono Anna, Serena, Uncle Fu and Ryan. The selected speaker is passed through to the streaming worker and appears in returned metadata; the post-stream Kotoba content gate remains active. A direct API smoke test confirmed Serena and Ryan each produced seven or more incremental PCM chunks and passed the `こんにちは` content gate.

#### Human blind-listening results (40/40 clips rated)

The user supplied `qwen06b-speaker-ratings.csv`; each A–D label was joined to the per-phrase answer key before aggregation. Results are one listener's subjective ratings on ten phrases per speaker:

| Speaker | Mean / 5 | Median | Ratings 4–5 | Ratings 1–2 |
|---|---:|---:|---:|---:|
| **Serena** | **4.60** | 5.0 | 10/10 | 0/10 |
| Ryan | 4.30 | 4.5 | 9/10 | 1/10 |
| Ono Anna | 3.70 | 4.0 | 7/10 | 2/10 |
| Uncle Fu | 2.40 | 2.0 | 2/10 | 6/10 |

Serena was rated 4 or 5 on every phrase and is now the default live-streaming voice in the repeat drill. Ryan remains available as a strong alternative. The notes describe Uncle Fu's unwanted breaths/groans, roughness and incomplete phrases; the lower subjective score is consistent with the synthetic ASR/length warnings, though ASR itself is not a voice-quality measure. This selection is provisional for this user's listening preference and this short A0 sample; it is not native-speaker approval or proof of general Japanese pronunciation quality. The user-provided CSV attachment and randomized-label key should be retained together for auditability.

The user subsequently confirmed that the full-stack voice trainer worked well and that all four voices passed their practical test: «Голосовой тренажер бомба, все справились.» This is qualitative acceptance of the trainer workflow and the tested repeat loop; it is not an independent native-speaker pronunciation review. The live default is Serena (`STREAM_SPEAKER = "serena"`); the browser still respects a previously saved speaker choice.

#### Long-form Serena / Ryan streaming regression (2026-12-05)

The 16-phrase A0–A2 corpus covers multi-sentence transitions, questions, polite requests, directions and short narrative passages. Three anchor phrases were repeated with identical seeds, yielding 38 WAVs total (19 per speaker). Primary clips are available in the blind A/B page at `http://127.0.0.1:8770/longform-audition`; the mapping is kept separately in `reports/qwen06b-longform-audition-key.json`.

| Metric | Serena | Ryan |
|---|---:|---:|
| Primary / total clips | 16 / 19 | 16 / 19 |
| Kotoba accepted text matches | 17/19 | 17/19 |
| Median first network PCM chunk | 0.139 s | 0.139 s |
| Median generation wall time | 2.892 s | 2.735 s |
| Median audio duration | 6.64 s | 6.24 s |
| Median RTF | 0.433 | 0.435 |

The accepted counts include only explicit orthographic alternatives (for example `7時` vs `七時` and `朝ごはん` vs `朝ご飯`). Four rows remain non-accepted: Serena's `毎朝七時` was transcribed as `毎朝1時`, Serena's closing lost the particle `は`, Ryan's invitation question was partially misrecognized, and Ryan's `understanding` passage was partially misrecognized and unusually long at 16.96 s. No near-full-scale PCM samples were found. These are ASR/signal diagnostics, not proof of mispronunciation; listen to the blind set before making a prosody decision.

The repeated anchor WAVs were byte-identical under the same seed. This confirms repeatability for identical inputs/settings, not variation across different seeds. Median first-network-chunk latency is not browser scheduling or physical audible onset. Full per-clip timings, ASR transcripts, CER and signal checks are in `reports/qwen06b-longform-serena-ryan-2026-12-05.json` and `.csv`; generator: `tools/benchmark_qwen06b_longform.py`.

Read-only follow-up of the Ryan `understanding` WAV confirmed 407,040 PCM frames at 24 kHz (16.96 s), 814,124 bytes, SHA256 `d9a53bbc7b949a8dc854b77501bf167f11cc8a56d424b9e69b782bf0f845cd55`, peak amplitude 0.205 and approximately 0.5 s of trailing near-silence. Serena's paired WAV has 134,400 frames (5.60 s), 268,844 bytes and peak 0.255. The Ryan WAV is internally complete; its active signal extends to roughly 16.4 s, so the duration difference is not explained by missing final frames. Benchmark metadata records 71 versus 24 emitted chunks and 7.2317 versus 2.4335 s generation. Existing segmented Kotoba ASR recovers both expected clauses in the first 11.2 s, then returns only `え` for the remaining excerpt. This supports an unusually long generated output sequence rather than simple WAV truncation or ASR early termination alone. It does not establish whether the tail is a repeated syllable, vocalization or pronunciation defect; that requires listening to the original clip. The benchmark did not persist token counts or per-chunk frame boundaries; the exact total token counts were subsequently inferred from the WAV sample counts and installed codec rate, as detailed below.

The longform audition export was hardened after a focused review found that the browser could download a CSV with missing or out-of-range ratings. Progress now counts only integer scores 1–5, and export is blocked until all 32 scores are valid; the first invalid field receives focus. The Node runtime regression covers incomplete and out-of-range rejection plus valid localStorage save/restore and 32-row CSV generation. This does not replace checking Firefox's real localStorage and download behavior.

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

Test phrase: `次は、池袋。池袋です。`. Seven trained styles at style_weight 0.65 plus four Neutral weights (0.25, 0.50, 0.85, 1.20) now have **11/11 WAV files**. The previously missing Neutral 0.85 and 1.20 samples were regenerated; exact settings and fresh timings are in `reports/sbv2je-missing-weight-regeneration.json`.

- RTF mean across all 11 WAV-backed rows: 0.559
- RTF median: 0.462
- RTF range: 0.311–2.023

The regenerated Neutral 1.20 row is a slow outlier. The user previously disliked the JVNV-F1 Neutral voice; the label `Neutral` is not a quality guarantee. No style is selected as the winner.

## Intelligibility / accuracy checks

Kotoba Whisper v2.0 Q5_0 transcribed the eight Japanese Qwen/Irodori station clips. Normalized hiragana CER was 0.0 for all eight. This only checks lexical text agreement; it does not measure pitch accent, timing, prosody, timbre, or naturalness. RU/EN CER is not available in this package because no independent multilingual ASR run was performed.

## User listening feedback

The user supplied blind ratings for 20 A0 strings (79 rated clips, one unrated). Irodori-TTS 500M v3 scored 3.45/5 at 6 steps and 3.42/5 at 10 steps; 10 steps was selected as the provisional prepared-audio profile because its measured generation was faster. Qwen 1.7B Ono Anna scored 1.95/5 in that blind set and had multiple content-integrity failures. A separate 40-clip blind listening test has now rated all four Qwen 0.6B streaming voices: Serena 4.60/5, Ryan 4.30/5, Ono Anna 3.70/5, Uncle Fu 2.40/5. Serena is the selected default for live streaming; Ryan remains selectable. These are one listener's subjective preferences on short Japanese clips, not a generalized native-speaker benchmark. See `reports/selected-voice-profile.json` and the user-provided ratings CSV attachment.

## Universal tuning UI

The folder `../ui/` contains the universal local web panel and model-specific workers. A detailed expert handoff, limitations register, provenance notes and recommended validation plan are in [`EXPERT_HANDOFF_AUDIT_2026-12-04.md`](EXPERT_HANDOFF_AUDIT_2026-12-04.md). The panel exposes only real controls per checkpoint. It can compare SBV2JE styles and Qwen built-in speakers, accept reference WAV/FLAC for Irodori v3, play/download WAVs, and export/import JSON profiles. It does not modify Japanese Sensei source or learner data.

Run instructions: see `../../README-UNIVERSAL.txt` in the lab root. The current lab server endpoints are local-only: SBV2JE backend `127.0.0.1:8766`, universal panel `127.0.0.1:8767`, Qwen PCM streaming `127.0.0.1:8770`, full-stack browser drill `127.0.0.1:8774`.

## A0 curriculum strings: Qwen vs Irodori

The 20 exact `tts` strings from A0 have been synthesized by both engines. WAVs are in `../audio/a0-qwen-ja/` and `../audio/a0-irodori-ja/`; the full per-row metadata is in `reports/a0-tts-asr-comparison.json`.

| Engine | Mean generation | Mean WAV duration | Mean wall RTF |
|---|---:|---:|---:|
| Qwen3-TTS 1.7B 6-bit / Ono_Anna | 3.205 s | 5.248 s | 0.808 |
| Irodori-TTS-500M-v3 / no reference | 1.766 s | 0.952 s | 1.939 |

The output durations, sample rates (24 vs 48 kHz) and voice conditioning differ substantially. RTF alone is not a quality ranking and absolute generation time is not a matched comparison of equal-length audio.

Kotoba Whisper and Haas were also run against these synthetic clips. Exact-match counts were 4/20 Qwen vs 13/20 Irodori for Kotoba, and 4/20 vs 12/20 for Haas. The high Qwen CER on very short targets is a reason to audition the samples carefully, not proof of a particular phonetic defect. ASR CER does not measure pitch accent, mora timing or naturalness.

Parakeet-TDT-CTC 0.6B JA CoreML was then run on the same 40 synthetic WAVs. Warm median inference was 0.050 s for Qwen and 0.048 s for Irodori; CoreML model load was 59.42 s. Exact matches: 2/19 evaluable Qwen clips (10.5%) and 8/20 Irodori clips (40%). One Qwen clip (`き`) is 37.52 s and exceeds Parakeet's fixed 15 s window; it is marked unsupported, not truncated. The model is very fast once loaded, but these synthetic results do not support selecting it as the live ASR until the 30 user-recorded novice clips are tested.

## Irodori A0 6/10-step sweep

All 20 A0 strings have WAVs at 6 and 10 linear steps in `../audio/irodori-a0-steps/`. Nineteen rows per setting have recorded timing; the first smoke-run file in each setting predates metadata capture and is explicitly marked unmeasured.

| Steps | Timed rows | Mean generation | Median generation | Mean wall RTF |
|---|---:|---:|---:|---:|
| 6 | 19/20 | 0.843 s | 0.630 s | 0.887 |
| 10 | 19/20 | 0.617 s | 0.586 s | 0.682 |

The 6-step and 10-step audio was included in the user's blind listening test. Mean ratings were 3.45/5 (6 steps) and 3.42/5 (10 steps); 10 steps was chosen as the provisional compromise because its measured mean generation time was lower (0.616 s vs 0.867 s). The 0.029-point rating difference is small and not evidence of a universal quality advantage.

## LLM one-shot diagnostic and voice-loop harness

Qwen3.5-9B completed a balanced 40-case v1.5 one-shot strict-JSON diagnostic with retries disabled: 10/40 total passed, including all 5 deterministic validator cases; 5/35 LLM tasks passed. The JSON contract was satisfied in 26/35 model outputs. Failures included 9 truncated outputs, 14 Japanese strings placed in the Russian field, 2 in `explanation_ru`, and 5 in feedback detail. Mean LLM response latency was 12.997 s; median first-content latency was 2.233 s. This is a diagnostic of the existing JSON contract, not the proposed plain-text voice path; see `reports/llm-voice-model-40-comparison.json`.

The same one-shot diagnostic on Qwen3.5-4B produced 13/40 total passes, including all 5 deterministic validator cases; 8/35 LLM tasks passed. JSON was syntactically/structurally valid in 35/35, but only 8/35 passed the full gateway/content validation. Mean response latency was 6.068 s, median first-content latency 2.340 s, and throughput 36.45 tokens/s. Ollama held about 4.2 GB unified memory and reported 34% free memory. 4B is lighter and faster overall than 9B in this run, but its strict-JSON teacher pass rate remains low.

`tools/measure_voice_loop.py` was run on 10 synthetic A0 scenarios with Qwen3.5-4B, Kotoba ASR and Qwen TTS. The first buffered run had median worker-internal first-chunk estimate 7.266 s and p95 10.892 s. After warmup, a constant system prefix, early exact-content matching and a 64-token TTS cap, the worker-internal metric fell to median 2.721 s and p95 3.281 s. However, the existing buffered HTTP endpoint still had median full-response latency 4.76 s and p95 6.96 s. Thus the 3/5-second target is not yet demonstrated as audible client playback. Kotoba re-transcription of the 10 optimized Qwen WAVs yielded only 2/10 exact matches; the short-token cap also produced several 5.12-second clips, so audio quality/truncation needs listening.

A second 10-scenario run with the same optimized settings measured 2.610 s median / 2.889 s p95 to the worker-internal first chunk, and 3.781 s median / 4.984 s p95 to the end of the buffered HTTP WAV. The repeat confirms low internal chunk-generation latency, but the client still waits for the full WAV; median client-visible response remains above the 3-second goal. No memory sampler was attached to this repeat.

An NDJSON/HTTP chunked PCM route, incremental Qwen worker events, startup preload, browser WebAudio playback and stream cancellation are implemented. The live 0.6B checkpoint has been tested on port 8770; the full-stack browser drill is served on port 8774. The existing 8767 service was not restarted. The persistent Kotoba `whisper-server` is available on port 8769.

## Parakeet and real learner speech

Parakeet-TDT-CTC 0.6B JA CoreML completed the 40-clip synthetic A0 run. Model load was 59.42 s; warm median inference was 0.050 s for Qwen WAVs and 0.048 s for Irodori WAVs. Exact matches were 2/19 evaluable Qwen clips (10.5%) and 8/20 Irodori clips (40%); one Qwen clip was 37.52 s, beyond Parakeet's fixed 15-second window, and was marked unsupported rather than truncated. The model is fast but not yet accurate enough on these synthetic short targets to select for live use. A persistent local Parakeet HTTP server is implemented but has not yet been started for voice-loop timing.

A 30-clip private recording template and guide are ready (20 A0 targets plus 10 Russian/Japanese mixed prompts). The user's own recordings have not been supplied; Kotoba vs Parakeet vs Haas on real novice speech therefore remains pending. Personal recordings and the completed local manifest are excluded from Git.


## Publication boundary

This package is being maintained on the separate branch `tts-research-2026-12-04` at the repository owner's explicit request for expert review. It is not merged into `main` and does not change the existing source-only publication note, repository licence, or upstream model licences. The repository is still public; the expert recommends making it private before publishing further internal material. Generated WAVs are included as research samples; review each upstream model's terms before any further redistribution. No model checkpoints, private reference recordings, credentials, learner databases, or virtual environments are included.

## Known limitations and next work

- Irodori 500M v3 / 10 steps is the provisional prepared-A0 audio choice from the user's blind ratings; Qwen 0.6B / 4-bit with Serena is the provisional live-streaming voice selected from the user's 40-clip blind ratings. The 16-phrase Serena/Ryan multi-sentence and interrogative benchmark is complete; subjective long-form blind ratings remain pending.
- RU/EN pronunciation and naturalness need independent review; CER was not run for these languages.
- Qwen 0.6B PCM chunks now play in the browser as they arrive; physical audible onset, microphone/VAD latency and barge-in are not yet measured or implemented.
- Irodori 6/10/20-step outputs need listening before choosing a faster default.
- AivisSpeech and Irodori v4.1 remain unverified locally.
- No model checkpoints, virtual environments, caches, uploaded reference audio, secrets, or learner databases are included.

## Long-form Serena/Ryan regression update (2026-12-05)

The 16-phrase corpus contains 38 WAVs (19 per speaker, including fixed-seed repeats); the blind page presents 32 primary clips. Current accepted Kotoba matches remain 17/19 for each voice. Median first *network PCM chunk* is 138.7 ms for Serena and 138.6 ms for Ryan (about 139 ms); median generation is 2.8916 s / 2.7349 s; median RTF is 0.4331 / 0.4347. These describe throughput and ASR agreement only, not timbre, naturalness, native pronunciation or physical audible onset.

A read-only follow-up classified the four rejected ASR rows:

- Serena `毎朝七時…`: Kotoba wrote `1時` rather than `七時`; Ryan's counterpart was accepted as `7時`. Normal 7.04 s duration and no clipping evidence; likely ASR number/kanji confusion, not proven pronunciation failure.
- Ryan `日本語は少し…`: the 16.96 s WAV is about 3.0× Serena's 5.60 s counterpart. PCM is structurally valid, no near-clipping is present, and the final ~0.46 s is silent. A read-only segmented Kotoba follow-up recovered `日本語は少し分かります` from 0–5.6 s and `漢字はまた難しいです` from 5.6–11.2 s; 11.2–16.5 s was recognized only as `え`. This is evidence for an extra/prolonged generated speech tail, not missing end-of-file frames or merely an ASR early stop. The exact acoustic artifact (repeated syllable, vocalization or other tail) and pronunciation remain unclassified until a human listens.
- Ryan invitation: Kotoba rendered `空いていますか` as `いていますか`; ordinary 6.24 s duration and no clipping. Likely ASR phonetic ambiguity, still requires listening.
- Serena closing: Kotoba omitted `は` (`今日` vs `今日は`); Ryan counterpart was accepted. Likely ASR deletion, but acoustic reduction cannot be ruled out without listening.

Fixed-seed repeat examples have identical WAV hashes. This confirms deterministic reproducibility for those settings, not natural run-to-run variance. The detailed row-level classification is in `reports/qwen06b-longform-diagnostics-followup-2026-12-05.json`.

The low-level PCM page had a real stop-control defect: aborting the HTTP request did not stop already scheduled Web Audio `AudioBufferSourceNode`s. The page now tracks active sources, cancels the reader, clears queued audio on stop/error, validates PCM format/frame/channel/rate/byte consistency and NDJSON content type, bounds the browser queue to 30 seconds, and rejects unknown, duplicate, or missing terminal events. AudioContext initialization/resume failures now follow the same cleanup path. The selected Serena speaker is the default, and the unsupported `instruct` control was removed for the 0.6B checkpoint. Eleven Node-driven runtime regression cases cover normal playback scheduling, stop/cancel during streaming, stop after generation while queued audio remains, natural playback end, AudioContext failure, malformed PCM, unsupported format, queue overflow, wrong content type, missing/duplicate `done`, and unknown events. This is stronger than static source checking, but it still does not emulate Firefox's real Web Audio implementation and has not been exercised interactively in Firefox or confirmed through physical speakers; the full-stack trainer's prior user acceptance remains a workflow acceptance, not expert pronunciation validation.

The full-stack repeat page received the same safety hardening: it now cancels its reader on stop, treats user cancellation separately from an incomplete server stream, validates PCM format/dimensions, caps the scheduled queue at 30 seconds, and keeps its stop control enabled while audio remains queued after the server has completed. Its browser script passes Node syntax validation and its backend stream/verification path remains covered by the dedicated Python tests. No new microphone recording or repeat-trainer acceptance test was performed; the user's earlier acceptance remains the only human microphone-workflow confirmation.

Latest previously completed regression run (2026-12-05): **32 tests passed** across the TTS lab test suite. Targeted Ruff check and format check, Python `compileall`, Node syntax checks for the low-level player/full-stack stream/long-form audition pages, JSON parsing, and live HTTP checks for 8770/8774/8769/11434 passed. `/api/validate/hello` rejected a deliberately invalid non-WAV request with HTTP 413 without invoking ASR. The active 8770 model endpoint confirms the expected 0.6B 4-bit checkpoint; the 8774 health endpoint confirms Serena. Firefox itself remains inaccessible to automation in this session (macOS System Events timed out), so opening the pages in the existing Firefox process is not counted as an interaction test. Swap remains approximately 7.7 GB used; no corpus-wide or heavy benchmark synthesis was launched.

A single live end-to-end *backend* smoke was then run through `POST /api/prompt/hello/stream` on port 8774 using Serena. It returned HTTP 200 and seven valid PCM16 mono 24 kHz chunks; the first chunk reached the local HTTP client in 0.366 s. Qwen generation took 0.9585 s for 1.60 s audio (RTF 0.599); Kotoba ASR took 1.068 s and exactly recognized `こんにちは`, so the content gate passed. Total HTTP request time was 2.038 s. This verifies the live Qwen → chunked HTTP → WAV/ASR content-validation backend path, not Web Audio scheduling, physical sound, or microphone-to-audible latency. No real learner audio was captured.

The current machine reports roughly 7.8 GB swap in use. No new synthesis or heavy model benchmark was started during this pass. Serena remains the user-selected default, Ryan the backup. Prepared A0 remains a separate Irodori-TTS 500M v3 / 10-step profile. Gemma 4 12B remains unbenchmarked. Real 30-clip learner ASR, VAD, continuous ASR, barge-in, microphone-to-audible latency and native-speaker review remain outstanding. The old `error: not found` remains undiagnosed; `/api/health` is unsupported while `/health` is the valid health endpoint, but no causal link to the old error has been established.

## Long-form integrity and streaming edge-case follow-up (2026-12-05)

`tools/audit_qwen06b_longform.py` now provides a read-only integrity check and SHA256 manifest. It verified all 38 benchmark WAVs against their report rows (PCM16 mono, 24 kHz, byte size and duration), the 16 phrase / 32 clip mapping between the HTML page and separate answer key, the balanced 8/8 A-position distribution, all six byte-identical fixed-seed repeat pairs, and the 38-row JSON/CSV correspondence. Every one of the 32 primary audio URLs was fetched from the live 8770 server and matched its local WAV byte-for-byte with `audio/wav` and the correct content length. The resulting manifest is `reports/qwen06b-longform-integrity-2026-12-05.json`.

The long-form browser script was exercised in a Node DOM/localStorage harness: it saved 32 ratings and notes, restored them after a simulated page reload, and generated a 32-variant CSV with UTF-8 BOM and correct quoting for commas, quotes and embedded newlines. This validates the authored save/restore/export logic, not Firefox's real storage permissions or its download UI. The existing `qwen06b-longform-serena-ryan-2026-12-05.csv` is the benchmark-metrics table, not the user's rating export.

The subsequent audition-export hardening additionally rejects a damaged/incomplete 16-phrase DOM, duplicate or missing rating/note fields, non-integer/out-of-range scores and corrupted storage shapes. Only valid 1–5 scores contribute to progress; a missing/invalid score focuses the first invalid input. Individual malformed storage entries are skipped while valid neighboring notes remain restorable. The builder template and generated page contain the same logic. These checks are covered by Node runtime regressions; Firefox localStorage and download behavior remain a user-side check.

The low-level PCM player now distinguishes HTTP failure from a successful response with no body and rejects a `done` stream containing no PCM chunks. Its expanded Node runtime harness passes 18 cases: successful scheduling and natural `ended`, stop during generation, stop after generation while queued audio remains, AudioContext resume failure, malformed and invalid-base64 PCM, unsupported format, queue overflow, wrong Content-Type, missing/duplicate `done`, unknown event, chunk after `done`, HTTP 503, fetch network rejection, missing response body, and reader failure after a chunk (including cleanup of scheduled audio). The full-stack page has the same empty-stream and missing-body guards. These tests use a controlled fake WebAudio environment; they do not prove actual Firefox audio output.

Expanded validation on the modified TTS research package: **41 pytest tests passed, 0 skipped**. Ruff check and Ruff format passed on all five modified Python files; `compileall` passed; all 95 JSON files parsed; Node syntax passed for 9 inline script blocks across 10 HTML pages; and `git diff --check` passed. A repository-wide Ruff scan reports 132 findings in older, untouched scripts/UI files and zero findings in the modified Python files. Repository-wide format check also reports legacy formatting drift. Those unrelated files were not reformatted or rewritten.

The live 8770 request log shows successful responses for all 32 long-form audio paths and both audition/player pages. It also contains `/favicon.ico` and two `/api/health` 404s; the current frontends do not call `/api/health`, and `/health` is the supported health route. This does not establish which client made the `/api/health` requests or the cause of the earlier user-visible `error: not found`. No browser-console or physical-speaker evidence was available because macOS UI automation timed out. The two human checks remain: listen to the low-level player in Firefox and complete/export the 32-clip blind audition.

### Read-only route and generator-source follow-up (2026-12-05)

The live route probe confirmed that 8770 serves `/health`, `/models`, `/stream-player`, `/longform-audition` and valid long-form WAVs; path traversal is rejected. Invalid engine and empty-text streaming requests return HTTP 400 before inference. `/api/health` and `/favicon.ico` return the JSON 404 body `{"error":"not found"}`. Neither current 8770 HTML page nor the 8774 repeat frontend contains a `/api/health` fetch; the 8774 page uses `/api/prompt/hello/stream` and `/api/validate/hello`. However, the local 8770 access log contains two `GET /api/health` requests. Its format records method/path/status but not User-Agent or Referer, so the caller is unknown. The unsupported route can therefore explain the exact 404 for those requests, but the old Firefox error cannot be attributed to them without the failing request URL or browser network evidence. A logged `ConnectionResetError` occurred while the HTTP server was waiting for a subsequent request line, outside the stream handler; it is not evidence of a failed generation or a confirmed Stop-path defect.

The Ryan `understanding` row has 71 HTTP chunk events, 16.96 s of audio and 7.2317 s generation, compared with Serena's 24 chunks, 5.60 s and 2.4335 s. Both used seed 20261213 and the same 0.25 s streaming interval. Source inspection of the installed `mlx-audio` 0.6.9 implementation shows that `_generate_with_instruct` appends newly sampled codec tokens until EOS and emits each incremental decode; `speech_tokenizer.streaming_step` explicitly accepts only new codes and returns only new audio samples. The local worker forwards each yielded part once. The exact PCM frame counts are 407,040 for Ryan and 134,400 for Serena; at 24 kHz and 12.5 codec tokens per second, each codec token corresponds to 1,920 samples. This yields 212 tokens for Ryan and 70 for Serena, consistent with the 71 and 24 chunk events (three tokens per full chunk, with a final partial chunk). The benchmark's `max_tokens` was 512, so the generator terminated far below the cap; given the inspected loop's only other exit condition, the run reached codec EOS. Thus the longer output is a model-generated token-sequence-length anomaly, not an EOS cap, WAV truncation, or duplicate worker forwarding. The extra tail's audible character and any pronunciation issue remain unknown until a human listens; see `reports/qwen06b-longform-diagnostics-followup-2026-12-05.json`.

Two additional backend cancellation regressions now cover the full-stack proxy boundary without running a model: a simulated browser disconnect closes the proxy's upstream HTTP response, and `BrokenPipeError` / `ConnectionResetError` while the 8770 handler emits a PCM event stop the Qwen worker. This verifies the intended cleanup path in controlled fakes; it is not a live socket-disconnect test or evidence of physical Firefox playback. The expanded TTS research package suite now has 45 passing tests.

### PCM queue preflight and blind-export integrity follow-up (2026-12-05)

Reviewing the player implementation found that the 30-second queue cap was checked only after base64 decoding, allocating the byte buffer and creating an `AudioBuffer`. A malformed oversized event could therefore cause unnecessary memory pressure before the guard rejected it. Both the low-level and full-stack players now calculate queued duration from the validated frame count and sample rate and reject over-limit chunks before decoding or allocation. The low-level runtime regression now uses intentionally invalid base64 with a 31-second declared duration; passing proves the queue guard fires before the decoder. A source-order regression covers the full-stack page.

The blind audition page and its generator template now validate the complete 16-phrase / 32-rating / 32-note structure before export, reject duplicate or missing fields, count only integer 1–5 ratings in progress, and focus the first invalid score. Restore accepts only recognized field keys and string values, skips invalid individual ratings, and preserves valid adjacent notes when other entries are malformed. The Node harness covers these paths, malformed localStorage, CSV escaping and a missing DOM pair. A separate Ryan diagnostic regression re-derives the exact 70/212 codec-token counts from WAV frame counts without opening the blind answer key. The affected regression group completed **27 tests, 0 skipped**; Ruff, Ruff format, compileall, JSON parsing, frontend Node syntax and `git diff --check` passed. This remains a controlled harness result, not a Firefox or physical-speaker acceptance result.

### Late-stop race and public corpus integrity follow-up (2026-12-05)

A focused fake-reader scenario reproduced a browser cancellation race: after Stop calls `reader.cancel()`, a pending `read()` can still resolve with a final chunk. The previous loop would process that chunk after `stopPlayback()` had already cleared the queue, potentially scheduling fresh audio after Stop. Both the low-level and full-stack players now check `userStopped` immediately after every awaited read and return before decoding or scheduling any late payload. A regression forces `cancel()` to resolve the pending read with a chunk and verifies no source is created; a source-order regression verifies the full-stack guard precedes decoding. A second regression starts a new low-level stream while the previous stream's PCM is queued, delivers the old source's late `ended` callback, and verifies that Stop remains enabled for the new playback. These are deterministic JS harness checks, not browser/physical playback tests.

Read-only 50 ms RMS windows on Ryan's `understanding` WAV show the final window at or above 0.001 (-60 dBFS) ends at 16.50 s; the following window falls below that threshold. A low-level residual continues before the final exact-zero window. This refines the earlier approximate 16.0–16.4 s boundary but does not identify whether the tail is repeated speech, a vocalization or another artifact. A regression derives the boundary from the original PCM without listening or regenerating.

Added `tests/test_longform_corpus_integrity.py`. It checks all 38 corpus WAVs against manifest SHA256/byte counts/PCM metadata/durations, all 32 public blind-page audio paths against phrase/speaker/benchmark metadata, exact phrase text, the 8/8 A-position balance, six byte-identical repeat anchors and benchmark JSON/CSV consistency. It deliberately does not open the separate blind answer key. The manifest's blind-page SHA256 was refreshed after the earlier page export-validation change; audio hashes and the stored blind-key digest were left unchanged. This check is separate from the key-based original audit, which was not run in this pass.

Because the existing 8770 access log records only request path and status, the two historical `/api/health` requests cannot be attributed to Firefox or another client. The server logger now adds a bounded User-Agent, Referer path with query removed, and `Sec-Fetch-Dest`; a regression verifies that Referer query values are excluded. The healthy 8770 process was not restarted, so this improved diagnostic context takes effect on its next normal restart. It does not retroactively identify the historical caller or claim a root cause for the earlier Firefox message.


### Audition recovery and generator token-count follow-up (2026-12-05)

A further browser-state test found that syntactically corrupted localStorage was reported on page load but then blocked every later autosave: the input handler retried parsing the same malformed JSON and failed again. The generated page and its builder template now set a recovery flag after a parse/shape error; the next rating or note edit starts a fresh record and resumes autosave. The warning remains visible until an edit succeeds. Valid individual records continue to restore independently, invalid scores do not contribute to progress, and export still requires all 32 valid integer ratings. The new regression corrupts localStorage, enters a valid score, reloads, and verifies that the score and progress survive. This cannot recover values from syntactically invalid JSON, and Firefox storage/download behavior remains unverified.

The installed `mlx-audio` 0.6.9 generator source provides a more precise account of the long Ryan output. Each iteration samples one codec token, checks EOS before adding it to `generated_codes`, and only then decodes accumulated new codes. It consumes `trailing_text_hidden` until that conditioning sequence is exhausted; subsequent iterations use `tts_pad_embed`, and generation continues until codec EOS or the `max_tokens` loop ceiling. Therefore text-conditioning exhaustion is not itself a termination condition, and the EOS token is not decoded into the audio. This is the mechanism that permits a longer generated sequence; the reason Ryan's run delayed EOS until 212 generated tokens while Serena's stopped after 70 is not established by the available artifacts. The existing WAV and segmented ASR still show a prolonged active tail but do not reveal its audible content.

The same library's `GenerationResult` exposes `token_count` per emitted chunk. The previous worker did not persist this field, so the historical benchmark's 70/212 totals remain reconstructed from exact PCM frame counts. A dependency-free helper and new worker metadata now retain both total and per-chunk token counts for future runs. No model generation was repeated and the persistent worker process was not restarted; the new metadata will become available after its next normal start. The user-facing candidate choice remains unchanged: Serena primary, Ryan backup.

The final affected regression set after these additions completed **45 pytest tests, 0 skipped**. Ruff check and format, Python 3.12 compileall, Node syntax for the changed frontend scripts, JSON parsing and `git diff --check` passed. Live HTTP health/page checks returned 200 for the current 8770, 8774, 8769 and 11434 services. These checks do not confirm Firefox playback or physical sound.

### Streaming I/O and audition-storage fault follow-up (2026-12-05)

The 8770 streaming proxy now treats any worker-pipe or downstream socket `OSError` as a failed stream and terminates the active Qwen worker. The HTTP handler applies the same disconnect handling to socket writes and chunked-response finalization, including socket timeouts rather than only broken-pipe/reset exceptions. A controlled regression now includes `TimeoutError` alongside the existing disconnect cases. This closes an exception-class gap in cleanup; it is not a live network-timeout reproduction.

The token-count helper now has focused coverage for missing, negative, non-integer, boolean and zero values, as well as preservation of per-chunk boundaries. It returns exact counts only when every yielded part supplies a valid non-negative integer; otherwise worker metadata remains explicitly unavailable rather than mixing exact and reconstructed counts.

Blind-audition runtime coverage now includes parseable but partially invalid localStorage objects (valid neighboring ratings survive while non-string notes are ignored), and a simulated storage quota/write failure. The page reports that autosave is unavailable but still permits a complete valid CSV export from in-memory fields. These are deterministic Node harness checks, not Firefox storage/quota/download acceptance.

The expanded targeted regression group completed **48 pytest tests, 0 skipped**. Physical Firefox playback/Stop and the user's genuine 32-rating blind audition remain outstanding.

### Full-stack proxy socket-failure follow-up (2026-12-05)

Review of the separate 8774 full-stack proxy found an exception-boundary gap: its streaming handler caught only `BrokenPipeError` and `ConnectionResetError` around writes to the browser. `TimeoutError` and other `OSError` subclasses could be mistaken for an upstream synthesis failure, prompting a second write to the already-disconnected client and another possible failure during chunked-response finalization. The handler now wraps only downstream write/flush failures in a dedicated disconnect exception, marks the client disconnected, avoids further writes/finalization, and unwinds `stream_synthesize` so its upstream HTTP response context closes. Other upstream errors, including a worker-read `TimeoutError`, remain reportable to a still-connected client as NDJSON error events. Deterministic handler-level regressions cover broken pipe, reset, timeout and generic `OSError`, verify upstream response closure and prohibit retry/final writes after disconnect; a separate case verifies upstream timeout diagnostics still reach a connected client. No live socket fault was induced and the running 8774 service was not restarted, so the change takes effect after its next normal restart. The affected targeted regression set now passes **57 tests with 0 skipped**.

### Worker traceback diagnostics follow-up (2026-12-05)

The installed `mlx-audio` 0.6.9 `GenerationResult` dataclass declares `token_count: int`. In the inspected Qwen streaming generator, each yielded result's `token_count` is the number of newly generated codec tokens represented by that chunk; the final partial chunk is yielded with its remaining-token count. Summing per-yield counts therefore gives the exact number of generated codec tokens for a future run, while EOS itself is checked before append and is not counted. The historical Serena/Ryan values (70/212) remain reconstructed from PCM frame counts and are not presented as newly measured telemetry.

The worker previously returned concise exception text over JSONL without printing the traceback to its redirected stderr log. It now records the original traceback in that private log and keeps the browser-facing error concise. This preserves diagnostic context without exposing local stack paths to the browser or changing the policy that a normal model-reported generation error does not terminate the worker. A controlled exception regression verifies type, message and originating frame survive formatting. The live 8770 server (PID 158), 8774 proxy (PID 99252) and Qwen worker (PID 6646) started before the latest source modifications; their access log still has the old format, confirming the new code is not loaded. No process was restarted. The targeted regression group passes **58 tests, 0 skipped**.

### Worker diagnostics and failure-boundary follow-up (2026-12-05)

The traceback writer is now best-effort: write/flush failures are swallowed so a full or closed private log cannot interrupt the worker's JSONL error response or mask the original generation exception. Browser-facing Qwen worker errors now contain only the exception class and a generic message; arbitrary exception text and tracebacks are not forwarded, preventing local path disclosure. The worker log rotates at 2 MiB with three numbered backups on the next worker start. If directory/file creation or opening fails, stderr falls back to `/dev/null` (or `subprocess.DEVNULL` if even that handle cannot be opened); this preserves generation service but sacrifices traceback retention for that run. Existing open log descriptors are not rotated in place. The separate 8770 access/server log is stdout redirected by the external launcher and remains append-only under this change; it measured 17.8 KiB at inspection. Rotating that file safely belongs to its launcher/log owner, not the live request handler.

The previous `stop_worker()` unconditionally cleared its global process reference after terminate/kill attempts, even if both waits timed out. It now retains the process and log references when `poll()` still reports a live process, and worker replacement is refused until exit is confirmed. This prevents an untracked MLX process and duplicate model memory footprint. A controlled stubborn-process regression verifies the reference and log remain intact.

The 8770 stream path now distinguishes worker-side startup/JSONL-pipe failures (`WorkerIOError`) from downstream write failures (`DownstreamClientDisconnected`). Worker-pipe `BrokenPipeError`, `ConnectionResetError`, `TimeoutError` and generic `OSError` terminate the worker and become an NDJSON error event if the browser remains connected. The same exceptions from the downstream emitter terminate inference, but are classified as client disconnects and do not provoke another write or chunk terminator. The parent records chained worker-pipe and downstream-disconnect tracebacks to its private stderr/server log, preserving the original socket/pipe exception as `__cause__`; failed terminate/kill waits are also logged if the worker remains alive. Parent logging is best-effort and cannot mask the active error. At 8774, the existing proxy wrapper still exits the upstream response context on downstream disconnect, while upstream timeouts remain error events for connected clients. These boundaries are covered by controlled tests; no live socket fault was induced.

The affected TTS suite now completes **78 tests, 0 skipped**, with `test_longform_assets.py` deliberately excluded because it opens the blind answer key. The answer key remains unopened and no user ratings CSV exists. Ruff check/format and Python 3.12 compile checks passed for the changed Python files. The current 8770, 8774 and Qwen worker processes still predate these source changes and were not restarted; the changes will load on their next normal start. Physical Firefox playback and the 32-clip user blind audition remain outstanding.

### Streaming payload, privacy and log-failure follow-up (2026-12-05)

The 8770 and 8774 streaming handlers now avoid returning arbitrary exception text to browsers. This closes a path-disclosure edge case in unexpected protocol/startup/upstream failures: an exception containing a local filesystem path could previously be copied directly into an NDJSON `error` event. Both handlers now write the full traceback best-effort to local process stderr and return only a generic error category/type. A controlled handler regression injects a synthetic `/Users/...` path and verifies it is absent from the response. The access-log methods are also best-effort, so a failed stderr/log write cannot replace the original HTTP/stream failure with a logging exception.

The same review found that the non-streaming 8770 `/synthesize` exception boundary still returned arbitrary exception text in JSON, despite the streaming route being protected. It now writes the traceback best-effort to the local server log and returns only the exception type with a generic message. A focused handler regression injects a synthetic local path and confirms it does not reach the browser. This closes the corresponding disclosure path for non-streaming synthesis requests; it does not change validation responses or model-generation behavior.

Worker-log rotation now fails closed if a file is already at/over 2 MiB and the required rename is denied while the oversized original remains in place: the worker receives `/dev/null` rather than appending indefinitely. If `/dev/null` cannot be opened, stderr is passed as `subprocess.DEVNULL`. The log is not rotated underneath an active worker descriptor. A controlled test verifies that a denied rename leaves the original file unchanged and selects the discard sink.

Both low-level and full-stack WebAudio players now compute the exact expected base64 string length from validated PCM dimensions before `atob()`. This addresses a separate allocation path not covered by the duration queue cap: a malicious/malformed event could declare a small frame count but carry a huge base64 field, forcing a large decoded binary allocation before the old byte-count comparison. The low-level Node harness confirms a one-megabyte mismatched base64 field is rejected without calling `atob`; the full-stack player has a source-order regression for the same guard. No browser audio or physical playback is inferred from this harness.

The updated TTS regression package completes **87 pytest tests, 0 skipped**, excluding only `test_longform_assets.py`, which reads the blind answer key. Ruff check/format, Python 3.12 compileall, Node syntax for the three affected frontend scripts and `git diff --check` pass. The eight health/page endpoints for 8770, 8774, 8769 and Ollama remain HTTP 200. No model generation was triggered. The current 8770, 8774 and Qwen worker processes predate this source revision and were not restarted; these fixes are published source only until their next normal start. The user ratings CSV is absent and the two physical user checks remain outstanding.

### Downstream disconnect during an MLX no-chunk interval (2026-12-05)

Source inspection found a cancellation-detection gap not covered by the existing write-failure tests. The 8770 request handler synchronously waits on `worker.stdout.readline()` while `qwen_worker.py` is iterating the synchronous MLX `generate_custom_voice(..., stream=True)` generator. The worker writes a JSONL event only after MLX yields a part. During a no-yield interval, 8770 neither writes to the downstream socket nor checks its state, so it cannot detect a browser disconnect until a later event reaches `emit_event()`.

The 8774 proxy has the analogous behavior while iterating the `urllib` upstream response. If the browser disconnects while 8770 has not emitted a chunk, 8774 does not discover it until a later downstream write. Its upstream socket inactivity timeout is 180 seconds per blocking socket operation, not a total request deadline. On timeout, the response context closes and 8774 can unwind, but closing that upstream response does not wake the 8770 handler blocked on the worker pipe. The 8774 service uses `HTTPServer`, so its single request loop remains occupied until upstream data or timeout. At 8770, the request thread holds `worker_lock`; subsequent synthesis requests wait. There is no independent deadline on the worker stdout read, so a worker that never yields or exits can retain the lock and worker indefinitely. If it eventually yields, the failed downstream write follows the existing disconnect path and calls `stop_worker()`.

These are source-derived causal conclusions, not evidence that a real client disconnect or MLX hang occurred. No artificial socket event was represented as a historical failure and no model generation was run. The existing controlled regressions still establish cleanup after a write failure and upstream response closure after the proxy recognizes a downstream disconnect; they do not establish prompt detection during a silent generation interval. No watcher/polling thread or custom HTTP transport was introduced: a safe fix needs coordinated interruptible upstream reads and downstream socket monitoring in both layers, including partial HTTP frames, socket half-close semantics, cancellation races and process cleanup. A one-sided change would leave the other layer blocked and could create false disconnects. The 180-second inactivity timeout bounds the proxy's upstream wait; it does not bound the 8770 worker-pipe read, which remains unbounded. Confidence in this code-path analysis is high; live timing and socket behavior remain unverified.

A focused regression now also verifies that the non-streaming `/synthesize` handler still returns its generic path-free JSON error when `log_private_exception()` reports that private traceback logging failed. The safe TTS suite completed **87 tests, 0 skipped**, excluding `test_longform_assets.py`; the blind answer key and user ratings CSV were not opened.

### Coordinated streaming cancellation during silent MLX generation (2026-12-05)

The no-chunk disconnect gap described above is now addressed at both HTTP layers without polling or background watcher threads. On 8770, the Qwen worker's stdout is opened as an unbuffered binary pipe and JSONL records are assembled in a small parent-side byte buffer. This avoids `TextIOWrapper` read-ahead, which could otherwise hide already-buffered worker records from readiness checks. `select()` waits on the worker pipe and downstream TCP socket together. A browser-side EOF/reset therefore wakes the handler even while synchronous MLX generation has not yielded a chunk; the handler classifies it as `DownstreamClientDisconnected`, records the traceback best-effort, and invokes the existing bounded worker shutdown. If worker output and EOF become ready together, an already-ready record is consumed first: a final `done` event leaves the completed worker reusable, while a chunk still has to pass through the downstream write and triggers cleanup if that write fails.

Streaming worker stdout now has a **180-second inactivity timeout**, matching the existing proxy inactivity budget. It applies both while waiting for the worker's initial `ready` record (including downstream disconnect detection during cold model startup) and while waiting for each subsequent streaming event. It is not a total generation deadline and is reset whenever worker output arrives. A timeout is a worker-pipe failure: the worker is stopped, the original timeout remains chained for private diagnostics, and the browser receives a generic timeout-specific message without internal details. Non-streaming worker reads retain their existing behavior. After confirmed worker exit, `stop_worker()` closes its stdin/stdout pipes and private log; if terminate/kill cannot be confirmed, process and pipe references are retained and the next request is rejected even for the same engine until `poll()` confirms exit. The possibly mid-generation worker is not reused and no duplicate MLX process is launched.

On 8774, the proxy waits on the upstream HTTP socket and browser socket in the same `select()` call. It uses `HTTPResponse.read1()` and a byte buffer to reassemble partial NDJSON lines, so it can wake on browser EOF/reset during an upstream no-chunk interval. The upstream socket's configured 180-second inactivity timeout is passed to `select()` rather than being bypassed by an unbounded readiness wait. When the browser disconnects, the `urlopen` response context closes the upstream response; that closes the 8770-side TCP connection, which wakes the 8770 worker-pipe wait and initiates worker shutdown. Upstream socket/descriptor failures remain upstream errors; downstream failures are classified separately.

To make `read1()` safe across partial HTTP body delivery, the 8770 `/synthesize-stream` response now uses close-delimited NDJSON with `Connection: close` instead of HTTP chunk framing. The browser Fetch reader, `urllib` line iterators, the voice-loop harness and the long-form benchmark all consume NDJSON through EOF and remain compatible. The 8774 browser-facing response remains HTTP chunked; it emits the final `0\r\n\r\n` only while the client is still connected. Both stream routes disable keep-alive. The route contract treats request-side TCP EOF as cancellation; TCP cannot distinguish a client that half-closes its write side but still intends to read, so such half-close clients are explicitly unsupported. This behavior is covered by socketpair regressions.

The 8774 process still uses a single-threaded `HTTPServer`: while a browser remains connected and the upstream is legitimately silent, other 8774 routes can wait until an upstream event or the 180-second inactivity timeout. A threaded server was not introduced because its shared validator/SQLite ownership would need a separate thread-safety design. Once a client disconnects, the request unwinds and the next request can proceed. At 8770, request threads remain independent while `worker_lock` still serializes model access. The 180-second timeout bounds a silent worker request; a very slow but otherwise healthy MLX interval longer than that will be treated as stalled and its worker will be restarted on a later request.

New controlled socket tests cover downstream half-close during silent waits at both layers, proxy upstream-response closure, recovery of the next HTTP request, worker idle timeout, simultaneous worker `done`/downstream EOF ordering, multiple JSONL records buffered in one pipe read, partial NDJSON lines, fragmented close-delimited HTTP bodies, and upstream descriptor errors that must not be mislabeled as browser disconnects. These are local socket/integration tests; no real MLX generation, model benchmark, historical network incident reproduction or physical playback was run. The updated 8770/8774 source is not active in the already-running processes until a later normal restart.

#### Follow-up audit: cold-start cancellation and worker pipe lifetime (2026-12-05)

A targeted second pass found that the first cancellation change only passed the downstream socket and idle deadline after `ensure_worker()` returned. A cold Qwen startup therefore still waited synchronously for its initial `ready` JSONL record without noticing a browser disconnect or enforcing the 180-second stream timeout. The streaming route now passes the downstream socket and timeout into `ensure_worker()` as well, so cold model loading has the same bounded wait/cancellation behavior as warm generation. A timeout wrapped as `WorkerIOError` is rendered as a generic timeout message rather than being mislabeled as a generic pipe error.

The same pass found that confirmed worker shutdown cleared the global process reference but relied on object destruction to close its stdin/stdout descriptors. `stop_worker()` now closes both pipes explicitly after process exit is confirmed. If the process remains alive after terminate/kill, it still retains the process, pipe and log references and blocks reuse/replacement. Controlled regressions exercise cold-start EOF, cold-start timeout, explicit pipe closure and preserved timeout classification. No live MLX model was started.

The safe TTS test package completed **106 pytest passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. The added cases also prove that ordinary downstream readability is not EOF, proxy inactivity timeout resets on fragmented body progress, cold-start disconnect/timeout unwinds, and process pipes close only after confirmed exit. Ruff check/format, Python 3.12 compileall and `git diff --check` passed. No frontend JavaScript or JSON files changed, so Node syntax, JSON parsing and builder/UI parity checks were not rerun. No answer key or ratings CSV was opened.

#### Follow-up: EOF queued behind pipelined request bytes (2026-12-05)

A focused socket review found a separate cancellation edge at both downstream readers. When a socket became readable because the client had sent extra/pipelined bytes, the 8770 worker reader and 8774 proxy reader correctly avoided treating those bytes as EOF, but then disabled socket monitoring for the rest of the stream. If the peer had already half-closed after those bytes, the queued FIN was consequently hidden and the wait ended only on a worker/upstream event or inactivity timeout. Two new socketpair regressions reproduced this independently: both readers raised their timeout instead of `DownstreamClientDisconnected`.

Both readers now consume and discard available extra request bytes non-blockingly (the streaming routes explicitly send `Connection: close`) and continue monitoring the same socket. This preserves the existing readiness/pipelining behavior while allowing a FIN or reset queued after data to wake cancellation. The tests cover the new EOF-after-data case plus the prior data-is-not-EOF cases and proxy cleanup/next-request lifecycle. The full safe TTS suite now reports **108 passed, 0 skipped**, still excluding only `test_longform_assets.py`; Ruff check/format, Python 3.12 compileall and `git diff --check` pass. This is controlled local-socket evidence, not a physical browser disconnect or MLX interruption test. The running 8770/8774 processes started before these source edits and were not restarted, so this fix is source-only until a later normal service restart.

#### Follow-up: prefetched HTTP response body (2026-12-05)

A separate proxy timing defect was reproduced with a real `http.client.HTTPResponse` over a local socketpair. Parsing the HTTP response headers can prefetch the first NDJSON body bytes into `response.fp`'s `BufferedReader`; in that state the raw upstream TCP socket is no longer readable even though `response.read1()` already has a complete event buffered. The proxy previously selected only on the raw socket and therefore raised its inactivity `TimeoutError` instead of forwarding that event until another network packet happened to arrive. The regression proves this state: `select()` reports the raw socket unreadable while the response file buffer contains the first event, and the old reader times out.

The proxy now checks the response buffer with a non-blocking `peek()` before waiting in `select()`. It temporarily makes the upstream socket non-blocking for that peek and restores its original timeout before normal reads, preserving downstream disconnect monitoring and the 180-second inactivity deadline. Real `HTTPResponse` regressions verify immediate delivery of a prefetched NDJSON event, restoration of the socket timeout, that an empty body still reaches the inactivity deadline without blocking in `peek()`, and that downstream EOF remains observable when the body buffer is empty. The full safe TTS suite now reports **111 passed, 0 skipped**, still excluding only `test_longform_assets.py`. This is local HTTP/socket evidence; it does not prove browser playback or interrupt synchronous MLX generation. Running 8774 predates this source edit and has not been restarted, so the fix is published source only until a later normal service restart.

### Follow-up: disconnect immediately after cold worker readiness (2026-12-05)

A separate worker-dispatch race was reproduced at the boundary between cold startup and synthesis. `read_worker_line()` deliberately gives an already-readable worker record priority when worker stdout and downstream EOF are ready together; this is necessary so a completed `done` record is not discarded and a healthy completed worker is not killed due to a late client close. However, after `ensure_worker()` returned the initial `ready` record, `worker_synthesize_stream()` wrote the synthesis request to worker stdin without rechecking the downstream socket. If the browser had disconnected at that exact readiness boundary, the worker could start a fresh synchronous MLX generation before the following stdout wait detected EOF.

A controlled socketpair regression was added first and failed against the previous code: with downstream EOF already queued at the post-readiness boundary, the function did not raise `DownstreamClientDisconnected` and proceeded into the worker request path. The minimal fix checks the downstream socket after `ensure_worker()` and the worker-liveness check, immediately before constructing/writing the synthesis request. On EOF/reset, the existing disconnect handler logs best-effort, invokes bounded `stop_worker()`, and does not dispatch the request. This does not change the simultaneous `done`/EOF ordering once a synthesis is already in progress, and does not claim that synchronous `model.generate_custom_voice()` can be interrupted immediately.

The focused server streaming test file completes **20 passed**. The full safe TTS suite now completes **112 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. Ruff check/format, Python compileall and `git diff --check` pass. The 8770 process remains on its pre-change runtime; no process was restarted. This is deterministic lifecycle-race evidence, not a live MLX or Firefox disconnect test.

### Follow-up: invalidate worker after an unknown streaming protocol event (2026-12-05)

A separate worker lifecycle defect was reproduced with a controlled worker that returned a syntactically valid but unsupported JSONL event (`{"type":"progress"}`). The streaming server correctly rejected the event, but did not stop the worker. That left the process eligible for reuse even though additional records from the failed request could still be queued on stdout. A subsequent synthesis could therefore consume a stale chunk or completion record as if it belonged to the new request. This differs from a normal worker-reported `{"type":"error"}`: that event is the defined terminal response for a failed synthesis and is intentionally recoverable, so the healthy worker remains reusable.

The regression was run before the source change and failed because `stop_worker()` was not called. The minimal fix invalidates the worker only in the unexpected/malformed protocol branch, before raising the protocol error. The existing bounded shutdown semantics remain in force: if terminate/kill cannot be confirmed, the process reference and pipes are retained, `worker_stop_failed` blocks reuse, and no replacement worker is launched. The companion regression for an ordinary worker-reported generation error continues to assert that the healthy worker is not stopped.

This is a deterministic protocol-state regression, not evidence of a naturally occurring worker corruption or a live MLX failure. Full safe-suite and static validation results for this change are recorded below after the run.

The safe TTS suite completes **113 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. The focused pair of tests confirms both sides of the distinction: an unknown protocol event invalidates the worker, while a normal worker-reported generation error leaves it reusable. Ruff check/format, Python 3.12 compileall and `git diff --check` pass. No frontend or JSON files changed, so Node syntax, fetch-route parity and JSON parsing were not repeated. The 8770 process remains on its pre-change runtime; no process was restarted.

### Follow-up: do not forward PCM after simultaneous worker output and downstream EOF (2026-12-05)

A controlled local pipe/socketpair regression reproduced a narrow race at the 8770 worker-output boundary. `read_worker_line()` intentionally prioritizes an already-ready worker stdout record when stdout and downstream EOF become ready together. This preserves a terminal `done` event and avoids destroying a worker that has already completed. However, the caller previously applied that priority to `chunk` events too: when the request-side EOF arrived just after the pre-dispatch liveness check, the ready PCM chunk was passed to `emit_event()` before the next read noticed the EOF. The regression failed before the fix because the event callback received the chunk, after which the next read raised `DownstreamClientDisconnected`.

The minimal correction checks the downstream socket after decoding each `chunk` and immediately before forwarding it. A paired regression exercises the same EOF/output timing with a terminal `done` record and confirms that the completion is accepted and the worker remains reusable. This preserves the intentional `done`/EOF ordering while preventing audio forwarding after a disconnect has become observable. This is deterministic socketpair evidence, not a physical browser event or live MLX generation.

### Follow-up: reject unterminated worker JSONL records at EOF (2026-12-05)

A separate read-only worker audit found that `read_worker_line()` returned a non-empty residual buffer as a line when the worker stdout pipe reached EOF, even if the buffer contained no terminating LF. A syntactically valid JSON object without the JSONL delimiter could therefore be accepted as a terminal event. A truncated multibyte UTF-8 sequence instead raised `UnicodeDecodeError` outside the streaming worker's cleanup handlers. Two controlled pipe regressions reproduced both outcomes before the correction: a complete-looking `done` object without LF could be accepted, and a partial UTF-8 code point escaped without calling `stop_worker()`.

EOF with residual bytes is now treated as an incomplete JSONL record: the buffer is cleared and the reader returns the EOF signal without decoding or accepting the partial bytes. Existing worker-startup and synthesis EOF paths then stop the worker and reject the request. Complete LF-terminated records, including a final `done`, retain their prior behavior. The test uses a local pipe and a controlled fake worker; it is not evidence that a live worker has emitted a truncated record.

The updated safe TTS suite completes **117 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. The two new EOF/PCM race tests and the two parametrized JSONL truncation cases pass. Ruff check, Ruff format check, Python 3.12 compileall and `git diff --check` pass. No frontend or JSON source files changed; Node syntax, fetch-route parity and builder/UI parity therefore remain unchanged. No MLX generation or benchmark was run, and neither answer key nor ratings CSV was opened. The 8770, 8774 and Qwen worker processes still predate these source edits; the fixes are source-only until a normal runtime restart. Physical playback and blind audition remain unconfirmed.

### Follow-up: invalidate the worker after newline-framed invalid UTF-8 (2026-12-05)

A distinct JSONL protocol failure remained after rejecting unterminated records: a record with a valid LF delimiter but invalid UTF-8 raised `UnicodeDecodeError` directly from `read_worker_line()`. The streaming path caught downstream disconnects and worker `OSError`s, but not this decoding exception. Consequently, the process reference remained live and subsequent records already read into `worker_stdout_buffer` could be consumed by the next request. A controlled pipe regression wrote an invalid UTF-8 `chunk` followed by a valid-looking `done` in one write. Before the fix, the request escaped with raw `UnicodeDecodeError`, `stop_worker()` was not called, and the trailing record remained buffered.

The streaming worker path now treats `UnicodeError` during worker protocol decoding as a protocol failure. It best-effort logs the original exception and traceback, invokes the existing bounded `stop_worker()` path, and raises a sanitized `RuntimeError` chained from the original decoding exception. This guard surrounds both the initial `ensure_worker()` readiness read and subsequent synthesis event reads. A second controlled regression uses two fake processes and pipe-backed stdout: invalid UTF-8 during the first process's `ready` record must stop it, and the next `ensure_worker()` must launch and accept a fresh process rather than reuse the rejected one. The existing ordinary worker-reported `error` test remains unchanged and confirms that a normal synthesis error does not stop a healthy worker.

### Follow-up: cancel proxy requests while waiting for upstream response headers (2026-12-05)

The proxy's previous `urllib.request.urlopen(..., timeout=180)` call blocked before an upstream response object existed. Downstream socket monitoring began only after response headers had arrived. A backend that accepted the POST but withheld response headers could therefore hold the single-threaded 8774 handler for up to 180 seconds after the browser disconnected, preventing the next request from being served. A controlled local HTTP server reproduced this: it consumed the POST body and delayed headers; closing the downstream socket did not release the proxy wait until the test released the blocked header phase.

For browser-facing streaming requests, the proxy now sends the local POST using `http.client.HTTPConnection` and waits for the full `\r\n\r\n` header delimiter with `select()` over upstream and downstream sockets. The 180-second inactivity deadline resets on actual upstream bytes. Downstream pipelined bytes are discarded while monitoring continues for FIN; EOF raises the existing `DownstreamClientDisconnected` and closes the upstream connection. After headers arrive, the collected bytes (including any body bytes received in the same socket read) are supplied to `http.client.HTTPResponse` through a small prefixed socket reader. This preserves the standard HTTP response parser for close-delimited, content-length and chunked bodies; the existing NDJSON reader remains responsible for line framing. Requests without a downstream socket keep the `urllib` path. No production polling loop, watcher thread or threaded server was added.

Local HTTP regressions verify that a disconnect during header wait promptly unwinds the stream and closes the upstream socket, the 180-second inactivity deadline (tested with a short controlled deadline) closes a silent upstream, and both close-delimited and chunked bodies are decoded correctly when headers and body bytes arrive together. This is controlled local HTTP/socket evidence, not a naturally occurring Firefox incident. The 8774 process predates this source change and was not restarted.

The updated safe TTS suite completes **123 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. The focused server/proxy streaming test files complete **58 passed**. Ruff check, Ruff format check, Python 3.12 compileall and `git diff --check` pass after formatting only the four modified Python files. No frontend or JSON source changed; Node syntax, fetch-route parity and builder/UI parity remain unaffected. No MLX generation or benchmark was run; neither answer key nor ratings CSV was opened. The new worker and proxy changes are source-only until a normal service restart. Physical Serena playback and blind audition remain unconfirmed.

### Follow-up: validate worker JSON object shape and terminal framing (2026-12-05)

A read-only protocol audit found that the worker JSONL reader's callers assumed every syntactically valid JSON value was an object. A startup `ready` value such as `[]` reached `ready.get("type")`; a streaming event such as `[]`, `null`, a string or a number reached `event.get("type")`; and the non-streaming worker result had the same unchecked assumption. Before the fix, controlled fake-worker reproductions raised `AttributeError`, did not call `stop_worker()`, and left the process reference registered. The initial `ready` case was reproduced with a pipe-backed fake process; the streaming cases were reproduced with fake JSONL stdout. These are protocol-fault injections, not evidence of malformed output from a live MLX worker.

A separate local-pipe reproducer wrote a valid terminal `done` record followed by a PCM `chunk` in one write. Before the fix, the first synthesis returned successfully while retaining the trailing chunk in `worker_stdout_buffer`; a second synthesis then forwarded that stale chunk as part of its own response. The streaming path now rejects any already-buffered bytes after `done` and invalidates the worker, preventing that observed cross-request attribution. The code also validates that `ready`, non-streaming results and streaming events decode to JSON objects before accessing fields. The existing distinction for a normal worker-reported `error` event is unchanged.

Regression coverage includes four non-object streaming JSON values, non-object startup readiness, non-object non-streaming results, and a buffered record after terminal `done`. The focused universal-server streaming tests complete **34 passed**; the complete safe TTS suite completes **130 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. These tests use fake workers and local pipes; no MLX generation or benchmark was run. Ruff check/format, Python 3.12 compileall and `git diff --check` pass on the two changed Python files. The 8770 runtime predates the source change and was not restarted. Neither the answer key nor ratings CSV was opened; physical Serena playback and blind audition remain unconfirmed.

### Follow-up: bound upstream NDJSON record framing (2026-12-05)

The 8774 proxy's upstream NDJSON reader correctly reassembled partial reads but did not bound the size of one record. A controlled socketpair reproducer sent 1,048,640 bytes without an LF delimiter. Before the patch, all bytes were accepted into the pending buffer and the reader then waited for the 180-second inactivity deadline (the reproducer used a short socket timeout), rather than failing at a framing limit. This could cause unbounded pending-buffer growth if a faulty upstream continuously emitted a record without a delimiter.

The proxy now limits each upstream NDJSON line to 1 MiB, counting its LF delimiter when present. It checks both incomplete buffered records and complete records before yielding them. Overflow raises a local protocol error; `stream_synthesize()` exits its upstream response context, which closes the HTTP response/socket. This propagates disconnect to the 8770 server, whose existing worker reader can then observe downstream EOF and invoke the existing bounded worker-stop path. No new polling loop, watcher thread or cancellation mechanism was introduced.

Regression coverage tests oversized records both with and without LF, prompt failure before the idle timeout, and a real local HTTP exchange in which the proxy closes the upstream connection after detecting an oversized record. The focused proxy streaming test file completes **34 passed**; the complete safe TTS suite completes **133 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. Ruff check/format, Python 3.12 compileall and `git diff --check` pass on the two changed Python files. Live route smoke checks return 200 for 8770 `/health`, `/stream-player`, `/longform-audition` and 8774 `/health`, `/api/drills`. No frontend source changed; existing browser-stream/player and audition runtime regressions remain covered by the safe suite.

This proves framing rejection and response closure in controlled local tests; it does not prove a live MLX worker was interrupted or that synchronous `model.generate_custom_voice()` is immediately cancellable. The 8774 process was not restarted, so the change is not active in the existing runtime. Neither the answer key nor ratings CSV was opened; physical Serena playback and blind audition remain unconfirmed.

### Follow-up: bound worker stdout JSONL records (2026-12-05)

The worker-lifecycle audit reviewed startup readiness, the shared `worker_lock`, worker reuse, stop behavior and the `terminate()` / `kill()` / `wait()` sequence. Existing code already retains the process and log references when the process remains alive after both stop attempts, sets `worker_stop_failed`, and refuses to launch a replacement. Existing fake-process regressions verify terminate/kill timeout, kill permission failure and reference retention. The normal worker-reported `error` event also remains a recoverable synthesis failure: it does not invalidate an otherwise correctly framed worker. No new defect was established in those already-covered lifecycle branches.

A separate worker-protocol resource defect was independently reproduced. `read_worker_line()` accumulated stdout bytes into `worker_stdout_buffer` until it found LF or reached the 180-second idle timeout, with no per-record size bound. A controlled local pipe wrote 2,097,152 bytes without LF while keeping the pipe open. Before the fix, the reader raised `TimeoutError: Qwen worker stdout idle timeout` and retained all 2,097,152 bytes in the global buffer. This is a deterministic malformed/stalled-worker reproduction, not evidence that the live MLX worker emitted such a record.

The worker reader now enforces `MAX_WORKER_JSONL_LINE_BYTES = 1 MiB` for both LF-terminated and unterminated records. It raises a worker-pipe `OSError` as soon as the limit is crossed, before decoding. Streaming requests already classify worker-pipe `OSError` as `WorkerIOError` and run the bounded stop path. Startup readiness and non-streaming response reads now also invoke worker cleanup on this framing failure. If termination cannot be confirmed, the existing `stop_worker()` behavior keeps the process/log references and prevents a second MLX worker from starting. The change does not add threads, polling or cancellation infrastructure.

The new pipe-backed integration regression was run before the patch and failed as expected: it received the idle timeout instead of a framing-limit error. After the patch, parameterized tests cover both missing and present LF and assert the worker is invalidated, stdin/stdout/log handles are closed, and the shared buffer is cleared. The focused worker lifecycle cases pass **6 tests**. The complete safe TTS suite completes **135 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. No answer key or ratings CSV was opened; no MLX generation/benchmark was run. No runtime process was restarted, so this is a source change until the next normal service start.

The 1 MiB worker-record limit is comfortably above the expected base64 PCM size for a chunk at the configured maximum five-second `streaming_interval` (24 kHz mono PCM16 is about 240 kB before base64 expansion and JSON metadata). If the chunk duration, sample rate, channel count or event encoding changes, this bound must be re-evaluated. The separate 8774 proxy also has its own 1 MiB upstream-record bound; these limits protect different buffers at different process boundaries.

The 180-second values remain inactivity deadlines, not total synthesis deadlines: worker stdout progress resets the wait because each `read_worker_line()` call waits for the next record, and upstream body progress resets the socket inactivity wait. The proxy's HTTP-header phase uses an inactivity deadline reset by received upstream bytes. Detecting browser disconnect can close the proxy's upstream response and trigger the 8770 worker-stop path, but it does not guarantee immediate interruption of synchronous `model.generate_custom_voice()`; process termination still depends on the OS completing terminate/kill and being observed by `poll()`/`wait()`.

The current 8770, 8774, 8769 and Ollama listeners remain bound to loopback. The Qwen worker is absent and was not started. The 8770 and 8774 process start times predate the latest source mtimes; no runtime build fingerprint is exposed, so the exact in-memory source revision cannot be proven from health responses, PID or timestamps. The new worker and proxy bounds are therefore confirmed in repository source/tests, not confirmed active in the already-running services. The user's long-form ratings CSV is absent; the answer key remains unopened. Physical Serena playback and both user Stop scenarios remain unconfirmed.

### Follow-up: invalidate non-stream worker after invalid UTF-8 (2026-12-05)

The previous newline-framed invalid-UTF-8 change protected `worker_synthesize_stream()` through its `UnicodeError` handler. A call-site review found that `read_worker_line()` is also used directly by the non-stream `worker_synthesize()` path and during `ensure_worker()` startup. Those callers only handled `OSError`. Because `UnicodeDecodeError` is a `UnicodeError`, not an `OSError`, a malformed UTF-8 `ready` or synthesis result escaped without invoking `stop_worker()`. In the synthesis-result case the process reference remained registered and could be reused despite a protocol failure. This was an uncovered adjacent call path, not a reopening of the already-fixed streaming UTF-8 branch.

The pre-fix reproducer used a fake worker stdout whose `readline()` returned `b"\\xff\\n"`. `worker_synthesize()` raised the raw `UnicodeDecodeError`; the test expecting sanitized `RuntimeError` and worker invalidation failed, proving that cleanup was not called. A second controlled case exercised invalid UTF-8 during non-stream cold-start readiness.

`ensure_worker()` and `worker_synthesize()` now catch `UnicodeError` at their respective shared-reader boundaries, best-effort log the original exception/traceback, call the existing bounded `stop_worker()`, and raise a sanitized `RuntimeError` chained from the original decoding exception. The process is only cleared if `stop_worker()` confirms exit; if termination fails, the existing live-process reference and stop-failed guard remain intact. This is a worker protocol failure, unlike a normal worker-reported synthesis `error`, which continues to leave a healthy process reusable.

The two new regressions verify non-stream result cleanup and non-stream cold-start readiness cleanup, including preservation of the original exception as `__cause__`, descriptor closure and cleared worker state. Existing streaming invalid-UTF-8 and ordinary generation-error recovery regressions remain in place. No frontend or proxy source changed, no MLX worker was started, and no running process was restarted. The new code is published-source-only until a normal runtime start; the exact loaded runtime revision cannot be proven with current health responses because no source fingerprint is exposed. Blind ratings CSV remains absent, the answer key remains unopened, and physical Serena playback/Stop checks remain unconfirmed.

### Follow-up: classify and clean up non-stream worker pipe failures (2026-12-05)

A separate non-stream lifecycle gap remained on the server-to-worker side. `worker_synthesize()` wrote the request to `worker.stdin` and flushed it before entering the `read_worker_line()` error handlers. If the worker exited or closed its input pipe after the liveness check, `BrokenPipeError` (or another `OSError`) escaped without calling `stop_worker()`. A controlled fake-process regression reproduced this independently at both `write()` and `flush()`: before the fix, the raw pipe exception escaped and the worker/log references and descriptors remained registered. The same non-stream function also propagated stdout `OSError` as a raw OS error, which the HTTP handler could mistake for a disconnected browser.

The non-stream worker request write, flush and response read now classify pipe `OSError` as `WorkerIOError`, preserve the original exception as `__cause__`, best-effort log it, and invoke the existing bounded worker shutdown. A failure during cleanup is logged best-effort and does not replace the primary pipe exception; if shutdown cannot be confirmed, `stop_worker()` retains the process/log references under its existing no-second-worker guard. This distinguishes worker transport failures from downstream client disconnects. Normal worker-reported synthesis errors remain recoverable.

Twelve parametrized fake-process regressions cover `BrokenPipeError`, `ConnectionResetError`, `TimeoutError` and generic `OSError` at stdin write, stdin flush and stdout read. All twelve failed before the patch because raw OS exceptions escaped; after the patch all twelve pass, with exception chaining, worker state invalidation and descriptor/log closure verified. A thirteenth regression forces `stop_worker()` itself to fail during cleanup and confirms that the primary `BrokenPipeError` remains the chained cause while the live process/log references are retained. No browser, frontend, proxy, model or runtime process was changed or restarted. This is repository-source evidence only; the running 8770 process has no exposed source fingerprint. Physical Serena playback and the 32-clip blind audition remain unconfirmed.

### Follow-up: quarantine the worker when process status cannot be observed (2026-12-05)

The lifecycle review found that `stop_worker()` called `process.poll()` outside its error handling, both before termination and after the terminate/kill wait sequence. A controlled fake process raised `OSError` from either status check. Before the fix, the raw exception escaped and `worker_stop_failed` remained false even though process exit had not been confirmed. That left the worker state outside the explicit quarantine invariant and allowed a later same-engine `ensure_worker()` to consider reusing its stale readiness state if a subsequent status check recovered.

`stop_worker()` now treats an `OSError` from either status check as an indeterminate stop: it best-effort logs the original exception, sets `worker_stop_failed`, returns `False`, and retains the process, log and pipe references. `ensure_worker()` checks this quarantine flag before polling or reusing the process. Both synthesis entry points also include the flag in their startup decision, so they cannot bypass the guard before calling `ensure_worker()`. A confirmed process exit still follows the existing descriptor cleanup and allows a later fresh worker to start.

Two parameterized fake-process regressions cover failures at the initial and final `poll()` calls. Both failed against the pre-fix implementation with the raw `OSError`; after the patch they verify the `False` stop result, retained live-process/log/descriptors, best-effort traceback and rejection by the next `ensure_worker()`. Existing terminate/kill timeout and permission-failure regressions also pass. This is controlled process-state evidence, not a live Qwen failure; no MLX worker was started and no running service was restarted. Physical Serena playback and the 32-clip blind audition remain unconfirmed.

### Follow-up: recover from quarantine after confirmed worker exit (2026-12-05)

The next lifecycle transition review found that quarantine had no recovery transition. Once `worker_stop_failed` became true, `ensure_worker()` rejected every subsequent request unconditionally, even if the retained process had exited between requests. That preserved the no-duplicate-worker invariant but leaked the old process reference, stdin/stdout handles and private log for the lifetime of the server, and permanently prevented another worker from starting. A controlled fake-process regression set the existing worker to quarantined while `poll()` returned an exit code. Before the fix, the regression failed because `ensure_worker()` raised before observing the confirmed exit.

The minimal correction lets `ensure_worker()` perform one status check while quarantined. A still-live process is rejected immediately without repeating the potentially 8-second terminate and 3-second kill waits; an `OSError` from `poll()` leaves the process quarantined and is chained under a sanitized `RuntimeError`. Only when `poll()` confirms exit does the existing `stop_worker()` cleanup run. That path closes both process pipes and the private log, clears the process/engine/readiness/buffer references, resets `worker_stop_failed` and allows the replacement worker to be created. This does not treat a successful `terminate()` or `kill()` call as proof of exit.

The pre-fix regression failed on the quarantine guard. After the patch, the focused lifecycle selection completes **8 passed, 0 skipped**, including late-exit recovery, persistent unknown status, live-process retention after terminate/kill timeout, and initial/final `poll()` status failures. The shared `worker_lock` encloses both non-stream and streaming synthesis paths; the optional preload call occurs before `serve_forever()` starts accepting requests, and shutdown cleanup also takes the same lock. No new concurrency mechanism was needed. This is deterministic fake-process evidence, not a live MLX failure. No worker was started and no running service was restarted. Full safe-suite and static-check results are recorded after completion of this pass. Physical Serena playback and the user's 32-clip blind audition remain unconfirmed.

### Follow-up: cleanup failure retention and synthesis-entry polling (2026-12-05)

Lifecycle inspection after `7f2d1aa` found two independent paths that could bypass the intended resource/liveness invariants.

**Cleanup close failures.** After `poll()` confirmed exit, `stop_worker()` caught `OSError` from stdin/stdout close and ignored every exception from private log close, then cleared the process and log references and returned success. A descriptor whose close had failed could therefore become unreachable, and the next request could launch a replacement without proving cleanup had completed. Three parameterized fake-resource regressions (stdin, stdout and private log) failed before the patch: `ensure_worker()` did not raise and dropped the old references. The fix attempts all closes, records any exception through best-effort private diagnostics, and returns `False` with `worker_stop_failed=True` while retaining the process/log references if any close fails. A later request can retry cleanup. Successfully closed handles are safe to close again; the process is already confirmed exited, so retry does not repeat terminate/kill waits. A replacement is launched only after all owned close calls succeed.

**Synthesis-entry `poll()` bypass.** Both `worker_synthesize()` and `worker_synthesize_stream()` polled the current process while calculating `model_loaded_this_request`, before entering `ensure_worker()`. A status-query `OSError` escaped as a raw error without setting `worker_stop_failed`; this skipped the quarantine behavior added in `c5b7939` and bypassed the subsequent recovery logic. Two controlled fake-process regressions, one per synthesis entry point, failed before the patch. The shared `worker_poll()` now logs best-effort, sets quarantine and raises a sanitized `RuntimeError` chained from the original `OSError`. The synthesis paths no longer poll before `ensure_worker()`; they determine whether the worker was started from the pre-call process/engine/quarantine state and the resulting process identity. Remaining non-shutdown status checks in the synthesis/readiness paths use the same helper. `stop_worker()` retains its separate `False`-returning poll handling so shutdown and cleanup can preserve the original process reference without converting uncertainty into an exception.

Focused lifecycle tests pass: **13 passed**. Full safe TTS suite: **159 passed, 0 skipped**. Ruff check and format, Python 3.12 compileall, parsing of 94 JSON files (blind answer key excluded) and `git diff --check` pass. The runtime services were not restarted and no Qwen worker was started; these are source-level and deterministic fake-process results, not evidence that the already-running process has loaded this code. Physical Serena playback and the user's 32-clip blind audition remain unconfirmed.
