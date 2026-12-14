"""The money side of a reseller bot's card top-up. No Telegram in here.

A member quotes volume at their reseller's own price (less a discount code and
the occasion the reseller opted in to), pays card-to-card and sends the receipt;
that becomes a `reseller_topups` row that waits for the reseller. Approving it
grants the volume through `reseller.grant_volume`, which writes the ledger row
for the weekly bill; the row's status flips in that same transaction, so
approving twice grants once.
"""

from __future__ import annotations

import logging
import math
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from backend.bot import db, reseller
from backend.bot.config import bot_config
from backend.bot.consumption_ledger import transaction

logger = logging.getLogger(__name__)

PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
# One person cannot bury the reseller's queue under receipts.
MAX_PENDING_PER_PAYER = 5

_NUMBER = re.compile(r"\d+(?:\.\d+)?", re.ASCII)


class TopupError(Exception):
    """Refused; nothing changed. `code` picks the text the bot shows."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class Quote:
    gb: float
    list_amount: int  # toman, no code
    percent: int  # the discount code's
    amount: int  # toman to pay
    code: str | None
    occasion_percent: int = 0  # the occasion's, on top of the code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ------------------------------------------------------------------ what the member typed


def parse_number(text) -> float | None:
    """A positive number as people type it here: Persian or Arabic digits, `,`
    `،` or `٫` for the point. No signs, no exponents, nothing else."""
    value = str(text or "").translate(reseller._PERSIAN_DIGITS)
    value = value.replace("٫", ".").replace(",", ".").replace("،", ".").strip()
    if not _NUMBER.fullmatch(value):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def limits(row: dict) -> tuple[float, float]:
    """The smallest and largest GB per top-up: the reseller's own, else the
    panel-wide bot settings."""
    low = row.get("min_gb")
    high = row.get("max_gb")
    low = float(low) if low else float(bot_config.min_gb)
    high = float(high) if high else float(bot_config.max_gb)
    return low, max(high, low)


def readiness(row: dict) -> str | None:
    """Why this reseller's bot cannot take a top-up yet, or None when it can.
    The three things a payment needs: someone to approve it, a card to pay
    into and a price to pay."""
    if not row.get("telegram_id"):
        return "no_owner"
    if not row.get("card_number"):
        return "no_card"
    if not row.get("price_per_gb"):
        return "no_price"
    return None


def find_code(reseller_id: int, text) -> dict | None:
    """An enabled discount code of THIS reseller, matched the way codes are
    stored (upper case); anything malformed is simply "no such code"."""
    try:
        code = reseller.clean_code(text)
    except reseller.ResellerError:
        return None
    for row in reseller.list_codes(reseller_id):
        if row["code"] == code and row["enabled"]:
            return row
    return None


def occasion_for(row: dict) -> int:
    """The occasion discount this reseller's prices carry right now (0 when they
    did not opt in or none runs). A failed read is "no occasion": a quote must
    never fail because the occasion could not be looked up."""
    try:
        return int(reseller.occasion_discount_percent(row) or 0)
    except Exception:
        logger.warning("could not read the occasion discount of reseller %s", row.get("admin_id"), exc_info=True)
        return 0


def quote(row: dict, gb: float, code: dict | None = None, occasion_percent: int = 0) -> Quote:
    """price = gb x price per GB x (1 - code/100) x (1 - occasion/100), in whole
    toman, halves up. The two discounts multiply (a code is taken off the
    occasion's price, not added to it) and the result is rounded once, at the end."""
    gross = Decimal(str(gb)) * Decimal(str(row["price_per_gb"]))
    percent = int(code["percent"]) if code else 0
    occasion = max(0, min(90, int(occasion_percent or 0)))
    net = gross * (100 - percent) * (100 - occasion) / 10_000
    whole = Decimal(1)
    return Quote(
        gb=float(gb),
        list_amount=int(gross.quantize(whole, ROUND_HALF_UP)),
        percent=percent,
        amount=max(1, int(net.quantize(whole, ROUND_HALF_UP))),
        code=code["code"] if code else None,
        occasion_percent=occasion,
    )


# ------------------------------------------------------------------ the queue


def create(row: dict, member: dict, telegram_id: int, q: Quote, file_id: str | None) -> int:
    """Queue a receipt. The pending cap is checked in the same transaction as
    the insert, so concurrent photos cannot slip past it."""
    with transaction() as conn:
        pending = conn.execute(
            "SELECT COUNT(*) AS n FROM reseller_topups "
            "WHERE reseller_id = ? AND telegram_id = ? AND status = 'pending'",
            (row["admin_id"], telegram_id),
        ).fetchone()["n"]
        if pending >= MAX_PENDING_PER_PAYER:
            raise TopupError("too_many")
        cur = conn.execute(
            "INSERT INTO reseller_topups (reseller_id, admin_id, telegram_id, gb, amount, code, "
            "status, file_id, created_at) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (row["admin_id"], member["admin_id"], telegram_id, q.gb, q.amount, q.code, file_id, _now()),
        )
        return cur.lastrowid


def get(reseller_id: int, topup_id: int) -> dict | None:
    """A top-up of THIS reseller, or None: another reseller's row, and one that
    does not exist, are the same answer."""
    with closing(db._connect()) as conn:
        found = conn.execute(
            "SELECT t.*, a.username AS username FROM reseller_topups t "
            "LEFT JOIN admins a ON a.id = t.admin_id WHERE t.id = ? AND t.reseller_id = ?",
            (topup_id, reseller_id),
        ).fetchone()
    return dict(found) if found else None


def list_pending(reseller_id: int, limit: int = 10) -> list[dict]:
    with closing(db._connect()) as conn:
        rows = conn.execute(
            "SELECT t.*, a.username AS username FROM reseller_topups t "
            "LEFT JOIN admins a ON a.id = t.admin_id "
            "WHERE t.reseller_id = ? AND t.status = 'pending' ORDER BY t.id LIMIT ?",
            (reseller_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def pending_count(reseller_id: int) -> int:
    with closing(db._connect()) as conn:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM reseller_topups WHERE reseller_id = ? AND status = 'pending'",
            (reseller_id,),
        ).fetchone()["n"]


def approve(reseller_id: int, topup_id: int) -> tuple[dict, dict]:
    """Grant the volume and close the row, atomically. Returns (row, grant).

    Raises TopupError("not_found") for a row that is not this reseller's,
    TopupError("already_reviewed") on a second approval or after a rejection
    (nothing granted again), and reseller.ResellerError when the member is no
    longer theirs (the row stays pending so it can still be rejected)."""
    row = get(reseller_id, topup_id)
    if row is None:
        raise TopupError("not_found")
    if row["status"] != PENDING:
        raise TopupError("already_reviewed")

    def claim(conn) -> None:
        done = conn.execute(
            "UPDATE reseller_topups SET status = 'approved', reviewed_at = ? "
            "WHERE id = ? AND reseller_id = ? AND status = 'pending'",
            (_now(), topup_id, reseller_id),
        )
        if done.rowcount != 1:
            raise TopupError("already_reviewed")
        if row["code"]:
            conn.execute(
                "UPDATE reseller_codes SET uses = uses + 1 WHERE reseller_id = ? AND code = ?",
                (reseller_id, row["code"]),
            )

    grant = reseller.grant_volume(
        reseller_id, row["admin_id"], row["gb"], source="topup", claim=claim
    )
    return dict(row, status=APPROVED), grant


def reject(reseller_id: int, topup_id: int) -> dict:
    """Close the row as rejected; nothing is granted."""
    row = get(reseller_id, topup_id)
    if row is None:
        raise TopupError("not_found")
    with transaction() as conn:
        done = conn.execute(
            "UPDATE reseller_topups SET status = 'rejected', reviewed_at = ? "
            "WHERE id = ? AND reseller_id = ? AND status = 'pending'",
            (_now(), topup_id, reseller_id),
        )
        if done.rowcount != 1:
            raise TopupError("already_reviewed")
    return dict(row, status=REJECTED)
