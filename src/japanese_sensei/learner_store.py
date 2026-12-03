"""Learner progress storage, independent from the read-only content database."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from typing import Any
from uuid import uuid4

from fsrs import Card, Rating, Scheduler

from japanese_sensei.database import Database
from japanese_sensei.error_tags import ERROR_TAGS

LEARNER_SKILLS = {"recognize", "recall", "listen", "speak", "write"}
ATTEMPT_OUTCOMES = {"correct", "partial", "incorrect"}
CHECKERS = {"code", "model"}
PROFILE_LEVELS = {"A0", "A1", "A2", "B1", "N5", "N4", "N3", "N2"}
MEMORY_CATEGORIES = {
    "profile",
    "preference",
    "goal",
    "strength",
    "weakness",
    "teaching_strategy",
    "session_summary",
    "observation",
}
FSRS_STATE_FORMAT_VERSION = 1
FSRS_LIBRARY_VERSION = version("fsrs")


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _serialize_fsrs_card(card: Card) -> str:
    return _json(
        {
            "format_version": FSRS_STATE_FORMAT_VERSION,
            "library": "fsrs",
            "library_version": FSRS_LIBRARY_VERSION,
            "card": card.to_dict(),
        }
    )


def _deserialize_fsrs_card(value: str) -> Card:
    payload = json.loads(value)
    if not isinstance(payload, dict) or payload.get("format_version") != FSRS_STATE_FORMAT_VERSION:
        raise ValueError("Unsupported FSRS state format version")
    if payload.get("library") != "fsrs" or not isinstance(payload.get("card"), dict):
        raise ValueError("Malformed FSRS state payload")
    return Card.from_dict(payload["card"])


class LearnerStore:
    """Stores cards, attempts, reviews and mistakes without FK coupling to content."""

    def __init__(self, database: Database) -> None:
        self.database = database
        self.database.initialize()
        self.scheduler = Scheduler()

    @property
    def connection(self) -> sqlite3.Connection:
        return self.database._connection()

    def close(self) -> None:
        self.database.close()

    def get_profile(self) -> dict[str, Any] | None:
        row = self.connection.execute("SELECT * FROM student_profile WHERE id = 1").fetchone()
        if row is None:
            return None
        profile = dict(row)
        profile["preferences"] = json.loads(profile.pop("preferences_json"))
        return profile

    def update_profile(
        self,
        *,
        display_name: str | None = None,
        native_language: str | None = None,
        target_language: str | None = None,
        current_level: str | None = None,
        long_term_goal: str | None = None,
        preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create or update the single local learner profile without losing omitted fields."""
        existing = self.get_profile()
        now = _iso(_now())
        profile = {
            "display_name": "Ученик",
            "native_language": "ru",
            "target_language": "ja",
            "current_level": "A0",
            "long_term_goal": "",
            "preferences": {},
            "created_at": now,
        }
        if existing is not None:
            profile.update(existing)
        supplied = {
            "display_name": display_name,
            "native_language": native_language,
            "target_language": target_language,
            "current_level": current_level,
            "long_term_goal": long_term_goal,
        }
        for key, value in supplied.items():
            if value is not None:
                profile[key] = value.strip() if isinstance(value, str) else value
        if preferences is not None:
            if not isinstance(preferences, dict):
                raise ValueError("preferences must be a JSON object")
            profile["preferences"] = preferences

        for field in ("display_name", "native_language", "target_language"):
            if not profile[field]:
                raise ValueError(f"{field} cannot be empty")
        if profile["current_level"] not in PROFILE_LEVELS:
            raise ValueError(f"Unsupported learner level: {profile['current_level']}")

        with self.connection:
            self.connection.execute(
                """INSERT INTO student_profile(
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
                    profile["display_name"],
                    profile["native_language"],
                    profile["target_language"],
                    profile["current_level"],
                    profile["long_term_goal"],
                    _json(profile["preferences"]),
                    profile["created_at"],
                    now,
                ),
            )
        result = self.get_profile()
        if result is None:
            raise RuntimeError("Learner profile was not saved")
        return result

    def add_memory_note(
        self,
        *,
        category: str,
        title: str,
        content: str,
        importance: int = 3,
        tags: tuple[str, ...] | list[str] = (),
        source_session_id: str | None = None,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
    ) -> dict[str, Any]:
        if category not in MEMORY_CATEGORIES:
            raise ValueError(f"Unsupported memory note category: {category}")
        if not title.strip() or not content.strip():
            raise ValueError("Memory note title and content cannot be empty")
        if not 1 <= importance <= 5:
            raise ValueError("Memory note importance must be between 1 and 5")
        normalized_tags = [tag.strip() for tag in tags if tag.strip()]
        if len(normalized_tags) != len(tags):
            raise ValueError("Memory note tags cannot be empty")
        if valid_from is not None and valid_until is not None and valid_until <= valid_from:
            raise ValueError("valid_until must be later than valid_from")
        note_id = str(uuid4())
        now = _iso(_now())
        with self.connection:
            self.connection.execute(
                """INSERT INTO memory_notes(
                    id, category, title, content, importance, tags_json,
                    source_session_id, valid_from, valid_until, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    note_id,
                    category,
                    title.strip(),
                    content.strip(),
                    importance,
                    _json(normalized_tags),
                    source_session_id,
                    _iso(valid_from) if valid_from is not None else None,
                    _iso(valid_until) if valid_until is not None else None,
                    now,
                    now,
                ),
            )
        note = self.connection.execute(
            "SELECT * FROM memory_notes WHERE id = ?", (note_id,)
        ).fetchone()
        return self._memory_note_from_row(note)

    def list_memory_notes(
        self, limit: int = 5, *, category: str | None = None
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        now = _iso(_now())
        clauses = [
            "(valid_from IS NULL OR valid_from <= ?)",
            "(valid_until IS NULL OR valid_until > ?)",
        ]
        parameters: list[Any] = [now, now]
        if category is not None:
            if category not in MEMORY_CATEGORIES:
                raise ValueError(f"Unsupported memory note category: {category}")
            clauses.append("category = ?")
            parameters.append(category)
        parameters.append(limit)
        rows = self.connection.execute(
            "SELECT * FROM memory_notes WHERE "
            + " AND ".join(clauses)
            + " ORDER BY importance DESC, updated_at DESC LIMIT ?",
            parameters,
        ).fetchall()
        return [self._memory_note_from_row(row) for row in rows]

    def search_memory_notes(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Find active notes by full-text match, falling back to literal substring search."""
        if limit < 1:
            raise ValueError("limit must be at least 1")
        query = query.strip()
        if not query:
            return self.list_memory_notes(limit)
        now = _iso(_now())
        if self.database.fts_available and len(query) >= 3:
            match = f'"{query.replace(chr(34), chr(34) * 2)}"'
            try:
                rows = self.connection.execute(
                    """SELECT note.* FROM memory_notes_fts AS search
                       JOIN memory_notes AS note ON note.rowid = search.rowid
                       WHERE memory_notes_fts MATCH ?
                         AND (note.valid_from IS NULL OR note.valid_from <= ?)
                         AND (note.valid_until IS NULL OR note.valid_until > ?)
                       ORDER BY bm25(memory_notes_fts), note.importance DESC,
                                note.updated_at DESC
                       LIMIT ?""",
                    (match, now, now, limit),
                ).fetchall()
                if rows:
                    return [self._memory_note_from_row(row) for row in rows]
            except sqlite3.OperationalError:
                pass
        pattern = f"%{query}%"
        rows = self.connection.execute(
            """SELECT * FROM memory_notes
               WHERE (valid_from IS NULL OR valid_from <= ?)
                 AND (valid_until IS NULL OR valid_until > ?)
                 AND (title LIKE ? OR content LIKE ? OR tags_json LIKE ?)
               ORDER BY importance DESC, updated_at DESC LIMIT ?""",
            (now, now, pattern, pattern, pattern, limit),
        ).fetchall()
        return [self._memory_note_from_row(row) for row in rows]

    @staticmethod
    def _memory_note_from_row(row: sqlite3.Row) -> dict[str, Any]:
        note = dict(row)
        note["tags"] = json.loads(note.pop("tags_json"))
        return note

    def start_session(
        self,
        session_type: str = "lesson",
        focus: str = "",
        *,
        model_provider: str = "",
        model_name: str = "",
    ) -> str:
        if session_type not in {"lesson", "review", "conversation", "assessment", "free_practice"}:
            raise ValueError(f"Unsupported session type: {session_type}")
        session_id = str(uuid4())
        now = _iso(_now())
        with self.connection:
            self.connection.execute(
                """INSERT INTO learning_sessions (
                    id, session_type, focus, started_at, model_provider, model_name
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                (session_id, session_type, focus, now, model_provider, model_name),
            )
        return session_id

    def finish_session(self, session_id: str, summary: str = "") -> None:
        with self.connection:
            cursor = self.connection.execute(
                """UPDATE learning_sessions SET ended_at = ?, summary = ?
                   WHERE id = ? AND ended_at IS NULL""",
                (_iso(_now()), summary, session_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"Unknown or already finished session: {session_id}")

    def ensure_card(self, content_id: str, skill: str) -> dict[str, Any]:
        if not content_id.strip():
            raise ValueError("content_id cannot be empty")
        if skill not in LEARNER_SKILLS:
            raise ValueError(f"Unsupported learner skill: {skill}")
        row = self.connection.execute(
            "SELECT * FROM cards WHERE content_id = ? AND skill = ?", (content_id, skill)
        ).fetchone()
        if row is not None:
            return dict(row)

        now = _now()
        card = Card()
        with self.connection:
            cursor = self.connection.execute(
                """INSERT INTO cards(content_id, skill, fsrs_json, due, introduced_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (content_id, skill, _serialize_fsrs_card(card), _iso(card.due), _iso(now)),
            )
        return dict(
            self.connection.execute(
                "SELECT * FROM cards WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
        )

    def get_card(self, content_id: str, skill: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM cards WHERE content_id = ? AND skill = ?", (content_id, skill)
        ).fetchone()
        return dict(row) if row is not None else None

    def list_due_cards(self, now: datetime | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        cutoff = _iso(now or _now())
        rows = self.connection.execute(
            "SELECT * FROM cards WHERE due <= ? ORDER BY due, id LIMIT ?", (cutoff, limit)
        ).fetchall()
        return [dict(row) for row in rows]

    def record_attempt(
        self,
        *,
        session_id: str,
        content_id: str,
        skill: str,
        prompt: str,
        answer: str,
        outcome: str,
        exercise_id: str | None = None,
        checked_by: str = "code",
        schedule_rating: int | None = None,
        duration_ms: int | None = None,
        mistake_tag: str | None = None,
        mistake_detail: str = "",
    ) -> dict[str, Any]:
        if outcome not in ATTEMPT_OUTCOMES:
            raise ValueError(f"Unsupported attempt outcome: {outcome}")
        if exercise_id is not None and not exercise_id.strip():
            raise ValueError("exercise_id cannot be empty")
        if checked_by not in CHECKERS:
            raise ValueError(f"Unsupported answer checker: {checked_by}")
        if schedule_rating is not None and not 1 <= schedule_rating <= 4:
            raise ValueError("FSRS rating must be between 1 and 4")
        if duration_ms is not None and duration_ms < 0:
            raise ValueError("duration_ms cannot be negative")
        if mistake_tag is not None and mistake_tag not in ERROR_TAGS:
            raise ValueError(f"Unsupported mistake tag: {mistake_tag}")

        now = _now()
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            session = self.connection.execute(
                "SELECT 1 FROM learning_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if session is None:
                raise KeyError(f"Unknown learning session: {session_id}")

            card_row = self.connection.execute(
                "SELECT * FROM cards WHERE content_id = ? AND skill = ?", (content_id, skill)
            ).fetchone()
            if card_row is None:
                if skill not in LEARNER_SKILLS:
                    raise ValueError(f"Unsupported learner skill: {skill}")
                fsrs_card = Card()
                cursor = self.connection.execute(
                    """INSERT INTO cards(content_id, skill, fsrs_json, due, introduced_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        content_id,
                        skill,
                        _serialize_fsrs_card(fsrs_card),
                        _iso(fsrs_card.due),
                        _iso(now),
                    ),
                )
                card_row = self.connection.execute(
                    "SELECT * FROM cards WHERE id = ?", (cursor.lastrowid,)
                ).fetchone()

            self.connection.execute(
                """INSERT INTO attempts(
                    session_id, card_id, content_id, exercise_id, prompt, answer,
                    outcome, checked_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session_id,
                    card_row["id"],
                    content_id,
                    exercise_id,
                    prompt,
                    answer,
                    outcome,
                    checked_by,
                    _iso(now),
                ),
            )
            attempt_id = int(self.connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            if mistake_tag:
                self.connection.execute(
                    "INSERT INTO mistakes(attempt_id, tag, detail) VALUES (?, ?, ?)",
                    (attempt_id, mistake_tag, mistake_detail),
                )

            review_result = None
            if schedule_rating is not None:
                review_result = self._record_review_in_transaction(
                    card_row,
                    attempt_id,
                    session_id,
                    schedule_rating,
                    now,
                    duration_ms,
                )
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

        return {"attempt_id": attempt_id, "card_id": card_row["id"], "review": review_result}

    def has_successful_exercise(
        self, content_id: str, exercise_id: str, skill: str | None = None
    ) -> bool:
        row = self.connection.execute(
            """SELECT 1 FROM attempts
               WHERE content_id = ? AND exercise_id = ? AND outcome = 'correct'
               LIMIT 1""",
            (content_id, exercise_id),
        ).fetchone()
        if row is not None:
            return True
        if skill is None:
            return False
        # Preserve skill-level progress written before schema v5 introduced
        # exercise IDs. Legacy success completes the matching skill's exercises.
        legacy_row = self.connection.execute(
            """SELECT 1 FROM attempts AS a
               JOIN cards AS c ON c.id = a.card_id
               WHERE a.content_id = ? AND a.exercise_id IS NULL
                 AND a.outcome = 'correct' AND c.skill = ?
               LIMIT 1""",
            (content_id, skill),
        ).fetchone()
        return legacy_row is not None

    def has_successful_skill(self, content_id: str, skill: str) -> bool:
        """Return whether any exercise for this content/skill was answered correctly."""
        row = self.connection.execute(
            """SELECT 1 FROM attempts AS a
               JOIN cards AS c ON c.id = a.card_id
               WHERE a.content_id = ? AND c.skill = ? AND a.outcome = 'correct'
               LIMIT 1""",
            (content_id, skill),
        ).fetchone()
        return row is not None

    def get_recent_skill_performance(self, limit: int = 50) -> dict[str, tuple[int, int]]:
        """Return (correct, total) for each skill across the most recent attempts."""
        if limit < 1:
            raise ValueError("limit must be at least 1")
        rows = self.connection.execute(
            """SELECT c.skill, a.outcome
               FROM attempts AS a
               JOIN cards AS c ON c.id = a.card_id
               ORDER BY a.created_at DESC, a.id DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
        performance: dict[str, list[int]] = {}
        for row in rows:
            counts = performance.setdefault(row["skill"], [0, 0])
            counts[1] += 1
            if row["outcome"] == "correct":
                counts[0] += 1
        return {skill: (counts[0], counts[1]) for skill, counts in performance.items()}

    def list_recent_mistakes(self, days: int = 7, limit: int = 1000) -> list[dict[str, Any]]:
        """Return recent tagged mistakes with the original exercise identity."""
        if days < 1:
            raise ValueError("days must be at least 1")
        if limit < 1:
            raise ValueError("limit must be at least 1")
        cutoff = _iso(_now() - timedelta(days=days))
        rows = self.connection.execute(
            """SELECT m.tag, m.detail, a.id AS attempt_id, a.content_id,
                      a.exercise_id, a.prompt, a.answer, a.outcome, a.created_at,
                      c.skill
               FROM mistakes AS m
               JOIN attempts AS a ON a.id = m.attempt_id
               JOIN cards AS c ON c.id = a.card_id
               WHERE a.created_at >= ?
               ORDER BY a.created_at DESC, a.id DESC
               LIMIT ?""",
            (cutoff, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_session_performance(self, session_id: str) -> dict[str, Any]:
        """Summarize attempts, skills and mistake tags recorded in one session."""
        rows = self.connection.execute(
            """SELECT c.skill, a.outcome, m.tag
               FROM attempts AS a
               JOIN cards AS c ON c.id = a.card_id
               LEFT JOIN mistakes AS m ON m.attempt_id = a.id
               WHERE a.session_id = ?
               ORDER BY a.created_at, a.id""",
            (session_id,),
        ).fetchall()
        by_skill: dict[str, dict[str, int]] = {}
        mistake_tags: dict[str, int] = {}
        correct = 0
        for row in rows:
            counts = by_skill.setdefault(row["skill"], {"correct": 0, "incorrect": 0})
            if row["outcome"] == "correct":
                correct += 1
                counts["correct"] += 1
            else:
                counts["incorrect"] += 1
            if row["tag"]:
                mistake_tags[row["tag"]] = mistake_tags.get(row["tag"], 0) + 1
        total = len(rows)
        return {
            "attempts": total,
            "correct": correct,
            "incorrect": total - correct,
            "by_skill": by_skill,
            "mistake_tags": mistake_tags,
        }

    def record_review(
        self,
        *,
        card_id: int,
        attempt_id: int,
        rating: int,
        duration_ms: int | None = None,
        reviewed_at: datetime | None = None,
    ) -> dict[str, Any]:
        if not 1 <= rating <= 4:
            raise ValueError("FSRS rating must be between 1 and 4")
        if duration_ms is not None and duration_ms < 0:
            raise ValueError("duration_ms cannot be negative")
        now = reviewed_at or _now()
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            card_row = self.connection.execute(
                "SELECT * FROM cards WHERE id = ?", (card_id,)
            ).fetchone()
            if card_row is None:
                raise KeyError(f"Unknown learner card: {card_id}")
            attempt_row = self.connection.execute(
                "SELECT * FROM attempts WHERE id = ?", (attempt_id,)
            ).fetchone()
            if attempt_row is None or attempt_row["card_id"] != card_row["id"]:
                raise KeyError("Review attempt does not belong to this content card")
            result = self._record_review_in_transaction(
                card_row,
                attempt_id,
                attempt_row["session_id"],
                rating,
                now,
                duration_ms,
            )
            self.connection.commit()
            return result
        except Exception:
            self.connection.rollback()
            raise

    def has_successful_attempt(self, content_id: str, skill: str | None = None) -> bool:
        if skill is None:
            query = "SELECT 1 FROM attempts WHERE content_id = ? AND outcome = 'correct' LIMIT 1"
            parameters = (content_id,)
        else:
            query = """SELECT 1 FROM attempts
                       WHERE content_id = ? AND outcome = 'correct'
                         AND card_id = (SELECT id FROM cards WHERE content_id = ? AND skill = ?)
                       LIMIT 1"""
            parameters = (content_id, content_id, skill)
        return self.connection.execute(query, parameters).fetchone() is not None

    def count_attempts(self, content_id: str) -> int:
        row = self.connection.execute(
            "SELECT COUNT(*) AS count FROM attempts WHERE content_id = ?", (content_id,)
        ).fetchone()
        return int(row["count"])

    def get_progress_summary(self, now: datetime | None = None) -> dict[str, int]:
        due_count = len(self.list_due_cards(now=now, limit=100000))
        card_count = self.connection.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
        attempt_count = self.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
        review_count = self.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]
        mistake_count = self.connection.execute("SELECT COUNT(*) FROM mistakes").fetchone()[0]
        return {
            "cards": int(card_count),
            "due_cards": due_count,
            "attempts": int(attempt_count),
            "reviews": int(review_count),
            "mistakes": int(mistake_count),
        }

    def backup_to(self, destination: str | Path) -> Path:
        return self.database.backup_to(destination)

    def _record_review_in_transaction(
        self,
        card_row: sqlite3.Row,
        attempt_id: int,
        session_id: str,
        rating: int,
        now: datetime,
        duration_ms: int | None,
    ) -> dict[str, Any]:
        fsrs_card = _deserialize_fsrs_card(card_row["fsrs_json"])
        next_card, _ = self.scheduler.review_card(
            fsrs_card,
            Rating(rating),
            review_datetime=now,
            review_duration=timedelta(milliseconds=duration_ms)
            if duration_ms is not None
            else None,
        )
        reviewed_at = _iso(now)
        due = _iso(next_card.due)
        cursor = self.connection.execute(
            """INSERT INTO reviews(
                   card_id, attempt_id, rating, reviewed_at, duration_ms, session_id
               ) VALUES (?, ?, ?, ?, ?, ?)""",
            (card_row["id"], attempt_id, rating, reviewed_at, duration_ms, session_id),
        )
        self.connection.execute(
            "UPDATE cards SET fsrs_json = ?, due = ? WHERE id = ?",
            (_serialize_fsrs_card(next_card), due, card_row["id"]),
        )
        return {"review_id": cursor.lastrowid, "due": due, "fsrs_state": int(next_card.state)}
