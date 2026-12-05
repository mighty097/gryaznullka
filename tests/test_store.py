from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from japanese_sensei import Database, LearningStore
from japanese_sensei.models import (
    LearningAttempt,
    LearningEvent,
    LearningReview,
    LearningSession,
    LearningState,
    LearningUnit,
    MemoryNote,
    StudentProfile,
)


@pytest.fixture
def store(tmp_path):
    database = Database(tmp_path / "sensei-test.sqlite3")
    result = LearningStore(database)
    yield result
    database.close()


def test_database_initialization_is_idempotent(tmp_path):
    database = Database(tmp_path / "idempotent.sqlite3")
    database.initialize()
    database.initialize()
    versions = database._connection().execute("SELECT version FROM schema_migrations").fetchall()
    assert [row["version"] for row in versions] == list(range(1, 13))
    database.close()


def test_schema_v1_database_upgrades_to_v12_without_losing_legacy_state(tmp_path):
    path = tmp_path / "legacy-v1.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        """
    )
    from japanese_sensei.database import _MIGRATION_1

    connection.executescript(_MIGRATION_1)
    connection.execute(
        "INSERT INTO learning_units (id, unit_type, surface, created_at, updated_at) "
        "VALUES ('legacy:kana', 'kana', 'あ', '2026-01-01', '2026-01-01')"
    )
    connection.execute(
        "INSERT INTO learning_states (unit_id, status, updated_at) "
        "VALUES ('legacy:kana', 'learning', '2026-01-01')"
    )
    connection.execute(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (1, '2026-01-01T00:00:00+00:00')"
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()
    backups = list(tmp_path.glob("legacy-v1.sqlite3.pre-migration-*.bak"))
    assert len(backups) == 1
    backup = sqlite3.connect(backups[0])
    try:
        assert backup.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]
        assert backup.execute(
            "SELECT status FROM learning_states WHERE unit_id = 'legacy:kana'"
        ).fetchone() == ("learning",)
    finally:
        backup.close()
    versions = (
        database._connection()
        .execute("SELECT version FROM schema_migrations ORDER BY version")
        .fetchall()
    )
    tables = {
        row["name"]
        for row in database._connection().execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }

    assert [row["version"] for row in versions] == list(range(1, 13))
    assert {"learning_cards", "learning_attempts", "learning_reviews"} <= tables
    assert {"cards", "attempts", "reviews", "mistakes"} <= tables
    legacy_state = (
        database._connection()
        .execute("SELECT status FROM learning_states WHERE unit_id = 'legacy:kana'")
        .fetchone()
    )
    assert legacy_state["status"] == "learning"
    card_columns = {
        row["name"] for row in database._connection().execute("PRAGMA table_info(learning_cards)")
    }
    assert "fsrs_state_version" in card_columns
    attempt_columns = {
        row["name"] for row in database._connection().execute("PRAGMA table_info(attempts)")
    }
    assert "exercise_id" in attempt_columns
    assert "duration_ms" in attempt_columns
    assert "mastery_eligible" in attempt_columns
    card_columns = {
        row["name"] for row in database._connection().execute("PRAGMA table_info(cards)")
    }
    assert "schedule_enabled" in card_columns
    assert "grammar_pattern_progress" in tables
    assert not list(database._connection().execute("PRAGMA foreign_key_list(cards)"))
    database.close()


def test_concurrent_initialization_applies_each_migration_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from japanese_sensei.database import _MIGRATION_1

    path = tmp_path / "concurrent-v1.sqlite"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    connection.executescript(_MIGRATION_1)
    connection.execute(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (1, '2026-01-01')"
    )
    connection.commit()
    connection.close()

    def initialize() -> list[int]:
        database = Database(path)
        try:
            database.initialize()
            return [
                row["version"]
                for row in database._connection().execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ]
        finally:
            database.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: initialize(), range(2)))

    assert results == [list(range(1, 13)), list(range(1, 13))]
    check = sqlite3.connect(path)
    try:
        assert check.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 12
        assert "duration_ms" in {row[1] for row in check.execute("PRAGMA table_info(attempts)")}
        assert "mastery_eligible" in {
            row[1] for row in check.execute("PRAGMA table_info(attempts)")
        }
    finally:
        check.close()


def test_student_profile_round_trip(store):
    profile = StudentProfile(
        display_name="Matvey",
        current_level="A0",
        long_term_goal="JLPT N2",
        preferences={"explanation_language": "ru", "correction_style": "detailed"},
    )
    store.save_student_profile(profile)
    restored = store.get_student_profile()
    assert restored.display_name == "Matvey"
    assert restored.long_term_goal == "JLPT N2"
    assert restored.preferences["correction_style"] == "detailed"


def test_learning_unit_creates_initial_state(store):
    unit = LearningUnit(
        id="vocab:水",
        unit_type="vocabulary",
        surface="水",
        reading="みず",
        meaning="вода",
        level="N5",
        source_name="KANJIDIC/JMdict",
    )
    store.add_learning_unit(unit)
    assert store.get_learning_unit(unit.id).reading == "みず"
    state = store.get_learning_state(unit.id)
    assert state.status == "new"
    assert state.review_count == 0


def test_learning_event_does_not_count_as_a_scheduled_review(store):
    unit = LearningUnit(id="grammar:です", unit_type="grammar", surface="です")
    store.add_learning_unit(unit)
    event = LearningEvent(
        event_type="answered",
        unit_id=unit.id,
        outcome="incorrect",
        user_answer="だ",
        expected_answer="です",
        error_tags=["register"],
    )
    store.record_event(event)
    state = store.get_learning_state(unit.id)
    assert state.review_count == 0
    assert state.lapse_count == 0
    assert state.status == "new"


def test_session_and_memory_note_round_trip(store):
    session = LearningSession(session_type="lesson", focus="Hiragana")
    store.start_session(session)
    store.add_memory_note(
        MemoryNote(
            title="Kana practice",
            content=("Путает さ и ち; стоит чаще возвращаться к различению этих знаков."),
            category="weakness",
            importance=5,
            tags=["hiragana", "visual-confusion"],
            source_session_id=session.id,
        )
    )
    results = store.search_memory_notes("Путает さ")
    assert len(results) == 1
    assert results[0].category == "weakness"
    assert results[0].importance == 5
    store.finish_session(session.id, "Изучили первые знаки хираганы")
    assert store.get_progress_summary()["total_sessions"] == 1


def test_memory_search_finds_japanese_substrings_and_honors_validity(store):
    now = datetime.now(UTC)
    store.add_memory_note(
        MemoryNote(
            title="Японский",
            content="私は学生です。毎日勉強します。",
            valid_from=(now - timedelta(days=1)).isoformat(),
            valid_until=(now + timedelta(days=1)).isoformat(),
        )
    )
    store.add_memory_note(
        MemoryNote(
            title="Старая заметка",
            content="私は学生です。",
            valid_until=(now - timedelta(days=1)).isoformat(),
        )
    )
    store.add_memory_note(
        MemoryNote(
            title="Будущая заметка",
            content="私は学生です。",
            valid_from=(now + timedelta(days=1)).isoformat(),
        )
    )

    assert [note.title for note in store.search_memory_notes("学生")] == ["Японский"]
    assert [note.title for note in store.search_memory_notes("学生です")] == ["Японский"]


@pytest.mark.parametrize("query", ["%", "_", "\\", "100%", "a_b"])
def test_legacy_memory_search_treats_like_metacharacters_as_literal_text(store, query):
    store.add_memory_note(
        MemoryNote(title=f"literal {query} marker", content="Текст без специальных символов.")
    )
    store.add_memory_note(MemoryNote(title="unrelated note", content="Обычный текст."))

    results = store.search_memory_notes(query)

    assert [note.title for note in results] == [f"literal {query} marker"]


def test_legacy_memory_search_includes_tag_only_matches_with_fts_matches(store):
    store.add_memory_note(MemoryNote(title="needle in title", content="other", tags=[]))
    store.add_memory_note(MemoryNote(title="unrelated title", content="other", tags=["needle"]))

    results = store.search_memory_notes("needle")

    assert {note.title for note in results} == {"needle in title", "unrelated title"}


def test_memory_note_validity_round_trips(store):
    start = "2026-12-01T00:00:00+00:00"
    end = "2026-12-31T23:59:59+00:00"
    store.add_memory_note(
        MemoryNote(title="Срок", content="Проверка", valid_from=start, valid_until=end)
    )

    row = store.connection.execute(
        "SELECT valid_from, valid_until FROM memory_notes WHERE title = 'Срок'"
    ).fetchone()
    assert tuple(row) == (start, end)


def test_invalid_values_are_rejected(store):
    with pytest.raises(ValueError):
        store.add_learning_unit(LearningUnit(id="bad", unit_type="unknown", surface="test"))
    with pytest.raises(ValueError):
        store.add_memory_note(MemoryNote(title="Bad", content="Bad", category="unknown"))
    with pytest.raises(KeyError):
        store.set_learning_state(LearningState(unit_id="missing", status="mastered"))


def test_foreign_keys_reject_unknown_session(store):
    with pytest.raises(KeyError):
        store.record_event(LearningEvent(event_type="note", session_id="missing"))


def test_cards_are_unique_per_unit_and_skill(store):
    unit = LearningUnit(id="kana:あ", unit_type="kana", surface="あ")
    store.add_learning_unit(unit)

    recognition = store.get_or_create_learning_card(unit.id, "recognize")
    same_recognition = store.get_or_create_learning_card(unit.id, "recognize")
    recall = store.get_or_create_learning_card(unit.id, "recall")

    assert recognition.id == same_recognition.id
    assert recall.id != recognition.id
    assert len(store.list_learning_cards(unit.id)) == 2


def test_attempts_and_scheduled_reviews_are_separate(store):
    unit = LearningUnit(id="kana:あ", unit_type="kana", surface="あ")
    store.add_learning_unit(unit)
    card = store.get_or_create_learning_card(unit.id, "recognize")

    attempt = LearningAttempt(
        card_id=card.id,
        outcome="incorrect",
        user_answer="お",
        expected_answer="あ",
    )
    store.record_attempt(attempt)

    assert store.count_attempts(card.id) == 1
    assert store.count_reviews(card.id) == 0

    review = LearningReview(
        card_id=card.id,
        attempt_id=attempt.id,
        rating=1,
        scheduled_due_at="2026-12-03T09:00:00+00:00",
        fsrs_state={"stability": 0.4, "difficulty": 8.0},
    )
    store.record_review(review)

    assert store.count_attempts(card.id) == 1
    assert store.count_reviews(card.id) == 1
    updated = store.get_learning_card(card.id)
    assert updated.due_at == review.scheduled_due_at
    assert updated.fsrs_state["stability"] == 0.4


def test_invalid_card_skill_and_review_rating_are_rejected(store):
    unit = LearningUnit(id="kana:あ", unit_type="kana", surface="あ")
    store.add_learning_unit(unit)
    with pytest.raises(ValueError):
        store.get_or_create_learning_card(unit.id, "translate")
    card = store.get_or_create_learning_card(unit.id, "recognize")
    with pytest.raises(ValueError):
        store.record_review(LearningReview(card_id=card.id, rating=5))


def test_review_requires_an_attempt(store):
    unit = LearningUnit(id="kana:い", unit_type="kana", surface="い")
    store.add_learning_unit(unit)
    card = store.get_or_create_learning_card(unit.id, "recognize")

    with pytest.raises(ValueError, match="must reference"):
        store.record_review(LearningReview(card_id=card.id, rating=3))


def test_review_attempt_must_belong_to_same_card(store):
    unit_a = LearningUnit(id="kana:う", unit_type="kana", surface="う")
    unit_b = LearningUnit(id="kana:え", unit_type="kana", surface="え")
    store.add_learning_unit(unit_a)
    store.add_learning_unit(unit_b)
    card_a = store.get_or_create_learning_card(unit_a.id, "recognize")
    card_b = store.get_or_create_learning_card(unit_b.id, "recognize")
    attempt = LearningAttempt(card_id=card_a.id, outcome="correct")
    store.record_attempt(attempt)

    with pytest.raises(KeyError, match="this learning card"):
        store.record_review(LearningReview(card_id=card_b.id, attempt_id=attempt.id, rating=3))


def test_fsrs_state_must_be_json_object_with_finite_values(store):
    unit = LearningUnit(id="kana:お", unit_type="kana", surface="お")
    store.add_learning_unit(unit)
    card = store.get_or_create_learning_card(unit.id, "recognize")
    attempt = LearningAttempt(card_id=card.id, outcome="correct")
    store.record_attempt(attempt)

    with pytest.raises(ValueError, match="JSON object"):
        store.record_review(
            LearningReview(card_id=card.id, attempt_id=attempt.id, rating=3, fsrs_state=[1, 2])
        )
    with pytest.raises(ValueError, match="finite"):
        store.record_review(
            LearningReview(
                card_id=card.id,
                attempt_id=attempt.id,
                rating=3,
                fsrs_state={"stability": float("nan")},
            )
        )


def test_review_attempt_constraint_is_enforced_by_database(store):
    unit = LearningUnit(id="kana:か", unit_type="kana", surface="か")
    store.add_learning_unit(unit)
    card = store.get_or_create_learning_card(unit.id, "recognize")
    with pytest.raises(sqlite3.IntegrityError, match="requires an attempt"):
        with store.connection:
            store.connection.execute(
                """INSERT INTO learning_reviews (
                    id, card_id, attempt_id, rating, reviewed_at
                ) VALUES ('bad-review', ?, NULL, 3, '2026-01-01')""",
                (card.id,),
            )


def test_failed_v3_migration_rolls_back_all_ddl(tmp_path, monkeypatch):
    from japanese_sensei import database as database_module

    path = tmp_path / "rollback-v2.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);"
    )
    connection.executescript(database_module._MIGRATION_1)
    connection.executescript(database_module._MIGRATION_2)
    connection.execute(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (1, '2026-01-01')"
    )
    connection.execute(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (2, '2026-01-01')"
    )
    connection.commit()
    connection.close()

    monkeypatch.setattr(
        database_module,
        "_MIGRATION_3",
        "CREATE TABLE migration_probe (id INTEGER);\nTHIS IS NOT VALID SQL;",
    )
    database = Database(path)
    with pytest.raises(sqlite3.Error):
        database.initialize()

    connection = database._connection()
    versions = [
        row["version"]
        for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")
    ]
    tables = {
        row["name"]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert versions == [1, 2]
    assert "migration_probe" not in tables
    assert "fsrs_state_version" not in {
        row["name"] for row in connection.execute("PRAGMA table_info(learning_cards)")
    }
    database.close()


def test_concurrent_card_creation_returns_one_card(store):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Lock

    unit = LearningUnit(id="kana:き", unit_type="kana", surface="き")
    store.add_learning_unit(unit)
    path = store.database.path
    barrier = Barrier(2)
    initialization_lock = Lock()

    def create_card():
        with initialization_lock:
            database = Database(path)
            local_store = LearningStore(database)
        try:
            barrier.wait(timeout=5)
            return local_store.get_or_create_learning_card(unit.id, "recognize").id
        finally:
            database.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        card_ids = list(executor.map(lambda _: create_card(), range(2)))

    assert card_ids[0] == card_ids[1]
    assert len(store.list_learning_cards(unit.id)) == 1


def test_concurrent_review_writes_preserve_both_reviews(store):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Lock

    unit = LearningUnit(id="kana:く", unit_type="kana", surface="く")
    store.add_learning_unit(unit)
    card = store.get_or_create_learning_card(unit.id, "recognize")
    attempts = [
        LearningAttempt(card_id=card.id, outcome="correct"),
        LearningAttempt(card_id=card.id, outcome="incorrect"),
    ]
    for attempt in attempts:
        store.record_attempt(attempt)

    path = store.database.path
    barrier = Barrier(2)
    initialization_lock = Lock()

    def write_review(attempt):
        with initialization_lock:
            database = Database(path)
            local_store = LearningStore(database)
        try:
            barrier.wait(timeout=5)
            local_store.record_review(
                LearningReview(
                    card_id=card.id,
                    attempt_id=attempt.id,
                    rating=3,
                    scheduled_due_at="2026-12-03T09:00:00+00:00",
                )
            )
        finally:
            database.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(write_review, attempts))

    assert store.count_reviews(card.id) == 2


def test_wal_reader_observes_committed_snapshot_during_writer_transaction(tmp_path):
    path = tmp_path / "reader-writer.sqlite"
    writer_database = Database(path)
    writer = LearningStore(writer_database)
    session = LearningSession(focus="before")
    writer.start_session(session)
    session_id = session.id
    reader_database = Database(path)
    reader = LearningStore(reader_database)
    try:
        writer.connection.execute("BEGIN IMMEDIATE")
        writer.connection.execute(
            "UPDATE learning_sessions SET focus = 'after' WHERE id = ?", (session_id,)
        )

        # WAL readers do not block behind an uncommitted writer and cannot see
        # the writer's uncommitted value.
        assert (
            reader.connection.execute(
                "SELECT focus FROM learning_sessions WHERE id = ?", (session_id,)
            ).fetchone()["focus"]
            == "before"
        )

        reader.connection.execute("PRAGMA busy_timeout = 50")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            reader.connection.execute("BEGIN IMMEDIATE")

        writer.connection.commit()
        assert (
            reader.connection.execute(
                "SELECT focus FROM learning_sessions WHERE id = ?", (session_id,)
            ).fetchone()["focus"]
            == "after"
        )
    finally:
        reader_database.close()
        writer_database.close()


def test_v3_migration_preserves_historical_reviews_without_attempts(tmp_path):
    from japanese_sensei.database import _MIGRATION_1, _MIGRATION_2

    path = tmp_path / "legacy-review-v2.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);"
    )
    connection.executescript(_MIGRATION_1)
    connection.executescript(_MIGRATION_2)
    connection.execute(
        """INSERT INTO learning_units (
            id, unit_type, surface, created_at, updated_at
        ) VALUES ('legacy:あ', 'kana', 'あ', '2026-01-01', '2026-01-01')"""
    )
    connection.execute(
        """INSERT INTO learning_cards (
            id, unit_id, skill, created_at, updated_at
        ) VALUES ('legacy-card', 'legacy:あ', 'recognize', '2026-01-01', '2026-01-01')"""
    )
    connection.execute(
        """INSERT INTO learning_reviews (
            id, card_id, attempt_id, rating, reviewed_at
        ) VALUES ('legacy-review', 'legacy-card', NULL, 3, '2026-01-02')"""
    )
    connection.executemany(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (?, '2026-01-01')",
        [(1,), (2,)],
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()
    legacy_review = (
        database._connection()
        .execute("SELECT attempt_id, rating FROM learning_reviews WHERE id = 'legacy-review'")
        .fetchone()
    )
    assert legacy_review["attempt_id"] is None
    assert legacy_review["rating"] == 3
    database.close()
