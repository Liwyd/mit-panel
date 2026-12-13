"""Weekly invoice for the GB a reseller handed out («billed later»).

Every Friday (the cadence of backend/bot/weekly.py) each reseller gets ONE
ordinary invoice for the GB recorded in `reseller_grants` since the last one,
at their effective price per GB, addressed to their Telegram id. It is a
`usage_traffic` invoice: the volume was handed out before it was billed, so
paying it grants nothing, but the profit report still books and costs its GB.
The existing lock, reminders and receipt flow then treat it like any other.

Idempotent per week: the invoice carries the week stamp `r:YYYY-WW` and
(admin_username, week_stamp) is unique, so a second run in the same week finds
the invoice and does nothing; the grant rows are marked with the invoice id in
the same transaction that creates it, so a crash leaves either both or neither.

A metered reseller is not billed for grants at all: their usage, members'
included, is what metering invoices. Their grants are marked as covered
(`reseller_grants.invoice_id = 0`) so switching metering off later cannot
invoice the same GB a second time.

Observers are frozen like everywhere else: nothing is invoiced to them, and
their grants wait for the first week they are no longer observers.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape

from backend.bot import db, texts
from backend.bot.consumption_ledger import transaction
from backend.bot.reseller import GB, METERED_COVERED

logger = logging.getLogger(__name__)

WEEK_PREFIX = "r:"
DUE_DAYS = 7


@dataclass
class Billed:
    reseller_id: int
    username: str
    gb: float = 0.0
    amount: int = 0
    invoice_id: int | None = None
    telegram_id: int | None = None
    note: str = ""          # why nothing was invoiced, when that is news


def _pending() -> list[dict]:
    """Every reseller (active or revoked: a revoked reseller still owes what
    they handed out) with GB not yet invoiced, plus every active reseller."""
    from backend.bot.reseller import _read

    return [dict(r) for r in _read(
        "SELECT r.admin_id AS reseller_id, a.username AS username, "
        "COALESCE(a.telegram_id, r.telegram_id) AS telegram_id, r.status AS status, "
        "COALESCE((SELECT SUM(g.bytes) FROM reseller_grants g "
        "          WHERE g.reseller_id = r.admin_id AND g.invoice_id IS NULL), 0) AS pending_bytes "
        "FROM resellers r JOIN admins a ON a.id = r.admin_id "
        "WHERE r.status = 'active' OR EXISTS ("
        "  SELECT 1 FROM reseller_grants g WHERE g.reseller_id = r.admin_id AND g.invoice_id IS NULL) "
        "ORDER BY r.admin_id"
    )]


def bill_one(row: dict, stamp: str, now: datetime, price: float) -> Billed:
    """Invoice one reseller's un-invoiced grants for this week. Pure database
    work, one transaction; the caller notifies afterwards."""
    from backend.bot import metering

    result = Billed(row["reseller_id"], row["username"], telegram_id=row["telegram_id"])
    if metering.is_metered(row["reseller_id"]):
        with transaction() as conn:
            conn.execute(
                "UPDATE reseller_grants SET invoice_id = ? WHERE reseller_id = ? AND invoice_id IS NULL",
                (METERED_COVERED, row["reseller_id"]),
            )
        return result

    with transaction() as conn:
        pending = conn.execute(
            "SELECT COALESCE(SUM(bytes), 0) AS total FROM reseller_grants "
            "WHERE reseller_id = ? AND invoice_id IS NULL",
            (row["reseller_id"],),
        ).fetchone()["total"]
        if not pending:
            return result
        if conn.execute(
            "SELECT 1 FROM invoices WHERE admin_username = ? AND week_stamp = ?",
            (row["username"], stamp),
        ).fetchone():
            return result  # this week is already billed; new grants wait for the next
        if not row["telegram_id"]:
            result.note = texts.RESELLER_BILL_NO_TELEGRAM
            return result
        if not price or price <= 0:
            result.note = texts.RESELLER_BILL_NO_PRICE
            return result
        gb = pending / GB
        amount = round(gb * price)
        if amount <= 0:
            return result  # carried to the next week rather than a zero invoice
        due_at = (now + timedelta(days=DUE_DAYS)).astimezone(timezone.utc).isoformat()
        description = texts.RESELLER_INVOICE_DESCRIPTION.format(
            period=stamp[len(WEEK_PREFIX):], gb=gb, price=int(price) if float(price).is_integer() else price,
        )
        invoice_id = db.insert_invoice(
            conn, telegram_id=int(row["telegram_id"]), amount=amount, description=description,
            due_at=due_at, admin_username=row["username"], week_stamp=stamp,
            usage_gb=gb, billing_kind="usage_traffic",
        )
        conn.execute(
            "UPDATE reseller_grants SET invoice_id = ? WHERE reseller_id = ? AND invoice_id IS NULL",
            (invoice_id, row["reseller_id"]),
        )
    result.gb, result.amount, result.invoice_id = gb, amount, invoice_id
    return result


async def notify_reseller(bot, billed: Billed) -> bool:
    """Send the invoice with its pay button, as every other invoice goes out."""
    from backend.bot import keyboards
    from backend.bot.invoices import describe_due

    invoice = db.get_invoice(billed.invoice_id)
    if invoice is None or not billed.telegram_id:
        return False
    try:
        await bot.send_message(
            int(billed.telegram_id),
            texts.INVOICE_FOR_CUSTOMER.format(
                id=invoice.id, amount=invoice.amount,
                volume_line=texts.RESELLER_INVOICE_VOLUME_LINE.format(gb=billed.gb),
                description=invoice.description, due=describe_due(invoice.due_at),
            ),
            reply_markup=keyboards.pay_invoice_kb(invoice.id),
        )
        return True
    except Exception:
        return False


async def run_weekly(bot, stamp: str, now: datetime | None = None) -> int:
    """Bill every reseller for the week `stamp` (weekly.py's "YYYY-WW").

    Returns how many resellers were looked at: 0 means the panel has none, and
    the caller then leaves no trace of having run."""
    now = now or datetime.now(timezone.utc)
    week = WEEK_PREFIX + stamp
    rows = _pending()
    if not rows:
        return 0
    observers = set(db.list_observer_admins())
    lines: list[str] = []
    for row in rows:
        if row["username"] in observers:
            continue
        try:
            billed = bill_one(row, week, now, db.get_effective_price(row["username"]))
        except Exception:
            logger.exception("reseller billing failed for %s", row["username"])
            lines.append(texts.RESELLER_BILL_FAILED.format(username=escape(row["username"])))
            continue
        if billed.note:
            lines.append(texts.RESELLER_BILL_SKIPPED.format(username=escape(row["username"]), note=billed.note))
        if not billed.invoice_id:
            continue
        delivered = await notify_reseller(bot, billed)
        lines.append(texts.RESELLER_BILLED_SUPERADMIN.format(
            username=escape(row["username"]), gb=billed.gb, amount=billed.amount,
            id=billed.invoice_id, note="" if delivered else texts.RESELLER_BILL_NOT_DELIVERED,
        ))
    if lines:
        from backend.bot.config import bot_config

        for chat_id in bot_config.superadmin_id_list:
            try:
                await bot.send_message(chat_id, "\n".join(lines))
            except Exception:
                logger.warning("could not send the reseller billing report")
    return len(rows)
