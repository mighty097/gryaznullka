from __future__ import annotations

import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier, Event, Lock
from time import sleep

import pytest

from japanese_sensei.backup import create_learner_backup, restore_learner_backup
from japanese_sensei.cli import main
from japanese_sensei.database import Database
from japanese_sensei.learner_store import LearnerStore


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
    assert not Path(f"{result.path}-wal").exists()
    assert not Path(f"{result.path}-shm").exists()
    assert not Path(f"{result.path}-journal").exists()
    assert not list((tmp_path / "backups").glob(".*.tmp-*"))
    connection = sqlite3.connect(result.path)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (
            connection.execute("SELECT content FROM memory_notes WHERE id = 'note-1'").fetchone()[0]
            == "WAL payload"
        )
    finally:
        connection.close()


def test_backup_during_an_uncommitted_writer_captures_only_committed_state(tmp_path):
    source = tmp_path / "learner.sqlite"
    writer_database = Database(source)
    writer = LearnerStore(writer_database)
    session_id = writer.start_session(focus="committed")
    writer.connection.execute("BEGIN IMMEDIATE")
    writer.connection.execute(
        "UPDATE learning_sessions SET focus = 'uncommitted' WHERE id = ?", (session_id,)
    )

    backup_database = Database(source)
    backup_database.connect()
    backup_path = tmp_path / "concurrent-backup.sqlite"
    try:
        backup_database.backup_to(backup_path)
        with sqlite3.connect(backup_path) as snapshot:
            assert (
                snapshot.execute(
                    "SELECT focus FROM learning_sessions WHERE id = ?", (session_id,)
                ).fetchone()[0]
                == "committed"
            )
            assert snapshot.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

        writer.connection.commit()
        assert (
            writer.connection.execute(
                "SELECT focus FROM learning_sessions WHERE id = ?", (session_id,)
            ).fetchone()["focus"]
            == "uncommitted"
        )
    finally:
        backup_database.close()
        writer_database.close()


def test_concurrent_backups_with_the_same_timestamp_publish_distinct_complete_files(tmp_path):
    source = tmp_path / "learner.sqlite"
    database = Database(source)
    database.initialize()
    LearnerStore(database).update_profile(display_name="Concurrent backup")
    database.close()
    backup_dir = tmp_path / "backups"
    fixed_time = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(
                lambda _index: create_learner_backup(source, backup_dir, now=fixed_time),
                range(2),
            )
        )

    paths = [result.path for result in results if result is not None]
    assert len(paths) == 2
    assert len(set(paths)) == 2
    for path in paths:
        connection = sqlite3.connect(path)
        try:
            assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert (
                connection.execute("SELECT display_name FROM student_profile").fetchone()[0]
                == "Concurrent backup"
            )
        finally:
            connection.close()
    assert not list(backup_dir.glob(".sensei-backup-*.tmp*"))


def test_backup_and_restore_serialize_shared_backup_and_destination_directories(
    tmp_path, monkeypatch
):
    source = tmp_path / "source.sqlite"
    source_database = Database(source)
    LearnerStore(source_database).update_profile(display_name="Из снимка")
    source_database.close()
    snapshot = create_learner_backup(source, tmp_path / "snapshots")
    assert snapshot is not None

    destination = tmp_path / "learner.sqlite"
    destination_database = Database(destination)
    LearnerStore(destination_database).update_profile(display_name="Текущая база")
    destination_database.close()
    backup_dir = tmp_path / "backups"

    original_backup_to = Database.backup_to
    barrier = Barrier(2)
    both_started = Event()
    first_backup_entered = Event()
    release_first = Event()
    counter_lock = Lock()
    active = 0
    max_active = 0
    started = 0

    def controlled_backup(self, target):
        nonlocal active, max_active
        with counter_lock:
            active += 1
            max_active = max(max_active, active)
            first_call = active == 1 and not first_backup_entered.is_set()
        if first_call:
            first_backup_entered.set()
            assert release_first.wait(timeout=5)
        try:
            return original_backup_to(self, target)
        finally:
            with counter_lock:
                active -= 1

    monkeypatch.setattr(Database, "backup_to", controlled_backup)

    def start(operation):
        nonlocal started
        barrier.wait(timeout=5)
        with counter_lock:
            started += 1
            if started == 2:
                both_started.set()
        return operation()

    with ThreadPoolExecutor(max_workers=2) as executor:
        backup_future = executor.submit(
            start,
            lambda: create_learner_backup(destination, backup_dir),
        )
        restore_future = executor.submit(
            start,
            lambda: restore_learner_backup(snapshot.path, destination, backup_dir),
        )
        assert first_backup_entered.wait(timeout=5)
        assert both_started.wait(timeout=5)
        sleep(0.05)
        release_first.set()
        backup_result = backup_future.result(timeout=10)
        restore_result = restore_future.result(timeout=10)

    assert backup_result is not None
    assert restore_result.safety_backup is not None
    assert max_active == 1
    restored_database = Database(destination)
    try:
        assert LearnerStore(restored_database).get_profile()["display_name"] == "Из снимка"
    finally:
        restored_database.close()


def test_backup_keyboard_interrupt_removes_only_its_temporary_artifact(tmp_path, monkeypatch):
    source = tmp_path / "learner.sqlite"
    database = Database(source)
    database.initialize()
    database.close()
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    legacy_temp = backup_dir / ".learner_legacy.sqlite.tmp-wal"
    legacy_temp.write_bytes(b"preserve recovery evidence")
    original_backup_to = Database.backup_to

    def interrupt_after_snapshot(self, destination):
        original_backup_to(self, destination)
        raise KeyboardInterrupt

    monkeypatch.setattr(Database, "backup_to", interrupt_after_snapshot)
    with pytest.raises(KeyboardInterrupt):
        create_learner_backup(source, backup_dir)

    assert legacy_temp.read_bytes() == b"preserve recovery evidence"
    assert not list(backup_dir.glob(".sensei-backup-*.tmp*"))
    assert not list(backup_dir.glob("learner_*.sqlite"))


def test_next_backup_removes_only_owned_orphaned_backup_temporary_files(tmp_path):
    source = tmp_path / "learner.sqlite"
    database = Database(source)
    database.initialize()
    database.close()
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    stale_outer = backup_dir / ".sensei-backup-abandoned.tmp"
    stale_inner = backup_dir / ".sensei-backup-abandoned.tmp.deadbeef.tmp"
    stale_wal = Path(f"{stale_inner}-wal")
    unrelated = backup_dir / ".learner-user-owned.sqlite.tmp"
    for path in (stale_outer, stale_inner, stale_wal, unrelated):
        path.write_bytes(b"orphaned")

    result = create_learner_backup(source, backup_dir)

    assert result is not None
    assert not stale_outer.exists()
    assert not stale_inner.exists()
    assert not stale_wal.exists()
    assert unrelated.read_bytes() == b"orphaned"


def test_backup_reports_directory_fsync_failure_after_final_publish(tmp_path, monkeypatch):
    import japanese_sensei.backup as backup_module

    source = tmp_path / "learner.sqlite"
    database = Database(source)
    database.initialize()
    database.close()
    backup_dir = tmp_path / "backups"
    original_fsync = backup_module.os.fsync
    calls = 0

    def fail_final_directory_fsync(descriptor):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError("injected final directory fsync failure")
        original_fsync(descriptor)

    monkeypatch.setattr(backup_module.os, "fsync", fail_final_directory_fsync)
    with pytest.raises(OSError, match="Backup was published at .*directory fsync failed"):
        create_learner_backup(source, backup_dir)

    published = list(backup_dir.glob("learner_*.sqlite"))
    assert len(published) == 1
    connection = sqlite3.connect(published[0])
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        connection.close()


def test_database_backup_keyboard_interrupt_cleans_internal_temporary_file(tmp_path, monkeypatch):
    source = tmp_path / "learner.sqlite"
    database = Database(source)
    database.initialize()
    destination = tmp_path / "snapshot.sqlite"

    def interrupt_link(_source, _destination):
        raise KeyboardInterrupt

    monkeypatch.setattr("japanese_sensei.database.os.link", interrupt_link)
    try:
        with pytest.raises(KeyboardInterrupt):
            database.backup_to(destination)
    finally:
        database.close()

    assert not destination.exists()
    assert not list(tmp_path.glob(".snapshot.sqlite.*.tmp*"))


def test_database_backup_does_not_create_a_missing_source_database(tmp_path):
    source = tmp_path / "missing.sqlite"
    destination = tmp_path / "snapshot.sqlite"

    with pytest.raises(FileNotFoundError, match="missing.sqlite"):
        Database(source).backup_to(destination)

    assert not source.exists()
    assert not destination.exists()


def test_backup_and_restore_support_paths_with_uri_metacharacters(tmp_path):
    source = tmp_path / "learner ?# data.sqlite"
    source_database = Database(source)
    LearnerStore(source_database).update_profile(display_name="Путь с символами")
    source_database.close()
    backup_dir = tmp_path / "backup ?# data"

    result = create_learner_backup(source, backup_dir)
    assert result is not None

    destination = tmp_path / "restore ?# data" / "learner ?# data.sqlite"
    restored = restore_learner_backup(result.path, destination, backup_dir)
    assert restored.path == destination
    database = Database(destination)
    try:
        assert LearnerStore(database).get_profile()["display_name"] == "Путь с символами"
    finally:
        database.close()


def test_database_backup_reports_directory_fsync_failure_after_publication(tmp_path, monkeypatch):
    import japanese_sensei.database as database_module

    source = tmp_path / "learner.sqlite"
    database = Database(source)
    database.initialize()
    destination = tmp_path / "snapshot.sqlite"
    original_fsync = database_module.os.fsync
    calls = 0

    def fail_directory_fsync(descriptor):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected directory fsync failure")
        original_fsync(descriptor)

    monkeypatch.setattr(database_module.os, "fsync", fail_directory_fsync)
    try:
        with pytest.raises(OSError, match="Backup was published at .*directory fsync failed"):
            database.backup_to(destination)
    finally:
        database.close()

    assert destination.is_file()
    connection = sqlite3.connect(destination)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        connection.close()


def test_backup_prunes_only_expired_sensei_backups(tmp_path):
    source = tmp_path / "learner.sqlite"
    Database(source).initialize()
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    expired = [backup_dir / f"learner_older_{index}.sqlite" for index in range(8)]
    unrelated = backup_dir / "manual-copy.sqlite"
    for item in expired:
        item.write_bytes(b"old")
    unrelated.write_bytes(b"keep")
    old_time = (datetime.now(UTC) - timedelta(days=60)).timestamp()
    for item in expired:
        os.utime(item, (old_time, old_time))

    result = create_learner_backup(source, backup_dir, keep_days=30)

    assert result is not None
    assert result.removed == 2
    assert sum(item.exists() for item in expired) == 6
    assert unrelated.read_bytes() == b"keep"


def test_backup_keeps_at_least_seven_recent_archives_after_long_offline_period(tmp_path):
    source = tmp_path / "learner.sqlite"
    Database(source).initialize()
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    old_time = (datetime.now(UTC) - timedelta(days=40)).timestamp()
    for index in range(9):
        archive = backup_dir / f"learner_old_{index}.sqlite"
        archive.write_bytes(b"backup")
        os.utime(archive, (old_time + index, old_time + index))

    create_learner_backup(source, backup_dir, keep_days=30)

    assert len(list(backup_dir.glob("learner_*.sqlite"))) == 7


def test_backup_retention_also_prunes_old_pre_migration_archives(tmp_path):
    source = tmp_path / "learner.sqlite"
    Database(source).initialize()
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    old_time = (datetime.now(UTC) - timedelta(days=60)).timestamp()
    archives = [tmp_path / f"learner.sqlite.pre-migration-v5-{index}.bak" for index in range(8)]
    for archive in archives:
        archive.write_bytes(b"old migration backup")
        os.utime(archive, (old_time, old_time))

    result = create_learner_backup(source, backup_dir, keep_days=30)

    assert result is not None
    assert result.removed == 2
    assert sum(archive.exists() for archive in archives) == 6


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


def test_restore_creates_a_safety_backup_and_restores_the_selected_snapshot(tmp_path):
    source = tmp_path / "source.sqlite"
    source_db = Database(source)
    source_learner = LearnerStore(source_db)
    source_learner.update_profile(display_name="Из резервной копии")
    source_learner.close()
    snapshot = create_learner_backup(source, tmp_path / "snapshots")
    assert snapshot is not None

    destination = tmp_path / "data" / "learner.sqlite"
    current_db = Database(destination)
    current_learner = LearnerStore(current_db)
    current_learner.update_profile(display_name="Текущая база")
    current_learner.close()

    result = restore_learner_backup(snapshot.path, destination, tmp_path / "backups")

    assert result.path == destination
    assert result.safety_backup is not None and result.safety_backup.is_file()
    safety = sqlite3.connect(result.safety_backup)
    try:
        assert (
            safety.execute("SELECT display_name FROM student_profile").fetchone()[0]
            == "Текущая база"
        )
    finally:
        safety.close()
    restored = sqlite3.connect(destination)
    try:
        assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (
            restored.execute("SELECT display_name FROM student_profile").fetchone()[0]
            == "Из резервной копии"
        )
        assert restored.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 12
    finally:
        restored.close()


def test_restore_rejects_invalid_backup_without_touching_destination(tmp_path):
    source = tmp_path / "corrupt.sqlite"
    source.write_bytes(b"not a sqlite database")
    destination = tmp_path / "learner.sqlite"
    database = Database(destination)
    database.initialize()
    database.close()

    with pytest.raises(sqlite3.DatabaseError):
        restore_learner_backup(source, destination, tmp_path / "backups")

    connection = sqlite3.connect(destination)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 12
    finally:
        connection.close()


def test_backup_rejects_database_with_foreign_key_violations(tmp_path):
    source = tmp_path / "learner.sqlite"
    database = Database(source)
    database.initialize()
    database.close()

    # SQLite's integrity_check does not report foreign-key violations.
    connection = sqlite3.connect(source)
    try:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute(
            "INSERT INTO mistakes(attempt_id, tag, detail) VALUES (999, 'unclassified', '')"
        )
        connection.commit()
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        connection.close()

    with pytest.raises(sqlite3.DatabaseError, match="foreign-key check failed"):
        create_learner_backup(source, tmp_path / "backups")

    assert not list((tmp_path / "backups").glob("learner_*.sqlite"))


def test_restore_refuses_live_destination_wal_and_preserves_safety_backup(tmp_path):
    source = tmp_path / "source.sqlite"
    source_database = Database(source)
    source_database.initialize()
    LearnerStore(source_database).update_profile(display_name="Из снимка")
    source_database.close()
    snapshot = create_learner_backup(source, tmp_path / "snapshots")
    assert snapshot is not None

    destination = tmp_path / "learner.sqlite"
    live_database = Database(destination)
    live_learner = LearnerStore(live_database)
    live_learner.update_profile(display_name="Текущая база")
    live_learner.add_memory_note(
        category="observation", title="Live WAL", content="Не терять при отказе restore"
    )
    assert Path(f"{destination}-wal").is_file()
    assert Path(f"{destination}-shm").is_file()

    with pytest.raises(sqlite3.OperationalError, match="active SQLite sidecars"):
        restore_learner_backup(snapshot.path, destination, tmp_path / "backups")

    safety_backups = list((tmp_path / "backups").glob("learner_pre_restore_*.sqlite"))
    assert len(safety_backups) == 1
    safety = sqlite3.connect(safety_backups[0])
    try:
        assert safety.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (
            safety.execute("SELECT display_name FROM student_profile WHERE id = 1").fetchone()[0]
            == "Текущая база"
        )
        assert (
            safety.execute("SELECT content FROM memory_notes WHERE title = 'Live WAL'").fetchone()[
                0
            ]
            == "Не терять при отказе restore"
        )
    finally:
        safety.close()

    live_learner.close()
    restored = restore_learner_backup(snapshot.path, destination, tmp_path / "backups")
    assert restored.path == destination
    connection = sqlite3.connect(destination)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            connection.execute("SELECT display_name FROM student_profile WHERE id = 1").fetchone()[
                0
            ]
            == "Из снимка"
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM memory_notes WHERE title = 'Live WAL'"
            ).fetchone()[0]
            == 0
        )
    finally:
        connection.close()


def test_restore_refuses_orphaned_destination_sidecars_without_main_database(tmp_path):
    source = tmp_path / "source.sqlite"
    source_database = Database(source)
    source_database.initialize()
    source_database.close()
    snapshot = create_learner_backup(source, tmp_path / "snapshots")
    assert snapshot is not None

    destination = tmp_path / "missing-main.sqlite"
    Path(f"{destination}-wal").write_bytes(b"orphaned wal")
    Path(f"{destination}-shm").write_bytes(b"orphaned shm")

    with pytest.raises(sqlite3.OperationalError, match="active SQLite sidecars"):
        restore_learner_backup(snapshot.path, destination, tmp_path / "backups")

    assert not destination.exists()
    assert Path(f"{destination}-wal").read_bytes() == b"orphaned wal"
    assert Path(f"{destination}-shm").read_bytes() == b"orphaned shm"


def test_restore_keyboard_interrupt_preserves_destination_and_cleans_restore_temp(
    tmp_path, monkeypatch
):
    import japanese_sensei.backup as backup_module

    source = tmp_path / "source.sqlite"
    source_database = Database(source)
    LearnerStore(source_database).update_profile(display_name="Из снимка")
    source_database.close()
    snapshot = create_learner_backup(source, tmp_path / "snapshots")
    assert snapshot is not None

    destination = tmp_path / "learner.sqlite"
    current_database = Database(destination)
    LearnerStore(current_database).update_profile(display_name="Текущая база")
    current_database.close()
    before = destination.read_bytes()

    def interrupt_replace(_source, _destination):
        raise KeyboardInterrupt

    monkeypatch.setattr(backup_module.os, "replace", interrupt_replace)
    with pytest.raises(KeyboardInterrupt):
        restore_learner_backup(snapshot.path, destination, tmp_path / "backups")

    assert destination.read_bytes() == before
    assert not list(tmp_path.glob(".learner.sqlite.*.restore"))
    assert len(list((tmp_path / "backups").glob("learner_pre_restore_*.sqlite"))) == 1


def test_restore_keyboard_interrupt_during_sqlite_copy_cleans_temp_and_closes_connections(
    tmp_path, monkeypatch
):
    import japanese_sensei.backup as backup_module

    source = tmp_path / "source.sqlite"
    source_database = Database(source)
    source_database.initialize()
    source_database.close()
    destination = tmp_path / "learner.sqlite"
    original_connect = sqlite3.connect
    calls = 0
    closed: list[bool] = []

    class InterruptingSource:
        def __init__(self, connection):
            self.connection = connection

        def backup(self, _target):
            raise KeyboardInterrupt

        def close(self):
            self.connection.close()
            closed.append(True)

    def interrupt_copy_connection(*args, **kwargs):
        nonlocal calls
        calls += 1
        connection = original_connect(*args, **kwargs)
        return InterruptingSource(connection) if calls == 2 else connection

    monkeypatch.setattr(backup_module.sqlite3, "connect", interrupt_copy_connection)
    with pytest.raises(KeyboardInterrupt):
        restore_learner_backup(source, destination, tmp_path / "backups")

    assert closed == [True]
    assert not destination.exists()
    assert not list(tmp_path.glob(".learner.sqlite.*.restore"))


def test_restore_reports_directory_fsync_failure_after_replacement(tmp_path, monkeypatch):
    import japanese_sensei.backup as backup_module

    source = tmp_path / "source.sqlite"
    source_database = Database(source)
    LearnerStore(source_database).update_profile(display_name="Из снимка")
    source_database.close()
    snapshot = create_learner_backup(source, tmp_path / "snapshots")
    assert snapshot is not None

    destination = tmp_path / "learner.sqlite"
    current_database = Database(destination)
    LearnerStore(current_database).update_profile(display_name="Текущая база")
    current_database.close()
    original_fsync = backup_module.os.fsync
    calls = 0

    def fail_restore_directory_fsync(descriptor):
        nonlocal calls
        calls += 1
        if calls == 4:
            raise OSError("injected restore directory fsync failure")
        original_fsync(descriptor)

    monkeypatch.setattr(backup_module.os, "fsync", fail_restore_directory_fsync)
    with pytest.raises(OSError, match="Restore was published .*directory fsync failed"):
        restore_learner_backup(snapshot.path, destination, tmp_path / "backups")

    restored_database = Database(destination)
    try:
        assert LearnerStore(restored_database).get_profile()["display_name"] == "Из снимка"
    finally:
        restored_database.close()
    assert len(list((tmp_path / "backups").glob("learner_pre_restore_*.sqlite"))) == 1


def test_restore_cli_requires_explicit_confirmation_and_reports_safety_backup(tmp_path):
    source = tmp_path / "source.sqlite"
    source_database = Database(source)
    source_database.initialize()
    source_database.close()
    snapshot = create_learner_backup(source, tmp_path / "snapshots")
    assert snapshot is not None
    destination = tmp_path / "learner.sqlite"
    destination_database = Database(destination)
    destination_database.initialize()
    destination_database.close()
    output: list[str] = []

    exit_code = main(
        [
            "restore",
            "--from",
            str(snapshot.path),
            "--learner-db",
            str(destination),
            "--backup-dir",
            str(tmp_path / "backups"),
            "--yes",
        ],
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("Текущая база сохранена:" in line for line in output)
    assert any("База восстановлена:" in line for line in output)


def test_backup_and_restore_cli_report_keyboard_interrupt_without_traceback(tmp_path, monkeypatch):
    import japanese_sensei.cli as cli

    monkeypatch.setattr(
        cli,
        "create_learner_backup",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    backup_output: list[str] = []
    assert (
        main(
            ["backup", "--learner-db", str(tmp_path / "learner.sqlite")],
            output_fn=backup_output.append,
        )
        == 130
    )
    assert backup_output == ["Резервное копирование прервано. Повторный запуск безопасен."]

    monkeypatch.setattr(
        cli,
        "restore_learner_backup",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    restore_output: list[str] = []
    assert (
        main(
            [
                "restore",
                "--from",
                str(tmp_path / "snapshot.sqlite"),
                "--learner-db",
                str(tmp_path / "learner.sqlite"),
                "--yes",
            ],
            output_fn=restore_output.append,
        )
        == 130
    )
    assert restore_output == [
        "Восстановление прервано. Проверьте состояние базы и сохранённую safety-копию."
    ]
