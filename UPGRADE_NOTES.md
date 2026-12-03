# Upgrade notes

## 0.6.0-dev — dictionary, validator and interactive lesson core

- Added a pinned JMdict-derived SQLite dictionary with source checksum verification,
  English glosses only, and EDRDG attribution/licence copies.
- Added Fugashi/UniDic Lite validation for dictionary forms, readings, furigana,
  token coverage and i+1; known kanji lemmas expand to the other spellings of the
  same JMdict entry, not to unrelated homophones.
- Added a strict optional Ollama JSON gateway for teacher turns and free-text feedback.
  Model-authored Japanese is validated in code; after at most two retries the system
  falls back to course content. Ollama responses stream internally to measure first
  content latency, while the CLI prints a complete validated turn.
- Added a separate learner store, deterministic lesson selection, code-first accepted
  answer checking, one correction/retry, and FSRS scheduling.
- Existing learner databases are backed up through SQLite's backup API before pending
  schema migrations. Japanese memory search uses FTS5 trigram and validity windows.
- Added the first 20 A0 draft units and an initial 40-case model benchmark; neither the
  course content nor benchmark expected values are considered natively approved.

## 0.5.0-dev — YAML content pipeline

- Added PyYAML as a runtime dependency for the offline content build tool.
- Added `src/japanese_sensei/content_builder.py` to validate unit YAML and compile a separate
  `content.sqlite` artifact. Module `level_rank` and `sequence` explicitly define programme
  order; no CEFR-to-JLPT equivalence is guessed by the builder.
- Added `src/japanese_sensei/content_reader.py` with read-only access to the built artifact.
- Added `tools/build_content.py` and the content-format guide at `content/SCHEMA.md`.
- Added tests for schema validation, cross-file prerequisites, atomic replacement and
  read-only access.
- Does not migrate or open the learner database. Existing learner schema and seed behavior
  remain unchanged.

Build from the project root:

```bash
python tools/build_content.py
```

Output defaults to `data/content.sqlite`. The YAML source directory defaults to
`content/levels`.
