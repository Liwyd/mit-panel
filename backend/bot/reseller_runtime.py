"""Start, stop or restart each reseller's own top-up bot, live.

One supervised `Bot` + `Dispatcher` per reseller whose row has `bot_enabled`
and a token. Everything that changes a reseller's bot (promoting them,
replacing the token, revoking them) calls `apply`, so a bot follows its row
without a restart, and `start_all` brings the saved ones up with the panel.

The rule of this module is isolation. Each instance is its own task with its
own backoff; nothing it raises, no network failure and no Telegram refusal ever
reaches the main bot or another reseller's bot. A token Telegram rejects
(revoked in BotFather, mistyped) is not retried: the bot is switched off in the
database, the reseller is told through the MAIN bot, and it stays off until the
superadmin saves a working token.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field

from backend.bot import main_bot, reseller, texts
from backend.bot.config import bot_config

logger = logging.getLogger(__name__)

# Restart pacing after a crash or a network failure: doubling, capped, and
# reset once an instance has stayed up for a while.
RESTART_DELAY_MIN = 5.0
RESTART_DELAY_MAX = 300.0
HEALTHY_AFTER = 120.0


class TokenRejected(Exception):
    """Telegram does not accept this bot token (401, or not even a token)."""


@dataclass
class _Instance:
    reseller_id: int
    token: str
    task: asyncio.Task | None = None
    bot: object | None = None  # set only while polling really is up
    started: float = field(default_factory=time.monotonic)


_instances: dict[int, _Instance] = {}


# ------------------------------------------------------------------ seams (tests replace these)


def _default_bot_factory(token: str):
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode
    from aiogram.utils.token import TokenValidationError

    try:
        return Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    except TokenValidationError as exc:
        raise TokenRejected(str(exc)) from exc


async def _default_poller(bot, dp) -> None:
    """Long polling, like the main bot's `dp.start_polling`, with two differences:
    it does not take over SIGINT/SIGTERM (the process belongs to the panel) and
    it notices a 401.

    aiogram retries every polling error forever, a revoked token included, so a
    dead token would hammer Telegram for good. A request middleware sees the 401
    and ends the poll."""
    from aiogram.exceptions import TelegramUnauthorizedError

    rejected = asyncio.Event()

    async def watch(make_request, active_bot, method):
        try:
            return await make_request(active_bot, method)
        except TelegramUnauthorizedError:
            rejected.set()
            raise

    bot.session.middleware(watch)
    poll = asyncio.create_task(dp.start_polling(bot, handle_signals=False, close_bot_session=False))
    gate = asyncio.create_task(rejected.wait())
    try:
        done, _ = await asyncio.wait({poll, gate}, return_when=asyncio.FIRST_COMPLETED)
        if gate in done:
            raise TokenRejected("Unauthorized")
        poll.result()
    finally:
        for task in (poll, gate):
            task.cancel()
        await asyncio.gather(poll, gate, return_exceptions=True)


_bot_factory = _default_bot_factory
_poller = _default_poller


def configure(*, bot_factory=None, poller=None) -> None:
    """Swap the bot factory and/or the poller (the tests' only way in). Call with
    no arguments to put the real ones back."""
    global _bot_factory, _poller
    _bot_factory = bot_factory or _default_bot_factory
    _poller = poller or _default_poller


# ------------------------------------------------------------------ one instance


async def _preflight(bot) -> None:
    """Prove the token and clear any webhook before polling. Updates Telegram
    queued meanwhile are kept (drop_pending_updates=False), as for the main bot."""
    from aiogram.exceptions import TelegramUnauthorizedError

    try:
        await bot.get_me()
        await bot.delete_webhook(drop_pending_updates=False)
    except TelegramUnauthorizedError as exc:
        raise TokenRejected("Unauthorized") from exc


async def _serve(inst: _Instance) -> None:
    from backend.bot.reseller_bots.factory import build_dispatcher

    bot = _bot_factory(inst.token)
    try:
        await _preflight(bot)
        dp = build_dispatcher(inst.reseller_id)
        inst.bot = bot
        await _poller(bot, dp)
    finally:
        inst.bot = None
        with contextlib.suppress(Exception):
            await bot.session.close()


async def _wait_gone(task: asyncio.Task | None) -> None:
    if task is not None and not task.done():
        await asyncio.wait({task})


async def _run(inst: _Instance, after: asyncio.Task | None) -> None:
    """The supervisor of one reseller's bot: serve, and if it ends or breaks,
    wait and serve again, until cancelled or the token is refused."""
    await _wait_gone(after)  # never poll one token from two tasks at once
    delay = RESTART_DELAY_MIN
    while True:
        began = time.monotonic()
        try:
            await _serve(inst)
            logger.warning("reseller %s bot stopped polling; restarting", inst.reseller_id)
        except asyncio.CancelledError:
            raise
        except TokenRejected as exc:
            await _token_refused(inst, exc)
            return
        except Exception as exc:
            logger.error("reseller %s bot crashed: %s", inst.reseller_id, exc, exc_info=True)
        if time.monotonic() - began >= HEALTHY_AFTER:
            delay = RESTART_DELAY_MIN
        await asyncio.sleep(delay)
        delay = min(delay * 2, RESTART_DELAY_MAX)


async def _token_refused(inst: _Instance, exc: Exception) -> None:
    logger.error(
        "reseller %s bot token refused by Telegram (%s); the bot is switched off", inst.reseller_id, exc
    )
    try:
        switched = reseller.disable_bot(inst.reseller_id, inst.token)
    except Exception:
        logger.exception("could not switch off the bot of reseller %s", inst.reseller_id)
        return
    if not switched:
        return  # a newer token replaced this one meanwhile; its own instance decides
    row = reseller.get(inst.reseller_id)
    if row and row.get("telegram_id"):
        await main_bot.send(
            int(row["telegram_id"]),
            texts.RB_TOKEN_REFUSED.format(bot=row.get("bot_username") or "—"),
        )


def _forget(inst: _Instance, _task) -> None:
    if _instances.get(inst.reseller_id) is inst:
        del _instances[inst.reseller_id]


def _start(reseller_id: int, token: str, after: asyncio.Task | None) -> None:
    inst = _Instance(reseller_id=reseller_id, token=token)
    inst.task = asyncio.create_task(_run(inst, after), name=f"reseller-bot-{reseller_id}")
    inst.task.add_done_callback(lambda task: _forget(inst, task))
    _instances[reseller_id] = inst
    logger.info("reseller %s bot started", reseller_id)


def _token_taken(reseller_id: int, token: str) -> bool:
    """Two pollers on one token fight (Telegram answers 409 to both), and the
    main bot's own token must never be polled a second time. Refuse to start a
    bot whose token is the main bot's or is already running for someone else."""
    if token == bot_config.bot_token:
        logger.error("reseller %s has the main bot's own token; its bot is not started", reseller_id)
        return True
    for other_id, other in _instances.items():
        if other_id != reseller_id and other.token == token and is_running(other_id):
            logger.error("reseller %s has the token reseller %s already runs; its bot is not started", reseller_id, other_id)
            return True
    return False


# ------------------------------------------------------------------ public API


def is_running(reseller_id: int) -> bool:
    inst = _instances.get(reseller_id)
    return inst is not None and inst.task is not None and not inst.task.done()


def live_bot(reseller_id: int):
    """The reseller's bot while it is really polling, else None."""
    inst = _instances.get(reseller_id)
    return inst.bot if inst is not None and is_running(reseller_id) else None


def running_ids() -> list[int]:
    return sorted(rid for rid in _instances if is_running(rid))


async def apply(reseller_id: int) -> None:
    """Bring the running bot for `reseller_id` in line with its database row:
    start it for an active reseller with the bot switched on and a token,
    restart it when the token changed, stop it otherwise.

    Safe to call at any time and any number of times. The registry is changed
    before the first await, so two calls cannot both start one reseller's bot.
    """
    row = reseller.get_active(reseller_id)
    token = (row or {}).get("bot_token") or ""
    # Nested resellers are members of their parent and never have a runtime of
    # their own. Keep the guard here as well as in set_bot: persisted legacy or
    # manually edited rows must not start a second owner bot.
    wanted = bool(
        row and row.get("bot_enabled") and token and reseller.parent_of(reseller_id) is None
    )
    if wanted and _token_taken(reseller_id, token):
        wanted = False
    inst = _instances.get(reseller_id)
    alive = inst is not None and inst.task is not None and not inst.task.done()

    if alive and wanted and inst.token == token:
        return
    old = inst.task if alive else None
    if old is not None:
        old.cancel()
    _instances.pop(reseller_id, None)
    if wanted:
        _start(reseller_id, token, old)
    elif old is not None:
        await _wait_gone(old)
        logger.info("reseller %s bot stopped", reseller_id)


async def start_all() -> None:
    """Start every reseller bot the database says should run. Returns at once
    (nothing here waits on Telegram) and never raises, so it can neither delay
    nor crash the main bot; with no resellers it does nothing at all."""
    try:
        rows = reseller.list_resellers()
    except Exception:
        logger.exception("could not read the resellers; their bots stay down")
        return
    for row in rows:
        if not (row.get("bot_enabled") and row.get("bot_token")) or reseller.parent_of(row["admin_id"]) is not None:
            continue
        try:
            await apply(row["admin_id"])
        except Exception:
            logger.exception("could not start the bot of reseller %s", row.get("admin_id"))


async def stop_all() -> None:
    tasks = [inst.task for inst in _instances.values() if inst.task is not None]
    _instances.clear()
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def notify(
    reseller_id: int,
    chat_id: int,
    text: str,
    *,
    reply_markup=None,
    fallback_text: str | None = None,
    main=None,
) -> str | None:
    """Tell someone something in the reseller's world: through the reseller's own
    bot when it is up (where its inline buttons work), else through the main
    bot, with `fallback_text` and no buttons (the main bot does not handle
    them). Returns "reseller", "main" or None when nothing got through."""
    bot = live_bot(reseller_id)
    if bot is not None:
        try:
            await bot.send_message(chat_id, text, reply_markup=reply_markup)
            return "reseller"
        except Exception as exc:
            logger.warning("reseller %s bot could not message %s: %s", reseller_id, chat_id, exc)
    if await main_bot.send(chat_id, fallback_text if fallback_text is not None else text, bot=main):
        return "main"
    return None
