from __future__ import annotations

import json
import os
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from japanese_sensei.cli import main
from japanese_sensei.database import Database, _execute_sql_script
from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.teacher.director import (
    DirectorState,
    Move,
    advance_state,
    decide,
    humor_window,
)
from japanese_sensei.teacher.explanations import explanation_facts, load_explanations
from japanese_sensei.teacher.talk import (
    _exercise_hint,
    _question_facts,
    _reply_is_grounded,
    _slot_for_move,
    classify_learner_japanese,
    load_humor_style,
    load_persona,
    run_talk,
)


def _dictionary_path() -> Path:
    project_path = Path(__file__).resolve().parents[1] / "data" / "dictionaries" / "jmdict.sqlite"
    if project_path.is_file():
        return project_path
    configured_home = os.environ.get("SENSEI_HOME")
    candidates = [
        Path(configured_home).expanduser() / "dictionaries" / "jmdict.sqlite"
        if configured_home
        else (
            Path.home() / "Projects" / "japanese-sensei" / "data" / "dictionaries" / "jmdict.sqlite"
        )
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    pytest.skip("JMdict fixture is not installed locally")


def test_persona_has_valid_language_mix_for_each_level():
    persona = load_persona()
    assert persona["name"] == "Sensei"
    assert persona["language_mix"]["A0"] == {"ru": 0.85, "ja": 0.15}
    assert all(
        abs(ratio["ru"] + ratio["ja"] - 1.0) < 0.001 for ratio in persona["language_mix"].values()
    )


def test_first_kana_writing_hint_explains_latin_and_cyrillic_input_modes():
    hint = _exercise_hint(
        {
            "kind": "ru_to_ja",
            "answer_mode": "kana_transcription",
            "accept": ["あお"],
        }
    )
    assert "латиницей" in hint
    assert "ромадзи Hepburn" in hint
    assert "русской транскрипцией" in hint


def test_context_gate_rejects_repeating_a_concept_the_learner_explicitly_rejected():
    assert not _reply_is_grounded(
        "Давай посмотрим на жест руки и определим, какой звук он обозначает.",
        task="Выбери приблизительное звучание знака.",
        learner_input="посмотрим на жест руки при чем тут",
        previous_teacher="Выбери вариант цифрой.",
        move=Move("RETURN_TO_TASK", "offtopic"),
    )


def test_context_gate_rejects_praise_that_invents_topic_mastery():
    assert not _reply_is_grounded(
        "Отлично, что ты понял первые звуки хираганы. Теперь давай писать их по порядку.",
        task="Первые звуки хираганы",
        learner_input="Я понял, получилось.",
        previous_teacher="Привет. Выбери тему.",
        move=Move("PRAISE_SPECIFIC", "learner_reported_progress"),
    )


def test_context_gate_rejects_unrelated_instruction_that_only_reuses_generic_verb():
    assert not _reply_is_grounded(
        "Выбери красный цвет из списка.",
        task="Выбери приблизительное звучание знака あ.",
        learner_input="Как будет красный?",
        previous_teacher="Выбери один вариант цифрой: 1) а; 2) и; 3) у.",
        move=Move("RETURN_TO_TASK", "offtopic_during_open_exercise"),
    )


def test_context_gate_requires_a_grounded_fact_for_answer_question():
    assert not _reply_is_grounded(
        "Красный цвет по-японски — ака.",
        task="Какой звук передаёт знак あ?",
        learner_input="Что означает это задание?",
        previous_teacher="Выбери звук знака.",
        move=Move("ANSWER_QUESTION", "learner_question"),
    )


def test_context_gate_accepts_a_romaji_reply_that_matches_the_active_answer():
    assert _reply_is_grounded(
        "Да, латиница допустима. Ваш ответ ao верен.",
        task="Запиши по-японски слово «синий цвет»; можно использовать ромадзи.",
        learner_input="ao",
        previous_teacher="Можно ответить хираганой, латиницей или русской транскрипцией.",
        move=Move("EVALUATE_EXERCISE", "learner_answered_active_exercise"),
    )


def test_humor_style_is_few_shot_guidance_not_a_fixed_line_bank():
    style = load_humor_style()
    assert 10 <= len(style["examples"]) <= 15
    assert len(style["forbidden"]) >= 6
    assert all("style" in example and "context" in example for example in style["examples"])


def test_humor_window_closes_for_corrections_slowdown_tiredness_silence_and_cooldown():
    state = DirectorState(seed=1, turn_index=20, last_joke_turn=1)
    assert humor_window(state)
    assert not humor_window(replace(state, correction_turn=True))
    assert not humor_window(replace(state, slow_down_mode=True))
    assert not humor_window(replace(state, learner_tired=True))
    assert not humor_window(replace(state, learner_silent=True))
    assert not humor_window(replace(state, last_joke_turn=13))


def test_tired_state_persists_until_the_learner_signals_recovery():
    state = DirectorState(turn_index=10)
    tired = advance_state(state, "я устал", Move("ASK_QUESTION", "test"))
    assert tired.learner_tired
    assert not humor_window(replace(tired, turn_index=11))
    recovered = advance_state(tired, "я готов продолжить", Move("ASK_QUESTION", "test"))
    assert not recovered.learner_tired
    assert humor_window(replace(recovered, turn_index=12))


def test_500_simulated_turns_never_joke_during_correction_or_slowdown_and_respect_budget():
    state = DirectorState(seed=19)
    joke_turns: list[int] = []
    for turn in range(500):
        correction = turn % 19 == 0
        slow_down = turn % 23 == 0
        tired = turn % 37 == 0
        silent = turn % 41 == 0
        candidate = replace(
            state,
            correction_turn=correction,
            slow_down_mode=slow_down,
            learner_tired=tired,
            learner_silent=silent,
        )
        permitted = humor_window(candidate)
        emitted = permitted  # worst-case model: requests humor on every permitted turn
        if correction or slow_down:
            assert not emitted
        if emitted:
            joke_turns.append(turn)
        move = Move(
            "RECAST" if correction else "SLOW_DOWN" if slow_down else "ASK_QUESTION", "simulation"
        )
        state = advance_state(state, "вопрос?", move, humor_emitted=emitted)

    assert len(joke_turns) <= 500 // 8
    assert all(right - left >= 8 for left, right in zip(joke_turns, joke_turns[1:], strict=False))


def test_director_first_turn_always_greets_and_proposes_a_topic():
    assert decide(DirectorState(seed=1), "", {}).kind == "GREET_AND_PROPOSE_TOPIC"
    assert decide(DirectorState(seed=1, turn_index=1), "привет", {}).kind != "JOKE"


def test_director_slows_down_after_two_consecutive_comprehension_signals():
    state = DirectorState(seed=4, turn_index=1)
    first = decide(state, "не понимаю", {})
    assert first.kind == "BACKCHANNEL"
    state = advance_state(state, "не понимаю", first)
    second = decide(state, "не понимаю", {})
    assert second.kind == "SLOW_DOWN"


def test_director_callbacks_only_to_a_topic_that_exists_in_session_memory():
    state = DirectorState(seed=1, turn_index=1)
    assert decide(state, "вернёмся к прошлой теме", {}).kind != "CALLBACK"
    assert decide(state, "вернёмся к прошлой теме", {"last_topic": "знакомство"}).kind == "CALLBACK"


def test_director_recasts_first_classified_error_and_explains_only_when_repeated():
    memory = {
        "japanese_analysis": {
            "classified": True,
            "tag": "particle",
            "grammar_pattern_ids": ["grammar:repeated-particle"],
            "repeat_count": 1,
        },
        "verified_bank": [
            {
                "unit_id": "vocab:neko",
                "unit_status": "machine_verified",
                "phrase_status": "machine_verified",
                "ja": "ねこです",
                "grammar_pattern_id": "grammar:repeated-particle",
            }
        ],
    }
    state = DirectorState(seed=2, turn_index=1)
    first = decide(state, "ねこはです", memory)
    assert first.kind == "RECAST"
    assert first.verified_recast == "ねこです"
    repeated = {
        "japanese_analysis": {**memory["japanese_analysis"], "repeat_count": 2},
        "verified_bank": memory["verified_bank"],
    }
    assert decide(state, "ねこはです", repeated).kind == "EXPLAIN"


def test_director_does_not_invent_recast_when_no_verified_bank_phrase_exists():
    analysis = {"japanese_input": True, "classified": True, "tag": "particle", "repeat_count": 1}
    assert (
        decide(
            DirectorState(seed=1, turn_index=1),
            "ねこはです",
            {"japanese_analysis": analysis},
        ).kind
        == "ACKNOWLEDGE_JAPANESE"
    )
    analysis["repeat_count"] = 2
    assert (
        decide(
            DirectorState(seed=1, turn_index=2),
            "ねこはです",
            {"japanese_analysis": analysis},
        ).kind
        == "ACKNOWLEDGE_JAPANESE"
    )


def test_director_routes_drill_progress_and_exit_requests():
    state = DirectorState(seed=1, turn_index=1)
    verified_bank = [
        {
            "unit_id": "vocab:neko",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "ねこです",
        }
    ]
    assert (
        decide(state, "давай упражнение", {"verified_bank": verified_bank}).kind == "START_EXERCISE"
    )
    assert (
        decide(
            state,
            "давай упражнение",
            {"active_exercise": {"id": "vocab:neko:ex:meaning"}},
        ).reason
        == "learner_requested_exercise"
    )
    assert decide(state, "спасибо, получилось", {}).kind == "PRAISE_SPECIFIC"
    assert decide(state, "пока", {}).kind == "WRAP_UP"


def test_direct_questions_are_routed_to_fact_answer_even_without_facts():
    state = DirectorState(seed=1, turn_index=1)
    for question in (
        "что значит かお?",
        "почему は и が разные?",
        "как сказать спасибо?",
        "это верно?",
    ):
        assert decide(state, question, {}).kind == "ANSWER_QUESTION"
    assert decide(state, "что значит かお?", {}).facts == ()


def test_question_facts_use_verified_word_meaning_or_learner_explanations():
    bank = [
        {
            "unit_id": "vocab:kao",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "headword": "かお",
            "meaning_ru": "лицо",
            "terms": ["かお"],
        },
        {
            "unit_id": "draft:kao",
            "unit_status": "draft_unverified",
            "phrase_status": "draft_unverified",
            "headword": "かお",
            "meaning_ru": "непроверенный смысл",
            "terms": ["かお"],
        },
    ]
    cards = load_explanations()
    assert _question_facts("что значит かお?", bank, cards) == ("Это слово означает «лицо».",)
    grammar = explanation_facts("почему は и が разные?", cards)
    assert grammar and "тему высказывания" in grammar[0]
    assert _question_facts("что значит неизвестное слово?", bank, cards) == ()


def test_answer_question_without_facts_is_an_honest_non_model_fallback():
    move = decide(DirectorState(turn_index=1), "как сказать неизвестное слово?", {})
    slot = _slot_for_move(move, load_persona(), "A0", {}, "как сказать неизвестное слово?")
    assert move.kind == "ANSWER_QUESTION"
    assert not slot.use_model
    assert slot.fallback_text.startswith("Давай разберём это отдельно")
    assert all(
        term not in slot.fallback_text.casefold()
        for term in ("каталог", "проверенный курс", "проверенных машиной", "fallback", "слот")
    )


def test_talk_answers_word_and_grammar_questions_from_verified_facts(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    inputs = iter(["что значит かお?", "почему は и が разные?", "пока"])
    output: list[str] = []
    bank = [
        {
            "unit_id": "vocab:kao",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "かおです。",
            "headword": "かお",
            "kana": "かお",
            "meaning_ru": "лицо",
            "terms": ["かお", "かおです。"],
        }
    ]

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        run_talk(
            learner,
            input_fn=scripted_input,
            output_fn=output.append,
            verified_bank=bank,
            persona=load_persona(),
        )
    finally:
        learner.close()
    assert any("Это слово означает «лицо»." in line for line in output)
    assert any("тему высказывания" in line and "выделяет, кто" in line for line in output)
    learner_replies = [line.casefold() for line in output if line.startswith("RU> ")]
    assert all(
        not any(
            term in line
            for term in ("каталог", "проверенный курс", "проверенных машиной", "fallback", "слот")
        )
        for line in learner_replies
    )


def test_topic_selection_and_exercise_request_start_distinct_real_exercises(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    bank = [
        {
            "unit_id": "vocab:b",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "い",
            "terms": ["い"],
            "exercises": [
                {
                    "id": "b:ex:1",
                    "prompt_ru": "Задание темы два, часть первая",
                    "schedule_eligible": True,
                },
                {
                    "id": "b:ex:2",
                    "prompt_ru": "Задание темы два, часть вторая",
                    "schedule_eligible": True,
                },
            ],
        },
    ]
    topics = [
        {
            "id": "topic:b",
            "title_ru": "Тема вторая",
            "unit_ids": ["vocab:b"],
            "grammar_ids": [],
            "min_level": "A0",
            "interest_tags": ["a", "b"],
        },
    ]
    inputs = iter(["1", "давай упражнение", "пока"])
    output: list[str] = []

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        run_talk(
            learner,
            input_fn=scripted_input,
            output_fn=output.append,
            verified_bank=bank,
            topic_catalog=topics,
            persona=load_persona(),
        )
    finally:
        learner.close()
    assert any("Задание темы два, часть первая" in line for line in output)
    assert any("Задание темы два, часть вторая" in line for line in output)


def test_repeated_model_question_is_replaced_with_a_different_reply(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    inputs = iter(["угу"] * 9 + ["пока"])
    output: list[str] = []

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        run_talk(
            learner,
            input_fn=scripted_input,
            output_fn=output.append,
            fake_llm=True,
            persona=load_persona(),
        )
    finally:
        learner.close()
    replies = [line.removeprefix("RU> ") for line in output if line.startswith("RU> ")]
    repeated = [text for text in set(replies) if replies.count(text) > 1]
    assert repeated == []


def test_director_move_sequence_is_deterministic_for_a_fixed_seed():
    inputs = ["привет", "как дела?", "давай упражнение", "спасибо"] + ["ещё вопрос?"] * 20

    def sequence() -> list[str]:
        state = DirectorState(seed=1234)
        result = []
        for learner_input in inputs:
            move = decide(state, learner_input, {})
            result.append(move.kind)
            state = advance_state(state, learner_input, move)
        return result

    assert sequence() == sequence()


def test_director_recast_uses_only_a_machine_verified_phrase_for_the_matching_grammar():
    bank = [
        {
            "unit_id": "draft:particle",
            "unit_status": "draft_unverified",
            "phrase_status": "draft_unverified",
            "ja": "わたしは学生です。",
            "grammar_pattern_id": "grammar:repeated-particle",
        },
        {
            "unit_id": "vocab:kao",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "かおです。",
            "grammar_pattern_id": "grammar:repeated-particle",
        },
    ]
    move = decide(
        DirectorState(seed=1, turn_index=1),
        "ошибка",
        {
            "verified_bank": bank,
            "japanese_analysis": {
                "classified": True,
                "tag": "particle",
                "repeat_count": 1,
                "grammar_pattern_ids": ["grammar:repeated-particle"],
            },
        },
    )
    assert move.kind == "RECAST"
    assert move.verified_recast == "かおです。"
    assert move.unit_ids == ("vocab:kao",)


def test_micro_drill_and_question_never_select_a_draft_phrase():
    draft_only = [
        {
            "unit_id": "draft:unit",
            "unit_status": "draft_unverified",
            "phrase_status": "draft_unverified",
            "ja": "これは未確認です。",
        }
    ]
    state = DirectorState(seed=3, turn_index=1)
    drill = decide(state, "давай упражнение", {"verified_bank": draft_only})
    question = decide(state, "продолжим", {"verified_bank": draft_only})
    assert drill.kind == "START_EXERCISE" and drill.verified_recast is None
    assert question.kind == "ASK_QUESTION" and question.verified_recast is None


def test_talk_labels_machine_verified_japanese_and_never_outputs_draft_phrase(tmp_path):
    learner_db = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(learner_db)
    inputs = iter(["лицо", "пока"])
    output: list[str] = []
    bank = [
        {
            "unit_id": "vocab:kao",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "かおです。",
            "grammar_pattern_id": "grammar:noun-copula-desu",
            "terms": ["かお", "かおです。"],
        },
        {
            "unit_id": "draft:unit",
            "unit_status": "draft_unverified",
            "phrase_status": "draft_unverified",
            "ja": "これは未確認です。",
            "terms": ["これは未確認です。"],
        },
    ]

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        run_talk(
            learner,
            input_fn=scripted_input,
            output_fn=output.append,
            fake_llm=True,
            verified_bank=bank,
        )
        japanese_lines = [line for line in output if line.startswith("JA>")]
        assert japanese_lines == []
        assert all("これは未確認です" not in line for line in output)
    finally:
        learner.close()


def test_fake_talk_recasts_a_classified_particle_error_from_machine_verified_bank(tmp_path):
    dictionary_path = _dictionary_path()
    learner_db = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(learner_db)
    inputs = iter(["わたしはは学生です。", "пока"])
    output: list[str] = []
    bank = [
        {
            "unit_id": "vocab:neko",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "ねこです。",
            "grammar_pattern_id": "grammar:repeated-particle",
            "terms": ["ねこ", "ねこです。"],
        }
    ]
    topic_catalog = [
        {
            "id": "topic:particle-recast-test",
            "title_ru": "Частицы",
            "unit_ids": ["vocab:neko"],
            "grammar_ids": ["grammar:repeated-particle"],
            "min_level": "A0",
            "interest_tags": ["particles"],
        }
    ]

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        with DictionaryRepository(dictionary_path) as dictionary:
            run_talk(
                learner,
                input_fn=scripted_input,
                output_fn=output.append,
                fake_llm=True,
                validator=JapaneseValidator(dictionary),
                known_terms={"ねこ", "ねこです。"},
                verified_bank=bank,
                topic_catalog=topic_catalog,
            )
        assert "JA> わたしは学生です。" in output
        assert not any("проверено машиной" in line for line in output)
    finally:
        learner.close()


def test_adjacent_wa_ga_error_gets_code_built_gated_recast(tmp_path):
    dictionary_path = _dictionary_path()
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    inputs = iter(["わたしはが学生です。", "пока"])
    output: list[str] = []
    bank = [
        {
            "unit_id": "vocab:kao",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "かおです。",
            "grammar_pattern_id": "grammar:noun-copula-desu",
            "terms": ["かお", "かおです。"],
        }
    ]
    topics = [
        {
            "id": "topic:recast",
            "title_ru": "Простые фразы",
            "unit_ids": ["vocab:kao"],
            "grammar_ids": ["grammar:adjacent-wa-ga-particles"],
            "min_level": "A0",
            "interest_tags": [],
        }
    ]

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        with DictionaryRepository(dictionary_path) as dictionary:
            run_talk(
                learner,
                input_fn=scripted_input,
                output_fn=output.append,
                validator=JapaneseValidator(dictionary),
                known_terms={"かお", "かおです。"},
                verified_bank=bank,
                topic_catalog=topics,
            )
        assert "JA> わたしは学生です。" in output
        assert not any("проверено машиной" in line for line in output)
    finally:
        learner.close()


def test_known_stative_particle_template_recasts_wo_to_ga_through_gate(tmp_path):
    dictionary_path = _dictionary_path()
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    inputs = iter(["わたしはねこを好きです。", "пока"])
    output: list[str] = []
    bank = [
        {
            "unit_id": "vocab:neko",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "ねこです。",
            "grammar_pattern_id": "grammar:noun-copula-desu",
            "terms": ["ねこ", "ねこです。"],
        }
    ]
    topics = [
        {
            "id": "topic:stative-recast",
            "title_ru": "Частицы",
            "unit_ids": ["vocab:neko"],
            "grammar_ids": ["grammar:invalid-wo-stative-predicate"],
            "min_level": "A0",
            "interest_tags": [],
        }
    ]

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        with DictionaryRepository(dictionary_path) as dictionary:
            run_talk(
                learner,
                input_fn=scripted_input,
                output_fn=output.append,
                validator=JapaneseValidator(dictionary),
                known_terms={"ねこ", "ねこです。"},
                verified_bank=bank,
                topic_catalog=topics,
            )
        assert "JA> わたしはねこが好きです。" in output
        assert not any("проверено машиной" in line for line in output)
    finally:
        learner.close()


def test_active_exercise_answer_is_checked_and_first_hint_is_returned(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    inputs = iter(["1", "давай упражнение", "かおです。", "пока"])
    output: list[str] = []
    bank = [
        {
            "unit_id": "vocab:kao",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "かおです。",
            "terms": ["かお", "かおです。"],
            "exercises": [
                {
                    "id": "kao:ex:first",
                    "kind": "ja_to_ru",
                    "skill": "recall",
                    "prompt_ru": "Назови значение слова.",
                    "accept": ["лицо"],
                    "hint_ru": "Вспомни значение слова.",
                    "schedule_eligible": True,
                    "mastery_eligible": True,
                },
                {
                    "id": "kao:ex:second",
                    "kind": "ja_to_ru",
                    "skill": "recall",
                    "prompt_ru": "Назови значение выражения.",
                    "accept": ["лицо"],
                    "hint_ru": "Сначала выдели основное слово.",
                    "schedule_eligible": True,
                    "mastery_eligible": True,
                },
            ],
        }
    ]
    topics = [
        {
            "id": "topic:kao-exercise",
            "title_ru": "Слова и выражения",
            "unit_ids": ["vocab:kao"],
            "grammar_ids": [],
            "min_level": "A0",
            "interest_tags": [],
        }
    ]

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        result = run_talk(
            learner,
            input_fn=scripted_input,
            output_fn=output.append,
            verified_bank=bank,
            topic_catalog=topics,
        )
        evaluated = [item for item in result.turn_metrics if item["move"] == "EVALUATE_EXERCISE"]
        assert len(evaluated) == 1
        assert evaluated[0]["exercise_outcome"] == "incorrect"
        assert evaluated[0]["exercise_answer"] == "かおです。"
        assert any(
            "Пока неверно. Первая подсказка: Сначала выдели основное слово." in line
            for line in output
        ), "\n".join(output)
        assert learner.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
    finally:
        learner.close()


def test_unclassified_japanese_is_not_corrected():
    analysis = classify_learner_japanese("知らない文です", None, set())
    move = decide(
        DirectorState(seed=1, turn_index=1),
        "知らない文です",
        {"japanese_analysis": analysis},
    )
    assert not analysis["classified"]
    assert move.kind == "ACKNOWLEDGE_JAPANESE"


def test_200_scripted_dialogues_obey_correction_and_humor_rules():
    scripted_inputs = ["привет", "не понимаю", "не понимаю", "спасибо"] + [
        "как дела?" for _ in range(20)
    ]
    for seed in range(200):
        state = DirectorState(seed=seed)
        memory = {}
        joke_turns = []
        for index, learner_input in enumerate(scripted_inputs):
            turn_memory = memory
            if index % 6 == 1:
                turn_memory = {
                    "japanese_analysis": {
                        "classified": True,
                        "tag": "particle",
                        "verified_recast": "ねこです",
                        "unit_ids": ("vocab:neko",),
                        "repeat_count": 1,
                    }
                }
            elif index % 6 == 2:
                turn_memory = {
                    "japanese_analysis": {
                        "classified": True,
                        "tag": "particle",
                        "verified_recast": "ねこです",
                        "unit_ids": ("vocab:neko",),
                        "repeat_count": 2,
                    }
                }
            move = decide(state, learner_input, turn_memory)
            corrections = int(move.kind in {"RECAST", "EXPLAIN"})
            assert corrections <= 1
            if corrections:
                assert move.kind != "JOKE"
            if move.kind == "JOKE":
                joke_turns.append(state.turn_index)
            state = advance_state(state, learner_input, move)
        assert len(joke_turns) <= len(scripted_inputs) // 8
        assert all(
            right - left >= 8 for left, right in zip(joke_turns, joke_turns[1:], strict=False)
        )


def test_backchannel_is_phatic_and_wrap_up_is_fact_constrained(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    inputs = iter(["не понимаю", "пока"])
    output: list[str] = []
    bank = [
        {
            "unit_id": "vocab:ao",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "あお",
            "terms": ["あお"],
        }
    ]
    topic_catalog = [
        {
            "id": "topic:colors-test",
            "title_ru": "Цвета",
            "unit_ids": ["vocab:ao"],
            "grammar_ids": [],
            "min_level": "A0",
            "interest_tags": ["colors"],
        }
    ]

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        run_talk(
            learner,
            input_fn=scripted_input,
            output_fn=output.append,
            fake_llm=True,
            verified_bank=bank,
            topic_catalog=topic_catalog,
        )
    finally:
        learner.close()

    assert any("какая часть последнего объяснения" in line and "неясной" in line for line in output)
    assert any("Сегодня мы выбрали тему «Цвета»." in line for line in output)
    assert all(
        "освоил" not in line.casefold() and "выучил" not in line.casefold() for line in output
    )


def test_backchannel_and_wrap_up_each_have_at_least_five_grounded_fallbacks():
    persona = load_persona()
    backchannel = _slot_for_move(Move("BACKCHANNEL", "test"), persona, "A0", {}, "не понимаю")
    wrap_up = _slot_for_move(
        Move("WRAP_UP", "test"), persona, "A0", {"last_topic": "Цвета"}, "пока"
    )

    assert not backchannel.use_model
    assert not backchannel.fact_mode
    assert wrap_up.use_model and wrap_up.fact_mode
    assert len(backchannel.fallback_variants) >= 5
    assert len(wrap_up.fallback_variants) >= 5


def test_talk_records_only_contextual_humor_that_passed_the_open_window(tmp_path):
    class AlwaysHumorClient:
        def __init__(self):
            self.requests = []

        def chat(self, model, messages, schema, *, temperature=0.0):
            request = json.loads(messages[1]["content"])
            if "humor" in schema.get("properties", {}):
                self.requests.append(request)
                return json.dumps(
                    {"humor": "У этой темы уже появился первый набросок."}, ensure_ascii=False
                ), {}
            self.requests.append(request)
            action = request["required_action"]
            slot = request["ru_slots"][0]
            if action == "wrap_up" and slot["facts"]:
                reply = "Сегодня мы выбрали тему {fact:1}. Спасибо за разговор."
            else:
                reply = "Продолжим разговор спокойно."
            return json.dumps({"action": action, "ru_slots": [reply]}, ensure_ascii=False), {}

    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    inputs = iter(["угу"] * 8 + ["пока"])
    output: list[str] = []
    client = AlwaysHumorClient()
    bank = [
        {
            "unit_id": "vocab:ao",
            "unit_status": "machine_verified",
            "phrase_status": "machine_verified",
            "ja": "あお",
            "terms": ["あお"],
        }
    ]
    topics = [
        {
            "id": "topic:colors-test",
            "title_ru": "Цвета",
            "unit_ids": ["vocab:ao"],
            "grammar_ids": [],
            "min_level": "A0",
            "interest_tags": ["colors"],
        }
    ]

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        result = run_talk(
            learner,
            input_fn=scripted_input,
            output_fn=output.append,
            verified_bank=bank,
            topic_catalog=topics,
            llm_client=client,
            persona=load_persona(),
        )
    finally:
        learner.close()

    assert len(result.humor_samples) == 1
    assert result.humor_samples[0]["humor"] == "У этой темы уже появился первый набросок."
    assert len(result.humor_samples[0]["context"]) == 3
    assert result.humor_samples[0]["topic"] == "Цвета"
    open_requests = [item for item in client.requests if "last_messages" in item]
    assert open_requests
    assert all(len(item["last_messages"]) <= 3 for item in open_requests)


def test_talk_cli_fake_llm_persists_initial_greeting_and_scripted_turns(tmp_path):
    learner_db = tmp_path / "learner.sqlite"
    inputs = iter(["привет", "не понимаю"])
    output: list[str] = []

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    exit_code = main(
        ["talk", "--fake-llm", "--seed", "1", "--learner-db", str(learner_db)],
        input_fn=scripted_input,
        output_fn=output.append,
    )

    assert exit_code == 0
    assert len([line for line in output if line.startswith("RU>")]) >= 3
    assert output[0].startswith("RU> Темы на выбор:")
    assert output[0].count(")") == 1
    assert "Первые звуки хираганы" in output[0]
    database = Database(learner_db)
    learner = LearnerStore(database)
    try:
        sessions = learner.connection.execute(
            "SELECT id, ended_at FROM learning_sessions WHERE session_type = 'conversation'"
        ).fetchall()
        assert len(sessions) == 1
        assert sessions[0]["ended_at"] is not None
        turns = learner.list_dialog_turns(sessions[0]["id"])
        assert len(turns) == 3
        assert turns[0]["move"] == "GREET_AND_PROPOSE_TOPIC"
        assert all("segments" in turn for turn in turns)
    finally:
        learner.close()


def test_talk_cli_keeps_a_new_learner_on_the_alphabet_topic(tmp_path):
    learner_db = tmp_path / "learner.sqlite"
    inputs = iter(["2", "другая тема", "пока"])
    output: list[str] = []

    def scripted_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    assert (
        main(
            ["talk", "--fake-llm", "--seed", "3", "--learner-db", str(learner_db)],
            input_fn=scripted_input,
            output_fn=output.append,
        )
        == 0
    )
    assert not any("Тогда следующая тема" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        focus = connection.execute(
            "SELECT focus FROM learning_sessions WHERE session_type='conversation'"
        ).fetchone()[0]
        assert focus == "topic:hiragana-sounds"
    finally:
        connection.close()
    database = Database(learner_db)
    learner = LearnerStore(database)
    try:
        assert learner.list_recent_topic_ids(limit=3) == ["topic:hiragana-sounds"]
    finally:
        learner.close()


def test_schema_v12_migrates_a_copy_of_v11_without_losing_sessions(tmp_path):
    source = tmp_path / "v11.sqlite"
    connection = sqlite3.connect(source)
    connection.execute(
        "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    import japanese_sensei.database as database_module

    for version in range(1, 12):
        _execute_sql_script(connection, getattr(database_module, f"_MIGRATION_{version}"))
        connection.execute(
            "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            (version, "2026-12-04T00:00:00+00:00"),
        )
    connection.execute(
        """INSERT INTO learning_sessions(
            id, session_type, focus, started_at, model_provider, model_name, metadata_json
        ) VALUES (
            'legacy-session', 'conversation', '', '2026-12-04T00:00:00+00:00', '', '', '{}'
        )"""
    )
    connection.commit()
    connection.close()

    copied = tmp_path / "learner-copy.sqlite"
    shutil.copy2(source, copied)
    database = Database(copied)
    try:
        database.initialize()
        assert (
            database.connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
            ).fetchone()[0]
            == 12
        )
        assert (
            database.connection.execute(
                "SELECT id FROM learning_sessions WHERE id = 'legacy-session'"
            ).fetchone()[0]
            == "legacy-session"
        )
        assert (
            database.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='dialog_turns'"
            ).fetchone()[0]
            == "dialog_turns"
        )
    finally:
        database.close()
