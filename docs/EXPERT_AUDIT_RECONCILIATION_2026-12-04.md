# Сверка независимого экспертного аудита D-1—D-18

**Дата сверки:** 2026-12-04.  
**Источник находок:** Library-файл `IMPLEMENTATION_HANDOFF_2026-12-04.md` (документ озаглавлен «Japanese Sensei — независимый аудит и план продолжения»). Локальный файл с точным именем `EXPERT_AUDIT_2026-12-04.md` в репозитории не обнаружен; D-1—D-18 сверены по восстановленному Library-источнику. Аудит проверял опубликованный снимок `0fda8c0`; он не является доказательством состояния текущего локального дерева.  
**Нормативный источник требований продукта:** [`SPEC.md`](SPEC.md). Экспертные рекомендации не заменяют исходную спецификацию.

Статусы используются строго из согласованного набора: `исправлено`, `исправлено частично`, `подтверждено и требует исправления`, `не воспроизводится`, `рекомендация`.

## Сводка

**Дополнение по технической надёжности (2026-12-04):** в отдельном integration pass
проверены границы публикации content/JMdict SQLite и WAL reader/writer. Это не меняет
статусы D-13/D-15 и не закрывает внешние блокировки D-17/D-18. Подтверждённые дефекты,
исправления и тестовые доказательства записаны в `docs/STATUS.md` и
`docs/TRACEABILITY_2026-12-04.md`.

| Пункт | Статус | Ключевое доказательство | Остаточный риск |
|---|---|---|---|
| D-1 | исправлено | Катакана чтения сравниваются после общей нормализации; 10 положительных и 3 отрицательных eval-кейса | Ещё не доказана полнота по всем заимствованиям и смешанным текстам |
| D-2 | исправлено частично | Общий compound fallback, exact JMdict entry identity, 8 реальных слов и homograph regression | Нет универсального контекстного resolver; чтение может остаться `reading_unverified` |
| D-3 | исправлено частично | 17 стабильных grammar IDs; `grammar:noun-copula-desu` связан с `vocab:kao`, его curriculum pattern `かおです。` и двумя grammar exercises; builder сохраняет grammar ID в compiled `content_patterns`; runner/store/engine grammar-card flow; attempt/review/FSRS/mastery projection and multi-skill introduction are transaction-atomic, with SQLite rollback regressions | Остальные grammar IDs пока не связаны с A0; нет полного parser и независимой лингвистической сертификации |
| D-4 | исправлено | `JapaneseValidator.tts` не выдаёт чтение UniDic как TTS; голосовой слой отсутствует | ASR/TTS pipeline не реализован |
| D-5 | рекомендация | A0 не содержит kanji units; KANJIDIC2 и его условия отдельно описаны | Импорт потребуется до первой канji-единицы |
| D-6 | исправлено частично | Подсказка/раскрытие, отложенный retry после других заданий, assisted-state carry-forward | Retry и FSRS rating semantics ещё требуют педагогической калибровки; deferred Hard записывается отдельным событием |
| D-7 | исправлено | Mastery зависит от независимых spaced reviews, а не одного урока | Порог — инженерная политика, требует проверки на реальном удержании |
| D-8 | исправлено частично | Least-used rotation и запрет fallback на unscheduled copy/choice | Мало независимых вариантов на skill |
| D-9 | исправлено частично | Пересмотр всех 20 units; 86 exercises имеют явные eligibility flags; все десять vocabulary units разделяют свободный meaning recall и японское письмо на независимые cards; четыре lexical units получили второй контекстный production variant; grammar exercises используют отдельные cards | Шесть units пока имеют один lexical production variant; нет true listening/speaking; quality/content teacher review outstanding |
| D-10 | исправлено частично | Structured accept, exact variants, partial, Hepburn fixes и регрессии | Не покрыты все системы романизации и контекстные исключения |
| D-11 | исправлено | Точный `common_mistakes.match`; неизвестный ответ — `unclassified` | Разнообразие диагностических тегов зависит от будущего контента |
| D-12 | исправлено частично | `duration_ms`; Again/Good/Hard/Easy rules and exact 3000 ms boundary test | Easy threshold is heuristic and not individually calibrated; initial Again plus deferred Hard produce two history events |
| D-13 | исправлено | Due warm-up объединяется с новой темой, ограничен 1–5 карточками; один путь `plan_lesson`; `EXPLAIN QUERY PLAN` подтверждает composite index `idx_cards_due_enabled` | Масштабная нагрузка реального курса ещё не измерялась; воспроизводимый дефект не остаётся |
| D-14 | исправлено | EOF/Ctrl-C, `/выход`, `не знаю`, status/init/build CLI paths | GUI отсутствует и не входит в эту реализацию |
| D-15 | исправлено | Общий resolver, macOS Application Support для новых установок, сохранение существующих project-local data без автоматического переноса, `SENSEI_HOME` override |
| D-16 | исправлено | SQLite Backup API, integrity validation, restore safety copy, минимум 7 последних | Копии на том же диске; старые sidecars требуют отдельной уборки; offsite backup не автоматизирован |
| D-17 | исправлено частично | CI закрепляет uv 0.13.10, Python 3.11/3.12, `uv.lock` и setuptools 84.2.1; зависимости устанавливаются отдельно, editable build использует locked backend без isolation; checksum-pinned JMdict build, skip guard, Ruff, compileall и реальные PR/push diff ranges покрыты regression tests | Hosted CI не запускался, Git remote отсутствует; точный offline sync не завершился на Python 3.11/3.12 из-за отсутствующих cached wheels `fugashi==1.5.2` |
| D-18 | исправлено частично | Personal launchd path вынесен в `.plist.in`; XML escaping для installation-specific paths проверяется regression; `ATTRIBUTION.md` и schema разделяют code, original curriculum и JMdict-derived data; происхождение JSON export уточнено | `LicenseRef-Proprietary` без root `LICENSE`/условий; лицензия original curriculum не выбрана; русские gloss formulations опираются на English glosses и требуют юридической оценки адаптации/ShareAlike. Решения владельца не принимались |

## Детали по пунктам

### D-1 — катакана и JMdict readings

**Исходная находка.** UniDic reading переводился в хирагану, а чтение JMdict для заимствований оставалось катаканой; например, `ペン` сравнивался как `ぺん` против `ペン`, из-за чего валидатор отклонял корректные фразы.

**Фактическое состояние и изменение.** Допустимые чтения JMdict нормализуются тем же преобразованием перед сравнением. В `eval/validator_v1.yaml` есть 10 положительных катакана-кейсов и 3 отрицательных.

**Доказательства.** `src/japanese_sensei/japanese_validator.py`, `tests/test_validator_eval.py`, `tests/test_dictionary.py`, `eval/validator_v1.yaml`; текущий полный pytest suite прошёл.

**Критерий приёмки.** Корректные katakana loans принимаются с проверяемым чтением; неверные spelling/reading пары отклоняются; сборка YAML с катаканой проходит локальный JMdict validator.

**Остаточный риск.** Набор кейсов не доказывает покрытие всех заимствований, смешанной письменности и контекстных чтений.

### D-2 — compound readings и омографы

**Исходная находка.** UniDic разбирал `日本人` как составные морфемы и давал чтение, не совпадающее с чтениями JMdict цельной записи; это приводило к ложному `reading_mismatch`.

**Фактическое состояние и изменение.** Вместо allowlist для одного слова применяется ограниченный data-driven fallback только для merged multi-morpheme token: точная JMdict-форма должна иметь ровно один entry ID и одну gloss. Лексема принимается, но reading остаётся непроверенным. Для омографов с несколькими entry IDs fallback запрещён. Добавлены реальные регрессии для `日本人`, `中国人`, `外国人`, `今日`, `明日`, `大人`, `一人`, `二人`.

**Доказательства.** `japanese_validator.py`, `dictionary.py`, `tests/test_dictionary.py`, `tests/test_validator_eval.py`; targeted dictionary/validator tests прошли, все восемь слов проверяются с локальным JMdict.

**Критерий приёмки.** Не отклонять составное слово только из-за analyzer disagreement при единственной точной записи; не применять fallback к омографам; не передавать неподтверждённое чтение в TTS.

**Остаточный риск.** Универсальный контекстный resolver чтения и разбор чтения по отдельным кандзи не реализованы. `reading_unverified` — осознанная неопределённость, а не подтверждённое чтение.

### D-3 — грамматические ошибки и границы валидатора

**Исходная находка.** В экспертной выборке из 49 предложений ряд некорректных конструкций принимался без предупреждения; в том числе частицы с `行く`/`住む`/`勉強する`, i-прилагательные, `の` перед глаголом и временная согласованность. При этом часть примеров контекстно зависима, поэтому механически отклонять все случаи нельзя.

**Фактическое состояние и изменение.** `content/grammar/catalog.yaml` содержит 17 стабильных `grammar:*` IDs: supported patterns, known errors и context-sensitive patterns. Единственная конструкция, обоснованная текущим A0 содержанием, — `grammar:noun-copula-desu`; она связана с `vocab:kao`, curriculum pattern `かおです。` и двумя упражнениями `recognize`/`write`. Остальные записи каталога объявлены N5 и/или являются известными локальными ошибками/контекстно-зависимыми случаями; у них нет авторского A0 curriculum. YAML pattern несёт `grammar_pattern_id`; builder проверяет, что grammar ID принадлежит supported pattern этой unit, требует curriculum example и exercises для всех required skills, а compiled `content_patterns` и reader сохраняют связь. Lesson runner вводит pattern при начале unit и пишет попытки на отдельные grammar-keyed cards; lesson engine возвращает due grammar card только к упражнению с тем же grammar ID. Состояние `introduced` фиксирует первое предъявление; практика — append-only attempts/reviews с hint/reveal telemetry; learner store переводит skill в `mastered` только после успешного самостоятельного spaced FSRS evidence на grammar card. Эта запись теперь атомарна с attempt/review/FSRS card update; прямой `record_review()` использует ту же projection, а введение всех required skills unit выполняется одной транзакцией. Fault-injection regressions подтверждают rollback без частично сохранённых attempts/reviews/cards/progress. Validator для `かおです。` различает `correct_unstudied` и `known_and_studied` по независимому grammar progress и требует все required skills. Семь context-sensitive примеров из аудита получают `insufficient_confidence`; `食べませんです。` с пунктуацией сохраняет known-error ID. Неизвестная конструкция без иных проблем остаётся `unclassified`; неоднозначность чтения/лексики — `insufficient_confidence`. Gateway отображает неопределённые статусы как «не проверено», а не как подтверждённую правильность.

**Доказательства.** `grammar_catalog.py`, `content/grammar/catalog.yaml`, `content/levels/a0/vocab-kao.yaml`, `content_builder.py` (pattern and exercise link validation; compiled column), `content_reader.py`, `japanese_validator.py`, `model_gateway.py`, `learner_store.py`, `lesson_engine.py`, `lesson_runner.py`, `tests/test_a0_content.py`, `tests/test_grammar_catalog.py`, `tests/test_learner_store.py`, `tests/test_lesson_runner.py`, `tests/test_learning_journey_integration.py`, `tests/test_validator_eval.py`. Regressions cover grammar exercise compilation, due-card routing, separate attempt/card identity, introduction persistence and rollback, attempt/review/FSRS/progress transaction rollback, direct review API mastery, grammar mastery after spaced independent evidence, lexical-card isolation, validator status transitions, wrong answer/hint/deferred retry, restart and backup restore.

**Критерий приёмки.** Известные детерминированные ошибки получают стабильный ID; отсутствие ID не становится грамматической ошибкой; лексическая неопределённость остаётся отдельной; LLM не может изменить языковую классификацию. Для каждого curriculum-linked pattern builder проверяет реальную unit-связь и все required skills; learner store ведёт отдельные grammar cards и сохраняет состояния после restart.

**Остаточный риск.** Реальная A0 связь пока ограничена одной конструкцией и одним словарным unit; noun + `です` пример `かおです。` и его русский контекст требуют независимой проверки носителем/преподавателем. Остальные supported patterns не преподаются в A0. Парсер остаётся узким и не может доказать произвольную правильную неизвестную конструкцию; такие ответы остаются `unclassified`. Контекстные примеры аудита нельзя автоматически трактовать как универсальные языковые запреты.

### D-4 — TTS reading из UniDic

**Исходная находка.** Диагностическое чтение UniDic может быть неверным для контекста и омографов (`私`), поэтому его нельзя отдавать синтезатору.

**Фактическое состояние и изменение.** `JapaneseValidator.tts` не публикует диагностическое чтение как готовый TTS; `diagnostic_reading` остаётся диагностикой. Источник будущего озвучивания — авторское проверенное `tts` в контенте.

**Доказательства.** `japanese_validator.py`, `content_builder.py`, тесты dictionary/validator. ASR/TTS pipeline в проекте отсутствует.

**Критерий приёмки.** Непроверенное чтение не становится голосовым входом; TTS использует только контентные данные с редакционной проверкой.

**Остаточный риск.** Реального TTS/ASR и device-level тестов нет.

### D-5 — KANJIDIC и kanji units

**Исходная находка.** Сборщик и валидатор не обрабатывают `type: kanji` через отдельный KANJIDIC источник.

**Фактическое состояние и изменение.** Это не дефект текущего A0: 20 units состоят из kana и vocabulary, kanji units отсутствуют. KANJIDIC2 задокументирован как отдельный будущий read-only источник, не как замена JMdict.

**Доказательства.** `ATTRIBUTION.md`, `docs/STATUS.md`, `docs/TRACEABILITY_2026-12-04.md`; текущий A0 build 20/3/20/82.

**Критерий приёмки.** До первой kanji unit импортировать отдельную версионируемую KANJIDIC2 базу с проверкой полей и обновлений.

**Остаточный риск.** Импорт не реализован. EDRDG CC BY-SA 4.0, SKIP отдельные CC BY-NC-SA условия; не использовать поля/коды без проверки условий.

### D-6 — подсказки, раскрытие и отложенный retry

**Исходная находка.** Раннер показывал ответ и сразу просил повторить; копирование показанного ответа записывалось как самостоятельное освоение и FSRS success.

**Фактическое состояние и изменение.** Ошибка сначала приводит к подсказке без показа ответа; факт показа подсказки (`hint_level=1`) сохраняется и переносится на deferred retry. Раскрытие получает `hint_level=2`/`revealed`. Retry отложен после как минимум двух других primary exercises; due warm-up и deferred retries не искажают этот счётчик. Успешный retry после подсказки учитывается как assisted и не подтверждает самостоятельное освоение. Первичная ошибка создаёт FSRS `Again`, а успешный deferred retry создаёт отдельное FSRS `Hard` событие; это два события истории для одного упражнения, не mastery evidence. Если сессия заканчивается раньше двух primary exercises, pending count и `deferred_next=fsrs` сохраняются в session summary.

**Доказательства.** `lesson_runner.py`, `learner_store.py`, `lesson_engine.py`, `tests/test_lesson_runner.py`, `tests/test_cli.py`, `tests/test_learning_journey_integration.py`; tests assert hint carry-forward, `assisted_correct`, no `has_successful_exercise` credit after a hinted deferred retry, SQLite attempts/reviews and session summary.

**Критерий приёмки.** Не менее двух других primary exercises между ошибкой и retry; due warm-up не считается; FSRS history отражает Again и последующий Hard как отдельные answer events; assisted answer не даёт mastery; неисполненный pending retry явно записан в session summary.

**Остаточный риск.** Внутрисессионный deferred retrieval — не spaced repetition. Конкретный интервал retry и протокол подсказок нуждаются в педагогической проверке.

### D-7 — преждевременное завершение unit

**Исходная находка.** Несколько верных ответов в одной сессии позволяли перейти к следующему unit, хотя FSRS-карточка ещё находилась в Learning и удержание не было проверено.

**Фактическое состояние и изменение.** Mastery отделено от ознакомления и требует самостоятельного code-checked ответа, отсутствия hint/reveal и spaced FSRS evidence; один урок не завершает освоение.

**Доказательства.** `learner_store.py`, `lesson_engine.py`, `tests/test_learner_store.py`, `tests/test_lesson_engine.py`.

**Критерий приёмки.** Один урок и ответы с подсказкой/раскрытием не удовлетворяют mastery; прогресс подтверждается отложенными независимыми ответами.

**Остаточный риск.** Число повторений и интервал — инженерный порог, не доказанный персональными retention-данными.

### D-8 — однообразие FSRS review

**Исходная находка.** Для каждой карточки выбиралось первое упражнение подходящего skill, поэтому ученик мог запоминать конкретную пару prompt→answer.

**Фактическое состояние и изменение.** Среди schedule-eligible вариантов выбирается наименее использованный; при равенстве избегается последнее упражнение, выбор стабилен в рамках review session. Если у stale due-card нет schedule-eligible варианта, карточка пропускается; fallback на copy/choice запрещён.

**Доказательства.** `lesson_engine.py`, `learner_store.py`, `tests/test_lesson_engine.py`; тест проверяет повторный вызов в одной сессии, ротацию после review и отсутствие fallback на practice-only.

**Критерий приёмки.** Ни одно unscheduled упражнение не получает FSRS rating; при нескольких допустимых вариантах частота использования выравнивается.

**Остаточный риск.** В A0 мало независимых открытых вариантов на skill; алгоритм не может создать содержательное разнообразие без нового контента.

### D-9 — дублирование A0 упражнений

**Исходная находка.** Kana tasks дублировали один и тот же recall; `copy_kana` не показывал знак; vocabulary tasks спрашивали одно и то же распознавание; подсказка для `う` раскрывала ответ.

**Фактическое состояние и изменение.** Все 20 units и 86 exercises пересверены. У `copy_kana` знак присутствует в prompt; phonetic hint для `う` не попадает в ответную подсказку. Все десять vocabulary `choose_context` prompts переписаны в конкретные бытовые ситуации; часть distractors заменена на более правдоподобные семантические альтернативы. Свободные ответы `ja_to_ru` для всех десяти vocabulary units теперь явно размечены как `recall`: это открытое извлечение значения из памяти, а не распознавание по вариантам. `choose_context`/`choose_kana` остаются practice-only `recognize`; японская продукция использует отдельный `write` card. Интеграционный тест подтверждает разные `vocab:kao × recall`, `vocab:kao × write` и grammar-pattern cards; mastery не переносится между ними и сохраняется после restart/backup restore. Четыре vocabulary units (`え`, `かお`, `きく`, `うえ`) получили второй самостоятельный контекстный production prompt с точным ответом в кана; каждый использует существующую lexical `write` card, поэтому FSRS variant rotation не создаёт дублирующую карточку. Planner сначала покрывает разные `content_id × skill` cards, затем дополнительные варианты уже представленной карточки. `vocab:kao` сохраняет две grammar-specific задачи для `grammar:noun-copula-desu` с отдельными FSRS identities. Упражнения имеют явные skill, `mastery_eligible` и `schedule_eligible`; practice-only choice/copy не получают mastery и FSRS credit.

**Доказательства.** Все YAML в `content/levels/a0/`, `content/grammar/catalog.yaml`, `docs/A0_REVIEW_2026-12-04.md`, `tests/test_a0_content.py`, `tests/test_lesson_engine.py`, content builder tests; сборка A0 даёт 20 units, 3 modules, 20 content patterns, 86 exercises.

**Критерий приёмки.** Не повторять один prompt в разных ролях; skill и eligibility объявлены явно; practice-only не вытесняют самостоятельную практику и не создают карточки FSRS.

**Остаточный риск.** Второй production variant есть только у четырёх lexical units; шесть единиц имеют один открытый production-вариант. У каждого слова пока один meaning-recall cue; дополнительные recall variants не добавлены, если они лишь перефразируют перевод. True listening/speaking требуют audio/ASR/TTS runtime. Дополнительные prompts для `あい`, `あお`, `いえ`, `いけ`, `き` и `こえ` отложены из-за семантической неоднозначности. Качество distractors и grammar examples требует human review. Новые mastery variants нельзя добавлять ради количества.

### D-10 — нормализация, accept variants и Hepburn

**Исходная находка.** Нормализация отклоняла допустимые кавычки/варианты, частичные ответы и ромадзи; в контенте были противоречия между объяснением и accept.

**Фактическое состояние и изменение.** `accept` принимает строку или `{text, variants}`; канонический ответ остаётся первым, choice tasks не могут принимать скрытые ответы. `accept_partial` отдельный и не даёт mastery. Нормализация включает NFKC, casefold, `ё/е`, пробелы и типографику с ограниченным преобразованием гомоглифов. Hepburn исправлен для `matcha`, `konnichiwa`, `konbanwa`, `tch`, gemination, moraic n и macrons; тройное последовательное `n` отклоняется.

**Доказательства.** `content_builder.py`, `japanese_validator.py`, `lesson_runner.py`, `content/SCHEMA.md`, `tests/test_content_builder.py`, `tests/test_lesson_runner.py`.

**Критерий приёмки.** Принимаются только canonical/explicit variants и точные partial answers; невидимые choice aliases запрещены; неизвестная romanization не угадывается частично.

**Остаточный риск.** Hepburn не эквивалентен всем системам романизации; другие системы и нестандартные написания требуют явного authoring.

### D-11 — ложные error tags

**Исходная находка.** Тег выводился из типа упражнения, а не из фактического ответа; неизвестный `kind` молча становился `vocab-confusion`.

**Фактическое состояние и изменение.** `common_mistakes.match` сопоставляется с нормализованным ответом; неизвестное получает `unclassified`. Отчёт сохраняет фактический ответ ученика. Неизвестный kind не получает произвольную категорию.

**Доказательства.** `error_tags.py`, `content_builder.py`, `lesson_runner.py`, `tests/test_lesson_runner.py`, `tests/test_lesson_engine.py`.

**Критерий приёмки.** Тег выдаётся только при exact match; несопоставленный ответ остаётся `unclassified`.

**Остаточный риск.** Полнота диагностических категорий ограничена текущим контентом A0.

### D-12 — FSRS ratings и response time

**Исходная находка.** Использовались только Again/Good; `duration_ms` хранился в store, но раннер не передавал время ответа.

**Фактическое состояние и изменение.** Раннер передаёт `duration_ms`; hint/reveal/partial/incorrect учитываются отдельно; один первичный ответ создаёт не более одного FSRS review. Ошибка/partial дают Again; успешный отложенный retry — Hard; быстрый самостоятельный ответ на существующей due-card за ≤ 3000 ms — Easy; остальные правильные review и новые карточки — Good.

**Доказательства.** `lesson_runner.py`, `learner_store.py`, `tests/test_lesson_runner.py`, `tests/test_learner_store.py`, CLI/integration tests.

**Критерий приёмки.** Каждый FSRS review связан с одной deliberate answer event; assisted retry не дублирует rating; response time сохраняется и участвует только в ограниченном правиле Easy для существующей due-card.

**Остаточный риск.** Порог 3000 ms — инженерная эвристика, а не научно или персонально откалиброванный критерий лёгкости. Нужна проверка на реальных сессиях; Easy не назначается новой карточке только из-за быстрой печати.

### D-13 — перекрытие планировщика

**Исходная находка.** Небольшое число due cards блокировало новую тему; `next_activity` дублировал `plan_lesson`; due query имел большой limit.

**Фактическое состояние и изменение.** Due warm-up включается вместе с новым материалом и ограничен 1–5 карточками; `next_activity` использует тот же `plan_lesson`, а не дублирующий путь. Запрос due cards ограничен `LIMIT` и использует составной индекс `(schedule_enabled, due, id)`.

**Доказательства.** `lesson_engine.py`, `learner_store.py`, `tests/test_lesson_engine.py`, `tests/test_cli.py`, `tests/test_learner_store.py`; изолированный `EXPLAIN QUERY PLAN` возвращает `SEARCH cards USING INDEX idx_cards_due_enabled (schedule_enabled=? AND due<?)`.

**Критерий приёмки.** Небольшое число due cards не отнимает весь урок; один путь планирования.

**Остаточный риск.** Масштабный benchmark на истории реального курса не проводился. Однако исходный дефект блокирования нового материала не воспроизводится, warm-up ограничен, а SQLite использует целевой индекс; отдельного подтверждённого дефекта для исправления не осталось.

### D-14 — EOF/Ctrl-C и CLI workflow

**Исходная находка.** EOF/Ctrl-C давали traceback; отсутствовали команды «не знаю», exit, status и единый build.

**Фактическое состояние и изменение.** Обрабатываются EOF/Ctrl-C, `/выход`, `не знаю`; доступны `sensei status`, `sensei init`, `sensei build`; прерванная сессия закрывается без traceback. Дополнительно CLI теперь перехватывает ошибки открытия повреждённой learner DB, невозможные filesystem paths и сбой запуска build subprocess, возвращая код 2 и короткое сообщение вместо traceback. Повторный `init` проверен как идемпотентный.

**Доказательства.** `cli.py`, `lesson_runner.py`, `tests/test_cli.py`; текущие regression tests покрывают corrupt DB, invalid data path, subprocess startup failure, first/repeat init и CLI no-model lesson EOF.

**Критерий приёмки.** Ctrl-D/Ctrl-C завершают сессию штатно, сохраняют завершение сессии и не создают ложную попытку.

**Остаточный риск.** Поддерживается CLI; полноценного GUI нет.

### D-15 — стабильный data path

**Исходная находка.** Относительные пути могли создать разные learner databases при запуске из разных working directories.

**Фактическое состояние и изменение.** Общий `default_data_dir()` resolver не зависит от cwd. Новая macOS установка использует `~/Library/Application Support/Japanese Sensei`; если в project `data/` уже есть learner/content DB, собранный JMdict или backups, resolver сохраняет legacy project path без автоматического переноса. На других платформах остаётся project `data/`; `SENSEI_HOME` и явные CLI paths имеют приоритет. Относительный `SENSEI_HOME` разрешается от корня проекта, а не cwd. CLI дополнительно запрещает открывать один файл одновременно как content/learner DB (и dictionary DB при включённой модели).

**Доказательства.** `cli.py`, CLI tests, `README.md`.

**Критерий приёмки.** Одинаковый каталог данных используется из разных cwd; override явно работает.

**Остаточный риск.** Автоматическая или интерактивная миграция legacy project data в Application Support намеренно не реализована; владелец должен выполнить её отдельно после backup и проверки restore. Deployment packaging ещё не решён.

### D-16 — backup retention и restore

**Исходная находка.** Удаление только по возрасту могло оставить одну копию после долгого offline периода; не учитывался минимум последних копий.

**Фактическое состояние и изменение.** SQLite Backup API, `integrity_check` и `foreign_key_check`, safety backup перед restore, атомарное восстановление и retention минимум семи последних копий; учитываются migration `.bak`. Restore дополнительно отказывается заменять destination, если после закрытия своего соединения остаются `-wal`, `-shm` или `-journal` sidecars. Это предотвращает привязку старого WAL к новому main DB после `os.replace`; orphaned sidecars при отсутствующем main DB также блокируют restore.

**Доказательства.** `backup.py`, `database.py`, `tests/test_backup.py`, `tests/test_store.py`; regression tests воспроизводят активный destination WAL, orphaned sidecars и FK violation при `integrity_check=ok`; end-to-end journey проверяет restore на временной базе. Все семь существующих `data/backups/*.sqlite` ранее прошли read-only integrity check; в этом этапе они не изменялись.

**Критерий приёмки.** Backup включает committed WAL; restore проверяет целостность и сохраняет текущую базу отдельно; после долгого offline остаётся минимум семь архивов.

**Остаточный риск.** Копии находятся на том же диске; внешняя/offsite копия не автоматизирована. В реальном `data/backups` остались старые временные sidecars; они не удалялись. Restore требует закрыть все процессы/соединения с learner DB и повторить команду после отказа.

### D-17 — тесты без словаря

**Исходная находка.** Без JMdict тесты давали 166 passed + 101 skipped, что могло создать ложное впечатление полноценной проверки.

**Фактическое состояние и изменение.** CI закрепляет `uv 0.13.10`, использует frozen `uv.lock`, Python 3.11/3.12 и точный build backend `setuptools 84.2.1`. Сначала выполняется `uv sync --frozen --extra dev --no-install-project`, затем `uv pip install --no-build-isolation --no-deps -e .`. Публичный snapshot не содержит course YAML, grammar catalogue, eval assets или локальную JMdict DB, поэтому workflow запускает source-only suite без сетевой загрузки словаря и без сборки курса. Pytest plugin завершает CI с кодом 1 при любом skip; пять data-dependent modules исключены, а три grammar-catalogue-dependent integration cases явно deselect-ятся. Ruff, `compileall -q src tests tools` и diff-check выполняются после тестов. Добавлены regression tests для workflow и lock/build backend.

**Доказательства.** `.github/workflows/ci.yml`, `pyproject.toml`, `uv.lock`, `tools/pytest_no_skips.py`, `tests/test_ci_workflow.py`; последний локальный suite: 522 passed, 0 skipped, 0 failed. Точный source-only workflow command был запущен на отдельном staging tree без course YAML, `eval/`, `data/` и `docs/`: 324 passed, 3 deselected, 0 skipped. `uv lock --check`, Ruff, format, compileall, `pip check` и diff-check прошли. Точный offline sync не завершился: cache не содержит platform-specific arm64 wheel `fugashi==1.5.2`, который запрашивает uv на Python 3.11/3.12; hosted workflow ожидает фактического запуска после публикации.

**Критерий приёмки.** Dictionary-dependent проверки не пропускаются молча; CI обязан собрать словарь до pytest.

**Остаточный риск.** Первый hosted run `47328045212` остановился на исходных trailing spaces в upstream EDRDG licence HTML; этот файл сохранён byte-for-byte и исключён только из whitespace diff check. Повторный run `47328615747` успешно завершился на Python 3.11 и 3.12. Offline arm64 wheel limitation остаётся.

### D-18 — repository hygiene и licensing

**Исходная находка.** Личный абсолютный путь в launchd plist; нет `LICENSE` при `LicenseRef-Proprietary`; JMdict-derived glosses в YAML; спецификация отсутствовала в repo; документы дублировали/противоречили друг другу; предлагалось свернуть миграции и удалить старые модели.

**Фактическое состояние и изменение.** Личный путь заменён шаблоном `.plist.in` и renderer; XML escaping installation-specific paths для `&` и `<` остаётся покрыт regression. `docs/SPEC.md` сохранён как нормативная спецификация; старые миграции 1–8 не переписывались. `ATTRIBUTION.md` и `content/SCHEMA.md` теперь прямо разделяют project code, original educational content и JMdict-derived data. Официальная EDRDG страница подтверждает CC BY-SA 4.0 для японской/английской частей JMdict и производных данных, отдельное право компиляторов на другие языковые переводы, регулярное обновление и особые условия SKIP. `jmdict-simplified` README указывает, что конвертированные JMdict data остаются под EDRDG terms, тогда как converter source code и прочие файлы проекта лицензированы CC BY-SA 4.0; Sensei использует готовый JSON archive, а не копирует converter source code. Русские gloss formulations опираются на English glosses, поэтому вопрос адаптации/ShareAlike не решён техническим аудитом.

**Доказательства.** `launchd/`, `tools/render_launchd.py`, `docs/SPEC.md`, `docs/STATUS.md`, `docs/TRACEABILITY_2026-12-04.md`, `ATTRIBUTION.md`, `licenses/`, `pyproject.toml`.

**Критерий приёмки.** Нет личного абсолютного пути в versioned plist; нормативная спецификация сохранена в локальной рабочей копии; происхождение словарных данных атрибутировано; миграционная история пользователя сохраняется.

**Остаточный риск.** `pyproject.toml` содержит `LicenseRef-Proprietary`, но root `LICENSE` и условия предоставления прав отсутствуют; отдельная лицензия original curriculum не выбрана. `source.license` в YAML описывает ссылочный источник, а не все authored fields. Нужно решить, являются ли русские формулировки адаптацией English JMdict glosses и как применяются ShareAlike obligations. Это требует решения правообладателя и при необходимости квалифицированного юридического специалиста; лицензии не менялись и юридическое заключение не выдаётся.

## Финальные критерии для текущего этапа

- Полный локальный suite, повторённый после backup/restore, LaunchAgent, model-provenance и CI-boundary regressions: **522 passed, 0 skipped, 0 failed**.
- `ruff check .`, `ruff format --check .`, `compileall -q src tests tools`, `git diff --check` — прошли в финальном прогоне.
- A0 content build в `/tmp`: 20 units, 3 modules, 20 content patterns, 86 exercises; один A0 grammar pattern связан с двумя grammar-specific упражнениями, все десять vocabulary units имеют отдельные recall/write cards, четыре units имеют второй production variant.
- Реальная learner DB не изменена; code migrations до v11 применяются только при явном открытии БД приложением. Пользовательские хеши и schema details не публикуются.
- A0 и benchmark golds остаются `draft_unverified`; требуется независимая проверка преподавателем японского языка.
- Для передачи преподавателю создан локальный `docs/A0_TEACHER_REVIEW_PACKAGE_2026-12-04.md`; он не включён в публичный snapshot, поскольку содержит полный авторский учебный материал. Рецензия ещё не проведена.
- Не заявлять готовность N2, GUI, ASR/TTS, голосового pipeline или Telegram.

## Дополнительные локальные дефекты после reconciliation (2026-12-04)

- Ollama stream hardening: nested event shape, strict boolean `done`, empty/malformed stream, timeout and incomplete HTTP read regressions. Partial stream remains an error; no gateway architecture or model authority changed.
- Memory search: FTS title/content hits previously caused early return and hid tag-only matches. Both stores now merge literal tag matches with FTS hits; `LIKE` wildcard escaping remains covered.
- Content publication gate: builder validates the `publication_status` enum and rejects `published` unless every pattern has `checked.native=true`. This is a technical consistency gate, not proof of reviewer identity or actual review; structured reviewer provenance remains an open implementation detail.
- Current local verification: **522 passed, 0 skipped**; targeted backup/restore, LaunchAgent, CLI, model gateway and CI regressions **121 passed**; source-only public staging **324 passed, 3 deselected, 0 skipped**; Ruff, format, compileall, lock, diff and pip checks passed. A0 temporary build remains 20/3/20/86 with the existing content hash and one grammar mapping.
- These fixes do not alter D-13 or D-15 conclusions and do not reopen them. No new D-18 licensing conclusion was made. Offline full sync and hosted CI remain blocked as already documented.
