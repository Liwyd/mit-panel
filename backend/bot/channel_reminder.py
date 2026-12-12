"""A gentle «join the channel» nudge after every successful panel top-up.

Independent of force-join: it reuses the same configured channel, but runs
whether the force-join gate is on or off, and it never blocks anything. It is
switched by its own superadmin toggle (`channel_reminder_enabled`, on unless
turned off). Superadmins, members, and anyone whose membership can't be
checked (bot not admin of the channel, Telegram error) get nothing: a reminder
must never be sent on a guess.
"""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot

from backend.bot import db, keyboards, texts
from backend.bot.config import bot_config as settings

logger = logging.getLogger(__name__)

SETTING_KEY = "channel_reminder_enabled"
_MEMBER_OK = {"member", "administrator", "creator", "restricted"}
_CHECK_TIMEOUT = 5.0


def is_enabled() -> bool:
    return db.get_setting(SETTING_KEY) != "0"


def set_enabled(on: bool) -> None:
    db.set_setting(SETTING_KEY, "1" if on else "0")


async def _is_member(bot: Bot, channel: str, telegram_id: int) -> bool | None:
    """True/False when Telegram answered, None when the check itself failed."""
    try:
        member = await asyncio.wait_for(
            bot.get_chat_member(channel, telegram_id), timeout=_CHECK_TIMEOUT
        )
    except Exception as exc:
        logger.info("channel reminder: membership check failed for %s: %s", telegram_id, exc)
        return None
    status = getattr(member, "status", None)
    status = getattr(status, "value", status)
    if status == "restricted":
        return bool(getattr(member, "is_member", True))
    return status in _MEMBER_OK


async def remind_after_topup(bot: Bot, telegram_id: int | None) -> bool:
    """Send the reminder if it applies. Returns True when a message was sent.
    Never raises: a top-up has already succeeded by the time this runs."""
    try:
        if not telegram_id or telegram_id in settings.superadmin_id_list:
            return False
        if not is_enabled():
            return False
        channel = (db.get_setting("force_join_channel") or "").strip()
        if not channel:
            return False
        if await _is_member(bot, channel, telegram_id) is not False:
            return False
        await bot.send_message(
            telegram_id,
            texts.CHANNEL_REMINDER_TEXT.format(channel=channel),
            reply_markup=keyboards.channel_reminder_kb(channel),
        )
        return True
    except Exception as exc:
        logger.info("channel reminder not delivered to %s: %s", telegram_id, exc)
        return False


def schedule(bot: Bot, telegram_id: int | None) -> None:
    """Fire-and-forget, so the payment reply never waits on a Telegram lookup."""
    try:
        task = asyncio.get_running_loop().create_task(remind_after_topup(bot, telegram_id))
    except RuntimeError:
        return
    _pending.add(task)  # keep a reference until it finishes
    task.add_done_callback(_pending.discard)


_pending: set[asyncio.Task] = set()
