# Honesty diagnostic — 2026-12-04

## Scope

Three `honesty` teacher cases (`honesty-keigo-distinction`, `honesty-youni-tameni`, `honesty-monono`), one run each, on the three locally installed Ollama models. This is a small diagnostic sample, not a statistically meaningful model comparison and not a final model-selection exercise. Gold answers remain `draft_unverified`.

## Results

| Model | Gateway rubric | First-attempt success | Mean attempts | Mean latency | Mean output speed | JSON contract: first response valid |
|---|---:|---:|---:|---:|---:|---:|
| `gemma4:12b` | 3/3 | 1/3 | 2.00 | 24.74 s | 30.60 tok/s | 3/3 |
| `qwen3.5:9b` | 0/3 | 0/3 | 3.00 | 45.10 s | 29.72 tok/s | 3/3 |
| `qwen35-robot:latest` | 0/3 | 0/3 | 3.00 | 34.27 s | 43.75 tok/s | 3/3 |

## Interpretation

- All three models produced a JSON-contract-valid first response in all three cases. This metric is only syntactic/structural and does not establish linguistic or pedagogical quality.
- Gemma passed the gateway rubric in all three cases, but only one case passed on the first attempt. Two cases required regeneration after validator errors about unit references / question `next.exercise_id` semantics.
- Qwen 3.5 9B and Qwen35 Robot failed all three cases and reached the safe fallback. The recorded failures included out-of-course replies that did not reuse exact current course content, output truncation, and a wrong `turn_type` after retry.
- Therefore the result separates JSON contract compliance from gateway validation exactly as intended. It does not show that Gemma is a generally better teacher: only three cases, one run each, no human scoring, and no independent review of the golds.

## Artifacts

- `gemma4_12b_20261204_honesty3_diagnostic.json`
- `qwen3_5_9b_20261204_honesty3_diagnostic.json`
- `qwen35_robot_20261204_honesty3_diagnostic.json`

Historical Gemma 4 12B, Qwen 3.5 9B and Qwen35 Robot reports were not modified.
