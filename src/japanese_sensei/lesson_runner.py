"""A code-first interactive lesson runner for the local CLI."""

from __future__ import annotations

import re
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


def normalize_answer(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    normalized = re.sub(r"[\s\u3000]+", "", normalized)
    punctuation = r".,!?;:。、「」『』()（）!?！？"
    return re.sub(rf"^[{punctuation}]+|[{punctuation}]+$", "", normalized)


def evaluate_answer(answer: str, accepted: list[str]) -> bool:
    normalized = normalize_answer(answer)
    return bool(normalized) and normalized in {normalize_answer(item) for item in accepted}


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
                self._run_exercise(
                    selection,
                    session_id,
                    selection.exercise,
                    review_index,
                    len(plan.reviews),
                )

            for selection in plan.new_units:
                unit = selection.unit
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
                    self._run_exercise(
                        selection,
                        session_id,
                        exercise,
                        exercise_count + 1,
                        max_exercises,
                    )
                    exercise_count += 1
        finally:
            summary = (
                f"{'lesson' if is_lesson else 'review'}:units={','.join(unit_ids)};"
                f"reviews={','.join(str(item) for item in reviewed_cards)};"
                f"exercises={exercise_count}"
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
                self.output(f"Типичная ошибка: {item.wrong}")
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
            f"Попыток: {performance['attempts']}; верно: {performance['correct']}; "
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
    ) -> None:
        unit = selection.unit
        skill = skill_for_exercise(exercise["kind"])
        self.output(f"\nЗадание {index}/{total}:")
        prompt = exercise["prompt_ru"] or exercise["prompt_ja"] or exercise["kind"]
        if exercise["prompt_ja"] and exercise["prompt_ru"]:
            self.output(f"{exercise['prompt_ja']} — {exercise['prompt_ru']}")
        else:
            self.output(prompt)
        if exercise["hint_ru"]:
            self.output(f"Подсказка: {exercise['hint_ru']}")

        existing_card = self.learner.get_card(unit["id"], skill)
        answer = self.input("Ответ: ")
        accepted = exercise["accept"]
        correct = evaluate_answer(answer, accepted)
        if exercise["kind"] == "free_text" and not correct:
            self._run_free_text_exercise(
                selection,
                session_id,
                exercise,
                prompt,
                answer,
                skill,
                existing_card,
            )
            return
        rating = 3 if correct else 1
        mistake_tag = mistake_tag_for_exercise(exercise["kind"])
        schedule_rating = (
            rating
            if correct
            and (
                selection.mode == "review" or (selection.mode == "lesson" and existing_card is None)
            )
            else None
        )
        first = self.learner.record_attempt(
            session_id=session_id,
            content_id=unit["id"],
            exercise_id=exercise["id"],
            skill=skill,
            prompt=prompt,
            answer=answer,
            outcome="correct" if correct else "incorrect",
            schedule_rating=schedule_rating,
            mistake_tag=None if correct else mistake_tag,
            mistake_detail="" if correct else "Первый ответ не совпал с допустимыми вариантами",
        )
        if correct:
            self.output("Верно.")
            if first["review"] is not None:
                self.output(f"Следующее повторение запланировано FSRS: {first['review']['due']}")
            return

        self.output(f"Пока нет. Допустимый ответ: {accepted[0]}")
        retry = self.input("Попробуй ещё раз: ")
        retry_correct = evaluate_answer(retry, accepted)
        retry_schedule_rating = None
        if selection.mode == "review" or (selection.mode == "lesson" and existing_card is None):
            # A new card is scheduled from the final outcome: Hard after a
            # successful retry, Again if the retry is also incorrect. Due cards
            # are likewise reviewed only once, after the final answer.
            retry_schedule_rating = 2 if retry_correct else 1
        self.learner.record_attempt(
            session_id=session_id,
            content_id=unit["id"],
            exercise_id=exercise["id"],
            skill=skill,
            prompt=prompt,
            answer=retry,
            outcome="correct" if retry_correct else "incorrect",
            schedule_rating=retry_schedule_rating,
            mistake_tag=None if retry_correct else mistake_tag,
            mistake_detail="Повторная попытка также не совпала с допустимыми вариантами",
        )
        if retry_correct:
            self.output("Верно. Записал успешную попытку; карточка уже поставлена на повторение.")
        else:
            self.output(f"Пока не получилось. Правильный вариант: {accepted[0]}")

    def _run_free_text_exercise(
        self,
        selection: LessonSelection,
        session_id: str,
        exercise: dict[str, Any],
        prompt: str,
        answer: str,
        skill: str,
        existing_card: dict[str, Any] | None,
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
        if feedback.outcome == "correct":
            rating = 3
            self.output(feedback.explanation_ru)
            self.learner.record_attempt(
                session_id=session_id,
                content_id=unit["id"],
                exercise_id=exercise["id"],
                skill=skill,
                prompt=prompt,
                answer=answer,
                outcome="correct",
                checked_by="model",
                schedule_rating=(
                    rating if selection.mode == "review" or existing_card is None else None
                ),
            )
            return

        self.output(feedback.explanation_ru)
        self.output(f"Исправленный вариант: {feedback.corrected_ja}")
        self.learner.record_attempt(
            session_id=session_id,
            content_id=unit["id"],
            exercise_id=exercise["id"],
            skill=skill,
            prompt=prompt,
            answer=answer,
            outcome=feedback.outcome,
            checked_by="model",
            mistake_tag=feedback.tag or mistake_tag_for_exercise(exercise["kind"]),
            mistake_detail=feedback.detail,
        )

        retry = self.input("Попробуй ещё раз: ")
        accepted = exercise["accept"]
        if accepted and evaluate_answer(retry, accepted):
            retry_outcome = "correct"
            retry_feedback = None
        else:
            retry_feedback = self._request_feedback(
                unit,
                exercise,
                prompt,
                retry,
                known_terms,
                allowed_corrections,
            )
            retry_outcome = retry_feedback.outcome

        retry_rating = {"correct": 2, "partial": 2, "incorrect": 1}[retry_outcome]
        retry_tag = retry_feedback.tag if retry_feedback is not None else None
        retry_detail = retry_feedback.detail if retry_feedback is not None else ""
        if retry_feedback is not None and retry_feedback.fallback_used:
            self.output(
                "Повторный ответ не удалось проверить. Он не засчитан; карточка не изменена."
            )
            return
        retry_checked_by = "code" if retry_feedback is None else "model"
        self.learner.record_attempt(
            session_id=session_id,
            content_id=unit["id"],
            exercise_id=exercise["id"],
            skill=skill,
            prompt=prompt,
            answer=retry,
            outcome=retry_outcome,
            checked_by=retry_checked_by,
            schedule_rating=(
                retry_rating if selection.mode == "review" or existing_card is None else None
            ),
            mistake_tag=retry_tag if retry_outcome != "correct" else None,
            mistake_detail=retry_detail,
        )
        if retry_outcome == "correct":
            self.output("Верно. Записал успешную попытку.")
        elif retry_feedback is not None:
            self.output(retry_feedback.explanation_ru)
            self.output(f"Правильный вариант: {retry_feedback.corrected_ja}")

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
