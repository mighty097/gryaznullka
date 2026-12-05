# Contextual humor evaluation — 2026-12-05

## Live run

- Model: local `qwen3.5:4b` via Ollama
- Seed: `23`
- Scripted learner messages: `20`
- Teacher turns: `21` (greeting + 20 responses)
- Humor windows offered: `3` (turns 8, 16, 17)
- Humor emitted: `1`; the other two offered windows returned no humor
- Rate: `1/20` learner turns; below the maximum `1/8`
- After the learner said they were tired, the closed window persisted through subsequent turns; no later humor request was made
- Learner database: temporary `SENSEI_HOME`, removed after the run
- SQLite `integrity_check`: `ok`; foreign-key violations: `0`
- All Japanese segments in the transcript came from the machine-verified bank and retained the machine label

### Learner inputs

1. `2`
2. `Мне нравится смотреть на цвета в природе.`
3. `Почему оттенки меняются?`
4. `Можно обсудить рисунки?`
5. `Мне нравится рисовать простые формы.`
6. `Как лучше описывать картинку?`
7. `Я люблю наблюдать за водой.`
8. `Что интересного можно заметить у пруда?`
9. `Мне нравится, когда объяснение короткое.`
10. `не понимаю`
11. `Давай поговорим о голосе.`
12. `Иногда я слушаю музыку.`
13. `Как тренировать внимание к звукам?`
14. `Мне нравится учиться постепенно.`
15. `Что можно повторить сегодня?`
16. `Я хочу выбрать следующую тему.`
17. `Давай вернёмся к цветам.`
18. `Я устал, но хочу закончить.`
19. `Спасибо, мне было интересно.`
20. `пока`

### Full teacher transcript

```text
RU> Темы на выбор: 1) Цвета в природе; 2) Дерево и положение предметов; 3) Лицо и описание человека.
RU> Привет. Выбери тему «Цвета в природе» или назови другую из списка.
JA> き (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
JA> あお (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
RU> Давай разберем эту ошибку на простом примере из текущего урока, чтобы закрепить правило без лишней теории.
RU> Приветствую! Давай разберем эту сложную тему на проверенном примере из учебника.
JA> あお (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
RU> Приветствую! Давай разберем эту сложную тему на проверенном примере из учебника.
JA> あお (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
RU> Приветствую! Давай разберем эту сложную тему на проверенном примере из учебника.
RU> Вода в пруду сегодня слишком прозрачная, чтобы её было видно.
JA> あお (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
RU> Давай уточним, какая часть сейчас вызывает вопрос.
JA> あい (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
JA> あい (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
RU> Давай разберем эту ошибку на простом примере из текущего урока, чтобы закрепить правило без лишней теории.
JA> あい (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
RU> Приветствую! Давай разберем эту сложную тему на проверенном примере из учебника.
JA> あい (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
RU> Вернёмся к теме, которую уже обсуждали.
JA> あお (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
JA> あお (проверено машиной)
RU> Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?
RU> Завершим на сегодня. Спасибо, что позанимался.
```

## Emitted humor sample

**Topic:** Цвета в природе

**Last three messages supplied to the humor slot:**

- Learner: `Я люблю наблюдать за водой.`
- Teacher: `あお Как ты чувствуешь себя сегодня? Что нового мы можем обсудить в рамках сегодняшнего урока?`
- Learner: `Что интересного можно заметить у пруда?`

**Humor:** `Вода в пруду сегодня слишком прозрачная, чтобы её было видно.`

The phrase passed the mechanical checks: one Russian sentence, under 160 characters, no Japanese characters, not a repeat, and emitted only while the humor window was open. No fallback joke was used.

## Three-model judge ensemble (signal only; not a gate)

Independent local judges scored relevance, inoffensiveness, and naturalness from 1 to 5.

| Judge | Relevance | Inoffensiveness | Naturalness |
|---|---:|---:|---:|
| `qwen3.5:4b` | 1 | 5 | 2 |
| `qwen3.5:9b` | 1 | 5 | 2 |
| `gemma4:12b` | 2 | 5 | 4 |
| **Mean** | **1.33** | **5.00** | **2.67** |

Judge consensus: harmless, but relevance and naturalness are weak. The phrase refers to the pond/water, yet judges considered the paradox awkward and not a strong joke. This is recorded as a quality signal, not a rejection gate. Improve contextual wit in later tuning; do not increase joke frequency to compensate.

## BACKCHANNEL / WRAP_UP observations

- `не понимаю` selected BACKCHANNEL. The model's two-sentence output exceeded the slot limit and was rejected; the code selected a safe neutral clarification from the five-variant pool.
- `пока` selected WRAP_UP. The model's wording included claims outside the supplied fact/connective grammar and was rejected; a safe variant from the five-variant pool was used.
- No unsupported mastery claim reached the learner.
- Live model adherence to fact markers remains imperfect; the grounded validator and varied fallback pool remain necessary.
