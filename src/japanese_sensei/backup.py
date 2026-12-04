"""Consistent daily backups for the learner database."""

from __future__ import annotations

import fcntl
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from japanese_sensei.database import SCHEMA_VERSION, Database


@contextmanager
def _locked_directories(*directories: Path):
    """Serialize backup/restore operations without persistent lock files."""
    descriptors: dict[Path, int] = {}
    try:
        for directory in sorted({path.resolve() for path in directories}, key=str):
            directory.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(directory, os.O_RDONLY)
            descriptors[directory] = descriptor
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield descriptors
    finally:
        for descriptor in reversed(list(descriptors.values())):
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)


@dataclass(frozen=True, slots=True)
class BackupResult:
    path: Path
    removed: int


@dataclass(frozen=True, slots=True)
class RestoreResult:
    path: Path
    safety_backup: Path | None


def _remove_sidecars(path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def _remove_empty_sidecars(path: Path) -> None:
    """Remove only transient sidecars after backup validation; never discard WAL data."""
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(f"{path}{suffix}")
        if not sidecar.exists():
            continue
        if suffix in {"-wal", "-journal"} and sidecar.stat().st_size:
            raise sqlite3.DatabaseError(
                f"Backup has a non-empty {suffix} sidecar; refusing to discard it: {sidecar}"
            )
        sidecar.unlink()


def _validate_database_file(path: Path) -> list[int]:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise sqlite3.DatabaseError(f"Database integrity check failed: {integrity}")
        foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_errors:
            sample = [tuple(row) for row in foreign_key_errors[:5]]
            raise sqlite3.DatabaseError(
                "Database foreign-key check failed: "
                f"{len(foreign_key_errors)} violation(s), first rows={sample}"
            )
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "schema_migrations" not in tables:
            raise sqlite3.DatabaseError("Database has no schema_migrations table")
        versions = [
            int(row[0])
            for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
        if not versions or versions != list(range(1, max(versions) + 1)):
            raise sqlite3.DatabaseError(f"Invalid migration history: {versions}")
        if max(versions) > SCHEMA_VERSION:
            raise RuntimeError(
                f"Backup schema v{max(versions)} is newer than supported v{SCHEMA_VERSION}"
            )
        return versions
    finally:
        connection.close()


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
    with _locked_directories(backup_root, source_path.parent) as directory_fds:
        if not source_path.is_file():
            return None
        directory_fd = directory_fds[backup_root]
        # Only clean artifacts from this implementation. Older `.learner_*.tmp`
        # files and their sidecars may be user-owned recovery evidence.
        for stale in backup_root.glob(".sensei-backup-*.tmp*"):
            if stale.is_file():
                stale.unlink()

        timestamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
        destination = backup_root / f"learner_{timestamp}.sqlite"
        if destination.exists():
            destination = backup_root / f"learner_{timestamp}_{uuid4().hex}.sqlite"
        temporary = backup_root / f".sensei-backup-{uuid4().hex}.tmp"
        database = Database(source_path)
        try:
            database.backup_to(temporary)
            _validate_database_file(temporary)
            _remove_empty_sidecars(temporary)
            os.replace(temporary, destination)
            try:
                os.fsync(directory_fd)
            except OSError as exc:
                raise OSError(
                    f"Backup was published at {destination}, but directory fsync failed: {exc}"
                ) from exc
        except BaseException:
            temporary.unlink(missing_ok=True)
            _remove_sidecars(temporary)
            raise
        finally:
            database.close()
        cutoff = (now or datetime.now(UTC)).timestamp() - timedelta(days=keep_days).total_seconds()
        candidates = sorted(
            [
                *backup_root.glob("learner_*.sqlite"),
                *backup_root.glob("learner.sqlite.pre-migration-*.bak"),
                *backup_root.parent.glob("learner.sqlite.pre-migration-*.bak"),
            ],
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        retained = {item for item in candidates[:7]}
        removed = 0
        for candidate in candidates:
            if candidate == destination:
                continue
            if candidate not in retained and candidate.stat().st_mtime < cutoff:
                candidate.unlink()
                removed += 1
    return BackupResult(path=destination, removed=removed)


def restore_learner_backup(
    source: str | Path,
    destination: str | Path,
    backup_dir: str | Path,
) -> RestoreResult:
    """Restore a validated snapshot, preserving the current database first."""
    source_path = Path(source).expanduser().resolve()
    destination_path = Path(destination).expanduser().resolve()
    backup_root = Path(backup_dir).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    if source_path == destination_path:
        raise ValueError("Restore source and destination must be different files")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    backup_root.mkdir(parents=True, exist_ok=True)
    with _locked_directories(
        source_path.parent, destination_path.parent, backup_root
    ) as directory_fds:
        if not source_path.is_file():
            raise FileNotFoundError(source_path)
        _validate_database_file(source_path)

        safety_backup: Path | None = None
        if destination_path.is_file():
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
            safety_backup = backup_root / f"learner_pre_restore_{stamp}.sqlite"
            if safety_backup.exists():
                safety_backup = backup_root / f"learner_pre_restore_{stamp}_{uuid4().hex}.sqlite"
            current_database = Database(destination_path)
            try:
                current_database.backup_to(safety_backup)
            finally:
                current_database.close()

        # Replacing a WAL database file while another process still has it open can
        # leave the old destination's sidecars beside the restored main database.
        # Check even when the main file is absent: an interrupted operation may have
        # left orphaned sidecars under the destination name.
        active_sidecars = [
            Path(f"{destination_path}{suffix}")
            for suffix in ("-wal", "-shm", "-journal")
            if Path(f"{destination_path}{suffix}").exists()
        ]
        if active_sidecars:
            safety_backup_text = (
                str(safety_backup) if safety_backup is not None else "not applicable"
            )
            raise sqlite3.OperationalError(
                "Cannot safely restore while the destination database has active "
                "SQLite sidecars; close Japanese Sensei and other database clients, "
                "then retry. Preserved safety backup: "
                f"{safety_backup_text}; sidecars: {active_sidecars}"
            )

        temporary = destination_path.with_name(f".{destination_path.name}.{uuid4().hex}.restore")
        source_connection = sqlite3.connect(f"{source_path.as_uri()}?mode=ro", uri=True)
        target_connection: sqlite3.Connection | None = None
        published = False
        try:
            try:
                target_connection = sqlite3.connect(temporary)
                source_connection.backup(target_connection)
                target_connection.commit()
                integrity = target_connection.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise sqlite3.DatabaseError(
                        f"Restored database integrity check failed: {integrity}"
                    )
            except BaseException:
                temporary.unlink(missing_ok=True)
                _remove_sidecars(temporary)
                raise
            finally:
                if target_connection is not None:
                    target_connection.close()
                source_connection.close()

            try:
                _validate_database_file(temporary)
                with temporary.open("rb") as stream:
                    os.fsync(stream.fileno())
                os.replace(temporary, destination_path)
                published = True
                try:
                    os.fsync(directory_fds[destination_path.parent])
                except OSError as exc:
                    raise OSError(
                        f"Restore was published at {destination_path}, "
                        f"but directory fsync failed: {exc}"
                    ) from exc
            except BaseException:
                if not published:
                    temporary.unlink(missing_ok=True)
                    _remove_sidecars(temporary)
                raise
        finally:
            _remove_sidecars(temporary)
    return RestoreResult(path=destination_path, safety_backup=safety_backup)
