# Project status

## Текущий продуктовый этап

2026-12-05: **Этап 0 → 1** — гигиена проекта и начало реализации текстового учителя.
Голосовая лаборатория остаётся исследовательским пакетом; TTS/ASR ещё не интегрированы
в пользовательский режим Japanese Sensei.

The canonical, current implementation status is maintained in [docs/STATUS.md](docs/STATUS.md).

The previous snapshot is preserved at [docs/archive/PROJECT_STATUS_2026-12-03.md](docs/archive/PROJECT_STATUS_2026-12-03.md) for historical benchmark and implementation context. Do not treat its test counts or schema versions as current.

The authoritative product specification is [docs/SPEC.md](docs/SPEC.md).

Latest local verification after content-ID preservation, content provenance hashing, SQLite restore-safety, literal memory-search, Ollama stream validation, tag-search merging, publication-gate regressions, CLI hardening, content-schema v3 compatibility, atomic learner grammar-progress transactions, and crash-safe serialized content/dictionary publication:
**522 passed, 0 skipped, 0 failed**. The latest targeted backup/restore, LaunchAgent,
CLI, model-gateway and source-only CI regression set passed **121 tests** before the
final source-only boundary adjustment; the final public staging command is recorded
in `PUBLICATION_NOTES.md`.
The current A0 build is 20 units / 3 modules / 20 patterns / 86 exercises. A
source-only snapshot has been published to https://github.com/mighty097/jap on
`main` at `1f91072643b9605bab41448734ebef3f46c038f6` (tree
`7a1b3bb1fcdae6e5d755c1e1ee3c3827b0e10ad1`). GitHub Actions run `47328615747`
passed on Python 3.11 and 3.12, including install, source-only tests, lint, compile
and whitespace checks. See local
`docs/STATUS.md` and `docs/TRACEABILITY_2026-12-04.md` for remaining reviews.
