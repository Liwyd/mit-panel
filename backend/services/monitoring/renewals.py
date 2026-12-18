"""Monthly server expenses, booked in Tehran on their Gregorian renewal day.

A quote fetched on the renewal day is retained with its source timestamp.
Missed days without a saved quote remain pending. A later spot rate is never
used to rewrite an earlier expense.
"""

from __future__ import annotations

import asyncio
import calendar
import hashlib
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from backend.bot import db, maintenance
from backend.utils.logger import logger

TEHRAN = ZoneInfo("Asia/Tehran")
CURRENCIES = ("TOMAN", "USD", "EUR")
_retry_after: dict[str, float] = {}


def today(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(TEHRAN).date()


def identity(token: str) -> str:
    # Tokens distinguish a new server from an older server whose integer ID
    # SQLite reused. Never persist or return the token itself.
    return hashlib.sha256(token.encode()).hexdigest()


def occurrence(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def next_date(on: date, day: int) -> date:
    candidate = occurrence(on.year, on.month, day)
    if candidate >= on:
        return candidate
    year, month = divmod(on.year * 12 + on.month, 12)
    return occurrence(year, month + 1, day)


def _cost(amount: str, rate: Decimal) -> int:
    return int((Decimal(amount) * rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _book_due(conn, config, name: str, through: date) -> None:
    due = date.fromisoformat(config["next_due"])
    while due <= through:
        currency = config["currency"]
        rate = Decimal(1) if currency == "TOMAN" else None
        conn.execute(
            """INSERT OR IGNORE INTO server_renewals
               (server_id, server_identity, server_name, renewal_date, amount, currency,
                rate_toman, cost_toman, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (config["server_id"], config["server_identity"], name, due.isoformat(),
             config["amount"], currency, str(rate) if rate else None,
             _cost(config["amount"], rate) if rate else None, "recorded" if rate else "pending"),
        )
        due = next_date(due + timedelta(days=1), config["day"])
    conn.execute("UPDATE server_renewal_config SET next_due = ? WHERE server_id = ?",
                 (due.isoformat(), config["server_id"]))


def _config(conn, server_id: int, token: str):
    return conn.execute(
        "SELECT * FROM server_renewal_config WHERE server_id = ? AND server_identity = ?",
        (server_id, identity(token)),
    ).fetchone()


def state(conn, server_id: int, token: str, on: date) -> dict:
    config = _config(conn, server_id, token)
    result = dict(amount=None, currency="TOMAN", day=None, next_renewal_date=None,
                  days_until=None, due_soon=False, rate_toman=None, cost_toman=None,
                  quote_at=None, quote_fetched_at=None, status="disabled")
    if not config:
        return result
    due = next_date(on, config["day"])
    days = (due - on).days
    result.update(amount=float(config["amount"]), currency=config["currency"], day=config["day"],
                  next_renewal_date=due.isoformat(), days_until=days, due_soon=days <= 3,
                  status="scheduled")
    row = conn.execute(
        "SELECT * FROM server_renewals WHERE server_identity = ? AND renewal_date = ?",
        (config["server_identity"], due.isoformat()),
    ).fetchone()
    if row:
        result.update(status=row["status"], rate_toman=float(row["rate_toman"]) if row["rate_toman"] else None,
                      cost_toman=row["cost_toman"], quote_at=row["quote_at"],
                      quote_fetched_at=row["quote_fetched_at"])
    return result


def configure(server_id: int, token: str, name: str, amount: Decimal | None,
              currency: str, day: int | None, on: date | None = None) -> dict:
    on = on or today()
    if currency not in CURRENCIES or (amount is None) != (day is None):
        raise ValueError("Invalid renewal configuration")
    limit = 10**12 if currency == "TOMAN" else 10**6
    if amount is not None and (not amount.is_finite() or not 0 < amount <= limit
                               or amount.as_tuple().exponent < -6 or not 1 <= day <= 31):
        raise ValueError("Invalid renewal amount or day")
    with closing(db._connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        old = _config(conn, server_id, token)
        if old:
            _book_due(conn, old, name, on)
        conn.execute("DELETE FROM server_renewal_config WHERE server_id = ?", (server_id,))
        if amount is not None:
            conn.execute(
                """INSERT INTO server_renewal_config
                   (server_id, server_identity, amount, currency, day, next_due)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (server_id, identity(token), str(amount), currency, day, next_date(on, day).isoformat()),
            )
            _book_due(conn, _config(conn, server_id, token), name, on)
        return state(conn, server_id, token, on)


def materialize(on: date) -> None:
    with closing(db._connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        # A deleted server's already booked history remains. Its old
        # configuration cannot attach itself to a newly created server.
        rows = conn.execute(
            """SELECT c.*, s.name, s.token FROM server_renewal_config c
               JOIN servers s ON s.id = c.server_id WHERE c.next_due <= ?""",
            (on.isoformat(),),
        ).fetchall()
        for row in rows:
            if identity(row["token"]) == row["server_identity"]:
                _book_due(conn, row, row["name"], on)


def pending_currencies(on: date) -> list[str]:
    with closing(db._connect()) as conn:
        return [r[0] for r in conn.execute(
            """SELECT DISTINCT r.currency FROM server_renewals r
               LEFT JOIN server_renewal_quotes q ON q.currency = r.currency
                    AND q.renewal_date = r.renewal_date
               WHERE r.renewal_date = ? AND r.status = 'pending' AND q.currency IS NULL""",
            (on.isoformat(),),
        )]


async def fetch_quote(currency: str, now: datetime):
    return await maintenance.fetch_quote(now, currency)


def save_quote(currency: str, quote, fetched_at: datetime, on: date) -> None:
    # Only a quote actually fetched on that Tehran day can price that day.
    if currency not in ("USD", "EUR") or today(fetched_at) != on:
        return
    with closing(db._connect()) as conn, conn:
        conn.execute(
            """INSERT OR IGNORE INTO server_renewal_quotes
               (currency, renewal_date, rate_irr, quote_at, fetched_at) VALUES (?, ?, ?, ?, ?)""",
            (currency, on.isoformat(), str(quote.rate_irr), quote.time.isoformat(), fetched_at.isoformat()),
        )


def settle_quotes() -> None:
    with closing(db._connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """SELECT r.id, r.amount, q.rate_irr, q.quote_at, q.fetched_at
               FROM server_renewals r JOIN server_renewal_quotes q
                 ON q.currency = r.currency AND q.renewal_date = r.renewal_date
               WHERE r.status = 'pending'"""
        ).fetchall()
        for row in rows:
            rate = Decimal(row["rate_irr"]) / 10
            conn.execute(
                """UPDATE server_renewals SET rate_toman = ?, cost_toman = ?, quote_at = ?,
                   quote_fetched_at = ?, status = 'recorded' WHERE id = ? AND status = 'pending'""",
                (str(rate), _cost(row["amount"], rate), row["quote_at"], row["fetched_at"], row["id"]),
            )


async def run_once() -> None:
    now = datetime.now(timezone.utc)
    on = today(now)
    await asyncio.to_thread(materialize, on)
    await asyncio.to_thread(settle_quotes)
    for currency in await asyncio.to_thread(pending_currencies, on):
        if time.monotonic() < _retry_after.get(currency, 0):
            continue
        try:
            quote = await fetch_quote(currency, now)
            fetched_at = datetime.now(timezone.utc)
            await asyncio.to_thread(save_quote, currency, quote, fetched_at, on)
            _retry_after.pop(currency, None)
        except Exception:
            _retry_after[currency] = time.monotonic() + 300
            logger.exception("Could not fetch %s server renewal quote", currency)
    await asyncio.to_thread(settle_quotes)


async def run_loop() -> None:
    while True:
        await run_once()
        await asyncio.sleep(30)


def monthly_costs(start: date, end: date, on: date | None = None) -> dict:
    """Booked expenses in [start, end), with unresolved amounts explicit."""
    on = on or today()
    with closing(db._connect()) as conn:
        rows = conn.execute(
            """SELECT server_id, server_identity, server_name, renewal_date, amount, currency,
                      rate_toman, cost_toman, quote_at, quote_fetched_at, status
               FROM server_renewals WHERE renewal_date >= ? AND renewal_date < ?
               ORDER BY renewal_date DESC, server_name""",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        has_servers = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'servers'"
        ).fetchone()
        configs = conn.execute(
            """SELECT c.*, s.name, s.token FROM server_renewal_config c
               JOIN servers s ON s.id = c.server_id"""
        ).fetchall() if has_servers else []
    items = []
    booked = {(r["server_identity"], r["renewal_date"]) for r in rows}
    for row in rows:
        item = dict(row)
        del item["server_identity"]
        item["amount"] = float(item["amount"])
        item["rate_toman"] = float(item["rate_toman"]) if item["rate_toman"] else None
        items.append(item)
    for config in configs:
        if identity(config["token"]) != config["server_identity"]:
            continue
        due = next_date(max(on, start, date.fromisoformat(config["next_due"])), config["day"])
        while due < end:
            if (config["server_identity"], due.isoformat()) not in booked:
                items.append({
                    "server_id": config["server_id"], "server_name": config["name"],
                    "renewal_date": due.isoformat(), "amount": float(config["amount"]),
                    "currency": config["currency"], "rate_toman": None, "cost_toman": None,
                    "quote_at": None, "quote_fetched_at": None, "status": "scheduled",
                })
            due = next_date(due + timedelta(days=1), config["day"])
    items.sort(key=lambda r: (r["renewal_date"], r["server_name"]), reverse=True)
    return {"total_toman": sum(r["cost_toman"] or 0 for r in items),
            "pending_count": sum(r["status"] == "pending" for r in items), "items": items}
