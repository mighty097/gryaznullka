"""Deterministic selection of new content and due FSRS reviews."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass
from typing import Any

from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.error_tags import mistake_tag_for_exercise
from japanese_sensei.grammar_catalog import load_grammar_catalog
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.skills import skill_for_exercise


def _exercise_content_id(unit: dict[str, Any], exercise: dict[str, Any]) -> str:
    return exercise.get("grammar_pattern_id") or unit["id"]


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
    learner_answer: str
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
        plan = self.plan_lesson(
            level,
            include_drafts,
            max_new_units=1,
            max_exercises=4,
            max_warmup_reviews=1,
        )
        if plan is None:
            return None
        if plan.reviews:
            return plan.reviews[0]
        return plan.new_units[0] if plan.new_units else None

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
        for card in self.learner.list_due_cards(limit=max_warmup_reviews):
            selection = self._selection_for_card(card, include_drafts)
            if selection is None:
                continue
            review_selections.append(selection)
            if len(review_selections) == max_warmup_reviews:
                break
        reviews = tuple(review_selections)
        due_exercise_ids = {
            (selection.unit["id"], selection.exercise["id"]) for selection in reviews
        }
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
                pending = [
                    item
                    for item in unit["exercises"]
                    if (unit["id"], item["id"]) not in due_exercise_ids
                    if not self.learner.has_successful_exercise(
                        _exercise_content_id(unit, item), item["id"], skill_for_exercise(item)
                    )
                ]
                if pending:
                    candidates.append((unit, pending))
                if len(candidates) == max_new_units:
                    break
            if len(candidates) == max_new_units:
                break

        if not candidates:
            return LessonPlan(reviews=reviews, new_units=()) if reviews else None
        performance = self.learner.get_recent_skill_performance()
        skill_counts: dict[str, int] = {}
        selected_by_unit: list[list[dict[str, Any]]] = [[] for _ in candidates]
        unit_card_counts: list[dict[tuple[str, str], int]] = [{} for _ in candidates]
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
                    unit: dict[str, Any] = candidates[index][0],
                ) -> tuple[bool, int, int, int, float, int]:
                    position, exercise = item
                    skill = skill_for_exercise(exercise)
                    card_key = (_exercise_content_id(unit, exercise), skill)
                    correct, attempts = performance.get(skill, (0, 0))
                    accuracy = correct / attempts if attempts else 1.0
                    return (
                        not exercise.get("mastery_eligible", True),
                        unit_card_counts[unit_index].get(card_key, 0),
                        unit_skill_counts[unit_index].get(skill, 0),
                        skill_counts.get(skill, 0),
                        accuracy,
                        position,
                    )

                _, chosen = min(available, key=priority)
                skill = skill_for_exercise(chosen)
                selected_by_unit[index].append(chosen)
                skill_counts[skill] = skill_counts.get(skill, 0) + 1
                unit_skill_counts[index][skill] = unit_skill_counts[index].get(skill, 0) + 1
                card_key = (_exercise_content_id(candidates[index][0], chosen), skill)
                unit_card_counts[index][card_key] = unit_card_counts[index].get(card_key, 0) + 1
                total_selected += 1
                added_in_round = True
            if not added_in_round:
                break

        new_units = tuple(
            LessonSelection(
                mode="lesson",
                unit=unit,
                exercise=exercises[0],
                skill=skill_for_exercise(exercises[0]),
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
            mistake_content_id = mistake["content_id"]
            unit = self.content.get_unit(mistake_content_id)
            grammar_pattern_id = None
            if unit is None:
                grammar_pattern = next(
                    (item for item in load_grammar_catalog() if item.id == mistake_content_id),
                    None,
                )
                if grammar_pattern is not None and grammar_pattern.classification == "supported":
                    unit = self.content.get_unit(grammar_pattern.unit_id or "")
                    grammar_pattern_id = grammar_pattern.id
            if (
                unit is None
                or unit["level"].upper() != level.upper()
                or not self._is_available(unit, include_drafts, allow_retired=True)
            ):
                continue
            explanation = next(
                (item for item in unit["common_mistakes"] if item["tag"] == mistake["tag"]),
                None,
            )
            if explanation is None and mistake["tag"] == "unclassified":
                explanation = {
                    "tag": "unclassified",
                    "wrong": "ответ пока не удалось отнести к известной типичной ошибке",
                    "why_ru": (
                        "Повторим задание и сравним ответ с материалом. Если ошибка повторится, "
                        "нужно уточнить объяснение или допустимые варианты ответа."
                    ),
                }
            if explanation is None:
                continue
            exercise = next(
                (
                    item
                    for item in unit["exercises"]
                    if (
                        item["id"] == mistake["exercise_id"]
                        if mistake["exercise_id"]
                        else skill_for_exercise(item) == mistake["skill"]
                    )
                    and (
                        item.get("grammar_pattern_id") == grammar_pattern_id
                        if grammar_pattern_id is not None
                        else not item.get("grammar_pattern_id")
                    )
                    and item["accept"]
                    and item["kind"] != "free_text"
                    and (
                        bool(mistake["exercise_id"])
                        or mistake_tag_for_exercise(item["kind"]) == mistake["tag"]
                    )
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
                        skill=skill_for_exercise(exercise),
                        learner_answer=mistake["answer"],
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
        required_skills = {
            (_exercise_content_id(unit, item), skill_for_exercise(item))
            for item in unit["exercises"]
            if item.get("mastery_eligible", True)
        }
        return bool(required_skills) and all(
            self.learner.has_successful_skill(content_id, skill)
            for content_id, skill in required_skills
        )

    def _selection_for_card(
        self, card: dict[str, Any], include_drafts: bool
    ) -> LessonSelection | None:
        content_id = card["content_id"]
        unit = self.content.get_unit(content_id)
        grammar_pattern_id = None
        if unit is None:
            grammar_pattern = next(
                (item for item in load_grammar_catalog() if item.id == content_id), None
            )
            if grammar_pattern is not None and grammar_pattern.classification == "supported":
                unit = self.content.get_unit(grammar_pattern.unit_id or "")
                grammar_pattern_id = grammar_pattern.id
        if unit is None or not self._is_available(unit, include_drafts, allow_retired=True):
            return None
        candidates = [
            item for item in unit["exercises"] if skill_for_exercise(item) == card["skill"]
        ]
        if grammar_pattern_id is not None:
            candidates = [
                item for item in candidates if item.get("grammar_pattern_id") == grammar_pattern_id
            ]
        else:
            candidates = [item for item in candidates if not item.get("grammar_pattern_id")]
        if not candidates:
            return None
        scheduled_candidates = [
            item
            for item in candidates
            if item.get("schedule_eligible", item.get("mastery_eligible", True))
        ]
        # A due FSRS card must never be rendered through an exercise that is
        # explicitly excluded from scheduling (notably copy_kana). If content
        # changed and no scheduled variant remains, skip the stale card rather
        # than repeatedly presenting a task that cannot advance its schedule.
        if not scheduled_candidates:
            return None
        candidates = scheduled_candidates
        usage_counts = self.learner.exercise_attempt_counts_for_card(card["id"])
        least_used_count = min(usage_counts.get(item["id"], 0) for item in candidates)
        least_used = [
            item for item in candidates if usage_counts.get(item["id"], 0) == least_used_count
        ]
        last_exercise_id = self.learner.last_exercise_id_for_card(card["id"])
        alternatives = [item for item in least_used if item["id"] != last_exercise_id]
        if alternatives:
            least_used = alternatives
        review_count = self.learner.review_count_for_card(card["id"])
        seed = hashlib.sha256(f"{card['id']}:{review_count}".encode()).digest()
        exercise = least_used[int.from_bytes(seed[:8], "big") % len(least_used)]
        return LessonSelection(
            mode="review",
            unit=unit,
            exercise=exercise,
            skill=card["skill"],
            card_id=card["id"],
            exercises=(exercise,),
        )

    @staticmethod
    def _is_available(
        unit: dict[str, Any], include_drafts: bool, *, allow_retired: bool = False
    ) -> bool:
        if unit["metadata"].get("retired", False) and not allow_retired:
            return False
        status = unit["metadata"].get("publication_status", "draft_unverified")
        return status in {"machine_verified", "published"} or include_drafts
