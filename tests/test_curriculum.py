from __future__ import annotations

import sqlite3

import pytest

from japanese_sensei import CurriculumEngine, Database, LearningStore
from japanese_sensei.models import (
    CurriculumModule,
    CurriculumModuleUnit,
    LearningState,
    LearningUnit,
)


@pytest.fixture
def store(tmp_path):
    database = Database(tmp_path / "curriculum.sqlite3")
    result = LearningStore(database)
    yield result
    database.close()


def add_unit(store, unit_id: str) -> None:
    store.add_learning_unit(LearningUnit(id=unit_id, unit_type="grammar", surface=unit_id))


def add_module(store, module_id: str, sequence: int = 0, metadata=None) -> None:
    store.add_curriculum_module(
        CurriculumModule(
            id=module_id,
            title=module_id,
            level="pre_n5",
            sequence=sequence,
            metadata=metadata or {},
        )
    )


def link(store, module_id: str, unit_id: str, position: int, relation="introduces"):
    store.add_curriculum_module_unit(
        CurriculumModuleUnit(
            module_id=module_id,
            unit_id=unit_id,
            position=position,
            relation=relation,
        )
    )


def set_status(store, unit_id: str, status: str) -> None:
    store.set_learning_state(LearningState(unit_id=unit_id, status=status))


def test_new_student_gets_first_published_item(store):
    add_unit(store, "kana:a")
    add_module(store, "kana-basics")
    link(store, "kana-basics", "kana:a", 0)

    result = CurriculumEngine(store).select_next()

    assert result.status == "selected"
    assert result.unit.id == "kana:a"
    assert result.reason_code == "first_available_item"


def test_unpublished_module_is_not_selected(store):
    add_unit(store, "grammar:wa")
    add_module(store, "hidden", metadata={"published": False})
    link(store, "hidden", "grammar:wa", 0)

    result = CurriculumEngine(store).select_next()

    assert result.status == "no_available_items"


def test_module_prerequisite_blocks_new_item(store):
    add_unit(store, "kana:a")
    add_unit(store, "kana:i")
    add_module(store, "kana-module")
    link(store, "kana-module", "kana:a", 0, "prerequisite")
    link(store, "kana-module", "kana:i", 1, "introduces")

    result = CurriculumEngine(store).select_next()

    assert result.status == "blocked"
    assert result.blocked_by == ["kana:a"]
    assert result.reason_code == "blocked_by_prerequisites"


def test_mastered_prerequisite_unlocks_item(store):
    add_unit(store, "kana:a")
    add_unit(store, "grammar:wa")
    add_module(store, "grammar-module")
    link(store, "grammar-module", "kana:a", 0, "prerequisite")
    link(store, "grammar-module", "grammar:wa", 1)
    set_status(store, "kana:a", "mastered")

    result = CurriculumEngine(store).select_next()

    assert result.status == "selected"
    assert result.unit.id == "grammar:wa"


def test_all_prerequisites_are_required(store):
    for unit_id in ("kana:a", "kana:i", "grammar:wa"):
        add_unit(store, unit_id)
    add_module(store, "grammar-module")
    link(store, "grammar-module", "kana:a", 0, "prerequisite")
    link(store, "grammar-module", "kana:i", 1, "prerequisite")
    link(store, "grammar-module", "grammar:wa", 2)
    set_status(store, "kana:a", "mastered")

    result = CurriculumEngine(store).select_next()

    assert result.status == "blocked"
    assert result.blocked_by == ["kana:i"]


def test_items_are_selected_in_module_order(store):
    add_unit(store, "kana:a")
    add_unit(store, "kana:i")
    add_module(store, "kana-module")
    link(store, "kana-module", "kana:a", 0)
    link(store, "kana-module", "kana:i", 1)

    engine = CurriculumEngine(store)
    first = engine.select_next()
    assert first.unit.id == "kana:a"

    set_status(store, "kana:a", "mastered")
    second = engine.select_next()
    assert second.unit.id == "kana:i"
    assert second.reason_code == "next_in_sequence"


def test_learning_item_is_resumed_instead_of_skipped(store):
    add_unit(store, "grammar:desu")
    add_module(store, "grammar")
    link(store, "grammar", "grammar:desu", 0)
    set_status(store, "grammar:desu", "learning")

    result = CurriculumEngine(store).select_next()

    assert result.status == "selected"
    assert result.unit.id == "grammar:desu"


def test_review_and_suspended_items_are_not_new_lesson_candidates(store):
    add_unit(store, "grammar:review")
    add_unit(store, "grammar:suspended")
    add_module(store, "grammar")
    link(store, "grammar", "grammar:review", 0)
    link(store, "grammar", "grammar:suspended", 1)
    set_status(store, "grammar:review", "review")
    set_status(store, "grammar:suspended", "suspended")

    result = CurriculumEngine(store).select_next()

    assert result.status == "no_available_items"


def test_repeated_selection_is_deterministic_and_read_only(store):
    add_unit(store, "kana:a")
    add_module(store, "kana-module")
    link(store, "kana-module", "kana:a", 0)
    before = store.get_progress_summary()

    engine = CurriculumEngine(store)
    first = engine.select_next()
    second = engine.select_next()
    after = store.get_progress_summary()

    assert first.unit.id == second.unit.id
    assert first.reason_code == second.reason_code
    assert before == after


def test_missing_unit_reference_is_rejected_by_database(store):
    add_module(store, "broken")
    with pytest.raises(sqlite3.IntegrityError):
        link(store, "broken", "missing:unit", 0)


def test_review_status_satisfies_prerequisite(store):
    add_unit(store, "kana:a")
    add_unit(store, "grammar:wa")
    add_module(store, "grammar")
    link(store, "grammar", "kana:a", 0, "prerequisite")
    link(store, "grammar", "grammar:wa", 1)
    set_status(store, "kana:a", "review")

    result = CurriculumEngine(store).select_next()

    assert result.status == "selected"
    assert result.unit.id == "grammar:wa"
