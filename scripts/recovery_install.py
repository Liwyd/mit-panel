"""Validate and stage a recovery for a fresh installation.

The encrypted archive may contain host configuration for review. Only the
application database, settings, environment and verified TLS pairs are applied.
"""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

MAX_DATABASE = 2 * 1024**3
DATA_NAMES = {
    "settings.json", "topup_config.json", "logo", "bot_media", "banners",
    "reseller_logos", "mit-autopay.apk", "mit-autopay.json",
    "mitseller-provision.crt", "emoji-packs.json", "shared-admin-ids.json",
    "emoji-packs.json", "shared-admin-ids.json",
}
ENV_NAMES = {
    "ADMIN_USERNAME", "ADMIN_PASSWORD", "URLPATH", "HOST", "PORT", "DEBUG",
    "DOC", "SSL_KEYFILE", "SSL_CERTFILE", "JWT_SECRET_KEY",
    "JWT_ACCESS_TOKEN_EXPIRES", "BOT_API_KEY", "BOT_TOKEN",
    "BOT_SUPERADMIN_IDS", "BOT_MEDIA_DIR", "BOT_MIN_GB", "BOT_MAX_GB",
    "BOT_WARNING_SCAN_INTERVAL", "BOT_BACKUP_HOUR",
    "ANALYTICS_UTC_OFFSET_MINUTES",
}


def check_database(path: Path) -> None:
    if not 0 < path.stat().st_size <= MAX_DATABASE:
        raise ValueError("Database size is outside the supported range")
    with path.open("rb") as source:
        if source.read(16) != b"SQLite format 3\x00":
            raise ValueError("Invalid SQLite header")
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    with sqlite3.connect(uri, uri=True) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"alembic_version", "admins"} <= tables:
            raise ValueError("This is not a supported MIT Panel database")


def copy_bounded(source, destination: Path, limit: int) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with destination.open("xb") as target:
        os.chmod(destination, 0o600)
        while chunk := source.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                raise ValueError("Backup exceeds the supported size")
            digest.update(chunk)
            target.write(chunk)
    return size, digest.hexdigest()


def stage_database(archive: Path, destination: Path) -> None:
    if archive.suffix.lower() == ".zip" and _is_full_recovery_zip(archive):
        _load_recovery_archive_module().extract_recovery_archive(archive, None, destination)
        return
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    target = destination / "panel/data/mitpanel.db"
    target.parent.mkdir(mode=0o700, parents=True)
    if archive.suffix.lower() == ".db":
        with archive.open("rb") as source:
            copy_bounded(source, target, MAX_DATABASE)
    elif archive.suffix.lower() == ".zip":
        with zipfile.ZipFile(archive) as zipped:
            entries = zipped.infolist()
            if len(entries) != 2 or {entry.filename for entry in entries} != {"manifest.json", "mitpanel.db"}:
                raise ValueError("Unexpected ZIP contents")
            if any(entry.flag_bits & 1 or stat.S_ISLNK(entry.external_attr >> 16) for entry in entries):
                raise ValueError("Encrypted ZIP entries and links are unsupported")
            manifest_info = zipped.getinfo("manifest.json")
            database_info = zipped.getinfo("mitpanel.db")
            if manifest_info.file_size > 65536 or database_info.file_size > MAX_DATABASE:
                raise ValueError("ZIP entry exceeds the supported size")
            manifest = json.loads(zipped.read(manifest_info))
            if manifest.get("format") != "mit-panel-db" or manifest.get("version") != 1:
                raise ValueError("Unsupported database backup format")
            with zipped.open(database_info) as source:
                size, digest = copy_bounded(source, target, MAX_DATABASE)
            if size != manifest.get("size") or digest != manifest.get("sha256"):
                raise ValueError("Database checksum or size does not match the manifest")
    else:
        raise ValueError("Expected a .db or .zip database backup")
    check_database(target)


def _is_full_recovery_zip(archive: Path) -> bool:
    try:
        with zipfile.ZipFile(archive) as zipped:
            names = {entry.filename for entry in zipped.infolist()}
            if "manifest.json" not in names or "panel/data/mitpanel.db" not in names:
                return False
            manifest_info = zipped.getinfo("manifest.json")
            if manifest_info.file_size > 8 * 1024**2:
                return True
            manifest = json.loads(zipped.read(manifest_info))
            return isinstance(manifest, dict) and manifest.get("format") == 1
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError):
        return False


def _load_recovery_archive_module():
    import importlib.util

    module_path = Path(__file__).resolve().parents[1] / "backend/utils/recovery_archive.py"
    spec = importlib.util.spec_from_file_location("recovery_archive", module_path)
    if spec is None or spec.loader is None:
        raise ValueError("Cannot load recovery archive support")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_environment(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    if len(text) > 65536 or "\x00" in text:
        raise ValueError("Invalid environment file")
    keys = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([A-Z][A-Z0-9_]*)=(.*)", line)
        if not match or match[1] not in ENV_NAMES or match[1] in keys:
            raise ValueError("Environment contains an unsupported or duplicate setting")
        if "$" in match[2] or "\\" in match[2]:
            raise ValueError("Environment interpolation and escape sequences require manual review")
        keys[match[1]] = match[2].split(" #", 1)[0].strip().strip("\"'")
    for required in ("ADMIN_USERNAME", "ADMIN_PASSWORD", "JWT_SECRET_KEY"):
        if not keys.get(required):
            raise ValueError(f"Missing required environment setting {required}")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", keys.get("URLPATH", "dashboard")):
        raise ValueError("Invalid URL path")
    if not keys.get("PORT", "8000").isdigit() or not 1 <= int(keys.get("PORT", "8000")) <= 65535:
        raise ValueError("Invalid panel port")
    for key in ("SSL_KEYFILE", "SSL_CERTFILE"):
        value = keys.get(key, "")
        if value and not (value.startswith("/etc/ssl/") or value.startswith("/app/data/")):
            raise ValueError("TLS paths must be under /etc/ssl or /app/data")
        if ".." in Path(value).parts:
            raise ValueError("Invalid TLS path")
    return keys


def copy_private(source: Path, target: Path) -> None:
    if source.is_symlink():
        raise ValueError("Recovery contains a symbolic link")
    if source.is_dir():
        target.mkdir(mode=0o700, parents=True, exist_ok=False)
        for child in source.iterdir():
            copy_private(child, target / child.name)
    elif source.is_file():
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with source.open("rb") as stream:
            copy_bounded(stream, target, max(MAX_DATABASE, source.stat().st_size))
    else:
        raise ValueError("Recovery contains a non-regular file")


def verify_tls_tree(root: Path) -> None:
    if not root.exists():
        return
    for cert in root.rglob("fullchain.pem"):
        key = cert.with_name("privkey.pem")
        if not key.is_file() or cert.is_symlink() or key.is_symlink():
            raise ValueError("Incomplete TLS certificate pair")
        cert_public = subprocess.check_output(
            ["openssl", "x509", "-in", str(cert), "-pubkey", "-noout"], stderr=subprocess.DEVNULL
        )
        key_public = subprocess.check_output(
            ["openssl", "pkey", "-in", str(key), "-pubout"], stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        if cert_public != key_public:
            raise ValueError("TLS certificate and private key do not match")
    for key in root.rglob("privkey.pem"):
        if not key.with_name("fullchain.pem").is_file():
            raise ValueError("Incomplete TLS certificate pair")


def prepare(extracted: Path, repository: Path) -> None:
    """Populate a newly cloned directory, preserving host files for review."""
    panel = extracted / "panel"
    data = panel / "data"
    check_database(data / "mitpanel.db")
    if (repository / ".env").exists() or any(
        p.name != ".gitkeep" for p in (repository / "data").iterdir()
    ):
        raise ValueError("Refusing to overwrite existing panel configuration or data")
    if (panel / ".env").exists():
        environment = check_environment(panel / ".env")
        for key in ("SSL_KEYFILE", "SSL_CERTFILE"):
            value = environment.get(key)
            if value:
                if value.startswith("/etc/ssl/"):
                    asset = extracted / "host/ssl" / value.removeprefix("/etc/ssl/")
                else:
                    asset = data / value.removeprefix("/app/data/")
                if not asset.is_file():
                    raise ValueError(f"Required TLS file for {key} is missing from the backup")
    verify_tls_tree(extracted / "host/ssl")
    verify_tls_tree(extracted / "host/nginx/ssl")
    for item in data.iterdir():
        if item.name not in DATA_NAMES | {"mitpanel.db"}:
            raise ValueError("Unexpected application data")
    for item in data.iterdir():
        copy_private(item, repository / "data" / item.name)
    if (panel / ".env").exists():
        copy_private(panel / ".env", repository / ".env")
    if (extracted / "host").exists():
        copy_private(extracted / "host", repository / "recovery-review/host")
    for name in ("docker-compose.yml", "docker-compose.override.yml"):
        if (panel / name).exists():
            copy_private(panel / name, repository / "recovery-review/panel" / name)
    os.chmod(repository / "data", 0o700)


def install_tls(repository: Path, target: Path) -> None:
    source = repository / "recovery-review/host/ssl"
    verify_tls_tree(source)
    ca_bundle = Path("/etc/ssl/certs/ca-certificates.crt")
    if not ca_bundle.is_file():
        raise ValueError("System CA certificates are required")
    if target.is_symlink():
        raise ValueError("Existing TLS directory is a symbolic link")
    if target.exists():
        for item in source.rglob("*"):
            if item.is_file():
                existing = target / item.relative_to(source)
                parents = [parent for parent in existing.parents if parent != target.parent]
                if any(parent.is_symlink() for parent in parents) or not existing.is_file() or existing.read_bytes() != item.read_bytes():
                    raise ValueError("Existing /opt/ssl differs. Review TLS files manually before importing")
        certs = target / "certs"
        if certs.is_symlink() or (certs / "ca-certificates.crt").is_symlink():
            raise ValueError("Existing TLS trust directory contains a symbolic link")
        certs.mkdir(mode=0o755, exist_ok=True)
        if not (certs / "ca-certificates.crt").exists():
            shutil.copyfile(ca_bundle, certs / "ca-certificates.crt")
            os.chmod(certs / "ca-certificates.crt", 0o644)
        return
    # Copy into the same filesystem and rename only after the full tree exists.
    import tempfile
    with tempfile.TemporaryDirectory(prefix=".mit-panel-tls-", dir=target.parent) as temporary:
        staged = Path(temporary) / "ssl"
        if source.exists():
            shutil.copytree(source, staged)
        else:
            staged.mkdir(mode=0o700)
        for item in staged.rglob("*"):
            os.chmod(item, 0o700 if item.is_dir() else 0o600)
        os.chmod(staged, 0o700)
        certs = staged / "certs"
        certs.mkdir(mode=0o755, exist_ok=True)
        shutil.copyfile(ca_bundle, certs / "ca-certificates.crt")
        os.chmod(certs / "ca-certificates.crt", 0o644)
        if target.exists() or target.is_symlink():
            raise ValueError("TLS directory appeared during installation")
        os.rename(staged, target)


def configure_scheduled_backups(repository: Path, enabled: bool) -> None:
    settings = repository / "data/settings.json"
    if not settings.is_file():
        if enabled:
            raise ValueError("Configure the Telegram backup destination in the panel first")
        return
    values = json.loads(settings.read_text(encoding="utf-8"))
    if not isinstance(values, dict):
        raise ValueError("Invalid panel settings")
    if enabled and not (values.get("telegram_bot_token") and values.get("telegram_chat_id")):
        raise ValueError("Configure the Telegram backup destination in the panel first")
    values["backup_enabled"] = enabled
    temporary = settings.with_suffix(".recovery-tmp")
    with temporary.open("x", encoding="utf-8") as output:
        json.dump(values, output, ensure_ascii=False, indent=2)
    os.replace(temporary, settings)


def main() -> None:
    command, *args = sys.argv[1:]
    if command == "decrypt" and len(args) == 3:
        # Loading the package normally initializes the application and opens
        # its logs. Recovery must work in a read-only, isolated container.
        import importlib.util
        module_path = Path(__file__).resolve().parents[1] / "backend/utils/recovery_archive.py"
        spec = importlib.util.spec_from_file_location("recovery_archive", module_path)
        if spec is None or spec.loader is None:
            raise ValueError("Cannot load recovery archive support")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        archive_arg, passphrase_arg, destination_arg = args
        archive, destination = Path(archive_arg), Path(destination_arg)
        with archive.open("rb") as source:
            is_plain_zip = source.read(4) == b"PK\x03\x04"
        if is_plain_zip:
            password = None
        else:
            if not shutil.which("gpg"):
                raise ValueError("GnuPG is required to import legacy encrypted recovery backups")
            password = Path(passphrase_arg).read_text().rstrip("\n")
        module.extract_recovery_archive(archive, password, destination)
    elif command == "database" and len(args) == 2:
        stage_database(*map(Path, args))
    elif command == "prepare" and len(args) == 2:
        prepare(*map(Path, args))
    elif command == "install-tls" and len(args) == 2:
        install_tls(*map(Path, args))
    elif command == "schedule" and len(args) == 2 and args[1] in ("enabled", "disabled"):
        configure_scheduled_backups(Path(args[0]), args[1] == "enabled")
    else:
        raise ValueError("Invalid recovery command")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except Exception as error:
        print(f"Recovery failed ({type(error).__name__}): {error}", file=sys.stderr)
        sys.exit(1)
