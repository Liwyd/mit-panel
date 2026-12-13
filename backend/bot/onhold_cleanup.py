"""Daily cleanup of users that were created «from first connection» and never
connected.

A reseller who makes a user with the validity starting at the first connection
holds that volume for as long as the user stays unused. Rather than let it sit
forever, every such user is tracked in `onhold_users` and, once it has waited
`onhold_cleanup_days` (60) without connecting, it is deleted the way the
dashboard's own delete does it, so the volume goes back to the reseller. The
owner is warned `onhold_warn_days` (7) days before and told afterwards.

What this must never do is delete something it is not sure about:

* the user is read live from the panel before anything else; a read that fails
  (panel down, timeout, an error status) leaves every row of that panel alone,
* only a user that is still `on_hold`, has no traffic and has never been
  online, and that belongs to the tracked owner, is ever deleted,
* a user that is gone, has connected, was disabled, or changed hands just has
  its row dropped,
* one row failing is logged and skipped; nothing here raises into the loop.

It checks hourly but acts once per Tehran day per panel (a stamp in
`bot_settings`, like the other schedulers); a panel that could not be read is
simply tried again on the next hourly check.
"""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo

from aiogram import Bot

from backend.bot import db, texts
from backend.bot.units import bytes_to_gb
from backend.db import crud, engin
from backend.services.marzban.api import APIService
from backend.utils import settings_store

logger = logging.getLogger(__name__)

TEHRAN = ZoneInfo("Asia/Tehran")
# The pass runs from this Tehran hour on, once a day: a daytime hour, so the
# owners' messages arrive when they are awake.
RUN_HOUR = 11
STAMP_KEY = "onhold_cleanup_date"
CHECK_EVERY = 3600  # seconds
# Pause between two users of one panel, so the pass is never a burst.
BETWEEN_USERS = 0.2

DEFAULT_CLEANUP_DAYS = 60
DEFAULT_WARN_DAYS = 7


@dataclass(frozen=True)
class Decision:
    action: str  # "drop" | "delete" | "warn" | "keep"
    reason: str = ""
    age_days: float = 0.0
    days_left: int = 0


def limits() -> tuple[int, int]:
    """(days until deletion, days of warning before it), from the settings."""
    settings = settings_store.get_settings()

    def number(key: str, default: int) -> int:
        try:
            value = int(settings.get(key, default))
        except (TypeError, ValueError):
            return default
        return value

    cleanup = number("onhold_cleanup_days", DEFAULT_CLEANUP_DAYS)
    if cleanup < 1:
        cleanup = DEFAULT_CLEANUP_DAYS
    warn = number("onhold_warn_days", DEFAULT_WARN_DAYS)
    if warn < 0 or warn >= cleanup:
        warn = min(DEFAULT_WARN_DAYS, cleanup - 1)
    return cleanup, warn


def _parse(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        value = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _owned_by(user: dict, owner: str) -> bool:
    name = ((user.get("admin") or {}).get("username")) or ""
    return name.strip().lower() == (owner or "").strip().lower()


def decide(
    row: dict, user: dict | None, now: datetime, cleanup_days: int, warn_days: int
) -> Decision:
    """What to do with one tracked user, given what the panel reports for it.

    `user` is the panel's answer for the user: None only when the panel said
    the user does not exist. A failed read never gets here.
    """
    if user is None:
        return Decision("drop", "gone from the panel")
    if not _owned_by(user, row["owner"]):
        return Decision("drop", "now owned by someone else")
    if str(user.get("status") or "").lower() != "on_hold":
        return Decision("drop", f"no longer on hold ({user.get('status')})")
    if (user.get("used_traffic") or 0) > 0 or user.get("online_at"):
        return Decision("drop", "has connected")

    created = _parse(row.get("created_at"))
    if created is None:
        return Decision("keep", "unreadable created_at")
    age = (now - created).total_seconds() / 86400
    if age >= cleanup_days:
        return Decision("delete", "waited long enough", age)
    if age >= cleanup_days - warn_days and not row.get("warned_at"):
        return Decision("warn", "close to deletion", age, max(1, math.ceil(cleanup_days - age)))
    return Decision("keep", "still waiting", age)


async def _dm(bot: Bot, telegram_id: int | None, text: str) -> bool:
    """True when there was nobody to tell or the message went out."""
    if not telegram_id:
        return True
    try:
        await bot.send_message(telegram_id, text)
        return True
    except Exception as exc:  # blocked bot, deleted chat, network
        logger.info("on-hold notice not delivered to %s: %s", telegram_id, exc)
        return False


async def _delete(bot: Bot, row: dict, user: dict, cleanup_days: int) -> bool:
    """Delete one user through the dashboard's own delete, as its owner, so the
    traffic return, the metered and consumption ledgers and the user list cache
    all behave exactly as for a manual delete. True once the user is gone."""
    from backend.services import task_handler  # imports the bot package

    owner, username, panel = row["owner"], row["username"], row["panel"]
    limit = int(user.get("data_limit") or 0)
    with engin.sessionLocal() as session:
        admin = crud.get_admin_by_username(session, owner)
        if admin is None:
            db.drop_onhold_user(panel, username)
            logger.info("on-hold cleanup: owner %s of %s no longer exists", owner, username)
            return False
        telegram_id = admin.telegram_id
        before = int(admin.traffic or 0)

        result = await task_handler.delete_a_user(owner, username, session, refund_unused=True)

        if getattr(result, "success", False) is not True:
            code = getattr(result, "status_code", None)
            if code == 404:
                db.drop_onhold_user(panel, username)
            logger.warning(
                "on-hold cleanup: could not delete %s of %s (status %s)", username, owner, code
            )
            return False

        session.refresh(admin)
        returned = max(0, min(int(admin.traffic or 0) - before, limit))

    db.drop_onhold_user(panel, username)
    logger.info(
        "on-hold cleanup: deleted %s of %s after %d days, %d bytes returned",
        username, owner, cleanup_days, returned,
    )
    safe = escape(username)
    if returned > 0:
        text = texts.ONHOLD_DELETED.format(
            username=safe, days=cleanup_days, gb=bytes_to_gb(returned)
        )
    else:
        text = texts.ONHOLD_DELETED_NO_RETURN.format(username=safe, days=cleanup_days)
    await _dm(bot, telegram_id, text)
    return True


async def _warn(bot: Bot, row: dict, decision: Decision) -> bool:
    with engin.sessionLocal() as session:
        admin = crud.get_admin_by_username(session, row["owner"])
        telegram_id = admin.telegram_id if admin else None
    text = texts.ONHOLD_WARNING.format(
        username=escape(row["username"]), days_left=decision.days_left
    )
    if not await _dm(bot, telegram_id, text):
        return False  # not marked: tomorrow's pass tries again
    db.mark_onhold_warned(row["panel"], row["username"])
    return True


def _panel_api(panel_name: str):
    """A sudo client for the panel, or None when there is nothing to do there.
    Raises nothing; a missing panel row means its users are out of reach, so
    they are left for a later pass."""
    with engin.sessionLocal() as session:
        panel = crud.get_panel_by_name(session, panel_name)
        if panel is None or panel.panel_type != "marzban" or not panel.is_active:
            return None
        return APIService(url=panel.url, username=panel.username, password=panel.password)


async def run_once(bot: Bot, now: datetime | None = None, panels: set[str] | None = None) -> dict:
    """One pass over the tracked users (of `panels`, or of every panel).

    Returns counts, plus `unreadable`: the panels whose users could not be read
    this time, which the caller must not count as done.
    """
    now = now or datetime.now(timezone.utc)
    cleanup_days, warn_days = limits()
    summary = {
        "dropped": 0, "warned": 0, "deleted": 0, "kept": 0, "failed": 0, "unreadable": set(),
    }

    by_panel: dict[str, list[dict]] = {}
    for row in db.list_onhold_users():
        if panels is None or row["panel"] in panels:
            by_panel.setdefault(row["panel"], []).append(row)

    for panel_name, rows in by_panel.items():
        api = _panel_api(panel_name)
        if api is None:
            logger.info("on-hold cleanup: panel %s unavailable, skipping %d user(s)", panel_name, len(rows))
            continue
        for index, row in enumerate(rows):
            if index:
                await asyncio.sleep(BETWEEN_USERS)
            try:
                user = await api.get_billing_user(row["username"])
            except Exception as exc:
                # Not knowing is not the same as "gone": touch nothing here.
                summary["unreadable"].add(panel_name)
                logger.warning(
                    "on-hold cleanup: could not read %s on %s, leaving the panel's users alone: %s",
                    row["username"], panel_name, exc,
                )
                break
            try:
                decision = decide(row, user, now, cleanup_days, warn_days)
                if decision.action == "drop":
                    db.drop_onhold_user(panel_name, row["username"])
                    summary["dropped"] += 1
                elif decision.action == "delete":
                    summary["deleted" if await _delete(bot, row, user, cleanup_days) else "failed"] += 1
                elif decision.action == "warn":
                    summary["warned" if await _warn(bot, row, decision) else "failed"] += 1
                else:
                    summary["kept"] += 1
            except Exception:
                summary["failed"] += 1
                logger.exception("on-hold cleanup failed for %s on %s", row["username"], panel_name)
    return summary


async def tick(bot: Bot) -> None:
    now = datetime.now(TEHRAN)
    if now.hour < RUN_HOUR:
        return
    stamp = now.strftime("%Y-%m-%d")
    # One stamp per panel: a panel that was down is retried on the next hourly
    # check without re-reading the panels that already ran today.
    due = {
        row["panel"]
        for row in db.list_onhold_users()
        if db.get_setting(f"{STAMP_KEY}:{row['panel']}") != stamp
    }
    if not due:
        return
    summary = await run_once(bot, panels=due)
    for panel in due - summary["unreadable"]:
        db.set_setting(f"{STAMP_KEY}:{panel}", stamp)
    logger.info("on-hold cleanup: %s", summary)


async def run_onhold_cleanup(bot: Bot) -> None:
    while True:
        try:
            await tick(bot)
        except Exception as exc:  # never let one bad pass kill the loop
            logger.error("on-hold cleanup failed: %s", exc)
        await asyncio.sleep(CHECK_EVERY)
