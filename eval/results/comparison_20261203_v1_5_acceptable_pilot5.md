# Sensei — v1.5 draft: пилот допустимых ответов

Дата: 2026-12-03 · 5 выбранных acceptable-answer кейсов × 1 прогон · 5 запросов.

Benchmark SHA-256: `399c61316ce6e0d739cc54c3b05dffbe47c045eea7a7a5cdbb9c60f3e618924c`.

## Сценарии

- `accepted-cat-hiragana` — ねこ
- `accepted-cat-katakana` — ネコ
- `accepted-daytime-greeting` — こんにちは
- `accepted-thanks-expanded` — どうもありがとうございます
- `accepted-goodnight-polite` — おやすみなさい

## Результат

| Модель | Пройдено | С первой попытки | Fallback | Среднее время |
|---|---:|---:|---:|---:|
| Gemma 4 12B | 5/5 (100%) | 5/5 (100%) | 0 | 9.86 с |

Во всех пяти случаях модель вернула `outcome=correct`, `tag=null` и пустой `corrected_ja`; fallback не потребовался. Это подтверждает только выбранные пять вариантов, а не все 25 acceptable-answer кейсов.

## Ограничения

- Один прогон на пяти кейсах — smoke test, не оценка общей точности.
- Проверялась только Gemma 4 12B; сравнение с Qwen не завершено.
- Все эталоны остаются `draft_unverified` и требуют проверки преподавателем/носителем.

## Артефакты

- `gemma4_12b_20261203_v1_5_acceptable_pilot5_timeout90.json`
- `gemma4_12b_20261203_v1_5_acceptable_pilot5_rescored.json`
