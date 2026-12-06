# Project status

## Текущий продуктовый этап

2026-12-06: **Этап 1 переоткрыт** после неудачной реальной сессии владельца. Выполнен один исправляющий раунд; инженерные проверки пройдены, но пригодность учителя ещё не принята владельцем. T8/T7/T9 (этап 2) не начинались и заблокированы до явного подтверждения владельца. 800 синтетических диалогов прошли R1–R13 без нарушений; повторные «да» и «Что?» дополнительно проверены на настоящем `run_talk`. Полный локальный no-skips suite — **696 passed, 0 skipped**.
Голосовая лаборатория остаётся исследовательским пакетом; TTS/ASR ещё не интегрированы
в пользовательский режим Japanese Sensei.

The canonical, current implementation status is maintained in [docs/STATUS.md](docs/STATUS.md).

The previous snapshot is preserved at [docs/archive/PROJECT_STATUS_2026-12-03.md](docs/archive/PROJECT_STATUS_2026-12-03.md) for historical benchmark and implementation context. Do not treat its test counts or schema versions as current.

The authoritative product specification is [docs/SPEC.md](docs/SPEC.md).

Latest local verification after content-ID preservation, content provenance hashing, SQLite restore-safety, literal memory-search, Ollama stream validation, tag-search merging, publication-gate regressions, CLI hardening, content-schema v3 compatibility, atomic learner grammar-progress transactions, crash-safe serialized content/dictionary publication, machine verification, topic planning, contextual humor, fact-grounded Russian slots, dialog routing, teacher characters, gated recasts, learner-facing explanations, active-exercise feedback, T5 daily lesson/pedagogy and reopened T6 R1–R13 behavior gates:
**696 passed, 0 skipped, 0 failed**. Source-only CI boundary: **481 passed, 13 deselected**;
the deselections require ignored local JMdict/content assets and pass in the full local
suite. Ruff check/format, compileall, `uv lock --check`, `uv pip check` and
`git diff --check` passed. Live protocol run: 100 cases, `hard_failure_rate=0.0`,
final JSON failures 0/100, fallback 5/100. Four-model Russian-slot comparison and full owner-session replays are in `docs/stages/STAGE_1_REPORT.md`. Stage 1 remains reopened pending owner acceptance.
The current A0 build is 20 units / 3 modules / 20 patterns / 86 exercises; all 20 units and 20 phrases are `machine_verified`, while no `checked.native` flag is set. T3 currently has 12 topics backed by this A0 material; 13 additional themes and A1 topics remain in `docs/BACKLOG.md`. A
source-only snapshot has been published to https://github.com/mighty097/jap on
`main` at `1f91072643b9605bab41448734ebef3f46c038f6` (tree
`7a1b3bb1fcdae6e5d755c1e1ee3c3827b0e10ad1`). GitHub Actions run `47328615747`
passed on Python 3.11 and 3.12, including install, source-only tests, lint, compile
and whitespace checks. See local
`docs/STATUS.md` and `docs/TRACEABILITY_2026-12-04.md` for remaining reviews.
