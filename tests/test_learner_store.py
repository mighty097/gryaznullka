from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from japanese_sensei import Database, LearnerStore


@pytest.fixture
def learner(tmp_path):
    database = Database(tmp_path / "learner.sqlite")
    store = LearnerStore(database)
    yield store
    database.close()


def test_learner_cards_use_content_ids_without_content_foreign_keys(learner):
    session_id = learner.start_session()
    result = learner.record_attempt(
        session_id=session_id,
        content_id="vocab:neko",
        skill="recognize",
        prompt="ねこ",
        answer="кот",
        outcome="correct",
        schedule_rating=3,
    )

    card = learner.get_card("vocab:neko", "recognize")
    assert card is not None
    assert card["id"] == result["card_id"]
    fsrs_state = json.loads(card["fsrs_json"])
    assert fsrs_state["format_version"] == 1
    assert fsrs_state["library"] == "fsrs"
    assert fsrs_state["library_version"]
    assert learner.has_successful_attempt("vocab:neko")
    assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 1
    assert learner.connection.execute("SELECT COUNT(*) FROM learning_units").fetchone()[0] == 0


def test_fsrs_schedules_next_due_date_and_due_query(learner):
    session_id = learner.start_session()
    result = learner.record_attempt(
        session_id=session_id,
        content_id="kana:a",
        skill="write",
        prompt="Знак для звука а",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
    )

    card = learner.get_card("kana:a", "write")
    assert card is not None
    due = datetime.fromisoformat(card["due"])
    assert due > datetime.now(UTC)
    assert learner.list_due_cards(now=due + timedelta(seconds=1))[0]["id"] == result["card_id"]


def test_due_card_query_uses_bounded_composite_index(learner):
    plan = learner.connection.execute(
        """EXPLAIN QUERY PLAN
           SELECT * FROM cards
           WHERE schedule_enabled = 1 AND due <= ?
           ORDER BY due, id LIMIT ?""",
        (datetime.now(UTC).isoformat(), 5),
    ).fetchall()
    details = " ".join(row["detail"] for row in plan)
    assert "idx_cards_due_enabled" in details
    assert "SEARCH cards" in details


def test_today_dashboard_is_read_only_and_reports_due_next_review_and_progress(learner):
    now = datetime.now().astimezone()
    session_id = learner.start_session("lesson", focus="topic:daily-test")
    first = learner.record_attempt(
        session_id=session_id,
        content_id="kana:dashboard-a",
        exercise_id="kana:dashboard-a:write",
        skill="write",
        prompt="Запиши знак.",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
    )
    second = learner.record_attempt(
        session_id=session_id,
        content_id="kana:dashboard-i",
        exercise_id="kana:dashboard-i:write",
        skill="write",
        prompt="Запиши знак.",
        answer="い",
        outcome="correct",
        schedule_rating=3,
    )
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET due = ? WHERE id = ?",
            ((now - timedelta(minutes=1)).astimezone(UTC).isoformat(), first["card_id"]),
        )
        learner.connection.execute(
            "UPDATE cards SET due = ? WHERE id = ?",
            ((now + timedelta(hours=2)).astimezone(UTC).isoformat(), second["card_id"]),
        )
    learner.finish_session(session_id)
    before = (
        learner.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0],
        learner.connection.execute("SELECT COUNT(*) FROM learning_sessions").fetchone()[0],
    )

    dashboard = learner.get_today_dashboard(now)

    after = (
        learner.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0],
        learner.connection.execute("SELECT COUNT(*) FROM learning_sessions").fetchone()[0],
    )
    assert before == after == (2, 1)
    assert dashboard["due_cards"] == 1
    assert dashboard["next_review_at"] == (now + timedelta(hours=2)).astimezone(UTC).isoformat()
    assert dashboard["attempts_today"] == 2
    assert dashboard["exercises_today"] == 2
    assert dashboard["sessions_today"] == 1
    assert dashboard["completed_sessions_today"] == 1


def test_recent_topic_history_includes_daily_lesson_sessions(learner):
    session_id = learner.start_session("lesson", focus="topic:topic:voice-listening")
    learner.finish_session(session_id)
    assert learner.list_recent_topic_ids(limit=3) == ["topic:voice-listening"]


def test_incorrect_answer_does_not_unlock_prerequisite(learner):
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:i",
        skill="write",
        prompt="Знак для звука и",
        answer="あ",
        outcome="incorrect",
        schedule_rating=1,
        mistake_tag="script",
    )

    assert not learner.has_successful_attempt("kana:i")
    assert learner.connection.execute("SELECT tag FROM mistakes").fetchone()["tag"] == "script"


def test_skill_mastery_requires_stable_fsrs_review_and_unassisted_latest_answer(learner):
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:a",
        skill="write",
        prompt="Знак для звука а",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
    )
    assert not learner.has_successful_skill("kana:a", "write")

    card = learner.get_card("kana:a", "write")
    payload = json.loads(card["fsrs_json"])
    reviewed_at = datetime.now(UTC)
    payload["card"].update(
        state=2,
        due=(reviewed_at + timedelta(days=2)).isoformat(),
        last_review=reviewed_at.isoformat(),
    )
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET fsrs_json = ? WHERE id = ?",
            (json.dumps(payload), card["id"]),
        )
        attempt_id = learner.connection.execute(
            "SELECT id FROM attempts WHERE content_id = 'kana:a' ORDER BY id LIMIT 1"
        ).fetchone()["id"]
        learner.connection.execute(
            "UPDATE reviews SET reviewed_at = ? WHERE card_id = ?",
            ((reviewed_at - timedelta(days=2)).isoformat(), card["id"]),
        )
        learner.connection.execute(
            """INSERT INTO reviews(card_id, attempt_id, rating, reviewed_at)
               VALUES (?, ?, 3, ?)""",
            (card["id"], attempt_id, reviewed_at.isoformat()),
        )
    assert learner.has_successful_skill("kana:a", "write")

    learner.record_attempt(
        session_id=session_id,
        content_id="kana:a",
        skill="write",
        prompt="Знак для звука а",
        answer="wrong",
        outcome="incorrect",
    )
    assert not learner.has_successful_skill("kana:a", "write")


def test_grammar_pattern_mastery_requires_catalogue_link_and_independent_skill_gate(
    learner, monkeypatch
):
    import japanese_sensei.learner_store as learner_store_module
    from japanese_sensei.grammar_catalog import GrammarPattern

    pattern = GrammarPattern(
        id="grammar:test-pattern",
        level="N5",
        level_rank=10,
        classification="supported",
        matcher="polite_verb",
        title_ru="Тестовая конструкция",
        unit_id="gram:test-unit",
        required_skills=("write",),
        notes_ru="Synthetic test catalogue entry.",
    )
    monkeypatch.setattr(learner_store_module, "load_grammar_catalog", lambda: (pattern,))
    session_id = learner.start_session()
    with pytest.raises(ValueError, match="supported catalogue pattern"):
        learner.record_grammar_pattern_progress(
            pattern_id="grammar:unknown",
            unit_id="gram:test-unit",
            skill="write",
            status="introduced",
        )
    with pytest.raises(ValueError, match="not linked"):
        learner.record_grammar_pattern_progress(
            pattern_id="grammar:test-pattern",
            unit_id="gram:other-unit",
            skill="write",
            status="introduced",
        )
    learner.record_grammar_pattern_progress(
        pattern_id="grammar:test-pattern",
        unit_id="gram:test-unit",
        skill="write",
        status="introduced",
        evidence={"source": "test"},
    )
    assert learner.get_grammar_pattern_progress() == {}
    introduced = learner.connection.execute(
        """SELECT status, skill FROM grammar_pattern_progress
           WHERE pattern_id = 'grammar:test-pattern'"""
    ).fetchall()
    assert [(row["status"], row["skill"]) for row in introduced] == [("introduced", "write")]
    assert learner.get_grammar_pattern_states() == {"grammar:test-pattern": {"write": "introduced"}}
    with pytest.raises(ValueError, match="grammar-skill evidence"):
        learner.record_grammar_pattern_progress(
            pattern_id="grammar:test-pattern",
            unit_id="gram:test-unit",
            skill="write",
            status="mastered",
        )

    learner.record_attempt(
        session_id=session_id,
        content_id="gram:test-unit",
        skill="write",
        prompt="Составь форму",
        answer="たべます",
        outcome="correct",
        schedule_rating=3,
    )
    # A curriculum unit's lexical card must not confer grammar mastery.
    card = learner.get_card("gram:test-unit", "write")
    assert card is not None
    payload = json.loads(card["fsrs_json"])
    reviewed_at = datetime.now(UTC)
    payload["card"].update(
        state=2,
        due=(reviewed_at + timedelta(days=2)).isoformat(),
        last_review=reviewed_at.isoformat(),
    )
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET fsrs_json = ? WHERE id = ?",
            (json.dumps(payload), card["id"]),
        )
        attempt_id = learner.connection.execute(
            "SELECT id FROM attempts WHERE content_id = 'gram:test-unit'"
        ).fetchone()["id"]
        learner.connection.execute(
            "UPDATE reviews SET reviewed_at = ? WHERE card_id = ?",
            ((reviewed_at - timedelta(days=2)).isoformat(), card["id"]),
        )
        learner.connection.execute(
            "INSERT INTO reviews(card_id, attempt_id, rating, reviewed_at) VALUES (?, ?, 3, ?)",
            (card["id"], attempt_id, reviewed_at.isoformat()),
        )
    assert learner.has_successful_skill("gram:test-unit", "write")
    with pytest.raises(ValueError, match="grammar-skill evidence"):
        learner.record_grammar_pattern_progress(
            pattern_id="grammar:test-pattern",
            unit_id="gram:test-unit",
            skill="write",
            status="mastered",
        )

    learner.record_attempt(
        session_id=session_id,
        content_id="grammar:test-pattern",
        skill="write",
        prompt="Составь форму конструкции",
        answer="たべます",
        outcome="correct",
        schedule_rating=3,
    )
    grammar_card = learner.get_card("grammar:test-pattern", "write")
    assert grammar_card is not None
    grammar_payload = json.loads(grammar_card["fsrs_json"])
    grammar_payload["card"].update(
        state=2,
        due=(reviewed_at + timedelta(days=2)).isoformat(),
        last_review=reviewed_at.isoformat(),
    )
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET fsrs_json = ? WHERE id = ?",
            (json.dumps(grammar_payload), grammar_card["id"]),
        )
        learner.connection.execute(
            "UPDATE reviews SET reviewed_at = ? WHERE card_id = ?",
            ((reviewed_at - timedelta(days=2)).isoformat(), grammar_card["id"]),
        )
    learner.record_attempt(
        session_id=session_id,
        content_id="grammar:test-pattern",
        skill="write",
        prompt="Составь форму конструкции повторно",
        answer="たべます",
        outcome="correct",
        schedule_rating=3,
    )
    assert learner.has_successful_skill("grammar:test-pattern", "write")
    assert learner.get_grammar_pattern_states() == {"grammar:test-pattern": {"write": "mastered"}}
    assert learner.get_grammar_pattern_progress() == {"grammar:test-pattern": {"write"}}
    database_path = learner.database.path
    learner.close()
    reopened = LearnerStore(Database(database_path))
    try:
        assert reopened.get_grammar_pattern_progress() == {"grammar:test-pattern": {"write"}}
    finally:
        reopened.close()


def test_grammar_mastery_projection_rolls_back_with_attempt_and_fsrs_review(learner, monkeypatch):
    import sqlite3

    import japanese_sensei.learner_store as learner_store_module
    from japanese_sensei.grammar_catalog import GrammarPattern

    pattern = GrammarPattern(
        id="grammar:atomic-pattern",
        level="N5",
        level_rank=10,
        classification="supported",
        matcher="polite_verb",
        title_ru="Тестовая конструкция",
        unit_id="vocab:atomic-unit",
        required_skills=("write",),
        notes_ru="Synthetic transaction regression.",
    )
    monkeypatch.setattr(learner_store_module, "load_grammar_catalog", lambda: (pattern,))
    learner.record_grammar_pattern_progress(
        pattern_id=pattern.id,
        unit_id=pattern.unit_id,
        skill="write",
        status="introduced",
    )
    session_id = learner.start_session()
    initial = learner.record_attempt(
        session_id=session_id,
        content_id=pattern.id,
        skill="write",
        prompt="Первое повторение",
        answer="たべます",
        outcome="correct",
        schedule_rating=3,
    )
    card = learner.get_card(pattern.id, "write")
    assert card is not None
    reviewed_at = datetime.now(UTC)
    payload = json.loads(card["fsrs_json"])
    payload["card"].update(
        state=2,
        due=(reviewed_at + timedelta(days=2)).isoformat(),
        last_review=reviewed_at.isoformat(),
    )
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET fsrs_json = ? WHERE id = ?",
            (json.dumps(payload), card["id"]),
        )
        learner.connection.execute(
            "UPDATE reviews SET reviewed_at = ? WHERE card_id = ?",
            ((reviewed_at - timedelta(days=2)).isoformat(), card["id"]),
        )

    learner.connection.execute(
        """CREATE TRIGGER reject_grammar_mastery
           BEFORE INSERT ON grammar_pattern_progress
           WHEN NEW.status = 'mastered'
           BEGIN SELECT RAISE(ABORT, 'simulated progress persistence failure'); END"""
    )
    before_attempts = learner.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
    before_reviews = learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]
    before_card = learner.get_card(pattern.id, "write")

    with pytest.raises(sqlite3.IntegrityError, match="simulated progress persistence failure"):
        learner.record_attempt(
            session_id=session_id,
            content_id=pattern.id,
            skill="write",
            prompt="Повторное повторение",
            answer="たべます",
            outcome="correct",
            schedule_rating=3,
        )

    assert (
        learner.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == before_attempts
    )
    assert (
        learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == before_reviews
    )
    assert learner.get_card(pattern.id, "write")["fsrs_json"] == before_card["fsrs_json"]
    assert learner.get_grammar_pattern_states() == {pattern.id: {"write": "introduced"}}
    assert learner.has_successful_skill(pattern.id, "write") is False
    assert (
        learner.connection.execute(
            "SELECT id FROM attempts WHERE id = ?", (initial["attempt_id"],)
        ).fetchone()
        is not None
    )


def test_record_review_updates_grammar_mastery_with_its_fsrs_transaction(learner, monkeypatch):
    import japanese_sensei.learner_store as learner_store_module
    from japanese_sensei.grammar_catalog import GrammarPattern

    pattern = GrammarPattern(
        id="grammar:review-api-pattern",
        level="N5",
        level_rank=10,
        classification="supported",
        matcher="polite_verb",
        title_ru="Тестовая конструкция",
        unit_id="vocab:review-api-unit",
        required_skills=("write",),
        notes_ru="Synthetic review API regression.",
    )
    monkeypatch.setattr(learner_store_module, "load_grammar_catalog", lambda: (pattern,))
    learner.record_grammar_pattern_progress(
        pattern_id=pattern.id,
        unit_id=pattern.unit_id,
        skill="write",
        status="introduced",
    )
    session_id = learner.start_session()
    attempt = learner.record_attempt(
        session_id=session_id,
        content_id=pattern.id,
        skill="write",
        prompt="Составь форму",
        answer="たべます",
        outcome="correct",
    )
    card = learner.get_card(pattern.id, "write")
    assert card is not None
    now = datetime.now(UTC)
    payload = json.loads(card["fsrs_json"])
    payload["card"].update(
        state=2,
        stability=5.0,
        difficulty=5.0,
        due=(now + timedelta(days=2)).isoformat(),
        last_review=(now - timedelta(days=2)).isoformat(),
    )
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET fsrs_json = ? WHERE id = ?",
            (json.dumps(payload), card["id"]),
        )
        learner.connection.execute(
            """INSERT INTO reviews(card_id, attempt_id, rating, reviewed_at)
               VALUES (?, ?, 3, ?)""",
            (card["id"], attempt["attempt_id"], (now - timedelta(days=2)).isoformat()),
        )

    learner.record_review(
        card_id=card["id"],
        attempt_id=attempt["attempt_id"],
        rating=3,
        reviewed_at=now,
    )

    assert learner.has_successful_skill(pattern.id, "write")
    assert learner.get_grammar_pattern_states() == {pattern.id: {"write": "mastered"}}


def test_linked_grammar_patterns_are_introduced_per_required_skill(learner, monkeypatch):
    import japanese_sensei.learner_store as learner_store_module
    from japanese_sensei.grammar_catalog import GrammarPattern

    pattern = GrammarPattern(
        id="grammar:linked-pattern",
        level="N5",
        level_rank=10,
        classification="supported",
        matcher="noun_copula",
        title_ru="Именная конструкция",
        unit_id="vocab:test-unit",
        required_skills=("recall", "write"),
        notes_ru="Synthetic linked pattern.",
    )
    monkeypatch.setattr(learner_store_module, "load_grammar_catalog", lambda: (pattern,))
    assert learner.introduce_grammar_patterns_for_unit("vocab:test-unit") == [
        "grammar:linked-pattern"
    ]
    rows = learner.connection.execute(
        """SELECT pattern_id, unit_id, skill, status FROM grammar_pattern_progress
           ORDER BY skill"""
    ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("grammar:linked-pattern", "vocab:test-unit", "recall", "introduced"),
        ("grammar:linked-pattern", "vocab:test-unit", "write", "introduced"),
    ]
    assert learner.get_grammar_pattern_progress() == {}
    database_path = learner.database.path
    learner.close()
    reopened = LearnerStore(Database(database_path))
    try:
        restored = reopened.connection.execute(
            """SELECT pattern_id, unit_id, skill, status FROM grammar_pattern_progress
               ORDER BY skill"""
        ).fetchall()
        assert [tuple(row) for row in restored] == [
            ("grammar:linked-pattern", "vocab:test-unit", "recall", "introduced"),
            ("grammar:linked-pattern", "vocab:test-unit", "write", "introduced"),
        ]
        assert reopened.get_grammar_pattern_states() == {
            "grammar:linked-pattern": {"recall": "introduced", "write": "introduced"}
        }
    finally:
        reopened.close()


def test_linked_grammar_introduction_rolls_back_all_skills_on_partial_failure(learner, monkeypatch):
    import sqlite3

    import japanese_sensei.learner_store as learner_store_module
    from japanese_sensei.grammar_catalog import GrammarPattern

    pattern = GrammarPattern(
        id="grammar:atomic-introduction",
        level="N5",
        level_rank=10,
        classification="supported",
        matcher="noun_copula",
        title_ru="Именная конструкция",
        unit_id="vocab:atomic-introduction-unit",
        required_skills=("recall", "write"),
        notes_ru="Synthetic multi-skill introduction transaction.",
    )
    monkeypatch.setattr(learner_store_module, "load_grammar_catalog", lambda: (pattern,))
    learner.connection.execute(
        """CREATE TRIGGER reject_write_introduction
           BEFORE INSERT ON grammar_pattern_progress
           WHEN NEW.skill = 'write'
           BEGIN SELECT RAISE(ABORT, 'simulated second-skill failure'); END"""
    )

    with pytest.raises(sqlite3.IntegrityError, match="simulated second-skill failure"):
        learner.introduce_grammar_patterns_for_unit(pattern.unit_id)

    assert (
        learner.connection.execute(
            "SELECT COUNT(*) FROM grammar_pattern_progress WHERE pattern_id = ?",
            (pattern.id,),
        ).fetchone()[0]
        == 0
    )


def test_mistake_tags_are_restricted_to_the_closed_vocabulary(learner):
    session_id = learner.start_session()
    with pytest.raises(ValueError, match="Unsupported mistake tag"):
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:u",
            skill="write",
            prompt="u",
            answer="う",
            outcome="incorrect",
            mistake_tag="wrong-kana",
        )


def test_review_attempt_must_belong_to_same_card(learner):
    session_id = learner.start_session()
    first = learner.record_attempt(
        session_id=session_id,
        content_id="kana:a",
        skill="write",
        prompt="a",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
    )
    second = learner.record_attempt(
        session_id=session_id,
        content_id="kana:i",
        skill="write",
        prompt="i",
        answer="い",
        outcome="correct",
        schedule_rating=3,
    )

    with pytest.raises(KeyError, match="does not belong"):
        learner.record_review(
            card_id=first["card_id"],
            attempt_id=second["attempt_id"],
            rating=3,
        )


def test_backup_contains_consistent_learner_data(tmp_path, learner):
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="vocab:ie",
        skill="recognize",
        prompt="いえ",
        answer="дом",
        outcome="correct",
        schedule_rating=3,
    )
    backup = learner.backup_to(tmp_path / "backup" / "learner.sqlite")

    import sqlite3

    connection = sqlite3.connect(backup)
    try:
        assert connection.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 1
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        connection.close()


def test_recent_skill_performance_uses_only_the_latest_attempts(learner):
    session_id = learner.start_session()
    for skill, outcomes in {
        "write": ["incorrect", "incorrect", "correct"],
        "recognize": ["correct", "correct"],
    }.items():
        for outcome in outcomes:
            learner.record_attempt(
                session_id=session_id,
                content_id=f"history:{skill}",
                skill=skill,
                prompt="Проверка",
                answer="ответ",
                outcome=outcome,
            )

    assert learner.get_recent_skill_performance() == {
        "write": (1, 3),
        "recognize": (2, 2),
    }
    assert learner.get_recent_skill_performance(limit=2) == {"recognize": (2, 2)}


def test_assisted_correct_answers_are_separate_from_unassisted_accuracy(learner):
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:き",
        exercise_id="kana:き:write",
        skill="write",
        prompt="Запиши знак",
        answer="き",
        outcome="correct",
        schedule_rating=4,
        duration_ms=1_200,
    )
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:き",
        exercise_id="kana:き:copy",
        skill="write",
        prompt="Перепиши знак",
        answer="き",
        outcome="correct",
        hint_level=1,
        duration_ms=900,
    )

    assert learner.get_recent_skill_performance() == {"write": (1, 2)}
    performance = learner.get_session_performance(session_id)
    assert performance["correct"] == 1
    assert performance["assisted_correct"] == 1
    assert performance["incorrect"] == 0
    assert not learner.has_successful_skill("kana:き", "write")
    durations = learner.connection.execute(
        "SELECT duration_ms FROM attempts ORDER BY id"
    ).fetchall()
    assert [row["duration_ms"] for row in durations] == [1_200, 900]


def test_practice_only_exercises_are_tracked_but_do_not_establish_skill_mastery(learner):
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:あ",
        exercise_id="kana:あ:identify-choice",
        skill="recognize",
        prompt="Выбери звучание.",
        answer="а",
        outcome="correct",
        schedule_rating=None,
        mastery_eligible=False,
    )
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:あ",
        exercise_id="kana:あ:identify-choice",
        skill="recognize",
        prompt="Выбери звучание.",
        answer="и",
        outcome="incorrect",
        mastery_eligible=False,
    )

    assert learner.has_successful_exercise("kana:あ", "kana:あ:identify-choice", "recognize")
    assert not learner.has_successful_skill("kana:あ", "recognize")
    assert learner.get_recent_skill_performance() == {}
    performance = learner.get_session_performance(session_id)
    assert performance["attempts"] == 2
    assert performance["correct"] == 0
    assert performance["practice_correct"] == 1
    assert performance["practice_incorrect"] == 1
    assert performance["incorrect"] == 0


def test_scheduled_attempt_upgrades_a_card_created_by_practice_only_attempt(learner):
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="vocab:fixture",
        exercise_id="vocab:fixture:choice",
        skill="recognize",
        prompt="Выбери значение",
        answer="кот",
        outcome="correct",
        mastery_eligible=False,
        schedule_rating=None,
    )
    card = learner.get_card("vocab:fixture", "recognize")
    assert card is not None and card["schedule_enabled"] == 0
    assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0

    learner.record_attempt(
        session_id=session_id,
        content_id="vocab:fixture",
        exercise_id="vocab:fixture:recall",
        skill="recognize",
        prompt="Назови значение самостоятельно",
        answer="кот",
        outcome="correct",
        mastery_eligible=True,
        schedule_rating=3,
    )
    upgraded = learner.get_card("vocab:fixture", "recognize")
    assert upgraded is not None and upgraded["schedule_enabled"] == 1
    assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 1


def test_profile_upsert_preserves_omitted_fields_and_preferences(learner):
    assert learner.get_profile() is None
    first = learner.update_profile(
        display_name="Тестовый ученик",
        current_level="A0",
        preferences={"reply_length": "short", "romanji": False},
    )
    second = learner.update_profile(long_term_goal="JLPT N2")
    assert first["native_language"] == "ru"
    assert first["target_language"] == "ja"
    assert second["display_name"] == "Тестовый ученик"
    assert second["long_term_goal"] == "JLPT N2"
    assert second["preferences"] == {"reply_length": "short", "romanji": False}


def test_memory_notes_support_full_text_search_and_expiry(learner):
    learner.add_memory_note(
        category="teaching_strategy",
        title="Короткие уроки хираганы",
        content="Не вводить больше одного нового знака за объяснение.",
        importance=5,
        tags=["hiragana", "A0"],
    )
    learner.add_memory_note(
        category="observation",
        title="Старая заметка",
        content="Эта заметка уже истекла.",
        importance=5,
        valid_until=datetime.now(UTC) - timedelta(days=1),
    )
    matches = learner.search_memory_notes("хираганы")
    active = learner.list_memory_notes()
    assert len(matches) == 1
    assert matches[0]["category"] == "teaching_strategy"
    assert matches[0]["tags"] == ["hiragana", "A0"]
    assert all(note["title"] != "Старая заметка" for note in active)


@pytest.mark.parametrize("query", ["%", "_", "\\", "100%", "a_b"])
def test_memory_search_treats_like_metacharacters_as_literal_text(learner, query):
    learner.add_memory_note(
        category="observation",
        title=f"literal {query} marker",
        content="Текст без специальных символов.",
    )
    learner.add_memory_note(
        category="observation",
        title="unrelated note",
        content="Обычный текст для проверки.",
    )

    results = learner.search_memory_notes(query)

    assert [note["title"] for note in results] == [f"literal {query} marker"]


def test_memory_search_merges_tag_only_matches_with_fts_matches(learner):
    learner.add_memory_note(
        category="observation", title="needle in title", content="other", tags=[]
    )
    learner.add_memory_note(
        category="observation", title="unrelated title", content="other", tags=["needle"]
    )

    results = learner.search_memory_notes("needle")

    assert {note["title"] for note in results} == {"needle in title", "unrelated title"}
