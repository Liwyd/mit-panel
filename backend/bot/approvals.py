"""What approving a receipt actually does.

Shared by the superadmin's Approve button and the automatic approver, so both
move exactly the same money in exactly the same way.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from aiogram import Bot

from backend.bot import black_friday, channel_reminder, texts
from backend.bot import db
from backend.bot import access_lock
# Kept as a module attribute for integrations/tests that patch the legacy
# external grant seam. Invoice approval itself is now database-atomic.
from backend.bot import panel_client
from backend.bot.billing import apply_wallet_to_debts
from backend.bot.units import bytes_to_gb
from backend.db import crud
from backend.db.engin import sessionLocal

logger = logging.getLogger(__name__)

# reviewed_by for an approval nobody pressed a button for.
AUTOMATIC = 0


@dataclass
class Outcome:
    ok: bool
    message: str
    alert: bool = False
    # Whether the receipt's buttons are now pointless and should come off.
    finished: bool = False


async def _tell(bot: Bot, chat_id: int, text: str) -> None:
    try:
        await bot.send_message(chat_id, text)
    except Exception:
        pass


def _usernames_for(telegram_id: int) -> list[str]:
    with sessionLocal() as session:
        return [a.username for a in crud.get_admins_by_telegram_id(session, telegram_id)]


async def _maybe_unlock(
    bot: Bot, admin_username: str | None, telegram_id: int | None = None
) -> None:
    """Hand access back the moment payment clears everything owed.

    The 5-minute monitor would get there eventually; doing it here means the
    admin's dashboard is usable again by the time they see the paid toast.
    Failures only delay — never block — the approval itself.
    """
    try:
        if admin_username:
            await access_lock.release_if_clear(bot, admin_username)
            return
        if telegram_id is not None:
            for username in _usernames_for(telegram_id):
                await access_lock.release_if_clear(bot, username)
    except Exception:
        logger.exception("post-payment unlock check failed")


async def approve_request(bot: Bot, request_id: int, reviewer_id: int) -> Outcome:
    req = db.get_request(request_id)
    if req is None:
        return Outcome(False, texts.NOT_FOUND, alert=True)
    if req.status != "pending":
        return Outcome(False, texts.ALREADY_HANDLED, alert=True)
    if req.kind == "invoice":
        try:
            approved = db.approve_invoice_receipt(request_id, reviewer_id)
        except ValueError as exc:
            return Outcome(False, f"{texts.PANEL_ERROR_TOAST} ({exc})", alert=True)
        if approved is None:
            return Outcome(False, texts.INVOICE_ALREADY_PAID, alert=True, finished=True)
        if req.receipt_path:
            try:
                os.unlink(req.receipt_path)
            except OSError:
                pass
        invoice = approved["invoice"]
        if invoice["traffic_gb"] > 0:
            await _tell(
                bot, req.admin_telegram_id,
                texts.USAGE_SYNC_PAID_CUSTOMER.format(
                    added_gb=approved["sale_gb"],
                    new_balance_gb=bytes_to_gb(approved["new_traffic_bytes"]),
                ),
            )
        else:
            await _tell(
                bot, req.admin_telegram_id,
                texts.INVOICE_PAID_CUSTOMER.format(id=req.invoice_id),
            )
        await _maybe_unlock(bot, invoice["admin_username"], req.admin_telegram_id)
        if invoice["traffic_gb"] > 0:
            await channel_reminder.remind_after_topup(bot, req.admin_telegram_id)
        return Outcome(True, texts.APPROVED_TOAST, finished=True)

    if req.kind == "wallet":
        approved = db.approve_wallet_deposit(request_id, reviewer_id)
        if approved is None:
            return Outcome(False, texts.ALREADY_HANDLED, alert=True)
        if req.receipt_path:
            try:
                os.unlink(req.receipt_path)
            except OSError:
                pass
        apply_wallet_to_debts(req.admin_telegram_id)
        balance = db.get_wallet_balance(req.admin_telegram_id)
        await _tell(
            bot, req.admin_telegram_id,
            texts.WALLET_DEPOSIT_APPROVED.format(amount=req.toman_amount, balance=balance),
        )
        await _maybe_unlock(bot, None, req.admin_telegram_id)
        return Outcome(True, texts.APPROVED_TOAST, finished=True)

    if req.kind == "settlement":
        try:
            remaining, applied, excess = db.settle_weekly_debt(
                telegram_id=req.admin_telegram_id, username=req.admin_username,
                payment_amount=req.toman_amount, source_type="settlement_request",
                source_id=str(request_id), cash_received_amount=req.toman_amount,
                request_id=request_id, reviewer_id=reviewer_id,
            )
        except ValueError as exc:
            return Outcome(False, f"{texts.PANEL_ERROR_TOAST} ({exc})", alert=True)
        if req.receipt_path:
            try:
                os.unlink(req.receipt_path)
            except OSError:
                pass
        if remaining > 0:
            text = texts.SETTLEMENT_PARTIAL_ADMIN.format(
                username=req.admin_username, paid=applied, remaining=remaining
            )
        elif excess:
            text = texts.SETTLEMENT_APPROVED_WITH_CREDIT.format(
                username=req.admin_username, excess=excess,
                balance=db.get_wallet_balance(req.admin_telegram_id),
            )
        else:
            text = texts.SETTLEMENT_APPROVED_ADMIN.format(username=req.admin_username)
        await _tell(bot, req.admin_telegram_id, text)
        await _maybe_unlock(bot, req.admin_username)
        return Outcome(True, texts.APPROVED_TOAST, finished=True)

    if req.kind == black_friday.KIND_SETTLEMENT:
        try:
            result = db.settle_black_friday_debt(
                telegram_id=req.admin_telegram_id, username=req.admin_username,
                paid=req.toman_amount, credit=req.bf_credit_amount or 0,
                method=black_friday.METHOD_CARD,
                source_type="bf_settlement_request", source_id=str(request_id),
                cash_received_amount=req.toman_amount,
                request_id=request_id, reviewer_id=reviewer_id,
            )
        except ValueError as exc:
            return Outcome(False, f"{texts.PANEL_ERROR_TOAST} ({exc})", alert=True)
        if req.receipt_path:
            try:
                os.unlink(req.receipt_path)
            except OSError:
                pass
        text = texts.BF_SETTLEMENT_APPROVED_ADMIN.format(
            paid=req.toman_amount, username=req.admin_username,
            cancelled=result["cancelled"],
        )
        if result["remaining"] > 0:
            text += texts.BF_SETTLEMENT_REMAINING.format(remaining=result["remaining"])
        if result["excess"]:
            text += texts.BF_SETTLEMENT_EXCESS.format(
                excess=result["excess"], balance=db.get_wallet_balance(req.admin_telegram_id)
            )
        await _tell(bot, req.admin_telegram_id, text)
        await _maybe_unlock(bot, req.admin_username)
        return Outcome(True, texts.APPROVED_TOAST, finished=True)

    if req.kind in ("topup", black_friday.KIND_TOPUP):
        try:
            approved = db.approve_topup_receipt(request_id, reviewer_id)
        except ValueError as exc:
            return Outcome(False, f"{texts.PANEL_ERROR_TOAST} ({exc})", alert=True)
        if approved is None:
            return Outcome(False, texts.ALREADY_HANDLED, alert=True)
        if req.receipt_path:
            try:
                os.unlink(req.receipt_path)
            except OSError:
                pass
        db.clear_warning_bucket(req.admin_username)
        if req.kind == black_friday.KIND_TOPUP:
            gift_gb = approved["gift_gb"]
            await _tell(
                bot, req.admin_telegram_id,
                texts.BF_TOPUP_APPROVED_ADMIN.format(
                    paid_gb=approved["paid_gb"],
                    gift_part=texts.BF_GIFT_PART.format(gift_gb=gift_gb) if gift_gb else "",
                    added_gb=req.requested_gb,
                    new_balance_gb=bytes_to_gb(approved["new_traffic_bytes"]),
                ),
            )
        else:
            await _tell(
                bot, req.admin_telegram_id,
                texts.REQUEST_APPROVED_ADMIN.format(
                    added_gb=req.requested_gb,
                    new_balance_gb=bytes_to_gb(approved["new_traffic_bytes"]),
                ),
            )
        await _maybe_unlock(bot, req.admin_username, req.admin_telegram_id)
        await channel_reminder.remind_after_topup(bot, req.admin_telegram_id)
        return Outcome(True, texts.APPROVED_TOAST, finished=True)

    # All recognized kinds are handled above with their ledger effects in one
    # SQLite transaction. Unknown kinds are left pending for a code update.
    logger.error("request #%s has an unknown kind %r", request_id, req.kind)
    return Outcome(False, texts.PANEL_ERROR_TOAST, alert=True)

async def reject_request(
    bot: Bot, request_id: int, reviewer_id: int, reason: str | None = None
) -> Outcome:
    """Reject a pending receipt using the same atomic guard as Telegram.

    The dashboard and Telegram are two review surfaces for one queue.  Keeping
    the status transition here prevents either surface from winning twice when
    two reviewers act at nearly the same time.
    """
    req = db.get_request(request_id)
    if req is None:
        return Outcome(False, texts.NOT_FOUND, alert=True)
    if not db.mark_reviewed(request_id, status="rejected", reviewed_by=reviewer_id, reason=reason):
        return Outcome(False, texts.ALREADY_HANDLED, alert=True)

    if req.receipt_path:
        try:
            os.unlink(req.receipt_path)
        except OSError:
            pass

    text = (
        texts.REQUEST_REJECTED_ADMIN_WITH_REASON.format(reason=reason)
        if reason
        else texts.REQUEST_REJECTED_ADMIN
    )
    await _tell(bot, req.admin_telegram_id, text)
    return Outcome(True, texts.REJECTED_TOAST, finished=True)
