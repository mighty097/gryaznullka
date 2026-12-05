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
- Строка: После исходного live-дефекта протокол отклоняет `teacher_reply` как точный placeholder и как префикс с продолжением; BACKCHANNEL и WRAP_UP переведены на code-owned русский шаблон, чтобы не допускать выдуманных коррекций после «не понимаю» и неподтверждённых claims об освоении. Повторный live-прогон не воспроизвёл эти два дефекта, но все прочие русские ходы в нём были консервативными шаблонами; CLI пока не сохраняет per-slot причины fallback. Семантические галлюцинации в свободных слотах ASK/EXPLAIN/PRAISE/JOKE остаются открытым риском — нужен кодовый policy/grounding, не ослабление Japanese gate.
- Источник: `eval/results/teacher_talk_live_10_2026-12-05.md`, `eval/results/teacher_talk_live_10_postfix_2026-12-05.md`, `src/japanese_sensei/teacher/protocol.py`.

- Дата: 2026-12-05
- Подсистема: teacher/topic-coverage
- Строка: T3 реализует 12 тем, обеспеченных текущим machine-verified A0 банком; требование 25 тем не выполнено. Остальные 13 тем отложены: в `content/` нет словаря и фраз для транспорта, покупок, еды, повседневных действий, семьи, учёбы/работы, электроники и робототехники; A1-контента также нет. Не создавать темы с фиктивными unit IDs и не расширять Japanese bank без проверки.
- Источник: `content/teacher/topics.yaml`, `content/levels/a0/*.yaml`, T3 content sufficiency gate.

