"""Speak as the main bot from code that does not hold it.

The reseller bots and the web API both need to tell someone something in the
MAIN bot (a reseller whose own bot was refused by Telegram, the superadmins
about a request a reseller passed on). Neither has the running bot object, so
this opens a short-lived client on the same token, like the dashboard's
receipt review does, and always closes it. Nothing here raises: a message that
cannot be delivered is logged and reported as such.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from backend.bot.config import bot_config

logger = logging.getLogger(__name__)


def _new_bot(token: str):
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    return Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


@asynccontextmanager
async def borrowed(bot=None):
    """`bot` itself when the caller already has the main bot, else a short-lived
    client (None when the panel has no bot token)."""
    if bot is not None:
        yield bot
        return
    token = bot_config.bot_token
    if not token:
        yield None
        return
    fresh = _new_bot(token)
    try:
        yield fresh
    finally:
        try:
            await fresh.session.close()
        except Exception:
            logger.debug("main bot client did not close cleanly", exc_info=True)


async def send(chat_id: int, text: str, *, bot=None, reply_markup=None) -> bool:
    """One message as the main bot; True when Telegram took it."""
    try:
        async with borrowed(bot) as active:
            if active is None:
                logger.info("main bot message to %s not sent: no bot token", chat_id)
                return False
            await active.send_message(chat_id, text, reply_markup=reply_markup)
            return True
    except Exception as exc:
        logger.warning("main bot message to %s failed: %s", chat_id, exc)
        return False
