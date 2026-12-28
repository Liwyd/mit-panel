"""Lock a reseller out of MIT Panel's dashboard while they owe money.

A lock swaps only the local bcrypt hash behind the admin's MIT Panel login
for a hash of a known password (``LOCK_PASSWORD``) and keeps the exact
original hash in the bot database, so payment restores byte-for-byte what
the admin had. Marzban is deliberately never contacted: the reseller's
Marzban password — and everything that runs on it, from sales bots to the
user sync — stays exactly as it was, in the exact order Marzban already has.

The lock row is written before the hash is flipped, so a crash between the
two can only ever leave an admin who is guarded but whose password still
works — never one who can log in with the lock password and no record of
how to get out. Releases restore the hash first and drop the row second,
so a half-finished release leaves the lock in place to be retried.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot

from backend.auth.hash import hash_password, verify_password
from backend.bot import db
from backend.bot import texts
from backend.bot.config import bot_config
from backend.db import crud
from backend.db.engin import sessionLocal

logger = logging.getLogger(__name__)

# Written into MIT Panel's local login hash while locked. Known by design:
# the guard at login rejects it, and the superadmin can always unlock from
# the dashboard even if every notification was lost.
LOCK_PASSWORD = "mitlockedpass"

# How long an invoice or overdue stamp must exist before it locks anything.
# Instant locks would punish an admin for the seconds between Friday's
# settlement and their payment attempt.
LOCK_GRACE = timedelta(hours=12)

# The monitor's own period; payment approvals also release immediately, so
# this is the safety net, not the only path back in.
TICK_SECONDS = 300

_REASON_FA = {
    "unpaid_invoice": "فاکتور پرداخت‌نشده",
    "unpaid_debt": "بدهی هفتگی پرداخت‌نشده",
}

# A reseller («نماینده») locking one of their own sub-admins. It is the
# reseller's decision, not a billing one: nothing in this module's money-driven
# reconcile may ever release it, and only the reseller (or an explicit
# superadmin unlock) takes it off.
RESELLER_REASON = "reseller"


def is_reseller_lock(row: dict | None) -> bool:
    return bool(row) and row.get("reason") == RESELLER_REASON


def financial_unlock_token(row: dict) -> str:
    """Compact version marker for the exact lock represented by a notice."""
    raw = "\0".join(str(row.get(key, "")) for key in (
        "admin_username", "locked_at", "reason"
    ))
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _age_reached(stamp: str | None) -> bool:
    """Whether an ISO timestamp is at least LOCK_GRACE old.

    A missing stamp never locks: an invoice with no due date is open-ended
    by choice, and an un-stamped debt has never been through a settlement —
    either way, guessing would lock the wrong people.
    """
    if not stamp:
        return False
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        logger.error("unparseable timestamp in lock check: %r", stamp)
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - when >= LOCK_GRACE


def _username_for_telegram_id(telegram_id: int) -> str | None:
    """The single admin behind a Telegram id, if there is exactly one."""
    with sessionLocal() as session:
        admins = crud.get_admins_by_telegram_id(session, telegram_id)
    return admins[0].username if len(admins) == 1 else None


def has_obligation(admin_username: str) -> bool:
    """Whether this admin currently meets the lock criteria.

    Same predicate that would lock them (past-due invoice or overdue debt,
    both past the grace) — not "any pending invoice", so an admin whose only
    remaining bills still have days to run is never held. Exemption is not
    considered here: it suppresses locking, never releases a lock.
    """
    return admin_username in _obligated()


def _obligated() -> dict[str, str]:
    """Admins past the grace period on an invoice or debt: username -> reason.

    An invoice only counts once its own due_at has passed (plus grace) —
    locking on invoice age alone would slam the dashboard shut seconds after
    a 12-hour-old invoice that isn't due for a week.
    """
    obligated: dict[str, str] = {}
    for debt in db.list_outstanding_debts():
        username = debt["username"]
        if not username:
            continue
        if _age_reached(debt.get("overdue_since")):
            obligated[username] = "unpaid_debt"
    for invoice in db.list_pending_invoices():
        owner = invoice.admin_username or _username_for_telegram_id(
            invoice.telegram_id
        )
        if not owner or owner in obligated:
            continue
        if _age_reached(invoice.due_at):
            obligated[owner] = "unpaid_invoice"
    return obligated


async def _notify_superadmins(bot: Bot, text: str, reply_markup=None) -> None:
    for admin_id in bot_config.superadmin_id_list:
        try:
            await bot.send_message(admin_id, text, reply_markup=reply_markup)
        except Exception:
            pass


async def _notify_admin(bot: Bot, admin_username: str, text: str) -> None:
    with sessionLocal() as session:
        admin = crud.get_admin_by_username(session, admin_username)
    if not admin or not admin.telegram_id:
        return
    try:
        await bot.send_message(admin.telegram_id, text)
    except Exception:
        pass


async def lock_admin(
    bot: Bot | None, admin_username: str, reason: str = "unpaid_invoice"
) -> bool:
    """Lock one admin's MIT Panel login; False if anything prevented it.

    `bot` may be None only for the reseller reason, which tells nobody over
    Telegram: the member sees why on the login page instead."""
    # Observers are exempt from billing locks; a reseller's own lock is not one.
    if reason != RESELLER_REASON and db.is_observer_admin(admin_username):
        return False
    if db.get_admin_lock(admin_username):
        return False  # already locked — idempotent

    with sessionLocal() as session:
        admin = crud.get_admin_by_username(session, admin_username)
        if admin is None:
            return False
        admin_id = admin.id
        if not admin.hashed_password:
            logger.error(
                "cannot lock %s: no stored login hash to lock or restore",
                admin_username,
            )
            return False
        original_hash = admin.hashed_password
        # The row-was-missing check above already ran, so MIT Panel holding the
        # lock password here means the restore copy is gone. Loudly, because
        # unlocking now means inventing a password. A hash passlib can't even
        # parse is not the lock password and restores fine as a raw string.
        try:
            already_locked = verify_password(LOCK_PASSWORD, admin.hashed_password)
        except Exception:
            already_locked = False
        if already_locked:
            logger.error(
                "%s already has the lock password and no recorded original; "
                "leaving as-is — unlock from the dashboard",
                admin_username,
            )
            return False

    # Row first, hash second: a crash in between leaves a guarded admin whose
    # password still works, never an admin who can log in with the lock
    # password and no record of how to get out.
    db.upsert_admin_lock(admin_username, original_hash, reason)
    try:
        with sessionLocal() as session:
            admin = crud.get_admin_by_username(session, admin_username)
            if admin is None:
                raise RuntimeError("admin vanished mid-lock")
            admin.hashed_password = hash_password(LOCK_PASSWORD)
            session.commit()
    except Exception:
        logger.exception("local write failed while locking %s", admin_username)
        db.delete_admin_lock(admin_username)
        return False

    logger.info("locked admin %s (reason: %s)", admin_username, reason)
    # The reason is what login shows in place of "incorrect password", and the
    # badge the Admins page reads. Written after the hash swap and on its own
    # transaction: the swap is what actually keeps this admin out, so a failure
    # here only costs the nicer message — never the lock itself.
    try:
        with sessionLocal() as session:
            admin = crud.get_admin_by_username(session, admin_username)
            if admin is not None:
                admin.suspended_reason = reason
                session.commit()
    except Exception:
        logger.warning(
            "could not record the suspension reason of %s", admin_username,
            exc_info=True,
        )
    if reason == RESELLER_REASON:
        return True
    current_lock = db.get_admin_lock(admin_username)
    markup = None
    if current_lock is not None and not is_reseller_lock(current_lock):
        from backend.bot.keyboards import financial_lock_unlock_kb

        markup = financial_lock_unlock_kb(
            admin_id, financial_unlock_token(current_lock)
        )
    await _notify_superadmins(
        bot,
        texts.ACCESS_LOCKED_SUPERADMIN.format(
            username=admin_username, reason=_REASON_FA.get(reason, reason)
        ),
        reply_markup=markup,
    )
    await _notify_admin(bot, admin_username, texts.ACCESS_LOCKED_ADMIN)
    return True


async def lock_by_reseller(admin_username: str) -> bool:
    """A reseller locks one of their members (never notifies over Telegram)."""
    return await lock_admin(None, admin_username, RESELLER_REASON)


async def unlock_by_reseller(admin_username: str) -> str:
    """Release a lock only if the reseller put it there.

    Returns ``"unlocked"``, ``"not_locked"``, ``"not_reseller_lock"`` (a billing
    lock: the reseller has no say over it) or ``"failed"``.
    """
    row = db.get_admin_lock(admin_username)
    if row is None:
        return "not_locked"
    if not is_reseller_lock(row):
        return "not_reseller_lock"
    return "unlocked" if await release_admin(None, admin_username) else "failed"


async def release_admin(bot: Bot | None, admin_username: str) -> bool:
    """Restore the exact original login hash and clear the lock.

    Hash first, row second: if the write fails the row stays and the next
    tick simply retries, rather than an unlocked-by-row admin whose password
    is still the lock one.
    """
    row = db.get_admin_lock(admin_username)
    if row is None:
        return False

    with sessionLocal() as session:
        admin = crud.get_admin_by_username(session, admin_username)
        if admin is None:
            logger.warning(
                "dropping lock for %s: admin no longer exists", admin_username
            )
            db.delete_admin_lock(admin_username)
            return False
        admin.hashed_password = row["original_hashed_password"]
        session.commit()
    db.delete_admin_lock(admin_username)

    # Clearing the reason rides after the restore, for the same reason the
    # lock sets it after the swap. A failure here can only leave a stale
    # reason behind, and login only ever shows a reason while the lock row is
    # still there — so it can never keep an unlocked admin out.
    try:
        with sessionLocal() as session:
            admin = crud.get_admin_by_username(session, admin_username)
            if admin is not None and admin.suspended_reason:
                admin.suspended_reason = None
                session.commit()
    except Exception:
        logger.warning(
            "could not clear the suspension reason of %s", admin_username,
            exc_info=True,
        )

    logger.info("released admin %s", admin_username)
    if is_reseller_lock(row):
        return True
    await _notify_superadmins(
        bot, texts.ACCESS_UNLOCKED_SUPERADMIN.format(username=admin_username)
    )
    await _notify_admin(bot, admin_username, texts.ACCESS_UNLOCKED_ADMIN)
    return True


async def release_if_clear(bot: Bot, admin_username: str) -> bool:
    """Called straight after money lands: unlock now if nothing is still owed."""
    row = db.get_admin_lock(admin_username)
    if row is None:
        return False
    if is_reseller_lock(row):
        return False  # paying an invoice does not lift a reseller's lock
    if has_obligation(admin_username):
        return False
    return await release_admin(bot, admin_username)


async def force_release_if_locked(bot: Bot, admin_username: str) -> bool:
    """Unlock regardless of what is still owed (observer marking, manual fix)."""
    row = db.get_admin_lock(admin_username)
    if row is None:
        return False
    if is_reseller_lock(row):
        return False  # only the reseller or manual_unlock takes that one off
    return await release_admin(bot, admin_username)


async def manual_unlock(bot: Bot, admin_username: str) -> str:
    """Superadmin override: restore now and suppress re-locking until clean.

    Returns ``"unlocked"`` (restored + exempt), ``"no_lock"`` (nothing to
    restore), ``"failed"`` (the restore did not go through, so no exemption —
    an exemption on top of a live lock would just confuse things) or
    ``"unknown"`` (no such admin). The exemption is dropped by the next tick
    that finds the admin no longer meets the lock criteria, so the next
    genuinely overdue bill locks them again as usual.
    """
    with sessionLocal() as session:
        admin = crud.get_admin_by_username(session, admin_username)
    if admin is None:
        return "unknown"
    if db.get_admin_lock(admin_username) is None:
        return "no_lock"
    if not await release_admin(bot, admin_username):
        return "failed"
    db.set_lock_exempt(admin_username)
    logger.info("manually unlocked admin %s (re-lock suppressed until clean)", admin_username)
    return "unlocked"


async def unlock_notified_financial_lock(
    bot: Bot, admin_username: str, token: str
) -> str:
    """Unlock only the current financial lock named by its notification."""
    row = db.get_admin_lock(admin_username)
    if row is None or is_reseller_lock(row):
        return "stale"
    if not token or financial_unlock_token(row) != token:
        return "stale"
    return await manual_unlock(bot, admin_username)


async def tick(bot: Bot) -> None:
    """One full reconcile: release the settled, lock the newly overdue."""
    # A superadmin override outlives settlement of the bills it covered; the
    # moment nothing is lock-worthy anymore it means nothing, so drop it.
    for username in db.list_lock_exempt():
        try:
            if not has_obligation(username):
                db.clear_lock_exempt(username)
        except Exception:
            logger.exception("exemption cleanup failed for %s", username)

    for row in db.list_admin_locks():
        username = row["admin_username"]
        if is_reseller_lock(row):
            continue  # not ours to release: no money decides it
        try:
            if db.is_observer_admin(username):
                await force_release_if_locked(bot, username)
            elif not has_obligation(username):
                await release_admin(bot, username)
        except Exception:
            logger.exception("release reconcile failed for %s", username)

    for username, reason in _obligated().items():
        try:
            if db.is_observer_admin(username):
                continue
            if db.is_lock_exempt(username):
                continue
            if db.get_admin_lock(username):
                continue
            await lock_admin(bot, username, reason)
        except Exception:
            logger.exception("lock reconcile failed for %s", username)


async def run_access_lock_monitor(bot: Bot) -> None:
    """The supervised loop's entry point: tick, wait, tick again."""
    while True:
        await tick(bot)
        await asyncio.sleep(TICK_SECONDS)
