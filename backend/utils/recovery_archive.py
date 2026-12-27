"""Portable panel recovery archives.

New archives are plain ZIP files so they can be sent through Telegram without
an extra passphrase. Legacy OpenPGP archives remain readable.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import shutil
import stat
import subprocess
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

DATABASE_NAME = "panel/data/mitpanel.db"
MANIFEST_NAME = "manifest.json"
FORMAT_VERSION = 1
MAX_FILES = 20_000
MAX_ARCHIVE_BYTES = 4 * 1024**3
MAX_EXPANDED_BYTES = 4 * 1024**3
MAX_MANIFEST_BYTES = 8 * 1024**2
MAX_ENCRYPTED_BYTES = 128 * 1024**2
CHUNK_SIZE = 1024**2

_PANEL_FILES = {
    "panel/.env",
    "panel/docker-compose.yml",
    "panel/docker-compose.override.yml",
    "panel/data/settings.json",
    "panel/data/topup_config.json",
    "panel/data/logo",
    "panel/data/mit-autopay.apk",
    "panel/data/mit-autopay.json",
    "panel/data/mitseller-provision.crt",
    "panel/data/emoji-packs.json",
    "panel/data/shared-admin-ids.json",
}
_CERT_FILES = {"fullchain.pem", "privkey.pem"}
_DOMAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,252}\Z")
_LE_DIRS = {"accounts", "archive", "live", "renewal", "renewal-hooks"}


def _validate_password(password: str) -> bytes:
    if not isinstance(password, str) or len(password) < 12 or any(c in password for c in "\r\n\0"):
        raise ValueError("Recovery passphrase must contain at least 12 characters without line breaks")
    encoded = password.encode("utf-8")
    if len(encoded) > 1024:
        raise ValueError("Recovery passphrase is too long")
    return encoded + b"\n"


def _gpg_transform(source: Path, target: Path, password: str, *, decrypt: bool) -> None:
    """Stream through GnuPG with an isolated keyring and require integrity protection."""
    secret = _validate_password(password)
    with tempfile.TemporaryDirectory(prefix="mit-gpg-") as directory:
        home = Path(directory) / "home"
        home.mkdir(mode=0o700)
        command = [
            "gpg", "--no-options", "--homedir", str(home), "--no-tty", "--batch",
            "--yes", "--no-symkey-cache", "--pinentry-mode", "loopback",
            "--passphrase-fd", "0", "--status-fd", "1",
        ]
        if decrypt:
            command += ["--max-output", str(MAX_ENCRYPTED_BYTES), "--decrypt"]
        else:
            command += [
                "--s2k-mode", "3", "--s2k-digest-algo", "SHA256",
                "--s2k-cipher-algo", "AES256", "--s2k-count", "65011712",
                "--cipher-algo", "AES256", "--compress-algo", "none",
                "--force-mdc", "--set-filename", "", "--symmetric",
            ]
        command += ["--output", str(target.resolve()), "--", str(source.resolve())]
        try:
            result = subprocess.run(
                command, input=secret, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=180, check=False,
            )
            statuses = result.stdout.splitlines()
            if result.returncode != 0:
                raise ValueError("Recovery archive decryption failed" if decrypt else "Recovery encryption failed")
            if decrypt:
                if b"[GNUPG:] GOODMDC" not in statuses or b"[GNUPG:] DECRYPTION_OKAY" not in statuses:
                    raise ValueError("Recovery archive failed integrity verification")
                if not any(line.startswith(b"[GNUPG:] DECRYPTION_INFO 2 9 ") for line in statuses):
                    raise ValueError("Recovery archive uses an unsupported cipher")
            elif b"[GNUPG:] END_ENCRYPTION" not in statuses:
                raise ValueError("Recovery encryption did not complete")
        finally:
            # GnuPG may start an agent for loopback passphrase handling.
            try:
                subprocess.run(
                    ["gpgconf", "--homedir", str(home), "--kill", "gpg-agent"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass


def allowed_member(name: str) -> bool:
    """Recognize the portable paths we support. Never interpret paths as host paths."""
    if not isinstance(name, str) or not name or len(name) > 1024:
        return False
    if any(ord(char) < 32 or char in "\\:" for char in name):
        return False
    parts = name.split("/")
    if any(part in ("", ".", "..") or len(part.encode()) > 255 for part in parts):
        return False
    if name in _PANEL_FILES or name == DATABASE_NAME:
        return True
    if len(parts) >= 4 and parts[:2] == ["panel", "data"]:
        return parts[2] in {"bot_media", "banners", "reseller_logos"} and all(
            not part.startswith(".") for part in parts[3:]
        )
    if parts == ["host", "nginx", "conf.d", "mitpanel-tls.conf"]:
        return True
    if len(parts) == 3 and parts[:2] == ["host", "ssl"]:
        return parts[2] in _CERT_FILES
    if len(parts) == 4 and parts[:2] == ["host", "ssl"]:
        return bool(_DOMAIN.fullmatch(parts[2])) and parts[3] in _CERT_FILES
    if len(parts) == 5 and parts[:3] == ["host", "nginx", "ssl"]:
        return bool(_DOMAIN.fullmatch(parts[3])) and parts[4] in _CERT_FILES
    if parts == ["host", "acme", "account.conf"]:
        return True
    if len(parts) == 6 and parts[:5] == [
        "host", "acme", "ca", "acme-v02.api.letsencrypt.org", "directory",
    ]:
        return parts[5] in {"account.json", "account.key", "ca.conf"}
    if len(parts) == 4 and parts[:3] == ["host", "acme", "wunli.draking.ir_ecc"]:
        return parts[3] in {
            "wunli.draking.ir.conf", "wunli.draking.ir.cer",
            "wunli.draking.ir.key", "ca.cer", "fullchain.cer",
        }
    if len(parts) >= 4 and parts[:2] == ["host", "letsencrypt"]:
        return parts[2] in _LE_DIRS and all(
            not part.startswith(".") for part in parts[3:]
        )
    return False


def _copy_and_hash(source, destination, limit: int) -> dict:
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(CHUNK_SIZE):
        size += len(chunk)
        if size > limit:
            raise ValueError("Recovery archive exceeds the size limit")
        digest.update(chunk)
        destination.write(chunk)
    return {"size": size, "sha256": digest.hexdigest()}


def _database_schema(path: Path, *, check_integrity: bool = True):
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if check_integrity and db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Recovery database failed integrity validation")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"admins", "alembic_version"}.issubset(tables):
            raise ValueError("Recovery database does not contain the panel schema")
        row = db.execute("SELECT version_num FROM alembic_version").fetchone()
        if not row or not row[0]:
            raise ValueError("Recovery database has no schema revision")
        return row[0]


def create_recovery_archive(
    password: str | None,
    database_path: Path | str,
    files: dict[str, Path | str],
    output_path: Path | str,
) -> dict:
    """Create a portable recovery archive atomically.

    Pass ``None`` for a plain ZIP archive. A string retains the legacy encrypted
    format for callers that explicitly need it.
    """
    from backend.utils.backup import create_consistent_sqlite_backup

    if password is not None:
        _validate_password(password)
    output = Path(output_path)
    if len(files) + 1 > MAX_FILES:
        raise ValueError("Too many recovery files")
    for name in files:
        if not allowed_member(name) or name == DATABASE_NAME:
            raise ValueError("Unsupported recovery file path")
    output.parent.mkdir(parents=True, exist_ok=True)
    snapshot = Path(create_consistent_sqlite_backup(str(database_path)))
    try:
        # create_consistent_sqlite_backup already performed the full integrity
        # check. Read only schema metadata here to avoid another expensive pass.
        schema = _database_schema(snapshot, check_integrity=False)
        with tempfile.TemporaryDirectory(prefix="mit-recovery-") as directory:
            archive = Path(directory) / "recovery.zip"
            entries = {}
            total = 0
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zipped:
                for name, path in [(DATABASE_NAME, snapshot), *sorted(files.items())]:
                    # Sources are explicitly supplied by the host collector. Refuse
                    # symlinks here, including those pointing at regular files.
                    path = Path(path)
                    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    with os.fdopen(fd, "rb") as source:
                        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                            raise ValueError("Recovery source must be a regular file")
                        with zipped.open(name, "w", force_zip64=True) as target:
                            entry = _copy_and_hash(source, target, MAX_EXPANDED_BYTES - total)
                    total += entry["size"]
                    entries[name] = entry
                manifest = {
                    "format": FORMAT_VERSION,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "schema": schema,
                    "files": entries,
                }
                encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
                if len(encoded) > MAX_MANIFEST_BYTES:
                    raise ValueError("Recovery manifest exceeds the size limit")
                zipped.writestr(MANIFEST_NAME, encoded)
            fd, temporary = tempfile.mkstemp(prefix=".mit-recovery-", dir=output.parent)
            try:
                os.close(fd)
                if password is None:
                    shutil.copyfile(archive, temporary)
                else:
                    if archive.stat().st_size > MAX_ENCRYPTED_BYTES - 1024**2:
                        raise ValueError("Compressed recovery archive exceeds the encryption size limit")
                    _gpg_transform(archive, Path(temporary), password, decrypt=False)
                    if os.stat(temporary).st_size > MAX_ENCRYPTED_BYTES:
                        raise ValueError("Encrypted recovery archive exceeds the size limit")
                with open(temporary, "rb") as result:
                    os.fsync(result.fileno())
                os.replace(temporary, output)
            finally:
                Path(temporary).unlink(missing_ok=True)
            return manifest
    finally:
        snapshot.unlink(missing_ok=True)


def extract_recovery_archive(
    archive_path: Path | str,
    password: str | None,
    destination: Path | str,
) -> dict:
    """Validate a plain ZIP or decrypt a legacy archive into empty staging."""
    archive_path = Path(archive_path)
    destination = Path(destination)
    if archive_path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("Recovery archive exceeds the size limit")
    with archive_path.open("rb") as source:
        plain_zip = source.read(4) == b"PK\x03\x04"
    if not plain_zip and password is None:
        raise ValueError("A passphrase is required for this encrypted recovery archive")
    if not plain_zip:
        _validate_password(password)
    if destination.is_symlink() or (destination.exists() and (
        not destination.is_dir() or any(destination.iterdir())
    )):
        raise ValueError("Recovery destination must be an empty directory")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".mit-recovery-", dir=destination.parent) as directory:
        staging = Path(directory)
        archive = staging / "recovery.zip"
        # GPG authenticates legacy payloads before the ZIP is opened. Plain ZIPs
        # are validated member by member against their SHA-256 manifest below.
        if plain_zip:
            shutil.copyfile(archive_path, archive)
        else:
            _gpg_transform(archive_path, archive, password, decrypt=True)
        if archive.stat().st_size > MAX_ARCHIVE_BYTES:
            raise ValueError("Decrypted recovery archive exceeds the size limit")
        tree = staging / "tree"
        tree.mkdir(mode=0o700)
        with zipfile.ZipFile(archive) as zipped:
            members = zipped.infolist()
            if len(members) > MAX_FILES + 1:
                raise ValueError("Too many recovery files")
            names = [member.filename for member in members]
            if len(names) != len(set(names)) or MANIFEST_NAME not in names:
                raise ValueError("Missing or duplicate recovery members")
            for member in members:
                if member.filename != MANIFEST_NAME and not allowed_member(member.filename):
                    raise ValueError("Unsupported recovery file path")
                mode = member.external_attr >> 16
                if member.is_dir() or stat.S_ISLNK(mode) or member.flag_bits & 1:
                    raise ValueError("Invalid recovery member type")
            if sum(member.file_size for member in members) > MAX_EXPANDED_BYTES + MAX_MANIFEST_BYTES:
                raise ValueError("Expanded recovery archive exceeds the size limit")
            manifest_info = zipped.getinfo(MANIFEST_NAME)
            if manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise ValueError("Recovery manifest exceeds the size limit")
            manifest = json.loads(zipped.read(manifest_info))
            if not isinstance(manifest, dict) or manifest.get("format") != FORMAT_VERSION:
                raise ValueError("Unsupported recovery format")
            entries = manifest.get("files")
            if not isinstance(entries, dict) or set(entries) != set(names) - {MANIFEST_NAME}:
                raise ValueError("Recovery manifest does not match archive members")
            if DATABASE_NAME not in entries:
                raise ValueError("Recovery database is missing")
            for name, expected in entries.items():
                if not isinstance(expected, dict) or expected.get("size") != zipped.getinfo(name).file_size:
                    raise ValueError("Recovery member size mismatch")
                target_path = tree.joinpath(*PurePosixPath(name).parts)
                target_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with zipped.open(name) as source, target_path.open("xb") as target:
                    os.chmod(target_path, 0o600)
                    actual = _copy_and_hash(source, target, expected["size"])
                if actual != expected:
                    raise ValueError("Recovery member checksum mismatch")
        if _database_schema(tree / DATABASE_NAME) != manifest.get("schema"):
            raise ValueError("Recovery database schema does not match manifest")
        os.replace(tree, destination)
    return manifest
