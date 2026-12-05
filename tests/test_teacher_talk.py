from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from japanese_sensei.cli import main
from japanese_sensei.content_builder import load_content
from japanese_sensei.database import Database, _execute_sql_script
from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.teacher.director import DirectorState, advance_state, decide
from japanese_sensei.teacher.talk import classify_learner_japanese, load_persona, run_talk
from japanese_sensei.teacher.topics import propose_topics


def test_persona_has_valid_language_mix_for_each_level():
    persona = load_persona()
    assert persona["name"] == "Sensei"
    assert persona["language_mix"]["A0"] == {"ru": 0.85, "ja": 0.15}
    assert all(
        abs(ratio["ru"] + ratio["ja"] - 1.0) < 0.001 for ratio in persona["language_mix"].values()
    )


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
    repeated = {"japanese_analysis": {**memory["japanese_analysis"], "repeat_count": 2}}
    assert decide(state, "ねこはです", repeated).kind == "EXPLAIN"


def test_director_does_not_invent_recast_when_no_verified_bank_phrase_exists():
    analysis = {"japanese_input": True, "classified": True, "tag": "particle", "repeat_count": 1}
    assert (
        decide(
            DirectorState(seed=1, turn_index=1),
            "ねこはです",
            {"japanese_analysis": analysis},
        ).kind
        == "ASK_QUESTION"
    )
    analysis["repeat_count"] = 2
    assert (
        decide(
            DirectorState(seed=1, turn_index=2),
            "ねこはです",
            {"japanese_analysis": analysis},
        ).kind
        == "EXPLAIN"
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
    assert decide(state, "давай упражнение", {"verified_bank": verified_bank}).kind == "MICRO_DRILL"
    assert decide(state, "спасибо, получилось", {}).kind == "PRAISE_SPECIFIC"
    assert decide(state, "пока", {}).kind == "WRAP_UP"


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
    assert drill.kind == "ASK_QUESTION" and drill.verified_recast is None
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
        assert japanese_lines == ["JA> かおです。 (проверено машиной)"]
        assert all("これは未確認です" not in line for line in output)
    finally:
        learner.close()


def test_fake_talk_recasts_a_classified_particle_error_from_machine_verified_bank(tmp_path):
    dictionary_path = (
        Path(__file__).resolve().parents[1] / "data" / "dictionaries" / "jmdict.sqlite"
    )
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
        assert "JA> ねこです。 (проверено машиной)" in output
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
    assert move.kind == "ASK_QUESTION"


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
    assert output[0].count(")") == 3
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


def test_talk_cli_topic_number_selection_and_decline_persist_the_next_topic(tmp_path):
    learner_db = tmp_path / "learner.sqlite"
    inputs = iter(["2", "другая тема", "пока"])
    output: list[str] = []
    verified_units = [
        unit
        for unit in load_content(Path(__file__).resolve().parents[1] / "content" / "levels")
        if unit.data["metadata"].get("publication_status") == "machine_verified"
    ]
    expected = propose_topics(
        {
            "level": "A0",
            "available_unit_ids": {unit.data["id"] for unit in verified_units},
            "seed": 3,
        },
        k=12,
    )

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
    assert any("Тогда следующая тема" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        focus = connection.execute(
            "SELECT focus FROM learning_sessions WHERE session_type='conversation'"
        ).fetchone()[0]
        assert focus == f"topic:{expected[3].id}"
    finally:
        connection.close()
    database = Database(learner_db)
    learner = LearnerStore(database)
    try:
        assert learner.list_recent_topic_ids(limit=3) == [expected[3].id]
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
