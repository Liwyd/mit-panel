"""Bounded Telegram delivery for infrastructure monitoring alerts.

Monitoring alerts have one destination: the configured monitoring channel.
They never fall back to direct messages or the bot's superadmin list.
"""

from __future__ import annotations

import asyncio
import collections
import logging

from backend.bot.config import bot_config
from backend.services.monitoring import store

logger = logging.getLogger(__name__)

DEFAULT_CHANNEL_ID = -1005817026134
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 1.0

# A runaway alert storm drops the oldest messages instead of growing forever.
outbox: collections.deque[str] = collections.deque(maxlen=200)


def enqueue(text: str) -> None:
    outbox.append(text)


def drain() -> list[str]:
    items = []
    while outbox:
        items.append(outbox.popleft())
    return items


def _create_bot(token: str):
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    return Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


async def _send_with_retries(bot, channel_id: int, text: str) -> bool:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            await bot.send_message(channel_id, text)
            return True
        except Exception as exc:
            if attempt == MAX_ATTEMPTS:
                logger.warning(
                    "monitoring: channel delivery failed after %d attempts: %s",
                    MAX_ATTEMPTS,
                    exc,
                )
                return False
            logger.info(
                "monitoring: channel delivery attempt %d/%d failed; retrying: %s",
                attempt,
                MAX_ATTEMPTS,
                exc,
            )
            await asyncio.sleep(RETRY_DELAY_SECONDS * attempt)
    return False


async def deliver(texts: list[str]) -> int:
    """Send messages to the monitoring channel; return successful deliveries."""
    token = bot_config.bot_token
    if not texts or not token:
        if texts:
            logger.info("monitoring: %d alert(s) not sent (no bot token configured)", len(texts))
        return 0

    notify_cfg = store.settings().get("notify", {})
    try:
        channel_id = int(notify_cfg.get("channel_id", DEFAULT_CHANNEL_ID))
    except (TypeError, ValueError):
        channel_id = DEFAULT_CHANNEL_ID
    if channel_id >= 0:
        logger.error("monitoring: configured notification destination is not a channel")
        return 0

    bot = _create_bot(token)
    sent = 0
    try:
        for text in texts:
            if await _send_with_retries(bot, channel_id, text):
                sent += 1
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
