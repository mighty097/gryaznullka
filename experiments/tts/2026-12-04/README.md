# TTS Research Package — 2026-12-04

This package is intended for expert review on branch `tts-research-2026-12-04`; it is not merged into `main`.

Start with [`reports/EXPERT_HANDOFF_AUDIT_2026-12-04.md`](reports/EXPERT_HANDOFF_AUDIT_2026-12-04.md) for the full expert handoff, scope, methodology, findings, provenance, limitations and recommended review plan. The shorter [`reports/TTS_RESEARCH_REPORT_2026-12-04.md`](reports/TTS_RESEARCH_REPORT_2026-12-04.md) summarizes the tested engines and measured results.

- `audio/`: 44 WAV files total: 40 usable research samples and 4 archived mislabeled Irodori duplicates retained for provenance. Use `audio/qwen-ja/` for the corrected Qwen Japanese outputs; do not use `audio/qwen-ja-mislabeled-irodori-copies/` as Qwen samples. Note: the SBV2JE JSON has 11 rows but only 9 corresponding WAVs are present; see the expert audit.
- `reports/`: JSON/CSV metrics, model inventory, validation results, ASR output and SHA256 manifest.
- `ui/`: source of the universal multi-engine tuning panel and model workers.
- `scripts/`: benchmark drivers for SBV2JE, Qwen3-TTS, and Irodori-TTS.

No model checkpoints, virtual environments, user reference recordings, credentials, learner databases, or Japanese Sensei source files are included.
