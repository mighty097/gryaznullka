"""Read-only access to the generated canonical content database."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from japanese_sensei.content_builder import CONTENT_SCHEMA_VERSION
from japanese_sensei.skills import skill_for_exercise


class ContentRepository:
    """Expose published content through a SQLite read-only connection."""

    def __init__(self, path: str | Path) -> None:
        database_path = Path(path).expanduser().resolve()
        if not database_path.is_file():
            raise FileNotFoundError(f"Content database does not exist: {database_path}")
        uri = f"{database_path.as_uri()}?mode=ro"
        self.connection = sqlite3.connect(uri, uri=True)
        try:
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA query_only = ON")
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            if version != CONTENT_SCHEMA_VERSION:
                raise RuntimeError(
                    "Unsupported content database schema: "
                    f"database={version}, application={CONTENT_SCHEMA_VERSION}"
                )
            required_tables = {
                "content_meta",
                "curriculum_modules",
                "content_units",
                "content_patterns",
                "unit_prerequisites",
                "exercises",
                "exercise_accepts",
                "common_mistakes",
            }
            existing_tables = {
                row[0]
                for row in self.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            missing_tables = required_tables - existing_tables
            if missing_tables:
                raise RuntimeError(
                    "Content database is missing required tables: "
                    + ", ".join(sorted(missing_tables))
                )
            required_columns = {
                "content_meta": {"key", "value"},
                "curriculum_modules": {
                    "id",
                    "title_ru",
                    "level",
                    "level_rank",
                    "sequence",
                    "description_ru",
                },
                "content_units": {
                    "id",
                    "unit_type",
                    "level",
                    "title_ru",
                    "explanation_ru",
                    "headword",
                    "meaning_ru",
                    "kana",
                    "tts",
                    "module_id",
                    "position",
                    "source_name",
                    "source_ref",
                    "source_license",
                    "metadata_json",
                    "payload_json",
                },
                "content_patterns": {
                    "unit_id",
                    "position",
                    "ja",
                    "kana",
                    "tts",
                    "ru",
                    "checked_json",
                    "grammar_pattern_id",
                },
                "unit_prerequisites": {"unit_id", "prerequisite_id", "position"},
                "exercises": {
                    "id",
                    "unit_id",
                    "position",
                    "kind",
                    "prompt_ru",
                    "prompt_ja",
                    "hint_ru",
                    "data_json",
                },
                "exercise_accepts": {"exercise_id", "position", "answer"},
                "common_mistakes": {
                    "unit_id",
                    "position",
                    "wrong",
                    "why_ru",
                    "tag",
                    "match_json",
                },
            }
            for table, expected_columns in required_columns.items():
                actual_columns = {
                    row[1]
                    for row in self.connection.execute(f"PRAGMA table_info({table})").fetchall()
                }
                missing_columns = expected_columns - actual_columns
                if missing_columns:
                    raise RuntimeError(
                        f"Content database table {table} is missing required columns: "
                        + ", ".join(sorted(missing_columns))
                    )
            metadata = {
                row["key"]: row["value"]
                for row in self.connection.execute("SELECT key, value FROM content_meta").fetchall()
            }
            if metadata.get("content_schema_version") != str(CONTENT_SCHEMA_VERSION):
                raise RuntimeError(
                    "Content database metadata schema version does not match "
                    f"user_version {CONTENT_SCHEMA_VERSION}"
                )
            if not metadata.get("content_sha256"):
                raise RuntimeError("Content database is missing content_sha256 provenance")
            integrity = self.connection.execute("PRAGMA quick_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError(f"Content database integrity check failed: {integrity}")
            foreign_key_errors = self.connection.execute("PRAGMA foreign_key_check").fetchall()
            if foreign_key_errors:
                sample = [tuple(row) for row in foreign_key_errors[:5]]
                raise RuntimeError(
                    "Content database has foreign-key violations: "
                    f"{len(foreign_key_errors)} violation(s), first rows={sample}"
                )
        except Exception:
            self.connection.close()
            raise

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> ContentRepository:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def list_modules(self, level: str | None = None) -> list[dict[str, Any]]:
        if level is None:
            rows = self.connection.execute(
                """SELECT * FROM curriculum_modules
                   ORDER BY level_rank, sequence, id"""
            ).fetchall()
        else:
            rows = self.connection.execute(
                """SELECT * FROM curriculum_modules WHERE level = ? COLLATE NOCASE
                   ORDER BY level_rank, sequence, id""",
                (level.upper(),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_metadata(self) -> dict[str, str]:
        """Return immutable build provenance recorded by the YAML compiler."""
        return {
            row["key"]: row["value"]
            for row in self.connection.execute(
                "SELECT key, value FROM content_meta ORDER BY key"
            ).fetchall()
        }

    def get_level_rank(self, level: str) -> int:
        """Return the trusted curriculum rank for a level from its module rows."""
        rows = self.connection.execute(
            "SELECT DISTINCT level_rank FROM curriculum_modules WHERE level = ? COLLATE NOCASE",
            (level.upper(),),
        ).fetchall()
        if not rows:
            raise KeyError(f"Unknown curriculum level: {level}")
        if len(rows) != 1:
            raise RuntimeError(f"Curriculum level {level} has inconsistent level_rank values")
        return int(rows[0]["level_rank"])

    def list_units(self, module_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """SELECT * FROM content_units WHERE module_id = ? ORDER BY position, id""",
            (module_id,),
        ).fetchall()
        return [self._unit_from_row(row) for row in rows]

    def get_unit(self, unit_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM content_units WHERE id = ?", (unit_id,)
        ).fetchone()
        return None if row is None else self._unit_from_row(row)

    def list_exercises(self, unit_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """SELECT * FROM exercises WHERE unit_id = ? ORDER BY position, id""",
            (unit_id,),
        ).fetchall()
        exercises: list[dict[str, Any]] = []
        for row in rows:
            exercise = dict(row)
            exercise["data"] = json.loads(exercise.pop("data_json"))
            exercise["skill"] = skill_for_exercise(
                {"kind": exercise["kind"], "skill": exercise["data"].get("skill")}
            )
            exercise["accept_partial"] = exercise["data"].get("accept_partial", [])
            exercise["choices"] = exercise["data"].get("choices", [])
            exercise["grammar_pattern_id"] = exercise["data"].get("grammar_pattern_id")
            exercise["answer_mode"] = exercise["data"].get(
                "answer_mode",
                "choice"
                if exercise["data"].get("choices")
                else "kana_transcription"
                if any(
                    any(
                        0x3040 <= ord(char) <= 0x30FF or 0x3400 <= ord(char) <= 0x9FFF
                        for char in answer
                    )
                    for answer in exercise["data"].get("accept", [])
                )
                else "text",
            )
            practice_only_kinds = {
                "choose_meaning",
                "choose_kana",
                "identify_kana",
                "copy_kana",
            }
            scheduled_practice_kinds = {"choose_meaning", "choose_kana", "identify_kana"}
            exercise["mastery_eligible"] = exercise["data"].get(
                "mastery_eligible", exercise["kind"] not in practice_only_kinds
            )
            exercise["schedule_eligible"] = exercise["data"].get(
                "schedule_eligible",
                exercise["kind"] in scheduled_practice_kinds or exercise["mastery_eligible"],
            )
            exercise["accept"] = [
                item["answer"]
                for item in self.connection.execute(
                    """SELECT answer FROM exercise_accepts
                       WHERE exercise_id = ? ORDER BY position""",
                    (exercise["id"],),
                ).fetchall()
            ]
            exercises.append(exercise)
        return exercises

    def _unit_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        unit = dict(row)
        unit["metadata"] = json.loads(unit.pop("metadata_json"))
        unit["content"] = json.loads(unit.pop("payload_json"))
        unit["prerequisites"] = [
            item["prerequisite_id"]
            for item in self.connection.execute(
                """SELECT prerequisite_id FROM unit_prerequisites
                   WHERE unit_id = ? ORDER BY position""",
                (unit["id"],),
            ).fetchall()
        ]
        unit["patterns"] = [
            {
                **{key: item[key] for key in ("ja", "kana", "tts", "ru")},
                "checked": json.loads(item["checked_json"]),
                "grammar_pattern_id": item["grammar_pattern_id"],
            }
            for item in self.connection.execute(
                """SELECT ja, kana, tts, ru, checked_json, grammar_pattern_id FROM content_patterns
                   WHERE unit_id = ? ORDER BY position""",
                (unit["id"],),
            ).fetchall()
        ]
        unit["common_mistakes"] = []
        for item in self.connection.execute(
            """SELECT wrong, why_ru, tag, match_json FROM common_mistakes
               WHERE unit_id = ? ORDER BY position""",
            (unit["id"],),
        ).fetchall():
            mistake = {key: item[key] for key in ("wrong", "why_ru", "tag")}
            mistake["match"] = json.loads(item["match_json"])
            unit["common_mistakes"].append(mistake)
        unit["exercises"] = self.list_exercises(unit["id"])
        return unit
