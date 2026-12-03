from pathlib import Path

from japanese_sensei.content_builder import load_content
from japanese_sensei.lesson_runner import mistake_tag_for_exercise

CONTENT_ROOT = Path(__file__).resolve().parents[1] / "content" / "levels"


def test_a0_starter_set_has_twenty_units_in_three_ordered_modules() -> None:
    units = load_content(CONTENT_ROOT)

    assert len(units) == 20
    assert sum(len(unit.data["exercises"]) for unit in units) == 80
    assert all(len(unit.data["exercises"]) == 4 for unit in units)
    assert {unit.module.id for unit in units} == {
        "a0-hiragana-vowels",
        "a0-hiragana-k-row",
        "a0-first-words",
    }
    assert sorted({unit.module.sequence for unit in units}) == [10, 20, 30]


def test_a0_vocabulary_uses_only_introduced_hiragana() -> None:
    units = load_content(CONTENT_ROOT)
    kana_units = {
        unit.data["headword"]: unit.data["id"] for unit in units if unit.data["type"] == "kana"
    }

    for unit in units:
        if unit.data["type"] != "vocabulary":
            continue
        assert set(unit.data["headword"]).issubset(kana_units)
        assert set(unit.prerequisites) == {
            kana_units[character] for character in set(unit.data["headword"])
        }


def test_a0_draft_content_is_never_marked_as_verified() -> None:
    units = load_content(CONTENT_ROOT)

    for unit in units:
        assert unit.data["metadata"]["publication_status"] == "draft_unverified"
        assert all(
            pattern["checked"] == {"cloud": False, "native": False}
            for pattern in unit.data["patterns"]
        )


def test_a0_accepted_answers_are_individual_exact_variants() -> None:
    units = load_content(CONTENT_ROOT)

    for unit in units:
        for exercise in unit.data["exercises"]:
            assert all(";" not in answer for answer in exercise["accept"])

    by_id = {unit.data["id"]: unit for unit in units}
    kiku_answers = by_id["vocab:kiku"].data["exercises"][0]["accept"]
    assert kiku_answers == ["слушать", "слышать", "спрашивать"]


def test_a0_pronunciation_notes_do_not_leak_into_answer_variants_or_prompts() -> None:
    units = {unit.data["id"]: unit.data for unit in load_content(CONTENT_ROOT)}

    assert units["kana:u"]["exercises"][1]["accept"] == ["у"]
    assert units["kana:ki"]["exercises"][1]["accept"] == ["ки"]
    assert units["kana:ke"]["exercises"][1]["accept"] == ["кэ"]
    ki_prompt = units["kana:ki"]["exercises"][1]["prompt_ru"]
    assert "условной подсказкой" in ki_prompt
    assert "не точная передача" in ki_prompt
    for unit_id in ("kana:u", "kana:ki", "kana:ke"):
        assert any(mistake["tag"] == "reading" for mistake in units[unit_id]["common_mistakes"])
    for unit_id in ("kana:u", "kana:ki", "kana:ke"):
        for exercise in units[unit_id]["exercises"]:
            assert all("««" not in prompt for prompt in (exercise["prompt_ru"],))


def test_a0_kana_row_explains_mora_instead_of_equating_kana_with_syllables() -> None:
    units = load_content(CONTENT_ROOT)
    k_row = [unit for unit in units if unit.module.id == "a0-hiragana-k-row"]

    assert len(k_row) == 5
    assert all("одной море" in unit.module.description_ru for unit in k_row)


def test_a0_units_have_reviewable_mistakes_linked_to_real_exercise_types() -> None:
    units = load_content(CONTENT_ROOT)

    for unit in units:
        mistakes = unit.data["common_mistakes"]
        exercise_tags = {
            mistake_tag_for_exercise(exercise["kind"]) for exercise in unit.data["exercises"]
        }
        assert mistakes
        assert all(mistake["tag"] in exercise_tags for mistake in mistakes)


def test_a0_vocabulary_has_explicit_jmdict_entry_and_gloss_references() -> None:
    units = {
        unit.data["id"]: unit.data
        for unit in load_content(CONTENT_ROOT)
        if unit.data["type"] == "vocabulary"
    }
    expected_ids = {
        "vocab:ai": "1150410",
        "vocab:ao": "1381380",
        "vocab:ie": "1191730",
        "vocab:ike": "1421700",
        "vocab:ue": "1352130",
        "vocab:e": "1202270",
        "vocab:kao": "1217730",
        "vocab:ki": "1534520",
        "vocab:kiku": "1591110",
        "vocab:koe": "1380440",
    }

    assert {
        unit_id: unit["metadata"]["jmdict_entry_id"] for unit_id, unit in units.items()
    } == expected_ids
    assert all(unit["metadata"]["jmdict_glosses"] for unit in units.values())
