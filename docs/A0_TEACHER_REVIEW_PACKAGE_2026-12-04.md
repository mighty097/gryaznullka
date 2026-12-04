# Пакет независимой проверки A0 — Japanese Sensei

Дата сборки: 2026-12-04. Статус всего материала: `draft_unverified`.

## Назначение

Документ предназначен для независимого преподавателя японского языка. Он собран непосредственно из текущих A0 YAML-файлов и не является подтверждением языковой или педагогической корректности. Не менять `publication_status` на `published` до фиксации решений рецензента.

Проверять отдельно: (1) языковую корректность; (2) естественность контекста; (3) соответствие уровню A0 и последовательности; (4) точность допустимых ответов и границ принятия; (5) качество distractors; (6) самостоятельность навыка, который заявляет упражнение.

## Объём

- 20 units; три учебных модуля; ожидаемые 20 content patterns и 86 exercises.
- `recall`: самостоятельное извлечение значения без вариантов ответа.
- `recognize`: распознавание; задания с выбором вариантов остаются practice-only.
- `write`: самостоятельное построение японской записи; копирование не подтверждает mastery.
- `grammar:recognize` и `grammar:write` используют отдельный grammar content ID и не делят mastery с лексикой.

## Вопросы, требующие отдельного решения

1. `あい`: подтвердить выбранный базовый смысл «любовь/привязанность», его частотность и пригодность для раннего A0; предложить только естественный, однозначный контекст, если текущего недостаточно.
2. `あお`: подтвердить русскую границу «синий цвет»; отдельно указать, как объяснять 青 и 水色, не превращая контекстную вариативность в ложное правило.
3. `いえ` и `いいえ`: оценить риск смешения существительного «дом» и отрицательного ответа; проверить достаточность предупреждения в unit.
4. `いけ`: подтвердить базовый перевод «пруд» и естественность контекста с кои.
5. `え`: проверить, насколько слово подходит для значения «рисунок/картина» в приведённом контексте галереи; оценить, действительно ли второй production prompt проверяет другой контекст, а не повторяет перевод.
6. `き`: подтвердить выбранный смысл «дерево» (растение/дерево как материал) и не смешивать lexical unit с kana unit `き`.
7. `きく`: проверить перевод «слушать/слышать», переходность и контекст объявления на вокзале; не добавлять смысл «спрашивать» без отдельной программы.
8. `こえ`: подтвердить границу «голос» и «звук», естественность контекста с голосом друга.
9. `うえ`: проверить базовый перевод «верх/выше», различие именного и пространственного употребления и контекстные prompts.
10. `かおです。`: независимо оценить естественность и прагматику фразы, уместность опущенного субъекта, роль `です` и место этой конструкции в A0. До проверки не считать пример утверждённым.
11. `う`: подтвердить сохранённое описание `[ɯ̟]` и менее округлённые губы; не заменять утверждённую формулировку русским «у» без авторитетного основания.
12. `き`: проверить фонетическое объяснение японского /k/ перед /i/ для русскоязычного учащегося. Не упрощать его до русского мягкого `[кʲ]` без надёжного фонетического основания.
13. По всем kana units: проверить русские приближения гласных и рядов /k/, не трактуя кириллические подсказки как точную транскрипцию.
14. По всем distractors: определить, проверяют ли они реальную путаницу или слишком очевидны/несопоставимы; предложить замену только при наличии естественных альтернатив.
15. По четырём дополнительным production variants (`え`, `かお`, `きく`, `うえ`): подтвердить, что новый контекст действительно даёт независимую подсказку к тому же целевому слову и не требует ещё не изученной грамматики.

## Полный перечень единиц и упражнений

### kana:a — あ — Хирагана あ

- Тип: `kana`; уровень: `A0`; значение: Звук «а» (приблизительно)
- Объяснение: Знак あ передаёт звук, близкий к русскому «а». Это первый гласный знак ряда хираганы. Русская запись только приблизительная: ориентируйся на японское звучание из аудио, когда оно будет подключено.

#### `kana:a:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для звука «а».
- Accepted answers: `あ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:a:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: あ
- Prompt RU: Какой звук передаёт этот знак?
- Accepted answers: `а`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:a:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: あ
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `а`
- Choices: а; и; у
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:a:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: あ
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `あ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### kana:e — え — Хирагана え

- Тип: `kana`; уровень: `A0`; значение: Звук «э» (приблизительно)
- Объяснение: Знак え передаёт звук, близкий к русскому «э». Это четвёртый гласный знак ряда хираганы. Русская запись только приблизительная: ориентируйся на японское звучание из аудио, когда оно будет подключено.

#### `kana:e:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для звука «э».
- Accepted answers: `え`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:e:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: え
- Prompt RU: Какой звук передаёт этот знак?
- Accepted answers: `э`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:e:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: え
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `э`
- Choices: э; и; о
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:e:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: え
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `え`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### kana:i — い — Хирагана い

- Тип: `kana`; уровень: `A0`; значение: Звук «и» (приблизительно)
- Объяснение: Знак い передаёт звук, близкий к русскому «и». Это второй гласный знак ряда хираганы. Русская запись только приблизительная: ориентируйся на японское звучание из аудио, когда оно будет подключено.

#### `kana:i:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для звука «и».
- Accepted answers: `い`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:i:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: い
- Prompt RU: Какой звук передаёт этот знак?
- Accepted answers: `и`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:i:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: い
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `и`
- Choices: а; и; у
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:i:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: い
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `い`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### kana:ka — か — Хирагана か

- Тип: `kana`; уровень: `A0`; значение: Звук «ка» (приблизительно)
- Объяснение: Знак か передаёт сочетание согласного и гласного, приблизительно «ка». Не добавляй после него отдельный гласный звук: это один слоговой знак.
- Prerequisites: kana:a, kana:i, kana:u, kana:e, kana:o

#### `kana:ka:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для звука «ка».
- Accepted answers: `か`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ka:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: か
- Prompt RU: Какой звук передаёт этот знак?
- Accepted answers: `ка`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ka:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: か
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `ка`
- Choices: ка; ки; ку
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ka:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: か
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `か`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### kana:ke — け — Хирагана け

- Тип: `kana`; уровень: `A0`; значение: Сочетание /k/ + /e/ (приблизительно «кэ»)
- Объяснение: Знак け передаёт сочетание японского согласного /k/ и гласного /e/, приблизительно «кэ». Русская запись служит только подсказкой; это один слоговой знак.
- Prerequisites: kana:a, kana:i, kana:u, kana:e, kana:o

#### `kana:ke:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для сочетания /k/ + /e/ (приблизительно «кэ»).
- Accepted answers: `け`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ke:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: け
- Prompt RU: Как приблизительно передать сочетание /k/ + /e/ по-русски?
- Accepted answers: `кэ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ke:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: け
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `кэ`
- Choices: кэ; ки; ку
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ke:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: け
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `け`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### kana:ki — き — Хирагана き

- Тип: `kana`; уровень: `A0`; значение: Сочетание /k/ + /i/ (приблизительно «ки»)
- Объяснение: Знак き передаёт сочетание японского согласного /k/ и гласного /i/. Русское «ки» — только приблизительная подсказка к чтению; точную фонетическую формулировку нужно подтвердить по надёжному справочнику.
- Prerequisites: kana:a, kana:i, kana:u, kana:e, kana:o

#### `kana:ki:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для сочетания /k/ + /i/ (приблизительно «ки»).
- Accepted answers: `き`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ki:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: き
- Prompt RU: Какая русская запись служит условной подсказкой для き?
- Accepted answers: `ки`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ki:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: き
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `ки`
- Choices: ки; ка; ку
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ki:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: き
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `き`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### kana:ko — こ — Хирагана こ

- Тип: `kana`; уровень: `A0`; значение: Звук «ко» (приблизительно)
- Объяснение: Знак こ передаёт сочетание согласного и гласного, приблизительно «ко». Не добавляй после него отдельный гласный звук: это один слоговой знак.
- Prerequisites: kana:a, kana:i, kana:u, kana:e, kana:o

#### `kana:ko:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для звука «ко».
- Accepted answers: `こ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ko:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: こ
- Prompt RU: Какой звук передаёт этот знак?
- Accepted answers: `ко`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ko:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: こ
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `ко`
- Choices: ко; ку; ка
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ko:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: こ
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `こ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### kana:ku — く — Хирагана く

- Тип: `kana`; уровень: `A0`; значение: Звук «ку» (приблизительно)
- Объяснение: Знак く передаёт сочетание согласного и гласного, приблизительно «ку». Не добавляй после него отдельный гласный звук: это один слоговой знак.
- Prerequisites: kana:a, kana:i, kana:u, kana:e, kana:o

#### `kana:ku:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для звука «ку».
- Accepted answers: `く`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ku:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: く
- Prompt RU: Какой звук передаёт этот знак?
- Accepted answers: `ку`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ku:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: く
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `ку`
- Choices: ку; кэ; ко
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:ku:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: く
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `く`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### kana:o — お — Хирагана お

- Тип: `kana`; уровень: `A0`; значение: Звук «о» (приблизительно)
- Объяснение: Знак お передаёт звук, близкий к русскому «о». Это пятый гласный знак ряда хираганы. Русская запись только приблизительная: ориентируйся на японское звучание из аудио, когда оно будет подключено.

#### `kana:o:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для звука «о».
- Accepted answers: `お`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:o:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: お
- Prompt RU: Какой звук передаёт этот знак?
- Accepted answers: `о`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:o:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: お
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `о`
- Choices: о; у; а
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:o:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: お
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `お`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### kana:u — う — Хирагана う

- Тип: `kana`; уровень: `A0`; значение: Японский гласный (приблизительно «у»)
- Объяснение: Знак う передаёт японский гласный, который лишь приблизительно похож на русское «у». Губы обычно менее округлены, чем при произнесении русского «у».

#### `kana:u:ex:write`

- Kind / skill: `sound_ru_to_kana` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши знак хираганы для приблизительного звука «у».
- Accepted answers: `う`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:u:ex:sound`

- Kind / skill: `kana_to_sound_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: う
- Prompt RU: Как приблизительно передать этот японский гласный по-русски?
- Accepted answers: `у`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:u:ex:identify-choice`

- Kind / skill: `choose_sound` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: う
- Prompt RU: Выбери приблизительное звучание знака.
- Accepted answers: `у`
- Choices: у; о; и
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `kana:u:ex:copy`

- Kind / skill: `copy_kana` / `write`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: う
- Prompt RU: Перепиши показанный знак хираганы.
- Accepted answers: `う`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:ai — あい — あい — любовь; привязанность

- Тип: `vocabulary`; уровень: `A0`; значение: любовь; привязанность
- Объяснение: あい обозначает любовь или привязанность. На этом этапе слово записано только хираганой.
- Prerequisites: kana:a, kana:i

#### `vocab:ai:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: あい
- Accepted answers: `любовь`, `привязанность`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ai:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: любовь.
- Accepted answers: `あい`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ai:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: あい
- Prompt RU: Человек говорит о сильной привязанности. Какое значение подходит к あい?
- Accepted answers: `любовь`
- Choices: любовь; дружба; симпатия
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ai:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «любовь».
- Accepted answers: `あい`
- Choices: あお; あい; いえ
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:ao — あお — あお — синий; голубой цвет (базовое значение)

- Тип: `vocabulary`; уровень: `A0`; значение: синий; голубой цвет (базовое значение)
- Объяснение: あお — Базовый глосс — синий или голубой цвет. В отдельных устойчивых сочетаниях японское 青（あお） может соотноситься и с тем, что по-русски называют зелёным; это значение здесь не изучаем. На этом этапе слово записано только хираганой.
- Prerequisites: kana:a, kana:o

#### `vocab:ao:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: あお
- Accepted answers: `синий цвет`, `голубой цвет`
- Partial answers: `синий`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ao:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: синий цвет.
- Accepted answers: `あお`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ao:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: あお
- Prompt RU: На улице ясное небо. Какой базовый цвет обозначает あお?
- Accepted answers: `синий`
- Choices: синий; красный; белый
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ao:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «синий цвет».
- Accepted answers: `あお`
- Choices: あい; いえ; あお
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:e — え — え — рисунок

- Тип: `vocabulary`; уровень: `A0`; значение: рисунок
- Объяснение: え — рисунок, картина. На этом этапе слово записано только хираганой; значение дано в базовом словарном смысле.
- Prerequisites: kana:e

#### `vocab:e:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: え
- Accepted answers: `рисунок`, `картина`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:e:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: рисунок.
- Accepted answers: `え`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:e:ex:context-write`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Художник закончил работу и выставил её в галерее; как одним словом назвать изображённую работу? Запиши японское слово.
- Accepted answers: `え`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:e:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: え
- Prompt RU: На листе изображён предмет или сцена. Как назвать такой рисунок словом え?
- Accepted answers: `рисунок`
- Choices: рисунок; голос; лицо
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:e:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «рисунок».
- Accepted answers: `え`
- Choices: え; あ; い
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:ie — いえ — いえ — дом; жилище

- Тип: `vocabulary`; уровень: `A0`; значение: дом; жилище
- Объяснение: いえ здесь изучается как существительное «дом; жилище». В словаре есть также междометное いえ со значением «нет»; это отдельное значение, которое пока не изучаем. Не путай его с обычной записью いいえ.
- Prerequisites: kana:i, kana:e

#### `vocab:ie:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: いえ
- Accepted answers: `дом`, `жилище`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ie:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: дом.
- Accepted answers: `いえ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ie:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: いえ
- Prompt RU: Семья возвращается вечером туда, где живёт. Как назвать это место словом いえ?
- Accepted answers: `дом`
- Choices: дом; комната; пруд
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ie:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «дом».
- Accepted answers: `いえ`
- Choices: いけ; いえ; うえ
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:ike — いけ — いけ — пруд

- Тип: `vocabulary`; уровень: `A0`; значение: пруд
- Объяснение: いけ — пруд. На этом этапе слово записано только хираганой; значение дано в базовом словарном смысле.
- Prerequisites: kana:i, kana:ke

#### `vocab:ike:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: いけ
- Accepted answers: `пруд`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ike:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: пруд.
- Accepted answers: `いけ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ike:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: いけ
- Prompt RU: В саду плавают карпы кои. Как называется такой водоём — いけ?
- Accepted answers: `пруд`
- Choices: пруд; озеро; река
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ike:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «пруд».
- Accepted answers: `いけ`
- Choices: いけ; いえ; うえ
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:kao — かお — かお — лицо

- Тип: `vocabulary`; уровень: `A0`; значение: лицо
- Объяснение: かお — лицо. На этом этапе слово записано только хираганой; значение дано в базовом словарном смысле. В примере かおです。 форма-связка です делает именное высказывание вежливым; субъект понятен из ситуации.
- Prerequisites: kana:ka, kana:o

#### `vocab:kao:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: かお
- Accepted answers: `лицо`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kao:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: лицо.
- Accepted answers: `かお`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kao:ex:context-write`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: На семейной фотографии хорошо видны глаза, нос и рот человека; какую часть тела показывает снимок? Запиши японское слово.
- Accepted answers: `かお`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kao:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: かお
- Prompt RU: Утром ты смотришь в зеркало и видишь своё かお. Что это?
- Accepted answers: `лицо`
- Choices: лицо; голова; голос
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kao:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «лицо».
- Accepted answers: `かお`
- Choices: こえ; いえ; かお
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kao:ex:grammar-recognize`

- Kind / skill: `ja_to_ru` / `recognize`
- Mastery eligible: `True`; schedule eligible: `True`
- Grammar pattern: `grammar:noun-copula-desu`
- Prompt JA: かおです。
- Prompt RU: Какую роль выполняет です после существительного в этом выражении?
- Accepted answers: `вежливая связка после существительного`, `делает именное высказывание вежливым`
- Hint: です — вежливая связка после существительного.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kao:ex:grammar-write`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Grammar pattern: `grammar:noun-copula-desu`
- Prompt RU: В ответ на вопрос «Что это?» скажи вежливо: «Лицо».
- Accepted answers: `かおです。`
- Hint: После существительного поставь вежливую связку です.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:ki — き — き — дерево; древесина

- Тип: `vocabulary`; уровень: `A0`; значение: дерево; древесина
- Объяснение: き — き может обозначать дерево как растение и древесину как материал. На этом этапе слово записано только хираганой.
- Prerequisites: kana:ki

#### `vocab:ki:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: き
- Accepted answers: `дерево`, `древесина`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ki:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: дерево.
- Accepted answers: `き`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ki:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: き
- Prompt RU: В лесу растёт высокое растение со стволом. Как назвать его словом き?
- Accepted answers: `дерево`
- Choices: дерево; лист; цветок
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ki:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «дерево».
- Accepted answers: `き`
- Choices: こ; き; か
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:kiku — きく — きく — слушать; слышать

- Тип: `vocabulary`; уровень: `A0`; значение: слушать; слышать
- Объяснение: きく — глагол со значениями «слушать» и «слышать». У него есть и другие значения, например «спрашивать», но здесь мы их пока не изучаем. На этом этапе слово записано только хираганой.
- Prerequisites: kana:ki, kana:ku

#### `vocab:kiku:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: きく
- Accepted answers: `слушать`, `слышать`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kiku:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: слушать.
- Accepted answers: `きく`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kiku:ex:context-write`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: На вокзале пассажир внимательно воспринимает объявление из громкоговорителя; какое действие он совершает? Запиши японский глагол.
- Accepted answers: `きく`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kiku:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: きく
- Prompt RU: Ты включил музыку и внимательно воспринимаешь её. Какое действие описывает きく?
- Accepted answers: `слушать`
- Choices: слушать; спрашивать; говорить
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:kiku:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «слушать».
- Accepted answers: `きく`
- Choices: きく; き; こえ
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:koe — こえ — こえ — голос

- Тип: `vocabulary`; уровень: `A0`; значение: голос
- Объяснение: こえ — голос. На этом этапе слово записано только хираганой; значение дано в базовом словарном смысле.
- Prerequisites: kana:ko, kana:e

#### `vocab:koe:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: こえ
- Accepted answers: `голос`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:koe:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: голос.
- Accepted answers: `こえ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:koe:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: こえ
- Prompt RU: Друг произносит фразу, и ты слышишь его こえ. Что именно ты слышишь?
- Accepted answers: `голос`
- Choices: голос; дом; дерево
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:koe:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «голос».
- Accepted answers: `こえ`
- Choices: きく; いえ; こえ
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

### vocab:ue — うえ — うえ — верх; наверху

- Тип: `vocabulary`; уровень: `A0`; значение: верх; наверху
- Объяснение: うえ обозначает верхнюю часть или положение наверху; точный перевод зависит от контекста. На этом этапе слово записано только хираганой.
- Prerequisites: kana:u, kana:e

#### `vocab:ue:ex:meaning`

- Kind / skill: `ja_to_ru` / `recall`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt JA: うえ
- Accepted answers: `верх`, `наверху`
- Hint: Вспомни значение слова; пока оно записано только хираганой.
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ue:ex:reverse`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: Запиши по-японски: верх.
- Accepted answers: `うえ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ue:ex:context-write`

- Kind / skill: `ru_to_ja` / `write`
- Mastery eligible: `True`; schedule eligible: `True`
- Prompt RU: В шкафу чашка стоит на полке, которая расположена выше остальных; где она находится относительно полок? Запиши японское слово.
- Accepted answers: `うえ`
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ue:ex:recognize`

- Kind / skill: `choose_context` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt JA: うえ
- Prompt RU: Книга лежит на столе, а не под ним. Где она относительно стола — うえ?
- Accepted answers: `сверху`
- Choices: сверху; снизу; внутри
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

#### `vocab:ue:ex:spell`

- Kind / skill: `choose_kana` / `recognize`
- Mastery eligible: `False`; schedule eligible: `False`
- Prompt RU: Выбери японскую запись для значения «верх».
- Accepted answers: `うえ`
- Choices: いえ; うえ; いけ
- Рецензент: проверить естественность формулировки, достаточность контекста и точность границ допустимого ответа.

## Форма фиксации решения рецензента

Для каждого спорного пункта записать: unit/exercise ID; вердикт (`принять`, `исправить`, `отклонить`, `недостаточно контекста`); конкретное исправление; источник/пример употребления; объяснение уровня и естественности; имя/роль рецензента; дату. Для фонетики указать источник и точную формулировку.

## Ограничения

- Этот пакет автоматически извлечён из YAML; он не добавляет новых японских значений и не расширяет curriculum.
- Технические тесты и успешная сборка SQLite не заменяют преподавательскую проверку.
- Не подтверждены listening/speaking; кириллическая подсказка к чтению не является listening.
- Не считать `かおです。` лингвистически утверждённым до независимой проверки.
- Решение о публикации контента остаётся за владельцем проекта после рецензии.
