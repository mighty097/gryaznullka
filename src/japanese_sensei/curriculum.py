"""Deterministic curriculum selection over the existing SQLite curriculum schema."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from japanese_sensei.models import CurriculumModule, LearningUnit
from japanese_sensei.store import LearningStore

SelectionStatus = Literal["selected", "blocked", "no_available_items"]


@dataclass(slots=True)
class CurriculumSelection:
    status: SelectionStatus
    unit: LearningUnit | None = None
    module: CurriculumModule | None = None
    reason_code: str = ""
    explanation: str = ""
    blocked_by: list[str] = field(default_factory=list)


_LEVEL_ORDER = {
    "pre_n5": 0,
    "A0": 0,
    "N5": 1,
    "n5": 1,
    "N4": 2,
    "n4": 2,
    "N3": 3,
    "n3": 3,
    "N2": 4,
    "n2": 4,
    "N1": 5,
    "n1": 5,
    "supplementary": 99,
}


class CurriculumEngine:
    """Selects the next curriculum item without changing learner state.

    Existing schema compatibility:
    - `curriculum_module_units.relation` describes module contents.
    - prerequisite rows in a module gate that module's introduced items.
    - prerequisite completion means `learning_states.status` is `review` or `mastered`.
      The current schema has no separate `learned`/`confirmed` statuses.
    - module metadata may contain `{"published": false}` to hide a module.
    """

    def __init__(self, store: LearningStore) -> None:
        self.store = store

    def select_next(self, level: str | None = None) -> CurriculumSelection:
        modules = self.store.list_curriculum_modules(level=level)
        modules.sort(
            key=lambda module: (
                _LEVEL_ORDER.get(module.level, 50),
                module.sequence,
                module.id,
            )
        )
        first_blocked: CurriculumSelection | None = None

        for module in modules:
            if module.metadata.get("published", True) is not True:
                continue

            links = self.store.list_curriculum_module_units(module.id)
            prerequisites = [link.unit_id for link in links if link.relation == "prerequisite"]
            introduced = [link for link in links if link.relation == "introduces"]

            prerequisite_gaps = self._not_mastered(prerequisites)
            if prerequisite_gaps:
                if introduced and first_blocked is None:
                    first_blocked = CurriculumSelection(
                        status="blocked",
                        module=module,
                        reason_code="blocked_by_prerequisites",
                        explanation=(
                            f"Модуль «{module.title}» ожидает освоения "
                            "обязательных предварительных элементов."
                        ),
                        blocked_by=prerequisite_gaps,
                    )
                continue

            for index, link in enumerate(introduced):
                state = self.store.get_learning_state(link.unit_id)
                unit = self.store.get_learning_unit(link.unit_id)
                if state is None or unit is None:
                    raise RuntimeError(
                        f"Curriculum module {module.id!r} references missing unit {link.unit_id!r}"
                    )

                if state.status in {"mastered", "suspended", "review"}:
                    continue

                earlier_ids = [item.unit_id for item in introduced[:index]]
                earlier_gaps = self._not_mastered(earlier_ids)
                if earlier_gaps:
                    if first_blocked is None:
                        first_blocked = CurriculumSelection(
                            status="blocked",
                            module=module,
                            reason_code="blocked_by_prerequisites",
                            explanation=(
                                f"Сначала нужно завершить предыдущий элемент "
                                f"модуля «{module.title}»."
                            ),
                            blocked_by=earlier_gaps,
                        )
                    break

                reason = "first_available_item" if index == 0 else "next_in_sequence"
                explanation = (
                    f"Первый доступный элемент модуля «{module.title}»."
                    if index == 0
                    else f"Следующий элемент модуля «{module.title}»."
                )
                return CurriculumSelection(
                    status="selected",
                    unit=unit,
                    module=module,
                    reason_code=reason,
                    explanation=explanation,
                )

        if first_blocked is not None:
            return first_blocked
        return CurriculumSelection(
            status="no_available_items",
            reason_code="no_available_items",
            explanation="Сейчас нет доступных новых элементов программы.",
        )

    def _not_mastered(self, unit_ids: list[str]) -> list[str]:
        missing: list[str] = []
        for unit_id in unit_ids:
            state = self.store.get_learning_state(unit_id)
            if state is None or state.status not in {"review", "mastered"}:
                missing.append(unit_id)
        return missing
