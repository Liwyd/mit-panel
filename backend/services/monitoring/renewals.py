"""Monthly server expenses, booked in Tehran on their Gregorian renewal day.

A quote fetched on the renewal day is retained with its source timestamp.
Missed days without a saved quote remain pending. A later spot rate is never
used to rewrite an earlier expense.
"""

from __future__ import annotations

import asyncio
import calendar
import hashlib
import threading
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from backend.bot import db, maintenance
from backend.bot.sales import to_jalali
from backend.utils.logger import logger

TEHRAN = ZoneInfo("Asia/Tehran")
CURRENCIES = ("TOMAN", "USD", "EUR")
_retry_after: dict[str, float] = {}
_estimate_retry_after: dict[str, float] = {}
_estimate_warm_lock = threading.Lock()
ESTIMATE_MAX_AGE = timedelta(days=7)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def today(now: datetime | None = None) -> date:
    return (now or utcnow()).astimezone(TEHRAN).date()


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


def _estimate_rates(conn, now: datetime) -> dict:
    rates = {}
    for row in conn.execute("SELECT * FROM server_renewal_estimate_rates"):
        fetched = datetime.fromisoformat(row["fetched_at"])
        if timedelta(0) <= now - fetched <= ESTIMATE_MAX_AGE:
            rates[row["currency"]] = dict(row)
    return rates


def _live_configs(conn) -> list:
    has_servers = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'servers'"
    ).fetchone()
    if not has_servers:
        return []
    return [
        row for row in conn.execute(
            """SELECT c.*, s.name, s.token FROM server_renewal_config c
               JOIN servers s ON s.id = c.server_id"""
        ) if identity(row["token"]) == row["server_identity"]
    ]


def _save_estimate(currency: str, quote, fetched_at: datetime) -> None:
    with closing(db._connect()) as conn, conn:
        conn.execute(
            """INSERT INTO server_renewal_estimate_rates
               (currency, rate_irr, quote_at, fetched_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(currency) DO UPDATE SET rate_irr = excluded.rate_irr,
               quote_at = excluded.quote_at, fetched_at = excluded.fetched_at
               WHERE excluded.fetched_at > server_renewal_estimate_rates.fetched_at""",
            (currency, str(quote.rate_irr), quote.time.isoformat(), fetched_at.isoformat()),
        )


def _estimate_work() -> list[str]:
    with closing(db._connect()) as conn:
        currencies = {row["currency"] for row in _live_configs(conn)} - {"TOMAN"}
        valid = _estimate_rates(conn, utcnow())
    return sorted(currencies - valid.keys())


async def warm_estimates(currency: str | None = None) -> None:
    """Refresh estimate quotes separately from dated, actual renewal quotes."""
    if not _estimate_warm_lock.acquire(blocking=False):
        return
    try:
        work = await asyncio.to_thread(_estimate_work)
        if currency is not None:
            work = [c for c in work if c == currency]
        for code in work:
            if time.monotonic() < _estimate_retry_after.get(code, 0):
                continue
            try:
                quote = await fetch_quote(code, utcnow())
                await asyncio.to_thread(_save_estimate, code, quote, utcnow())
                _estimate_retry_after.pop(code, None)
            except Exception:
                _estimate_retry_after[code] = time.monotonic() + 300
                logger.exception("Could not refresh %s server renewal estimate", code)
    finally:
        _estimate_warm_lock.release()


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


async def run_estimate_loop() -> None:
    while True:
        await warm_estimates()
        await asyncio.sleep(30)


def monthly_costs(start: date, end: date, on: date | None = None) -> dict:
    """Booked expenses and current-month estimates in [start, end)."""
    on = on or today()
    current_month = to_jalali(on.year, on.month, on.day)[:2]
    with closing(db._connect()) as conn:
        rows = conn.execute(
            """SELECT server_id, server_identity, server_name, renewal_date, amount, currency,
                      rate_toman, cost_toman, quote_at, quote_fetched_at, status
               FROM server_renewals WHERE renewal_date >= ? AND renewal_date < ?
               ORDER BY renewal_date DESC, server_name""",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        configs = _live_configs(conn)
        estimate_rates = _estimate_rates(conn, utcnow())
    items = []
    booked = {(r["server_identity"], r["renewal_date"]) for r in rows}
    for row in rows:
        item = dict(row)
        del item["server_identity"]
        item["amount"] = float(item["amount"])
        item["rate_toman"] = float(item["rate_toman"]) if item["rate_toman"] else None
        items.append(item)
    for config in configs:
        due = next_date(max(on, start, date.fromisoformat(config["next_due"])), config["day"])
        while due < end:
            if (config["server_identity"], due.isoformat()) not in booked:
                item = {
                    "server_id": config["server_id"], "server_name": config["name"],
                    "renewal_date": due.isoformat(), "amount": float(config["amount"]),
                    "currency": config["currency"], "rate_toman": None, "cost_toman": None,
                    "quote_at": None, "quote_fetched_at": None, "status": "scheduled",
                    "estimated_cost_toman": None, "estimate_rate_toman": None,
                    "estimate_quote_at": None, "estimate_fetched_at": None,
                }
                if to_jalali(due.year, due.month, due.day)[:2] == current_month:
                    quote = estimate_rates.get(config["currency"])
                    rate = Decimal(1) if config["currency"] == "TOMAN" else (
                        Decimal(quote["rate_irr"]) / 10 if quote else None
                    )
                    if rate is not None:
                        item["estimated_cost_toman"] = _cost(config["amount"], rate)
                        item["estimate_rate_toman"] = float(rate)
                        if quote:
                            item["estimate_quote_at"] = quote["quote_at"]
                            item["estimate_fetched_at"] = quote["fetched_at"]
                items.append(item)
            due = next_date(due + timedelta(days=1), config["day"])
    items.sort(key=lambda r: (r["renewal_date"], r["server_name"]), reverse=True)
    return {"total_toman": sum(r["cost_toman"] or 0 for r in items),
            "estimated_total_toman": sum(r.get("estimated_cost_toman") or 0 for r in items),
            "pending_count": sum(r["status"] == "pending" for r in items), "items": items}
