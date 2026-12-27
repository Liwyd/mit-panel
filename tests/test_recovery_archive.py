import json
import sqlite3
import zipfile

import pytest
from backend.utils.recovery_archive import (
    DATABASE_NAME,
    MANIFEST_NAME,
    _gpg_transform,
    allowed_member,
    create_recovery_archive,
    extract_recovery_archive,
)


PASSWORD = "a long recovery passphrase"


def make_database(path):
    connection = sqlite3.connect(path)
    connection.executescript(
        "PRAGMA journal_mode=WAL;"
        "CREATE TABLE admins (id INTEGER PRIMARY KEY);"
        "CREATE TABLE alembic_version (version_num TEXT);"
        "INSERT INTO alembic_version VALUES ('test-schema');"
        "INSERT INTO admins VALUES (1);"
    )
    connection.commit()
    return connection


def test_round_trip_includes_committed_wal_and_private_files(tmp_path):
    database = tmp_path / "live.db"
    connection = make_database(database)
    try:
        secret = tmp_path / "env"
        secret.write_text("SECRET=private")
        archive = tmp_path / "backup.age"
        manifest = create_recovery_archive(PASSWORD, database, {"panel/.env": secret}, archive)
        assert b"SECRET=private" not in archive.read_bytes()
        destination = tmp_path / "restored"
        assert extract_recovery_archive(archive, PASSWORD, destination) == manifest
        assert (destination / "panel/.env").read_text() == "SECRET=private"
        assert (destination / "panel/.env").stat().st_mode & 0o077 == 0
        with sqlite3.connect(destination / DATABASE_NAME) as restored:
            assert restored.execute("SELECT id FROM admins").fetchall() == [(1,)]
        with pytest.raises(ValueError, match="empty directory"):
            extract_recovery_archive(archive, PASSWORD, destination)
        with pytest.raises(Exception):
            extract_recovery_archive(archive, "an incorrect passphrase", tmp_path / "wrong")
        assert not (tmp_path / "wrong").exists()
    finally:
        connection.close()


def test_plain_zip_recovery_round_trip_needs_no_password(tmp_path):
    database = tmp_path / "live.db"
    connection = make_database(database)
    try:
        secret = tmp_path / "env"
        secret.write_text("SECRET=private")
        archive = tmp_path / "backup.zip"
        manifest = create_recovery_archive(None, database, {"panel/.env": secret}, archive)
        assert archive.read_bytes().startswith(b"PK")
        with zipfile.ZipFile(archive) as zipped:
            member = zipped.getinfo("panel/.env")
            assert member.compress_type == zipfile.ZIP_DEFLATED
            assert zipped.read(member) == b"SECRET=private"
        destination = tmp_path / "restored"
        assert extract_recovery_archive(archive, None, destination) == manifest
        assert (destination / "panel/.env").read_text() == "SECRET=private"
        with sqlite3.connect(destination / DATABASE_NAME) as restored:
            assert restored.execute("SELECT id FROM admins").fetchall() == [(1,)]
    finally:
        connection.close()


def test_archive_creation_uses_snapshot_integrity_result_once(tmp_path, monkeypatch):
    import backend.utils.recovery_archive as recovery

    database = tmp_path / "live.db"
    connection = make_database(database)
    calls = []
    original = recovery._database_schema

    def observe_schema(path, *, check_integrity=True):
        calls.append(check_integrity)
        return original(path, check_integrity=check_integrity)

    monkeypatch.setattr(recovery, "_database_schema", observe_schema)
    try:
        create_recovery_archive(None, database, {}, tmp_path / "backup.zip")
        assert calls == [False]
    finally:
        connection.close()


@pytest.mark.parametrize("name", [
    "../panel/.env",
    "panel/data/../.env",
    "/panel/.env",
    "panel/data/mitpanel.db-wal",
    "host/nginx/conf.d/other.conf",
    "host/letsencrypt/../../etc/passwd",
    "panel/data/bot_media/evil\\file",
])
def test_reject_unsafe_members(name):
    assert not allowed_member(name)


def test_reject_malicious_archive_before_publishing(tmp_path):
    payload = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr(MANIFEST_NAME, json.dumps({"format": 1, "files": {}}))
        archive.writestr("../escape", "bad")
    encrypted = tmp_path / "unsafe.gpg"
    _gpg_transform(payload, encrypted, PASSWORD, decrypt=False)
    with pytest.raises(ValueError, match="Unsupported recovery file path"):
        extract_recovery_archive(encrypted, PASSWORD, tmp_path / "restore")
    assert not (tmp_path / "restore").exists()
    assert not (tmp_path / "escape").exists()


def test_create_rejects_symlink_and_short_password(tmp_path):
    database = tmp_path / "live.db"
    connection = make_database(database)
    try:
        source = tmp_path / "secret"
        source.write_text("secret")
        link = tmp_path / "link"
        link.symlink_to(source)
        output = tmp_path / "backup.age"
        with pytest.raises(OSError):
            create_recovery_archive(PASSWORD, database, {"panel/.env": link}, output)
        with pytest.raises(ValueError, match="passphrase"):
            create_recovery_archive("short", database, {}, output)
        assert not output.exists()
    finally:
        connection.close()


def test_rejects_modified_encrypted_payload(tmp_path):
    source = tmp_path / "source"
    source.write_bytes(b"private recovery data" * 2000)
    encrypted = tmp_path / "encrypted.gpg"
    _gpg_transform(source, encrypted, PASSWORD, decrypt=False)
    data = bytearray(encrypted.read_bytes())
    data[-10] ^= 1
    encrypted.write_bytes(data)
    with pytest.raises(ValueError, match="decryption failed"):
        _gpg_transform(encrypted, tmp_path / "decrypted", PASSWORD, decrypt=True)


@pytest.mark.parametrize("password", ["long password\nextra", "long password\0extra"])
def test_rejects_unsafe_passphrase(password, tmp_path):
    with pytest.raises(ValueError, match="passphrase"):
        _gpg_transform(tmp_path / "source", tmp_path / "target", password, decrypt=False)
