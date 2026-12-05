import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from japanese_sensei import Database, LearnerStore
from japanese_sensei.content_builder import build_content, load_content
from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.error_tags import ERROR_TAGS
from japanese_sensei.lesson_engine import ContentCurriculumEngine
from japanese_sensei.lesson_runner import evaluate_answer_outcome

CONTENT_ROOT = Path(__file__).resolve().parents[1] / "content" / "levels"


def test_a0_starter_set_has_twenty_units_in_three_ordered_modules() -> None:
    units = load_content(CONTENT_ROOT)

    assert len(units) == 20
    assert sum(len(unit.data["exercises"]) for unit in units) == 86
    assert all(
        len(unit.data["exercises"])
        == (
            7
            if unit.data["id"] == "vocab:kao"
            else 5
            if unit.data["id"] in {"vocab:e", "vocab:kiku", "vocab:ue"}
            else 4
        )
        for unit in units
    )
    assert {unit.module.id for unit in units} == {
        "a0-hiragana-vowels",
        "a0-hiragana-k-row",
        "a0-first-words",
    }
    assert sorted({unit.module.sequence for unit in units}) == [10, 20, 30]


def test_short_blue_translation_is_a_full_correct_answer():
    unit = next(item.data for item in load_content(CONTENT_ROOT) if item.data["id"] == "vocab:ao")
    exercise = next(item for item in unit["exercises"] if item["id"] == "vocab:ao:ex:meaning")
    assert "синий" in exercise["accept"]
    assert "синий" not in exercise.get("accept_partial", [])
    assert evaluate_answer_outcome("синий", exercise["accept"]) == "correct"


def test_a0_noun_copula_is_linked_to_curriculum_and_compiled_exercises(tmp_path):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    result = build_content(
        CONTENT_ROOT,
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    assert result.units == 20
    assert result.exercises == 86

    with ContentRepository(content_db) as content:
        unit = content.get_unit("vocab:kao")
        assert unit is not None
        grammar_patterns = [
            pattern
            for pattern in unit["patterns"]
            if pattern.get("grammar_pattern_id") == "grammar:noun-copula-desu"
        ]
        assert [pattern["ja"] for pattern in grammar_patterns] == ["かおです。"]
        grammar_exercises = [
            exercise
            for exercise in unit["exercises"]
            if exercise.get("grammar_pattern_id") == "grammar:noun-copula-desu"
        ]
        assert {exercise["id"] for exercise in grammar_exercises} == {
            "vocab:kao:ex:grammar-recognize",
            "vocab:kao:ex:grammar-write",
        }
        assert {exercise["skill"] for exercise in grammar_exercises} == {
            "recognize",
            "write",
        }
        assert all(
            exercise["mastery_eligible"] and exercise["schedule_eligible"]
            for exercise in grammar_exercises
        )


def test_due_grammar_card_routes_back_to_its_linked_curriculum_exercise(tmp_path):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    build_content(
        CONTENT_ROOT,
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    learner_db = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(learner_db)
    try:
        session_id = learner.start_session()
        learner.record_attempt(
            session_id=session_id,
            content_id="grammar:noun-copula-desu",
            exercise_id="vocab:kao:ex:grammar-write",
            skill="write",
            prompt="Вежливо скажи: дом.",
            answer="かおです。",
            outcome="correct",
            schedule_rating=3,
        )
        card = learner.get_card("grammar:noun-copula-desu", "write")
        assert card is not None and card["schedule_enabled"] == 1
        fsrs_state = json.loads(card["fsrs_json"])
        now = datetime.now(UTC)
        fsrs_state["card"].update(
            state=2,
            due=(now - timedelta(seconds=1)).isoformat(),
            last_review=(now - timedelta(days=2)).isoformat(),
        )
        with learner.connection:
            learner.connection.execute(
                "UPDATE cards SET fsrs_json = ?, due = ? WHERE id = ?",
                (json.dumps(fsrs_state), (now - timedelta(seconds=1)).isoformat(), card["id"]),
            )
        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            selection = engine._selection_for_card(learner.list_due_cards()[0], include_drafts=True)
            assert selection is not None
            assert selection.unit["id"] == "vocab:kao"
            assert selection.exercise["id"] == "vocab:kao:ex:grammar-write"
            assert selection.exercise["grammar_pattern_id"] == "grammar:noun-copula-desu"
    finally:
        learner_db.close()


def test_planner_prioritizes_independent_grammar_tasks_over_practice_only_choices(
    tmp_path, monkeypatch
):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    build_content(
        CONTENT_ROOT,
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    learner_db = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(learner_db)
    try:
        with ContentRepository(content_db) as content:
            unit = content.get_unit("vocab:kao")
            assert unit is not None

            class FocusedContent:
                def list_modules(self, level):
                    return [
                        module
                        for module in content.list_modules(level)
                        if module["id"] == "a0-first-words"
                    ]

                def list_units(self, module_id):
                    return [unit] if module_id == "a0-first-words" else []

                def get_unit(self, unit_id):
                    return content.get_unit(unit_id)

            engine = ContentCurriculumEngine(FocusedContent(), learner)
            monkeypatch.setattr(
                engine,
                "_unit_completed",
                lambda unit_id: unit_id in unit["prerequisites"],
            )
            plan = engine.plan_lesson(
                level="A0", include_drafts=True, max_new_units=1, max_exercises=4
            )
            assert plan is not None and plan.new_units
            selected = plan.new_units[0].exercises
            assert {
                exercise["id"]
                for exercise in selected
                if exercise.get("grammar_pattern_id") == "grammar:noun-copula-desu"
            } == {
                "vocab:kao:ex:grammar-recognize",
                "vocab:kao:ex:grammar-write",
            }
            assert all(exercise["mastery_eligible"] for exercise in selected)
    finally:
        learner_db.close()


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


def test_a0_machine_verification_never_claims_native_review() -> None:
    units = load_content(CONTENT_ROOT)

    for unit in units:
        assert unit.data["metadata"]["publication_status"] == "machine_verified"
        assert unit.data["metadata"]["machine_verification"]["status"] == "machine_verified"
        assert all(
            pattern["checked"]["cloud"] is False
            and pattern["checked"]["native"] is False
            and pattern["checked"]["machine"]["status"] == "machine_verified"
            for pattern in unit.data["patterns"]
        )


def test_a0_teacher_review_package_matches_every_yaml_exercise() -> None:
    project = Path(__file__).resolve().parents[1]
    package = (project / "docs/A0_TEACHER_REVIEW_PACKAGE_2026-12-04.md").read_text(encoding="utf-8")
    unit_blocks = re.split(r"(?=^### (?:kana|vocab):[^\n]+$)", package, flags=re.MULTILINE)
    package_units = {
        match.group(1): block
        for block in unit_blocks
        if (match := re.match(r"^### ((?:kana|vocab):[^ ]+)", block)) is not None
    }
    yaml_units = {unit.data["id"]: unit.data for unit in load_content(CONTENT_ROOT)}
    assert set(package_units) == set(yaml_units)
    for unit_id, unit in yaml_units.items():
        block = package_units[unit_id]
        assert (
            f"- Тип: `{unit['type']}`; уровень: `{unit['level']}`; "
            f"значение: {unit.get('meaning_ru', unit.get('explanation_ru', ''))}" in block
        )
        assert f"- Объяснение: {unit['explanation_ru']}" in block
        if unit.get("prerequisites"):
            assert f"- Prerequisites: {', '.join(unit['prerequisites'])}" in block

    blocks = re.split(r"(?=^#### `[^`]+`\s*$)", package, flags=re.MULTILINE)
    package_exercises = {
        match.group(1): block
        for block in blocks
        if (match := re.match(r"^#### `([^`]+)`", block)) is not None
    }
    yaml_exercises = {
        exercise["id"]: exercise
        for unit in load_content(CONTENT_ROOT)
        for exercise in unit.data["exercises"]
    }

    assert set(package_exercises) == set(yaml_exercises)
    for exercise_id, exercise in yaml_exercises.items():
        block = package_exercises[exercise_id]
        schedule_eligible = exercise.get(
            "schedule_eligible", exercise.get("mastery_eligible", True)
        )
        assert f"- Kind / skill: `{exercise['kind']}` / `{exercise['skill']}`" in block
        assert (
            f"- Mastery eligible: `{exercise.get('mastery_eligible', True)}`; "
            f"schedule eligible: `{schedule_eligible}`" in block
        )
        for field, label in (
            ("prompt_ja", "Prompt JA"),
            ("prompt_ru", "Prompt RU"),
            ("hint_ru", "Hint"),
        ):
            if exercise.get(field):
                assert f"- {label}: {exercise[field]}" in block
        accepted = []
        for item in exercise["accept"]:
            if isinstance(item, str):
                accepted.append(item)
            else:
                accepted.extend([item["text"], *item.get("variants", [])])
        accepted_text = ", ".join(f"`{answer}`" for answer in accepted)
        assert f"- Accepted answers: {accepted_text}" in block
        if exercise.get("choices"):
            assert f"- Choices: {'; '.join(exercise['choices'])}" in block
        if exercise.get("grammar_pattern_id"):
            assert f"- Grammar pattern: `{exercise['grammar_pattern_id']}`" in block


def test_a0_source_metadata_distinguishes_dictionary_and_project_authored_units() -> None:
    units = {unit.data["id"]: unit.data for unit in load_content(CONTENT_ROOT)}

    for unit in units.values():
        source = unit["source"]
        if unit["type"] == "vocabulary":
            assert source["license"] == "JMdict/EDRDG licence"
            assert "EDRDG JMdict" in source["name"]
            assert unit["metadata"]["jmdict_entry_id"]
            assert unit["metadata"]["jmdict_glosses"]
            assert "русская формулировка авторская" in source["name"]
        elif unit["type"] == "kana":
            assert source["license"] == "project-authored"
            assert "Авторский учебный материал" in source["name"]


def test_a0_accepted_answers_are_individual_exact_variants() -> None:
    units = load_content(CONTENT_ROOT)

    for unit in units:
        for exercise in unit.data["exercises"]:
            assert all(";" not in answer for answer in exercise["accept"])

    by_id = {unit.data["id"]: unit for unit in units}
    kiku_answers = by_id["vocab:kiku"].data["exercises"][0]["accept"]
    assert kiku_answers == ["слушать", "слышать"]
    picture_answers = by_id["vocab:e"].data["exercises"][0]["accept"]
    assert picture_answers == ["рисунок", "картина"]


def test_a0_pronunciation_notes_do_not_leak_into_answer_variants_or_prompts() -> None:
    units = {unit.data["id"]: unit.data for unit in load_content(CONTENT_ROOT)}

    assert units["kana:u"]["exercises"][1]["accept"] == ["у"]
    assert units["kana:ki"]["exercises"][1]["accept"] == ["ки"]
    assert units["kana:ke"]["exercises"][1]["accept"] == ["кэ"]
    assert "[ɯ̟]" not in units["kana:u"]["explanation_ru"]
    assert units["kana:u"]["metadata"]["phonetic_reference"].startswith("[ɯ̟]")
    assert not any(mistake["tag"] == "reading" for mistake in units["kana:ki"]["common_mistakes"])
    assert not any(mistake["tag"] == "reading" for mistake in units["kana:ke"]["common_mistakes"])
    assert "[кʲ]" not in units["kana:ki"]["explanation_ru"]
    for unit_id, kana in (
        ("kana:a", "あ"),
        ("kana:e", "え"),
        ("kana:i", "い"),
        ("kana:o", "お"),
        ("kana:u", "う"),
        ("kana:ka", "か"),
        ("kana:ke", "け"),
        ("kana:ki", "き"),
        ("kana:ko", "こ"),
        ("kana:ku", "く"),
    ):
        exercises = units[unit_id]["exercises"]
        copy = next(item for item in exercises if item["kind"] == "copy_kana")
        identify = next(item for item in exercises if item["kind"] == "choose_sound")
        sound_to_kana = next(item for item in exercises if item["kind"] == "sound_ru_to_kana")
        kana_to_sound = next(item for item in exercises if item["kind"] == "kana_to_sound_ru")
        assert copy["prompt_ja"] == kana
        assert "Перепиши показанный" in copy["prompt_ru"]
        assert copy["mastery_eligible"] is False
        assert copy["schedule_eligible"] is False
        assert identify["prompt_ja"] == kana
        assert len(identify["choices"]) == 3
        assert identify["accept"][0] in identify["choices"]
        assert identify["mastery_eligible"] is False
        assert identify["schedule_eligible"] is False
        assert sound_to_kana["skill"] == "write" and sound_to_kana["mastery_eligible"]
        assert kana_to_sound["skill"] == "recognize" and kana_to_sound["mastery_eligible"]
    for unit_id in ("kana:u", "kana:ki", "kana:ke"):
        for exercise in units[unit_id]["exercises"]:
            assert all("««" not in prompt for prompt in (exercise["prompt_ru"],))


def test_vocabulary_mastery_uses_free_recall_and_free_production_not_multiple_choice():
    units = load_content(CONTENT_ROOT)
    for unit in units:
        if unit.data["type"] != "vocabulary":
            continue
        exercises = unit.data["exercises"]
        meaning = next(item for item in exercises if item["kind"] == "ja_to_ru")
        production = next(item for item in exercises if item["kind"] == "ru_to_ja")
        choices = [item for item in exercises if item["kind"].startswith("choose_")]
        assert meaning["skill"] == "recall" and meaning["mastery_eligible"]
        assert production["skill"] == "write" and production["mastery_eligible"]
        assert len(choices) == 2
        assert all(item["mastery_eligible"] is False for item in choices)
        assert all(item["schedule_eligible"] is False for item in choices)


def test_vocabulary_recall_and_japanese_production_have_independent_cards(tmp_path):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    build_content(
        CONTENT_ROOT,
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    learner_db = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(learner_db)
    try:
        session_id = learner.start_session()
        for skill, exercise_id, prompt, answer in (
            ("recall", "vocab:ai:ex:meaning", "あい", "любовь"),
            ("write", "vocab:ai:ex:reverse", "Запиши: любовь", "あい"),
        ):
            learner.record_attempt(
                session_id=session_id,
                content_id="vocab:ai",
                exercise_id=exercise_id,
                skill=skill,
                prompt=prompt,
                answer=answer,
                outcome="correct",
                schedule_rating=3,
            )
        recall_card = learner.get_card("vocab:ai", "recall")
        write_card = learner.get_card("vocab:ai", "write")
        assert recall_card is not None and write_card is not None
        assert recall_card["id"] != write_card["id"]
        assert learner.review_count_for_card(recall_card["id"]) == 1
        assert learner.review_count_for_card(write_card["id"]) == 1
        assert learner.count_attempts("vocab:ai") == 2
        assert not learner.has_successful_skill("vocab:ai", "recall")
        assert not learner.has_successful_skill("vocab:ai", "write")
        assert not learner.has_successful_skill("vocab:ai", "recognize")
    finally:
        learner_db.close()


def test_contextual_vocabulary_production_variants_share_the_write_card():
    units = {unit.data["id"]: unit.data for unit in load_content(CONTENT_ROOT)}
    expected = {
        "vocab:e": ("vocab:e:ex:context-write", "え"),
        "vocab:kao": ("vocab:kao:ex:context-write", "かお"),
        "vocab:kiku": ("vocab:kiku:ex:context-write", "きく"),
        "vocab:ue": ("vocab:ue:ex:context-write", "うえ"),
    }
    for unit_id, (exercise_id, answer) in expected.items():
        unit = units[unit_id]
        variants = [
            item
            for item in unit["exercises"]
            if item["skill"] == "write"
            and item["mastery_eligible"]
            and not item.get("grammar_pattern_id")
        ]
        contextual = next(item for item in variants if item["id"] == exercise_id)
        assert len(variants) == 2
        assert contextual["kind"] == "ru_to_ja"
        assert contextual["accept"] == [answer]
        assert contextual["prompt_ru"]
        assert contextual["schedule_eligible"] is True


def test_contextual_production_variant_is_selected_after_the_direct_translation(tmp_path):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    build_content(
        CONTENT_ROOT,
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    learner_db = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(learner_db)
    try:
        session_id = learner.start_session()
        learner.record_attempt(
            session_id=session_id,
            content_id="vocab:e",
            exercise_id="vocab:e:ex:reverse",
            skill="write",
            prompt="Запиши по-японски: рисунок.",
            answer="え",
            outcome="correct",
            schedule_rating=3,
        )
        card = learner.get_card("vocab:e", "write")
        assert card is not None
        with ContentRepository(content_db) as content:
            selection = ContentCurriculumEngine(content, learner)._selection_for_card(
                card, include_drafts=True
            )
        assert selection is not None
        assert selection.exercise["id"] == "vocab:e:ex:context-write"
        assert selection.exercise["skill"] == "write"
    finally:
        learner_db.close()


def test_all_a0_exercises_have_explicit_eligibility_and_distinct_practice_roles():
    units = load_content(CONTENT_ROOT)
    assert len(units) == 20
    assert sum(len(unit.data["patterns"]) for unit in units) == 20
    assert sum(len(unit.data["exercises"]) for unit in units) == 86
    practice_only = {
        "choose_meaning",
        "choose_kana",
        "choose_context",
        "choose_sound",
        "identify_kana",
        "copy_kana",
    }
    for unit in units:
        kinds = {exercise["kind"] for exercise in unit.data["exercises"]}
        for exercise in unit.data["exercises"]:
            assert exercise["skill"]
            assert isinstance(exercise["mastery_eligible"], bool)
            assert isinstance(exercise["schedule_eligible"], bool)
            assert not exercise["mastery_eligible"] or exercise["schedule_eligible"]
            if exercise["kind"] in practice_only:
                assert exercise["mastery_eligible"] is False
                assert exercise["schedule_eligible"] is False
        if unit.data["type"] == "vocabulary":
            assert {"ja_to_ru", "ru_to_ja", "choose_context", "choose_kana"}.issubset(kinds)
        elif unit.data["type"] == "kana":
            assert {"sound_ru_to_kana", "kana_to_sound_ru", "choose_sound", "copy_kana"}.issubset(
                kinds
            )


def test_u_kana_prompt_does_not_leak_the_phonetic_hint_as_an_answer():
    units = load_content(CONTENT_ROOT)
    unit = next(item for item in units if item.data["id"] == "kana:u")
    prompt = next(
        exercise["prompt_ru"]
        for exercise in unit.data["exercises"]
        if exercise["kind"] == "sound_ru_to_kana"
    )
    assert "менее округлёнными губами" not in prompt


def test_a0_kana_row_explains_mora_instead_of_equating_kana_with_syllables() -> None:
    units = load_content(CONTENT_ROOT)
    k_row = [unit for unit in units if unit.module.id == "a0-hiragana-k-row"]

    assert len(k_row) == 5
    assert all("одной море" in unit.module.description_ru for unit in k_row)


def test_a0_common_mistakes_use_closed_tags_and_explicit_match_patterns() -> None:
    units = load_content(CONTENT_ROOT)

    for unit in units:
        mistakes = unit.data["common_mistakes"]
        assert mistakes
        assert all(mistake["tag"] in ERROR_TAGS for mistake in mistakes)
        assert all(isinstance(mistake["match"], list) for mistake in mistakes)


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
