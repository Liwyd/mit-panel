"""Create and send a private panel recovery archive."""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

import httpx

from backend.utils.settings_store import DATA_DIR, SETTINGS_PATH, get_settings

DB_PATH = os.path.join(DATA_DIR, "mitpanel.db")
TELEGRAM_API_CREDENTIALS = Path(SETTINGS_PATH).parent / ".telegram-api.json"
HOST_EXPORT = Path("/run/mit-panel-recovery")
UPLOAD_LIMIT = 50_000_000
MILESTONE_BYTES = 100_000_000
BOT_API_PART_BYTES = 48_000_000
MTPROTO_TIMEOUT_SECONDS = 30 * 60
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

    if shutil.disk_usage(output.parent).free < DISK_RESERVE + Path(DB_PATH).stat().st_size * 2:
        raise OSError("Insufficient disk space for recovery archive")
    create_recovery_archive(None, Path(DB_PATH), _files_for_recovery(), output)


async def _send_archive(
    token: str, chat_id: str, path: Path, stamp: str, *,
    file_name: str | None = None, caption: str | None = None,
) -> tuple[bool, str]:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(1800, connect=10)) as client:
            with path.open("rb") as user_file:
                response = await client.post(
                    f"https://api.telegram.org/bot{token}/sendDocument",
                    data={"chat_id": chat_id, "caption": caption or f"MIT Panel recovery backup — {stamp} UTC"},
                    files={"document": (file_name or f"mitpanel-recovery-{stamp}.zip", user_file, "application/octet-stream")},
                )
        if response.status_code == 200 and response.json().get("ok") is True:
            return True, "Recovery backup sent via Telegram Bot API"
        return False, f"Telegram upload failed (HTTP {response.status_code}); recovery backup saved on this server"
    except (OSError, httpx.HTTPError, ValueError):
        return False, "Telegram upload failed; recovery backup saved on this server"


def _telegram_api_credentials() -> tuple[int, str]:
    """Read Telegram application credentials from the private data file."""
    metadata = TELEGRAM_API_CREDENTIALS.lstat()
    if not TELEGRAM_API_CREDENTIALS.is_file() or TELEGRAM_API_CREDENTIALS.is_symlink():
        raise ValueError("Invalid Telegram API credentials file")
    if metadata.st_mode & 0o077:
        raise PermissionError("Telegram API credentials file must be private")
    payload = json.loads(TELEGRAM_API_CREDENTIALS.read_text(encoding="utf-8"))
    api_id = payload.get("api_id") if isinstance(payload, dict) else None
    api_hash = payload.get("api_hash") if isinstance(payload, dict) else None
    if isinstance(api_id, bool) or not isinstance(api_id, int) or api_id <= 0:
        raise ValueError("Invalid Telegram API credentials")
    if not isinstance(api_hash, str) or not api_hash.strip():
        raise ValueError("Invalid Telegram API credentials")
    return api_id, api_hash.strip()


async def _send_archive_mtproto(token: str, chat_id: str, path: Path, stamp: str) -> tuple[bool, str]:
    """Upload with Telegram's MTProto file path and a private local session."""
    from telethon import TelegramClient

    api_id, api_hash = _telegram_api_credentials()
    session_directory = _backup_dir()
    session_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    session_directory.chmod(0o700)
    token_hash = hashlib.sha256(token.encode()).hexdigest()[:16]
    session_path = session_directory / f"telegram-{token_hash}"
    client = TelegramClient(str(session_path), api_id, api_hash, receive_updates=False)
    try:
        await client.start(bot_token=token)
        for suffix in (".session", "-journal", "-wal", "-shm"):
            candidate = Path(str(session_path) + suffix)
            if candidate.exists():
                candidate.chmod(0o600)
        # Bot API private chat IDs have no access hash. Telegram accepts zero
        # for the existing private recipient; groups/channels need Telethon's
        # cached entity from this authenticated bot session.
        target = int(chat_id) if chat_id.lstrip("-").isdigit() else chat_id
        if isinstance(target, int) and target < 0:
            target = await client.get_input_entity(target)
        elif isinstance(target, int):
            from telethon.tl.types import InputPeerUser

            target = InputPeerUser(target, 0)
        uploaded = await client.upload_file(
            str(path), file_name=f"mitpanel-recovery-{stamp}.zip"
        )
        await client.send_file(
            target,
            uploaded,
            caption=f"MIT Panel recovery backup — {stamp} UTC",
            force_document=True,
        )
        return True, "Recovery backup sent via Telegram MTProto"
    finally:
        await client.disconnect()
        for suffix in (".session", "-journal", "-wal", "-shm"):
            candidate = Path(str(session_path) + suffix)
            if candidate.exists():
                candidate.chmod(0o600)


def _send_archive_mtproto_in_worker(token: str, chat_id: str, path: Path, stamp: str):
    """Run Telethon on a worker-owned event loop to keep the app loop responsive."""
    return asyncio.run(asyncio.wait_for(
        _send_archive_mtproto(token, chat_id, path, stamp),
        timeout=MTPROTO_TIMEOUT_SECONDS,
    ))


def _split_archive(path: Path, directory: Path) -> list[Path]:
    """Write ordered Bot API parts using bounded memory and disk buffers."""
    parts = []
    with path.open("rb") as source:
        index = 1
        while True:
            part_path = directory / f"part-{index:04d}"
            remaining = BOT_API_PART_BYTES
            wrote = False
            with part_path.open("wb") as target:
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    target.write(chunk)
                    wrote = True
                    remaining -= len(chunk)
            if not wrote:
                part_path.unlink(missing_ok=True)
                break
            parts.append(part_path)
            index += 1
    return parts


async def _send_archive_parts(token: str, chat_id: str, path: Path, stamp: str) -> tuple[bool, str]:
    """Send an oversized ZIP as ordered byte ranges that can be concatenated."""
    with tempfile.TemporaryDirectory(prefix="telegram-parts-", dir=_backup_dir()) as temporary:
        parts = await asyncio.to_thread(_split_archive, path, Path(temporary))
        part_count = len(parts)
        for index, part in enumerate(parts, start=1):
            ok, _ = await _send_archive(
                token, chat_id, part, stamp,
                file_name=f"mitpanel-recovery-{stamp}.zip.part{index:04d}",
                caption=f"MIT Panel recovery backup {stamp} UTC — part {index}/{part_count}",
            )
            if not ok:
                return False, f"Telegram Bot API multipart upload failed at part {index}/{part_count}; recovery backup saved on this server"
    return True, f"Recovery backup sent via Telegram Bot API in {part_count} parts"


async def _deliver_archive(token: str, chat_id: str, path: Path, stamp: str) -> tuple[bool, str]:
    """Use MTProto for large files, then Bot API parts if that upload fails."""
    if path.stat().st_size <= UPLOAD_LIMIT:
        return await _send_archive(token, chat_id, path, stamp)
    try:
        ok, message = await asyncio.to_thread(_send_archive_mtproto_in_worker, token, chat_id, path, stamp)
        if ok:
            return ok, message
    except Exception:
        # Keep the fallback result generic; Telethon exceptions can contain
        # identifying chat data and must not be written to persisted status.
        pass
    return await _send_archive_parts(token, chat_id, path, stamp)


async def _notify_oversized(token: str, chat_id: str, size_bytes: int | None = None) -> bool:
    from backend.bot.texts import RECOVERY_BACKUP_SIZE_MILESTONE

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data={
                    "chat_id": chat_id,
                    "text": RECOVERY_BACKUP_SIZE_MILESTONE.format(
                        size_mb=round((size_bytes or 0) / 1_000_000)
                    ),
                },
            )
            return response.status_code == 200 and response.json().get("ok") is True
    except httpx.HTTPError:
        return False
    except ValueError:
        return False
    return False


async def _alert_new_milestone(token: str, chat_id: str, state: dict, size_bytes: int) -> None:
    milestone = size_bytes // MILESTONE_BYTES * MILESTONE_BYTES
    last_alerted = int(state.get("last_size_milestone_alerted") or 0)
    while last_alerted < milestone:
        next_milestone = last_alerted + MILESTONE_BYTES
        if not await _notify_oversized(token, chat_id, next_milestone):
            break
        state["last_size_milestone_alerted"] = next_milestone
        _save_status(state)
        last_alerted = next_milestone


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
            final = directory / "latest.zip"
            try:
                with tempfile.TemporaryDirectory(dir=directory) as tmp:
                    pending = Path(tmp) / "recovery.zip"
                    # Never block the application's event loop during archive creation.
                    await asyncio.to_thread(_create_archive, pending)
                    pending.chmod(0o600)
                    os.replace(pending, final)
                state["last_created_at"] = datetime.now(timezone.utc).timestamp()
                state["size_bytes"] = final.stat().st_size
                state["oversized"] = final.stat().st_size > UPLOAD_LIMIT
                if state["size_bytes"] >= MILESTONE_BYTES:
                    await _alert_new_milestone(token, chat_id, state, state["size_bytes"])
                ok, message = await _deliver_archive(token, chat_id, final, now.strftime("%Y-%m-%d_%H-%M-%S"))
                if ok:
                    state["last_sent_at"] = datetime.now(timezone.utc).timestamp()
            except FileNotFoundError:
                ok, message = False, "A required backup file is missing"
            except Exception as exc:
                # Remote URLs can include the bot token. Persist only the exception class.
                ok, message = False, f"Could not build a recovery archive ({type(exc).__name__})"
            state.update(success=ok, message=message)
            _save_status(state)
            return ok, message
    except BlockingIOError:
        return False, "A recovery backup is already running"
    except OSError:
        return False, "The backup directory is unavailable"
