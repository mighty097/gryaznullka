# Backlog

## Шаблон записи

- Дата: YYYY-MM-DD
- Подсистема: <название>
- Строка: <одна конкретная задача или ограничение>
- Источник: <SPEC / roadmap / audit / тест / решение владельца>

## Открытые пункты

- Дата: 2026-12-05
- Подсистема: git/repository hygiene
- Строка: `tts-research-2026-12-04` находится на 46 коммитов впереди `main`; выборочный перенос TTS/teacher-файлов не выполнен, поскольку текущая рабочая сессия не должна выполнять merge/cherry-pick или публикацию без отдельного разрешения владельца. Видимость репозитория также меняет только владелец.
- Источник: AI_DEV_PROMPT_PLAN_2026-12-05.md, T0, шаг 1 и шаг 7; действующие ограничения владельца.

- Дата: 2026-12-05
- Подсистема: CI/lint
- Строка: CI lint/format/compile scope включает `src tests tools eval/behavior`; `eval/behavior/run_suite.py --dialogs 200 --seed 1` встроен в CI. `experiments/` остаётся вне lint/format CI.
- Источник: `.github/workflows/ci.yml`, AI_DEV_PROMPT_PLAN_2026-12-05.md, T0/T1.

- Дата: 2026-12-05
- Подсистема: teacher/protocol
- Строка: Исторический T1 live-замер: 7/100 fallback. Более поздний контрольный live-замер qwen3.5:4b: 5/100 fallback (5,0%), `hard_failure_rate = 0/100`, final JSON failures 0/100; ориентир ≤5% достигнут. Не ослаблять контракт. Новые замеры — только по явной задаче владельца или как обязательные ворота этапа.
- Источник: `eval/results/teacher_protocol_100_2026-12-05.json` (T1), `eval/results/teacher_protocol_100_stage1_2026-12-05.json` (контроль этапа 1).

- Дата: 2026-12-05
- Подсистема: teacher/russian-slot-semantics
- Строка: T4b устранил свободный повторяющийся ASK: общий вопрос теперь привязан к выбранной теме и выдаётся кодом; добавлены анти-повтор и ANSWER_QUESTION с marker-only фактами. В live Qwen 3.5 4B два прямых ответа прошли с первой попытки и без fallback. BACKCHANNEL/WRAP_UP в live всё ещё нарушают slot contract и переходят к безопасным fallback; EXPLAIN/PRAISE остаются отдельными свободными слотами и требуют самостоятельной оценки качества. Не ослаблять контракт.
- Источник: `eval/results/humor_samples_2026-12-05.md`, `src/japanese_sensei/teacher/protocol.py`, `tests/test_teacher_protocol.py`.

- Дата: 2026-12-05
- Подсистема: teacher/contextual-humor
- Строка: Контекстный юмор технически ограничен (окно, cooldown 8 ходов, 160 символов, одно предложение, русский язык, Japanese gate, exact-repeat guard, no fallback); 500 симуляций прошли. Но единственный юмор в live 20 получил от ансамбля низкие оценки уместности 1,33/5 и естественности 2,67/5 при необидности 5/5. Это не hard gate по заданию, но качество пока слабое. Улучшить grounded relevance и простоту формулировки; не форсировать генерацию и не повышать частоту.
- Источник: `eval/results/humor_samples_2026-12-05.md`, `content/teacher/humor_style.yaml`.

- Дата: 2026-12-05
- Подсистема: teacher/topic-coverage
- Строка: T3 реализует 12 тем, обеспеченных текущим machine-verified A0 банком; требование 25 тем не выполнено. Остальные 13 тем отложены: в `content/` нет словаря и фраз для транспорта, покупок, еды, повседневных действий, семьи, учёбы/работы, электроники и робототехники; A1-контента также нет. Не создавать темы с фиктивными unit IDs и не расширять Japanese bank без проверки.
- Источник: `content/teacher/topics.yaml`, `content/levels/a0/*.yaml`, T3 content sufficiency gate.

- Дата: 2026-12-05
- Подсистема: teacher/explanation-review
- Строка: T4c/T14a: 13 карточек `reviewed: machine` покрывают текущие A0–A1 ключевые пункты — は, が, は/が, を, に, で, の, も, か, です, ます, простую/вежливую формы и счётные слова. Каждый японский пример проходит gate; локальная проверка `tests/test_teacher_explanations.py` и live-artifact tests: 8 passed с JMdict, включая прямой gate-test для わたしは学生です。 Новые карточки не добавлены: отсутствующих безопасных пунктов в текущем списке BACKLOG не найдено. Независимая проверка преподавателем или носителем — необязательно, она не блокирует этап 1; статус `checked.native` без такой проверки не выставлять. Более тонкие контексты частиц и контрпримеры остаются в BACKLOG до появления источника и проверки.
- Источник: `content/teacher/explanations/*.yaml`, `tests/test_teacher_explanations.py`, `tests/test_teacher_live_artifacts.py`, результат T14a.

- Дата: 2026-12-05
- Подсистема: teacher/llm-naturalness
- Строка: T4c прошёл три обязательных фиксированных live-прогона и один дополнительный для четвёртого характера; fallback-доля 0/11, 1/11, 1/11 и 1/11. Часть ходов намеренно кодовая (recast, выдача/оценка упражнения, greeting), а свободные WRAP_UP иногда нарушают контракт и переходят к fallback. Отдельно улучшить естественность завершения и разнообразие BACKCHANNEL, не ослабляя проверку имён, японского текста и заявлений об освоении. Не превращать фатические реплики в новый план занятия.
- Источник: `eval/results/teacher_talk_live_10_t4c_*.md`, `src/japanese_sensei/teacher/protocol.py`.

- Дата: 2026-12-05
- Подсистема: roadmap/T5-scope
- Строка: T5 завершён: `sensei today`, read-only daily dashboard, трёхступенчатая лестница подсказок, короткий полный ответ `синий` как `correct`, действительно неполный `цвет` как `partial`, русская метка `unclassified`; полный suite 651 passed, 0 skipped. Вне объёма T5 остаются validator false-positive/false-negative; native review — необязательно.
- Источник: `AI_DEV_PROMPT_PLAN_2026-12-05.md` (Library), раздел T5; `IMPLEMENTATION_HANDOFF_2026-12-04_v2.md` (Library), разделы P1 — педагогика и узкие места.

