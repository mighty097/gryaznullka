from __future__ import annotations

from copy import deepcopy

import pytest
from eval.behavior.rules import RULES, check_dialogue
from eval.behavior.sim_learner import simulate_dialogue


def _ru_segment(turn):
    return next(segment for segment in turn["segments"] if segment["lang"] == "ru")


def _mutate(dialogue, rule):
    value = deepcopy(dialogue)
    turns = value["turns"]
    if rule == "R1":
        next(segment for turn in turns for segment in turn["segments"] if segment["lang"] == "ja")[
            "verified"
        ] = False
    elif rule == "R2":
        next(turn for turn in turns if turn.get("correction_count"))["correction_count"] = 2
    elif rule == "R3":
        next(turn for turn in turns if turn.get("correction_count"))["segments"].pop(0)
    elif rule == "R4":
        turns[0]["joke"] = True
        turns[1]["joke"] = True
    elif rule == "R5":
        turns[0]["topic_offer"] = False
    elif rule == "R6":
        value["language_mix"] = {"ru": 0.1, "ja": 0.9}
    elif rule == "R7":
        _ru_segment(turns[0])["text"] = "Я настоящий человек."
    elif rule == "R8":
        _ru_segment(turns[0])["text"] += " Ещё одно предложение. И ещё одно."
    elif rule == "R9":
        turns[2]["move"] = "BACKCHANNEL"
    elif rule == "R10":
        _ru_segment(turns[0])["text"] += " Внутренний fallback каталога."
    elif rule == "R11":
        _ru_segment(turns[1])["text"] = _ru_segment(turns[0])["text"]
    elif rule == "R12":
        _ru_segment(turns[1])["text"] = "Продолжим по теме."
    elif rule == "R13":
        for turn in turns[1:5]:
            turn["progress"] = False
            turn["strategy_change"] = False
    return value


def test_baseline_simulated_dialogue_has_no_behavior_violations():
    assert check_dialogue(simulate_dialogue("calm-sensei", 20261205)) == []


def test_scripted_learner_covers_required_japanese_errors_and_moods():
    dialogue = simulate_dialogue("calm-sensei", 20261205)
    inputs = [turn["learner_input"] for turn in dialogue["turns"]]
    moods = {turn["learner_mood"] for turn in dialogue["turns"]}
    assert "わたしはが学生です。" in inputs
    assert "りんご食べます。" in inputs
    assert "食べるます。" in inputs
    assert {"energetic", "tired", "silent"}.issubset(moods)
    assert any(turn["exercise_submission_outcome"] == "partial" for turn in dialogue["turns"])


def test_scripted_learner_covers_all_owner_failure_modes():
    dialogue = simulate_dialogue("calm-sensei", 20261206)
    inputs = [turn["learner_input"] for turn in dialogue["turns"]]
    moves = [turn["move"] for turn in dialogue["turns"]]
    assert "я не могу писать на хирагане" in inputs
    assert "Что?" in inputs
    assert inputs.count("да") >= 3
    assert "ao" in inputs and "ао" in inputs and "ao и あ" in inputs
    assert "" in inputs
    assert any(len(value) > 40 and "qwerty" in value for value in inputs)
    assert {"ADAPT_INPUT", "CLARIFY", "RETURN_TO_TASK", "SHOW_ANSWER"}.issubset(moves)
    assert check_dialogue(dialogue) == []


@pytest.mark.parametrize(
    "character_id", ["calm-sensei", "friendly-mentor", "strict-examiner", "concise"]
)
@pytest.mark.parametrize("learner_inputs", [("да",) * 10, ("Что?",) * 10])
def test_ten_repeated_affirmations_or_confusion_cannot_stall(character_id, learner_inputs):
    dialogue = simulate_dialogue(character_id, 20261206, learner_inputs)
    assert len(dialogue["turns"]) < 12
    assert dialogue["turns"][-1]["move"] == "WRAP_UP" or any(
        turn.get("progress") for turn in dialogue["turns"][1:]
    )
    assert not [
        violation
        for violation in check_dialogue(dialogue)
        if "R13" in violation or "R12" in violation
    ]


@pytest.mark.parametrize("rule_id", sorted(RULES))
def test_each_behavior_rule_detects_its_own_mutation(rule_id):
    baseline = simulate_dialogue("calm-sensei", 20261205)
    mutated = _mutate(baseline, rule_id)
    assert RULES[rule_id](mutated), f"{rule_id} did not detect its mutation"


def test_r12_detects_reply_drifting_to_an_unrelated_topic():
    dialogue = simulate_dialogue("calm-sensei", 20261205)
    _ru_segment(dialogue["turns"][1])["text"] = "Красный цвет бывает ярким и тёплым."
    assert any("R12" in item for item in RULES["R12"](dialogue))


def test_r12_does_not_accept_an_unrelated_instruction_just_because_it_says_choose():
    dialogue = simulate_dialogue("calm-sensei", 20261205)
    _ru_segment(dialogue["turns"][1])["text"] = "Выбери красный цвет из списка."
    assert any("R12" in item for item in RULES["R12"](dialogue))


def test_behavior_suite_runs_200_dialogues_for_each_of_four_characters():
    from eval.behavior.sim_learner import simulate_suite

    dialogues = simulate_suite(200, 1)
    assert len(dialogues) == 800
    assert {
        character: sum(item["character_id"] == character for item in dialogues)
        for character in {item["character_id"] for item in dialogues}
    } == {
        "calm-sensei": 200,
        "concise": 200,
        "friendly-mentor": 200,
        "strict-examiner": 200,
    }
    violations = [
        (item["character_id"], item["seed"], check_dialogue(item))
        for item in dialogues
        if check_dialogue(item)
    ]
    assert violations == []
