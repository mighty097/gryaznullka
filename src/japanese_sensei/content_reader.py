"""Read-only access to the generated canonical content database."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from japanese_sensei.content_builder import CONTENT_SCHEMA_VERSION


class ContentRepository:
    """Expose published content through a SQLite read-only connection."""

    def __init__(self, path: str | Path) -> None:
        database_path = Path(path).expanduser().resolve()
        if not database_path.is_file():
            raise FileNotFoundError(f"Content database does not exist: {database_path}")
        uri = f"{database_path.as_uri()}?mode=ro"
        self.connection = sqlite3.connect(uri, uri=True)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA query_only = ON")
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version != CONTENT_SCHEMA_VERSION:
            self.connection.close()
            raise RuntimeError(
                "Unsupported content database schema: "
                f"database={version}, application={CONTENT_SCHEMA_VERSION}"
            )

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
            }
            for item in self.connection.execute(
                """SELECT ja, kana, tts, ru, checked_json FROM content_patterns
                   WHERE unit_id = ? ORDER BY position""",
                (unit["id"],),
            ).fetchall()
        ]
        unit["common_mistakes"] = [
            dict(item)
            for item in self.connection.execute(
                """SELECT wrong, why_ru, tag FROM common_mistakes
                   WHERE unit_id = ? ORDER BY position""",
                (unit["id"],),
            ).fetchall()
        ]
        unit["exercises"] = self.list_exercises(unit["id"])
        return unit
