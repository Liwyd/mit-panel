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


def test_zip_integrity_and_download_cleanup(tmp_path, monkeypatch):
    import hashlib
    import json
    import zipfile
    from backend.api.superadmin import routers

    db_path = tmp_path / "live.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE example (id integer)")
    monkeypatch.setattr(routers, "SUPERADMIN_DB_PATH", str(db_path))
    response = asyncio.run(routers.download_backup({"role": "superadmin"}, "zip"))
    try:
        with zipfile.ZipFile(response.path) as archive:
            assert sorted(archive.namelist()) == ["manifest.json", "mitpanel.db"]
            manifest = json.loads(archive.read("manifest.json"))
            raw = archive.read("mitpanel.db")
        assert manifest["size"] == len(raw)
        assert manifest["sha256"] == hashlib.sha256(raw).hexdigest()
        assert response.media_type == "application/zip"
    finally:
        asyncio.run(response.background())
    assert not os.path.exists(response.path)


def recovery_fixture(tmp_path, monkeypatch):
    secret = tmp_path / "secret"
    secret.write_text("test recovery passphrase")
    monkeypatch.setattr(telegram, "DB_PATH", str(tmp_path / "live.db"))
    monkeypatch.setattr(telegram, "RECOVERY_PASSPHRASE", secret)
    return {"telegram_bot_token": "synthetic-token", "telegram_chat_id": "synthetic-chat"}


def test_sender_requires_passphrase_and_does_not_upload_raw_db(tmp_path, monkeypatch):
    settings = recovery_fixture(tmp_path, monkeypatch)
    telegram.RECOVERY_PASSPHRASE.unlink()

    async def never_send(*_):
        pytest.fail("unencrypted recovery backup must not be sent")

    monkeypatch.setattr(telegram, "_send_archive", never_send)
    result = asyncio.run(telegram.send_backup_to_telegram(settings))
    assert not result[0]
    assert "passphrase" in result[1]
    assert not (telegram._backup_dir() / "latest.age").exists()


def test_sender_preserves_encrypted_fallback_on_upload_failure(tmp_path, monkeypatch):
    settings = recovery_fixture(tmp_path, monkeypatch)
    encrypted = b"age-encryption.org/v1\nexample"
    monkeypatch.setattr(telegram, "_create_archive", lambda output: output.write_bytes(encrypted))

    class FailingClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise telegram.httpx.ConnectError("synthetic network failure")

    monkeypatch.setattr(telegram.httpx, "AsyncClient", FailingClient)
    result = asyncio.run(telegram.send_backup_to_telegram(settings))
    assert not result[0]
    assert "saved on this server" in result[1]
    assert (telegram._backup_dir() / "latest.age").read_bytes() == encrypted
    assert telegram.backup_status()["last_created_at"]
    assert not telegram.backup_status().get("last_sent_at")


def test_sender_refuses_oversized_archive_before_upload(tmp_path, monkeypatch):
    settings = recovery_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(telegram, "UPLOAD_LIMIT", 8)
    monkeypatch.setattr(telegram, "_create_archive", lambda output: output.write_bytes(b"oversized"))

    class NeverSend:
        def __init__(self, *args, **kwargs):
            pytest.fail("oversized archive must not be uploaded")

    monkeypatch.setattr(telegram.httpx, "AsyncClient", NeverSend)
    alerts = []

    async def notify(*_):
        alerts.append("oversized")

    monkeypatch.setattr(telegram, "_notify_oversized", notify)
    result = asyncio.run(telegram.send_backup_to_telegram(settings))
    assert not result[0]
    assert "upload limit" in result[1]
    asyncio.run(telegram.send_backup_to_telegram(settings))
    assert alerts == ["oversized"]


def test_scheduler_keeps_retry_and_success_history_across_restart():
    from backend.services.backup_scheduler import backup_due

    settings = {
        "backup_enabled": True, "telegram_bot_token": "configured",
        "telegram_chat_id": "configured", "backup_interval_hours": 1,
    }
    assert backup_due(settings, {}, 10_000)
    assert not backup_due(settings, {"last_attempt_at": 9_900}, 10_000)
    assert not backup_due(settings, {"last_sent_at": 9_000}, 10_000)
    assert backup_due(settings, {"last_sent_at": 6_000}, 10_000)
