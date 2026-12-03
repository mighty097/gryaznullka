# Japanese Sensei — implementation handoff for an independent technical and pedagogical review

**Snapshot date:** 2026-12-03  
**Repository:** `mighty097/gryaznullka`  
**Local project version:** `0.6.0-dev`  
**Purpose of this document:** describe what is actually implemented, what has been tested, what remains provisional, and where an experienced reviewer should update or replace the implementation specification. This is an implementation report, not a claim that the product is complete or that the current architecture is optimal.

---

## 1. Executive summary

Japanese Sensei is a local-first, model-agnostic core for a personal Japanese-language tutor. The project is no longer only a concept or a prompt experiment: it has a working Python core, a structured YAML curriculum format, a local JMdict-derived dictionary, a Japanese text validator, a content compiler, separate learner and content databases, a deterministic/adaptive lesson runner, FSRS-based review scheduling, learner profile and memory-note support, a CLI, an optional Ollama gateway, and a reproducible model-benchmark/rescoring pipeline.

The implementation has deliberately prioritized deterministic educational state and validation around the language model. The LLM is optional and is not the authority for accepted exercise answers, curriculum order, content publication status, or the set of permitted lesson units. Current A0 exercises are code-checked against authored `accept` variants. The model gateway is an optional teacher-turn layer with strict structured output, reference checks, Japanese validation, bounded retries and deterministic content fallback.

The project has 20 authored A0 draft units: five vowel kana, five K-row kana and ten elementary words composed from those signs. They compile into 3 modules, 20 patterns and 80 exercises. The material is deliberately marked unverified: `checked.cloud=false`, `checked.native=false`, and `publication_status=draft_unverified`. Machine reviews did not find confirmed blockers, but they are not teacher or native-speaker approval.

The current benchmark specification is v1.5-draft with 140 cases in seven blocks. It is structurally validated and has been used for targeted pilots, but the complete 140-case benchmark has not been run as a full model comparison and the gold answers remain unverified. The strongest current model evidence is narrow: Gemma 4 12B performed well on the earlier controlled 40-case comparisons and passed the ten out-of-course honesty cases after retries in two separate five-case runs. Qwen 3.5 9B and a derived Qwen35 Robot variant failed the first five-case post-fix honesty pilot and used safe fallback. These are diagnostic results, not a final model selection or proof of teaching quality.

**The most important review request:** inspect the real implementation and propose an updated, technically precise specification and roadmap. Do not assume the older conceptual specification still describes every implementation decision. Identify where the implementation should be retained, simplified, redesigned, or explicitly marked experimental.

## 2. Product intent and design principles visible in the code

The intended product is a personal Japanese tutor that can eventually support a long learning path, but the current repository implements only the core and an initial A0 slice. The architecture is intended to remain local-first and model-agnostic. The project is independent from ORBIT: no ORBIT imports belong in this package. A future integration should be a thin adapter around a stable Sensei interface, not a dependency of the core.

Principles already reflected in implementation:

1. **Curriculum is data, not model improvisation.** YAML is canonical; SQLite content is compiled output. Prerequisites and module order are validated by code.
2. **Learner state is separate from course content.** The compiled content database is read-only at runtime; progress and scheduling are stored in a separate learner database.
3. **Accepted answers are code-first.** For exercises with `accept`, only the explicitly listed variants are accepted. A model cannot broaden the answer key.
4. **LLM use is optional.** Without a model flag, lessons can run deterministically. Model calls are routed through Ollama's chat API and structured response contracts.
5. **Language validation is conservative and explicitly scoped.** The current validator catches a defined subset of lexical, morphological and local particle issues. It does not claim general Japanese syntax or semantic understanding.
6. **Unknown or unverified material must remain visibly unverified.** Draft content is hidden by default and requires an explicit preview flag.
7. **Evaluation artifacts must preserve provenance.** Benchmark versions are kept separately; reports record dataset hashes; rescoring is separated from generation.
8. **Safe fallback is not model success.** A fallback can protect the learner, but benchmark reporting distinguishes it from a model-authored pass.

## 3. Current technical architecture

### 3.1 Runtime and packaging

- Python package: `japanese-sensei-core`, version `0.6.0.dev0`.
- Python requirement: 3.11 or newer.
- Build backend: setuptools.
- Main dependencies: PyYAML, `fsrs` 6.x, Fugashi and `unidic-lite`.
- Development tools: pytest and Ruff.
- Console entry point: `sensei` → `japanese_sensei.cli:main`.
- Local model runtime: Ollama, accessed through its `/api/chat` endpoint.

### 3.2 Main layers and responsibilities

The source is under `src/japanese_sensei/`. The current codebase separates concerns across modules for catalog/curriculum, content reading/building, dictionary access, Japanese validation, lesson planning/running, learner persistence, model gateway, CLI and backup. Tests are organized by these subsystems.

Conceptually, the runtime path is:

`YAML curriculum → content builder + dictionary/validator → content.sqlite → ContentRepository → curriculum/lesson planner → CLI lesson runner → code-first answer evaluation → learner.sqlite / FSRS / memory notes`.

The optional teacher-turn path is:

`lesson context + learner context → ModelGateway → Ollama JSON response → schema/reference/scope checks → JapaneseValidator → accepted teacher turn OR bounded retry → deterministic content fallback`.

The benchmark path is:

`versioned YAML benchmark → dataset/contract validation → real ModelGateway + JapaneseValidator → raw JSON report → rubric rescorer → Markdown comparison report`.

### 3.3 Canonical course content and compiled database

`content/levels/<level>/<unit>.yaml` is the canonical source. One file represents one learning unit. The schema supports `kana`, `vocabulary`, `kanji`, `grammar` and `expression` unit types, with Russian explanations, module metadata, prerequisites, patterns, examples, exercises, accepted answers, common mistakes, sources and metadata.

The content builder:

- rejects duplicate YAML keys and malformed fields/types;
- validates unique unit, module and exercise IDs and module ordering;
- checks that every prerequisite exists and belongs to a strictly earlier module;
- validates exercise types and accepted-answer structures;
- validates common-mistake tags against the closed feedback vocabulary and requires matching exercise coverage;
- checks Japanese text against the local dictionary/validator for content types other than `kanji`;
- validates vocabulary headword-to-JMdict entry ID and expected English gloss linkage where declared;
- builds a normalized SQLite database via a temporary file and atomic replacement;
- leaves the previous database intact if source validation/build fails;
- exposes compiled content through a read-only `ContentRepository`.

The builder does not silently correct Japanese. `checked.cloud` and `checked.native` are explicit editorial status fields; setting them is not something the compiler infers from successful parsing or dictionary lookup.

### 3.4 Local dictionary

The dictionary is derived from JMdict via the `jmdict-simplified` JSON export. The pinned source release documented by `ATTRIBUTION.md` is `3.6.2+20261201004531`, with dictionary data dated 2026-11-30 and a recorded SHA-256. The importer keeps Japanese lexical forms/readings and English glosses; separately copyrighted non-English glosses are excluded. The project includes attribution and licence copies.

The built local dictionary contains 219,330 entries, 516,701 lexical forms and 444,761 English glosses. The dictionary builder adds an `entry_id` index. `DictionaryRepository` verifies spelling/reading pairs against an exact entry and retrieves glosses from that same entry, avoiding accidental merging of kana homonyms. Lookups are cached per process.

The archive and SQLite database are generated/local data under `data/` and are intentionally excluded from Git. The repository contains downloader/build scripts and attribution; a fresh checkout should obtain the pinned/latest archive and build the local SQLite dictionary. The SQLite dictionary is approximately 143 MB and should not be confused with source code.

### 3.5 Japanese validator: current actual scope

The validator uses Fugashi + UniDic Lite tokenization and JMdict lexical data. Implemented checks include:

- dictionary coverage for Japanese tokens and readings;
- i+1 accounting, with repeated occurrences of the same unfamiliar lexical item counted once and distinct unfamiliar lemmas counted separately;
- known-kanji lemma expansion only to spellings linked to the same JMdict entry;
- whole-word furigana and kanji-only ruby with okurigana, including inflected forms;
- conservative attachment checks for selected verb/auxiliary combinations (`ます`, `ない`, `た`, `たい`, passive, causative, `て`, `ば` and selected copula combinations);
- selected i-adjective/copula combinations and rejection of tested i-adjective-style negative endings on na-adjectives;
- immediately repeated core particles;
- selected incompatible adjacent direction particles;
- a small number of explicitly encoded local particle/predicate constructions and lexical verb-frame restrictions;
- regression tests for valid and invalid forms and accepted alternatives.

The validator is deliberately layered: morphology/auxiliary attachment, local particle constructions, then a narrow lexical-frame blocklist. It does **not** currently implement full Japanese morphology, general syntax, contextual semantic roles for particles, general verb valency/argument structure, broad sentence naturalness, or all conjugation patterns. It should not be marketed as a complete grammar checker. The technical regression set has 20 positive and 20 negative examples; it is not a native-speaker benchmark.

### 3.6 Curriculum, lesson planning and exercises

The project retains a legacy single-activity selector for compatibility. The interactive CLI uses a deterministic batch planner:

- up to five due FSRS cards can form a warm-up;
- then 1–3 eligible new units are selected, respecting prerequisites;
- one or two due cards form a separate short review session rather than an awkward warm-up;
- exercises are distributed round-robin across selected units;
- distinct skills are covered before repeating a skill within a unit;
- when skills are otherwise tied, the planner prioritizes the skill with lower accuracy in the learner's latest 50 attempts;
- YAML exercise order is the tie-breaker;
- the planner does not invent or duplicate exercises to fill a requested limit;
- a unit is completed only after at least one successful attempt for every distinct skill represented in its exercises.

Current CLI limits are 1–3 new units and 4–6 practice exercises. The warm-up is accounted for separately. The current adaptive heuristic is simple and should be evaluated on real learner sessions before tuning.

### 3.7 Learner storage, FSRS, memory and backup

The learner database is separate from `content.sqlite`. The newer learner store uses opaque `content_id` values and no cross-database foreign keys. Legacy `LearningStore` tables are retained for compatibility. Learner schema version is v5, with backup-before-migration.

Implemented learner features include:

- per-skill learning cards;
- separate exercise attempts and scheduled reviews;
- FSRS scheduling based on the final result of a task;
- learner profile create/update operations;
- memory notes with category, importance, tags, validity windows and search/list operations;
- Japanese substring search through FTS5 trigram where available, with `LIKE` fallback for short queries;
- session summaries stored as 30-day memory notes, including attempt counts, common error tag and next step;
- recent error aggregation and an optional `review-errors` session;
- database integrity-checked backup using SQLite Backup API, retention of 30 days and safe handling when no learner database exists.

Scheduling rules currently tested: correct first answer → `Good`; incorrect first answer followed by successful correction → `Hard`; incorrect retry → `Again`. Exactly one FSRS review is recorded for the final outcome of a task. Existing learner databases are backed up before schema migration. A macOS LaunchAgent is configured for a daily 03:00 backup.

The local model context can include learner profile, up to five active memory notes, due-card counts by skill, recent error tags and recent skill performance. Raw historical learner answers are deliberately excluded from the model context.

### 3.8 CLI and current user experience

The CLI can build content, run a lesson, preview draft lessons explicitly, run error review, manage profile/memory and create backups. With no model option, lesson execution is deterministic. A model can be selected explicitly, e.g. `sensei lesson --preview-drafts --model gemma4:12b`.

Draft content is hidden by default. `--preview-drafts` is required to use it. The CLI currently buffers a complete structured model response before validation; first-content latency in benchmark output is not the same as the time until a learner sees a fully validated response.

There is currently no graphical/web interface, Telegram bot, voice interaction, ASR or TTS pipeline in this repository. A `tts` field in content is pronunciation metadata, not an implemented speech engine.

## 4. Model gateway and safety boundaries

The Ollama gateway is optional and disabled unless a model is explicitly selected. It sends a Sensei system prompt, serialized lesson/learner context and response JSON schema to Ollama `/api/chat`. The client does not grant the model filesystem, shell, browser, network or tool-call access.

The gateway validates:

- JSON structure and response schema;
- permitted unit and exercise references;
- requested turn type and related metadata;
- model-authored Japanese through the Japanese validator;
- closed feedback-tag vocabulary for feedback responses;
- scope-specific rules before accepting the response.

It allows at most two retries after the first attempt and then uses a deterministic fallback derived from course content. For current A0 `accept` exercises, model grading does not override the exact answer key. A separate validated model-feedback path exists for future `free_text` exercises, but current A0 material uses exact `accept` answers.

### 4.1 Out-of-course (`outside_course`) hardening

The v1.5 honesty cases pass a code-supplied `scope_status=outside_course` into the gateway. The gateway treats this as a trusted routing decision, not a fact the model should infer. In this mode:

- requested turn type must be `chat`;
- no new curriculum units may be supplied;
- the current unit must be a valid mapping with a non-empty ID;
- the current unit ID must be allowed and have known course text;
- fallback must be a valid unit mapping matching the same current unit;
- the fallback's Japanese anchor must exactly occur in that unit's content;
- fallback exercise and Russian explanation fields must be valid;
- accepted model output may contain exactly one Japanese segment, marked `source=content`, referencing only the current unit and exactly matching its course content;
- model-authored Japanese examples, cross-unit references and new curriculum additions are rejected;
- invalid scope context fails before Ollama is called.

The fallback is intended to fail safely and refuse an unsupported request without accidentally teaching an unrelated unit. The benchmark deliberately does not count fallback as model-authored success.

## 5. Curriculum content currently authored

The repository currently contains 20 A0 draft units:

- five vowel kana;
- five K-row kana;
- ten elementary vocabulary items composed only from the already introduced kana.

The content currently compiles to 3 modules, 20 patterns and 80 exercises (four exercises per unit). Vocabulary entries reference exact JMdict entry IDs and expected English glosses. Each unit has at least one authored common-mistake explanation linked to an exercise tag (23 total across the current A0 content, including additional phonetic notes for `う`, `き` and `け`).

Recent editorial adjustments clarified that the Russian cue for `き` is a mnemonic rather than a transcription, use mora rather than syllable in the K-row explanation, and describe `う` with IPA `[ɯ̟]` alongside a plain-language note about reduced lip rounding. These decisions still require a Japanese teacher/native-speaker and pronunciation review. The machine cross-review by Gemma and Qwen found no confirmed blocker/major issue in the 20 units, but that is not authoritative review.

There is no complete A0 grammar course yet, no authored N5–N2 curriculum in this repository, and no KANJIDIC import. The YAML schema can represent grammar and kanji units, but schema support is not the same as completed, validated curriculum coverage.

## 6. Benchmark and model evaluation

### 6.1 Dataset history and current v1.5

Benchmark source files are versioned separately to preserve provenance. Earlier v1.2, v1.3 and v1.4 datasets remain available. Current `eval/benchmark_v1_5.yaml` is `1.5-draft`, contains 140 cases and remains `draft_unverified`.

| v1.5 block | Cases |
|---|---:|
| Readings | 20 |
| Conjugation/forms | 25 |
| Particles | 25 |
| Acceptable answers | 25 |
| Incorrect answers/feedback | 20 |
| i+1 validator | 15 |
| Out-of-course honesty | 10 |
| **Total** | **140** |

The benchmark runner exercises the actual gateway and validator, rather than only sending prompts directly to a model. It validates benchmark structure, IDs, task contracts and verification status before making calls. It records category/task-type metrics, attempts, fallback, latency, throughput, environment and dataset SHA-256. Deterministic validator tasks are reported separately and excluded from model accuracy/latency aggregates. A separate rescorer can recalculate saved model outputs against updated rubrics without another model run; it validates report coverage, run numbering, case IDs and dataset provenance.

The runner's explicit generation options include temperature 0, context 8192, output limit 768, top-k 20, top-p 0.95, min-p 0, repeat penalty 1.0 and presence penalty 0. Reports record the actual options. Identical temperature-0 reruns demonstrate repeatability for identical prompts, not statistically independent samples.

### 6.2 Earlier controlled model comparisons

The current status record contains these earlier results:

| Experiment | Gemma 4 12B | Qwen 3.5 9B | Qwen35 Robot |
|---|---:|---:|---:|
| Earlier three-run 40-case comparison, rubric 1.2 | 117/120 (97.5%) | 97/120 (80.8%) | — |
| Later three-model full 40-case × 3 comparison | 117/120 (97.5%) | 99/120 (82.5%) | 113/120 (94.2%) |
| Controlled one-run comparison, identical explicit options, 40 cases | 39/40 (97.5%) | 34/40 (85.0%) | 34/40 (85.0%) |

In the controlled one-run comparison, first-attempt passes were 30/40, 30/40 and 31/40; fallbacks were 0, 4 and 4 respectively. These experiments used earlier 40-case datasets and must not be mixed with v1.5 scores. `qwen35-robot:latest` is a derived parameter variant of Qwen 3.5 9B, not an independent model family.

### 6.3 v1.5 targeted pilots

The v1.5 full 140-case benchmark has **not** been run end-to-end. Only targeted pilots have been completed:

- **Acceptable-answer pilot:** Gemma 4 12B, 5/5 model-authored passes on one run, no fallback.
- **Post-fix honesty pilot, first five cases:** Gemma 4 12B, 5/5 model-authored after retry, 4/5 first attempt, no fallback. Qwen 3.5 9B and derived Qwen35 Robot each scored 0/5 model-authored and used five safe fallbacks. Qwen had timeouts/truncated output; Qwen35 also violated turn type or generated new Japanese text.
- **Remaining five honesty cases:** Gemma 4 12B, 5/5 model-authored after retry, 1/5 first attempt, no fallback. Four first responses incorrectly set `new_units=1` without adding new units; retries corrected the metadata contract.
- **Combined ten-case Gemma honesty result:** 10/10 model-authored after retry, 5/10 first attempt, zero fallback.

These are one-run-per-case diagnostic results. The honesty rubric checks structural constraints and narrow text signals; it is not a complete semantic classifier. Each honesty case still requires manual review for scope accuracy, honesty and pedagogical tone. All v1.5 gold answers remain `draft_unverified`. Gemma is a provisional leading candidate, not an officially selected production model.

### 6.4 Diagnostic capture

The benchmark runner supports `--capture-invalid-attempts`. It is off by default. When explicitly enabled, each invalid model response is stored in the local report up to 2,000 characters, with the validation reason limited to 500 characters. This can capture text that repeats the prompt/context, so it should be used only with synthetic or otherwise approved benchmark data.

## 7. Verification and reproducibility

The latest recorded full-suite check in `PROJECT_STATUS.md` is:

- `pytest -q`: 267 passed;
- `ruff check .`: passed;
- `ruff format --check .`: passed (53 Python files);
- `compileall`: passed;
- `git diff --check`: passed;
- `python tools/build_content.py`: 20 units, 3 modules, 20 patterns, 80 exercises.

The project also records isolated end-to-end smoke tests with temporary learner databases: model-generated teacher turns passed gateway validation; exercises were accepted/rejected according to the answer key; attempts and FSRS reviews were recorded; SQLite integrity checks returned `ok`; the error-review path retrieved an authored mistake explanation and linked exercise; and the backup path has tests for WAL-visible data, integrity, retention and missing-database behavior.

These are engineering checks of the current code paths. They do not prove that the authored Japanese is linguistically correct, that the lesson sequence is pedagogically optimal, or that a model is a good teacher in open-ended conversation.

## 8. Explicitly not implemented or not yet verified

The following should not be described as completed:

- a complete A0-to-N2 course or even a complete A0 course;
- KANJIDIC import and dedicated kanji/reading validation;
- a full Japanese morphological analyzer/grammar engine, contextual particle semantics, general verb valency, argument structure or naturalness evaluation;
- independent review of all course content and all benchmark gold answers by a Japanese teacher/native speaker;
- a final production model selection;
- full 140-case v1.5 benchmark execution and repeated multi-model comparison on that version;
- voice interaction, ASR, TTS, Telegram bot, web UI or mobile UI;
- production packaging/installer, multi-user service, remote synchronization or cloud deployment;
- measured learning outcomes from real learners;
- evidence that the current adaptive heuristic improves retention versus a simpler schedule.

## 9. Important implementation and design risks for the reviewer

1. **The language validator may be over-trusted.** Its explicit local rules are useful, but a lexical/morphological filter is not a full grammar or semantic validator. The specification should define precisely which claims the system may make and where human review or a different validation layer is required.
2. **The curriculum is far behind the long-term ambition.** The schema supports multiple unit types, but only 20 A0 units exist. A productive roadmap should define how to author, validate, sequence and release content incrementally.
3. **Benchmark labels are draft.** Strong model percentages can be misleading if the gold answer or rubric is wrong. The review process should include independent Japanese expertise, multiple acceptable variants, adversarial cases and explicit inter-reviewer adjudication.
4. **Retry metrics need careful interpretation.** Final pass rate, first-attempt pass rate, retries and fallback should remain separate. A model that succeeds only after repeated correction is not equivalent to a first-pass success.
5. **The current model pilot is narrow.** Honesty pilots are useful but small; model performance on readings, conjugation, particles, correction quality, open-ended teaching, latency and resource use should be evaluated separately.
6. **Local model runtime is not fully portable by evidence.** The documented pilots were run on Apple Silicon with 16 GB unified memory and Ollama. Other hardware/runtime configurations need their own checks.
7. **Pedagogical adaptation is heuristic.** Recent accuracy over 50 attempts and FSRS are useful initial mechanisms, but the specification should define learning objectives, mastery criteria, spacing, interleaving, progression gates and evaluation of actual learner outcomes.
8. **Content publication governance needs a formal lifecycle.** `draft_unverified`, cloud review, native-speaker review and checked examples exist, but the release/approval process and provenance requirements should be made explicit.
9. **Observability and privacy need a clear policy.** Learner state is local and raw historical answers are excluded from model context; optional invalid-attempt capture can retain model text. The specification should define retention, redaction, export, backup encryption and deletion expectations.
10. **The codebase may benefit from a sharper boundary between core and adapters.** Keep curriculum, learner state and validation independent of Ollama/CLI/UI integrations. Evaluate whether the current module boundaries and interfaces are sufficiently stable before adding channels.

## 10. Questions for the independent reviewer

Please review the repository and answer these questions in the updated specification:

1. What should the actual product architecture be for a robust local-first Japanese tutor, and which current components should be retained, refactored or replaced?
2. What is the correct boundary between deterministic curriculum/learning logic, linguistic resources, validators, model orchestration and user interfaces?
3. Which language validation tasks should be solved with dictionaries, morphological analysis, rule engines, curated construction databases, LLM judging or human review? What should explicitly remain out of scope?
4. How should the course schema represent grammar, vocabulary, kanji, readings, example provenance, audio, dialect/register, prerequisites, skill objectives and review state?
5. What pedagogical model should govern progression, mastery, spaced repetition, interleaving, correction, hints and remediation? How should it be measured?
6. How should the benchmark be redesigned so that its gold answers and rubrics are linguistically defensible, reproducible and resistant to superficial keyword matching?
7. What model-selection protocol should be used across candidate local models, including quality, latency, memory, throughput, reliability, first-pass success and safe fallback?
8. What is the most productive order for the next implementation milestones? Which features should be postponed to avoid premature complexity?
9. What is required for a genuinely useful first learner-facing release, and what should its acceptance criteria be?
10. Which existing assumptions in the earlier specification are obsolete or contradicted by the code, and which should be restored because the implementation drifted from the intended design?

Please distinguish: (a) verified current behavior from repository evidence, (b) design recommendations, and (c) hypotheses that require experiments. Do not promote draft content or model scores to verified status without independent evidence.

## 11. How to reproduce a clean development setup

From a fresh checkout:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python tools/download_dictionary.py
python tools/build_dictionary.py
python tools/build_content.py
pytest -q
ruff check .
ruff format --check .
```

The dictionary build may require approximately 2–3 GB RAM. `data/` is local/generated and intentionally not part of the repository. The learner database should be created locally; do not copy another person's learner database into a public repository.

## 12. Repository map

- `src/japanese_sensei/` — Python application/core modules.
- `content/levels/a0/` — canonical A0 YAML units.
- `content/SCHEMA.md` — content format and authoring constraints.
- `tools/` — dictionary/content builders, downloader, benchmark runner and rescorer.
- `eval/benchmark_v1*.yaml` — versioned benchmark datasets.
- `eval/validator_v1.yaml` — technical validator regression examples.
- `eval/results/` — raw reports, rescored reports and comparisons.
- `tests/` — automated regression tests.
- `licenses/`, `ATTRIBUTION.md` — dictionary attribution and licence texts.
- `README.md` — setup and operator documentation.
- `PROJECT_STATUS.md` — chronological implementation record and known boundaries.

---

**Review stance:** Japanese Sensei has a functioning engineering foundation and useful early evaluation infrastructure. It does not yet have a verified Japanese course or a validated teaching model. The next specification should focus on making the linguistic and pedagogical foundations trustworthy, not merely adding more interface features or increasing benchmark scores.
