from __future__ import annotations

import pytest

from japanese_sensei import (
    CurriculumEngine,
    Database,
    LearningStore,
    seed_basic_kana_catalog,
)
from japanese_sensei.models import CurriculumModule, LearningState, LearningUnit


@pytest.fixture
def store(tmp_path):
    database = Database(tmp_path / "kana-catalog.sqlite3")
    result = LearningStore(database)
    yield result
    database.close()


def test_seed_adds_basic_hiragana_and_katakana(store):
    result = seed_basic_kana_catalog(store)

    assert result.units_added == 92
    assert result.modules_added == 20
    assert result.links_added > result.units_added
    assert result.units_existing == 0
    assert result.modules_existing == 0

    modules = store.list_curriculum_modules(level="pre_n5")
    assert len(modules) == 20
    assert store.get_learning_unit("kana.hiragana.あ").reading == "a"
    assert store.get_learning_unit("kana.hiragana.し").reading == "shi"
    assert store.get_learning_unit("kana.katakana.ツ").reading == "tsu"


def test_seed_is_idempotent_and_preserves_learning_state(store):
    first = seed_basic_kana_catalog(store)
    store.set_learning_state(LearningState(unit_id="kana.hiragana.あ", status="mastered"))

    second = seed_basic_kana_catalog(store)

    assert first.units_added == 92
    assert second.units_added == 0
    assert second.modules_added == 0
    assert second.links_added == 0
    assert second.units_existing == 92
    assert store.get_learning_state("kana.hiragana.あ").status == "mastered"


def test_curriculum_starts_with_hiragana_vowels(store):
    seed_basic_kana_catalog(store)

    result = CurriculumEngine(store).select_next(level="pre_n5")

    assert result.status == "selected"
    assert result.unit.id == "kana.hiragana.あ"
    assert result.module.id == "pre-n5.kana.hiragana.vowels"


def test_next_hiragana_row_unlocks_after_previous_row_is_mastered(store):
    seed_basic_kana_catalog(store)
    for character in "あいうえお":
        store.set_learning_state(
            LearningState(unit_id=f"kana.hiragana.{character}", status="mastered")
        )

    result = CurriculumEngine(store).select_next(level="pre_n5")

    assert result.status == "selected"
    assert result.unit.id == "kana.hiragana.か"
    assert result.module.id == "pre-n5.kana.hiragana.k"


def test_catalog_conflict_is_reported_without_overwriting_existing_unit(store):
    store.add_learning_unit(
        LearningUnit(
            id="kana.hiragana.あ",
            unit_type="kana",
            surface="あ",
            reading="wrong",
            level="pre_n5",
            metadata={"script": "hiragana", "row": "vowels", "romaji": "wrong"},
        )
    )

    with pytest.raises(ValueError, match="conflicts with kana catalog"):
        seed_basic_kana_catalog(store)

    assert store.get_learning_unit("kana.hiragana.あ").reading == "wrong"


def test_catalog_does_not_partially_seed_when_module_sequence_is_taken(store):
    store.add_curriculum_module(
        CurriculumModule(
            id="unrelated-module",
            title="Unrelated module",
            level="pre_n5",
            sequence=0,
        )
    )

    with pytest.raises(ValueError, match="sequence is already occupied"):
        seed_basic_kana_catalog(store)

    modules = store.list_curriculum_modules(level="pre_n5")
    assert [module.id for module in modules] == ["unrelated-module"]
    assert store.get_learning_unit("kana.hiragana.あ") is None


def test_katakana_starts_after_basic_hiragana_sequence(store):
    seed_basic_kana_catalog(store)
    hiragana = (
        "あいうえおかきくけこさしすせそたちつてと"
        "なにぬねのはひふへほまみむめもやゆよらりるれろわをん"
    )
    for character in hiragana:
        store.set_learning_state(
            LearningState(unit_id=f"kana.hiragana.{character}", status="mastered")
        )

    result = CurriculumEngine(store).select_next(level="pre_n5")

    assert result.status == "selected"
    assert result.unit.id == "kana.katakana.ア"
    assert result.module.id == "pre-n5.kana.katakana.vowels"
