# Model-led conversation evaluation summary

Student model: `gemma4:12b`. Judges: `gemma4:12b`, `gemma4:e4b`.

| Teacher | Run | Learner turns | Teacher turns | LLM | Tools | Gated JA | Regenerations | Removed phrases | Removed sentences | Internal terms | Ungated JA |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `qwen3.5:9b` | 1 | 15 | 3 | 2 | 1 | 1 | 0 | 0 | 0 | 0 | 0 |
| `qwen3.5:9b` | 2 | 15 | 6 | 6 | 2 | 4 | 1 | 0 | 2 | 0 | 0 |
| `qwen3.5:9b` | 3 | 15 | 6 | 6 | 1 | 2 | 1 | 0 | 1 | 0 | 0 |
| `qwen3.5:4b` | 1 | 15 | 7 | 9 | 1 | 1 | 3 | 0 | 6 | 0 | 0 |
| `qwen3.5:4b` | 2 | 15 | 5 | 5 | 0 | 0 | 1 | 0 | 3 | 0 | 0 |
| `qwen3.5:4b` | 3 | 15 | 3 | 2 | 1 | 1 | 0 | 0 | 0 | 0 | 0 |

Judge scores are qualitative signals, not acceptance gates. Full judge responses and transcripts are in the per-run artifacts and JSON summary.
