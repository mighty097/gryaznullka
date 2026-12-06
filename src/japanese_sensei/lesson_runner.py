"""A code-first interactive lesson runner for the local CLI."""

from __future__ import annotations

import hashlib
import random
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from japanese_sensei.error_tags import mistake_tag_for_exercise
from japanese_sensei.japanese_validator import strip_furigana
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.lesson_engine import (
    ContentCurriculumEngine,
    LessonSelection,
    skill_for_exercise,
)
from japanese_sensei.model_gateway import ModelFeedback, ModelGateway, TeacherTurn
from japanese_sensei.teacher.director import DirectorState, advance_state, decide
from japanese_sensei.teacher.topics import load_topics, propose_topics

FAST_REVIEW_EASY_THRESHOLD_MS = 3_000

_MISTAKE_LABELS_RU = {
    "particle": "частицы",
    "conjugation": "формы глаголов",
    "reading": "чтение",
    "script": "письмо и знаки",
    "vocab-confusion": "различение слов",
    "word-order": "порядок слов",
    "politeness": "вежливые формы",
    "listening": "восприятие на слух",
    "unclassified": "причина пока не определена",
}


def _answer_values(values: list[Any]) -> list[str]:
    result: list[str] = []
    for value in values:
        candidates = (
            [value.get("text", ""), *value.get("variants", [])]
            if isinstance(value, dict)
            else [value]
        )
        result.extend(str(candidate).strip() for candidate in candidates if str(candidate).strip())
    return result


def _mark_japanese_hint_status(value: str, unit: dict[str, Any] | None) -> str:
    return value


def _hint_for_level(
    exercise: dict[str, Any],
    level: int,
    unit: dict[str, Any] | None = None,
    *,
    verified_distractor: str | None = None,
) -> str:
    """Build a progressively stronger hint without asking a model to invent facts."""
    if level == 1:
        kind = str(exercise.get("kind", ""))
        if unit is not None and unit.get("type") == "kana":
            return "Сначала вспомни ряд и первый звук, который обозначает знак."
        if unit is not None and unit.get("type") == "vocabulary":
            meaning = str(unit.get("meaning_ru", "")).casefold()
            semantic_hints = (
                (("цвет", "синий", "голубой"), "Сначала определи категорию: это название цвета."),
                (
                    ("лицо", "голова", "рука", "нога", "глаз"),
                    "Сначала определи категорию: это часть тела.",
                ),
                (("слушать", "слышать"), "Это действие, связанное с восприятием звуков."),
                (("голос",), "Это то, что человек слышит, когда кто-то говорит."),
                (("звук",), "Это то, что можно услышать."),
                (
                    ("дерево", "древесина"),
                    "Это растение со стволом и ветвями или материал из него.",
                ),
                (("дом", "жилище"), "Это место, где люди живут."),
                (("верх", "наверху"), "Это положение выше другой точки или предмета."),
                (("пруд", "водоём"), "Это небольшой водоём со стоячей водой."),
                (("рисунок", "картина"), "Это изображение, созданное линиями или красками."),
                (
                    ("любовь", "симпатия"),
                    "Это чувство тёплого отношения к кому-либо или чему-либо.",
                ),
            )
            for signals, hint in semantic_hints:
                if any(signal in meaning for signal in signals):
                    return hint
            authored = str(exercise.get("hint_ru", "")).strip()
            if authored and re.search(r"вспомни значение слова|подумай ещё раз", authored, re.I):
                return "Сначала определи, обозначает ли слово предмет, действие, чувство или место."
            if authored and not re.search(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff]", authored):
                return authored
            return "Сначала определи, обозначает ли слово предмет, действие, чувство или место."
        if kind in {"sound_ru_to_kana", "identify_kana", "copy_kana", "spell_kana"}:
            return "Сначала вспомни ряд и первый звук, который обозначает знак."
        authored = str(exercise.get("hint_ru", "")).strip()
        if authored and re.search(r"вспомни значение слова|подумай ещё раз", authored, re.I):
            return "Сначала определи, обозначает ли слово предмет, действие, чувство или место."
        if authored and not re.search(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff]", authored):
            return authored
        return "Сначала определи, что именно нужно назвать: значение, чтение или запись."

    authored = str(exercise.get("hint_2_ru", "")).strip()
    if authored and not re.search(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff]", authored):
        return authored
    accepted = _answer_values(exercise.get("accept", []))
    normalized_accepted = {normalize_answer(value) for value in accepted}
    choices = _answer_values(exercise.get("choices", []))
    if choices and accepted:
        correct = next(
            (
                choice
                for choice in choices
                if normalize_answer(choice) in {normalize_answer(value) for value in accepted}
            ),
            accepted[0],
        )
        distractor = next(
            (choice for choice in choices if normalize_answer(choice) != normalize_answer(correct)),
            None,
        )
        if distractor:
            return _mark_japanese_hint_status(
                f"Подсказка 2: выбери между «{correct}» и «{distractor}».", unit
            )
    if unit is not None:
        mistakes = unit.get("common_mistakes", ())
        match_values = [
            str(value).strip()
            for mistake in mistakes
            if isinstance(mistake, dict)
            for value in mistake.get("match", ())
            if str(value).strip()
        ]
        wrong_values = [
            str(mistake.get("wrong", "")).strip()
            for mistake in mistakes
            if isinstance(mistake, dict) and str(mistake.get("wrong", "")).strip()
        ]
        distractor = next(
            (
                value
                for value in (*match_values, *wrong_values)
                if normalize_answer(value) not in normalized_accepted
            ),
            None,
        )
        if (
            unit.get("type") == "kana"
            and match_values
            and exercise.get("kind") == "kana_to_sound_ru"
        ):
            meaning = str(unit.get("meaning_ru", ""))
            sound = re.sub(r"^звук\s+", "", meaning, flags=re.IGNORECASE).strip(" .;,")
            distractor = next(
                (
                    value
                    for value in match_values
                    if normalize_answer(value) not in normalized_accepted
                ),
                None,
            )
            if sound and distractor and normalize_answer(sound) not in normalized_accepted:
                return f"Подсказка 2: выбери звук «{sound}» или «{distractor}»."
        if distractor and exercise.get("kind") == "ja_to_ru" and accepted:
            return f"Подсказка 2: выбери между «{accepted[0]}» и «{distractor}»."
    if accepted and verified_distractor:
        return _mark_japanese_hint_status(
            f"Подсказка 2: выбери между «{accepted[0]}» и «{verified_distractor}».", unit
        )
    if accepted:
        answer = accepted[0]
        first = answer[0]
        return _mark_japanese_hint_status(
            f"Подсказка 2: ответ начинается со знака или буквы «{first}».", unit
        )
    return "Подсказка 2: вернись к формулировке задания и найди в ней главный ориентир."


def _ordered_choices(choices: list[str], session_id: str, exercise_id: str) -> list[str]:
    ordered = list(choices)
    seed = int.from_bytes(
        hashlib.sha256(f"{session_id}:{exercise_id}".encode()).digest()[:8],
        "big",
    )
    random.Random(seed).shuffle(ordered)
    return ordered


def _resolve_choice(answer: str, choices: list[str]) -> str:
    match = re.fullmatch(r"\s*(\d+)[.)]?\s*", answer)
    if match is None:
        return answer
    index = int(match.group(1)) - 1
    return choices[index] if 0 <= index < len(choices) else answer


def _display_verified_answer(value: str, unit: dict[str, Any]) -> str:
    return value


def _exercise_content_id(unit: dict[str, Any], exercise: dict[str, Any]) -> str:
    """Use a separate learner-card identity for grammar, not its host vocabulary unit."""
    return exercise.get("grammar_pattern_id") or unit["id"]


class LessonExit(Exception):
    """Raised when the learner requests a clean exit from the current session."""


def normalize_answer(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    normalized = normalized.replace("ё", "е")
    normalized = re.sub(r"[\s\u3000]+", "", normalized)
    normalized = re.sub(r"[\"'«»“”‘’「」『』]", "", normalized)
    # Accept visually confusable Latin input from an English keyboard, but only
    # when every Latin character is in the explicit homoglyph map and the
    # answer contains no Japanese script. Never collapse kana/katakana.
    homoglyphs = str.maketrans(
        {"a": "а", "e": "е", "o": "о", "c": "с", "p": "р", "x": "х", "y": "у", "k": "к"}
    )
    latin = re.findall(r"[a-z]", normalized)
    has_japanese = any(
        0x3040 <= ord(char) <= 0x30FF or 0x3400 <= ord(char) <= 0x9FFF for char in normalized
    )
    if latin and not has_japanese and all(char in "aeocpxyk" for char in latin):
        normalized = normalized.translate(homoglyphs)
    punctuation = r".,!?;:。、「」『』()（）!?！？"
    return re.sub(rf"^[{punctuation}]+|[{punctuation}]+$", "", normalized)


def evaluate_answer(
    answer: str,
    accepted: list[str],
    *,
    accept_partial: list[str] | None = None,
    allow_romaji: bool = False,
) -> bool:
    """Compatibility predicate; use evaluate_answer_outcome to retain partial credit."""
    return (
        evaluate_answer_outcome(
            answer,
            accepted,
            accept_partial=accept_partial,
            allow_romaji=allow_romaji,
        )
        != "incorrect"
    )


def evaluate_answer_outcome(
    answer: str,
    accepted: list[str],
    *,
    accept_partial: list[str] | None = None,
    allow_romaji: bool = False,
) -> str:
    """Return correct/partial/incorrect without promoting partial credit to mastery."""
    normalized = normalize_answer(answer)
    normalized_accepted = {normalize_answer(item) for item in accepted}
    normalized_partial = {normalize_answer(item) for item in (accept_partial or [])}
    if normalized and normalized in normalized_accepted:
        return "correct"
    if normalized and normalized in normalized_partial:
        return "partial"
    if allow_romaji:
        # A learner may type Hepburn where the exercise's Russian phonetic
        # approximation is the key. Compare both sides in kana, but only in
        # exercises that explicitly allow romaji.
        cyrillic_approximation_to_kana = {
            "а": "あ",
            "и": "い",
            "у": "う",
            "э": "え",
            "о": "お",
            "ка": "か",
            "ки": "き",
            "ку": "く",
            "кэ": "け",
            "ко": "こ",
            "си": "し",
            "ши": "し",
            "чи": "ち",
            "цу": "つ",
            "фу": "ふ",
            "дзи": "じ",
        }
        romaji_accepted = set()
        for item in accepted:
            candidate = normalize_answer(item)
            romaji_accepted.add(_romaji_to_hiragana(candidate))
            romaji_accepted.add(cyrillic_approximation_to_kana.get(candidate, candidate))
        romaji_partial = set()
        for item in accept_partial or []:
            candidate = normalize_answer(item)
            romaji_partial.add(_romaji_to_hiragana(candidate))
            romaji_partial.add(cyrillic_approximation_to_kana.get(candidate, candidate))
        romaji_input = unicodedata.normalize("NFKC", answer).casefold().strip()
        romaji_input = re.sub(r"[\s\u3000]+", "", romaji_input).replace("’", "'")
        romaji_answer = _romaji_to_hiragana(romaji_input)
        if romaji_answer != romaji_input:
            normalized_romaji = normalize_answer(romaji_answer)
            if normalized_romaji in romaji_accepted:
                return "correct"
            if normalized_romaji in romaji_partial:
                return "partial"
        cyrillic_answer = _cyrillic_to_hiragana(answer)
        if cyrillic_answer != answer:
            normalized_cyrillic = normalize_answer(cyrillic_answer)
            if normalized_cyrillic in romaji_accepted:
                return "correct"
            if normalized_cyrillic in romaji_partial:
                return "partial"
    return "incorrect"


def classify_mistake_tag(common_mistakes: list[dict[str, Any]], answer: str) -> str:
    """Classify only explicitly matched learner errors; never infer from exercise kind."""
    normalized_answer = normalize_answer(answer)
    if not normalized_answer:
        return "unclassified"
    for mistake in common_mistakes:
        for pattern in mistake.get("match", []):
            normalized_pattern = normalize_answer(pattern)
            if normalized_pattern and normalized_answer == normalized_pattern:
                return mistake["tag"]
    return "unclassified"


def _romaji_to_hiragana(value: str) -> str:
    """Convert standard Hepburn syllables to hiragana without guessing unknown input."""
    syllables = {
        "a": "あ",
        "i": "い",
        "u": "う",
        "e": "え",
        "o": "お",
        "ka": "か",
        "ki": "き",
        "ku": "く",
        "ke": "け",
        "ko": "こ",
        "sa": "さ",
        "shi": "し",
        "su": "す",
        "se": "せ",
        "so": "そ",
        "ta": "た",
        "chi": "ち",
        "tsu": "つ",
        "te": "て",
        "to": "と",
        "na": "な",
        "ni": "に",
        "nu": "ぬ",
        "ne": "ね",
        "no": "の",
        "ha": "は",
        "hi": "ひ",
        "fu": "ふ",
        "he": "へ",
        "ho": "ほ",
        "ma": "ま",
        "mi": "み",
        "mu": "む",
        "me": "め",
        "mo": "も",
        "ya": "や",
        "yu": "ゆ",
        "yo": "よ",
        "ra": "ら",
        "ri": "り",
        "ru": "る",
        "re": "れ",
        "ro": "ろ",
        "wa": "わ",
        "wo": "を",
        "n": "ん",
        "ga": "が",
        "gi": "ぎ",
        "gu": "ぐ",
        "ge": "げ",
        "go": "ご",
        "za": "ざ",
        "ji": "じ",
        "zu": "ず",
        "ze": "ぜ",
        "zo": "ぞ",
        "da": "だ",
        "de": "で",
        "do": "ど",
        "ba": "ば",
        "bi": "び",
        "bu": "ぶ",
        "be": "べ",
        "bo": "ぼ",
        "pa": "ぱ",
        "pi": "ぴ",
        "pu": "ぷ",
        "pe": "ぺ",
        "po": "ぽ",
        "kya": "きゃ",
        "kyu": "きゅ",
        "kyo": "きょ",
        "sha": "しゃ",
        "shu": "しゅ",
        "sho": "しょ",
        "cha": "ちゃ",
        "chu": "ちゅ",
        "cho": "ちょ",
        "nya": "にゃ",
        "nyu": "にゅ",
        "nyo": "にょ",
        "hya": "ひゃ",
        "hyu": "ひゅ",
        "hyo": "ひょ",
        "mya": "みゃ",
        "myu": "みゅ",
        "myo": "みょ",
        "rya": "りゃ",
        "ryu": "りゅ",
        "ryo": "りょ",
        "gya": "ぎゃ",
        "gyu": "ぎゅ",
        "gyo": "ぎょ",
        "ja": "じゃ",
        "ju": "じゅ",
        "jo": "じょ",
        "bya": "びゃ",
        "byu": "びゅ",
        "byo": "びょ",
        "pya": "ぴゃ",
        "pyu": "ぴゅ",
        "pyo": "ぴょ",
    }
    macrons = str.maketrans({"ā": "aa", "ī": "ii", "ū": "uu", "ē": "ee", "ō": "ou"})
    value = value.translate(macrons)
    if not value or not re.fullmatch(r"[a-z']+", value):
        return value
    # A few conventional words are not reversible from pronunciation alone:
    # the wa-sound in these greetings is written は, not わ.
    orthographic_exceptions = {"konnichiwa": "こんにちは", "konbanwa": "こんばんは"}
    if value in orthographic_exceptions:
        return orthographic_exceptions[value]
    output: list[str] = []
    index = 0
    while index < len(value):
        if value[index] == "'":
            return value
        if value.startswith("nnn", index):
            return value
        if value.startswith("n'", index):
            output.append("ん")
            index += 2
            continue
        if value.startswith("nn", index) and (
            index + 2 == len(value) or value[index + 2] not in "aiueoy"
        ):
            output.append("ん")
            index += 2
            continue
        if value.startswith("tch", index):
            output.append("っ")
            index += 1
            continue
        if (
            index + 1 < len(value)
            and value[index] == value[index + 1]
            and value[index] not in "aeioun"
        ):
            output.append("っ")
            index += 1
            continue
        if value[index] == "n" and (index + 1 == len(value) or value[index + 1] not in "aiueoy"):
            output.append("ん")
            index += 1
            continue
        match = next(
            (
                key
                for key in sorted(syllables, key=len, reverse=True)
                if value.startswith(key, index)
            ),
            None,
        )
        if match is None:
            return value
        output.append(syllables[match])
        index += len(match)
    return "".join(output)


def _cyrillic_to_hiragana(value: str) -> str:
    """Convert common Russian phonetic kana approximations without guessing."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = re.sub(r"[\s\u3000]+", "", normalized)
    syllables = {
        "а": "a",
        "и": "i",
        "у": "u",
        "э": "e",
        "е": "e",
        "о": "o",
        "ка": "ka",
        "ки": "ki",
        "ку": "ku",
        "кэ": "ke",
        "ке": "ke",
        "ко": "ko",
        "са": "sa",
        "си": "shi",
        "ши": "shi",
        "су": "su",
        "сэ": "se",
        "се": "se",
        "со": "so",
        "та": "ta",
        "ти": "chi",
        "чи": "chi",
        "ту": "tsu",
        "цу": "tsu",
        "тэ": "te",
        "те": "te",
        "то": "to",
        "на": "na",
        "ни": "ni",
        "ну": "nu",
        "нэ": "ne",
        "не": "ne",
        "но": "no",
        "ха": "ha",
        "хи": "hi",
        "фу": "fu",
        "хэ": "he",
        "хе": "he",
        "хо": "ho",
        "ма": "ma",
        "ми": "mi",
        "му": "mu",
        "мэ": "me",
        "ме": "me",
        "мо": "mo",
        "я": "ya",
        "ю": "yu",
        "ё": "yo",
        "ра": "ra",
        "ри": "ri",
        "ру": "ru",
        "рэ": "re",
        "ре": "re",
        "ро": "ro",
        "ва": "wa",
        "во": "wo",
        "га": "ga",
        "ги": "gi",
        "гу": "gu",
        "гэ": "ge",
        "ге": "ge",
        "го": "go",
        "дза": "za",
        "дзи": "ji",
        "дзу": "zu",
        "дзэ": "ze",
        "дзе": "ze",
        "дзо": "zo",
        "за": "za",
        "зи": "ji",
        "зу": "zu",
        "зэ": "ze",
        "зе": "ze",
        "зо": "zo",
        "да": "da",
        "дэ": "de",
        "де": "de",
        "до": "do",
        "ба": "ba",
        "би": "bi",
        "бу": "bu",
        "бэ": "be",
        "бе": "be",
        "бо": "bo",
        "па": "pa",
        "пи": "pi",
        "пу": "pu",
        "пэ": "pe",
        "пе": "pe",
        "по": "po",
        "кя": "kya",
        "кю": "kyu",
        "кё": "kyo",
        "ся": "sha",
        "сю": "shu",
        "сё": "sho",
        "тя": "cha",
        "тю": "chu",
        "тё": "cho",
        "ня": "nya",
        "ню": "nyu",
        "нё": "nyo",
        "ря": "rya",
        "рю": "ryu",
        "рё": "ryo",
        "гя": "gya",
        "гю": "gyu",
        "гё": "gyo",
        "бя": "bya",
        "бю": "byu",
        "бё": "byo",
        "пя": "pya",
        "пю": "pyu",
        "пё": "pyo",
    }
    if not normalized or not re.fullmatch(r"[а-яё]+", normalized):
        return value
    output: list[str] = []
    index = 0
    keys = sorted(syllables, key=len, reverse=True)
    while index < len(normalized):
        match = next((key for key in keys if normalized.startswith(key, index)), None)
        if match is None:
            return value
        output.append(syllables[match])
        index += len(match)
    return _romaji_to_hiragana("".join(output))


class LessonRunner:
    def __init__(
        self,
        engine: ContentCurriculumEngine,
        learner: LearnerStore,
        *,
        input_fn: Callable[[str], str] = input,
        output_fn: Callable[[str], None] = print,
        model_gateway: ModelGateway | None = None,
        model_name: str | None = None,
    ) -> None:
        self.engine = engine
        self.learner = learner
        self.input = input_fn
        self.output = output_fn
        self.model_gateway = model_gateway
        self.model_name = model_name

    def run_once(
        self,
        level: str = "A0",
        include_drafts: bool = False,
        *,
        max_new_units: int = 1,
        max_exercises: int = 4,
        max_warmup_reviews: int = 5,
        max_total_exercises: int | None = None,
        daily_topics: list[dict[str, Any]] | None = None,
        daily_fake_llm: bool = False,
        seed: int = 1,
    ) -> bool:
        if max_new_units not in {1, 2, 3}:
            raise ValueError("max_new_units must be between 1 and 3")
        if max_exercises not in {4, 5, 6}:
            raise ValueError("max_exercises must be between 4 and 6")
        if not 1 <= max_warmup_reviews <= 5:
            raise ValueError("max_warmup_reviews must be between 1 and 5")
        if max_total_exercises is not None and not 3 <= max_total_exercises <= 5:
            raise ValueError("max_total_exercises must be between 3 and 5")
        plan = self.engine.plan_lesson(
            level=level,
            include_drafts=include_drafts,
            max_new_units=max_new_units,
            max_exercises=max_exercises,
            max_warmup_reviews=max_warmup_reviews,
        )
        if plan is None:
            self.output(
                f"Для уровня {level} сейчас нет доступных опубликованных материалов "
                "или карточек к повторению."
            )
            return False

        if max_total_exercises is not None:
            reviews = list(plan.reviews[:max_total_exercises])
            remaining = max_total_exercises - len(reviews)
            new_units = []
            if len(reviews) < 3 and remaining > 0:
                for selection in plan.new_units:
                    exercises = list(selection.exercises or (selection.exercise,))[:remaining]
                    if not exercises:
                        continue
                    new_units.append(
                        replace(selection, exercise=exercises[0], exercises=tuple(exercises))
                    )
                    remaining -= len(exercises)
                    if remaining <= 0:
                        break
            plan = replace(plan, reviews=tuple(reviews), new_units=tuple(new_units))

        is_daily = daily_topics is not None
        is_lesson = bool(plan.new_units) or is_daily
        first_unit = plan.new_units[0].unit if plan.new_units else plan.reviews[0].unit
        session_id = self.learner.start_session(
            session_type="lesson" if is_lesson else "review",
            focus=(f"topic:{daily_topics[0]['id']}" if daily_topics else first_unit["id"]),
            model_provider=(
                "fake"
                if is_daily and daily_fake_llm
                else "ollama"
                if self.model_gateway is not None
                else ""
            ),
            model_name=("fake-llm" if is_daily and daily_fake_llm else self.model_name or ""),
        )
        unit_ids: list[str] = []
        reviewed_cards: list[int] = []
        exercise_count = 0
        primary_exercise_count = 0
        daily_exercise_count = 0
        deferred_exercises: list[tuple[LessonSelection, dict[str, Any], int, int]] = []
        daily_state = DirectorState(seed=seed, turn_index=1)
        daily_turn_index = 0
        daily_interludes_enabled = is_daily
        try:
            if is_daily:
                selected_topic, daily_turn_index = self._open_daily_session(
                    session_id,
                    daily_topics,
                    fallback_title=first_unit["title_ru"],
                    fallback_unit_id=first_unit["id"],
                    seed=seed,
                )
                self.learner.update_session_focus(session_id, f"topic:{selected_topic['id']}")
                selected_unit_ids = set(selected_topic.get("unit_ids", []))
                selected_grammar_ids = set(selected_topic.get("grammar_ids", []))
                if selected_unit_ids or selected_grammar_ids:
                    selected_new_units = []
                    for selection in plan.new_units:
                        exercises = selection.exercises or (selection.exercise,)
                        if selection.unit["id"] in selected_unit_ids:
                            selected_new_units.append(selection)
                            continue
                        matching_exercises = tuple(
                            exercise
                            for exercise in exercises
                            if exercise.get("grammar_pattern_id") in selected_grammar_ids
                        )
                        if matching_exercises:
                            selected_new_units.append(
                                replace(
                                    selection,
                                    exercise=matching_exercises[0],
                                    exercises=matching_exercises,
                                )
                            )
                    if selected_new_units or plan.reviews:
                        plan = replace(plan, new_units=tuple(selected_new_units))
                daily_state, daily_turn_index, daily_interludes_enabled = self._daily_exchange(
                    session_id,
                    daily_turn_index,
                    f"Что тебе уже знакомо в теме «{selected_topic['title_ru']}»?",
                    daily_state,
                    selected_topic["title_ru"],
                )
            # Due cards are a short warm-up, not a reason to postpone new material.
            for review_index, selection in enumerate(plan.reviews, start=1):
                unit = selection.unit
                is_draft = unit["metadata"].get("publication_status", "draft_unverified") not in {
                    "machine_verified",
                    "published",
                }
                if selection.card_id is None:
                    continue
                reviewed_cards.append(selection.card_id)
                if is_draft:
                    self.output("[ПОВТОРЕНИЕ — ЧЕРНОВИК, НЕ ПРОВЕРЕНО]")
                else:
                    self.output("[ПОВТОРЕНИЕ]")
                needs_deferred_review = self._run_exercise(
                    selection,
                    session_id,
                    selection.exercise,
                    review_index,
                    len(plan.reviews),
                    prior_hint_level=self.learner.last_attempt_hint_level(
                        _exercise_content_id(unit, selection.exercise), selection.exercise["id"]
                    ),
                )
                exercise_count += 1
                if is_daily:
                    daily_exercise_count += 1
                    primary_exercise_count += 1
                if needs_deferred_review and selection.exercise.get(
                    "schedule_eligible", selection.exercise.get("mastery_eligible", True)
                ):
                    deferred_exercises.append(
                        (
                            selection,
                            selection.exercise,
                            primary_exercise_count,
                            self.learner.last_attempt_hint_level(
                                _exercise_content_id(unit, selection.exercise),
                                selection.exercise["id"],
                            ),
                        )
                    )
                deferred_exercises, completed_deferred = self._run_ready_deferred_reviews(
                    deferred_exercises, session_id, primary_exercise_count
                )
                exercise_count += completed_deferred
                if is_daily and daily_interludes_enabled and daily_exercise_count % 2 == 0:
                    daily_state, daily_turn_index, daily_interludes_enabled = self._daily_exchange(
                        session_id,
                        daily_turn_index,
                        "Какое из последних заданий было понятнее и почему?",
                        daily_state,
                        selected_topic["title_ru"],
                    )

            new_exercise_index = 0
            for selection in plan.new_units:
                unit = selection.unit
                self.learner.introduce_grammar_patterns_for_unit(unit["id"])
                is_draft = unit["metadata"].get("publication_status", "draft_unverified") not in {
                    "machine_verified",
                    "published",
                }
                unit_ids.append(unit["id"])
                turn = None
                if self.model_gateway is not None and self.model_name:
                    turn = self._generate_teacher_turn(selection)
                if turn is None:
                    self._show_material(selection, is_draft)
                else:
                    self._show_teacher_turn(turn, is_draft)
                exercises = list(selection.exercises or (selection.exercise,))
                if turn is not None and turn.next.get("kind") == "exercise":
                    preferred_id = turn.next.get("exercise_id")
                    preferred = next(
                        (item for item in exercises if item["id"] == preferred_id), None
                    )
                    if preferred is not None:
                        exercises = [
                            preferred,
                            *(item for item in exercises if item["id"] != preferred_id),
                        ]
                for exercise in exercises:
                    new_exercise_index += 1
                    needs_deferred_review = self._run_exercise(
                        selection,
                        session_id,
                        exercise,
                        new_exercise_index,
                        max_exercises,
                    )
                    primary_exercise_count += 1
                    if is_daily:
                        daily_exercise_count += 1
                    exercise_count += 1
                    if needs_deferred_review and exercise.get(
                        "schedule_eligible", exercise.get("mastery_eligible", True)
                    ):
                        deferred_exercises.append(
                            (
                                selection,
                                exercise,
                                primary_exercise_count,
                                self.learner.last_attempt_hint_level(
                                    _exercise_content_id(unit, exercise), exercise["id"]
                                ),
                            )
                        )
                    deferred_exercises, completed_deferred = self._run_ready_deferred_reviews(
                        deferred_exercises, session_id, primary_exercise_count
                    )
                    exercise_count += completed_deferred
                    if is_daily and daily_interludes_enabled and daily_exercise_count % 2 == 0:
                        daily_state, daily_turn_index, daily_interludes_enabled = (
                            self._daily_exchange(
                                session_id,
                                daily_turn_index,
                                "Что из этой темы теперь вспоминается легче?",
                                daily_state,
                                selected_topic["title_ru"],
                            )
                        )

            # A failed task is only retried after at least two other primary
            # exercises. If the lesson ends sooner, its Again schedule brings
            # it back in a later session instead of forcing an immediate repeat.
            if deferred_exercises:
                self.output(
                    "\nНекоторые задания оставлены для следующего занятия: "
                    "в этой сессии не набралось двух других упражнений для отложенной попытки."
                )
        finally:
            deferred_summary = (
                f";deferred_pending={len(deferred_exercises)};deferred_next=fsrs"
                if deferred_exercises
                else ""
            )
            summary = (
                f"{'lesson' if is_lesson else 'review'}:units={','.join(unit_ids)};"
                f"reviews={','.join(str(item) for item in reviewed_cards)};"
                f"exercises={exercise_count}{deferred_summary}"
            )
            self.learner.finish_session(session_id, summary=summary)
        if not is_lesson:
            self.output(f"\nПовторение завершено: {len(reviewed_cards)} карточек.")
        if is_lesson:
            self._save_lesson_recap(
                session_id,
                level=level,
                include_drafts=include_drafts,
                new_units=len(unit_ids),
                exercises=exercise_count,
                warmup_cards=len(reviewed_cards),
            )
        return True

    def run_today(
        self,
        level: str = "A0",
        include_drafts: bool = False,
        *,
        minutes: int = 15,
        seed: int = 1,
        fake_llm: bool = False,
    ) -> bool:
        """Run one bounded daily lesson with T3 topic proposals and Director interludes."""
        if not 5 <= minutes <= 60:
            raise ValueError("minutes must be between 5 and 60")
        preview = self.engine.plan_lesson(
            level=level,
            include_drafts=include_drafts,
            max_new_units=1,
            max_exercises=4,
            max_warmup_reviews=5,
        )
        if preview is None:
            self.output(
                f"Для уровня {level} сейчас нет доступных опубликованных материалов "
                "или карточек к повторению."
            )
            return False
        exercise_target = 3 if minutes <= 10 else 4 if minutes <= 20 else 5
        if len(preview.reviews) >= 3:
            topic_selections = preview.reviews[:exercise_target]
        elif preview.new_units:
            topic_selections = preview.new_units
        else:
            topic_selections = preview.reviews
        eligible_unit_ids = {selection.unit["id"] for selection in topic_selections}
        eligible_grammar_ids = set()
        for selection in topic_selections:
            exercises = selection.exercises or (selection.exercise,)
            if selection in preview.new_units and len(preview.reviews) < 3:
                exercises = exercises[: max(0, exercise_target - len(preview.reviews))]
            eligible_grammar_ids.update(
                exercise["grammar_pattern_id"]
                for exercise in exercises
                if exercise.get("grammar_pattern_id")
            )
        profile = self.learner.get_profile()
        preferences = profile.get("preferences", {}) if profile else {}
        interests = (
            preferences.get("interest_tags", preferences.get("interests", []))
            if isinstance(preferences, dict)
            else []
        )
        available_unit_ids = set()
        for module in self.engine.content.list_modules(level):
            for unit in self.engine.content.list_units(module["id"]):
                if unit["metadata"].get("publication_status") in {
                    "machine_verified",
                    "published",
                }:
                    available_unit_ids.add(unit["id"])
        due_cards = self.learner.list_due_cards(limit=100)
        mistakes = self.learner.list_recent_mistakes(days=14, limit=100)
        proposals = [
            item.as_dict()
            for item in propose_topics(
                {
                    "level": level,
                    "available_unit_ids": available_unit_ids,
                    "known_unit_ids": {
                        row["content_id"]
                        for row in self.learner.connection.execute(
                            "SELECT DISTINCT content_id FROM cards"
                        )
                    },
                    "due_ids": {row["content_id"] for row in due_cards},
                    "weak_spots": [row["tag"] for row in mistakes],
                    "weak_grammar_ids": {
                        row["content_id"]
                        for row in mistakes
                        if str(row["content_id"]).startswith("grammar:")
                    },
                    "interest_tags": interests if isinstance(interests, list) else [],
                    "recent_topic_ids": self.learner.list_recent_topic_ids(limit=3),
                    "seed": seed,
                },
                k=3,
                topics=load_topics(),
            )
        ]
        proposals = [
            proposal
            for proposal in proposals
            if eligible_unit_ids.intersection(set(proposal.get("unit_ids", [])))
            or eligible_grammar_ids.intersection(set(proposal.get("grammar_ids", [])))
        ]
        self.output(f"\nЕжедневное занятие · {minutes} минут")
        before = self.learner.get_today_dashboard()
        self.output(f"Цель дня: {exercise_target} коротких упражнения примерно за {minutes} минут.")
        self.output(f"Карточек FSRS к повторению сейчас: {before['due_cards']}.")
        self.output(
            "Ближайшее повторение: " + self._format_next_review(before["next_review_at"]) + "."
        )
        self.output(
            f"Прогресс дневной цели до занятия: "
            f"{min(before['exercises_today'], exercise_target)}/{exercise_target} упражнений."
        )
        completed = self.run_once(
            level=level,
            include_drafts=include_drafts,
            max_new_units=1,
            max_exercises=4 if exercise_target <= 4 else 5,
            max_warmup_reviews=5,
            max_total_exercises=exercise_target,
            daily_topics=proposals,
            daily_fake_llm=fake_llm,
            seed=seed,
        )
        after = self.learner.get_today_dashboard()
        progress = min(after["exercises_today"], exercise_target)
        self.output(f"Прогресс дневной цели: {progress}/{exercise_target} упражнений.")
        self.output(
            "Цель дня выполнена."
            if progress >= exercise_target
            else "Цель дня пока не завершена; продолжим в следующей сессии."
        )
        self.output(
            f"Сессий завершено сегодня: {after['completed_sessions_today']} "
            f"из {after['sessions_today']}."
        )
        return completed

    @staticmethod
    def _format_next_review(value: str | None) -> str:
        if value is None:
            return "пока не назначено"
        try:
            due = datetime.fromisoformat(value).astimezone()
        except ValueError:
            return "время пока недоступно"
        return due.strftime("%d.%m.%Y %H:%M")

    def _open_daily_session(
        self,
        session_id: str,
        topics: list[dict[str, Any]],
        *,
        fallback_title: str,
        fallback_unit_id: str,
        seed: int,
    ) -> tuple[dict[str, Any], int]:
        proposals = topics or [
            {
                "id": f"topic:{seed}-daily",
                "title_ru": fallback_title,
                "unit_ids": [fallback_unit_id],
                "grammar_ids": [],
            }
        ]
        self.output("Привет. Выбери тему на сегодня:")
        for index, topic in enumerate(proposals, start=1):
            self.output(f"{index}) {topic['title_ru']}")
        self.learner.record_dialog_turn(
            session_id,
            0,
            "GREET_AND_PROPOSE_TOPIC",
            [
                {
                    "lang": "ru",
                    "text": "Привет. Выбери тему на сегодня: "
                    + "; ".join(
                        f"{index}) {topic['title_ru']}" for index, topic in enumerate(proposals, 1)
                    ),
                    "source": "template",
                    "status": "ok",
                }
            ],
        )
        try:
            choice = self.input("Тема (номер или название, Enter — первая): ").strip().casefold()
        except EOFError:
            choice = ""
        selected = proposals[0]
        if choice:
            number = re.fullmatch(r"\d+", choice)
            if number and 1 <= int(choice) <= len(proposals):
                selected = proposals[int(choice) - 1]
            else:
                selected = next(
                    (topic for topic in proposals if choice in topic["title_ru"].casefold()),
                    selected,
                )
        self.output(f"Сегодня начнём с темы «{selected['title_ru']}».")
        return selected, 1

    def _daily_exchange(
        self,
        session_id: str,
        turn_index: int,
        question: str,
        state: DirectorState,
        topic_title: str,
    ) -> tuple[DirectorState, int, bool]:
        self.output(question)
        self.learner.record_dialog_turn(
            session_id,
            turn_index,
            "ASK_QUESTION",
            [{"lang": "ru", "text": question, "source": "template", "status": "ok"}],
        )
        try:
            learner_input = self.input("Ты: ").strip()
        except EOFError:
            return state, turn_index + 1, False
        if learner_input.casefold() in {"/выход", "/exit", "пока", "завершить занятие"}:
            raise LessonExit
        japanese_input = bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff]", learner_input))
        japanese_analysis: dict[str, Any] = {"japanese_input": japanese_input}
        if japanese_input and self.model_gateway is not None:
            # Import lazily: talk.py reuses answer evaluation from this module.
            from japanese_sensei.teacher.talk import (
                _gated_simple_recast,
                classify_learner_japanese,
            )

            known_terms: set[str] = set()
            for module in self.engine.content.list_modules("A0"):
                for unit in self.engine.content.list_units(module["id"]):
                    if unit["metadata"].get("publication_status") not in {
                        "machine_verified",
                        "published",
                    }:
                        continue
                    known_terms.update(
                        value
                        for value in (unit.get("headword"), unit.get("kana"), unit.get("tts"))
                        if value
                    )
                    for pattern in unit.get("patterns", []):
                        known_terms.update(
                            value for value in (pattern.get("ja"), pattern.get("kana")) if value
                        )
            from japanese_sensei.teacher.explanations import load_explanations

            for card in load_explanations():
                for example in card.get("examples", []):
                    known_terms.update(example.get("allowed_terms", []))
            japanese_analysis = classify_learner_japanese(
                learner_input,
                self.model_gateway.validator,
                known_terms,
                self.learner.get_grammar_pattern_progress(),
            )
            japanese_analysis = _gated_simple_recast(
                learner_input,
                japanese_analysis,
                self.model_gateway.validator,
                known_terms,
            )
        move = decide(
            state,
            learner_input,
            {
                "last_topic": topic_title,
                "japanese_analysis": japanese_analysis,
            },
        )
        japanese_segment = None
        serialized_segments: list[dict[str, Any]] = []
        if move.kind == "RECAST" and move.verified_recast:
            from japanese_sensei.teacher.protocol import Segment

            japanese_segment = Segment("ja", move.verified_recast, "gated", move.unit_ids)
        if self.model_gateway is not None and self.model_name:
            from japanese_sensei.teacher.personas import compile_character, load_characters
            from japanese_sensei.teacher.protocol import TeacherTurnPlan, compose_turn
            from japanese_sensei.teacher.talk import _slot_for_move

            profile = self.learner.get_profile() or {"preferences": {}}
            preferences = profile.get("preferences", {})
            character_id = (
                preferences.get("teacher_persona", "calm-sensei")
                if isinstance(preferences, dict)
                else "calm-sensei"
            )
            characters = load_characters()
            character = compile_character(characters.get(character_id, characters["calm-sensei"]))
            slot_memory = {
                "last_topic": topic_title,
                "selected_topic": {"title_ru": topic_title},
                "japanese_analysis": japanese_analysis,
            }
            slot = _slot_for_move(move, character, "A0", slot_memory, learner_input)
            parts = ([japanese_segment] if japanese_segment else []) + [slot]
            allowed_units = (
                {unit_id: set(move.unit_terms) for unit_id in move.unit_ids}
                if japanese_segment
                else {}
            )
            plan = TeacherTurnPlan(
                action=move.kind.casefold(),
                allowed_actions=(move.kind.casefold(),),
                parts=tuple(parts),
                allowed_units=allowed_units,
                allowed_grammar_ids=move.unit_grammar_ids,
                validator=self.model_gateway.validator,
                model=self.model_name,
                seed=state.seed,
                turn_index=turn_index,
            )
            composed = compose_turn(plan, self.model_gateway.client)
            for segment in composed:
                if segment.lang == "ja":
                    self.output(segment.text)
                else:
                    self.output(segment.text)
                serialized_segments.append(
                    {
                        "lang": segment.lang,
                        "text": segment.text,
                        "source": segment.source,
                        "status": segment.status,
                    }
                )
        else:
            replies = {
                "ANSWER_QUESTION": "Вопрос заметил. Разберём его отдельно после этого упражнения.",
                "BACKCHANNEL": "Понял. Какой момент сейчас хочется уточнить?",
                "SLOW_DOWN": "Хорошо. Сократим шаг и разберём только одну часть.",
                "ACKNOWLEDGE_JAPANESE": (
                    "Вижу японскую фразу. Не буду угадывать исправление; сверим её на примере."
                ),
                "ACKNOWLEDGE": "Понял. Перейдём к следующему короткому заданию.",
                "PRAISE_SPECIFIC": "Ты отметил конкретный результат. Продолжим от него.",
                "CALLBACK": f"Вернёмся к теме «{topic_title}» и продолжим с упражнения.",
                "WRAP_UP": "На сегодня остановимся. Прогресс этого занятия сохранён.",
            }
            reply = (
                "В этой фразе частица «ва» уже обозначает тему; дополнительная частица «га» "
                "не нужна. Сравни с вариантом выше."
                if move.kind == "RECAST"
                else replies.get(
                    move.kind, "Принял. Продолжим с короткого упражнения по этой теме."
                )
            )
            if japanese_segment:
                self.output(move.verified_recast)
                serialized_segments.append(
                    {
                        "lang": "ja",
                        "text": move.verified_recast,
                        "source": "gated",
                        "status": "ok",
                    }
                )
            self.output(reply)
            serialized_segments.append(
                {"lang": "ru", "text": reply, "source": "template", "status": "ok"}
            )
        self.learner.record_dialog_turn(
            session_id,
            turn_index + 1,
            move.kind,
            serialized_segments,
        )
        if move.kind == "WRAP_UP":
            raise LessonExit
        return advance_state(state, learner_input, move), turn_index + 2, True

    def _run_ready_deferred_reviews(
        self,
        pending: list[tuple[LessonSelection, dict[str, Any], int, int]],
        session_id: str,
        completed_primary_exercises: int,
    ) -> tuple[list[tuple[LessonSelection, dict[str, Any], int, int]], int]:
        remaining: list[tuple[LessonSelection, dict[str, Any], int, int]] = []
        completed = 0
        for original, exercise, failed_at, prior_hint_level in pending:
            if completed_primary_exercises - failed_at < 2:
                remaining.append((original, exercise, failed_at, prior_hint_level))
                continue
            self.output("\n[ОТЛОЖЕННОЕ ПОВТОРЕНИЕ ОШИБКИ]")
            deferred_selection = LessonSelection(
                mode="deferred_review",
                unit=original.unit,
                exercise=exercise,
                skill=exercise.get("skill") or original.skill or skill_for_exercise(exercise),
                exercises=(exercise,),
            )
            needs_another_rung = self._run_exercise(
                deferred_selection,
                session_id,
                exercise,
                0,
                0,
                prior_hint_level=prior_hint_level,
            )
            completed += 1
            if needs_another_rung:
                remaining.append(
                    (
                        original,
                        exercise,
                        completed_primary_exercises,
                        self.learner.last_attempt_hint_level(
                            _exercise_content_id(original.unit, exercise), exercise["id"]
                        ),
                    )
                )
        return remaining, completed

    def run_error_review(
        self,
        level: str = "A0",
        include_drafts: bool = False,
        *,
        days: int = 7,
    ) -> bool:
        plan = self.engine.plan_error_review(
            level=level,
            include_drafts=include_drafts,
            days=days,
            max_tags=2,
        )
        if not plan:
            self.output(
                f"За последние {days} дней нет ошибок, для которых в контенте есть "
                "объяснение common_mistakes и связанное упражнение."
            )
            return False

        tags = [item.tag for item in plan]
        session_id = self.learner.start_session(
            session_type="review",
            focus=f"error-review:{','.join(tags)}",
        )
        try:
            for index, item in enumerate(plan, start=1):
                is_draft = item.unit["metadata"].get(
                    "publication_status", "draft_unverified"
                ) not in {"machine_verified", "published"}
                marker = " — ЧЕРНОВИК, НЕ ПРОВЕРЕНО" if is_draft else ""
                mistake_label = _MISTAKE_LABELS_RU.get(item.tag, "причина пока не определена")
                self.output(f"\n[РАЗБОР ОШИБКИ: {mistake_label}{marker}]")
                self.output(f"Ошибок с этим тегом за неделю: {item.mistake_count}.")
                self.output(f"Ты ответил: {item.learner_answer}")
                self.output(
                    f"Похоже на частую путаницу: {_display_verified_answer(item.wrong, item.unit)}"
                )
                self.output(_display_verified_answer(item.explanation_ru, item.unit))
                selection = LessonSelection(
                    mode="error_review",
                    unit=item.unit,
                    exercise=item.exercise,
                    skill=item.skill,
                    exercises=(item.exercise,),
                )
                self._run_exercise(selection, session_id, item.exercise, index, len(plan))
        finally:
            self.learner.finish_session(
                session_id,
                summary=f"error_review:tags={','.join(tags)};exercises={len(plan)}",
            )
        self.output(f"\nРазбор ошибок завершён. Упражнений: {len(plan)}.")
        return True

    def _save_lesson_recap(
        self,
        session_id: str,
        *,
        level: str,
        include_drafts: bool,
        new_units: int,
        exercises: int,
        warmup_cards: int,
    ) -> None:
        performance = self.learner.get_session_performance(session_id)
        tags = performance["mistake_tags"]
        if tags:
            weakest_tag = max(tags, key=lambda tag: (tags[tag], tag))
            weakest_label = _MISTAKE_LABELS_RU.get(weakest_tag, _MISTAKE_LABELS_RU["unclassified"])
            weakness = f"Слабое место: {weakest_label}; ошибок: {tags[weakest_tag]}."
            tomorrow_focus = f"Что повторить завтра: {weakest_label}."
        else:
            weakness = "Слабое место: ошибок не зафиксировано."
            tomorrow_focus = "Что повторить завтра: карточки, назначенные FSRS."

        next_plan = self.engine.plan_lesson(
            level=level,
            include_drafts=include_drafts,
            max_new_units=1,
            max_exercises=4,
        )
        next_steps = []
        if next_plan and next_plan.reviews:
            next_steps.append(f"Карточек к повторению по FSRS: {len(next_plan.reviews)}.")
        if next_plan and next_plan.new_units:
            next_steps.append(
                f"Следующая новая единица: {next_plan.new_units[0].unit['title_ru']}."
            )
        if not next_steps:
            next_steps.append("Доступных следующих шагов пока нет.")
        next_step = " ".join(next_steps)

        now = datetime.now(UTC)
        what_went_well = (
            f"Что получилось: самостоятельно верно {performance['correct']} "
            f"из {performance['attempts']}; с подсказкой верно: "
            f"{performance['assisted_correct']}."
        )
        summary = (
            f"Итог урока. Новые единицы: {new_units}; упражнения: {exercises}; "
            f"карточки разминки: {warmup_cards}. "
            f"{what_went_well} "
            f"Попыток: {performance['attempts']}; самостоятельно верно: {performance['correct']}; "
            f"частично верно: {performance['partial']}; "
            f"верно с подсказкой: {performance['assisted_correct']}; "
            f"оценено моделью: {performance['model_correct']}; "
            f"доп. практика верно/частично/ошибок: {performance['practice_correct']}/"
            f"{performance['practice_partial']}/{performance['practice_incorrect']}; "
            f"с ошибкой: {performance['incorrect']}. {weakness} {tomorrow_focus} {next_step}"
        )
        self.learner.add_memory_note(
            category="session_summary",
            title=f"Итог урока {now:%Y-%m-%d %H:%M UTC}",
            content=summary,
            importance=2,
            tags=["lesson", *sorted(tags)],
            source_session_id=session_id,
            valid_until=now + timedelta(days=30),
        )
        self.output(f"\n{summary}")

    def _generate_teacher_turn(self, selection: LessonSelection) -> TeacherTurn:
        unit = selection.unit
        allowed_ids = {unit["id"], *unit["prerequisites"]}
        content_text_by_unit: dict[str, set[str]] = {}
        terms_by_unit: dict[str, set[str]] = {}
        known_terms: set[str] = set()
        published_ids: set[str] = set()

        for unit_id in allowed_ids:
            allowed_unit = self.engine.content.get_unit(unit_id)
            if allowed_unit is None:
                continue
            if allowed_unit["metadata"].get("publication_status") == "published":
                published_ids.add(unit_id)
            content_text_by_unit[unit_id] = {
                pattern["ja"] for pattern in allowed_unit["patterns"] if pattern["ja"]
            }
            terms = {
                value
                for value in (
                    allowed_unit["headword"],
                    allowed_unit["kana"],
                    allowed_unit["tts"],
                )
                if value
            }
            for pattern in allowed_unit["patterns"]:
                terms.update(value for value in (pattern["ja"], pattern["kana"]) if value)
            terms.update(strip_furigana(value) for value in tuple(terms))
            terms_by_unit[unit_id] = terms
            if unit_id in unit["prerequisites"]:
                known_terms.update(terms)

        context = {
            "level": unit["level"],
            "requested_turn_type": "teach",
            "unit": {
                "id": unit["id"],
                "title_ru": unit["title_ru"],
                "headword": unit["headword"],
                "kana": unit["kana"],
                "meaning_ru": unit["meaning_ru"],
                "explanation_ru": unit["explanation_ru"],
                "patterns": unit["patterns"],
            },
            "known_terms": sorted(known_terms),
            "grammar_progress": {
                pattern_id: sorted(skills)
                for pattern_id, skills in self.learner.get_grammar_pattern_progress().items()
            },
            "course_level_rank": self.engine.content.get_level_rank(unit["level"]),
            "allowed_unit_ids": sorted(allowed_ids),
            "exercises": [
                {
                    "id": exercise["id"],
                    "kind": exercise["kind"],
                    "prompt_ru": exercise["prompt_ru"],
                    "prompt_ja": exercise["prompt_ja"],
                }
                for exercise in selection.exercises
            ],
            "learner_context": self._learner_prompt_context(unit),
        }
        return self.model_gateway.generate_teacher_turn(
            model=self.model_name or "",
            context=context,
            allowed_unit_ids=allowed_ids,
            new_unit_ids={unit["id"]},
            published_unit_ids=published_ids,
            allowed_exercise_ids={exercise["id"] for exercise in selection.exercises},
            content_text_by_unit=content_text_by_unit,
            terms_by_unit=terms_by_unit,
            known_terms=known_terms,
            fallback_unit={**unit, "exercises": list(selection.exercises)},
        )

    def _learner_prompt_context(self, unit: dict[str, Any]) -> dict[str, Any]:
        profile = self.learner.get_profile()
        if profile is not None:
            profile = {
                key: profile[key]
                for key in (
                    "display_name",
                    "native_language",
                    "target_language",
                    "current_level",
                    "long_term_goal",
                    "preferences",
                )
            }

        query = unit.get("headword") or unit.get("title_ru", "")
        notes = self.learner.search_memory_notes(query, limit=5) if query else []
        if len(notes) < 3:
            known_ids = {note["id"] for note in notes}
            notes.extend(
                note
                for note in self.learner.list_memory_notes(limit=5)
                if note["id"] not in known_ids
            )
        note_context = [
            {
                "category": note["category"],
                "title": note["title"],
                "content": note["content"][:500],
                "importance": note["importance"],
                "tags": note["tags"],
            }
            for note in notes[:5]
        ]

        mistakes = Counter(
            item["tag"] for item in self.learner.list_recent_mistakes(days=7, limit=1000)
        )
        recent_error_tags = [{"tag": tag, "count": count} for tag, count in mistakes.most_common(2)]
        performance = {
            skill: {"correct": correct, "total": total}
            for skill, (correct, total) in self.learner.get_recent_skill_performance(
                limit=50
            ).items()
        }
        due_cards = Counter(card["skill"] for card in self.learner.list_due_cards(limit=50))
        return {
            "profile": profile,
            "due_card_skills": dict(due_cards),
            "recent_error_tags": recent_error_tags,
            "skill_performance": performance,
            "memory_notes": note_context,
        }

    def _show_teacher_turn(self, turn: TeacherTurn, is_draft: bool) -> None:
        self.output(f"[УВЕРЕННОСТЬ: {turn.confidence}]")
        if is_draft:
            self.output("[МАТЕРИАЛ КУРСА: ЧЕРНОВИК, НЕ ПРОВЕРЕНО]")
        for segment in turn.ja:
            self.output(f"Японский: {segment['text']}")
        self.output(turn.ru)
        if turn.fallback_used:
            self.output("Использован резервный ответ из контента.")

    def _show_material(self, selection: LessonSelection, is_draft: bool) -> None:
        unit = selection.unit
        if is_draft:
            self.output("[ПРЕДПРОСМОТР — ЧЕРНОВИК, НЕ ПРОВЕРЕНО]")
        else:
            self.output("[УРОК]" if selection.mode == "lesson" else "[ПОВТОРЕНИЕ]")
        self.output(f"\n{unit['title_ru']}")
        if unit["headword"]:
            self.output(f"Японский: {unit['headword']}")
        if unit["kana"] and unit["kana"] != unit["headword"]:
            self.output(f"Чтение: {unit['kana']}")
        if unit["meaning_ru"]:
            self.output(f"Значение: {unit['meaning_ru']}")
        self.output(unit["explanation_ru"])
        if unit["patterns"]:
            pattern = unit["patterns"][0]
            self.output(f"Пример: {pattern['ja']} — {pattern['ru']}")

    def _run_exercise(
        self,
        selection: LessonSelection,
        session_id: str,
        exercise: dict[str, Any],
        index: int,
        total: int,
        *,
        prior_hint_level: int = 0,
    ) -> bool:
        unit = selection.unit
        skill = exercise.get("skill") or selection.skill or skill_for_exercise(exercise)
        if selection.mode == "deferred_review":
            self.output("\nОтложенное повторение:")
        else:
            self.output(f"\nЗадание {index}/{total}:")
        prompt = exercise["prompt_ru"] or exercise["prompt_ja"] or exercise["kind"]
        if exercise["prompt_ja"] and exercise["prompt_ru"]:
            self.output(f"{exercise['prompt_ja']} — {exercise['prompt_ru']}")
        else:
            self.output(prompt)
        choices = _ordered_choices(exercise.get("choices", []), session_id, exercise["id"])
        for choice_index, choice in enumerate(choices, start=1):
            self.output(f"{choice_index}) {choice}")
        content_id = _exercise_content_id(unit, exercise)
        existing_card = self.learner.get_card(content_id, skill)
        answer_started = time.perf_counter()
        answer = self.input("Ответ: ")
        duration_ms = max(0, round((time.perf_counter() - answer_started) * 1000))
        if answer.strip().casefold() == "/выход":
            raise LessonExit
        if answer.strip().casefold() in {"не знаю", "не знаю."}:
            next_hint_level = min(2, prior_hint_level + 1)
            reveal_answer = (
                selection.mode in {"review", "deferred_review"} and prior_hint_level >= 2
            )
            self.learner.record_attempt(
                session_id=session_id,
                content_id=content_id,
                exercise_id=exercise["id"],
                skill=skill,
                prompt=prompt,
                answer=answer,
                outcome="incorrect",
                hint_level=next_hint_level,
                revealed=reveal_answer,
                schedule_rating=(
                    1
                    if exercise.get("schedule_eligible", exercise.get("mastery_eligible", True))
                    else None
                ),
                duration_ms=duration_ms,
                mastery_eligible=exercise.get("mastery_eligible", True),
            )
            self.output("Отметил для повторения; это не записано как ошибка.")
            if reveal_answer:
                accepted_values = _answer_values(exercise.get("accept", []))
                if accepted_values:
                    self.output(
                        f"Ответ: {_display_verified_answer(accepted_values[0], selection.unit)}."
                    )
                return False
            hint = _hint_for_level(
                exercise,
                next_hint_level,
                selection.unit,
                verified_distractor=(
                    self._verified_hint_distractor(selection.unit, exercise)
                    if next_hint_level >= 2
                    else None
                ),
            )
            self.output(f"Подсказка {next_hint_level}: {hint}")
            return bool(exercise.get("schedule_eligible", exercise.get("mastery_eligible", True)))
        accepted = exercise["accept"]
        accepted_values = _answer_values(accepted)
        answer_for_record = _resolve_choice(answer, choices)
        answer_options = {
            "accept_partial": exercise.get("accept_partial", []),
            "allow_romaji": (
                exercise.get("answer_mode") == "kana_transcription"
                or exercise["kind"] in {"kana_to_sound_ru", "kana_to_reading"}
            ),
        }
        answer_outcome = evaluate_answer_outcome(answer_for_record, accepted, **answer_options)
        if exercise["kind"] == "free_text" and answer_outcome == "incorrect":
            self._run_free_text_exercise(
                selection,
                session_id,
                exercise,
                prompt,
                answer,
                skill,
                existing_card,
                duration_ms,
            )
            return False
        mistake_tag = (
            classify_mistake_tag(unit.get("common_mistakes", []), answer_for_record)
            if answer_outcome == "incorrect"
            else None
        )
        schedule_rating = None
        if exercise.get("schedule_eligible", exercise.get("mastery_eligible", True)):
            if answer_outcome == "partial":
                schedule_rating = 2
            elif selection.mode == "deferred_review":
                schedule_rating = 2 if answer_outcome == "correct" else 1
            elif selection.mode == "review":
                if answer_outcome == "correct":
                    schedule_rating = (
                        2
                        if prior_hint_level > 0
                        else 4
                        if duration_ms <= FAST_REVIEW_EASY_THRESHOLD_MS
                        else 3
                    )
                else:
                    schedule_rating = 1
            elif selection.mode == "lesson" and (
                existing_card is None or not existing_card["schedule_enabled"]
            ):
                schedule_rating = 3 if answer_outcome == "correct" else 1
        next_hint_level = (
            prior_hint_level if answer_outcome == "correct" else min(2, prior_hint_level + 1)
        )
        reveal_answer = (
            answer_outcome != "correct"
            and selection.mode in {"review", "deferred_review"}
            and prior_hint_level >= 2
        )
        first = self.learner.record_attempt(
            session_id=session_id,
            content_id=content_id,
            exercise_id=exercise["id"],
            skill=skill,
            prompt=prompt,
            answer=answer_for_record,
            outcome=answer_outcome,
            schedule_rating=schedule_rating,
            mistake_tag=mistake_tag,
            mistake_detail=(
                "Первый ответ не совпал с допустимыми вариантами"
                if answer_outcome == "incorrect"
                else ""
            ),
            hint_level=next_hint_level,
            revealed=reveal_answer,
            duration_ms=duration_ms,
            mastery_eligible=exercise.get("mastery_eligible", True),
        )
        if answer_outcome == "correct":
            self.output("Верно.")
            if first["review"] is not None:
                self.output(f"Следующее повторение запланировано FSRS: {first['review']['due']}")
            return False

        if answer_outcome == "partial":
            self.output("Частично верно. Уточним ответ и вернёмся к нему позже.")

        if reveal_answer:
            self.output(
                f"Ответ: {_display_verified_answer(accepted_values[0], selection.unit)}. "
                "Не засчитываем освоение; карточка вернётся по FSRS."
            )
            return False

        hint = _hint_for_level(
            exercise,
            next_hint_level,
            selection.unit,
            verified_distractor=(
                self._verified_hint_distractor(selection.unit, exercise)
                if next_hint_level >= 2
                else None
            ),
        )
        self.output(f"Подсказка {next_hint_level}: {hint}")
        self.output(
            "Не повторяем это задание сразу. Вернёмся к нему после нескольких других упражнений."
        )
        return bool(exercise.get("schedule_eligible", exercise.get("mastery_eligible", True)))

    def _verified_hint_distractor(
        self, unit: dict[str, Any], exercise: dict[str, Any]
    ) -> str | None:
        if self.engine is None or not hasattr(self.engine, "content"):
            return None
        accepted = {normalize_answer(value) for value in _answer_values(exercise.get("accept", []))}
        kind = exercise.get("kind")
        if not kind:
            return None
        level = str(unit.get("level", "A0"))
        for module in self.engine.content.list_modules(level):
            for candidate_unit in self.engine.content.list_units(module["id"]):
                if candidate_unit["id"] == unit["id"]:
                    continue
                if candidate_unit["metadata"].get("publication_status") not in {
                    "machine_verified",
                    "published",
                }:
                    continue
                for candidate_exercise in candidate_unit.get("exercises", []):
                    if candidate_exercise.get("kind") != kind:
                        continue
                    for candidate in _answer_values(candidate_exercise.get("accept", [])):
                        if normalize_answer(candidate) not in accepted:
                            return candidate
        return None

    def _run_free_text_exercise(
        self,
        selection: LessonSelection,
        session_id: str,
        exercise: dict[str, Any],
        prompt: str,
        answer: str,
        skill: str,
        existing_card: dict[str, Any] | None,
        duration_ms: int = 0,
    ) -> None:
        if self.model_gateway is None or not self.model_name:
            self.output(
                "Свободный ответ требует локальной модели. Запусти урок с параметром --model."
            )
            return

        unit = selection.unit
        known_terms, allowed_corrections = self._feedback_scope(unit)
        feedback = self._request_feedback(
            unit,
            exercise,
            prompt,
            answer,
            known_terms,
            allowed_corrections,
        )
        if feedback.fallback_used:
            self.output(
                "Ответ не удалось проверить: локальная модель не дала надёжной оценки. "
                "Попытка не засчитана и карточка не изменена."
            )
            return
        self.output(
            "[ОЦЕНКА МОДЕЛИ — ПРЕДВАРИТЕЛЬНАЯ; НЕ ЯВЛЯЕТСЯ ПОДТВЕРЖДЕНИЕМ ЯЗЫКОВОЙ КОРРЕКТНОСТИ]"
        )
        if feedback.outcome == "correct":
            # A model-only judgement is a weak signal, not verified mastery.
            self.output(feedback.explanation_ru)
            self.learner.record_attempt(
                session_id=session_id,
                content_id=_exercise_content_id(unit, exercise),
                exercise_id=exercise["id"],
                skill=skill,
                prompt=prompt,
                answer=answer,
                outcome="correct",
                checked_by="model",
                duration_ms=duration_ms,
                mastery_eligible=exercise.get("mastery_eligible", True),
                schedule_rating=(
                    2
                    if exercise.get("schedule_eligible", exercise.get("mastery_eligible", True))
                    and (selection.mode == "review" or existing_card is None)
                    else None
                ),
            )
            return

        self.learner.record_attempt(
            session_id=session_id,
            content_id=_exercise_content_id(unit, exercise),
            exercise_id=exercise["id"],
            skill=skill,
            prompt=prompt,
            answer=answer,
            outcome=feedback.outcome,
            checked_by="model",
            schedule_rating=(
                1
                if exercise.get("schedule_eligible", exercise.get("mastery_eligible", True))
                else None
            ),
            mastery_eligible=exercise.get("mastery_eligible", True),
            mistake_tag=feedback.tag
            or classify_mistake_tag(unit.get("common_mistakes", []), answer),
            mistake_detail=feedback.detail,
            revealed=True,
        )
        self.output(feedback.explanation_ru)
        if feedback.corrected_ja:
            if feedback.correction_confidence in {
                "проверено кодом",
                "проверено ограниченным набором правил",
            }:
                self.output(
                    "Вариант прошёл ограниченные кодовые проверки "
                    f"(грамматика полностью не проверена): {feedback.corrected_ja}"
                )
            else:
                self.output(
                    f"Предложенный вариант (грамматика не подтверждена): {feedback.corrected_ja}"
                )
        self.output("Вернёмся к этому позже.")

    def _feedback_scope(self, unit: dict[str, Any]) -> tuple[set[str], set[str]]:
        known_terms: set[str] = set()
        for unit_id in [unit["id"], *unit["prerequisites"]]:
            source_unit = self.engine.content.get_unit(unit_id)
            if source_unit is None:
                continue
            known_terms.update(
                value
                for value in (
                    source_unit["headword"],
                    source_unit["kana"],
                    source_unit["tts"],
                )
                if value
            )
            for pattern in source_unit["patterns"]:
                known_terms.update(value for value in (pattern["ja"], pattern["kana"]) if value)
                known_terms.update(
                    strip_furigana(value) for value in (pattern["ja"], pattern["kana"]) if value
                )
            known_terms.update(strip_furigana(value) for value in tuple(known_terms))
        allowed_corrections = {
            value
            for value in (
                unit["headword"],
                unit["kana"],
                *(pattern["ja"] for pattern in unit["patterns"]),
            )
            if value
        }
        return known_terms, allowed_corrections

    def _request_feedback(
        self,
        unit: dict[str, Any],
        exercise: dict[str, Any],
        prompt: str,
        answer: str,
        known_terms: set[str],
        allowed_corrections: set[str],
    ) -> ModelFeedback:
        fallback_correction = next(iter(sorted(allowed_corrections)), unit["headword"])
        fallback = ModelFeedback(
            outcome="incorrect",
            tag=mistake_tag_for_exercise(exercise["kind"]),
            detail="model-fallback",
            corrected_ja=fallback_correction,
            explanation_ru=unit["explanation_ru"],
            attempts=0,
            fallback_used=True,
            metrics={},
        )
        return self.model_gateway.generate_feedback(
            model=self.model_name or "",
            context={
                "level": unit["level"],
                "grammar_progress": {
                    pattern_id: sorted(skills)
                    for pattern_id, skills in self.learner.get_grammar_pattern_progress().items()
                },
                "course_level_rank": self.engine.content.get_level_rank(unit["level"]),
                "unit_id": unit["id"],
                "task": prompt,
                "prompt_ja": exercise["prompt_ja"],
                "learner_answer": answer,
                "course_reference": [
                    {"ja": pattern["ja"], "ru": pattern["ru"]} for pattern in unit["patterns"]
                ],
            },
            known_terms=known_terms,
            allowed_corrections=allowed_corrections,
            fallback=fallback,
        )
