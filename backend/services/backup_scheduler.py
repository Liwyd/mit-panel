"""Periodically send a recovery archive using the persisted backup history."""

import asyncio
import time

from backend.utils.logger import logger
from backend.utils.settings_store import get_settings
from backend.utils.telegram import backup_status, send_backup_to_telegram

RETRY_SECONDS = 15 * 60


def backup_due(settings: dict, status: dict, now: float) -> bool:
    if not settings.get("backup_enabled"):
        return False
    if not (settings.get("telegram_bot_token") or "").strip() or not (settings.get("telegram_chat_id") or "").strip():
        return False
    interval = max(1, int(settings.get("backup_interval_hours") or 6)) * 3600
    retry = max(RETRY_SECONDS, interval) if status.get("oversized") else RETRY_SECONDS
    return (
        now - (status.get("last_sent_at") or 0) >= interval
        and now - (status.get("last_attempt_at") or 0) >= retry
    )


async def backup_scheduler():
    while True:
        try:
            settings = get_settings()
            if backup_due(settings, backup_status(), time.time()):
                ok, message = await send_backup_to_telegram(settings)
                (logger.info if ok else logger.warning)("Scheduled Telegram backup: %s", message)
        except Exception as exc:
            logger.error("Backup scheduler error (%s)", type(exc).__name__)
        await asyncio.sleep(60)
