"""Persistence operations for learner state, lessons, events, and long-term memory."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from japanese_sensei.database import Database
from japanese_sensei.models import (
    ATTEMPT_OUTCOMES,
    CARD_SKILLS,
    EVENT_OUTCOMES,
    EVENT_TYPES,
    MEMORY_CATEGORIES,
    SESSION_TYPES,
    UNIT_STATUSES,
    UNIT_TYPES,
    CurriculumModule,
    CurriculumModuleUnit,
    LearningAttempt,
    LearningCard,
    LearningEvent,
    LearningReview,
    LearningSession,
    LearningState,
    LearningUnit,
    MemoryNote,
    StudentProfile,
)


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _json_loads(value: str, default: Any) -> Any:
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _literal_like_pattern(value: str) -> str:
    """Build a LIKE contains-pattern without treating user text as wildcards."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _validate_fsrs_state(state: dict[str, Any], version: int) -> str:
    """Validate the versioned JSON envelope without pretending FSRS is implemented."""
    if not isinstance(state, dict):
        raise ValueError("FSRS state must be a JSON object")
    if version != 1:
        raise ValueError(f"Unsupported FSRS state format version: {version}")
    try:
        encoded = json.dumps(state, ensure_ascii=False, sort_keys=True, allow_nan=False)
        decoded = json.loads(encoded)
    except (TypeError, ValueError) as exc:
        raise ValueError("FSRS state must contain finite, JSON-serializable values") from exc
    if not isinstance(decoded, dict):
        raise ValueError("FSRS state must be a JSON object")
    return encoded


class LearningStore:
    """Application-facing storage API. It contains no LLM or teaching logic."""

    def __init__(self, database: Database) -> None:
        self.database = database
        self.database.initialize()

    @property
    def connection(self) -> sqlite3.Connection:
        return self.database._connection()

    def get_student_profile(self) -> StudentProfile:
        row = self.connection.execute("SELECT * FROM student_profile WHERE id = 1").fetchone()
        if row is None:
            return StudentProfile()
        return StudentProfile(
            display_name=row["display_name"],
            native_language=row["native_language"],
            target_language=row["target_language"],
            current_level=row["current_level"],
            long_term_goal=row["long_term_goal"],
            preferences=_json_loads(row["preferences_json"], {}),
        )

    def save_student_profile(self, profile: StudentProfile) -> None:
        now = utc_now()
        with self.connection:
            self.connection.execute(
                """INSERT INTO student_profile (
                    id, display_name, native_language, target_language, current_level,
                    long_term_goal, preferences_json, created_at, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    display_name = excluded.display_name,
                    native_language = excluded.native_language,
                    target_language = excluded.target_language,
                    current_level = excluded.current_level,
                    long_term_goal = excluded.long_term_goal,
                    preferences_json = excluded.preferences_json,
                    updated_at = excluded.updated_at""",
                (
                    profile.display_name,
                    profile.native_language,
                    profile.target_language,
                    profile.current_level,
                    profile.long_term_goal,
                    _json_dumps(profile.preferences),
                    now,
                    now,
                ),
            )

    def add_learning_unit(self, unit: LearningUnit) -> None:
        self._validate_unit(unit)
        now = utc_now()
        with self.connection:
            self.connection.execute(
                """INSERT INTO learning_units (
                    id, unit_type, surface, meaning, reading, level, explanation,
                    source_name, source_ref, source_license, metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    unit.id,
                    unit.unit_type,
                    unit.surface,
                    unit.meaning,
                    unit.reading,
                    unit.level,
                    unit.explanation,
                    unit.source_name,
                    unit.source_ref,
                    unit.source_license,
                    _json_dumps(unit.metadata),
                    now,
                    now,
                ),
            )
            self.connection.execute(
                "INSERT INTO learning_states(unit_id, updated_at) VALUES (?, ?)",
                (unit.id, now),
            )

    def get_learning_unit(self, unit_id: str) -> LearningUnit | None:
        row = self.connection.execute(
            "SELECT * FROM learning_units WHERE id = ?", (unit_id,)
        ).fetchone()
        if row is None:
            return None
        return LearningUnit(
            id=row["id"],
            unit_type=row["unit_type"],
            surface=row["surface"],
            meaning=row["meaning"],
            reading=row["reading"],
            level=row["level"],
            explanation=row["explanation"],
            source_name=row["source_name"],
            source_ref=row["source_ref"],
            source_license=row["source_license"],
            metadata=_json_loads(row["metadata_json"], {}),
        )

    def get_learning_state(self, unit_id: str) -> LearningState | None:
        row = self.connection.execute(
            "SELECT * FROM learning_states WHERE unit_id = ?", (unit_id,)
        ).fetchone()
        if row is None:
            return None
        return LearningState(
            unit_id=row["unit_id"],
            status=row["status"],
            due_at=row["due_at"],
            last_reviewed_at=row["last_reviewed_at"],
            review_count=row["review_count"],
            lapse_count=row["lapse_count"],
            scheduler_name=row["scheduler_name"],
            scheduler_state=_json_loads(row["scheduler_state_json"], {}),
        )

    def set_learning_state(self, state: LearningState) -> None:
        if state.status not in UNIT_STATUSES:
            raise ValueError(f"Unsupported learning status: {state.status}")
        if state.review_count < 0 or state.lapse_count < 0:
            raise ValueError("Review and lapse counters cannot be negative")
        now = utc_now()
        with self.connection:
            cursor = self.connection.execute(
                """UPDATE learning_states SET status = ?, due_at = ?, last_reviewed_at = ?,
                    review_count = ?, lapse_count = ?, scheduler_name = ?,
                    scheduler_state_json = ?, updated_at = ? WHERE unit_id = ?""",
                (
                    state.status,
                    state.due_at,
                    state.last_reviewed_at,
                    state.review_count,
                    state.lapse_count,
                    state.scheduler_name,
                    _json_dumps(state.scheduler_state),
                    now,
                    state.unit_id,
                ),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"Unknown learning unit: {state.unit_id}")

    def get_or_create_learning_card(self, unit_id: str, skill: str) -> LearningCard:
        """Return the unique card for a content unit and skill, creating it if needed."""
        if skill not in CARD_SKILLS:
            raise ValueError(f"Unsupported learning skill: {skill}")

        self.connection.execute("BEGIN IMMEDIATE")
        try:
            unit = self.connection.execute(
                "SELECT 1 FROM learning_units WHERE id = ?", (unit_id,)
            ).fetchone()
            if unit is None:
                raise KeyError(f"Unknown learning unit: {unit_id}")

            row = self.connection.execute(
                "SELECT * FROM learning_cards WHERE unit_id = ? AND skill = ?",
                (unit_id, skill),
            ).fetchone()
            if row is None:
                now = utc_now()
                self.connection.execute(
                    """INSERT INTO learning_cards (
                        id, unit_id, skill, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(unit_id, skill) DO NOTHING""",
                    (str(uuid4()), unit_id, skill, now, now),
                )
                row = self.connection.execute(
                    "SELECT * FROM learning_cards WHERE unit_id = ? AND skill = ?",
                    (unit_id, skill),
                ).fetchone()
            if row is None:
                raise RuntimeError("Learning card creation did not produce a row")
            self.connection.commit()
            return self._card_from_row(row)
        except Exception:
            self.connection.rollback()
            raise

    def get_learning_card(self, card_id: str) -> LearningCard | None:
        row = self.connection.execute(
            "SELECT * FROM learning_cards WHERE id = ?", (card_id,)
        ).fetchone()
        return None if row is None else self._card_from_row(row)

    def list_learning_cards(
        self, unit_id: str | None = None, skill: str | None = None
    ) -> list[LearningCard]:
        if skill is not None and skill not in CARD_SKILLS:
            raise ValueError(f"Unsupported learning skill: {skill}")
        clauses: list[str] = []
        params: list[str] = []
        if unit_id is not None:
            clauses.append("unit_id = ?")
            params.append(unit_id)
        if skill is not None:
            clauses.append("skill = ?")
            params.append(skill)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.connection.execute(
            f"SELECT * FROM learning_cards{where} ORDER BY unit_id, skill", params
        ).fetchall()
        return [self._card_from_row(row) for row in rows]

    def record_attempt(self, attempt: LearningAttempt) -> None:
        if attempt.outcome not in ATTEMPT_OUTCOMES:
            raise ValueError(f"Unsupported attempt outcome: {attempt.outcome}")
        if self.get_learning_card(attempt.card_id) is None:
            raise KeyError(f"Unknown learning card: {attempt.card_id}")
        if attempt.session_id is not None:
            exists = self.connection.execute(
                "SELECT 1 FROM learning_sessions WHERE id = ?", (attempt.session_id,)
            ).fetchone()
            if exists is None:
                raise KeyError(f"Unknown learning session: {attempt.session_id}")
        with self.connection:
            self.connection.execute(
                """INSERT INTO learning_attempts (
                    id, card_id, session_id, outcome, user_answer, expected_answer,
                    feedback, error_tags_json, attempted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    attempt.id,
                    attempt.card_id,
                    attempt.session_id,
                    attempt.outcome,
                    attempt.user_answer,
                    attempt.expected_answer,
                    attempt.feedback,
                    _json_dumps(attempt.error_tags),
                    attempt.attempted_at or utc_now(),
                ),
            )

    def record_review(self, review: LearningReview) -> None:
        if not review.attempt_id:
            raise ValueError("A scheduled review must reference the learner attempt")
        if not 1 <= review.rating <= 4:
            raise ValueError("FSRS rating must be between 1 and 4")

        reviewed_at = review.reviewed_at or utc_now()
        fsrs_state_json = _validate_fsrs_state(review.fsrs_state, review.fsrs_state_version)
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            card = self.connection.execute(
                "SELECT id FROM learning_cards WHERE id = ?", (review.card_id,)
            ).fetchone()
            if card is None:
                raise KeyError(f"Unknown learning card: {review.card_id}")

            attempt = self.connection.execute(
                "SELECT card_id FROM learning_attempts WHERE id = ?",
                (review.attempt_id,),
            ).fetchone()
            if attempt is None or attempt["card_id"] != review.card_id:
                raise KeyError("Review attempt does not exist for this learning card")

            self.connection.execute(
                """INSERT INTO learning_reviews (
                    id, card_id, attempt_id, rating, reviewed_at,
                    scheduled_due_at, fsrs_state_json, fsrs_state_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    review.id,
                    review.card_id,
                    review.attempt_id,
                    review.rating,
                    reviewed_at,
                    review.scheduled_due_at,
                    fsrs_state_json,
                    review.fsrs_state_version,
                ),
            )
            self.connection.execute(
                """UPDATE learning_cards SET due_at = ?, fsrs_state_json = ?,
                   fsrs_state_version = ?, updated_at = ? WHERE id = ?""",
                (
                    review.scheduled_due_at,
                    fsrs_state_json,
                    review.fsrs_state_version,
                    reviewed_at,
                    review.card_id,
                ),
            )
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def count_attempts(self, card_id: str) -> int:
        row = self.connection.execute(
            "SELECT COUNT(*) AS count FROM learning_attempts WHERE card_id = ?",
            (card_id,),
        ).fetchone()
        return row["count"]

    def count_reviews(self, card_id: str) -> int:
        row = self.connection.execute(
            "SELECT COUNT(*) AS count FROM learning_reviews WHERE card_id = ?",
            (card_id,),
        ).fetchone()
        return row["count"]

    def start_session(self, session: LearningSession) -> None:
        if session.session_type not in SESSION_TYPES:
            raise ValueError(f"Unsupported session type: {session.session_type}")
        with self.connection:
            self.connection.execute(
                """INSERT INTO learning_sessions (
                    id, session_type, focus, summary, started_at, model_provider,
                    model_name, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session.id,
                    session.session_type,
                    session.focus,
                    session.summary,
                    utc_now(),
                    session.model_provider,
                    session.model_name,
                    _json_dumps(session.metadata),
                ),
            )

    def finish_session(self, session_id: str, summary: str = "") -> None:
        with self.connection:
            cursor = self.connection.execute(
                """UPDATE learning_sessions SET ended_at = ?, summary = ?
                   WHERE id = ? AND ended_at IS NULL""",
                (utc_now(), summary, session_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"Unknown or already finished session: {session_id}")

    def record_event(self, event: LearningEvent) -> None:
        if event.event_type not in EVENT_TYPES:
            raise ValueError(f"Unsupported event type: {event.event_type}")
        if event.outcome not in EVENT_OUTCOMES:
            raise ValueError(f"Unsupported event outcome: {event.outcome}")
        if event.unit_id is not None and self.get_learning_unit(event.unit_id) is None:
            raise KeyError(f"Unknown learning unit: {event.unit_id}")
        if event.session_id is not None:
            session = self.connection.execute(
                "SELECT id FROM learning_sessions WHERE id = ?", (event.session_id,)
            ).fetchone()
            if session is None:
                raise KeyError(f"Unknown learning session: {event.session_id}")

        with self.connection:
            self.connection.execute(
                """INSERT INTO learning_events (
                    id, session_id, unit_id, event_type, outcome, user_answer,
                    expected_answer, feedback, error_tags_json, occurred_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event.id,
                    event.session_id,
                    event.unit_id,
                    event.event_type,
                    event.outcome,
                    event.user_answer,
                    event.expected_answer,
                    event.feedback,
                    _json_dumps(event.error_tags),
                    event.occurred_at or utc_now(),
                ),
            )

    def add_curriculum_module(self, module: CurriculumModule) -> None:
        if not module.id.strip() or not module.title.strip():
            raise ValueError("Curriculum module id and title cannot be empty")
        if module.sequence < 0:
            raise ValueError("Curriculum module sequence cannot be negative")
        now = utc_now()
        with self.connection:
            self.connection.execute(
                """INSERT INTO curriculum_modules (
                    id, title, level, sequence, description, source_name, source_ref,
                    source_license, objectives_json, metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    module.id,
                    module.title,
                    module.level,
                    module.sequence,
                    module.description,
                    module.source_name,
                    module.source_ref,
                    module.source_license,
                    _json_dumps(module.objectives),
                    _json_dumps(module.metadata),
                    now,
                    now,
                ),
            )

    def add_curriculum_module_unit(self, link: CurriculumModuleUnit) -> None:
        if link.position < 0:
            raise ValueError("Curriculum module unit position cannot be negative")
        if link.relation not in {"introduces", "prerequisite", "reviews"}:
            raise ValueError(f"Unsupported curriculum relation: {link.relation}")
        with self.connection:
            self.connection.execute(
                """INSERT INTO curriculum_module_units (
                    module_id, unit_id, position, relation
                ) VALUES (?, ?, ?, ?)""",
                (link.module_id, link.unit_id, link.position, link.relation),
            )

    def list_curriculum_modules(self, level: str | None = None) -> list[CurriculumModule]:
        if level is None:
            rows = self.connection.execute(
                "SELECT * FROM curriculum_modules ORDER BY sequence, id"
            ).fetchall()
        else:
            rows = self.connection.execute(
                """SELECT * FROM curriculum_modules WHERE level = ?
                   ORDER BY sequence, id""",
                (level,),
            ).fetchall()
        return [
            CurriculumModule(
                id=row["id"],
                title=row["title"],
                level=row["level"],
                sequence=row["sequence"],
                description=row["description"],
                source_name=row["source_name"],
                source_ref=row["source_ref"],
                source_license=row["source_license"],
                objectives=_json_loads(row["objectives_json"], []),
                metadata=_json_loads(row["metadata_json"], {}),
            )
            for row in rows
        ]

    def list_curriculum_module_units(self, module_id: str) -> list[CurriculumModuleUnit]:
        rows = self.connection.execute(
            """SELECT module_id, unit_id, position, relation
               FROM curriculum_module_units
               WHERE module_id = ? ORDER BY position, unit_id""",
            (module_id,),
        ).fetchall()
        return [
            CurriculumModuleUnit(
                module_id=row["module_id"],
                unit_id=row["unit_id"],
                position=row["position"],
                relation=row["relation"],
            )
            for row in rows
        ]

    def add_memory_note(self, note: MemoryNote) -> None:
        if note.category not in MEMORY_CATEGORIES:
            raise ValueError(f"Unsupported memory category: {note.category}")
        if not 1 <= note.importance <= 5:
            raise ValueError("Memory importance must be between 1 and 5")
        now = utc_now()
        with self.connection:
            self.connection.execute(
                """INSERT INTO memory_notes (
                    id, category, title, content, importance, tags_json,
                    source_session_id, valid_from, valid_until, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    note.id,
                    note.category,
                    note.title,
                    note.content,
                    note.importance,
                    _json_dumps(note.tags),
                    note.source_session_id,
                    note.valid_from,
                    note.valid_until,
                    now,
                    now,
                ),
            )

    def search_memory_notes(self, query: str, limit: int = 10) -> list[MemoryNote]:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        query = query.strip()
        if not query:
            return []

        rows: list[sqlite3.Row]
        now = utc_now()
        validity = (
            "(valid_from IS NULL OR valid_from <= ?) AND (valid_until IS NULL OR valid_until >= ?)"
        )
        if self.database.fts_available and len(query) >= 3:
            escaped_query = query.replace('"', '""')
            try:
                rows = self.connection.execute(
                    f"""SELECT memory_notes.* FROM memory_notes_fts
                       JOIN memory_notes ON memory_notes.rowid = memory_notes_fts.rowid
                       WHERE memory_notes_fts MATCH ? AND {validity}
                       ORDER BY bm25(memory_notes_fts), memory_notes.importance DESC
                       LIMIT ?""",
                    (f'"{escaped_query}"', now, now, limit),
                ).fetchall()
                if rows:
                    # FTS indexes title/content only. Merge literal tag matches
                    # to avoid silently omitting notes found through metadata.
                    tag_rows = self.connection.execute(
                        f"""SELECT * FROM memory_notes
                            WHERE tags_json LIKE ? ESCAPE '\\' AND {validity}
                            ORDER BY importance DESC, updated_at DESC LIMIT ?""",
                        (_literal_like_pattern(query), now, now, limit),
                    ).fetchall()
                    merged = {row["id"]: row for row in rows}
                    merged.update({row["id"]: row for row in tag_rows if row["id"] not in merged})
                    return [self._note_from_row(row) for row in list(merged.values())[:limit]]
            except sqlite3.OperationalError:
                pass

        pattern = _literal_like_pattern(query)
        rows = self.connection.execute(
            f"""SELECT * FROM memory_notes
               WHERE (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\'
                      OR tags_json LIKE ? ESCAPE '\\') AND {validity}
               ORDER BY importance DESC, updated_at DESC LIMIT ?""",
            (pattern, pattern, pattern, now, now, limit),
        ).fetchall()
        return [self._note_from_row(row) for row in rows]

    def list_memory_notes(self, category: str | None = None) -> list[MemoryNote]:
        if category is not None and category not in MEMORY_CATEGORIES:
            raise ValueError(f"Unsupported memory category: {category}")
        if category is None:
            rows = self.connection.execute(
                "SELECT * FROM memory_notes ORDER BY importance DESC, updated_at DESC"
            ).fetchall()
        else:
            rows = self.connection.execute(
                """SELECT * FROM memory_notes WHERE category = ?
                   ORDER BY importance DESC, updated_at DESC""",
                (category,),
            ).fetchall()
        return [self._note_from_row(row) for row in rows]

    def get_progress_summary(self) -> dict[str, Any]:
        status_rows = self.connection.execute(
            "SELECT status, COUNT(*) AS count FROM learning_states GROUP BY status"
        ).fetchall()
        type_rows = self.connection.execute(
            "SELECT unit_type, COUNT(*) AS count FROM learning_units GROUP BY unit_type"
        ).fetchall()
        total_events = self.connection.execute(
            "SELECT COUNT(*) AS count FROM learning_events"
        ).fetchone()["count"]
        total_sessions = self.connection.execute(
            "SELECT COUNT(*) AS count FROM learning_sessions"
        ).fetchone()["count"]
        return {
            "units_by_status": {row["status"]: row["count"] for row in status_rows},
            "units_by_type": {row["unit_type"]: row["count"] for row in type_rows},
            "total_events": total_events,
            "total_sessions": total_sessions,
        }

    @staticmethod
    def _card_from_row(row: sqlite3.Row) -> LearningCard:
        return LearningCard(
            id=row["id"],
            unit_id=row["unit_id"],
            skill=row["skill"],
            due_at=row["due_at"],
            fsrs_state=_json_loads(row["fsrs_state_json"], {}),
            fsrs_state_version=row["fsrs_state_version"],
        )

    @staticmethod
    def _note_from_row(row: sqlite3.Row) -> MemoryNote:
        return MemoryNote(
            id=row["id"],
            category=row["category"],
            title=row["title"],
            content=row["content"],
            importance=row["importance"],
            tags=_json_loads(row["tags_json"], []),
            source_session_id=row["source_session_id"],
            valid_from=row["valid_from"],
            valid_until=row["valid_until"],
        )

    @staticmethod
    def _validate_unit(unit: LearningUnit) -> None:
        if unit.unit_type not in UNIT_TYPES:
            raise ValueError(f"Unsupported learning unit type: {unit.unit_type}")
        if not unit.id.strip():
            raise ValueError("Learning unit id cannot be empty")
        if not unit.surface.strip():
            raise ValueError("Learning unit surface cannot be empty")
