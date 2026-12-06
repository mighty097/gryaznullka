# Model-led conversation evaluation summary

Student model: `gemma4:12b`. Judges: `gemma4:12b`, `gemma4:e4b`.

| Teacher | Run | Learner turns | Teacher turns | LLM | Tools | Gated JA | Regenerations | Removed phrases | Removed sentences | Internal terms | Ungated JA |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `qwen3.5:9b` | 1 | 15 | 4 | 4 | 0 | 0 | 1 | 0 | 3 | 0 | 0 |
| `qwen3.5:4b` | 1 | 15 | 16 | 25 | 1 | 2 | 9 | 0 | 4 | 0 | 0 |

Judge scores are qualitative signals, not acceptance gates. Full judge responses and transcripts are in the per-run artifacts and JSON summary.
