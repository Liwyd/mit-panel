import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from scripts.recovery_install import (
    check_environment, configure_scheduled_backups, prepare, stage_database,
)


def make_database(path):
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE admins (id INTEGER PRIMARY KEY)")
        db.execute("CREATE TABLE alembic_version (version_num TEXT)")
        db.execute("INSERT INTO alembic_version VALUES ('test')")


def test_legacy_database_and_fresh_prepare(tmp_path):
    database = tmp_path / "backup.db"
    make_database(database)
    extracted = tmp_path / "extracted"
    stage_database(database, extracted)
    repository = tmp_path / "repo"
    (repository / "data").mkdir(parents=True)
    prepare(extracted, repository)
    assert (repository / "data/mitpanel.db").read_bytes() == database.read_bytes()
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        prepare(extracted, repository)


def test_zip_requires_matching_manifest(tmp_path):
    database = tmp_path / "backup.db"
    make_database(database)
    contents = database.read_bytes()
    manifest = {
        "format": "mit-panel-db", "version": 1, "size": len(contents),
        "sha256": hashlib.sha256(contents).hexdigest(),
    }
    archive = tmp_path / "backup.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr("manifest.json", json.dumps(manifest))
        zipped.writestr("mitpanel.db", contents)
    stage_database(archive, tmp_path / "valid")
    manifest["sha256"] = "0" * 64
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr("manifest.json", json.dumps(manifest))
        zipped.writestr("mitpanel.db", contents)
    with pytest.raises(ValueError, match="checksum"):
        stage_database(archive, tmp_path / "invalid")


def test_zip_rejects_extra_paths(tmp_path):
    archive = tmp_path / "backup.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("../.env", "invalid")
    with pytest.raises(ValueError, match="Unexpected"):
        stage_database(archive, tmp_path / "staged")


def test_environment_rejects_injected_variables(tmp_path):
    environment = tmp_path / ".env"
    environment.write_text("ADMIN_USERNAME=admin\nADMIN_PASSWORD=secret\nJWT_SECRET_KEY=secret\nLD_PRELOAD=/tmp/file\n")
    with pytest.raises(ValueError, match="unsupported"):
        check_environment(environment)
    environment.write_text("ADMIN_USERNAME=admin\nADMIN_PASSWORD=secret\nJWT_SECRET_KEY=secret\nPORT=4000\n")
    assert check_environment(environment)["PORT"] == "4000"


def test_missing_tls_rejects_full_import(tmp_path):
    database = tmp_path / "backup.db"
    make_database(database)
    extracted = tmp_path / "extracted"
    stage_database(database, extracted)
    (extracted / "panel/.env").write_text(
        "ADMIN_USERNAME=admin\nADMIN_PASSWORD=secret\nJWT_SECRET_KEY=secret\n"
        "SSL_KEYFILE=/etc/ssl/example/privkey.pem\n"
    )
    repository = tmp_path / "repo"
    (repository / "data").mkdir(parents=True)
    with pytest.raises(ValueError, match="Required TLS file"):
        prepare(extracted, repository)
    assert not (repository / "data/mitpanel.db").exists()


def test_scheduled_backups_require_configured_destination(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    settings = data / "settings.json"
    settings.write_text(json.dumps({"backup_enabled": True, "other": "preserved"}))
    with pytest.raises(ValueError, match="Telegram backup destination"):
        configure_scheduled_backups(tmp_path, True)
    configure_scheduled_backups(tmp_path, False)
    assert json.loads(settings.read_text()) == {"backup_enabled": False, "other": "preserved"}
    settings.write_text(json.dumps({"telegram_bot_token": "token", "telegram_chat_id": "chat"}))
    configure_scheduled_backups(tmp_path, True)
    assert json.loads(settings.read_text())["backup_enabled"] is True


def test_plain_recovery_zip_import_needs_no_gpg_or_passphrase(tmp_path):
    from backend.utils.recovery_archive import create_recovery_archive

    database = tmp_path / "backup.db"
    make_database(database)
    archive = tmp_path / "backup.zip"
    create_recovery_archive(None, database, {}, archive)

    repository = tmp_path / "repo"
    (repository / "scripts").mkdir(parents=True)
    (repository / "backend/utils").mkdir(parents=True)
    (repository / "backend/__init__.py").write_text("raise RuntimeError('Application initialized')")
    root = Path(__file__).resolve().parents[1]
    shutil.copy(root / "scripts/recovery_install.py", repository / "scripts")
    shutil.copy(root / "backend/utils/recovery_archive.py", repository / "backend/utils")
    destination = tmp_path / "extracted"
    environment = {**os.environ, "PATH": str(tmp_path / "no-tools")}
    subprocess.run(
        [sys.executable, "-I", str(repository / "scripts/recovery_install.py"),
         "database", str(archive), str(destination)],
        env=environment, check=True,
    )
    assert (destination / "panel/data/mitpanel.db").is_file()


@pytest.mark.skipif(shutil.which("gpg") is None, reason="GnuPG is required")
def test_encrypted_import_does_not_initialize_the_panel(tmp_path):
    database = tmp_path / "backup.db"
    make_database(database)
    content = database.read_bytes()
    name = "panel/data/mitpanel.db"
    manifest = {
        "format": 1, "schema": "test",
        "files": {name: {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}},
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr(name, content)
        zipped.writestr("manifest.json", json.dumps(manifest))
    password = "a sufficiently long test passphrase"
    archive = tmp_path / "backup.gpg"
    plaintext = tmp_path / "backup.zip"
    plaintext.write_bytes(buffer.getvalue())
    secret = tmp_path / "passphrase"
    secret.write_text(password)
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    environment = {**os.environ, "GNUPGHOME": str(home)}
    subprocess.run(
        ["gpg", "--batch", "--yes", "--pinentry-mode", "loopback",
         "--passphrase-file", str(secret), "--cipher-algo", "AES256",
         "--output", str(archive), "--symmetric", str(plaintext)],
        env=environment, check=True, capture_output=True,
    )

    repository = tmp_path / "repo"
    (repository / "scripts").mkdir(parents=True)
    (repository / "backend/utils").mkdir(parents=True)
    (repository / "backend/__init__.py").write_text("raise RuntimeError('Application initialized')")
    root = Path(__file__).resolve().parents[1]
    shutil.copy(root / "scripts/recovery_install.py", repository / "scripts")
    shutil.copy(root / "backend/utils/recovery_archive.py", repository / "backend/utils")
    subprocess.run(
        [sys.executable, "-I", str(repository / "scripts/recovery_install.py"),
         "decrypt", str(archive), str(secret), str(tmp_path / "extracted")],
        env=environment, check=True,
    )
    assert (tmp_path / "extracted" / name).read_bytes() == content
