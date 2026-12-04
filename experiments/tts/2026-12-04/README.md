# TTS Research Package — 2026-12-04

This package is intended for expert review on branch `tts-research-2026-12-04`; it is not merged into `main`.

Start with [`reports/TTS_RESEARCH_REPORT_2026-12-04.md`](reports/TTS_RESEARCH_REPORT_2026-12-04.md). It documents tested models, Japanese station comparison, RU/EN Qwen results, Qwen chunk timing, Qwen speaker sweep, Irodori step sweep, Japanese ASR checks, and known limitations.

- `audio/`: 40 canonical WAVs (Japanese, Russian and English) for direct listening, plus 4 archived mislabeled duplicate WAVs retained for provenance. Use `audio/qwen-ja/` for the corrected Qwen Japanese outputs; do not use `audio/qwen-ja-mislabeled-irodori-copies/` as Qwen samples.
- `reports/`: JSON/CSV metrics, model inventory, validation results, ASR output and SHA256 manifest.
- `ui/`: source of the universal multi-engine tuning panel and model workers.
- `scripts/`: benchmark drivers for SBV2JE, Qwen3-TTS, and Irodori-TTS.

No model checkpoints, virtual environments, user reference recordings, credentials, learner databases, or Japanese Sensei source files are included.
