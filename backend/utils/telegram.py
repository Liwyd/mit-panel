"""Create and send a private, encrypted panel recovery archive."""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile

import httpx

from backend.utils.settings_store import DATA_DIR, get_settings

DB_PATH = os.path.join(DATA_DIR, "mitpanel.db")
RECOVERY_PASSPHRASE = Path("/run/mit-panel-backup-secret")
HOST_EXPORT = Path("/run/mit-panel-recovery")
UPLOAD_LIMIT = 50_000_000
DISK_RESERVE = 512 * 1024 * 1024
DATA_FILES = (
    "settings.json", "topup_config.json", "logo", "mit-autopay.apk", "mit-autopay.json",
    "mitseller-provision.crt", "emoji-packs.json", "shared-admin-ids.json",
)
DATA_DIRECTORIES = ("banners", "bot_media", "reseller_logos")


def _backup_dir() -> Path:
    return Path(DB_PATH).parent / ".recovery-backups"


def backup_status() -> dict:
    """Last attempt and last success survive application restarts."""
    try:
        state = json.loads((_backup_dir() / "status.json").read_text())
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_status(state: dict) -> None:
    directory = _backup_dir()
    fd, name = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(state, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, directory / "status.json")
    finally:
        Path(name).unlink(missing_ok=True)


@contextmanager
def _backup_lock(directory: Path):
    directory.mkdir(mode=0o700, exist_ok=True)
    lock = os.open(directory / "backup.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        # The lock spans snapshot creation and upload, including manual sends.
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(lock)


def _files_for_recovery() -> dict[str, Path]:
    """The host export is a read-only, operator-curated tree, not a root mount."""
    files: dict[str, Path] = {"panel/.env": Path("/app/.env")}
    data = Path(DB_PATH).parent
    for name in DATA_FILES:
        path = data / name
        if path.is_file():
            files[f"panel/data/{name}"] = path
    for directory in DATA_DIRECTORIES:
        root = data / directory
        if root.is_dir() and not root.is_symlink():
            for path in root.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    files[f"panel/data/{path.relative_to(data).as_posix()}"] = path
    tls = Path("/etc/ssl")
    for filename in ("fullchain.pem", "privkey.pem"):
        for path in (tls / filename, *tls.glob(f"*/{filename}")):
            if path.is_file() and not path.is_symlink() and not path.parent.is_symlink():
                files[f"host/ssl/{path.relative_to(tls).as_posix()}"] = path
    if HOST_EXPORT.is_dir():
        # Resolve the generation once, to avoid mixing consecutive host exports.
        export = (HOST_EXPORT / "current").resolve(strict=True)
        if not export.is_relative_to(HOST_EXPORT.resolve()):
            raise ValueError("Invalid host recovery export")
        for path in export.rglob("*"):
            if path.is_file() and not path.is_symlink():
                relative = path.relative_to(export).as_posix()
                if relative in files:
                    raise ValueError("Conflicting host recovery asset")
                files[relative] = path
    return files


def _create_archive(output: Path) -> None:
    from backend.utils.recovery_archive import create_recovery_archive

    passphrase = RECOVERY_PASSPHRASE.read_text().rstrip("\r\n")
    if len(passphrase) < 12:
        raise ValueError("Invalid recovery passphrase")
    if shutil.disk_usage(output.parent).free < DISK_RESERVE + Path(DB_PATH).stat().st_size * 2:
        raise OSError("Insufficient disk space for recovery archive")
    create_recovery_archive(passphrase, Path(DB_PATH), _files_for_recovery(), output)


async def _send_archive(token: str, chat_id: str, path: Path, stamp: str) -> tuple[bool, str]:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as client:
            with path.open("rb") as user_file:
                response = await client.post(
                    f"https://api.telegram.org/bot{token}/sendDocument",
                    data={"chat_id": chat_id, "caption": f"MIT Panel recovery backup — {stamp} UTC"},
                    files={"document": (f"mitpanel-recovery-{stamp}.age", user_file, "application/octet-stream")},
                )
        if response.status_code == 200 and response.json().get("ok") is True:
            return True, "Encrypted recovery backup sent to Telegram"
        return False, f"Telegram upload failed (HTTP {response.status_code}); encrypted backup saved on this server"
    except (OSError, httpx.HTTPError, ValueError):
        return False, "Telegram upload failed; encrypted backup saved on this server"


async def _notify_oversized(token: str, chat_id: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data={
                    "chat_id": chat_id,
                    "text": "MIT Panel: the encrypted recovery archive exceeds the Telegram upload limit. The complete archive is available on the panel server.",
                },
            )
    except httpx.HTTPError:
        # The local backup and status remain available if notifications fail.
        pass


async def send_backup_to_telegram(settings: dict | None = None) -> tuple[bool, str]:
    s = get_settings() if settings is None else settings
    token = (s.get("telegram_bot_token") or "").strip()
    chat_id = (s.get("telegram_chat_id") or "").strip()
    if not token or not chat_id:
        return False, "Telegram bot token or chat ID is missing"

    directory = _backup_dir()
    try:
        with _backup_lock(directory):
            now = datetime.now(timezone.utc)
            state = backup_status()
            state.update(last_attempt_at=now.timestamp(), message="Backup in progress")
            _save_status(state)
            final = directory / "latest.age"
            try:
                if not RECOVERY_PASSPHRASE.is_file():
                    raise FileNotFoundError("recovery passphrase")
                with tempfile.TemporaryDirectory(dir=directory) as tmp:
                    pending = Path(tmp) / "recovery.age"
                    # Never block the application's event loop during compression or encryption.
                    await asyncio.to_thread(_create_archive, pending)
                    pending.chmod(0o600)
                    os.replace(pending, final)
                state["last_created_at"] = datetime.now(timezone.utc).timestamp()
                state["size_bytes"] = final.stat().st_size
                state["oversized"] = final.stat().st_size > UPLOAD_LIMIT
                if state["oversized"]:
                    ok = False
                    message = "Encrypted recovery archive exceeds Telegram's upload limit; saved on this server"
                    if now.timestamp() - (state.get("last_size_alert_at") or 0) >= 86400:
                        state["last_size_alert_at"] = now.timestamp()
                        await _notify_oversized(token, chat_id)
                else:
                    ok, message = await _send_archive(token, chat_id, final, now.strftime("%Y-%m-%d_%H-%M-%S"))
                if ok:
                    state["last_sent_at"] = datetime.now(timezone.utc).timestamp()
            except FileNotFoundError:
                ok, message = False, "Recovery passphrase or a required backup file is missing"
            except Exception as exc:
                # Remote URLs can include the bot token. Persist only the exception class.
                ok, message = False, f"Could not build an encrypted recovery archive ({type(exc).__name__})"
            state.update(success=ok, message=message)
            _save_status(state)
            return ok, message
    except BlockingIOError:
        return False, "A recovery backup is already running"
    except OSError:
        return False, "The backup directory is unavailable"
