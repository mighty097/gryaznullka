# A0 content machine review — 2026-12-03

## Scope

Reviewed all 20 YAML units in `content/levels/a0/`: 10 hiragana units and 10 vocabulary units. The review covered Japanese forms/readings, beginner meanings, Russian explanations, exercise prompts/accepted answers, prerequisites and internal consistency.

## Review passes

- `gemma4:12b` — no blocker or major linguistic error identified in the review output.
- `qwen3.5:9b` — no blocker or major linguistic error identified in the review output.
- Deterministic project checks — all 20 files parse; the content builder validates the 20 units, 3 modules, 20 patterns and 80 exercises; vocabulary entries are linked to JMdict; all units remain marked `draft_unverified`.

## Minor observations and disposition

| Unit / area | Observation | Disposition |
|---|---|---|
| `kana:ke` | One model suggested making the Russian approximation warning more explicit in the prompt. | No factual correction applied: the unit already warns against Russian-style softening; Russian «кэ» uses a hard /k/. Revisit during teacher review if learners mispronounce it. |
| `kana:ki` | Models noted stylistic differences between `meaning_ru` and neighboring K-row entries. | No phonetic change: the explanation explicitly distinguishes Japanese /k/ from a separate Russian soft [кʲ], and the sound prompt now labels «ки» as a mnemonic, not a transcription. |
| `kana:u` | IPA `[ɯ̟]` may be technical for A0. | Kept: it is a precise annotation, paired with a plain-language instruction about reduced lip rounding. |
| `vocab:ao` | «синий цвет» is a slightly expanded Russian gloss for 青 / あお. | Kept: the content limits the target meaning to blue/azure and explicitly notes the broader green-related usage is out of scope. |
| Kana vs vocabulary entries | The same kana can appear first as a symbol and later as a word (`き`). | Kept: these are different curriculum objectives; exercise types distinguish script recall from vocabulary meaning. |

## Verdict

No confirmed blocker or major issue was found by these two local-model review passes. The previously identified copy issues were corrected: repeated headword phrasing was removed, the `き` Russian mnemonic was clarified, and the K-row description now refers to mora rather than syllables.

**This is a machine cross-review, not independent human or native-speaker approval.** The models can miss errors, and their comments are not authoritative linguistic sources. No unit was promoted: all 20 remain `draft_unverified`, with `checked.cloud=false` and `checked.native=false`. Audio/pronunciation review also remains outstanding.
