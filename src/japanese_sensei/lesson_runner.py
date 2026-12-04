"""A code-first interactive lesson runner for the local CLI."""

from __future__ import annotations

import hashlib
import random
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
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

FAST_REVIEW_EASY_THRESHOLD_MS = 3_000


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
    ) -> bool:
        if max_new_units not in {1, 2, 3}:
            raise ValueError("max_new_units must be between 1 and 3")
        if max_exercises not in {4, 5, 6}:
            raise ValueError("max_exercises must be between 4 and 6")
        plan = self.engine.plan_lesson(
            level=level,
            include_drafts=include_drafts,
            max_new_units=max_new_units,
            max_exercises=max_exercises,
        )
        if plan is None:
            self.output(
                f"Для уровня {level} сейчас нет доступных опубликованных материалов "
                "или карточек к повторению."
            )
            return False

        is_lesson = bool(plan.new_units)
        first_unit = plan.new_units[0].unit if is_lesson else plan.reviews[0].unit
        session_id = self.learner.start_session(
            session_type="lesson" if is_lesson else "review",
            focus=first_unit["id"],
            model_provider="ollama" if self.model_gateway is not None else "",
            model_name=self.model_name or "",
        )
        unit_ids: list[str] = []
        reviewed_cards: list[int] = []
        exercise_count = 0
        primary_exercise_count = 0
        deferred_exercises: list[tuple[LessonSelection, dict[str, Any], int, int]] = []
        try:
            # Due cards are a short warm-up, not a reason to postpone new material.
            for review_index, selection in enumerate(plan.reviews, start=1):
                unit = selection.unit
                is_draft = (
                    unit["metadata"].get("publication_status", "draft_unverified") != "published"
                )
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
                )
                exercise_count += 1
                if needs_deferred_review and selection.exercise.get("mastery_eligible", True):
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

            new_exercise_index = 0
            for selection in plan.new_units:
                unit = selection.unit
                self.learner.introduce_grammar_patterns_for_unit(unit["id"])
                is_draft = (
                    unit["metadata"].get("publication_status", "draft_unverified") != "published"
                )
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
                    exercise_count += 1
                    if needs_deferred_review and exercise.get("mastery_eligible", True):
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
        else:
            self._save_lesson_recap(
                session_id,
                level=level,
                include_drafts=include_drafts,
                new_units=len(unit_ids),
                exercises=exercise_count,
                warmup_cards=len(reviewed_cards),
            )
        return True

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
                skill=skill_for_exercise(exercise),
                exercises=(exercise,),
            )
            self._run_exercise(
                deferred_selection,
                session_id,
                exercise,
                0,
                0,
                allow_retry=False,
                prior_hint_level=prior_hint_level,
            )
            completed += 1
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
                is_draft = (
                    item.unit["metadata"].get("publication_status", "draft_unverified")
                    != "published"
                )
                marker = " — ЧЕРНОВИК, НЕ ПРОВЕРЕНО" if is_draft else ""
                self.output(f"\n[РАЗБОР ОШИБКИ: {item.tag}{marker}]")
                self.output(f"Ошибок с этим тегом за неделю: {item.mistake_count}.")
                self.output(f"Ты ответил: {item.learner_answer}")
                self.output(f"Похоже на частую путаницу: {item.wrong}")
                self.output(item.explanation_ru)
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
            weakness = f"Слабое место: {weakest_tag}; ошибок с этим тегом: {tags[weakest_tag]}."
        else:
            weakness = "Слабое место: ошибок не зафиксировано."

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
        summary = (
            f"Итог урока. Новые единицы: {new_units}; упражнения: {exercises}; "
            f"карточки разминки: {warmup_cards}. "
            f"Попыток: {performance['attempts']}; самостоятельно верно: {performance['correct']}; "
            f"частично верно: {performance['partial']}; "
            f"верно с подсказкой: {performance['assisted_correct']}; "
            f"оценено моделью: {performance['model_correct']}; "
            f"доп. практика верно/частично/ошибок: {performance['practice_correct']}/"
            f"{performance['practice_partial']}/{performance['practice_incorrect']}; "
            f"с ошибкой: {performance['incorrect']}. {weakness} {next_step}"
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
        allow_retry: bool = True,
        prior_hint_level: int = 0,
    ) -> bool:
        unit = selection.unit
        skill = skill_for_exercise(exercise)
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
            self.learner.record_attempt(
                session_id=session_id,
                content_id=content_id,
                exercise_id=exercise["id"],
                skill=skill,
                prompt=prompt,
                answer=answer,
                outcome="incorrect",
                hint_level=prior_hint_level if selection.mode == "deferred_review" else 0,
                schedule_rating=(
                    1
                    if exercise.get("schedule_eligible", exercise.get("mastery_eligible", True))
                    else None
                ),
                duration_ms=duration_ms,
                mastery_eligible=exercise.get("mastery_eligible", True),
            )
            self.output("Отметил для повторения. Это не записано как ошибка.")
            return bool(allow_retry and exercise.get("mastery_eligible", True))
        accepted = exercise["accept"]
        answer_for_record = _resolve_choice(answer, choices)
        answer_options = {
            "accept_partial": exercise.get("accept_partial", []),
            "allow_romaji": exercise["kind"] in {"kana_to_sound_ru", "kana_to_reading"},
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
            if selection.mode == "deferred_review":
                schedule_rating = 2 if answer_outcome == "correct" else 1
            elif selection.mode == "review":
                if answer_outcome == "correct":
                    schedule_rating = 4 if duration_ms <= FAST_REVIEW_EASY_THRESHOLD_MS else 3
                else:
                    schedule_rating = 1
            elif selection.mode == "lesson" and (
                existing_card is None or not existing_card["schedule_enabled"]
            ):
                schedule_rating = 3 if answer_outcome == "correct" else 1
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
            hint_level=(
                2
                if selection.mode == "deferred_review" and answer_outcome != "correct"
                else prior_hint_level
                if selection.mode == "deferred_review"
                else 1
                if answer_outcome != "correct" and exercise.get("hint_ru")
                else 0
            ),
            revealed=selection.mode == "deferred_review" and answer_outcome != "correct",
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

        if not allow_retry:
            self.output(
                f"Ответ: {accepted[0]}. Не засчитываем освоение; карточка вернётся по FSRS."
            )
            return False

        hint = exercise.get("hint_ru", "")
        if hint:
            self.output(f"Подсказка: {hint}")
        else:
            self.output("Пока нет. Подумай ещё раз; правильный ответ пока не показываю.")
        self.output(
            "Не повторяем это задание сразу. Вернёмся к нему после нескольких других упражнений."
        )
        return bool(exercise.get("mastery_eligible", True))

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
