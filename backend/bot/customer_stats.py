"""What is recorded for «تحلیل مشتریان»: two small tables and nothing else.

`customer_daily` holds, per Tehran day and per admin,

* a census of the admin's users, taken by the usage recorder from the user
  list it already reads every few minutes (no extra Marzban request), at most
  once an hour per admin: how many users there are (`users_total`), how many
  are `active` in Marzban's sense (`users_active`: status == "active") and how
  many show traffic (`users_with_traffic`: used_traffic > 0, or seen online
  in the 24 hours before the census);
* counters of what was done through MIT Panel and confirmed by Marzban: users
  created, usage reset, users deleted. They start on the day this shipped; a
  user made or removed in Marzban directly is not in them.

The two groups never overwrite each other: the census upsert writes only the
users_* columns and `snapshot_at`, a counter bump writes only its own column.

`customer_created` is how many of the users that exist on a panel were made
on each Tehran day, refreshed once a day per panel from that same user list.
It reaches back as far as the oldest user, which is the point, but it is a
lower bound: a user deleted before it was first seen is not in it, and a day's
count only ever goes up (MAX on upsert), so later deletions do not erase it.

Nothing here ever raises into a caller that is doing something else:
`record_mutation` swallows and logs, and the recorder wraps `record_census`.
"""

from __future__ import annotations

import logging
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from backend.bot import db
from backend.bot.sales import TEHRAN

logger = logging.getLogger(__name__)

# One census per admin per this long.
SNAPSHOT_EVERY = timedelta(hours=1)
# "Seen online" for users_with_traffic.
ONLINE_WINDOW = timedelta(hours=24)

# MIT operation -> the customer_daily counter it bumps.
COUNTERS = {"create": "created", "reset": "resets", "delete": "deletes"}

# panel name -> the Tehran day its created-by-day refresh last completed.
# In memory on purpose: after a restart the refresh simply runs once more,
# which is harmless because it is an idempotent MAX-upsert.
_created_done: dict[str, str] = {}


def tehran_day(at: datetime) -> str:
    """The Tehran calendar date (YYYY-MM-DD) of a naive-UTC instant."""
    return at.replace(tzinfo=timezone.utc).astimezone(TEHRAN).date().isoformat()


def _stamp(at: datetime) -> str:
    # Fixed width, so stamps compare correctly as text.
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Census:
    total: int = 0
    active: int = 0
    with_traffic: int = 0
    created: dict[str, int] = field(default_factory=dict)


def census_of(rows: list[dict], now: datetime) -> dict[str, Census]:
    """Per-owner counts from the recorder's slim rows. Keys are the owner
    names lower-cased: Marzban matches admin names case-insensitively, so
    "Matinsh" and "matinsh" are the same reseller."""
    online_since = now - ONLINE_WINDOW
    result: dict[str, Census] = {}
    for row in rows:
        owner = str(row.get("owner") or "").strip().lower()
        if not owner:
            continue
        entry = result.setdefault(owner, Census())
        entry.total += 1
        if row.get("status") == "active":
            entry.active += 1
        online = row.get("online")
        if row.get("used", 0) > 0 or (online is not None and online >= online_since):
            entry.with_traffic += 1
        created = row.get("created")
        if created is not None:
            day = tehran_day(created)
            entry.created[day] = entry.created.get(day, 0) + 1
    return result


def record_census(panel_name: str, per_admin: dict[str, Census], now: datetime) -> int:
    """Upsert today's census of each admin (keyed by the admin's own username)
    and, once a day per panel, the created-by-day inventory. Returns how many
    census rows were written. Idempotent: the same counts twice change nothing,
    and an admin censused less than an hour ago is left alone."""
    day = tehran_day(now)
    stamp = _stamp(now)
    written = 0
    refresh_created = _created_done.get(panel_name) != day
    with closing(db._connect()) as conn, conn:
        fresh = {
            r["admin"]
            for r in conn.execute(
                "SELECT admin FROM customer_daily WHERE day = ? AND snapshot_at > ?",
                (day, _stamp(now - SNAPSHOT_EVERY)),
            )
        }
        for admin, census in per_admin.items():
            if admin not in fresh:
                conn.execute(
                    "INSERT INTO customer_daily "
                    "(day, admin, users_total, users_active, users_with_traffic, snapshot_at) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(day, admin) DO UPDATE SET "
                    "users_total = excluded.users_total, "
                    "users_active = excluded.users_active, "
                    "users_with_traffic = excluded.users_with_traffic, "
                    "snapshot_at = excluded.snapshot_at",
                    (day, admin, census.total, census.active, census.with_traffic, stamp),
                )
                written += 1
            if refresh_created:
                for created_day, count in census.created.items():
                    conn.execute(
                        "INSERT INTO customer_created (day, admin, count) VALUES (?, ?, ?) "
                        "ON CONFLICT(day, admin) DO UPDATE SET count = MAX(count, excluded.count)",
                        (created_day, admin, count),
                    )
    if refresh_created:
        _created_done[panel_name] = day
    return written


def bump(admin: str, kind: str, now: datetime | None = None) -> None:
    """Add one to today's `created`/`resets`/`deletes` of an admin. Touches
    that one column only."""
    if kind not in COUNTERS.values():
        raise ValueError(f"unknown counter: {kind!r}")
    day = tehran_day(now or datetime.utcnow())
    with closing(db._connect()) as conn, conn:
        conn.execute(
            f"INSERT INTO customer_daily (day, admin, {kind}) VALUES (?, ?, 1) "
            f"ON CONFLICT(day, admin) DO UPDATE SET {kind} = {kind} + 1",
            (day, admin),
        )


def record_mutation(admin: str | None, operation: str) -> None:
    """Count one create/reset/delete that went through MIT Panel and that
    Marzban confirmed. Any other operation is ignored. Never raises: a counter
    is never worth failing a customer's request."""
    kind = COUNTERS.get(operation)
    if kind is None or not admin:
        return
    try:
        bump(admin, kind)
    except Exception as exc:
        logger.warning("Could not count %s for %s: %s", operation, admin, exc)


def read_daily(since_day: str = "") -> list[dict]:
    with closing(db._connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM customer_daily WHERE day >= ? ORDER BY day, admin", (since_day,)
        ).fetchall()
    return [dict(r) for r in rows]


def read_created(since_day: str = "") -> list[dict]:
    with closing(db._connect()) as conn:
        rows = conn.execute(
            "SELECT day, admin, count FROM customer_created WHERE day >= ?", (since_day,)
        ).fetchall()
    return [dict(r) for r in rows]
