"""Consistent daily backups for the learner database."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from japanese_sensei.database import Database


@dataclass(frozen=True, slots=True)
class BackupResult:
    path: Path
    removed: int


def create_learner_backup(
    source: str | Path,
    backup_dir: str | Path,
    *,
    keep_days: int = 30,
    now: datetime | None = None,
) -> BackupResult | None:
    """Create an integrity-checked SQLite backup and prune expired Sensei backups.

    Returns ``None`` when the learner database has not been created yet. The
    SQLite backup API is used so committed WAL content is included safely.
    """
    if keep_days < 1:
        raise ValueError("keep_days must be at least 1")
    source_path = Path(source).expanduser().resolve()
    if not source_path.is_file():
        return None

    backup_root = Path(backup_dir).expanduser().resolve()
    backup_root.mkdir(parents=True, exist_ok=True)
    timestamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    destination = backup_root / f"learner_{timestamp}.sqlite"
    temporary = backup_root / f".{destination.name}.tmp"

    database = Database(source_path)
    try:
        database.backup_to(temporary)
        check = sqlite3.connect(f"file:{temporary.as_posix()}?mode=ro", uri=True)
        try:
            integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise sqlite3.DatabaseError(f"Backup integrity check failed: {integrity}")
        finally:
            check.close()
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        database.close()

    cutoff = (now or datetime.now(UTC)).timestamp() - timedelta(days=keep_days).total_seconds()
    removed = 0
    for candidate in backup_root.glob("learner_*.sqlite"):
        if candidate == destination:
            continue
        if candidate.stat().st_mtime < cutoff:
            candidate.unlink()
            removed += 1
    return BackupResult(path=destination, removed=removed)
