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
