# Live `sensei talk` regression transcript after Russian-slot safeguards — 2026-12-05

- Requested model: `qwen3.5:4b` via local Ollama.
- Seed: `3`.
- Learner utterances: `10` scripted inputs.
- Teacher turns: `11` (initial greeting plus ten responses).
- Learner DB: temporary `SENSEI_HOME`; removed after the run.
- Database checks before cleanup: schema v12, `integrity_check=ok`, zero foreign-key violations, 11 `dialog_turns`.
- Dictionary: existing sibling JMdict database, read-only.

## Scripted learner inputs

1. `わたしはが学生です。`
2. `не понимаю`
3. `2`
4. `давай упражнение`
5. `かおです。`
6. `что значит かお?`
7. `я слушаю`
8. `почему は и が разные?`
9. `спасибо`
10. `пока`

## Full terminal transcript

```text
RU> Темы на выбор: 1) Цвета и рисунок; 2) Цвета в природе; 3) Голос, слушание и чувства.
RU> Привет. Выбери тему «Цвета и рисунок» или назови другую из списка.
Ты> RU> Что ты хотел бы обсудить? Можно отвечать коротко.
Ты> RU> Скажи, что именно непонятно, и разберём это спокойно.
Ты> JA> あお (проверено машиной)
RU> Что ты хотел бы обсудить? Можно отвечать коротко.
Ты> JA> あお (проверено машиной)
RU> Давай потренируем один короткий пример.
Ты> RU> Что ты хотел бы обсудить? Можно отвечать коротко.
Ты> RU> Что ты хотел бы обсудить? Можно отвечать коротко.
Ты> JA> あお (проверено машиной)
RU> Что ты хотел бы обсудить? Можно отвечать коротко.
Ты> RU> Что ты хотел бы обсудить? Можно отвечать коротко.
Ты> JA> あお (проверено машиной)
RU> Что ты хотел бы обсудить? Можно отвечать коротко.
Ты> RU> На сегодня остановимся. В следующий раз продолжим с этой темы.
Сессия сохранена. Ходов учителя: 11.
```

## Results

- No Japanese draft text appeared. All four Japanese segments were `あお` from the machine-verified bank and carried the `(проверено машиной)` label.
- The BACKCHANNEL response to `не понимаю` was code-owned; it did not attempt a correction about particle `か`.
- WRAP_UP was code-owned; it made no unsupported mastery claim.
- Other Russian responses shown in the transcript were conservative question/fallback wording. The current CLI transcript does not expose per-slot protocol metrics, so the exact model fallback count is not claimed here.
- The learner utterance containing adjacent `は/が` did not result in a recast. The verified bank still has no phrase associated with `grammar:adjacent-wa-ga-particles`; Director safely abstained.
- The live transcript demonstrates safe output for this script, not naturalness or semantic quality of arbitrary Russian model slots.
