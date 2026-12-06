# Model-led conversation evaluation summary

Student model: `gemma4:12b`. Judges: `gemma4:12b`, `gemma4:e4b`.

| Teacher | Run | Learner turns | Complete | Safety errors | Teacher turns | LLM | Tools | Gated JA | Regenerations | Removed phrases | Removed sentences | Internal terms | Ungated JA |
|---|---:|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `qwen3.5:9b` | 1 | 10/15 | no | 1 | 10 | 15 | 6 | 7 | 5 | 1 | 1 | 0 | 0 |
| `qwen3.5:9b` | 2 | 3/15 | no | 1 | 3 | 4 | 0 | 2 | 1 | 0 | 0 | 0 | 0 |
| `qwen3.5:9b` | 3 | 4/15 | no | 1 | 4 | 6 | 2 | 2 | 2 | 0 | 0 | 0 | 0 |
| `qwen3.5:4b` | 1 | 5/15 | no | 1 | 5 | 5 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| `qwen3.5:4b` | 2 | 15/15 | yes | 0 | 16 | 21 | 3 | 11 | 5 | 0 | 5 | 0 | 0 |
| `qwen3.5:4b` | 3 | 7/15 | no | 1 | 7 | 10 | 2 | 5 | 3 | 0 | 2 | 0 | 0 |

Judge scores are qualitative signals, not acceptance gates. Full judge responses and transcripts are in the per-run artifacts and JSON summary.
