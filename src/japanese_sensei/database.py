"""SQLite database setup and versioned schema migrations."""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

SCHEMA_VERSION = 12


def _execute_sql_script(connection: sqlite3.Connection, script: str) -> None:
    """Execute a migration statement-by-statement inside the caller's transaction."""
    statement = ""
    for character in script:
        statement += character
        if character == ";" and sqlite3.complete_statement(statement):
            if statement.strip():
                connection.execute(statement)
            statement = ""
    if statement.strip():
        raise sqlite3.ProgrammingError("Migration ended with an incomplete SQL statement")


def _remove_sqlite_sidecars(path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


_MIGRATION_1 = """
CREATE TABLE student_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    display_name TEXT NOT NULL,
    native_language TEXT NOT NULL,
    target_language TEXT NOT NULL,
    current_level TEXT NOT NULL,
    long_term_goal TEXT NOT NULL DEFAULT '',
    preferences_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE learning_units (
    id TEXT PRIMARY KEY,
    unit_type TEXT NOT NULL CHECK (
        unit_type IN ('kana', 'vocabulary', 'kanji', 'grammar', 'expression')
    ),
    surface TEXT NOT NULL,
    meaning TEXT NOT NULL DEFAULT '',
    reading TEXT NOT NULL DEFAULT '',
    level TEXT NOT NULL DEFAULT 'A0',
    explanation TEXT NOT NULL DEFAULT '',
    source_name TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    source_license TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_learning_units_type_level ON learning_units(unit_type, level);

CREATE TABLE learning_states (
    unit_id TEXT PRIMARY KEY REFERENCES learning_units(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'new' CHECK (
        status IN ('new', 'learning', 'review', 'mastered', 'suspended')
    ),
    due_at TEXT,
    last_reviewed_at TEXT,
    review_count INTEGER NOT NULL DEFAULT 0 CHECK (review_count >= 0),
    lapse_count INTEGER NOT NULL DEFAULT 0 CHECK (lapse_count >= 0),
    scheduler_name TEXT NOT NULL DEFAULT 'unassigned',
    scheduler_state_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_learning_states_due ON learning_states(status, due_at);

CREATE TABLE curriculum_modules (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    level TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence >= 0),
    description TEXT NOT NULL DEFAULT '',
    source_name TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    source_license TEXT NOT NULL DEFAULT '',
    objectives_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(level, sequence)
);

CREATE TABLE curriculum_module_units (
    module_id TEXT NOT NULL REFERENCES curriculum_modules(id) ON DELETE CASCADE,
    unit_id TEXT NOT NULL REFERENCES learning_units(id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    relation TEXT NOT NULL DEFAULT 'introduces' CHECK (
        relation IN ('introduces', 'prerequisite', 'reviews')
    ),
    PRIMARY KEY (module_id, unit_id),
    UNIQUE(module_id, position)
);

CREATE TABLE learning_sessions (
    id TEXT PRIMARY KEY,
    session_type TEXT NOT NULL CHECK (
        session_type IN ('lesson', 'review', 'conversation', 'assessment', 'free_practice')
    ),
    focus TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    model_provider TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_learning_sessions_started_at ON learning_sessions(started_at);

CREATE TABLE learning_events (
    id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES learning_sessions(id) ON DELETE SET NULL,
    unit_id TEXT REFERENCES learning_units(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL CHECK (
        event_type IN ('introduced', 'reviewed', 'answered', 'corrected', 'assessed', 'note')
    ),
    outcome TEXT NOT NULL DEFAULT 'unknown' CHECK (
        outcome IN ('correct', 'incorrect', 'partial', 'unknown')
    ),
    user_answer TEXT NOT NULL DEFAULT '',
    expected_answer TEXT NOT NULL DEFAULT '',
    feedback TEXT NOT NULL DEFAULT '',
    error_tags_json TEXT NOT NULL DEFAULT '[]',
    occurred_at TEXT NOT NULL
);
CREATE INDEX idx_learning_events_unit_time ON learning_events(unit_id, occurred_at);
CREATE INDEX idx_learning_events_session ON learning_events(session_id);

CREATE TABLE memory_notes (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL CHECK (
        category IN (
            'profile', 'preference', 'goal', 'strength', 'weakness',
            'teaching_strategy', 'session_summary', 'observation'
        )
    ),
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    tags_json TEXT NOT NULL DEFAULT '[]',
    source_session_id TEXT REFERENCES learning_sessions(id) ON DELETE SET NULL,
    valid_from TEXT,
    valid_until TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_memory_notes_category_importance ON memory_notes(category, importance);
CREATE INDEX idx_memory_notes_validity ON memory_notes(valid_until);
"""

_MIGRATION_2 = """
CREATE TABLE learning_cards (
    id TEXT PRIMARY KEY,
    unit_id TEXT NOT NULL REFERENCES learning_units(id) ON DELETE RESTRICT,
    skill TEXT NOT NULL CHECK (
        skill IN ('recognize', 'recall', 'listen', 'speak', 'write')
    ),
    due_at TEXT,
    fsrs_state_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(unit_id, skill)
);
CREATE INDEX idx_learning_cards_due ON learning_cards(due_at);

CREATE TABLE learning_attempts (
    id TEXT PRIMARY KEY,
    card_id TEXT NOT NULL REFERENCES learning_cards(id) ON DELETE RESTRICT,
    session_id TEXT REFERENCES learning_sessions(id) ON DELETE SET NULL,
    outcome TEXT NOT NULL CHECK (
        outcome IN ('correct', 'incorrect', 'partial', 'unknown')
    ),
    user_answer TEXT NOT NULL DEFAULT '',
    expected_answer TEXT NOT NULL DEFAULT '',
    feedback TEXT NOT NULL DEFAULT '',
    error_tags_json TEXT NOT NULL DEFAULT '[]',
    attempted_at TEXT NOT NULL
);
CREATE INDEX idx_learning_attempts_card_time
    ON learning_attempts(card_id, attempted_at);

CREATE TABLE learning_reviews (
    id TEXT PRIMARY KEY,
    card_id TEXT NOT NULL REFERENCES learning_cards(id) ON DELETE RESTRICT,
    attempt_id TEXT REFERENCES learning_attempts(id) ON DELETE SET NULL,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 4),
    reviewed_at TEXT NOT NULL,
    scheduled_due_at TEXT,
    fsrs_state_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_learning_reviews_card_time
    ON learning_reviews(card_id, reviewed_at);
"""


_MIGRATION_3 = """
-- Keep historical v2 review rows intact, including legacy rows without attempts.
-- New reviews must reference an attempt belonging to the same card.
CREATE UNIQUE INDEX idx_learning_attempts_id_card
    ON learning_attempts(id, card_id);

ALTER TABLE learning_cards
    ADD COLUMN fsrs_state_version INTEGER NOT NULL DEFAULT 1
    CHECK (fsrs_state_version >= 1);

ALTER TABLE learning_reviews
    ADD COLUMN fsrs_state_version INTEGER NOT NULL DEFAULT 1
    CHECK (fsrs_state_version >= 1);

CREATE TRIGGER learning_reviews_require_matching_attempt
BEFORE INSERT ON learning_reviews
WHEN NEW.attempt_id IS NULL OR NOT EXISTS (
    SELECT 1 FROM learning_attempts
    WHERE id = NEW.attempt_id AND card_id = NEW.card_id
)
BEGIN
    SELECT RAISE(ABORT, 'learning review requires an attempt for the same card');
END;

CREATE TRIGGER learning_reviews_require_matching_attempt_update
BEFORE UPDATE OF attempt_id, card_id ON learning_reviews
WHEN NEW.attempt_id IS NULL OR NOT EXISTS (
    SELECT 1 FROM learning_attempts
    WHERE id = NEW.attempt_id AND card_id = NEW.card_id
)
BEGIN
    SELECT RAISE(ABORT, 'learning review requires an attempt for the same card');
END;

CREATE TRIGGER learning_reviews_require_matching_attempt_delete
BEFORE DELETE ON learning_attempts
WHEN EXISTS (
    SELECT 1 FROM learning_reviews WHERE attempt_id = OLD.id AND card_id = OLD.card_id
)
BEGIN
    SELECT RAISE(ABORT, 'cannot delete an attempt with pending reviews');
END;
"""


_MIGRATION_4 = """
-- Canonical learner model: content IDs are opaque strings from content.sqlite.
-- There are deliberately no foreign keys into the separate content database.
CREATE TABLE cards (
    id INTEGER PRIMARY KEY,
    content_id TEXT NOT NULL,
    skill TEXT NOT NULL CHECK (
        skill IN ('recognize', 'recall', 'listen', 'speak', 'write')
    ),
    fsrs_json TEXT NOT NULL,
    due TEXT NOT NULL,
    introduced_at TEXT NOT NULL,
    UNIQUE(content_id, skill)
);
CREATE INDEX idx_cards_due ON cards(due);
CREATE INDEX idx_cards_content ON cards(content_id);

CREATE TABLE attempts (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES learning_sessions(id) ON DELETE CASCADE,
    card_id INTEGER NOT NULL REFERENCES cards(id) ON DELETE RESTRICT,
    content_id TEXT NOT NULL,
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('correct', 'partial', 'incorrect')),
    checked_by TEXT NOT NULL CHECK (checked_by IN ('code', 'model')),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_attempts_content_time ON attempts(content_id, created_at);
CREATE INDEX idx_attempts_session ON attempts(session_id);

CREATE TABLE reviews (
    id INTEGER PRIMARY KEY,
    card_id INTEGER NOT NULL REFERENCES cards(id) ON DELETE RESTRICT,
    attempt_id INTEGER REFERENCES attempts(id) ON DELETE SET NULL,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 4),
    reviewed_at TEXT NOT NULL,
    duration_ms INTEGER,
    session_id TEXT REFERENCES learning_sessions(id) ON DELETE SET NULL
);
CREATE INDEX idx_reviews_card_time ON reviews(card_id, reviewed_at);
CREATE TRIGGER validate_review_attempt_card
BEFORE INSERT ON reviews
WHEN NEW.attempt_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM attempts WHERE id = NEW.attempt_id AND card_id = NEW.card_id
)
BEGIN
    SELECT RAISE(ABORT, 'review attempt must belong to the same learner card');
END;

CREATE TABLE mistakes (
    id INTEGER PRIMARY KEY,
    attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    tag TEXT NOT NULL CHECK (
        tag IN (
            'particle', 'conjugation', 'reading', 'script',
            'vocab-confusion', 'word-order', 'politeness', 'listening'
        )
    ),
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_mistakes_tag ON mistakes(tag);
"""


_MIGRATION_5 = """
-- Stable exercise identity lets lessons resume without repeating completed tasks.
ALTER TABLE attempts ADD COLUMN exercise_id TEXT;
CREATE INDEX idx_attempts_exercise_success
    ON attempts(content_id, exercise_id, outcome);
"""


_MIGRATION_6 = """
-- Record whether an answer was assisted or shown to the learner. Existing
-- history is retained as legacy unassisted data; new runner attempts set these
-- fields explicitly.
ALTER TABLE attempts ADD COLUMN hint_level INTEGER NOT NULL DEFAULT 0
    CHECK (hint_level BETWEEN 0 AND 2);
ALTER TABLE attempts ADD COLUMN revealed INTEGER NOT NULL DEFAULT 0
    CHECK (revealed IN (0, 1));
CREATE INDEX idx_attempts_mastery
    ON attempts(content_id, outcome, hint_level, revealed, created_at);
"""


_MIGRATION_7 = """
-- Unknown or unclassified mistakes must remain explicitly unclassified instead
-- of being guessed from the exercise kind.
DROP INDEX idx_mistakes_tag;
ALTER TABLE mistakes RENAME TO mistakes_v6;
CREATE TABLE mistakes (
    id INTEGER PRIMARY KEY,
    attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    tag TEXT NOT NULL CHECK (
        tag IN (
            'particle', 'conjugation', 'reading', 'script',
            'vocab-confusion', 'word-order', 'politeness', 'listening',
            'unclassified'
        )
    ),
    detail TEXT NOT NULL DEFAULT ''
);
INSERT INTO mistakes(id, attempt_id, tag, detail)
SELECT id, attempt_id, tag, detail FROM mistakes_v6;
DROP TABLE mistakes_v6;
CREATE INDEX idx_mistakes_tag ON mistakes(tag);
"""


_MIGRATION_8 = """
-- Preserve response-time telemetry for every attempt, not only attempts that
-- happened to produce an FSRS review row.
ALTER TABLE attempts ADD COLUMN duration_ms INTEGER
    CHECK (duration_ms IS NULL OR duration_ms >= 0);
CREATE INDEX idx_attempts_duration ON attempts(created_at, duration_ms);
"""


_MIGRATION_9 = """
-- Distinguish mastery evidence from useful but assisted/recognition-only practice.
ALTER TABLE attempts ADD COLUMN mastery_eligible INTEGER NOT NULL DEFAULT 1
    CHECK (mastery_eligible IN (0, 1));
CREATE INDEX idx_attempts_mastery_eligible
    ON attempts(content_id, mastery_eligible, created_at);
"""


_MIGRATION_10 = """
-- Practice-only attempts may have a learner card for history/skill grouping,
-- but must not create phantom due reviews. Existing cards remain schedulable.
ALTER TABLE cards ADD COLUMN schedule_enabled INTEGER NOT NULL DEFAULT 1
    CHECK (schedule_enabled IN (0, 1));
CREATE INDEX idx_cards_due_enabled ON cards(schedule_enabled, due, id);
"""


_MIGRATION_11 = """
-- Grammar learning is tracked separately from lexical exercise cards.
-- Content IDs remain opaque because content.sqlite is a separate read-only DB.
CREATE TABLE grammar_pattern_progress (
    pattern_id TEXT NOT NULL,
    unit_id TEXT NOT NULL,
    skill TEXT NOT NULL CHECK (
        skill IN ('recognize', 'recall', 'listen', 'speak', 'write')
    ),
    status TEXT NOT NULL CHECK (status IN ('introduced', 'mastered')),
    introduced_at TEXT NOT NULL,
    mastered_at TEXT,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(pattern_id, unit_id, skill),
    CHECK ((status = 'introduced' AND mastered_at IS NULL)
        OR (status = 'mastered' AND mastered_at IS NOT NULL))
);
CREATE INDEX idx_grammar_pattern_progress_status
    ON grammar_pattern_progress(pattern_id, status, skill);
"""


_MIGRATION_12 = """
-- Conversation turns are append-only session records; existing learning tables
-- and learner progress remain untouched.
CREATE TABLE dialog_turns (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES learning_sessions(id) ON DELETE CASCADE,
    turn_idx INTEGER NOT NULL CHECK (turn_idx >= 0),
    move TEXT NOT NULL,
    segments_json TEXT NOT NULL,
    ts TEXT NOT NULL,
    UNIQUE(session_id, turn_idx)
);
CREATE INDEX idx_dialog_turns_session_time ON dialog_turns(session_id, turn_idx);
"""


class Database:
    """Owns one SQLite connection and applies schema migrations on initialization.

    Use one Database instance per application process. The class is intentionally
    synchronous and dependency-free in this first milestone; an async adapter can
    be added at the application boundary without changing the storage schema.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = ":memory:" if str(path) == ":memory:" else str(Path(path).expanduser())
        self.connection: sqlite3.Connection | None = None
        self.fts_available = False

    def connect(self) -> None:
        if self.connection is not None:
            return

        if self.path != ":memory:":
            Path(self.path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

        connection = sqlite3.connect(self.path, timeout=10.0)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 10000")
            if self.path != ":memory:":
                # journal_mode is a database-level change. SQLite may return
                # SQLITE_BUSY immediately when two processes enable WAL at
                # the same time, even with busy_timeout configured.
                deadline = time.monotonic() + 10.0
                while True:
                    try:
                        connection.execute("PRAGMA journal_mode = WAL")
                        break
                    except sqlite3.OperationalError as exc:
                        if "locked" not in str(exc).casefold() or time.monotonic() >= deadline:
                            raise
                        time.sleep(0.025)
                connection.execute("PRAGMA synchronous = NORMAL")
        except Exception:
            connection.close()
            raise
        self.connection = connection

    def initialize(self) -> None:
        self.connect()
        connection = self._connection()
        connection.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL
            )"""
        )
        applied = {
            row["version"]
            for row in connection.execute("SELECT version FROM schema_migrations").fetchall()
        }
        if applied and max(applied) > SCHEMA_VERSION:
            raise RuntimeError(
                "Database schema is newer than this application supports: "
                f"database={max(applied)}, application={SCHEMA_VERSION}"
            )

        migrations = {
            1: _MIGRATION_1,
            2: _MIGRATION_2,
            3: _MIGRATION_3,
            4: _MIGRATION_4,
            5: _MIGRATION_5,
            6: _MIGRATION_6,
            7: _MIGRATION_7,
            8: _MIGRATION_8,
            9: _MIGRATION_9,
            10: _MIGRATION_10,
            11: _MIGRATION_11,
            12: _MIGRATION_12,
        }
        from datetime import UTC, datetime

        if applied and sorted(applied) != list(range(1, max(applied) + 1)):
            raise RuntimeError(f"Database migration history has gaps: {sorted(applied)}")
        pending_versions = [version for version in migrations if version not in applied]
        if applied and pending_versions and self.path != ":memory:":
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
            backup = Path(self.path).with_name(
                f"{Path(self.path).name}.pre-migration-v{max(applied)}-{stamp}.bak"
            )
            self.backup_to(backup)

        for migration_version in range(1, SCHEMA_VERSION + 1):
            connection.execute("BEGIN IMMEDIATE")
            try:
                current = {
                    row["version"]
                    for row in connection.execute(
                        "SELECT version FROM schema_migrations"
                    ).fetchall()
                }
                if migration_version in current:
                    connection.commit()
                    continue
                expected_previous = migration_version - 1
                if max(current, default=0) != expected_previous:
                    raise RuntimeError(
                        "Database migration sequence changed unexpectedly: "
                        f"expected {expected_previous} before {migration_version}, "
                        f"found {sorted(current)}"
                    )
                _execute_sql_script(connection, migrations[migration_version])
                applied_at = datetime.now(UTC).isoformat()
                connection.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (migration_version, applied_at),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

        self._initialize_fts()

    def _initialize_fts(self) -> None:
        connection = self._connection()
        try:
            # Trigram indexing supports substring search in Japanese text. Probe
            # first so an SQLite build without this tokenizer keeps the LIKE path.
            connection.execute(
                "CREATE VIRTUAL TABLE temp._fts5_trigram_probe "
                "USING fts5(value, tokenize='trigram')"
            )
            connection.execute("DROP TABLE temp._fts5_trigram_probe")
            existing = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'memory_notes_fts'"
            ).fetchone()
            if existing is not None and "tokenize='trigram'" not in (existing["sql"] or ""):
                connection.executescript(
                    """
                    DROP TRIGGER IF EXISTS memory_notes_ai;
                    DROP TRIGGER IF EXISTS memory_notes_ad;
                    DROP TRIGGER IF EXISTS memory_notes_au;
                    DROP TABLE memory_notes_fts;
                    """
                )
                existing = None
            connection.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_notes_fts
                USING fts5(
                    title, content, content='memory_notes', content_rowid='rowid',
                    tokenize='trigram'
                );

                CREATE TRIGGER IF NOT EXISTS memory_notes_ai AFTER INSERT ON memory_notes BEGIN
                    INSERT INTO memory_notes_fts(rowid, title, content)
                    VALUES (new.rowid, new.title, new.content);
                END;

                CREATE TRIGGER IF NOT EXISTS memory_notes_ad AFTER DELETE ON memory_notes BEGIN
                    INSERT INTO memory_notes_fts(memory_notes_fts, rowid, title, content)
                    VALUES ('delete', old.rowid, old.title, old.content);
                END;

                CREATE TRIGGER IF NOT EXISTS memory_notes_au AFTER UPDATE ON memory_notes BEGIN
                    INSERT INTO memory_notes_fts(memory_notes_fts, rowid, title, content)
                    VALUES ('delete', old.rowid, old.title, old.content);
                    INSERT INTO memory_notes_fts(rowid, title, content)
                    VALUES (new.rowid, new.title, new.content);
                END;
                """
            )
            if existing is None:
                connection.execute(
                    "INSERT INTO memory_notes_fts(memory_notes_fts) VALUES ('rebuild')"
                )
            connection.commit()
            self.fts_available = True
        except sqlite3.OperationalError:
            connection.rollback()
            # LIKE-based search remains available on SQLite builds without FTS5.
            self.fts_available = False

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def backup_to(self, destination: str | Path) -> Path:
        """Create an atomic, integrity-checked backup including committed WAL content."""
        output = Path(destination).expanduser().resolve()
        source = Path(self.path).expanduser().resolve() if self.path != ":memory:" else None
        if source is not None and source == output:
            raise ValueError("Backup destination must differ from the source database")
        if source is not None and not source.is_file():
            raise FileNotFoundError(source)
        if output.exists():
            raise FileExistsError(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.name.lstrip('.')}.{uuid4().hex}.tmp")
        source_connection = (
            self._connection()
            if source is None
            else sqlite3.connect(f"{source.as_uri()}?mode=rw", uri=True)
        )
        try:
            target = sqlite3.connect(temporary)
            try:
                source_connection.backup(target)
                integrity = target.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise sqlite3.DatabaseError(f"Backup integrity check failed: {integrity}")
            finally:
                target.close()
            with temporary.open("rb") as stream:
                os.fsync(stream.fileno())
            # A hard link publishes a complete file without replacing a backup
            # that another caller may have created for the same destination.
            os.link(temporary, output)
            temporary.unlink()
            directory_fd = os.open(output.parent, os.O_RDONLY)
            try:
                try:
                    os.fsync(directory_fd)
                except OSError as exc:
                    raise OSError(
                        f"Backup was published at {output}, but directory fsync failed: {exc}"
                    ) from exc
            finally:
                os.close(directory_fd)
        except BaseException:
            temporary.unlink(missing_ok=True)
            _remove_sqlite_sidecars(temporary)
            raise
        finally:
            if source is not None:
                source_connection.close()
        _remove_sqlite_sidecars(temporary)
        return output

    def _connection(self) -> sqlite3.Connection:
        if self.connection is None:
            raise RuntimeError("Database is not connected. Call initialize() first.")
        return self.connection

    def __enter__(self) -> Database:
        self.initialize()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()
