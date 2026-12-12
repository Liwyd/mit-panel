"""Telegram delivery of monitoring alerts to the superadmins.

The alert engine runs in worker threads and only *queues* a message; the
fleet loop drains the queue on the event loop. Delivery uses the same bot
token and superadmin list as every other notification
(`backend.bot.config.bot_config`), through a short-lived Bot because the
monitoring loops run whether or not the polling bot does. A message that
can't be delivered is logged and dropped: an alert must never block or break
monitoring, and the events page keeps the record.
"""

from __future__ import annotations

import collections
import logging

from backend.bot.config import bot_config

logger = logging.getLogger(__name__)

# Bounded: a runaway alert storm drops the oldest messages, not memory.
outbox: collections.deque[str] = collections.deque(maxlen=200)


def enqueue(text: str) -> None:
    outbox.append(text)


def drain() -> list[str]:
    items = []
    while outbox:
        items.append(outbox.popleft())
    return items


async def deliver(texts: list[str]) -> int:
    """Send the messages to every superadmin; returns how many were sent."""
    token = bot_config.bot_token
    chat_ids = bot_config.superadmin_id_list
    if not texts or not token or not chat_ids:
        if texts:
            logger.info("monitoring: %d alert(s) not sent (no bot token or superadmin configured)", len(texts))
        return 0
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    sent = 0
    bot = Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        for text in texts:
            for chat_id in chat_ids:
                try:
                    await bot.send_message(chat_id, text)
                    sent += 1
                except Exception as exc:
                    logger.warning("monitoring: could not notify superadmin %s: %s", chat_id, exc)
    finally:
        await bot.session.close()
    return sent


async def flush() -> int:
    """Deliver everything queued so far. Never raises."""
    texts = drain()
    if not texts:
        return 0
    try:
        return await deliver(texts)
    except Exception:
        logger.exception("monitoring: alert delivery failed")
        return 0
