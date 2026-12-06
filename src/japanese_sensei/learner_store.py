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
from japanese_sensei.grammar_catalog import load_grammar_catalog
from japanese_sensei.skills import LEARNER_SKILLS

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


def _literal_like_pattern(value: str) -> str:
    """Build a LIKE contains-pattern without treating user text as wildcards."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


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
                    # Tags are intentionally not part of the external-content FTS
                    # table. Merge their literal matches so a title/content hit
                    # cannot hide a separate note that matches only by tag.
                    tag_rows = self.connection.execute(
                        """SELECT * FROM memory_notes
                           WHERE (valid_from IS NULL OR valid_from <= ?)
                             AND (valid_until IS NULL OR valid_until > ?)
                             AND tags_json LIKE ? ESCAPE '\\'
                           ORDER BY importance DESC, updated_at DESC LIMIT ?""",
                        (now, now, _literal_like_pattern(query), limit),
                    ).fetchall()
                    merged = {row["id"]: row for row in rows}
                    merged.update({row["id"]: row for row in tag_rows if row["id"] not in merged})
                    return [
                        self._memory_note_from_row(row) for row in list(merged.values())[:limit]
                    ]
            except sqlite3.OperationalError:
                pass
        pattern = _literal_like_pattern(query)
        rows = self.connection.execute(
            """SELECT * FROM memory_notes
               WHERE (valid_from IS NULL OR valid_from <= ?)
                 AND (valid_until IS NULL OR valid_until > ?)
                 AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\'
                      OR tags_json LIKE ? ESCAPE '\\')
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

    def update_session_focus(self, session_id: str, focus: str) -> None:
        if not session_id.strip() or not focus.strip():
            raise ValueError("session focus requires a session ID and non-empty focus")
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE learning_sessions SET focus = ? WHERE id = ?",
                (focus.strip(), session_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"Unknown learning session: {session_id}")

    def list_recent_topic_ids(self, limit: int = 3) -> list[str]:
        if limit < 1:
            raise ValueError("limit must be at least one")
        rows = self.connection.execute(
            """SELECT focus FROM learning_sessions
               WHERE session_type IN ('conversation', 'lesson') AND focus LIKE 'topic:%'
               ORDER BY started_at DESC, id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        topic_ids = []
        for row in rows:
            topic_id = row["focus"][len("topic:") :]
            topic_ids.append(topic_id if topic_id.startswith("topic:") else f"topic:{topic_id}")
        return topic_ids

    def record_dialog_turn(
        self,
        session_id: str,
        turn_idx: int,
        move: str,
        segments: list[dict[str, str]],
        *,
        ts: str | None = None,
    ) -> int:
        """Persist one composed teacher turn without storing raw learner input."""
        if not session_id.strip() or turn_idx < 0 or not move.strip():
            raise ValueError("dialog turn requires a session, non-negative index and move")
        if not segments or any(
            not isinstance(segment, dict)
            or set(segment) != {"lang", "text", "source", "status"}
            or not isinstance(segment["lang"], str)
            or segment["lang"] not in {"ru", "ja"}
            or not isinstance(segment["source"], str)
            or segment["source"]
            not in {"bank", "template", "gated", "gated_ja", "llm", "llm_ru", "tool"}
            or not isinstance(segment["status"], str)
            or segment["status"] not in {"ok", "fallback"}
            or not isinstance(segment["text"], str)
            or not segment["text"].strip()
            or (segment["lang"] == "ja" and segment["source"] in {"llm", "llm_ru", "tool"})
            or (
                segment["lang"] == "ru"
                and segment["source"] not in {"llm", "llm_ru", "template", "tool"}
            )
            for segment in segments
        ):
            raise ValueError("dialog turn segments do not match the storage contract")
        payload = _json(segments)
        timestamp = ts or _iso(_now())
        with self.connection:
            cursor = self.connection.execute(
                """INSERT INTO dialog_turns(session_id, turn_idx, move, segments_json, ts)
                   VALUES (?, ?, ?, ?, ?)""",
                (session_id, turn_idx, move, payload, timestamp),
            )
        return int(cursor.lastrowid)

    def list_dialog_turns(self, session_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """SELECT id, session_id, turn_idx, move, segments_json, ts
               FROM dialog_turns WHERE session_id = ? ORDER BY turn_idx""",
            (session_id,),
        ).fetchall()
        return [{**dict(row), "segments": json.loads(row["segments_json"])} for row in rows]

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

    def last_exercise_id_for_card(self, card_id: int) -> str | None:
        row = self.connection.execute(
            """SELECT exercise_id FROM attempts
               WHERE card_id = ? AND exercise_id IS NOT NULL
               ORDER BY id DESC LIMIT 1""",
            (card_id,),
        ).fetchone()
        return row["exercise_id"] if row is not None else None

    def exercise_attempt_counts_for_card(self, card_id: int) -> dict[str, int]:
        """Return per-exercise usage counts for deterministic review rotation."""
        rows = self.connection.execute(
            """SELECT exercise_id, COUNT(*) AS attempts
               FROM attempts
               WHERE card_id = ? AND exercise_id IS NOT NULL
               GROUP BY exercise_id""",
            (card_id,),
        ).fetchall()
        return {row["exercise_id"]: int(row["attempts"]) for row in rows}

    def review_count_for_card(self, card_id: int) -> int:
        row = self.connection.execute(
            "SELECT COUNT(*) AS reviews FROM reviews WHERE card_id = ?", (card_id,)
        ).fetchone()
        return int(row["reviews"])

    def list_due_cards(self, now: datetime | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        cutoff = _iso(now or _now())
        rows = self.connection.execute(
            """SELECT * FROM cards
               WHERE schedule_enabled = 1 AND due <= ?
               ORDER BY due, id LIMIT ?""",
            (cutoff, limit),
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
        hint_level: int = 0,
        revealed: bool = False,
        mastery_eligible: bool = True,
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
        if hint_level not in {0, 1, 2}:
            raise ValueError("hint_level must be 0, 1 or 2")
        if not isinstance(revealed, bool):
            raise ValueError("revealed must be a boolean")
        if not isinstance(mastery_eligible, bool):
            raise ValueError("mastery_eligible must be a boolean")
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
                    """INSERT INTO cards(
                           content_id, skill, fsrs_json, due, introduced_at, schedule_enabled
                       ) VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        content_id,
                        skill,
                        _serialize_fsrs_card(fsrs_card),
                        _iso(fsrs_card.due),
                        _iso(now),
                        int(schedule_rating is not None),
                    ),
                )
                card_row = self.connection.execute(
                    "SELECT * FROM cards WHERE id = ?", (cursor.lastrowid,)
                ).fetchone()

            self.connection.execute(
                """INSERT INTO attempts(
                    session_id, card_id, content_id, exercise_id, prompt, answer,
                    outcome, checked_by, created_at, hint_level, revealed, duration_ms,
                    mastery_eligible
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
                    hint_level,
                    int(revealed),
                    duration_ms,
                    int(mastery_eligible),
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
                self.connection.execute(
                    "UPDATE cards SET schedule_enabled = 1 WHERE id = ?",
                    (card_row["id"],),
                )
                review_result = self._record_review_in_transaction(
                    card_row,
                    attempt_id,
                    session_id,
                    schedule_rating,
                    now,
                    duration_ms,
                )

            self._record_grammar_mastery_if_eligible_in_transaction(
                content_id=content_id,
                skill=skill,
                mastery_eligible=mastery_eligible,
                schedule_eligible=schedule_rating is not None,
                attempt_id=attempt_id,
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
                 AND checked_by IN ('code', 'model')
                 AND hint_level = 0 AND revealed = 0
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
                 AND a.outcome = 'correct' AND a.checked_by = 'code' AND c.skill = ?
                 AND a.hint_level = 0 AND a.revealed = 0
               LIMIT 1""",
            (content_id, skill),
        ).fetchone()
        return legacy_row is not None

    def has_successful_skill(self, content_id: str, skill: str) -> bool:
        """Return whether the latest unassisted success is stable in FSRS review."""
        row = self.connection.execute(
            """SELECT a.outcome, a.checked_by, a.hint_level, a.revealed,
                      a.mastery_eligible, a.card_id, c.fsrs_json
               FROM attempts AS a
               JOIN cards AS c ON c.id = a.card_id
               WHERE a.content_id = ? AND c.skill = ? AND a.mastery_eligible = 1
               ORDER BY a.created_at DESC, a.id DESC LIMIT 1""",
            (content_id, skill),
        ).fetchone()
        if (
            row is None
            or row["outcome"] != "correct"
            or row["checked_by"] != "code"
            or row["hint_level"] != 0
            or row["revealed"]
            or not row["mastery_eligible"]
        ):
            return False
        try:
            card = json.loads(row["fsrs_json"])["card"]
            due = datetime.fromisoformat(card["due"])
            last_review = datetime.fromisoformat(card["last_review"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return False
        if card.get("state") != 2 or due - last_review < timedelta(days=1):
            return False
        reviews = self.connection.execute(
            """SELECT reviewed_at FROM reviews WHERE card_id = ?
               ORDER BY reviewed_at DESC, id DESC LIMIT 2""",
            (row["card_id"],),
        ).fetchall()
        if len(reviews) < 2:
            return False
        try:
            latest_review = datetime.fromisoformat(reviews[0]["reviewed_at"])
            previous_review = datetime.fromisoformat(reviews[1]["reviewed_at"])
        except ValueError:
            return False
        return latest_review - previous_review >= timedelta(days=1)

    def get_recent_skill_performance(self, limit: int = 50) -> dict[str, tuple[int, int]]:
        """Return (correct, total) for each skill across the most recent attempts."""
        if limit < 1:
            raise ValueError("limit must be at least 1")
        rows = self.connection.execute(
            """SELECT c.skill, a.outcome, a.checked_by, a.hint_level, a.revealed
               FROM attempts AS a
               JOIN cards AS c ON c.id = a.card_id
               WHERE a.mastery_eligible = 1
               ORDER BY a.created_at DESC, a.id DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
        performance: dict[str, list[int]] = {}
        for row in rows:
            counts = performance.setdefault(row["skill"], [0, 0])
            counts[1] += 1
            if (
                row["outcome"] == "correct"
                and row["checked_by"] == "code"
                and row["hint_level"] == 0
                and not row["revealed"]
            ):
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
            """SELECT c.skill, a.outcome, a.checked_by, a.hint_level, a.revealed,
                      a.mastery_eligible, m.tag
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
        partial = 0
        assisted_correct = 0
        model_correct = 0
        practice_correct = 0
        practice_partial = 0
        practice_incorrect = 0
        for row in rows:
            counts = (
                by_skill.setdefault(row["skill"], {"correct": 0, "partial": 0, "incorrect": 0})
                if row["mastery_eligible"]
                else None
            )
            if row["outcome"] == "correct":
                if not row["mastery_eligible"]:
                    practice_correct += 1
                elif row["checked_by"] == "model":
                    model_correct += 1
                elif row["hint_level"] == 0 and not row["revealed"]:
                    correct += 1
                    assert counts is not None
                    counts["correct"] += 1
                else:
                    assisted_correct += 1
            elif row["outcome"] == "partial":
                if not row["mastery_eligible"]:
                    practice_partial += 1
                else:
                    partial += 1
                    assert counts is not None
                    counts["partial"] += 1
            else:
                if not row["mastery_eligible"]:
                    practice_incorrect += 1
                else:
                    assert counts is not None
                    counts["incorrect"] += 1
            if row["tag"]:
                mistake_tags[row["tag"]] = mistake_tags.get(row["tag"], 0) + 1
        total = len(rows)
        return {
            "attempts": total,
            "correct": correct,
            "partial": partial,
            "assisted_correct": assisted_correct,
            "model_correct": model_correct,
            "practice_correct": practice_correct,
            "practice_partial": practice_partial,
            "practice_incorrect": practice_incorrect,
            "incorrect": total
            - correct
            - partial
            - assisted_correct
            - model_correct
            - practice_correct
            - practice_partial
            - practice_incorrect,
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
            self._record_grammar_mastery_if_eligible_in_transaction(
                content_id=attempt_row["content_id"],
                skill=card_row["skill"],
                mastery_eligible=bool(attempt_row["mastery_eligible"]),
                schedule_eligible=True,
                attempt_id=attempt_id,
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

    def last_attempt_hint_level(self, content_id: str, exercise_id: str) -> int:
        row = self.connection.execute(
            """SELECT hint_level FROM attempts
               WHERE content_id = ? AND exercise_id = ?
               ORDER BY id DESC LIMIT 1""",
            (content_id, exercise_id),
        ).fetchone()
        return int(row["hint_level"]) if row is not None else 0

    def get_progress_summary(self, now: datetime | None = None) -> dict[str, int]:
        due_count = self.connection.execute(
            """SELECT COUNT(*) FROM cards
               WHERE schedule_enabled = 1 AND due <= ?""",
            (_iso(now or _now()),),
        ).fetchone()[0]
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

    def get_today_dashboard(self, now: datetime | None = None) -> dict[str, Any]:
        """Return today's read-only learning and FSRS snapshot."""
        current = now or datetime.now().astimezone()
        current_utc = current.astimezone(UTC)
        day_start_utc = current.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
        due_count = self.connection.execute(
            "SELECT COUNT(*) FROM cards WHERE schedule_enabled = 1 AND due <= ?",
            (_iso(current_utc),),
        ).fetchone()[0]
        next_due = self.connection.execute(
            "SELECT MIN(due) FROM cards WHERE schedule_enabled = 1 AND due > ?",
            (_iso(current_utc),),
        ).fetchone()[0]
        daily = self.connection.execute(
            """SELECT COUNT(*) AS attempts,
                      COUNT(DISTINCT content_id || ':' || COALESCE(exercise_id, '')) AS exercises
               FROM attempts WHERE created_at >= ?""",
            (_iso(day_start_utc),),
        ).fetchone()
        sessions = self.connection.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN ended_at IS NOT NULL THEN 1 ELSE 0 END) AS completed
               FROM learning_sessions WHERE started_at >= ?""",
            (_iso(day_start_utc),),
        ).fetchone()
        return {
            "due_cards": int(due_count),
            "next_review_at": str(next_due) if next_due is not None else None,
            "attempts_today": int(daily["attempts"]),
            "exercises_today": int(daily["exercises"]),
            "sessions_today": int(sessions["total"]),
            "completed_sessions_today": int(sessions["completed"] or 0),
        }

    def record_grammar_pattern_progress(
        self,
        *,
        pattern_id: str,
        unit_id: str,
        skill: str,
        status: str,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        """Record one grammar-skill state; mastery must already be proven by FSRS."""
        pattern = next((item for item in load_grammar_catalog() if item.id == pattern_id), None)
        if pattern is None or pattern.classification != "supported":
            raise ValueError("pattern_id must reference a supported catalogue pattern")
        if not unit_id.strip():
            raise ValueError("unit_id cannot be empty")
        if pattern.unit_id is None or pattern.unit_id != unit_id:
            raise ValueError("Grammar pattern is not linked to the supplied curriculum unit")
        if skill not in LEARNER_SKILLS:
            raise ValueError(f"Unsupported learner skill: {skill}")
        if skill not in pattern.required_skills:
            raise ValueError(f"Skill {skill} is not required by grammar pattern {pattern_id}")
        if status not in {"introduced", "mastered"}:
            raise ValueError("Grammar progress status must be introduced or mastered")
        # Grammar has its own FSRS identity: its card is keyed by the stable
        # grammar pattern ID, never by the vocabulary/kana curriculum unit.
        # Reusing unit_id here would let a mastered word falsely master a
        # grammatical construction that happened to be taught alongside it.
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            if status == "mastered" and not self.has_successful_skill(pattern_id, skill):
                raise ValueError(
                    "Grammar mastery requires independently mastered grammar-skill evidence"
                )
            self._upsert_grammar_pattern_progress_in_transaction(
                pattern_id=pattern_id,
                unit_id=unit_id,
                skill=skill,
                status=status,
                evidence=evidence,
            )
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def _record_grammar_mastery_if_eligible_in_transaction(
        self,
        *,
        content_id: str,
        skill: str,
        mastery_eligible: bool,
        schedule_eligible: bool,
        attempt_id: int,
    ) -> None:
        """Persist newly proven grammar mastery inside the current write transaction."""
        if not (content_id.startswith("grammar:") and mastery_eligible and schedule_eligible):
            return
        pattern = next((item for item in load_grammar_catalog() if item.id == content_id), None)
        if (
            pattern is None
            or pattern.classification != "supported"
            or pattern.unit_id is None
            or skill not in pattern.required_skills
            or not self.has_successful_skill(content_id, skill)
        ):
            return
        self._upsert_grammar_pattern_progress_in_transaction(
            pattern_id=content_id,
            unit_id=pattern.unit_id,
            skill=skill,
            status="mastered",
            evidence={"last_attempt_id": attempt_id},
        )

    def _upsert_grammar_pattern_progress_in_transaction(
        self,
        *,
        pattern_id: str,
        unit_id: str,
        skill: str,
        status: str,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        """Upsert grammar progress inside the caller's active transaction."""
        now = _iso(_now())
        mastered_at = now if status == "mastered" else None
        evidence_json = _json(evidence or {})
        self.connection.execute(
            """INSERT INTO grammar_pattern_progress(
                   pattern_id, unit_id, skill, status, introduced_at, mastered_at,
                   evidence_json
               ) VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(pattern_id, unit_id, skill) DO UPDATE SET
                   status = CASE
                       WHEN grammar_pattern_progress.status = 'mastered' THEN 'mastered'
                       ELSE excluded.status
                   END,
                   mastered_at = COALESCE(
                       grammar_pattern_progress.mastered_at, excluded.mastered_at
                   ),
                   evidence_json = excluded.evidence_json""",
            (pattern_id, unit_id, skill, status, now, mastered_at, evidence_json),
        )

    def introduce_grammar_patterns_for_unit(self, unit_id: str) -> list[str]:
        """Persist introduction of catalogue patterns explicitly linked to a unit."""
        if not unit_id.strip():
            raise ValueError("unit_id cannot be empty")
        patterns = [
            pattern
            for pattern in load_grammar_catalog()
            if pattern.classification == "supported" and pattern.unit_id == unit_id
        ]
        introduced = [pattern.id for pattern in patterns]
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            for pattern in patterns:
                for skill in pattern.required_skills:
                    self._upsert_grammar_pattern_progress_in_transaction(
                        pattern_id=pattern.id,
                        unit_id=unit_id,
                        skill=skill,
                        status="introduced",
                        evidence={"source": "curriculum_unit_started"},
                    )
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise
        return introduced

    def get_grammar_pattern_progress(self) -> dict[str, set[str]]:
        """Return only skill evidence that has passed the normal mastery gate."""
        rows = self.connection.execute(
            """SELECT pattern_id, unit_id, skill FROM grammar_pattern_progress
               WHERE status = 'mastered' ORDER BY pattern_id, skill"""
        ).fetchall()
        catalog = {pattern.id: pattern for pattern in load_grammar_catalog()}
        result: dict[str, set[str]] = {}
        for row in rows:
            pattern = catalog.get(row["pattern_id"])
            if (
                pattern is None
                or pattern.classification != "supported"
                or pattern.unit_id != row["unit_id"]
                or row["skill"] not in pattern.required_skills
            ):
                continue
            result.setdefault(row["pattern_id"], set()).add(row["skill"])
        return result

    def get_grammar_pattern_states(self) -> dict[str, dict[str, str]]:
        """Return persisted introduced/mastered states, filtered by the live catalogue."""
        rows = self.connection.execute(
            """SELECT pattern_id, unit_id, skill, status FROM grammar_pattern_progress
               ORDER BY pattern_id, skill"""
        ).fetchall()
        catalog = {pattern.id: pattern for pattern in load_grammar_catalog()}
        result: dict[str, dict[str, str]] = {}
        for row in rows:
            pattern = catalog.get(row["pattern_id"])
            if (
                pattern is None
                or pattern.classification != "supported"
                or pattern.unit_id != row["unit_id"]
                or row["skill"] not in pattern.required_skills
            ):
                continue
            result.setdefault(row["pattern_id"], {})[row["skill"]] = row["status"]
        return result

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
            "UPDATE cards SET fsrs_json = ?, due = ?, schedule_enabled = 1 WHERE id = ?",
            (_serialize_fsrs_card(next_card), due, card_row["id"]),
        )
        return {"review_id": cursor.lastrowid, "due": due, "fsrs_state": int(next_card.state)}
