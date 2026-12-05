from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from japanese_sensei import Database, LearnerStore
from japanese_sensei import learner_store as learner_store_module
from japanese_sensei.backup import create_learner_backup, restore_learner_backup
from japanese_sensei.cli import main
from japanese_sensei.content_builder import build_content
from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.lesson_engine import (
    ContentCurriculumEngine,
    LessonSelection,
    skill_for_exercise,
)
from japanese_sensei.lesson_runner import LessonRunner, _hint_for_level, evaluate_answer_outcome


def test_ao_short_translation_is_correct_and_only_generic_color_is_partial(tmp_path):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    build_content(
        project / "content" / "levels",
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    with ContentRepository(content_db) as content:
        unit = content.get_unit("vocab:ao")
        exercise = next(item for item in unit["exercises"] if item["id"] == "vocab:ao:ex:meaning")
        assert (
            evaluate_answer_outcome(
                "синий", exercise["accept"], accept_partial=exercise["accept_partial"]
            )
            == "correct"
        )
        assert (
            evaluate_answer_outcome(
                "цвет", exercise["accept"], accept_partial=exercise["accept_partial"]
            )
            == "partial"
        )
        assert (
            evaluate_answer_outcome(
                "синий оттенок", exercise["accept"], accept_partial=exercise["accept_partial"]
            )
            == "incorrect"
        )


def test_second_hint_uses_a_distinct_machine_verified_option(tmp_path):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    build_content(
        project / "content" / "levels",
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    with ContentRepository(content_db) as content:
        engine = ContentCurriculumEngine(content, learner)
        unit = content.get_unit("kana:a")
        exercise = next(item for item in unit["exercises"] if item["kind"] == "kana_to_sound_ru")
        runner = LessonRunner(engine, learner)
        distractor = runner._verified_hint_distractor(unit, exercise)
        assert distractor
        assert distractor not in exercise["accept"]
        hint = _hint_for_level(exercise, 2, unit, verified_distractor=distractor)
        assert "выбери между" in hint
        assert exercise["accept"][0] in hint
        assert distractor in hint
    learner.close()


def test_sensei_today_fake_llm_creates_a_completed_topic_session(tmp_path):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    learner_db = tmp_path / "learner.sqlite"
    build_content(
        project / "content" / "levels",
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    output: list[str] = []

    def answer(prompt: str) -> str:
        if prompt.startswith("Тема"):
            return "1"
        if prompt.startswith("Ты:"):
            return "да"
        return "не знаю"

    exit_code = main(
        [
            "today",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
            "--fake-llm",
            "--seed",
            "5",
            "--minutes",
            "10",
        ],
        input_fn=answer,
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("Привет. Выбери тему на сегодня:" in line for line in output)
    assert any("Прогресс дневной цели:" in line for line in output)
    learner = LearnerStore(Database(learner_db))
    try:
        session = learner.connection.execute(
            "SELECT * FROM learning_sessions ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        assert session is not None
        assert session["session_type"] == "lesson"
        assert session["ended_at"] is not None
        assert session["model_provider"] == "fake"
        assert session["model_name"] == "fake-llm"
        assert session["focus"].startswith("topic:")
        exercise_ids = learner.connection.execute(
            "SELECT DISTINCT exercise_id FROM attempts WHERE session_id = ?",
            (session["id"],),
        ).fetchall()
        assert 3 <= len(exercise_ids) <= 5
        turns = learner.connection.execute(
            "SELECT COUNT(*) FROM dialog_turns WHERE session_id = ?", (session["id"],)
        ).fetchone()[0]
        assert turns >= 5
    finally:
        learner.close()


def test_ideal_learner_completes_a0_within_25_of_30_days_without_repeating_new_exercises(
    tmp_path, monkeypatch
):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    learner_db = tmp_path / "learner.sqlite"
    build_content(
        project / "content" / "levels",
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(learner_store_module, "_now", lambda: clock[0])
    learner = LearnerStore(Database(learner_db))
    try:
        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            unit_ids = [
                unit["id"]
                for module in content.list_modules("A0")
                for unit in content.list_units(module["id"])
            ]
            seen_new_exercises = set()
            completion_day = {}
            completed_in = None

            for day in range(1, 31):
                plan = engine.plan_lesson(
                    level="A0",
                    include_drafts=False,
                    max_new_units=1,
                    max_exercises=4,
                    max_warmup_reviews=5,
                )
                if plan is None:
                    break
                session_id = learner.start_session("lesson", focus=f"ideal-day-{day}")
                for selection in plan.reviews:
                    exercise = selection.exercise
                    unit = selection.unit
                    learner.record_attempt(
                        session_id=session_id,
                        content_id=exercise.get("grammar_pattern_id") or unit["id"],
                        exercise_id=exercise["id"],
                        skill=skill_for_exercise(exercise),
                        prompt=exercise.get("prompt_ru")
                        or exercise.get("prompt_ja")
                        or "Повторение",
                        answer=exercise["accept"][0],
                        outcome="correct",
                        schedule_rating=(
                            3
                            if exercise.get(
                                "schedule_eligible", exercise.get("mastery_eligible", True)
                            )
                            else None
                        ),
                        mastery_eligible=exercise.get("mastery_eligible", True),
                    )
                for selection in plan.new_units:
                    unit = selection.unit
                    learner.introduce_grammar_patterns_for_unit(unit["id"])
                    for exercise in selection.exercises or (selection.exercise,):
                        key = (unit["id"], exercise["id"])
                        assert key not in seen_new_exercises, f"new exercise repeated: {key}"
                        seen_new_exercises.add(key)
                        learner.record_attempt(
                            session_id=session_id,
                            content_id=exercise.get("grammar_pattern_id") or unit["id"],
                            exercise_id=exercise["id"],
                            skill=skill_for_exercise(exercise),
                            prompt=exercise.get("prompt_ru") or exercise.get("prompt_ja") or "Урок",
                            answer=exercise["accept"][0],
                            outcome="correct",
                            schedule_rating=(
                                3
                                if exercise.get(
                                    "schedule_eligible", exercise.get("mastery_eligible", True)
                                )
                                else None
                            ),
                            mastery_eligible=exercise.get("mastery_eligible", True),
                        )
                learner.finish_session(session_id, summary=f"ideal-day-{day}")
                for unit_id in unit_ids:
                    if unit_id not in completion_day and engine._unit_completed(unit_id):
                        completion_day[unit_id] = day
                if len(completion_day) == len(unit_ids):
                    completed_in = day
                    break
                clock[0] += timedelta(days=1)

            assert completed_in == 25
            assert len(seen_new_exercises) >= 80
            assert max(completion_day.values()) == 25
            assert (
                engine.plan_lesson(
                    level="A0",
                    include_drafts=False,
                    max_new_units=1,
                    max_exercises=4,
                    max_warmup_reviews=5,
                )
                is None
            )
    finally:
        learner.close()


def test_learning_journey_survives_delayed_retry_restart_and_backup_restore(tmp_path):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    learner_db = tmp_path / "learner.sqlite"
    backup_dir = tmp_path / "backups"
    restored_db = tmp_path / "restored" / "learner.sqlite"
    build = build_content(
        project / "content" / "levels",
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )
    assert (build.units, build.patterns, build.exercises) == (20, 20, 86)

    database = Database(learner_db)
    learner = LearnerStore(database)
    output: list[str] = []
    answers = iter(["あ", "ошибка", "а", "あ", "а"])
    with ContentRepository(content_db) as content:
        runner = LessonRunner(
            ContentCurriculumEngine(content, learner),
            learner,
            input_fn=lambda _prompt: next(answers, "あ"),
            output_fn=output.append,
        )
        assert runner.run_once(level="A0", include_drafts=True)

    session = learner.connection.execute(
        """SELECT id FROM learning_sessions WHERE session_type = 'lesson'
           ORDER BY started_at DESC LIMIT 1"""
    ).fetchone()
    assert session is not None
    session_id = session["id"]
    attempts = learner.connection.execute(
        """SELECT exercise_id, outcome, hint_level, revealed, mastery_eligible
           FROM attempts WHERE session_id = ? ORDER BY id""",
        (session_id,),
    ).fetchall()
    assert [row["exercise_id"] for row in attempts] == [
        "kana:a:ex:write",
        "kana:a:ex:sound",
        "kana:a:ex:identify-choice",
        "kana:a:ex:copy",
        "kana:a:ex:sound",
    ]
    assert [row["outcome"] for row in attempts] == [
        "correct",
        "incorrect",
        "correct",
        "correct",
        "correct",
    ]
    assert [row["hint_level"] for row in attempts] == [0, 1, 0, 0, 1]
    assert [row["mastery_eligible"] for row in attempts] == [1, 1, 0, 0, 1]
    assert any("не повторяем это задание сразу" in line.casefold() for line in output)
    assert any("ОТЛОЖЕННОЕ ПОВТОРЕНИЕ" in line for line in output)
    reviews = learner.connection.execute("SELECT rating FROM reviews ORDER BY id").fetchall()
    assert [row["rating"] for row in reviews] == [3, 1, 2]
    performance = learner.get_session_performance(session_id)
    assert performance["attempts"] == 5
    assert performance["correct"] == 1
    assert performance["assisted_correct"] == 1
    assert performance["incorrect"] == 1
    assert performance["practice_correct"] == 2
    summary = learner.connection.execute(
        "SELECT summary FROM learning_sessions WHERE id = ?", (session_id,)
    ).fetchone()["summary"]
    assert "exercises=5" in summary
    assert not learner.has_successful_skill("kana:a", "write")
    assert not learner.has_successful_skill("kana:a", "recognize")
    learner.close()

    # A fresh application instance must see exactly the committed lesson state.
    database = Database(learner_db)
    learner = LearnerStore(database)
    assert learner.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 5
    assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 3
    assert learner.get_session_performance(session_id) == performance

    # Simulate two separated, independent write-skill reviews; recognition is untouched.
    write_card = learner.get_card("kana:a", "write")
    assert write_card is not None
    payload = json.loads(write_card["fsrs_json"])
    reviewed_at = datetime.now(UTC)
    payload["card"].update(
        state=2,
        due=(reviewed_at + timedelta(days=2)).isoformat(),
        last_review=reviewed_at.isoformat(),
    )
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET fsrs_json = ? WHERE id = ?",
            (json.dumps(payload), write_card["id"]),
        )
        write_attempt_id = learner.connection.execute(
            """SELECT id FROM attempts
               WHERE content_id = 'kana:a' AND exercise_id = 'kana:a:ex:write'
               ORDER BY id DESC LIMIT 1"""
        ).fetchone()["id"]
        learner.connection.execute(
            "UPDATE reviews SET reviewed_at = ? WHERE card_id = ?",
            ((reviewed_at - timedelta(days=2)).isoformat(), write_card["id"]),
        )
        learner.connection.execute(
            "INSERT INTO reviews(card_id, attempt_id, rating, reviewed_at) VALUES (?, ?, 3, ?)",
            (write_card["id"], write_attempt_id, reviewed_at.isoformat()),
        )
    assert learner.has_successful_skill("kana:a", "write")
    assert not learner.has_successful_skill("kana:a", "recognize")

    snapshot = create_learner_backup(learner_db, backup_dir)
    assert snapshot is not None and snapshot.path.is_file()
    learner.close()

    restored = restore_learner_backup(snapshot.path, restored_db, backup_dir)
    assert restored.path == restored_db
    connection = sqlite3.connect(restored_db)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 5
        assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 4
        assert connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 12
    finally:
        connection.close()

    restored_database = Database(restored_db)
    restored_learner = LearnerStore(restored_database)
    try:
        assert restored_learner.has_successful_skill("kana:a", "write")
        assert not restored_learner.has_successful_skill("kana:a", "recognize")
        assert restored_learner.get_session_performance(session_id) == performance
    finally:
        restored_learner.close()


def test_vocabulary_and_grammar_mastery_stay_separate_through_restart_and_backup(tmp_path):
    project = Path(__file__).resolve().parents[1]
    content_db = tmp_path / "content.sqlite"
    learner_path = tmp_path / "learner.sqlite"
    restored_path = tmp_path / "restored" / "learner.sqlite"
    backup_dir = tmp_path / "backups"
    build_content(
        project / "content" / "levels",
        content_db,
        project / "data" / "dictionaries" / "jmdict.sqlite",
    )

    database = Database(learner_path)
    learner = LearnerStore(database)
    with ContentRepository(content_db) as content:
        unit = content.get_unit("vocab:kao")
        assert unit is not None
        exercise_by_id = {exercise["id"]: exercise for exercise in unit["exercises"]}
        exercises = tuple(
            exercise_by_id[exercise_id]
            for exercise_id in (
                "vocab:kao:ex:grammar-write",
                "vocab:kao:ex:meaning",
                "vocab:kao:ex:reverse",
                "vocab:kao:ex:grammar-recognize",
            )
        )
        selection = LessonSelection("lesson", unit, exercises[0], "recognize", exercises=exercises)
        plan = SimpleNamespace(reviews=(), new_units=(selection,))

        class OneLessonEngine:
            def plan_lesson(self, **_kwargs):
                return plan

        output: list[str] = []
        answers = iter(
            ["неверно", "лицо", "かお", "かおです。", "вежливая связка после существительного"]
        )
        runner = LessonRunner(
            OneLessonEngine(),
            learner,
            input_fn=lambda _prompt: next(answers),
            output_fn=output.append,
        )
        assert runner.run_once(level="A0", include_drafts=True)
        assert any("ОТЛОЖЕННОЕ ПОВТОРЕНИЕ" in line for line in output)
        assert any("Подсказка 1:" in line for line in output)

    attempts = learner.connection.execute(
        """SELECT content_id, exercise_id, outcome, hint_level, mastery_eligible
           FROM attempts ORDER BY id"""
    ).fetchall()
    assert [tuple(row) for row in attempts] == [
        ("grammar:noun-copula-desu", "vocab:kao:ex:grammar-write", "incorrect", 1, 1),
        ("vocab:kao", "vocab:kao:ex:meaning", "correct", 0, 1),
        ("vocab:kao", "vocab:kao:ex:reverse", "correct", 0, 1),
        ("grammar:noun-copula-desu", "vocab:kao:ex:grammar-write", "correct", 1, 1),
        ("grammar:noun-copula-desu", "vocab:kao:ex:grammar-recognize", "correct", 0, 1),
    ]
    assert learner.get_grammar_pattern_states() == {
        "grammar:noun-copula-desu": {"recognize": "introduced", "write": "introduced"}
    }
    assert not learner.has_successful_skill("vocab:kao", "recognize")
    assert not learner.has_successful_skill("grammar:noun-copula-desu", "recognize")
    lesson_session_id = learner.connection.execute(
        "SELECT id FROM learning_sessions ORDER BY id DESC LIMIT 1"
    ).fetchone()["id"]
    performance = learner.get_session_performance(lesson_session_id)
    assert performance["attempts"] == 5
    assert performance["correct"] == 3
    assert performance["assisted_correct"] == 1
    assert performance["incorrect"] == 1
    assert [
        row["rating"]
        for row in learner.connection.execute("SELECT rating FROM reviews ORDER BY id")
    ] == [1, 3, 3, 2, 3]
    summary = learner.connection.execute(
        "SELECT summary FROM learning_sessions WHERE id = ?", (lesson_session_id,)
    ).fetchone()["summary"]
    assert "exercises=5" in summary
    assert (
        learner.connection.execute(
            "SELECT COUNT(*) FROM attempts WHERE session_id = ? AND duration_ms IS NOT NULL",
            (lesson_session_id,),
        ).fetchone()[0]
        == 5
    )

    spaced_session = learner.start_session()
    for content_id, skill, exercise_id, answer in (
        ("vocab:kao", "recall", "vocab:kao:ex:meaning", "лицо"),
        ("vocab:kao", "write", "vocab:kao:ex:reverse", "かお"),
        (
            "grammar:noun-copula-desu",
            "recognize",
            "vocab:kao:ex:grammar-recognize",
            "вежливая связка после существительного",
        ),
        (
            "grammar:noun-copula-desu",
            "write",
            "vocab:kao:ex:grammar-write",
            "かおです。",
        ),
    ):
        card = learner.get_card(content_id, skill)
        assert card is not None
        payload = json.loads(card["fsrs_json"])
        now = datetime.now(UTC)
        payload["card"].update(
            state=2,
            due=(now + timedelta(days=2)).isoformat(),
            last_review=now.isoformat(),
        )
        with learner.connection:
            learner.connection.execute(
                "UPDATE cards SET fsrs_json = ?, due = ? WHERE id = ?",
                (json.dumps(payload), (now + timedelta(days=2)).isoformat(), card["id"]),
            )
            learner.connection.execute(
                "UPDATE reviews SET reviewed_at = ? WHERE card_id = ?",
                ((now - timedelta(days=2)).isoformat(), card["id"]),
            )
        learner.record_attempt(
            session_id=spaced_session,
            content_id=content_id,
            exercise_id=exercise_id,
            skill=skill,
            prompt="Повторное самостоятельное задание",
            answer=answer,
            outcome="correct",
            schedule_rating=3,
        )

    assert learner.has_successful_skill("vocab:kao", "recall")
    assert learner.has_successful_skill("vocab:kao", "write")
    assert learner.get_grammar_pattern_progress() == {
        "grammar:noun-copula-desu": {"recognize", "write"}
    }
    assert learner.get_grammar_pattern_states() == {
        "grammar:noun-copula-desu": {"recognize": "mastered", "write": "mastered"}
    }
    learner.close()

    # Restart must preserve separate lexical and grammar cards and mastery.
    learner = LearnerStore(Database(learner_path))
    assert learner.get_grammar_pattern_states() == {
        "grammar:noun-copula-desu": {"recognize": "mastered", "write": "mastered"}
    }
    assert learner.has_successful_skill("vocab:kao", "recall")
    assert learner.has_successful_skill("vocab:kao", "write")
    snapshot = create_learner_backup(learner_path, backup_dir)
    assert snapshot is not None and snapshot.path.is_file()
    learner.close()

    restore_learner_backup(snapshot.path, restored_path, backup_dir)
    connection = sqlite3.connect(restored_path)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
    restored = LearnerStore(Database(restored_path))
    try:
        assert restored.get_grammar_pattern_states() == {
            "grammar:noun-copula-desu": {"recognize": "mastered", "write": "mastered"}
        }
        assert restored.has_successful_skill("vocab:kao", "recall")
        assert restored.has_successful_skill("vocab:kao", "write")
    finally:
        restored.close()
