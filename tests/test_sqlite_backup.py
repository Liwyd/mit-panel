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


def test_snapshot_preserves_implicit_rowids_schema_and_all_rows(tmp_path):
    db_path = tmp_path / "rowids.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE implicit(value TEXT NOT NULL)")
        conn.executemany("INSERT INTO implicit(rowid, value) VALUES (?, ?)", [(7, "a"), (91, "b")])
        conn.execute("DELETE FROM implicit WHERE rowid=7")
        conn.execute("CREATE TABLE keyed(key TEXT PRIMARY KEY, value BLOB) WITHOUT ROWID")
        conn.execute("INSERT INTO keyed VALUES ('k', X'00FF')")
        conn.execute("CREATE INDEX implicit_value_idx ON implicit(value)")
        conn.execute("CREATE TRIGGER implicit_audit AFTER INSERT ON implicit BEGIN SELECT 1; END")
    snapshot_path = backup.create_consistent_sqlite_backup(str(db_path))
    try:
        with sqlite3.connect(db_path) as source, sqlite3.connect(snapshot_path) as snapshot:
            assert source.execute("SELECT rowid, value FROM implicit ORDER BY rowid").fetchall() == snapshot.execute(
                "SELECT rowid, value FROM implicit ORDER BY rowid"
            ).fetchall() == [(91, "b")]
            assert source.execute("SELECT * FROM keyed").fetchall() == snapshot.execute(
                "SELECT * FROM keyed"
            ).fetchall() == [("k", b"\x00\xff")]
            assert source.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name").fetchall() == snapshot.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
            ).fetchall()
            assert snapshot.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        os.unlink(snapshot_path)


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
    monkeypatch.setattr(telegram, "DB_PATH", str(tmp_path / "live.db"))
    return {"telegram_bot_token": "synthetic-token", "telegram_chat_id": "synthetic-chat"}


def test_sender_creates_plain_zip_and_does_not_upload_raw_db(tmp_path, monkeypatch):
    settings = recovery_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(telegram, "_create_archive", lambda output: output.write_bytes(b"zip content"))
    monkeypatch.setattr(telegram, "_deliver_archive", _successful_delivery)
    result = asyncio.run(telegram.send_backup_to_telegram(settings))
    assert result[0]
    assert (telegram._backup_dir() / "latest.zip").read_bytes() == b"zip content"


async def _successful_delivery(*_):
    return True, "sent"


def test_sender_preserves_plain_backup_on_upload_failure(tmp_path, monkeypatch):
    settings = recovery_fixture(tmp_path, monkeypatch)
    encrypted = b"verified encrypted example"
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
    assert (telegram._backup_dir() / "latest.zip").read_bytes() == encrypted
    assert telegram.backup_status()["last_created_at"]
    assert not telegram.backup_status().get("last_sent_at")


def test_sender_attempts_large_upload_and_sends_each_new_milestone(tmp_path, monkeypatch):
    settings = recovery_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(telegram, "UPLOAD_LIMIT", 8)
    monkeypatch.setattr(telegram, "_create_archive", lambda output: output.write_bytes(b"oversized"))
    monkeypatch.setattr(telegram, "MILESTONE_BYTES", 3)
    deliveries = []

    async def deliver(*args):
        deliveries.append("upload")
        return True, "sent"

    monkeypatch.setattr(telegram, "_deliver_archive", deliver)
    alerts = []

    async def notify(_token, _chat_id, size_bytes=None):
        alerts.append(size_bytes)
        return True

    monkeypatch.setattr(telegram, "_notify_oversized", notify)
    result = asyncio.run(telegram.send_backup_to_telegram(settings))
    assert result[0]
    assert alerts == [3, 6, 9]
    assert deliveries == ["upload"]
    assert telegram.backup_status()["last_size_milestone_alerted"] == 9


def test_large_upload_falls_back_to_bot_api_when_mtproto_fails(tmp_path, monkeypatch):
    settings = recovery_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(telegram, "UPLOAD_LIMIT", 1)
    monkeypatch.setattr(telegram, "BOT_API_PART_BYTES", 2)
    monkeypatch.setattr(telegram, "_create_archive", lambda output: output.write_bytes(b"large"))
    calls = []

    def mtproto(*_):
        calls.append("mtproto")
        raise RuntimeError("synthetic MTProto failure")

    async def bot_api(_token, _chat_id, path, _stamp, *, file_name=None, caption=None):
        calls.append((file_name, path.read_bytes(), caption))
        return True, "sent"

    monkeypatch.setattr(telegram, "_send_archive_mtproto_in_worker", mtproto)
    monkeypatch.setattr(telegram, "_send_archive", bot_api)
    result = asyncio.run(telegram.send_backup_to_telegram(settings))
    assert result[0]
    assert calls[0] == "mtproto"
    assert b"".join(part[1] for part in calls[1:]) == b"large"
    assert [part[0].rsplit(".part", 1)[-1] for part in calls[1:]] == ["0001", "0002", "0003"]
    assert all(part[0].startswith("mitpanel-recovery-") and part[0].endswith(".zip.part" + part[0][-4:]) for part in calls[1:])
    assert [part[2].rsplit(" ", 1)[-1] for part in calls[1:]] == ["1/3", "2/3", "3/3"]


def test_bot_api_part_failure_stops_without_claiming_success(tmp_path, monkeypatch):
    settings = recovery_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(telegram, "UPLOAD_LIMIT", 1)
    monkeypatch.setattr(telegram, "BOT_API_PART_BYTES", 2)
    monkeypatch.setattr(telegram, "_create_archive", lambda output: output.write_bytes(b"large"))

    def mtproto(*_):
        raise RuntimeError("synthetic MTProto failure")

    calls = []

    async def fail_second(_token, _chat_id, path, _stamp, **_kwargs):
        calls.append(path.read_bytes())
        return len(calls) < 2, "sent" if len(calls) < 2 else "failed"

    monkeypatch.setattr(telegram, "_send_archive_mtproto_in_worker", mtproto)
    monkeypatch.setattr(telegram, "_send_archive", fail_second)
    result = asyncio.run(telegram.send_backup_to_telegram(settings))
    assert not result[0]
    assert calls == [b"la", b"rg"]


def test_mtproto_upload_uses_uploaded_document_and_private_persistent_session(tmp_path, monkeypatch):
    import telethon

    credentials = tmp_path / ".telegram-api.json"
    credentials.write_text('{"api_id": 123, "api_hash": "private-hash"}')
    credentials.chmod(0o600)
    monkeypatch.setattr(telegram, "TELEGRAM_API_CREDENTIALS", credentials)
    monkeypatch.setattr(telegram, "DB_PATH", str(tmp_path / "live.db"))
    path = tmp_path / "backup.zip"
    path.write_bytes(b"zip")
    seen = {}

    class FakeClient:
        def __init__(self, session, api_id, api_hash, **kwargs):
            seen.update(session=session, api_id=api_id, api_hash=api_hash, options=kwargs)

        async def start(self, *, bot_token):
            seen["token"] = bot_token

        async def upload_file(self, file, *, file_name):
            seen["upload"] = (file, file_name)
            return "uploaded-document"

        async def send_file(self, target, uploaded, **kwargs):
            seen["send"] = (target, uploaded, kwargs)

        async def disconnect(self):
            seen["disconnected"] = True

    monkeypatch.setattr(telethon, "TelegramClient", FakeClient)
    result = asyncio.run(telegram._send_archive_mtproto("secret-token", "24680", path, "stamp"))
    assert result[0]
    assert seen["options"] == {"receive_updates": False}
    assert seen["upload"] == (str(path), "mitpanel-recovery-stamp.zip")
    assert seen["send"][1] == "uploaded-document"
    assert seen["send"][0].user_id == 24680
    assert seen["session"].endswith("telegram-" + telegram.hashlib.sha256(b"secret-token").hexdigest()[:16])
    assert seen["disconnected"]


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
    assert backup_due(
        settings,
        {"oversized": True, "last_attempt_at": 19_000, "last_sent_at": 10_000},
        20_000,
    )
