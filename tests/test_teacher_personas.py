from __future__ import annotations

from dataclasses import replace

from japanese_sensei.cli import main
from japanese_sensei.database import Database
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.teacher.director import DirectorState, Move, decide, humor_window
from japanese_sensei.teacher.personas import AXES, compile_character, load_characters
from japanese_sensei.teacher.talk import _slot_for_move


def test_four_characters_have_complete_axes_examples_and_style_prohibitions():
    characters = load_characters()
    assert set(characters) == {
        "calm-sensei",
        "friendly-mentor",
        "strict-examiner",
        "concise",
    }
    for character in characters.values():
        assert set(character["axes"]) == set(AXES)
        assert all(type(value) is int and 0 <= value <= 4 for value in character["axes"].values())
        assert 5 <= len(character["examples"]) <= 8
        assert character["forbidden"]
        assert character["address_form"] in {"ты", "вы"}


def test_character_files_cannot_override_hard_behavioral_invariants():
    characters = load_characters()
    forbidden_hard_rules = (
        "machine_verified",
        "checked.native",
        "не человек",
        "не выдумывай память",
        "не генерируй японский",
        "одна поправка за ход",
    )
    for character in characters.values():
        serialized = str(character).casefold()
        assert not any(rule.casefold() in serialized for rule in forbidden_hard_rules)


def test_compiled_character_settings_only_tighten_humor_and_correction():
    characters = load_characters()
    compiled = {key: compile_character(value) for key, value in characters.items()}
    assert compiled["strict-examiner"]["correction_style"] == "recast_only"
    assert compiled["concise"]["correction_style"] == "recast_only"
    assert not compiled["strict-examiner"]["humor_enabled"]
    assert not compiled["concise"]["humor_enabled"]
    assert compiled["friendly-mentor"]["humor_cooldown_turns"] >= 8
    for value in compiled.values():
        for ratio in value["language_mix"].values():
            assert abs(ratio["ru"] + ratio["ja"] - 1.0) < 0.001
            assert 0.05 <= ratio["ja"] <= 0.8
        assert 0 <= value["question_pause_turns"] <= 3


def test_formal_character_address_is_used_in_code_owned_replies_and_exercises():
    formal = compile_character(load_characters()["strict-examiner"])
    japanese_ack = _slot_for_move(
        Move("ACKNOWLEDGE_JAPANESE", "learner_used_japanese"),
        formal,
        "A0",
        {},
        "学生です。",
    )
    assert "вы" in japanese_ack.fallback_text.casefold()
    assert "ты" not in japanese_ack.fallback_text.casefold()
    assert "на «вы»" in japanese_ack.instruction.casefold()

    backchannel = _slot_for_move(
        Move("BACKCHANNEL", "first_comprehension_signal"),
        formal,
        "A0",
        {},
        "не понимаю",
    )
    assert backchannel.fact_values == ()
    assert not backchannel.fact_mode
    assert (
        "ты" not in backchannel.fallback_text.casefold()
        and "ты" not in backchannel.fallback_variants[0].casefold()
    )

    exercise = _slot_for_move(
        Move("START_EXERCISE", "learner_requested_exercise"),
        formal,
        "A0",
        {"active_exercise": {"prompt_ru": "Запиши по-японски: лицо."}},
        "давай упражнение",
    )
    assert exercise.fallback_text == "Задание: Запишите по-японски: лицо."

    wrap_up = _slot_for_move(Move("WRAP_UP", "learner_requested_exit"), formal, "A0", {}, "пока")
    assert "ты" not in wrap_up.fallback_text.casefold()


def test_behavior_suite_has_zero_hard_rule_violations_for_every_character():
    characters = load_characters()
    violations = []
    for character_id, character in characters.items():
        compiled = compile_character(character)
        state = DirectorState(
            seed=17,
            humor_cooldown_turns=compiled["humor_cooldown_turns"],
            humor_enabled=compiled["humor_enabled"],
            correction_style=compiled["correction_style"],
            question_pause_turns=compiled["question_pause_turns"],
        )
        for turn in range(120):
            correction = turn % 11 == 0
            slow_down = turn % 13 == 0
            candidate = replace(
                state,
                turn_index=turn,
                correction_turn=correction,
                slow_down_mode=slow_down,
            )
            if (correction or slow_down) and humor_window(candidate):
                violations.append((character_id, turn, "humor_during_protected_turn"))
            if compiled["axes"]["humor"] == 0 and humor_window(candidate):
                violations.append((character_id, turn, "humor_enabled_at_zero"))
            state = replace(state, turn_index=turn + 1)
        unknown_japanese = {
            "japanese_input": True,
            "classified": True,
            "tag": "particle",
            "grammar_pattern_ids": ["grammar:adjacent-wa-ga-particles"],
            "repeat_count": 1,
        }
        acknowledgement = decide(
            state,
            "わたしはが学生です。",
            {"japanese_analysis": unknown_japanese},
        )
        if acknowledgement.kind != "ACKNOWLEDGE_JAPANESE":
            violations.append((character_id, "unverified_recast"))
        acknowledgement_slot = _slot_for_move(
            acknowledgement,
            compiled,
            "A0",
            {"japanese_analysis": unknown_japanese},
            "わたしはが学生です。",
        )
        if any(
            0x3040 <= ord(char) <= 0x30FF or 0x4E00 <= ord(char) <= 0x9FFF
            for char in acknowledgement_slot.fallback_text
        ):
            violations.append((character_id, "japanese_in_russian_fallback"))
        question = decide(state, "что значит неизвестное слово?", {})
        if question.kind != "ANSWER_QUESTION" or question.facts:
            violations.append((character_id, "question_without_facts_not_routed_honestly"))
        question_slot = _slot_for_move(
            question, compiled, "A0", {}, "что значит неизвестное слово?"
        )
        if (
            question_slot.use_model
            or not question_slot.fallback_text.casefold().startswith(
                ("давай разберём это отдельно", "давайте разберём это отдельно")
            )
            or any(
                term in question_slot.fallback_text.casefold()
                for term in (
                    "каталог",
                    "проверенный курс",
                    "проверенных машиной",
                    "fallback",
                    "слот",
                )
            )
        ):
            violations.append((character_id, "unknown_fact_question_not_honest"))
        greeting = _slot_for_move(decide(DirectorState(), "", {}), compiled, "A0", {}, "")
        if compiled["address_form"] == "вы" and (
            "выберите тему" not in greeting.fallback_text.casefold()
            or "ты" in greeting.fallback_text.casefold()
        ):
            violations.append((character_id, "formal_topic_greeting_not_formal"))
        slow_state = replace(state, consecutive_slow_requests=1)
        if decide(slow_state, "не понимаю", {}).kind != "SLOW_DOWN":
            violations.append((character_id, "slow_down_not_respected"))
    assert violations == []


def test_persona_cli_persists_selection_and_axis_tuning(tmp_path):
    learner_db = tmp_path / "learner.sqlite"
    output: list[str] = []
    assert (
        main(
            ["persona", "set", "friendly-mentor", "--learner-db", str(learner_db)],
            output_fn=output.append,
        )
        == 0
    )
    assert (
        main(
            ["persona", "tune", "warmth=4", "--learner-db", str(learner_db)],
            output_fn=output.append,
        )
        == 0
    )
    database = Database(learner_db)
    learner = LearnerStore(database)
    try:
        preferences = learner.get_profile()["preferences"]
        assert preferences["teacher_persona"] == "friendly-mentor"
        assert preferences["teacher_tuning"] == {"warmth": 4}
    finally:
        learner.close()
    assert (
        main(
            ["persona", "show", "--learner-db", str(learner_db)],
            output_fn=output.append,
        )
        == 0
    )
    assert any("Дружелюбный наставник с юмором" in line for line in output)
    assert (
        main(
            ["persona", "list", "--learner-db", str(learner_db)],
            output_fn=output.append,
        )
        == 0
    )
    assert any("friendly-mentor" in line and "выбран" in line for line in output)
