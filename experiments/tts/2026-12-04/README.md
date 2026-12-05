# TTS / Voice Loop Research — 2026-12-04

This is a research-only package on branch `tts-research-2026-12-04`. It is not integrated into Japanese Sensei and is not merged into `main`.

Start with [`reports/EXPERT_HANDOFF_AUDIT_2026-12-04.md`](reports/EXPERT_HANDOFF_AUDIT_2026-12-04.md) for the full technical handoff, methodology, evidence, limitations and remaining blockers. [`reports/TTS_RESEARCH_REPORT_2026-12-04.md`](reports/TTS_RESEARCH_REPORT_2026-12-04.md) is the shorter engine comparison.

## Audio package

`reports/audio-manifest.json` currently indexes **157 WAV files** with byte size, SHA256 and WAV-header metadata:

- A0 baseline: 20 Qwen WAVs in `audio/a0-qwen-ja/` and 20 Irodori WAVs in `audio/a0-irodori-ja/`, generated from the exact 20 A0 `tts` strings.
- Irodori A0 step sweep: 20 WAVs at 6 steps and 20 at 10 steps in `audio/irodori-a0-steps/`. All 40 files exist; timing was retained for 19/20 per setting. The two smoke-run WAVs with missing timing are explicitly marked in the JSON report.
- Voice-loop runs: 31 Qwen WAVs across four timestamped runs in `audio/voice-loop-qwen/`; these are diagnostic outputs, not approved pronunciation references.
- Other research samples: 46 WAVs across station phrases, Qwen RU/EN, speaker sweep, streaming probe, Irodori reference/sampling and SBV2JE style sweep. The four files in `audio/qwen-ja-mislabeled-irodori-copies/` are archived Irodori copies, not Qwen results. SBV2JE now has 11/11 style/weight WAVs; the missing Neutral 0.85 and 1.20 samples were regenerated and documented separately.

No user-recorded voice clips are included. `audio/user-recorded/` and `scenarios/novice-asr-30.local.json` are ignored by Git; keep personal recordings out of this public repository.

## Listening and reports

- Open `ui/a0-blind-listen.html` in a browser to compare four randomized, unlabeled variants for each of the 20 A0 strings: Qwen, Irodori 40 steps, Irodori 10 steps and Irodori 6 steps. Rate each clip and export ratings as CSV.
- Open `ui/voice-loop-listen.html` to audition the 31 Qwen3.5-4B voice-loop diagnostic WAVs grouped by run, with latency and available Kotoba CER beside each clip.
- The A–D answer key is separate: `reports/a0-blind-listening-key.json`. The listening page itself does not display engine names.
- `reports/a0-tts-asr-comparison.json` contains the A0 synthesis and existing Kotoba/Haas synthetic-audio ASR comparison.
- `reports/parakeet-a0-evaluation-full2.json` contains the full Parakeet CoreML comparison on the same 40 synthetic WAVs; one Qwen clip exceeds the model's 15-second window and is explicitly marked unsupported.
- `reports/irodori-a0-step-sweep.json` / `.csv` contain the 6/10-step timing data.
- `reports/sbv2je-missing-weight-regeneration.json` contains the two regenerated SBV2JE rows.
- `reports/llm-voice-model-40-comparison.json` compares the balanced 40-case one-shot strict-JSON diagnostics for Qwen3.5-9B and 4B. Raw case-level results are in `../../../eval/results/`.
- `reports/voice-loop-results-qwen3.5-4b-20261204-run2.json` and `reports/voice-loop-results-qwen3.5-4b-20261204-optimized.json` contain the two measured 10-scenario runs; `reports/voice-loop-qwen3.5-4b-10-scenarios.json` is an additional repeat. The `voice-loop-qwen-asr-check*.json` files are Kotoba lexical checks of the generated short-utterance WAVs.

## Voice-loop harness

`tools/measure_voice_loop.py` measures a 10-scenario A0 pipeline: persistent ASR → streaming Ollama plain text → exact-content sentence gate → Qwen TTS streaming worker. It records ASR, first token, first sentence, retry, validator, TTS model load, worker-internal first chunk, full HTTP response, RSS and system swap. The harness stores generated WAVs under `audio/voice-loop-qwen/<run-id>/`.

### LLM/code protocol prototype (research-only)

`teacher_protocol.py` is an isolated prototype of the expert's “skeleton + slots”
approach. Japanese lesson segments, `next_action` and `new_units` are supplied by
code; the model request contains only Russian context and a closed action list.
The model may return exactly `action` and `explanation_ru`. The code rejects
unknown actions, extra fields, Japanese script in Russian text and malformed
responses, allows at most one retry, then uses a code-owned Russian fallback.
The prototype has focused unit tests and is not connected to `LessonRunner`, the
production `ModelGateway`, TTS playback or learner persistence.

This is only the prepared-content half of P1. The separate free-Japanese mode
(one or two sentences, per-sentence content validation before TTS, one retry,
then a template fallback), metadata second call, 300+ `turns_v2` evaluation,
model comparison and latency gates remain unimplemented/unverified. No model
benchmark has been run for this prototype.

For warm ASR measurements, start Kotoba's persistent server on port 8769:

```bash
/tmp/japanese-sensei-audio-lab/whisper.cpp/build/bin/whisper-server \
  --host 127.0.0.1 --port 8769 \
  --model /tmp/japanese-sensei-audio-lab/kotoba-whisper-v2.0-q5_0.bin \
  --language ja --threads 4 --max-context 0
```

Then run the harness after Ollama and the universal Voice Lab API on port 8767 are available:

```bash
/tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python tools/measure_voice_loop.py \
  --ollama-model qwen3.5:4b \
  --asr-url http://127.0.0.1:8769 \
  --limit 10
```

Important: the current universal TTS HTTP endpoint still buffers the complete WAV before returning it. The worker's `first_chunk_seconds` is an internal generation timestamp, not proof that audio was already audible in the browser or speaker. The report keeps internal first-chunk and full HTTP-response latency separate.

For the research streaming path, run the updated server from this package on a separate port (do not restart the existing 8767 service). The current low-latency candidate is Qwen3-TTS 0.6B CustomVoice 4-bit; the 1.7B checkpoint remains available by changing `SENSEI_QWEN_TTS_MODEL_ID`:

```bash
SENSEI_QWEN_TTS_MODEL_ID='mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit' \
VOICE_LAB_PRELOAD_ENGINE=qwen VOICE_LAB_PORT=8770 \
  /tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python \
  experiments/tts/2026-12-04/ui/universal_server.py
```

`VOICE_LAB_PRELOAD_ENGINE=qwen` loads the model before the server starts accepting requests, so the first user turn does not pay the cold model-load cost. Open `http://127.0.0.1:8770/stream-player` for the low-level PCM player or `http://127.0.0.1:8774/` for the full-stack repeat drill (Qwen stream → browser playback → Kotoba content check → microphone → Kotoba → JapaneseValidator/JMdict).

Live results on the M1 Pro are in `reports/qwen-streaming-model-selection-2026-12-05.json` and `reports/voice-loop-stream-qwen3.5-4b-qwen06b-20261205.json`. Three warm standalone `こんにちは` trials with the 0.6B model produced a median first PCM chunk in 0.131 s; generation median was 0.731 s for 1.60 s audio (RTF 0.457). In a 10-scenario synthetic ASR→Qwen3.5-4B→Qwen-TTS loop, median end-of-audio-file-to-first-network-chunk was 2.151 s and p95 was 2.229 s; all 10 closed-content checks passed. The previous 1.7B run measured 2.717 s median / 2.898 s p95 under different TTS settings. These are not microphone-to-audible-response measurements: the harness excludes capture/VAD and does not play audio through a physical speaker. System free memory fell to 14% during the combined LLM/ASR/TTS run, so memory pressure still needs attention.

Four live voices on the actual 0.6B checkpoint were generated as a 40-clip blinded audition set: Ono Anna, Serena, Uncle Fu and Ryan. The user rated all 40 clips: Serena 4.6/5, Ryan 4.3/5, Ono Anna 3.7/5 and Uncle Fu 2.4/5. Serena is the selected default; Ryan remains the backup. The full-stack repeat drill on port 8774 exposes all four voices and defaults to Serena unless a prior browser selection is saved. Per-clip diagnostics are in `reports/qwen06b-speaker-sweep-2026-12-05.json`; see the main report for limitations.

The 0.6B checkpoint does not support style instructions. It failed synthetic ASR content checks for isolated `あお` and `青です。`; the current browser drill therefore uses `こんにちは`, which passed. The ASR gate runs after streaming playback, so it blocks acceptance of a bad prompt but cannot prevent the learner hearing it. Keep Irodori as the provisional choice for prepared A0 audio; Qwen 0.6B / Serena is the user-selected live-dialogue candidate. The long-form benchmark has now run; subjective long-form prosody review remains pending.

For the longer-form Serena/Ryan regression corpus, run `tools/benchmark_qwen06b_longform.py` with the Qwen streaming server on 8770 and Kotoba on 8769. It creates up to 40 synthetic WAVs and writes JSON/CSV metrics under `reports/qwen06b-longform-serena-ryan-2026-12-05.*`; it does not record learner audio.

The current 16-phrase / 38-clip corpus has a blind A/B listening page at `http://127.0.0.1:8770/longform-audition` (32 primary clips, Serena vs Ryan). Ratings are stored in browser localStorage and can be exported to CSV. The answer key is separate at `reports/qwen06b-longform-audition-key.json`; do not open it before rating if preserving the blind test matters. Per-clip diagnostics are in `reports/qwen06b-longform-serena-ryan-2026-12-05.json` / `.csv`.

For the faster Parakeet CoreML ASR candidate, start its persistent server in another terminal:

```bash
/tmp/japanese-sensei-audio-lab/irodori-env/bin/python tools/parakeet_asr_server.py \
  --host 127.0.0.1 --port 8771 --compute-units all
```

Then pass `--asr-url http://127.0.0.1:8771 --asr-label "Parakeet 0.6B CoreML (CPU+ANE)"`. Its model load is about 59.4 s; warm inference on synthetic A0 clips was about 48–50 ms, but exact-match accuracy was 40% on Irodori and 10.5% on Qwen. It is not selected for live use pending the 30 user-recorded clips.

## ASR on real learner speech

`scenarios/novice-asr-30-template.json` and `scenarios/novice-asr-recording-guide.md` prepare 30 separate recordings: 20 exact A0 lines and 10 short Russian/Japanese code-switch prompts. The browser recorder creates the ignored local manifest `scenarios/novice-asr-30.local.json` automatically. For manual recording, copy the template there and put WAVs in the ignored `audio/user-recorded/` folder.

A local browser recorder is also included. Start it with:

```bash
/tmp/japanese-sensei-audio-lab/irodori-env/bin/python tools/record_novice_audio.py \
  --host 127.0.0.1 --port 8772
```

Open `http://127.0.0.1:8772/`. It requests microphone access only after a record button is pressed, resamples locally to mono 16 kHz PCM16, stops at 15 seconds, and posts only to the loopback server. The server validates each WAV and writes it under the ignored `audio/user-recorded/` directory; the local manifest and ASR result reports are ignored too. No audio or transcript is sent to a cloud service.

`tools/evaluate_novice_asr_30.py` runs one engine per process (`kotoba`, `parakeet` or `haas`) and compares the Japanese portion after the same hiragana normalization. The recordings do not exist yet, so the real-novice ASR comparison is pending.

After all 30 clips are recorded, run each engine separately (outputs default to ignored `*.local.json` files):

```bash
# Kotoba Whisper: start whisper-server on 8769 first
/tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python tools/evaluate_novice_asr_30.py \
  --engine kotoba --kotoba-url http://127.0.0.1:8769

# Parakeet CoreML
/tmp/japanese-sensei-audio-lab/irodori-env/bin/python tools/evaluate_novice_asr_30.py \
  --engine parakeet --compute-units all

# Haas-ja MLX
/tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python tools/evaluate_novice_asr_30.py \
  --engine haas --model-dir /tmp/japanese-sensei-audio-lab/haas-mlx-model
```

## Reproducibility and boundaries

- `tools/parakeet_coreml_asr.py`, `tools/parakeet_asr_server.py` and `scripts/evaluate_parakeet_a0.py` implement CoreML Parakeet inference, a persistent local HTTP service and the synthetic A0 evaluation. Full results are in `reports/parakeet-a0-evaluation-full2.json`; model weights stay outside Git under `/tmp/japanese-sensei-audio-lab/`.
- `tools/run_model_benchmark.py` now supports `--max-retries 0` for one-shot diagnostics; this is separate from the proposed plain-text voice path.
- No model checkpoints, virtual environments, credentials, learner databases, backups or personal recordings are included.
- Irodori-TTS 500M v3 / 10 steps is the provisional choice for prepared A0 audio based on the user's blind ratings. Qwen3-TTS 0.6B / Serena is the provisional live-dialogue voice selected by the user's blind ratings; the long-form benchmark is complete but the new blind human audition remains outstanding. Real microphone/VAD latency and the 30 user-recorded novice ASR clips remain outstanding.
- The repository is currently public. The expert recommends changing visibility to private; that setting could not be changed with the available GitHub access. Do not publish personal recordings or further private project material until visibility is resolved.

## Long-form diagnostics and streaming player update (2026-12-05)

- The 16-phrase Serena/Ryan set has 38 WAVs total (19 each); the blind page uses the 32 primary clips. `reports/qwen06b-longform-diagnostics-followup-2026-12-05.json` separates the four rejected Kotoba ASR rows from possible audio defects. Ryan's `understanding` WAV is 16.96 s versus Serena's 5.60 s. A read-only three-segment Kotoba follow-up independently recovered the first clause in 0–5.6 s, the second clause in 5.6–11.2 s, and only `え` in 11.2–16.5 s. This supports an extra/prolonged generated speech tail rather than missing WAV frames or an ASR-only early stop; the exact audible artifact and pronunciation still require human listening.
- `tools/audit_qwen06b_longform.py` is a read-only corpus audit. It cross-checks all 38 WAV headers, byte sizes and durations against JSON/CSV; checks all 32 page audio URLs against the separate randomized key; verifies balanced A/B assignments and six byte-identical fixed-seed repeat pairs; and emits SHA256 records in `reports/qwen06b-longform-integrity-2026-12-05.json`. The 32 primary audio URLs were also fetched from the live server and matched the local files byte-for-byte. The existing benchmark CSV is not the user's blind-rating export.
- The blind page's browser script was runtime-tested for localStorage save, reload/restore and CSV download: 32 A/B rows, UTF-8 BOM, escaped quotes, commas and embedded newlines. The user's rating file is still not present; the page will download it as `qwen06b-longform-ratings.csv` after they click Export.
- The audition export now refuses to download a CSV until all 32 ratings are valid integers from 1 to 5; progress counts only valid ratings, and an incomplete/invalid export focuses the first field needing correction. The Node browser-script harness covers empty export, out-of-range values, then the valid 32-row CSV path. This prevents a syntactically valid but incomplete ratings file from being mistaken for a finished blind assessment.
- The standalone PCM player defaults to Serena, omits the unsupported `instruct` control, stops already queued Web Audio sources, cancels the stream reader, validates PCM dimensions/content type and rejects unknown, duplicate, missing, post-`done` and empty-success streams. The queue is capped at 30 seconds. Eighteen Node runtime cases now cover normal playback, stop during/after generation, natural playback end, AudioContext failure, malformed/base64 PCM, format/content type, queue overflow, missing/duplicate/post-terminal events, HTTP failure, fetch failure, missing response body and reader failure with queued audio cleanup. The full-stack page also rejects an empty PCM stream and a missing response body.
- Expanded regression snapshot: **41 tests passed, 0 skipped**. Targeted Ruff check passed on all five modified Python files; Ruff format check passed on those files. `compileall`, JSON parsing (95 files), Node syntax (9 inline scripts across 10 HTML pages) and `git diff --check` passed. A repository-wide Ruff scan still reports 132 findings in older, untouched scripts/UI files; there are zero findings in the modified Python files. Repository-wide format check likewise reports pre-existing formatting drift in legacy scripts, which was deliberately left untouched. Firefox interaction and physical speaker output still require a human check; no JavaScript harness is claimed as proof of audible playback.
- A fresh single live backend smoke through `/api/prompt/hello/stream` returned 7 PCM chunks; first network chunk 0.366 s, Qwen generation 0.9585 s, audio 1.60 s, RTF 0.599, Kotoba 1.068 s, exact `こんにちは` content gate passed. This is not a browser/speaker latency measurement.
- Long-form metrics remain 17/19 accepted Kotoba matches for both speakers, with about 139 ms median first network PCM chunk. This is not a naturalness or pronunciation score.
- Machine swap was about 7.8 GB in use during this pass; expensive synthesis reruns were avoided.
- Public-repository hygiene: absolute local home-directory prefixes in tracked text/JSON/CSV were replaced with `<LOCAL_HOME>`; no credentials or private learner audio were found by the current targeted scans.

## Long-form corpus audit and streaming edge-case follow-up (2026-12-05)

Run the read-only integrity audit with the local TTS lab Python:

```bash
/tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python tools/audit_qwen06b_longform.py
```

The audit confirms 16 phrases, 32 primary blind clips, 38 benchmark WAVs, an 8/8 Serena/Ryan A-position balance, six of six identical fixed-seed repeat pairs, and four non-accepted ASR rows. `--write-manifest` writes the SHA256 manifest once; it refuses to replace an existing manifest unless `--force` is explicitly supplied. The audit never synthesizes or changes WAVs.

The blind-rating page stores scores/notes in browser-local localStorage and exports a separate 32-row CSV. The export validates all 32 integer ratings (1–5), the complete 16-phrase A/B DOM structure and unique rating/note fields; progress counts only valid scores, and incomplete scores focus the first invalid input. Restore ignores malformed individual entries without accepting invalid ratings. Node regressions cover valid save/restore/CSV quoting, invalid/incomplete export, damaged localStorage entries and a missing DOM pair. Actual browser storage and file download have not been verified inside Firefox. The human long-form rating remains pending.

### Worker protocol-state follow-up (2026-12-05)

The 8770 streaming worker now gets stopped when it emits an unknown or malformed event type. A worker-reported `error` remains a recoverable synthesis failure and does not stop a healthy worker; an unrecognized record is different because the remaining JSONL records may belong to the failed request, so reusing the process could leak stale chunks or completion metadata into the next request. A regression was added before the fix and failed because the worker was left running; after the fix it verifies that the invalidation path is invoked. This is a controlled worker-protocol test, not a live MLX failure. If shutdown itself cannot be confirmed, the existing `worker_stop_failed` guard retains the process reference and prevents reuse or a duplicate worker.

The safe TTS suite now completes **113 passed, 0 skipped**, excluding only the blind-answer-key test. Ruff check/format, Python 3.12 compileall and `git diff --check` pass. No frontend or JSON files changed, so Node syntax, fetch-route parity and JSON parsing were not repeated. The 8770 runtime still predates this source change; no service was restarted.

## Runtime route and Ryan-tail follow-up (2026-12-05)

- The live 8770 route check confirms `GET /health`, `/models`, `/stream-player`, `/longform-audition` and a valid long-form WAV URL return 200. A path-traversal audio URL returns 404. Invalid engine and empty-text requests to `/synthesize-stream` return JSON 400 before inference; no model generation was triggered by this check.
- `GET /api/health` and `GET /favicon.ico` return `{"error":"not found"}` on 8770. Neither current 8770 page nor the 8774 repeat page calls `/api/health`; the 8774 page uses `/api/prompt/hello/stream` and `/api/validate/hello`. The 8770 access log nevertheless contains two `/api/health` requests, but its format has no User-Agent/Referer, so the caller is unknown. This route can explain that exact 404 response for those requests, but not conclusively the earlier Firefox error. The browser's automatic favicon request is also visible as a 404. The old user-visible `error: "not found"` remains unresolved without the failing request URL or browser network evidence.
- The 8770 log contains a `ConnectionResetError` while `BaseHTTPRequestHandler` was reading a subsequent request line, outside the stream handler. This is consistent with a peer closing a connection but does not identify a failed TTS stream or prove that Stop caused it.
- Further read-only analysis of the existing Ryan `understanding` row found 71 received chunks / 16.96 s / 7.2317 s generation versus Serena's 24 chunks / 5.60 s / 2.4335 s. The PCM frame counts are exactly divisible by 1,920 samples per codec token (24 kHz / 12.5 tokens per second), giving 212 tokens for Ryan and 70 for Serena. With `max_tokens=512` and three tokens per 0.25-second chunk, both outputs are far below the token cap; source control flow therefore indicates EOS termination, not max-token truncation. The decoder accepts only new codes and the worker forwards each yielded part once, so duplicate cumulative-prefix concatenation is not supported. The roughly 5.3-second extra active tail still needs human listening to identify its acoustic character; no pronunciation verdict is made. Details are recorded in `reports/qwen06b-longform-diagnostics-followup-2026-12-05.json`.
- `tests/test_ryan_longform_diagnostics.py` independently re-derives the 70/212 token counts from the existing WAV frame counts, checks the 24/71 chunk arithmetic and confirms both are below the benchmark token budget without opening the blind-audition answer key.
- The low-level and full-stack WebAudio players now enforce the 30-second queue limit before base64 decoding, PCM allocation or `AudioBuffer` creation. A malformed oversized chunk is rejected by the queue guard first, avoiding needless large allocations. The updated targeted player/proxy/audition/diagnostic regression group passes 27 tests with no skips.
- A late `ReadableStreamDefaultReader.read()` resolution can race with `reader.cancel()` and still carry one final chunk. Both the low-level and full-stack players now check the user-stop flag immediately after every awaited read, before decoding or scheduling that chunk. Runtime regressions simulate this late-chunk race and a second run while the previous run's PCM is queued; a full-stack source-order regression verifies its guard is before decoding.
- A separate public-manifest regression verifies all 38 existing WAVs by SHA256, byte count, PCM format and duration; all 32 primary page URLs against phrase/speaker metadata; the exact Japanese phrase text; 8/8 A-position balance; six fixed-seed repeat anchors; and benchmark JSON/CSV consistency. It deliberately does not open or parse the blind answer-key file. The manifest's `blind_page_sha256` was refreshed after the earlier export-validation changes; the audio hashes and blind key hash are unchanged.
- The 8770 access logger now records bounded User-Agent, Referer path (query string removed) and Fetch Metadata destination alongside method/path/status. A regression confirms that sensitive Referer query values are not logged. The running service was not restarted, so this diagnostic context will appear after its next normal restart; the two historical `/api/health` requests remain unattributed.
- Final targeted regression after these changes: **42 pytest passed, 0 skipped** across the low-level player, full-stack proxy, universal server, blind audition, Ryan diagnostics and corpus integrity. Ruff check/format, compileall, JSON parsing, Node syntax for the changed frontend pages/template and `git diff --check` passed.
- Read-only 50 ms RMS windows on Ryan's `understanding` WAV show signal above 0.001 (-60 dBFS) through 16.50 s, with the following window below threshold and a low-level residual before the final zero window. This pins down the amplitude-envelope boundary, not the acoustic content of the tail. The ASR result `え` still cannot distinguish repeated speech, vocalization or an acoustic artifact.
- Added backend cancellation regressions: when the browser-side consumer disconnects, the repeat proxy closes its upstream HTTP response; when the 8770 stream writer gets `BrokenPipeError` or `ConnectionResetError`, the Qwen worker is stopped. These are isolated fake-worker/response tests, not a physical Firefox or live-disconnect test.

## Blind-rating export validation follow-up (2026-12-05)

- The longform page now counts only valid 1–5 integer ratings toward its 32-item progress and blocks CSV export while any rating is missing or out of range. It reports the remaining count and focuses the first invalid rating. The browser-script runtime test covers incomplete export rejection, out-of-range rejection, localStorage save/restore, and the complete 32-variant UTF-8 CSV export including escaped quotes, commas and embedded newlines.
- Only the audition HTML and its focused runtime test changed in this follow-up. The answer key was not opened and no ratings were fabricated. Firefox's actual localStorage persistence and download still require the user to perform the blind audition.

## Audition recovery and exact streaming-token metadata (2026-12-05)

- A repeat audit found a recovery gap for syntactically corrupted localStorage: the page correctly reported the bad JSON, but every later edit retried parsing the same broken value and could never autosave. The page and builder template now mark storage for recovery and, on the next rating/note edit, start a fresh valid record. This preserves the warning until the user edits, then restores normal autosave; it cannot reconstruct data from invalid JSON. A Node regression corrupts storage, edits a rating, reloads and verifies the new score and 1/32 progress.
- Source inspection of installed `mlx-audio` 0.6.9 confirms the generator checks codec EOS before appending a token to the decoded sequence. It consumes `trailing_text_hidden` while available, then feeds `tts_pad_embed` on later steps; exhaustion of text conditioning alone is not a stop condition. The loop continues until codec EOS or `max_tokens`. This explains how an output can continue after the intended text context, but does not explain why Ryan's EOS arrived after 212 tokens rather than Serena's 70, nor identify the audible tail.
- `GenerationResult.token_count` is available for each yielded chunk in this library version, but the prior worker metadata discarded it. A small dependency-free helper and worker metadata fields now preserve exact total and per-chunk codec token counts for subsequent runs. No generation was repeated; historical 70/212 counts remain independently derived from the existing 24 kHz PCM frame counts. The currently running worker was deliberately not restarted, so the new fields will appear after its next normal start.
- Targeted final regression for the affected streaming, proxy, server, audition, diagnostics and corpus-integrity paths: **45 pytest passed, 0 skipped**. Targeted Ruff check/format, Python 3.12 compileall, Node syntax, three JSON parses and `git diff --check` passed. Live checks returned HTTP 200 for the 8770 health/models/player/audition routes, 8774 health/root, 8769 health and Ollama tags. No browser interaction or physical audio playback was inferred from these checks.

## Streaming I/O and audition-storage fault follow-up (2026-12-05)

- The 8770 streaming proxy now treats any worker-pipe or downstream socket `OSError` as a failed stream and terminates the active Qwen worker. The HTTP handler applies the same disconnect handling to socket writes and chunked-response finalization, including socket timeouts rather than only broken-pipe/reset exceptions. A controlled regression now includes `TimeoutError` alongside the existing disconnect cases. This closes an exception-class gap in cleanup; it is not a live network-timeout reproduction.
- The token-count helper now has focused coverage for missing, negative, non-integer, boolean and zero values, as well as preservation of per-chunk boundaries. It returns exact counts only when every yielded part supplies a valid non-negative integer; otherwise worker metadata remains explicitly unavailable rather than mixing exact and reconstructed counts.
- Blind-audition runtime coverage now includes parseable but partially invalid localStorage objects (valid neighboring ratings survive while non-string notes are ignored), and a simulated storage quota/write failure. The page reports that autosave is unavailable but still permits a complete valid CSV export from in-memory fields. These are deterministic Node harness checks, not Firefox storage/quota/download acceptance.
- The expanded targeted regression group completed **48 pytest tests, 0 skipped**. Physical Firefox playback/Stop and the user's genuine 32-rating blind audition remain outstanding.

## Full-stack proxy socket-failure follow-up (2026-12-05)

The 8774 full-stack streaming handler previously caught only `BrokenPipeError` and `ConnectionResetError` around downstream writes. A socket timeout or another `OSError` could fall into the generic upstream-error handler, which then attempted another write to the disconnected client and could fail again while finalizing the chunked response. The handler now wraps downstream write failures in a dedicated disconnect exception, stops further writes, and exits `stream_synthesize` through its response context manager so the upstream 8770 stream is closed. An upstream `TimeoutError` while the client remains connected is still returned as an NDJSON error event rather than being misclassified as a browser disconnect. Fault-injection tests cover broken pipe, reset, timeout and generic socket I/O errors, upstream closure, and preservation of upstream timeout diagnostics. The 8774 process was not restarted; the source fix will be active after its next normal restart. The targeted regression group now reports **57 pytest passed, 0 skipped**.

## Worker traceback diagnostics follow-up (2026-12-05)

The installed `mlx-audio` 0.6.9 `GenerationResult` dataclass declares `token_count: int`; Qwen's streaming generator sets it to the number of newly generated codec tokens in each emitted chunk, including a final partial chunk when present. Summing those per-yield counts is therefore the exact generated-token total for a future run; EOS is checked before appending and is not included. Historical Serena/Ryan values (70/212) remain PCM-frame reconstructions and are not relabeled as telemetry.

The persistent Qwen worker previously returned concise exception text over JSONL but did not retain the Python traceback in its redirected stderr log. It now writes the original traceback to the private worker log while keeping the browser protocol error concise; ordinary generation exceptions still do not terminate the worker. A focused controlled-exception test verifies the traceback includes exception type, message and originating frame. The 8770/8774/worker processes were started before the latest source changes, so neither the proxy hardening nor this traceback addition is loaded in those running processes; no restart was performed. The targeted regression group now reports **58 pytest passed, 0 skipped**.

## Worker diagnostics and failure-boundary follow-up (2026-12-05)

- Traceback output is now best-effort: a full, closed or otherwise unwritable private log cannot escape the worker's exception handler and prevent its JSONL error response. Browser-facing worker errors expose only the exception class and a generic message; exception text and traceback (which can contain local paths) are not sent to the browser.
- The private worker log rotates at 2 MiB and retains three numbered backups when the worker is next started. If the log directory/file cannot be opened, the worker falls back to `/dev/null` rather than failing model startup. This preserves service availability but necessarily loses traceback persistence for that run. The already-running worker keeps its existing open log until it exits; rotation is not applied to that process in place.
- The separate 8770 access/server log is still stdout redirected by the service launcher and is not rotated by this worker-log policy. It was 17.8 KiB at this check; changing its rotation safely requires adjusting the external launch/logging owner rather than renaming an open file from the request handler.
- `stop_worker()` now clears process/log references only after `poll()` confirms exit. If terminate and kill both fail to stop it, the live reference is retained and `ensure_worker()` refuses to start a second worker beside it. This prevents an untracked MLX process from continuing to consume memory.
- The 8770 server now distinguishes worker startup/JSONL-pipe failures (`WorkerIOError`) from downstream socket disconnects (`DownstreamClientDisconnected`). Worker-pipe `BrokenPipeError`, `ConnectionResetError`, `TimeoutError` and generic `OSError` stop the worker and are returned as an NDJSON error while the browser remains connected. The same exception classes raised by downstream writes stop inference but do not trigger another write or a false upstream-error classification. The 8774 proxy retains its separate downstream-disconnect wrapper and upstream response context manager; upstream timeout errors remain reportable to connected clients.
- The 8770 parent now writes chained worker-pipe and downstream-disconnect tracebacks to its private stderr/server log, including the original `OSError` cause. Failed terminate/kill waits are also recorded if the worker remains alive. This logging is best-effort and cannot mask the stream failure; the browser receives only the generic worker error. The parent log is still launcher-owned and append-only.
- New controlled regressions cover unwritable worker/server logs, rotation, spawn/termination failures, chained traceback preservation, path-safe browser errors, all four worker-pipe exception classes, all four downstream disconnect classes and HTTP NDJSON reporting of worker I/O failure. The affected TTS test suite completed **78 pytest passed, 0 skipped**, excluding `test_longform_assets.py` because that test opens the blind answer key. No answer key or user ratings CSV was opened.
- These are deterministic fault-injection tests, not live socket-fault or Firefox playback evidence. The 8770/8774/worker processes were not restarted; the changes are published source only until their next normal start.

## Streaming payload, privacy and log-failure follow-up (2026-12-05)

- Both 8770 and 8774 now keep arbitrary exception text out of browser-facing streaming NDJSON. Full tracebacks are written best-effort to the local process stderr; timeout and worker-I/O cases retain a safe type/category message for the client. Access-log writes in both handlers are also best-effort, so a closed or full log destination does not abort an otherwise valid HTTP response.
- Worker-log rotation now fails closed for an already oversized log: if a required rename fails and the original file remains over the 2 MiB limit, the next worker uses `/dev/null` rather than continuing to append without bound. If even `/dev/null` cannot be opened, the subprocess receives `DEVNULL`. Existing worker descriptors are not renamed or rotated while the process is active.
- Both WebAudio players validate the expected base64 character count from `frames × channels × 2` before calling `atob()`. This supplements the 30-second queue-duration preflight: a chunk that declares a tiny PCM frame count but carries a very large base64 string is rejected before the additional decoded binary allocation. A Node runtime regression verifies `atob()` is not called for a one-megabyte mismatched payload; the full-stack player has a matching source-order regression.
- The 8770 and 8774 streaming handlers now log unexpected exception tracebacks locally and send only a safe generic error description to the browser. Controlled handler tests inject an exception containing a fake `/Users/...` path and verify that the path is absent from the NDJSON response. Logging failures are tested separately and do not escape the logging helpers.
- The non-streaming 8770 `/synthesize` error boundary now follows the same privacy rule: arbitrary exception text is logged locally best-effort and the browser receives only the exception type plus a generic message. A controlled regression injects a synthetic `/Users/...` path and verifies it is absent from the JSON response.
- The updated TTS regression package completes **87 pytest passed, 0 skipped**; `test_longform_assets.py` remains deliberately excluded because it opens the blind answer key. Ruff check/format, Python 3.12 compileall, Node syntax for the three affected frontend scripts and `git diff --check` pass. The eight existing health/page endpoints still return HTTP 200; no synthesis was triggered by route probes.
- These are controlled software tests, not physical playback evidence. The current 8770/8774/Qwen worker processes still predate the source changes and were not restarted. The blind ratings CSV is not present; no scores were fabricated.

## Downstream disconnect during an MLX no-chunk interval (2026-12-05)

- Source inspection confirms a detection gap that the write-failure regressions do not cover. On 8770, `worker_synthesize_stream()` blocks in `worker.stdout.readline()` while the worker is inside the synchronous `model.generate_custom_voice(..., stream=True)` iterator. The worker writes a JSONL `chunk` only after MLX yields a part. While no part is yielded, the 8770 handler cannot attempt a downstream write and does not otherwise inspect the browser socket. A browser disconnect is therefore discovered at the next emitted event, not at the moment of disconnect.
- The 8774 proxy has the corresponding gap: `stream_synthesize()` blocks while iterating the `urllib` response. A browser disconnect during an upstream no-chunk interval is not observed until the proxy next writes to the browser. The upstream socket has a 180-second inactivity timeout (per blocking socket operation, not a total request deadline); if it expires, the proxy unwinds the response context and closes the upstream response. That close is not independently observed by the 8770 handler while it is blocked in the worker pipe read.
- Consequences are bounded differently at each layer. The 8774 `HTTPServer` remains occupied by the waiting handler until upstream data or its 180-second socket inactivity timeout; other 8774 requests can be delayed during that interval. The 8770 server uses request threads, but its `worker_lock` remains held by the stream request. Other synthesis requests wait for that lock. The 8770 worker-pipe read has no independent idle deadline: if the MLX iterator never yields or terminates, the handler and worker can remain occupied indefinitely. If MLX later yields, the failed downstream write is classified as `DownstreamClientDisconnected`, `stop_worker()` is called, and the worker reference is retained if process termination cannot be confirmed.
- This is a source-derived architectural limitation, not a reproduced live socket failure. No synthetic network event is presented as historical evidence, and no model generation was run. The existing regressions continue to cover cleanup once a write fails, including response-context closure at the proxy; they do not prove prompt detection during a no-chunk interval.
- No polling loop, background watcher, or transport rewrite was added in this pass. Reliable prompt detection across both layers requires an interruptible upstream read plus downstream socket monitoring, with explicit handling for partial HTTP frames, half-close/readability, cancellation races and worker termination. A partial implementation at only one layer could still leave the other blocked or introduce a false disconnect. The 180-second inactivity timeout bounds the proxy's upstream wait; it does not bound the 8770 worker-pipe read, which remains unbounded.
- The non-streaming `/synthesize` privacy regression now also exercises the `log_private_exception()` failure result: the browser response remains generic and path-free whether private traceback logging succeeds or reports failure. This does not change worker lifecycle behavior.
- The safe TTS suite completed **87 pytest passed, 0 skipped**, with `test_longform_assets.py` excluded. No answer key or ratings CSV was opened.

## Coordinated streaming cancellation during silent MLX generation (2026-12-05)

The no-chunk disconnect gap described above is now addressed at both HTTP layers without polling or background watcher threads. On 8770, the Qwen worker's stdout is opened as an unbuffered binary pipe and JSONL records are assembled in a small parent-side byte buffer. This avoids `TextIOWrapper` read-ahead, which could otherwise hide already-buffered worker records from readiness checks. `select()` waits on the worker pipe and the downstream TCP socket together. A browser-side EOF/reset therefore wakes the handler even while synchronous MLX generation has not yielded a chunk; the handler classifies it as `DownstreamClientDisconnected`, records the traceback best-effort, and invokes the existing bounded worker shutdown. If worker output and EOF become ready together, an already-ready record is consumed first: a final `done` event leaves the completed worker reusable, while a chunk still has to pass through the downstream write and triggers cleanup if that write fails.

Streaming worker stdout now has a **180-second inactivity timeout**, matching the existing proxy inactivity budget. It applies both while waiting for the worker's initial `ready` record (including downstream disconnect detection during cold model startup) and while waiting for each subsequent streaming event. It is not a total generation deadline and is reset whenever worker output arrives. A timeout is a worker-pipe failure: the worker is stopped, the original timeout remains chained for private diagnostics, and the browser receives a generic timeout-specific message without internal details. Non-streaming worker reads retain their existing behavior. After confirmed worker exit, `stop_worker()` closes its stdin/stdout pipes and private log; if terminate/kill cannot be confirmed, process and pipe references are retained and the next request is rejected even for the same engine until `poll()` confirms exit. The possibly mid-generation worker is not reused and no duplicate MLX process is launched.

On 8774, the proxy now waits on the upstream HTTP socket and browser socket in the same `select()` call. It uses `HTTPResponse.read1()` and a byte buffer to reassemble partial NDJSON lines, so it can wake on browser EOF/reset during an upstream no-chunk interval. The upstream socket's configured 180-second inactivity timeout is passed to `select()` rather than being bypassed by an unbounded readiness wait. When the browser disconnects, the `urlopen` response context closes the upstream response; that closes the 8770-side TCP connection, which wakes the 8770 worker-pipe wait and initiates worker shutdown. Upstream socket/descriptor failures remain upstream errors; downstream failures are classified separately.

To make `read1()` safe across partial HTTP body delivery, the 8770 `/synthesize-stream` response now uses close-delimited NDJSON with `Connection: close` instead of HTTP chunk framing. The browser Fetch reader, `urllib` line iterators, the voice-loop harness and the long-form benchmark all consume NDJSON through EOF and remain compatible. The 8774 browser-facing response remains HTTP chunked; it emits the final `0\r\n\r\n` only while the client is still connected. Both stream routes disable keep-alive. The route contract treats request-side TCP EOF as cancellation; TCP cannot distinguish a client that half-closes its write side but still intends to read, so such half-close clients are explicitly unsupported. This is covered by a socketpair regression rather than silently claiming that FIN proves both directions are closed.

The 8774 process still uses a single-threaded `HTTPServer`: while a browser remains connected and the upstream is legitimately silent, other 8774 routes can wait until an upstream event or the 180-second inactivity timeout. This pass did not introduce a threaded server because its shared validator/SQLite ownership would need a separate thread-safety design. Once a client disconnects, the request unwinds and the next request can proceed. At 8770, request threads remain independent while `worker_lock` still serializes model access. The 180-second timeout bounds a silent worker request; a very slow but otherwise healthy MLX interval longer than that will be treated as stalled and its worker will be restarted on a later request.

New controlled socket tests cover downstream half-close during silent waits at both layers, proxy upstream-response closure, recovery of the next HTTP request, worker idle timeout, simultaneous worker `done`/downstream EOF ordering, multiple JSONL records buffered in one pipe read, partial NDJSON lines, fragmented close-delimited HTTP bodies, and upstream descriptor errors that must not be mislabeled as browser disconnects. These are local socket/integration tests; no real MLX generation, model benchmark, historical network incident reproduction or physical playback was run. The updated 8770/8774 source is not active in the already-running processes until a later normal restart.

### Follow-up audit: cold-start cancellation and worker pipe lifetime (2026-12-05)

A targeted second pass found that the first cancellation change only passed the downstream socket and idle deadline after `ensure_worker()` returned. A cold Qwen startup therefore still waited synchronously for its initial `ready` JSONL record without noticing a browser disconnect or enforcing the 180-second stream timeout. The streaming route now passes the downstream socket and timeout into `ensure_worker()` as well, so cold model loading has the same bounded wait/cancellation behavior as warm generation. A timeout wrapped as `WorkerIOError` is rendered as a generic timeout message rather than being mislabeled as a generic pipe error.

The same pass found that confirmed worker shutdown cleared the global process reference but relied on object destruction to close its stdin/stdout descriptors. `stop_worker()` now closes both pipes explicitly after process exit is confirmed. If the process remains alive after terminate/kill, it still retains the process, pipe and log references and blocks reuse/replacement. Controlled regressions exercise cold-start EOF, cold-start timeout, explicit pipe closure and preserved timeout classification. No live MLX model was started.

The safe TTS test package completed **106 pytest passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. The added cases also prove that ordinary downstream readability is not EOF, proxy inactivity timeout resets on fragmented body progress, cold-start disconnect/timeout unwinds, and process pipes close only after confirmed exit. Ruff check/format, Python 3.12 compileall and `git diff --check` passed. No frontend JavaScript or JSON files changed, so Node syntax, JSON parsing and builder/UI parity checks were not rerun. No answer key or ratings CSV was opened.

### Follow-up: EOF queued behind pipelined request bytes (2026-12-05)

A focused socket review found a separate cancellation edge at both downstream readers. When a socket became readable because the client had sent extra/pipelined bytes, the 8770 worker reader and 8774 proxy reader correctly avoided treating those bytes as EOF, but then disabled socket monitoring for the rest of the stream. If the peer had already half-closed after those bytes, the queued FIN was consequently hidden and the wait ended only on a worker/upstream event or inactivity timeout. Two new socketpair regressions reproduced this independently: both readers raised their timeout instead of `DownstreamClientDisconnected`.

Both readers now consume and discard available extra request bytes non-blockingly (the streaming routes explicitly send `Connection: close`) and continue monitoring the same socket. This preserves the existing readiness/pipelining behavior while allowing a FIN or reset queued after data to wake cancellation. The tests cover the new EOF-after-data case plus the prior data-is-not-EOF cases and proxy cleanup/next-request lifecycle. The full safe TTS suite now reports **108 passed, 0 skipped**, still excluding only `test_longform_assets.py`; Ruff check/format, Python 3.12 compileall and `git diff --check` pass. This is controlled local-socket evidence, not a physical browser disconnect or MLX interruption test. The running 8770/8774 processes started before these source edits and were not restarted, so this fix is published source only until a later normal service restart.

### Follow-up: prefetched HTTP response body (2026-12-05)

A separate proxy timing defect was reproduced with a real `http.client.HTTPResponse` over a local socketpair. Parsing the HTTP response headers can prefetch the first NDJSON body bytes into `response.fp`'s `BufferedReader`; in that state the raw upstream TCP socket is no longer readable even though `response.read1()` already has a complete event buffered. The proxy previously selected only on the raw socket and therefore raised its inactivity `TimeoutError` instead of forwarding that event until another network packet happened to arrive. The regression proves this state: `select()` reports the raw socket unreadable while the response file buffer contains the first event, and the old reader times out.

The proxy now checks the response buffer with a non-blocking `peek()` before waiting in `select()`. It temporarily makes the upstream socket non-blocking for that peek and restores its original timeout before normal reads, preserving downstream disconnect monitoring and the 180-second inactivity deadline. Real `HTTPResponse` regressions verify immediate delivery of a prefetched NDJSON event, restoration of the socket timeout, that an empty body still reaches the inactivity deadline without blocking in `peek()`, and that downstream EOF remains observable when the body buffer is empty. The full safe TTS suite now reports **111 passed, 0 skipped**, still excluding only `test_longform_assets.py`. This is local HTTP/socket evidence; it does not prove browser playback or interrupt synchronous MLX generation. Running 8774 predates this source edit and has not been restarted, so the fix is published source only until a later normal service restart.

### Follow-up: disconnect immediately after cold worker readiness (2026-12-05)

The 8770 streaming path now rechecks the downstream socket after `ensure_worker()` returns and immediately before writing the synthesis request to worker stdin. This closes a narrow cold-start race: `read_worker_line()` intentionally prefers an already-ready worker `ready` record if it becomes readable at the same time as downstream EOF, so a client that disappears at that exact boundary could previously cause a new MLX generation to be dispatched before the next worker-output wait noticed EOF. A socketpair regression reproduced the prior behavior (the call returned without classifying the already-queued EOF); the new guard classifies the disconnect before any worker stdin write and follows the existing bounded worker-stop path. The check is only at the readiness-to-dispatch boundary: it does not change the deliberate rule that a completed `done` record is consumed before a simultaneous EOF, and it does not promise immediate interruption of synchronous MLX generation. This is controlled race evidence, not a live model or Firefox test. The 8770 process was not restarted, so the fix is source-only until the next normal service start.

### Follow-up: suppress PCM forwarding after simultaneous worker output and downstream EOF (2026-12-05)

The worker reader intentionally consumes an already-ready stdout record before acting on simultaneous downstream EOF. That ordering is necessary for a terminal `done` record: a completed worker must remain reusable when the browser closes at the same instant. A new socketpair regression exposed the other side of that boundary: if the ready record was a PCM `chunk`, the server forwarded it before checking the already-queued EOF. The regression failed before the fix because the chunk reached the event callback, even though the next worker read then detected disconnect and stopped the worker.

The server now rechecks the downstream socket after decoding a `chunk` and immediately before forwarding it. It raises the existing `DownstreamClientDisconnected` path instead of sending audio after the EOF has become observable. The paired `done`/EOF regression confirms that a terminal completion record is still accepted, its WAV metadata is returned, and the worker is not stopped. This is a deterministic race reproduction with a local pipe and socketpair, not a physical browser disconnect or a live MLX generation. The 8770 runtime process predates this source change and has not been restarted.

### Follow-up: reject unterminated worker JSONL records (2026-12-05)

A read-only worker audit found that `read_worker_line()` returned any residual stdout bytes as a final line when the pipe reached EOF, even if the bytes had no trailing LF. A syntactically valid JSON object without the JSONL delimiter could therefore be accepted as a completed worker event. A truncated multibyte UTF-8 sequence instead raised `UnicodeDecodeError` outside the worker cleanup exceptions, potentially leaving the worker reference and process alive. Two controlled pipe regressions reproduced these outcomes before the fix: a `done` JSON object without LF was accepted, and a partial UTF-8 code point escaped cleanup.

EOF with residual bytes is now treated as an incomplete record and returns the same EOF signal as an empty pipe. The existing startup/synthesis EOF paths then stop the worker and reject the request; no partial record is decoded or accepted. Complete newline-terminated records, including a final `done` record when it is actually framed, retain their existing behavior. This is a local pipe/protocol test, not evidence of a naturally corrupted live worker stream. No process was restarted.

### Follow-up: invalidate worker on newline-framed invalid UTF-8 (2026-12-05)

A separate framing boundary remained: a record can contain its terminating LF but still fail UTF-8 decoding. `read_worker_line()` raised `UnicodeDecodeError`, which is not an `OSError` and was not handled by the streaming worker cleanup path. That left the worker eligible for reuse and any later records already read into `worker_stdout_buffer` available to be consumed as the next request's response. A controlled pipe regression wrote an invalid-UTF-8 `chunk` record followed by a valid-looking `done` record in one write. Before the fix, the first request escaped with `UnicodeDecodeError`, `stop_worker()` was not called, and the trailing record remained buffered.

The streaming path now treats `UnicodeError` from worker protocol decoding as a worker protocol failure: it best-effort logs the original exception/traceback, invalidates the worker using the existing bounded stop path, and raises a sanitized protocol error chained from the original decoding exception. This applies both while waiting for startup readiness and while reading synthesis events. It does not affect a normal worker-reported `error` event, which remains recoverable and leaves a healthy worker reusable. The regression verifies the original `UnicodeDecodeError` remains in the exception chain, the worker is invalidated, and buffered trailing records are cleared. This is a deterministic local-pipe test, not evidence of a naturally corrupted live worker stream.

### Follow-up: cancel while the proxy is waiting for upstream HTTP headers (2026-12-05)

The proxy previously entered `urllib.request.urlopen(..., timeout=180)` before it had an upstream response object. Downstream disconnect monitoring began only after `urlopen()` returned, so a backend that accepted the POST but stalled before response headers could keep the proxy handler blocked for the full timeout after the browser had gone away. The proxy uses a single-threaded `HTTPServer`, so that wait also prevented it from serving another request. A controlled local HTTP server reproduced the gap: it read the POST body and withheld response headers; closing the downstream socket did not release the stream handler until the fake `urlopen()` wait was released.

For requests with a downstream socket, the proxy now uses `HTTPConnection` to send the same local HTTP POST, then waits for the complete response-header delimiter with `select()` over both upstream and downstream sockets. The header wait has a 180-second inactivity deadline, reset only by upstream bytes; pipelined downstream bytes are discarded while monitoring continues for FIN. On downstream EOF it raises the existing `DownstreamClientDisconnected` path and closes the upstream connection. Once headers arrive, their bytes (including any body bytes prefetched in the same receive) are handed to `http.client.HTTPResponse`, preserving standard content-length/chunked decoding and the existing NDJSON body reader. Requests without a downstream socket retain the existing `urllib` path.

Local HTTP integration regressions verify prompt cancellation before headers arrive and upstream socket closure, plus both close-delimited and chunked response-body framing when headers and body bytes arrive together. This does not add background threads or polling to production code. It is controlled local HTTP/socket evidence, not a naturally occurring Firefox incident. Runtime process 8774 predates this source change and has not been restarted.

### Follow-up: validate worker JSON object shape and terminal framing (2026-12-05)

A read-only protocol audit found that syntactically valid JSONL values were assumed to be JSON objects. A worker `ready` record or synthesis result/event containing `[]`, `null`, a string or a number therefore raised `AttributeError` at `.get()` and bypassed the worker cleanup path. Controlled pre-fix reproductions confirmed that both a non-object streaming event and a non-object startup `ready` left the worker reference registered and did not invoke `stop_worker()`.

A second pipe reproduction found that if a `done` record and a further record arrived in the same stdout read, the server returned the first request successfully but left the trailing record buffered. The next synthesis then forwarded that stale PCM chunk as if it belonged to the new request. The streaming server now requires object-shaped JSON for startup readiness, non-streaming results and streaming events. It also invalidates the worker if bytes are already buffered after the terminal `done` record. The normal worker-reported `error` event remains recoverable. Regressions cover four non-object JSON values, startup cleanup, non-streaming result cleanup and post-`done` buffered-record rejection.

These are deterministic fake-worker and local-pipe protocol tests, not evidence that the live MLX worker emitted malformed records. The safe TTS suite now completes **130 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. The 8770 runtime still predates these source changes; no process was restarted. Physical Serena playback and the blind audition remain unconfirmed.

### Follow-up: bound upstream NDJSON record framing (2026-12-05)

The 8774 proxy's upstream NDJSON reader reassembled fragmented records correctly but had no maximum record length. A controlled socketpair reproducer sent 1,048,640 bytes without an LF delimiter. Before the fix, the reader accumulated the entire payload and then waited until the upstream inactivity timeout instead of rejecting the oversized frame. A single malformed or stuck record could therefore grow the proxy's pending buffer without a bound.

The proxy now enforces a 1 MiB maximum for each upstream NDJSON line, both before and after its LF delimiter arrives. On overflow it raises a protocol error immediately; the surrounding upstream response context closes the response/connection, allowing the 8770 server to observe the proxy disconnect and run its existing downstream-cancellation path. Regression coverage exercises oversized terminated and unterminated records and a local HTTP integration case that confirms upstream closure. This is controlled local socket/HTTP evidence, not a naturally occurring backend incident. The running 8774 process was not restarted, so this is a source change until a normal runtime update.

The focused proxy streaming test file completes **34 passed**; the complete safe TTS suite completes **133 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. Ruff check/format, Python 3.12 compileall and `git diff --check` pass on the two changed Python files. The existing 8774 process still runs older loaded code. No frontend source changed; the full suite retains the existing browser-stream/player and audition runtime regressions. Neither the answer key nor ratings CSV was opened.

### Follow-up: bound worker stdout JSONL records (2026-12-05)

The worker lifecycle review confirmed that `stop_worker()` already checks the process after terminate/kill waits, retains the process/log references when it remains alive, and blocks replacement; existing regressions cover terminate/kill timeout and kill permission failure. The worker's stdout parser had a separate resource-boundary gap: unlike the newly bounded 8774 upstream parser, `read_worker_line()` appended every 64 KiB read to a process-global bytearray until LF or the 180-second idle timeout. A controlled pipe reproduction sent 2 MiB without LF; before the fix, the reader raised only its idle `TimeoutError` while retaining all 2,097,152 bytes in memory.

The 8770 worker reader now rejects any single JSONL record larger than 1 MiB, whether LF has arrived or not. The limit is checked before decoding/yielding a record. The resulting worker-pipe `OSError` follows the existing `WorkerIOError` cleanup path, which stops the worker and clears buffered bytes; startup readiness and non-streaming response reads also stop the worker on this framing failure. This does not change ordinary worker-reported synthesis errors, which remain recoverable and do not terminate a healthy worker. The 1 MiB bound is above the expected PCM chunk payload for the configured maximum five-second streaming interval, but should be revisited if chunk format or duration limits change.

The regression was run before the patch and failed for the expected reason: the reader reported idle timeout rather than a framing error. After the patch, pipe-backed integration cases cover oversized unterminated and LF-terminated records and verify worker cleanup, pipe closure, log closure and buffer clearing. The complete safe TTS suite now completes **135 passed, 0 skipped**, excluding only `test_longform_assets.py` because it reads the blind answer key. No MLX worker was started and no running service was restarted; the fix is published source only until a normal runtime start. Physical Serena playback and the user's blind audition remain unconfirmed.

### Follow-up: invalidate non-stream worker after invalid UTF-8 (2026-12-05)

The earlier newline-framed invalid-UTF-8 fix covered the streaming call path, but a follow-up caller audit found that `read_worker_line()` is shared with the non-streaming `worker_synthesize()` path. A controlled fake-worker regression sent an invalid-UTF-8 result record to non-stream synthesis. Before the fix, `UnicodeDecodeError` escaped directly, `stop_worker()` was not called, and the worker reference remained eligible for reuse. The same gap existed during non-stream cold startup if the initial `ready` record was invalid UTF-8.

Both non-stream call sites now best-effort log the original decoding exception, stop/invalidate the worker using the existing bounded lifecycle, and raise a sanitized `RuntimeError` chained from the original `UnicodeDecodeError`. `ensure_worker()` applies this to startup readiness; `worker_synthesize()` applies it to synthesis responses. A worker that cannot be confirmed stopped remains referenced and blocks replacement under the existing `stop_worker()` rules. Ordinary worker-reported synthesis errors remain recoverable and do not stop a healthy worker.

Two controlled regressions reproduce the non-stream synthesis-response and cold-start-readiness cases and verify exception chaining, worker invalidation, descriptor closure and cleared protocol state. The fix is local to the shared worker protocol boundary; it does not change browser streaming or introduce new cancellation machinery. No live worker was started and no service was restarted. Physical Serena playback and blind audition remain unconfirmed.

### Follow-up: classify and clean up non-stream worker pipe failures (2026-12-05)

A separate non-stream lifecycle gap remained on the server-to-worker side. `worker_synthesize()` wrote the request to `worker.stdin` and flushed it before entering the `read_worker_line()` error handlers. If the worker exited or closed its input pipe after the liveness check, `BrokenPipeError` (or another `OSError`) escaped without calling `stop_worker()`. A controlled fake-process regression reproduced this independently at both `write()` and `flush()`: before the fix, the raw pipe exception escaped and the worker/log references and descriptors remained registered. The same non-stream function also propagated stdout `OSError` as a raw OS error, which the HTTP handler could mistake for a disconnected browser.

The non-stream worker request write, flush and response read now classify pipe `OSError` as `WorkerIOError`, preserve the original exception as `__cause__`, best-effort log it, and invoke the existing bounded worker shutdown. A failure during cleanup is logged best-effort and does not replace the primary pipe exception; if shutdown cannot be confirmed, `stop_worker()` retains the process/log references under its existing no-second-worker guard. This distinguishes worker transport failures from downstream client disconnects. Normal worker-reported synthesis errors remain recoverable.


### Follow-up: quarantine the worker when process status cannot be observed (2026-12-05)

The lifecycle review found that `stop_worker()` called `process.poll()` outside its error handling, both before termination and after the terminate/kill wait sequence. A controlled fake process raised `OSError` from either status check. Before the fix, the raw exception escaped and `worker_stop_failed` remained false even though process exit had not been confirmed. That left the worker state outside the explicit quarantine invariant and allowed a later same-engine `ensure_worker()` to consider reusing its stale readiness state if a subsequent status check recovered.

`stop_worker()` now treats an `OSError` from either status check as an indeterminate stop: it best-effort logs the original exception, sets `worker_stop_failed`, returns `False`, and retains the process, log and pipe references. `ensure_worker()` checks this quarantine flag before polling or reusing the process. Both synthesis entry points also include the flag in their startup decision, so they cannot bypass the guard before calling `ensure_worker()`. A confirmed process exit still follows the existing descriptor cleanup and allows a later fresh worker to start.

Two parameterized fake-process regressions cover failures at the initial and final `poll()` calls. Both failed against the pre-fix implementation with the raw `OSError`; after the patch they verify the `False` stop result, retained live-process/log/descriptors, best-effort traceback and rejection by the next `ensure_worker()`. Existing terminate/kill timeout and permission-failure regressions also pass. This is controlled process-state evidence, not a live Qwen failure; no MLX worker was started and no running service was restarted. Physical Serena playback and the 32-clip blind audition remain unconfirmed.

### Follow-up: recover from quarantine after confirmed worker exit (2026-12-05)

A lifecycle state-transition regression remained: after `stop_worker()` correctly quarantined a process whose exit could not be confirmed, `ensure_worker()` refused every future request before checking the process again. If that worker exited later, the stale process reference, pipes and private log remained registered indefinitely and no later request could start a replacement. A fake process already in the quarantined state but returning an exit code reproduced this: the pre-fix `ensure_worker()` raised the quarantine error instead of cleaning up and starting a replacement.

`ensure_worker()` now probes a quarantined process once. If it is still alive, it rejects the request without repeating terminate/kill waits; if `poll()` still raises `OSError`, it keeps quarantine and raises a sanitized lifecycle error chained from the status failure. Only a confirmed exit proceeds through `stop_worker()` cleanup, which closes stdin/stdout and the private log, clears stale readiness/buffer state and permits a fresh worker. The worker synthesis entry points remain serialized by `worker_lock`; startup preload occurs before the HTTP server begins accepting requests. No second process can be launched while the old process is alive or its status remains unknown.

The new regression was run before the source patch and failed at the unconditional quarantine rejection. After the patch, the focused worker lifecycle group completes **8 passed**; it covers recovery after late exit, persistent unknown status, live-process retention and both `poll()` failure positions. This is a controlled fake-process state transition, not a live Qwen failure. No MLX worker was started and no running service was restarted. Physical Serena playback and the 32-clip blind audition remain unconfirmed.

### Follow-up: retain worker resources when cleanup fails (2026-12-05)

A further lifecycle regression was reproduced after `7f2d1aa`: once `poll()` confirmed process exit, `stop_worker()` swallowed failures from closing stdin, stdout or the private worker log, then cleared all references and allowed a replacement worker to start. Three parameterized fake-resource tests failed on the pre-fix code (one each for stdin, stdout and log). The cleanup path now attempts every owned close, logs failures best-effort, and if any close fails retains the process/log references and sets `worker_stop_failed`. A later request rechecks the already-exited process, retries cleanup and starts a replacement only after every close succeeds. This also tolerates partial cleanup: handles that closed successfully are safe to close again, while the failed handle remains reachable. The focused cleanup/lifecycle selection passes after the change.

A separate call-path check found that both synthesis entry points called `process.poll()` while calculating `model_loaded_this_request`, before reaching `ensure_worker()`. An `OSError` there bypassed the established quarantine path. The shared `worker_poll()` now records the unknown state, preserves the original `OSError` as the cause and prevents stale worker reuse; the synthesis paths determine whether a worker was newly started from the before/after process identity rather than polling ahead of `ensure_worker()`. Two regression cases (streaming and non-streaming) failed before the patch and pass after it. No MLX worker was started and no running service was restarted. Physical Serena playback and the 32-clip blind audition remain unconfirmed.

### Follow-up: retain the private log when worker startup cleanup fails (2026-12-05)

A startup exception path remained outside the `fa89eb9` cleanup fix. If `subprocess.Popen()` raised `OSError` and closing the already-open private worker log also failed, the `ensure_worker()` exception handler swallowed the close failure and cleared `worker_log`. The process had not been created, but the file descriptor could become unreachable and the next request could not retry its cleanup. A controlled fake-log regression forced a one-time close failure together with a `Popen` failure. It failed before the patch because `worker_log` became `None`.

The startup exception handler now routes any partially created worker and its log through the same `stop_worker()` ownership/cleanup path. A close failure retains the log reference and sets the existing stop-failed guard; a later `ensure_worker()` retries cleanup and starts a replacement only after the close succeeds. This also covers an `OSError` raised while wrapping stdin after `Popen()` has already returned a child, avoiding a live child being abandoned by the startup exception handler. The original startup `OSError` remains the propagated exception; diagnostic logging is best-effort and cannot replace it. The regression deliberately makes stderr writes/flushes fail as well, then verifies that the primary `Popen` exception survives and the private log is closed on the next attempt.

The pre-fix regression failed on the lost log reference; after the patch it passes along with the prior close-failure, synthesis-entry poll and termination/quarantine cases. Focused lifecycle selection: **9 passed**. Server streaming, proxy drill and browser player integration tests: **104 passed**. These are deterministic local fake-resource, HTTP/socket and browser-script harness results. No frontend or proxy source changed, no Qwen worker was started, and no running service was restarted. The live 8770/8774 processes predate this source revision and expose no loaded-source fingerprint. Physical Serena playback and the user's 32-clip blind audition remain unconfirmed; the long-form ratings CSV is still absent and the answer key remains unopened.

### Follow-up: sanitize non-stream full-stack error responses (2026-12-05)

A read-through of the 8774 proxy handler found that its streaming prompt route already logged tracebacks privately and returned a generic browser error, but the adjacent non-stream `/api/prompt/{id}` route returned `str(exc)` directly. The `/api/validate/{id}` route did the same. Exceptions from model loading, ASR, file access or local validation can contain absolute paths and internal diagnostics, so these two routes bypassed the privacy boundary used by streaming and by the 8770 `/synthesize` handlers.

Controlled handler regressions injected exceptions containing synthetic `/Users/.../Library/Application Support/...` paths. Both tests failed against the pre-fix handlers because the path appeared in the JSON body; the prompt test also showed that no private traceback was recorded. The proxy now logs those exceptions through the existing best-effort `log_private_exception()` and returns a generic `public_request_error()` message containing only the exception class and a local-log hint. Both routes preserve their existing HTTP status codes and response shape. A broken stderr cannot mask the original handler failure because the traceback helper is best-effort.

The focused privacy selection passes **3 tests**, covering streaming prompt, non-stream prompt and validation responses. The pre-fix failure was demonstrated independently for both newly covered non-stream routes. No frontend code or endpoint contract changed; the browser still receives a JSON `error` field. No running service was restarted, so this is source/test evidence only. Physical Serena playback and blind audition remain unconfirmed.

Current validation for the privacy follow-up: the full safe TTS suite completes **162 passed, 0 skipped**, with `test_longform_assets.py` excluded. Ruff check and format check pass; Python 3.12 compileall passes; all 94 JSON files parse with the blind answer key excluded; `git diff --check` passes. The existing browser-script runtime, builder/UI-related tests and local HTTP route tests are included in the safe suite. A live read-only check returns HTTP 200 for `/health`, `/stream-player` and `/longform-audition` on 8770, and `/health` plus `/api/drills` on 8774. These HTTP results establish current route availability only, not loaded-source applicability.
