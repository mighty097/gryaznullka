"""Deterministic selection of new content and due FSRS reviews."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.error_tags import mistake_tag_for_exercise
from japanese_sensei.learner_store import LearnerStore


def skill_for_exercise(kind: str) -> str:
    mapping = {
        "sound_ru_to_kana": "write",
        "spell_kana": "write",
        "ja_to_ru": "recognize",
        "kana_to_ru": "recognize",
        "kana_to_sound_ru": "recognize",
        "identify_kana": "recall",
        "copy_kana": "write",
        "ru_to_ja": "recall",
        "meaning_to_kana": "write",
        "listen_to_meaning": "listen",
        "speak_from_prompt": "speak",
    }
    return mapping.get(kind, "recall")


@dataclass(frozen=True, slots=True)
class LessonSelection:
    mode: str
    unit: dict[str, Any]
    exercise: dict[str, Any]
    skill: str
    card_id: int | None = None
    exercises: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class LessonPlan:
    reviews: tuple[LessonSelection, ...]
    new_units: tuple[LessonSelection, ...]


@dataclass(frozen=True, slots=True)
class ErrorReviewItem:
    tag: str
    mistake_count: int
    unit: dict[str, Any]
    exercise: dict[str, Any]
    skill: str
    wrong: str
    explanation_ru: str


class ContentCurriculumEngine:
    """Selects only the next curriculum item or a card that is actually due."""

    def __init__(self, content: ContentRepository, learner: LearnerStore) -> None:
        self.content = content
        self.learner = learner

    def next_activity(
        self, level: str = "A0", include_drafts: bool = False
    ) -> LessonSelection | None:
        due_selection = self._next_due_review(include_drafts)
        if due_selection is not None:
            return due_selection

        for module in self.content.list_modules(level):
            for unit in self.content.list_units(module["id"]):
                if not self._is_available(unit, include_drafts):
                    continue
                if any(
                    not self._unit_completed(prerequisite) for prerequisite in unit["prerequisites"]
                ):
                    continue
                if self._unit_completed(unit["id"]):
                    continue
                completed_skills = {
                    skill
                    for skill in {skill_for_exercise(item["kind"]) for item in unit["exercises"]}
                    if self.learner.has_successful_skill(unit["id"], skill)
                }
                pending_exercises = tuple(
                    item
                    for item in unit["exercises"]
                    if skill_for_exercise(item["kind"]) not in completed_skills
                )
                if not pending_exercises:
                    continue
                exercise = pending_exercises[0]
                return LessonSelection(
                    mode="lesson",
                    unit=unit,
                    exercise=exercise,
                    skill=skill_for_exercise(exercise["kind"]),
                    exercises=pending_exercises,
                )
        return None

    def plan_lesson(
        self,
        level: str = "A0",
        include_drafts: bool = False,
        *,
        max_new_units: int = 1,
        max_exercises: int = 4,
        max_warmup_reviews: int = 5,
    ) -> LessonPlan | None:
        """Build a deterministic lesson batch with review warm-up and skill balance."""
        if max_new_units not in {1, 2, 3}:
            raise ValueError("max_new_units must be between 1 and 3")
        if max_exercises not in {4, 5, 6}:
            raise ValueError("max_exercises must be between 4 and 6")
        if not 1 <= max_warmup_reviews <= 5:
            raise ValueError("max_warmup_reviews must be between 1 and 5")

        review_selections: list[LessonSelection] = []
        for card in self.learner.list_due_cards(limit=100000):
            selection = self._selection_for_card(card, include_drafts)
            if selection is None:
                continue
            review_selections.append(selection)
            if len(review_selections) == max_warmup_reviews:
                break
        reviews = tuple(review_selections)
        candidates: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
        for module in self.content.list_modules(level):
            for unit in self.content.list_units(module["id"]):
                if not self._is_available(unit, include_drafts):
                    continue
                if any(
                    not self._unit_completed(prerequisite) for prerequisite in unit["prerequisites"]
                ):
                    continue
                if self._unit_completed(unit["id"]):
                    continue
                completed_skills = {
                    skill
                    for skill in {skill_for_exercise(item["kind"]) for item in unit["exercises"]}
                    if self.learner.has_successful_skill(unit["id"], skill)
                }
                pending = [
                    item
                    for item in unit["exercises"]
                    if skill_for_exercise(item["kind"]) not in completed_skills
                ]
                if pending:
                    candidates.append((unit, pending))
                if len(candidates) == max_new_units:
                    break
            if len(candidates) == max_new_units:
                break

        if not candidates:
            return LessonPlan(reviews=reviews, new_units=()) if reviews else None
        # A lesson warm-up is intentionally a short block of 3–5 cards. If
        # fewer than three are due, finish that small review batch separately
        # instead of interrupting it with new material.
        if reviews and len(reviews) < 3:
            return LessonPlan(reviews=reviews, new_units=())

        performance = self.learner.get_recent_skill_performance()
        skill_counts: dict[str, int] = {}
        selected_by_unit: list[list[dict[str, Any]]] = [[] for _ in candidates]
        unit_skill_counts: list[dict[str, int]] = [{} for _ in candidates]
        total_selected = 0

        # Round-robin across units. Within each unit, prefer a less-used skill,
        # then the skill with lower recent accuracy, then source exercise order.
        while total_selected < max_exercises:
            added_in_round = False
            for index, (_, pending) in enumerate(candidates):
                if total_selected >= max_exercises:
                    break
                available = [
                    (position, exercise)
                    for position, exercise in enumerate(pending)
                    if exercise["id"] not in {item["id"] for item in selected_by_unit[index]}
                ]
                if not available:
                    continue

                def priority(
                    item: tuple[int, dict[str, Any]],
                    unit_index: int = index,
                ) -> tuple[int, int, float, int]:
                    position, exercise = item
                    skill = skill_for_exercise(exercise["kind"])
                    correct, attempts = performance.get(skill, (0, 0))
                    accuracy = correct / attempts if attempts else 1.0
                    return (
                        unit_skill_counts[unit_index].get(skill, 0),
                        skill_counts.get(skill, 0),
                        accuracy,
                        position,
                    )

                _, chosen = min(available, key=priority)
                skill = skill_for_exercise(chosen["kind"])
                selected_by_unit[index].append(chosen)
                skill_counts[skill] = skill_counts.get(skill, 0) + 1
                unit_skill_counts[index][skill] = unit_skill_counts[index].get(skill, 0) + 1
                total_selected += 1
                added_in_round = True
            if not added_in_round:
                break

        new_units = tuple(
            LessonSelection(
                mode="lesson",
                unit=unit,
                exercise=exercises[0],
                skill=skill_for_exercise(exercises[0]["kind"]),
                exercises=tuple(exercises),
            )
            for (unit, _), exercises in zip(candidates, selected_by_unit, strict=True)
            if exercises
        )
        return LessonPlan(reviews=reviews, new_units=new_units)

    def plan_error_review(
        self,
        level: str = "A0",
        include_drafts: bool = False,
        *,
        days: int = 7,
        max_tags: int = 2,
    ) -> tuple[ErrorReviewItem, ...]:
        """Select exercises for the two most frequent recent mistake tags."""
        if days < 1:
            raise ValueError("days must be at least 1")
        if max_tags not in {1, 2}:
            raise ValueError("max_tags must be 1 or 2")

        mistakes = self.learner.list_recent_mistakes(days=days)
        eligible: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]] = []
        for mistake in mistakes:
            unit = self.content.get_unit(mistake["content_id"])
            if (
                unit is None
                or unit["level"].upper() != level.upper()
                or not self._is_available(unit, include_drafts)
            ):
                continue
            explanation = next(
                (item for item in unit["common_mistakes"] if item["tag"] == mistake["tag"]),
                None,
            )
            if explanation is None:
                continue
            exercise = next(
                (
                    item
                    for item in unit["exercises"]
                    if (
                        item["id"] == mistake["exercise_id"]
                        if mistake["exercise_id"]
                        else skill_for_exercise(item["kind"]) == mistake["skill"]
                    )
                    and item["accept"]
                    and item["kind"] != "free_text"
                    and mistake_tag_for_exercise(item["kind"]) == mistake["tag"]
                ),
                None,
            )
            if exercise is not None:
                eligible.append((mistake, unit, explanation, exercise))

        counts = Counter(item[0]["tag"] for item in eligible)
        top_tags = sorted(counts, key=lambda tag: (-counts[tag], tag))[:max_tags]
        selected: list[ErrorReviewItem] = []
        used_exercises: set[tuple[str, str]] = set()

        for tag in top_tags:
            for mistake, unit, explanation, exercise in eligible:
                if mistake["tag"] != tag:
                    continue
                exercise_key = (unit["id"], exercise["id"])
                if exercise_key in used_exercises:
                    continue
                used_exercises.add(exercise_key)
                selected.append(
                    ErrorReviewItem(
                        tag=tag,
                        mistake_count=counts[tag],
                        unit=unit,
                        exercise=exercise,
                        skill=skill_for_exercise(exercise["kind"]),
                        wrong=explanation["wrong"],
                        explanation_ru=explanation["why_ru"],
                    )
                )
                break
        return tuple(selected)

    def _unit_completed(self, unit_id: str) -> bool:
        unit = self.content.get_unit(unit_id)
        if unit is None:
            return False
        required_skills = {skill_for_exercise(item["kind"]) for item in unit["exercises"]}
        return bool(required_skills) and all(
            self.learner.has_successful_skill(unit_id, skill) for skill in required_skills
        )

    def _next_due_review(self, include_drafts: bool) -> LessonSelection | None:
        for card in self.learner.list_due_cards():
            selection = self._selection_for_card(card, include_drafts)
            if selection is not None:
                return selection
        return None

    def _selection_for_card(
        self, card: dict[str, Any], include_drafts: bool
    ) -> LessonSelection | None:
        unit = self.content.get_unit(card["content_id"])
        if unit is None or not self._is_available(unit, include_drafts):
            return None
        exercise = next(
            (
                item
                for item in unit["exercises"]
                if skill_for_exercise(item["kind"]) == card["skill"]
            ),
            None,
        )
        if exercise is None:
            return None
        return LessonSelection(
            mode="review",
            unit=unit,
            exercise=exercise,
            skill=card["skill"],
            card_id=card["id"],
            exercises=(exercise,),
        )

    @staticmethod
    def _is_available(unit: dict[str, Any], include_drafts: bool) -> bool:
        status = unit["metadata"].get("publication_status", "draft_unverified")
        return status == "published" or include_drafts
