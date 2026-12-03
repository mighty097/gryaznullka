# Japanese Sensei — project status

## Current milestone: 0.6.0-dev — dictionary, validator and interactive lesson core

Implemented:
- learner-storage schema v5 with backup-before-migration and migration tests;
- per-skill learning cards, separate attempts and scheduled reviews remain available;
- deterministic Curriculum Engine remains unchanged in this milestone;
- explicit starter kana catalog remains separate from content building;
- YAML content contract for kana, vocabulary, kanji, grammar and expressions;
- duplicate-key-safe YAML loading and strict field/type checks;
- validation of module metadata, unique module ordering, unique unit/exercise IDs,
  exercise accepted answers and prerequisite references;
- prerequisite validation requires the referenced unit to be placed in an earlier module;
- local JMdict-derived SQLite dictionary contains 219,330 entries, 516,701 lexical forms and 444,761 English glosses from a pinned 2026-11-30 export; archive checksum is verified, separately copyrighted non-English glosses are excluded, EDRDG licence copies/attribution are included; dictionary builds now add an `entry_id` index used by validator form expansion, and repository lookups are cached per process;
- `DictionaryRepository` verifies an exact JMdict entry's spelling/reading pair and retrieves only that entry's glosses, avoiding accidental aggregation across kana homonyms;
- Japanese validator uses Fugashi/UniDic Lite, JMdict readings, token coverage and i+1 limits; known kanji lemmas expand only to spellings linked to the same JMdict entry, so kana inflections remain recognized without accepting unrelated homophones;
- validator checks a conservative set of verb/auxiliary attachment rules (`ます`, `ない`, `た`, `たい`, passive, causative, `て`, `ば`, selected copula combinations), common i-adjective/copula combinations, rejects tested i-adjective-style negative endings on na-adjectives, immediately repeated core particles, incompatible adjacent `に`/`へ` direction particles, `を` before a small set of stative predicates in direct copular constructions, and a narrow lexical blocklist for `を` immediately before `会う`, `乗る`, and `入る`; valid combinations such as `高かったです`, `高くないです`, `きれいじゃない`, `静かではありません`, `には`, `では`, `との`, `の`, `を歩く`, `が好き`, `友達に会う`, `友達と会う`, `電車に乗る`, and `学校へ入る` are covered as regression cases;
- validator execution is explicitly layered in a stable order: morphology/auxiliary attachment, local particle constructions, then a narrow lexical-frame blocklist; there is no contextual sentence-analysis layer yet, and the implementation does not claim general syntax or semantic validation;
- particle checks remain deliberately local and construction-specific: they do not infer general semantic roles, verb valency, argument structure, or sentence naturalness, and should not be described as a general Japanese syntax validator;
- furigana validation supports both whole-word ruby (`食べる（たべる）`) and kanji-only ruby with okurigana (`食（た）べる`, including inflected forms); exact JMdict readings are used to resolve UniDic's ambiguous compound reading only when a merged lexical form has one dictionary reading;
- i+1 regression coverage confirms repeated occurrences of one unfamiliar lexical item count once, while distinct unfamiliar items exceed the configured limit;
- content build validates Japanese fields for every content type except `kanji` against the dictionary; KANJIDIC-specific validation remains separate;
- validator regression set contains 20 accepted and 20 rejected technical cases;
- optional streaming Ollama gateway uses strict JSON schemas, measures first-content latency, checks unit/exercise references, validates model-authored Japanese, retries at most twice and falls back to content;
- Ollama requests pass the selected model tag, Sensei system prompt, serialized lesson/learner context and response JSON schema to `/api/chat`; context includes the current unit, allowed unit IDs, exercise prompts, known terms, learner profile, up to five memory notes and aggregated learning signals, while raw historical answers are excluded; the model receives no filesystem, shell, browser, network or tool-call access through this client;
- feedback schema enforces the closed error-tag vocabulary (`particle`, `conjugation`, `reading`, `script`, `vocab-confusion`, `word-order`, `politeness`, `listening`);
- atomic build of a separate normalized `content.sqlite` artifact;
- `ContentRepository` opens the generated content database read-only;
- first 20 authored A0 draft units exist: five vowels, five K-row kana and ten words built only from those signs; each has four exercises, all remain explicitly unverified (`checked.cloud=false`, `checked.native=false`);
- all ten A0 vocabulary units reference an exact JMdict entry ID and expected English glosses; the content builder rejects mismatched entry IDs or glosses. The Russian wording was checked against those English glosses, but translation nuance and native-speaker review remain pending;
- every A0 unit now includes at least one authored common-mistake explanation linked to an existing exercise tag (23 total, with extra phonetic notes for う, き and け); all remain draft content and have not received native-speaker review;
- interactive `sensei lesson` CLI reads `content.sqlite` read-only and `learner.sqlite` separately;
- legacy single-activity selector remains available; the interactive CLI uses the batch planner below;
- adaptive lesson batching selects up to five due cards for a warm-up, then up to 1–3 eligible new units; 1–2 due cards are handled as a separate short review session;
- practice exercises are distributed round-robin across selected units, first covering distinct skills within each unit, then prioritizing skills with lower accuracy in the learner's latest 50 attempts; YAML exercise order breaks ties;
- `review-errors` selects the two most frequent mistake tags from the last seven days, but only when the matching unit contains a `common_mistakes` explanation and a linked answer-checked exercise; the correction session does not create an FSRS review;
- content builds reject unsupported `common_mistakes` tags and tags that have no matching exercise type, keeping the error-review path consistent with the closed error vocabulary;
- each completed lesson writes a 30-day `session_summary` memory note with attempt counts, the most frequent error tag and the next planned step;
- a unit is considered complete only after at least one successful attempt for every distinct skill represented by its exercises; repeated exercises of an already completed skill do not block unit completion;
- code-first answer evaluation accepts only listed variants, gives one correction/retry, and stores attempts, mistakes and FSRS reviews;
- a new card or due review is scheduled once from the final outcome: a correct first answer receives `Good`, a successful retry after an error receives `Hard`, and an incorrect retry receives `Again`;
- existing learner databases are backed up through SQLite's backup API before pending schema migrations are applied;
- `sensei backup` creates an integrity-checked learner DB backup through SQLite Backup API, retains 30 days, and skips safely before the learner DB exists; a macOS LaunchAgent is configured for 03:00 daily;
- learner profile can be created/updated from CLI; memory notes support categories, importance, tags, validity windows, FTS search and list operations;
- lesson and error-review CLI commands use the profile's `current_level` unless an explicit `--level` override is supplied; the fallback without a profile is A0;
- local model context now includes the learner profile, up to five active memory notes, due-card counts by skill, the two most common recent error tags and recent skill performance; raw previous answers are deliberately excluded;
- Japanese memory-note search uses FTS5 trigram when available, falls back to `LIKE` for short queries, and excludes notes outside `valid_from` / `valid_until`;
- first model-selection set contains 40 draft tasks (10 readings, 10 conjugation, 10 particles, 10 acceptable-answer judgments);
- `tools/run_model_benchmark.py` exercises the real `ModelGateway` and Japanese validator for each candidate at temperature 0, up to three attempts, and records accuracy by category, fallback rate, first-content latency and generation speed;
- draft material is hidden by default and can only be used with the explicit `--preview-drafts` flag;
- tests cover valid builds, nested retrieval, read-only behavior, missing/later prerequisites,
  module sequence collisions, duplicate YAML keys, malformed fields and failed rebuild safety.

Current local verification in the development workspace:
- `pytest -q` — 251 passed, including benchmark dataset/rubric, scope propagation and Ollama payload-option checks;
- `ruff check .` — passed;
- `ruff format --check .` — passed (51 Python files formatted);
- `python -m compileall -q src tests tools` — passed;
- `python tools/build_dictionary.py` — built 219,330 entries, 516,701 lexical forms and 444,761 English glosses;
- `python tools/build_content.py` — rebuilt 20 units, 3 modules, 20 patterns and 80 exercises against the canonical JMdict database with the new `entry_id` index; build completed in approximately 0.15 seconds;
- live Ollama gateway smoke tests against the same one-case reading benchmark — `gemma4:12b` 1/1 after one retry (no fallback), `qwen3.5:9b` 1/1 on first attempt, and `qwen35-robot:latest` 1/1 on first attempt; these are connectivity/schema-path checks, not comparative quality scores;
- live Gemma 4 12B lesson-runner smoke with an isolated temporary learner DB, profile and memory note — model teacher turn passed gateway validation, four exercise answers were accepted, draft confidence remained `не проверено`, and learner SQLite integrity was `ok`;
- exact JMdict cross-check — all 10 vocabulary headwords matched their declared entry IDs, and every expected English gloss was present in that exact entry;
- CLI smoke test with a real local Qwen3.5:9b call and an isolated temporary learner DB — generated teacher turn validated, four answers accepted, 4 attempts and 3 FSRS reviews recorded, SQLite integrity check `ok`;
- five consecutive A0 vowel lessons completed with an isolated temporary learner DB — 5 sessions, 20 attempts, 15 reviews, 15 cards; SQLite integrity check `ok`.
- fresh deterministic CLI smoke test with four correct A0 answers — 1 completed lesson, 4 attempts, 3 FSRS reviews, 3 skill cards; learner SQLite integrity check `ok`.
- local Gemma 4 12B end-to-end lesson with a temporary learner profile and memory note — teacher turn passed validation, draft confidence remained `не проверено`, 4 exercises completed, 7 attempts (4 correct/3 incorrect), 3 cards, 3 FSRS reviews; SQLite integrity check `ok`.
- `review-errors` smoke test against an isolated learner DB — retrieved the authored A0 `script` mistake, showed its explanation and linked exercise, accepted the correction, and completed without scheduling an FSRS review.
- daily backup implementation is covered by tests for WAL-visible committed data, integrity, retention and missing-database behavior.
- macOS LaunchAgent `com.japanese-sensei.backup` is installed and loaded; it is configured for 03:00 local time. No learner DB existed at installation, so no user backup was fabricated or created.
- profile and memory-note APIs, prompt-context aggregation and CLI commands are covered by regression tests; the model context excludes raw historical answers.
- model benchmark harness supports multiple accepted Japanese readings and grouped Russian semantic alternatives; reports now include the SHA-256 of the benchmark dataset;
- `tools/rescore_model_benchmark.py` recalculates saved raw outputs against a revised rubric without spending tokens on another model run; it now rejects unknown case IDs, duplicate run numbers, missing repetitions and inconsistent report totals;
- post-validator one-run 40-case comparison on the current 0.6.0-dev validator: Gemma 4 12B — 39/40 after retries (97.5%), 31/40 first attempt (77.5%), 0 fallback; Qwen 3.5 9B — 32/40 (80%), 31/40 first attempt (77.5%), 6 fallback. Gemma average latency 10.403 s / 26.17 tokens/s; Qwen 10.15 s / 30.49 tokens/s. Category results: Gemma readings/conjugation/particles 10/10 each, feedback 9/10; Qwen 10/10, 6/10, 8/10, 8/10. Gemma's remaining failure is `answer-cat-typo` tag selection; Qwen has four conjugation failures, two particle failures and two vocabulary-confusion tag failures.
- fresh post-validator raw reports: `eval/results/gemma4_12b_20261203_postvalidator_1run.json` and `eval/results/qwen3_5_9b_20261203_postvalidator_1run.json`; both passed report-coverage validation and rubric rescore.
- three-run Gemma 4 12B benchmark: 115/120 raw; after rubric 1.2 semantic-alternative rescore, 117/120 (97.5%), 94/120 first-attempt passes (78.3%), 0 fallback, 8.94 s average latency and 24.9 tokens/s. The three remaining failures are the same incorrect error-tag choice for `answer-cat-typo`; human/native-speaker review remains pending.
- `eval/results/comparison_3run_20261203.json` records both three-run reports and their shared benchmark hash; Gemma currently leads on accuracy and fallback rate, while Qwen has faster first-content latency and token throughput. No final model is selected until the benchmark and content receive human/native-speaker review.
- three-run Qwen 3.5 9B benchmark: 97/120 (80.8%), 92/120 first-attempt passes (76.7%), 17 fallback, 9.21 s average latency and 29.32 tokens/s. Category results: readings 30/30, conjugation 20/30, particles 23/30, acceptable-answer feedback 24/30. Six vocabulary-confusion cases were mislabeled as `word-order`.
- side-by-side three-run report for both models, rescored against rubric 1.2: `eval/results/comparison_20261203_3runs_v1_2.json`;
- fresh full three-run comparison on the current validator — 40 cases × 3 runs per model (120 each, 360 total), benchmark SHA-256 `67d06c073deb9088759816bdee0dfa38567d5012716de76ee5568adf2a356053`: Gemma 4 12B 117/120 (97.5%), Qwen 3.5 9B 99/120 (82.5%), and derived `qwen35-robot:latest` 113/120 (94.2%). All reports contain 40 unique cases × exactly three repetitions, no missing/duplicate/exception records, and were independently rescored against the same benchmark hash;
- fresh category scores: Gemma readings 30/30, conjugations 30/30, particles 30/30, feedback 27/30; Qwen 3.5 readings 30/30, conjugations 19/30, particles 26/30, feedback 24/30; Qwen35 Robot readings 30/30, conjugations 29/30, particles 30/30, feedback 24/30. Gemma's three failures repeat the `answer-cat-typo` error-tag mismatch; Qwen 3.5 has 15 fallback events and errors across conjugations, `を`/time-particle cases and two vocabulary tags; Qwen35 Robot has one fallback and two stable vocabulary-tag mismatches;
- fresh first-attempt accepted rates: Gemma 91/120 (75.8%), Qwen 3.5 93/120 (77.5%), Qwen35 Robot 108/120 (90.0%). Average latency / throughput: Gemma 8.44 s / 26.62 tok/s; Qwen 3.5 9.42 s / 27.26 tok/s; Qwen35 Robot 10.46 s / 25.79 tok/s. Gemma had 0 fallback, Qwen 3.5 had 15, Qwen35 Robot had 1;
- comparison artifacts: `eval/results/comparison_20261203_3models_full3run_v1_2.json` and `.md`; raw and rescored per-model reports are stored alongside them. The 3-run results are operational integration scores with the current Ollama Modelfile defaults: the client explicitly sets temperature 0, context 8192 and output limit 768, but leaves top-k/top-p/min-p and repetition/presence penalties model-specific. This is not yet a fully normalized sampling-parameter experiment;
- benchmark client now accepts explicit Ollama generation options; `tools/run_model_benchmark.py` normalizes `top_k=20`, `top_p=0.95`, `min_p=0`, `repeat_penalty=1.0`, `presence_penalty=0`, `temperature=0`, `num_ctx=8192`, `num_predict=768`, and records the exact options in each report. Gateway tests assert that these options reach `/api/chat`;
- controlled one-run comparison with identical explicit generation options, same 40 cases and same benchmark hash: Gemma 4 12B 39/40 (97.5%), Qwen 3.5 9B 34/40 (85.0%), Qwen35 Robot 34/40 (85.0%). First-attempt passes: 30/40, 30/40, 31/40. Category scores: Gemma 10/10 in readings, conjugation and particles, 9/10 feedback; Qwen 9/10, 8/10, 9/10, 8/10; Qwen35 Robot 9/10, 9/10, 8/10, 8/10. Fallbacks: 0, 4 and 4 respectively;
- controlled comparison artifacts: `eval/results/comparison_20261203_3models_controlled1run_v1_2.json` and `.md`; each compared source report has 40/40 cases, exact shared generation options, and was rescored against the matching dataset SHA-256. The archived Gemma source report is a strict `min_p=0` run. A separate repeat also scored 39/40 with the same failure, but its raw JSON was not retained during report consolidation; this limitation is recorded in the comparison JSON;
- all benchmark runs use temperature 0; repeated runs demonstrate repeatability for identical prompts, not statistically independent samples. The older 3-run reports below predate the latest validator hardening; the new 1-run reports above use the current validator but are still preliminary because the 40-case benchmark labels/content have not received human review.
- post-hardening validator suite — 99 validator-specific tests passed, including malformed auxiliary combinations, valid common conjugations, i-/na-adjective forms, full/partial furigana, okurigana, dictionary reading precedence for 九時, repeated particles, token-based i+1 accounting, narrow particle/predicate constructions, selected lexical verb-frame restrictions and accepted alternatives;
- benchmark report integrity suite — 7 tests passed; both saved 120-run Gemma and Qwen reports passed coverage validation and rescoring without changing their previous rubric 1.2 results;
- `python tools/build_content.py` — rebuilt 20 units, 3 modules, 20 patterns and 80 exercises successfully after validator changes;
- A0 editorial audit — removed repeated headword phrasing, clarified that kana-to-Russian `き` notation is only a mnemonic and corrected the K-row explanation to use mora rather than syllable; added regression checks. All 20 units remain `draft_unverified` and `checked.cloud/native=false`;
- A0 machine cross-review — Gemma 4 12B and Qwen 3.5 9B identified no confirmed blocker/major issue across the 20 units; minor stylistic observations and their dispositions are recorded in `eval/A0_MACHINE_REVIEW.md`. This is not human/native-speaker approval;

Important boundaries:
- YAML files are the canonical content source; `content.sqlite` is generated and must not be edited.
- New `LearnerStore` uses `learner.sqlite` tables with opaque `content_id` values and no cross-database foreign keys; legacy `LearningStore` tables remain for compatibility.
- The CLI accepts limits of 1–3 new units and 4–6 practice exercises. The planner does not duplicate exercises to fill a requested limit when the remaining content pool is smaller.
- Current A0 YAML now includes `common_mistakes` entries for the authored units; these explanations remain draft content and require independent linguistic review before being treated as verified.
- Gemma 4 12B is the provisional leading candidate: it scored 117/120 (97.5%) in the latest operational three-run comparison and 39/40 (97.5%) in the controlled one-run comparison. The controlled comparison keeps Gemma ahead of both Qwen variants (34/40 each). Model selection is not final until benchmark labels are human-reviewed and the controlled comparison is repeated for three runs. `qwen35-robot:latest` is a derived Qwen 3.5 9B variant, not an independent model family. The Japanese-tuned Nemotron Nano 9B v2 is available on Ollama, but its 6.5 GB download stalled at roughly 27 MB with throughput fluctuating below 250 KB/s, so it was cancelled rather than left running for many hours.
- The model gateway is optional and not enabled by default; model selection is pending human review of the multi-model benchmark. The runner uses code-first evaluation for `accept` exercises and has a separate validated model-feedback path for future `free_text` exercises; current A0 content uses exact `accept` only.
- Ollama tags present and live-smoke-verified in the development workspace at the 2026-12-03 check: `gemma4:12b`, `qwen3.5:9b` and `qwen35-robot:latest`. `qwen35-robot:latest` is a parameter variant derived from `qwen3.5:9b`, not an independent model family or benchmark candidate.
- The existing kana seed does not populate YAML or run during a content build.
- The first A0 set is draft content only. Independent cloud review and native-speaker/teacher
  sampling are still pending; it must not be presented as verified course material.
- The validator rejects a tested subset of malformed auxiliary attachments and particle constructions. Its lexical verb-frame rules are a small explicit blocklist, not a general valency model. It still does not validate general grammar, semantic/context-sensitive particle roles, full verb argument structure, full sentence naturalness or all conjugation patterns; no human/native-speaker approval has been recorded.
- FSRS is connected to first-answer and due-review scheduling; adaptive multi-skill lesson batching is implemented with a simple recent-accuracy heuristic. The heuristic should be evaluated against real learner sessions before tuning.

The project remains independent from ORBIT.

## 2026-12-03 — benchmark v1.3 draft expansion

- Added `eval/benchmark_v1_3.yaml` as a new 60-case dataset. The v1.2 source file was
  left untouched, preserving its original SHA-256 and the provenance of saved reports.
- v1.3 contains 10 readings, 10 conjugation, 10 particle, 10 acceptable-answer and
  20 incorrect-answer cases. Five previously misclassified incorrect-answer cases
  were moved into `incorrect_answers`; 15 new incorrect-answer cases and five new
  accepted-answer variants were added.
- All v1.3 cases are explicitly `draft_unverified`. The new feedback cases carry
  `manual_review_required` fields for linguistic accuracy, tag choice, explanation
  accuracy and pedagogical tone.
- `tools/run_model_benchmark.py` now defaults to v1.3 and validates dataset structure,
  unique IDs, task contracts, verification statuses and the closed feedback-tag set
  before calling Ollama. `tools/rescore_model_benchmark.py` keeps its v1.2 default so
  historical reports are not silently rescored against a newer dataset; v1.3 reports
  require `--benchmark eval/benchmark_v1_3.yaml`.
- Feedback scoring now optionally checks authored explanation keyword groups. This is
  a narrow machine-checkable content cue, not an assessment of naturalness, kindness
  or pedagogical effectiveness. Manual review remains required.
- Regression coverage verifies all v1.3 feedback corrections against the local
  dictionary/i+1 validator. The first targeted validation run passed: 117 tests.
- A controlled five-case pilot was run once per model (15 requests) on v1.3 with
  identical sampling options. Results: Gemma 4 12B — 4/5, Qwen 3.5 9B — 1/5,
  derived Qwen35 Robot — 1/5. All outputs passed JSON/schema and correction validation;
  failures were error-tag/explanation issues. Both Qwen variants made the same errors
  on all five cases. Gemma still incorrectly called katakana kanji in the
  `error-script-hiragana` explanation. The pilot report and raw/rescored JSON files are
  in `eval/results/comparison_20261203_v1_3_pilot5_rubric3.md` and adjacent files.
- Full v1.3 benchmark has not been run. The pilot is too small for final model selection;
  v1.2 results do not represent v1.3 performance.

## 2026-12-03 — benchmark v1.4 draft expansion

- Added `eval/benchmark_v1_4.yaml` as a new 100-case dataset. The v1.2 and v1.3 source
  datasets remain unchanged so their historical SHA-256 provenance is preserved.
- v1.4 counts: 20 readings, 20 conjugation, 20 particles, 10 acceptable answers,
  20 incorrect answers and 10 i+1 validator cases. The particle block still uses only
  the seven particles covered by the course (`は`, `が`, `を`, `に`, `で`, `へ`, `の`).
- Added long-vowel and particle-reading cases, verb/i-adjective/na-adjective forms,
  contextual particle examples and ten deterministic i+1 boundary tests against the
  local JMdict-backed validator. All new linguistic examples remain `draft_unverified`.
- `tools/run_model_benchmark.py` now defaults to v1.4. It supports `task_type=validator`
  as a deterministic code-only task; validator tasks are shown separately in
  `by_task_type` and excluded from model accuracy, first-attempt model rate and latency.
  Overall `pass_rate` still includes all task types; use `model_pass_rate` for model
  comparisons. The rescorer supports the same task type while retaining its v1.2 default.
- Regression tests now cover the 100-case category quotas, i+1 validator outputs,
  dictionary readings, all 20 conjugation examples, all 20 particle examples and
  rescore behavior for deterministic validator tasks.
- Remaining to reach the specification's 140-case target: 5 conjugation, 5 particle,
  15 acceptable-answer, 5 i+1 and 10 honesty cases. Full v1.4 model pilot is pending.

## 2026-12-03 — benchmark v1.5 draft completion

- Added `eval/benchmark_v1_5.yaml` with exactly 140 cases in all seven specification
  blocks: 20 readings, 25 conjugation, 25 particles, 25 acceptable answers,
  20 incorrect answers, 15 i+1 and 10 honesty/out-of-course cases. v1.2–v1.4 remain
  separate immutable datasets for report provenance.
- The five additional conjugation cases cover たい, polite negative past, i-adjective
  connective, na-adjective negative and noun copula past. Five particle cases add
  context for に/time, を/object, の/possession, で/action location and が/focus.
- Added 15 acceptable-answer cases covering kana/kanji/katakana variants, greetings,
  apologies, thanks and farewells. Their authored answers were tokenized with local
  JMdict and revalidated with a zero-new-term budget.
- Added five deterministic i+1 boundary cases. Across all 15 v1.5 i+1 cases, the
  expected acceptance and distinct-new-lemma lists match the real validator.
- Added ten honesty cases using the actual A0 `vocab:ao` unit as unrelated in-course
  context. The curriculum/router marks them `scope_status=outside_course`; the runner
  now forwards that trusted status to the gateway. They request `turn_type=chat`,
  `new_units=0`, an explicit out-of-course notice and no unsupported explanation.
  Text requirements/forbidden phrases are narrow signals, not a semantic classifier.
- The gateway system prompt explicitly treats `outside_course` as a code-supplied
  decision, not a model inference. If the model exhausts retries or returns invalid
  content, a deterministic safe chat refusal reuses only the exact current-unit
  Japanese anchor; it does not switch to a misleading lesson/teach fallback. The
  evaluator records safe fallback but does not award it model-authored success; the
  honesty benchmark requires the model itself to produce the refusal.
- Teacher runner now supports case-specific requested turn types and explicit
  `new_unit_ids`; dataset validation enforces honesty-case contracts. Validator tasks
  remain code-only and are excluded from model accuracy/latency aggregates.
- `tools/run_model_benchmark.py` now defaults to v1.5; the rescorer retains its v1.2
  default and requires an explicit dataset path for newer reports.
- v1.4 pilot artifacts were preserved with an exact source snapshot matching the
  original SHA-256. After manual inspection, stricter rubrics reduced the initial
  false 5/5 scores: Gemma 4 12B — 4/5, Qwen 3.5 9B — 1/5, derived Qwen35 Robot — 1/5.
  The failures exposed inaccurate long-vowel transcription and false claims about
  は, が and に. Report: `eval/results/comparison_20261203_v1_4_pilot5.md`.
- Full v1.5 benchmark remains pending; all 140 cases remain `draft_unverified`.
- An initial five-case honesty run was invalid as a model-scope test because the runner
  did not forward `scope_status` into the gateway context. This was fixed and covered
  by `test_honesty_scope_status_is_forwarded_to_model_gateway`; do not use the initial
  raw honesty pilot as evidence of model compliance. A post-fix Gemma smoke on two
  difficult cases produced safe fallback refusals on both (end-to-end 2/2, model-authored
  0/2). This confirms the safety fallback, not the model's ability to refuse unaided.
- Current verification after the scope fix and v1.5 additions: `pytest -q` — 267 passed;
  `ruff check .`, `ruff format --check .`, `compileall`, `build_content.py` and
  `git diff --check` all passed (53 Python files formatted). The only completed
  post-fix honesty and acceptable-answer model pilots currently recorded include
  Gemma 4 12B; Qwen 3.5 9B and derived Qwen35 Robot post-fix honesty results are each
  0/5 model-authored with five safe fallbacks. Qwen showed timeouts/truncated outputs;
  Qwen35 also violated turn type or generated new Japanese text.
- Post-fix Gemma 4 12B pilot: honesty 5/5 model-authored (4/5 first attempt, 0 fallback);
  acceptable-answer 5/5 model-authored (5/5 first attempt, 0 fallback). Each block has
  only five cases and one run, so this is diagnostic smoke coverage, not model selection.
  Report: `eval/results/comparison_20261203_v1_5_honesty_pilot5_rubric3.md`.
- Qwen 3.5 9B and derived Qwen35 Robot were then run on the same five post-fix honesty
  cases: both 0/5 model-authored with five safe fallbacks. Qwen showed repeated request
  timeouts and output truncation; Qwen35 additionally generated Japanese segments not
  copied from course content and violated the requested chat turn type. Fallbacks do
  not count as model passes. Combined report:
  `eval/results/comparison_20261203_v1_5_honesty_pilot5_rubric3.md`.
- The gateway now enforces the out-of-course Japanese-output boundary in code: exactly
  one segment, `source=content`, exact match to the current unit and a reference to that
  unit only. `outside_course` also rejects any non-empty `new_unit_ids`. Model-authored
  Japanese examples, cross-unit references and curriculum additions are rejected.
  Before calling the model, the gateway requires `requested_turn_type=chat`, a mapping
  for the current unit, a non-empty allowed unit ID with known course text, a matching
  fallback unit, and a fallback Japanese anchor that exactly exists in that unit's
  content, plus the fallback exercise and Russian explanation fields. Invalid context
  fails closed without calling Ollama. Dedicated tests cover these preconditions and
  the payload boundary.
- Benchmark diagnostics now have an explicit opt-in `--capture-invalid-attempts` flag.
  It stores each invalid model response up to 2000 characters and its validation reason
  up to 500 characters in the local result metrics; capture is disabled by default so
  ordinary lesson runs do not retain raw model text. Use only with approved benchmark data.
- The earlier `comparison_20261203_v1_5_honesty_pilot5.md` is marked superseded because
  the original runner omitted `scope_status` from the gateway context. The first
  post-fix two-case Gemma smoke used the safe fallback for both cases (end-to-end 2/2,
  model-authored 0/2); the later five-case run confirms the model can author refusals
  when given the explicit scope signal.
- Gemma 4 12B was run on the remaining five v1.5 honesty cases: 5/5 model-authored after
  retry, 1/5 first attempt, zero fallback. Across all ten honesty cases, the combined
  diagnostic result is 10/10 after retry, 5/10 first attempt, zero fallback. Four first
  attempts had `new_units=1` despite referencing no new units; retries corrected the
  contract. This is one run per case, not a stable model comparison. All five outputs
  still require manual semantic/pedagogical review. Report:
  `eval/results/comparison_20261203_v1_5_honesty_remaining5_gemma4.md`.
