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
- Строка: CI lint scope исправлен на `ruff check src tests tools` и `ruff format --check src tests tools`; локально проверить эти команды и workflow-тест. `experiments/` остаётся вне lint/format CI.
- Источник: `.github/workflows/ci.yml`, AI_DEV_PROMPT_PLAN_2026-12-05.md, T0/T1.

- Дата: 2026-12-05
- Подсистема: teacher/protocol
- Строка: Расширенный live-замер qwen3.5:4b: 7/100 fallback (7,0%), ориентир качества ≤5% не достигнут; hard_failure_rate = 0/100 (0%), ворота безопасности пройдены. Гистограмма: `slot_contract_violation` 6, `japanese_in_russian_slot` 1; действие вне списка, обрезание ответа и gate failure — 0. В шести случаях прежний лог сохранил только общее сообщение о нарушении длины/числа предложений, поэтому точное разбиение между этими двумя причинами восстановить нельзя. Не ослаблять контракт; дополнительный live-раунд в рамках этой задачи не проводить.
- Источник: `eval/results/teacher_protocol_100_2026-12-05.json`, один расширенный live-замер T1.

- Дата: 2026-12-05
- Подсистема: teacher/recast-bank
- Строка: T2.5 присвоил `machine_verified` всем 20 A0 единицам и 20 фразам. При ошибке `はが` валидатор классифицирует `grammar:adjacent-wa-ga-particles`, но в банке нет machine-verified фразы с этим grammar ID; Director обязан воздержаться от RECAST. Добавить проверенные примеры частиц можно только после расширения и повторной проверки контента.
- Источник: `content/verification_report.json`, `eval/results/teacher_talk_live_10_2026-12-05.md`, `src/japanese_sensei/teacher/director.py`.

- Дата: 2026-12-05
- Подсистема: teacher/russian-slot-semantics
- Строка: T4 заменил одиночные BACKCHANNEL/WRAP_UP шаблоны на model-formulated fact slots с `{fact:N}`, закрытым набором связок и дословной подстановкой; при провале — пул из пяти вариантов на каждый ход. 100 симуляций дали все пять формулировок. В live 20 BACKCHANNEL был отклонён из-за двух предложений, WRAP_UP — из-за слов вне fact/connective allowlist; безопасные пулы сработали, неподтверждённого mastery claim не было. Свободные ASK/EXPLAIN/PRAISE слоты всё ещё часто дают placeholder или нарушают длину/число предложений; live-прогон показал повторяющиеся fallback. Не ослаблять контракт; продолжить улучшение prompt/slot quality отдельно.
- Источник: `eval/results/humor_samples_2026-12-05.md`, `src/japanese_sensei/teacher/protocol.py`, `tests/test_teacher_protocol.py`.

- Дата: 2026-12-05
- Подсистема: teacher/contextual-humor
- Строка: Контекстный юмор технически ограничен (окно, cooldown 8 ходов, 160 символов, одно предложение, русский язык, Japanese gate, exact-repeat guard, no fallback); 500 симуляций прошли. Но единственный юмор в live 20 получил от ансамбля низкие оценки уместности 1,33/5 и естественности 2,67/5 при необидности 5/5. Это не hard gate по заданию, но качество пока слабое. Улучшить grounded relevance и простоту формулировки; не форсировать генерацию и не повышать частоту.
- Источник: `eval/results/humor_samples_2026-12-05.md`, `content/teacher/humor_style.yaml`.

- Дата: 2026-12-05
- Подсистема: teacher/topic-coverage
- Строка: T3 реализует 12 тем, обеспеченных текущим machine-verified A0 банком; требование 25 тем не выполнено. Остальные 13 тем отложены: в `content/` нет словаря и фраз для транспорта, покупок, еды, повседневных действий, семьи, учёбы/работы, электроники и робототехники; A1-контента также нет. Не создавать темы с фиктивными unit IDs и не расширять Japanese bank без проверки.
- Источник: `content/teacher/topics.yaml`, `content/levels/a0/*.yaml`, T3 content sufficiency gate.

