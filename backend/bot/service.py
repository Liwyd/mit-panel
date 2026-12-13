"""Bot lifecycle manager — starts the Telegram bot as a background task
within the FastAPI process.

The bot is disabled when BOT_TOKEN is empty, which is the default for
existing installations that haven't configured the top-up bot yet.
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial

from backend.bot.config import bot_config

logger = logging.getLogger(__name__)

_bot_task: asyncio.Task | None = None
_resellers_task: asyncio.Task | None = None

# A background loop that ever exits on its own would otherwise stay dead for
# good — one unexpected exception outside a loop's own try/except has already
# silently stopped a billing scheduler in production. Restart it, loudly.
SUPERVISOR_RESTART_DELAY = 5.0


def is_running() -> bool:
    """Whether this process currently has an active bot supervisor task."""
    return _bot_task is not None and not _bot_task.done()


async def _supervised(name: str, runner) -> None:
    """Run a background loop, restarting it if it ever exits unexpectedly."""
    while True:
        try:
            await runner()
            logger.warning("background task %s exited; restarting", name)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error(
                "background task %s crashed: %s", name, exc, exc_info=True
            )
        await asyncio.sleep(SUPERVISOR_RESTART_DELAY)


def _attach_routers(dp, routers) -> None:
    """Attach the bot's routers to a dispatcher, restart-safe.

    The routers are module-level singletons, so they outlive the dispatcher of
    a dead attempt and keep pointing at it — and aiogram refuses to attach a
    router twice. Without detaching, every supervised restart would die here
    and the bot would stay dark for good, which is the one failure the
    supervisor exists to prevent (seen in production: 'Router is already
    attached' on every container restart since the supervisor was added).
    aiogram's public setter forbids None, so the detach has to clear the
    private pointer; the pin in pyproject.toml keeps this honest.
    """
    for router in routers:
        if router.parent_router is not None:
            router._parent_router = None
        dp.include_router(router)


async def _run_bot() -> None:
    """Entry point for the bot background task."""
    from aiogram import Bot, Dispatcher
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode
    from aiogram.fsm.storage.memory import MemoryStorage

    from backend.bot import db
    from backend.bot.consumption import run_scheduler as run_consumption_scheduler
    from backend.bot.metering import run_scheduler as run_metering_scheduler
    from backend.bot import access_lock
    from backend.bot.middlewares import ForceJoinMiddleware
    from backend.bot.maintenance import run_scheduler as run_maintenance_scheduler
    from backend.bot.digest import run_digest_scheduler
    from backend.bot.forecast import run_forecast_scheduler
    from backend.bot.warnings import run_warning_scanner
    from backend.bot.weekly import run_weekly_scheduler
    from backend.bot.auto_approve import run_auto_approver
    from backend.bot.usage_sync import run_usage_sync
    from backend.bot.onhold_cleanup import run_onhold_cleanup

    if not bot_config.bot_token:
        return

    logger.info("Starting Telegram top-up bot...")
    db.init_db()

    # Apply dashboard-managed copy before importing routers.  Reply-keyboard
    # filters are compiled during router registration, so this order matters.
    from backend.bot.content import apply_text_overrides

    apply_text_overrides()

    from backend.bot.routers import all_routers

    bot = Bot(
        token=bot_config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    dp = Dispatcher(storage=MemoryStorage())
    force_join = ForceJoinMiddleware()
    dp.message.outer_middleware(force_join)
    dp.callback_query.outer_middleware(force_join)
    _attach_routers(dp, all_routers)

    # The resellers' own bots come up beside this one, once the main bot's
    # setup is done. They are isolated tasks: starting them is never awaited
    # here and can neither delay nor crash this bot.
    _start_reseller_bots()

    logger.info("Bot polling starting")
    # Keep updates Telegram queued while a brief process restart is in flight.
    # Receipt callbacks/messages are idempotent downstream, so replaying them
    # is safe; dropping them would permanently lose customer payments.
    await bot.delete_webhook(drop_pending_updates=False)

    background = [
        asyncio.create_task(_supervised("maintenance_scheduler", partial(run_maintenance_scheduler, bot))),
        asyncio.create_task(_supervised("warning_scanner", partial(run_warning_scanner, bot))),
        asyncio.create_task(_supervised("weekly_scheduler", partial(run_weekly_scheduler, bot))),
        asyncio.create_task(_supervised("consumption_scheduler", partial(run_consumption_scheduler, bot))),
        asyncio.create_task(_supervised("metering_scheduler", partial(run_metering_scheduler, bot))),
        asyncio.create_task(_supervised("forecast_scheduler", partial(run_forecast_scheduler, bot))),
        asyncio.create_task(_supervised("auto_approver", partial(run_auto_approver, bot))),
        asyncio.create_task(_supervised("usage_sync", partial(run_usage_sync, bot))),
        asyncio.create_task(_supervised("digest_scheduler", partial(run_digest_scheduler, bot))),
        asyncio.create_task(_supervised("access_lock", partial(access_lock.run_access_lock_monitor, bot))),
        asyncio.create_task(_supervised("onhold_cleanup", partial(run_onhold_cleanup, bot))),
    ]
    try:
        await dp.start_polling(bot)
    finally:
        for task in background:
            task.cancel()
        await bot.session.close()
        logger.info("Bot polling stopped")


def _start_reseller_bots() -> None:
    """Start every reseller's bot in the background. Never raises."""
    global _resellers_task
    try:
        from backend.bot import reseller_runtime

        if _resellers_task is None or _resellers_task.done():
            _resellers_task = asyncio.create_task(reseller_runtime.start_all())
    except Exception:
        logger.exception("could not start the reseller bots; the main bot goes on without them")


def start_bot() -> None:
    """Create the asyncio task (called from FastAPI startup)."""
    global _bot_task
    if not bot_config.bot_token:
        logger.info("BOT_TOKEN not set — top-up bot disabled")
        return
    # The main bot task is supervised like every background loop. An unsupervised
    # task that dies is held alive by this module's reference, so asyncio never
    # reports "exception was never retrieved" — the bot would be gone with zero
    # log lines, and receipts would silently stop reaching the superadmins.
    _bot_task = asyncio.create_task(_supervised("telegram_bot", _run_bot))
    logger.info("Top-up bot task created")


async def stop_bot() -> None:
    """Gracefully stop the bot (called from FastAPI shutdown), and with it the
    resellers' bots."""
    global _bot_task
    if _bot_task and not _bot_task.done():
        _bot_task.cancel()
        try:
            await _bot_task
        except asyncio.CancelledError:
            pass
        _bot_task = None
        logger.info("Top-up bot stopped")
    try:
        from backend.bot import reseller_runtime

        await reseller_runtime.stop_all()
    except Exception:
        logger.exception("could not stop the reseller bots cleanly")
