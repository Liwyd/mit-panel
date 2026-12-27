"""A metered reseller is billed for their own usage plus all their members'.

«ادمین ویژه (مصرفی)» (backend/bot/metering.py) bills an admin for the growth of
their Marzban `users_usage` counter. For a reseller that counter has to include
their members', who may live on other Marzban panels.

The members' usage is added to the reseller's metered account as *deltas*, not
by summing raw counters into one number. Metering reads a counter that goes
down as "Marzban reset it" and counts it again from zero, so a summed counter
would bill everyone else's total a second time the moment one member's counter
was reset or a member was detached. Instead each member's counter is followed
on its own (`reseller_meter_parts.last_raw`); whatever it grew by since the
last reading — its whole value after a reset — is added to the account's
`offset`, which `metering.effective` already includes. The reseller's own
counter keeps going through `metering.apply_reading` exactly as before.

Everything here is a no-op for an admin who is not a reseller with members.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime

from backend.bot import db
from backend.bot.consumption_ledger import transaction

logger = logging.getLogger(__name__)


def _rows(reseller_admin_id: int) -> list[dict]:
    """Every admin anywhere below a reseller (all depths) as
    {admin_id, username, panel}; [] when there are none (or the reseller
    tables do not exist yet). A metered reseller's bill covers the whole
    subtree, nested resellers' members included."""
    from backend.bot import reseller

    return [
        {"admin_id": r["admin_id"], "username": r["username"], "panel": r["panel"]}
        for r in reseller.descendants(reseller_admin_id)
    ]


def member_rows(reseller_admin_id: int) -> list[dict]:
    return _rows(reseller_admin_id)


async def read_members(rows: list[dict]) -> dict[int, int]:
    """Each member's raw Marzban counter, one request per panel.

    A panel that cannot be read, or a member Marzban does not know, is simply
    absent from the answer: the callers decide whether that is fatal."""
    from backend.bot import metering

    if not rows:
        return {}
    by_panel: dict[str, list[dict]] = {}
    for row in rows:
        by_panel.setdefault(row["panel"], []).append(row)
    out: dict[int, int] = {}
    for panel_name, members in by_panel.items():
        with db._connect() as conn:
            panel = metering._panel(conn, panel_name)
        if panel is None or panel["panel_type"] != "marzban":
            continue
        try:
            counters = await metering.read_counters(panel)
        except metering.MeteringError as exc:
            logger.warning("reseller metering: %s unreadable: %s", panel_name, exc)
            continue
        for member in members:
            raw = counters.get(metering._key(member["username"]))
            if raw is not None:
                out[member["admin_id"]] = int(raw)
    return out


def add_part(conn: sqlite3.Connection, reseller_id: int, admin_id: int, raw: int | None) -> None:
    """Start following a member's counter at `raw`. `raw` None means the
    reseller is not metered, so there is nothing to follow."""
    if raw is None:
        return
    conn.execute(
        "INSERT INTO reseller_meter_parts (reseller_id, admin_id, last_raw) VALUES (?, ?, ?) "
        "ON CONFLICT(reseller_id, admin_id) DO UPDATE SET last_raw = excluded.last_raw",
        (reseller_id, admin_id, int(raw)),
    )


def fold(conn: sqlite3.Connection, reseller_id: int, readings: dict[int, int], now: datetime) -> int:
    """Add what each followed member's counter grew by to the reseller's
    metered account. Returns the bytes added."""
    from backend.bot import metering

    total = 0
    for admin_id, raw in readings.items():
        part = conn.execute(
            "SELECT last_raw FROM reseller_meter_parts WHERE reseller_id = ? AND admin_id = ?",
            (reseller_id, admin_id),
        ).fetchone()
        if part is None:
            continue
        last = int(part["last_raw"])
        delta = int(raw) - last if raw >= last else int(raw)  # a drop is a reset: count from zero
        conn.execute(
            "UPDATE reseller_meter_parts SET last_raw = ? WHERE reseller_id = ? AND admin_id = ?",
            (int(raw), reseller_id, admin_id),
        )
        total += delta
    if total:
        conn.execute(
            'UPDATE metered_accounts SET "offset" = "offset" + ? WHERE admin_id = ?',
            (total, reseller_id),
        )
        metering._event(conn, reseller_id, "members", now, bytes_=total)
    return total


def drop_part(conn: sqlite3.Connection, reseller_id: int, admin_id: int, raw: int | None) -> None:
    """Stop following a member, first counting the usage up to their last
    reading when there is one."""
    if raw is not None:
        from backend.bot import metering

        fold(conn, reseller_id, {admin_id: raw}, metering._now())
    conn.execute(
        "DELETE FROM reseller_meter_parts WHERE reseller_id = ? AND admin_id = ?",
        (reseller_id, admin_id),
    )


async def read_for_drop(reseller_id: int, rows: list[dict]) -> dict[int, int]:
    """Counters to fold in before members leave a reseller.

    A partial read is not safe here: dropping a part whose panel was
    temporarily unavailable would permanently omit usage from the root's
    final bill. Leave the tree unchanged and let the caller retry instead.
    """
    from backend.bot import metering

    if not rows or not metering.is_metered(reseller_id):
        return {}
    readings = await read_members(rows)
    missing = [row["username"] for row in rows if row["admin_id"] not in readings]
    if missing:
        from backend.bot.reseller import ResellerError

        raise ResellerError(
            "upstream",
            "خواندن مصرف اعضای نماینده از مرزبان ناموفق بود: " + ", ".join(missing)
        )
    return readings


async def baseline_for_attach(reseller_id: int, member: dict) -> int | None:
    """The counter to start following a new member at, or None when the
    reseller is not metered. Refuses (so nothing is attached) when it is
    needed and cannot be read: attaching blind would bill the member's whole
    history to the reseller."""
    from backend.bot import metering
    from backend.bot.reseller import ResellerError

    if not metering.is_metered(reseller_id):
        return None
    readings = await read_members([member])
    if member["admin_id"] not in readings:
        raise ResellerError(
            "upstream", "The member's usage could not be read from Marzban; try again in a minute"
        )
    return readings[member["admin_id"]]


# ------------------------------------------------------------------ hooks in metering.py


async def poll(accounts: list[dict], now: datetime) -> list[str]:
    """Called by `metering.poll` after the accounts' own counters were read:
    fold in every metered reseller's members. Never raises."""
    notes: list[str] = []
    for acct in accounts:
        try:
            rows = _rows(acct["admin_id"])
            if not rows:
                continue
            readings = await read_members(rows)
            if not readings:
                continue
            with transaction() as conn:
                fold(conn, acct["admin_id"], readings, now)
        except Exception:
            logger.exception("reseller metering failed for admin %s", acct.get("admin_id"))
    return notes


async def snapshot(admin_id: int) -> dict[int, int]:
    """Every member's counter right now, for enabling metered billing. Raises
    MeteringError if any member cannot be read (their history would otherwise
    be billed as new usage)."""
    from backend.bot import metering

    rows = _rows(admin_id)
    if not rows:
        return {}
    readings = await read_members(rows)
    missing = [r["username"] for r in rows if r["admin_id"] not in readings]
    if missing:
        raise metering.MeteringError(
            "خواندن مصرف ساب‌ادمین‌های نماینده از مرزبان ناموفق بود: " + ", ".join(missing)
        )
    return readings


def init_parts(conn: sqlite3.Connection, admin_id: int, readings: dict[int, int]) -> None:
    conn.execute("DELETE FROM reseller_meter_parts WHERE reseller_id = ?", (admin_id,))
    for member_id, raw in readings.items():
        add_part(conn, admin_id, member_id, raw)


async def final_readings(admin_id: int) -> dict[int, int]:
    """Members' counters for the final settlement of a disabling reseller.

    Every existing part must be read so close_parts can safely delete it.
    """
    rows = _rows(admin_id)
    if not rows:
        return {}
    from backend.bot import metering

    readings = await read_members(rows)
    missing = [row["username"] for row in rows if row["admin_id"] not in readings]
    if missing:
        raise metering.MeteringError(
            "خواندن مصرف اعضای نماینده برای تسویه ناموفق بود: " + ", ".join(missing)
        )
    return readings


def close_parts(conn: sqlite3.Connection, admin_id: int, readings: dict[int, int], now: datetime) -> None:
    """Metered billing is ending: count the last usage and stop following."""
    if readings:
        fold(conn, admin_id, readings, now)
    conn.execute("DELETE FROM reseller_meter_parts WHERE reseller_id = ?", (admin_id,))
