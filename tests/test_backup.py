from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime, timedelta

from japanese_sensei.backup import create_learner_backup
from japanese_sensei.cli import main
from japanese_sensei.database import Database


def test_backup_uses_sqlite_backup_api_and_includes_committed_wal_data(tmp_path):
    source = tmp_path / "learner.sqlite"
    database = Database(source)
    database.initialize()
    with database._connection():
        database._connection().execute(
            """INSERT INTO memory_notes(
                id, category, title, content, created_at, updated_at
            ) VALUES ('note-1', 'observation', 'Test', 'WAL payload', '2026-12-03', '2026-12-03')"""
        )

    result = create_learner_backup(source, tmp_path / "backups")
    database.close()

    assert result is not None
    assert result.path.is_file()
    connection = sqlite3.connect(result.path)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (
            connection.execute("SELECT content FROM memory_notes WHERE id = 'note-1'").fetchone()[0]
            == "WAL payload"
        )
    finally:
        connection.close()


def test_backup_prunes_only_expired_sensei_backups(tmp_path):
    source = tmp_path / "learner.sqlite"
    Database(source).initialize()
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    expired = backup_dir / "learner_older.sqlite"
    unrelated = backup_dir / "manual-copy.sqlite"
    expired.write_bytes(b"old")
    unrelated.write_bytes(b"keep")
    old_time = (datetime.now(UTC) - timedelta(days=60)).timestamp()
    os.utime(expired, (old_time, old_time))

    result = create_learner_backup(source, backup_dir, keep_days=30)

    assert result is not None
    assert result.removed == 1
    assert not expired.exists()
    assert unrelated.read_bytes() == b"keep"


def test_backup_command_skips_when_learner_database_does_not_exist(tmp_path):
    output: list[str] = []

    exit_code = main(
        [
            "backup",
            "--learner-db",
            str(tmp_path / "missing.sqlite"),
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
        output_fn=output.append,
    )

    assert exit_code == 0
    assert output == ["База ученика ещё не создана; резервное копирование пропущено."]
    assert not (tmp_path / "backups").exists()
