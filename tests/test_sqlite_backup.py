import asyncio
import os
import sqlite3
import threading

import pytest

from backend.utils import backup, telegram


def test_online_backup_is_consistent_during_uncommitted_wal_write(tmp_path):
    db_path = tmp_path / "live.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE items (value TEXT NOT NULL)")
        conn.execute("INSERT INTO items VALUES ('committed-before')")

    write_started = threading.Event()
    allow_commit = threading.Event()

    def hold_uncommitted_write():
        with sqlite3.connect(db_path, timeout=5) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("INSERT INTO items VALUES ('not-yet-committed')")
            write_started.set()
            assert allow_commit.wait(timeout=5)

    writer = threading.Thread(target=hold_uncommitted_write)
    writer.start()
    assert write_started.wait(timeout=5)
    snapshot_path = backup.create_consistent_sqlite_backup(str(db_path))
    try:
        assert os.stat(snapshot_path).st_mode & 0o777 == 0o600
        with sqlite3.connect(snapshot_path) as snapshot:
            assert snapshot.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert snapshot.execute("SELECT value FROM items").fetchall() == [("committed-before",)]
    finally:
        os.unlink(snapshot_path)
        allow_commit.set()
        writer.join(timeout=5)

    assert not writer.is_alive()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT count(*) FROM items").fetchone()[0] == 2


def test_legacy_named_backup_uses_consistent_snapshot(tmp_path):
    db_path = tmp_path / "live.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE items (value TEXT NOT NULL)")
        conn.execute("INSERT INTO items VALUES ('committed')")

    with sqlite3.connect(db_path) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO items VALUES ('also-committed')")

    named_backup = backup.create_backup(str(db_path))
    try:
        assert named_backup == str(tmp_path / "backup-live.db")
        assert os.stat(named_backup).st_mode & 0o777 == 0o600
        with sqlite3.connect(named_backup) as snapshot:
            assert snapshot.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert snapshot.execute("SELECT count(*) FROM items").fetchone()[0] == 2
    finally:
        os.unlink(named_backup)


def test_superadmin_download_streams_snapshot_and_cleans_it(tmp_path, monkeypatch):
    from backend.api.superadmin import routers

    db_path = tmp_path / "live.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE items (value TEXT NOT NULL)")
        conn.execute("INSERT INTO items VALUES ('committed')")

    write_started = threading.Event()
    allow_commit = threading.Event()

    def hold_uncommitted_write():
        with sqlite3.connect(db_path, timeout=5) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("INSERT INTO items VALUES ('not-yet-committed')")
            write_started.set()
            assert allow_commit.wait(timeout=5)

    writer = threading.Thread(target=hold_uncommitted_write)
    writer.start()
    assert write_started.wait(timeout=5)
    monkeypatch.setattr(routers, "SUPERADMIN_DB_PATH", str(db_path))

    response = asyncio.run(routers.download_backup({"role": "superadmin"}))
    try:
        assert response.filename == "mitpanel.db"
        snapshot_path = response.path
        assert snapshot_path != str(db_path)
        assert os.stat(snapshot_path).st_mode & 0o777 == 0o600
        with sqlite3.connect(snapshot_path) as snapshot:
            assert snapshot.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert snapshot.execute("SELECT value FROM items").fetchall() == [
                ("committed",)
            ]
        asyncio.run(response.background())
        assert not os.path.exists(snapshot_path)
    finally:
        allow_commit.set()
        writer.join(timeout=5)

    assert not writer.is_alive()


def test_invalid_database_removes_partial_temporary_snapshot(tmp_path, monkeypatch):
    db_path = tmp_path / "corrupt.db"
    db_path.write_bytes(b"not a sqlite database")
    monkeypatch.setattr(backup.tempfile, "tempdir", str(tmp_path))

    with pytest.raises(sqlite3.DatabaseError):
        backup.create_consistent_sqlite_backup(str(db_path))

    assert list(tmp_path.glob("mitpanel-backup-*.db")) == []


def test_sender_does_not_upload_corrupt_database(tmp_path, monkeypatch):
    db_path = tmp_path / "corrupt.db"
    db_path.write_bytes(b"not a sqlite database")
    monkeypatch.setattr(telegram, "DB_PATH", str(db_path))

    class NeverSend:
        def __init__(self, *args, **kwargs):
            pytest.fail("corrupt database must not be sent")

    monkeypatch.setattr(telegram.httpx, "AsyncClient", NeverSend)
    monkeypatch.setattr(backup.tempfile, "tempdir", str(tmp_path))
    result = asyncio.run(telegram.send_backup_to_telegram({
        "telegram_bot_token": "synthetic-token",
        "telegram_chat_id": "synthetic-chat",
    }))

    assert result == (False, "Failed to create or send backup")
    assert list(tmp_path.glob("mitpanel-backup-*.db")) == []


def test_sender_removes_snapshot_when_upload_fails(tmp_path, monkeypatch):
    live_path = tmp_path / "live.db"
    live_path.touch()
    snapshot = tmp_path / "mitpanel-backup-test.db"
    snapshot.write_bytes(b"synthetic verified snapshot")
    monkeypatch.setattr(telegram, "DB_PATH", str(live_path))
    monkeypatch.setattr(telegram, "create_consistent_sqlite_backup", lambda _path: str(snapshot))

    class FailingClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise RuntimeError("synthetic network failure")

    monkeypatch.setattr(telegram.httpx, "AsyncClient", FailingClient)
    result = asyncio.run(telegram.send_backup_to_telegram({
        "telegram_bot_token": "synthetic-token",
        "telegram_chat_id": "synthetic-chat",
    }))

    assert result == (False, "Failed to create or send backup")
    assert not snapshot.exists()
