"""Operational customer analytics gathered from the existing Marzban inventory pass."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from backend.bot import db
from backend.bot.sales import TEHRAN, to_jalali
from backend.services.marzban.api import MarzbanAPIError
from backend.utils.logger import logger

MAX_GAP = 20 * 60
DETAIL_DAYS = 90
SUMMARY_DAYS = 770


def utc_stamp(value: datetime) -> int:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp())


def timestamp(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        return utc_stamp(datetime.fromisoformat(value))
    except (ValueError, OverflowError):
        return None


def day_at(stamp: int):
    return datetime.fromtimestamp(stamp, TEHRAN).date()


def month_of(day) -> str:
    year, month, _ = to_jalali(day.year, day.month, day.day)
    return f"{year:04d}-{month:02d}"


def _digest(*parts: object) -> str:
    return sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()[:32]


def _counter(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 2**63 else None


@dataclass(frozen=True)
class User:
    name_key: str
    generation: str
    created_at: int | None
    birth_key: str | None
    upstream_identity: bool
    owner: str
    status: str
    lifetime: int | None
    quota: int | None
    expires: int | None


def inventory_user(raw: dict) -> User:
    name = raw.get("username")
    owner = raw.get("admin")
    status = raw.get("status")
    if (
        not isinstance(name, str) or not name
        or "admin" not in raw
        or (owner is not None and (not isinstance(owner, dict) or not owner.get("username")))
        or status not in ("active", "disabled", "limited", "expired", "on_hold")
    ):
        raise MarzbanAPIError("Missing ownership or status data in customer inventory")
    name_key = _digest(name)
    birth_key = _birth_key(raw.get("created_at"))
    if birth_key is None and type(raw.get("id")) is not int:
        raise MarzbanAPIError("Missing user generation in customer inventory")
    generation = _generation(raw, name_key, birth_key)
    return User(
        name_key, generation, timestamp(raw.get("created_at")), birth_key, type(raw.get("id")) is int,
        str(owner["username"]).strip().lower() if owner else "", status,
        _counter(raw.get("lifetime_used_traffic")), _counter(raw.get("data_limit")),
        _counter(raw.get("expire")),
    )


def _birth_key(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        aware = stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None
    return _digest(aware.isoformat())


def _generation(raw: dict, name_key: str, birth_key: str | None) -> str:
    if type(raw.get("id")) is int:
        return _digest("id", raw["id"], birth_key)
    return _digest(name_key, birth_key) if birth_key else name_key


def _unique(conn, key: str, kind: str, generation: str, stamp: int) -> None:
    day = day_at(stamp)
    conn.execute(
        "INSERT INTO retention_unique_users VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(month, customer_key, kind, generation) DO UPDATE SET "
        "first_day = min(first_day, excluded.first_day)",
        (month_of(day), key, kind, generation, day.isoformat()),
    )


def _event(conn, event_key: str, panel_id: int, key: str, kind: str, stamp: int, source: str, generation: str) -> None:
    if not conn.execute(
        "INSERT OR IGNORE INTO retention_events "
        "(event_key, panel_id, customer_key, generation, kind, observed_at, source) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (event_key, panel_id, key, generation, kind, stamp, source),
    ).rowcount:
        return
    conn.execute(
        "INSERT INTO retention_event_days VALUES (?, ?, ?, 1, ?) "
        "ON CONFLICT(day, customer_key, kind) DO UPDATE SET "
        "count = count + 1, last_at = max(last_at, excluded.last_at)",
        (day_at(stamp).isoformat(), key, kind, stamp),
    )
    if kind in ("created", "reset"):
        _unique(conn, key, kind, generation, stamp)


def confirmed(panel_id: int, admin_id: int, username: str, kind: str, raw: dict, event_key: str) -> None:
    """Track only a successful MIT mutation. A telemetry error never fails the mutation."""
    stamp = utc_stamp(datetime.now(timezone.utc))
    try:
        with closing(db._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            owner = conn.execute("SELECT username FROM admins WHERE id = ?", (admin_id,)).fetchone()
            key = db._ledger_customer_key(conn, owner[0]) if owner else None
            if key is None:
                return
            name_key = _digest(username)
            birth_key = _birth_key(raw.get("created_at"))
            generation = _generation(raw, name_key, birth_key)
            baseline = conn.execute(
                "SELECT generation, birth_key FROM retention_users WHERE panel_id = ? AND name_key = ?",
                (panel_id, name_key),
            ).fetchone()
            if baseline and (birth_key is None or birth_key == baseline["birth_key"]):
                generation = baseline[0]
            if kind == "created":
                created = timestamp(raw.get("created_at"))
                if created is None or abs(stamp - created) > MAX_GAP:
                    # An unknown creation identity cannot be deduplicated against the inventory.
                    return
                stamp = created
                event_key = _digest(panel_id, "created", generation)
            _event(conn, event_key, panel_id, key, kind, stamp, "mit", generation)
    except sqlite3.Error:
        logger.exception("Could not record customer analytics event")


def _owners(conn, panel_name: str) -> dict[str, sqlite3.Row]:
    conn.execute(
        "INSERT OR IGNORE INTO retention_customers "
        "SELECT lower(hex(randomblob(16))), id, username FROM admins WHERE panel = ? "
        "AND id NOT IN (SELECT admin_id FROM retention_customers WHERE admin_id IS NOT NULL)",
        (panel_name,),
    )
    rows = conn.execute(
        "SELECT a.username, c.customer_key, "
        "CASE WHEN m.enabled = 1 THEN max(0, coalesce(a.traffic, 0) + m.credit - "
        "max(0, m.\"offset\" + m.last_raw - m.billed_through)) "
        "ELSE coalesce(q.available_bytes, a.traffic) END AS balance "
        "FROM admins a JOIN retention_customers c ON a.id = c.admin_id "
        "LEFT JOIN consumption_accounts q ON q.admin_id = a.id "
        "LEFT JOIN metered_accounts m ON m.admin_id = a.id WHERE a.panel = ?",
        (panel_name,),
    ).fetchall()
    result = {row["username"].strip().lower(): row for row in rows}
    if len(result) != len(rows):
        raise MarzbanAPIError("Customers have ambiguous inventory ownership")
    return result


def _receivables(conn) -> dict[str, int]:
    return dict(conn.execute(
        "SELECT lower(username), sum(amount) FROM ("
        "SELECT username, amount FROM debts WHERE amount > 0 UNION ALL "
        "SELECT admin_username, amount FROM invoices WHERE status = 'pending' "
        "AND admin_username IS NOT NULL) GROUP BY lower(username)"
    ))


def _coverage(before: int, stamp: int) -> tuple[str | None, int, int]:
    """Split a covered interval at Tehran midnight."""
    if stamp - before > MAX_GAP:
        return None, 0, 0
    day = day_at(stamp)
    if day_at(before) == day:
        return None, 0, stamp - before
    midnight = utc_stamp(datetime.combine(day, datetime.min.time(), TEHRAN))
    return day_at(before).isoformat(), midnight - before, stamp - midnight


def _prior_users(conn, panel_id: int, users: list[User]):
    previous = {
        row["name_key"]: row for row in conn.execute(
            "SELECT * FROM retention_users WHERE panel_id = ?", (panel_id,)
        )
    }
    by_generation = {row["generation"]: row for row in previous.values()}
    names = {user.name_key for user in users}
    removed = defaultdict(list)
    for name in previous.keys() - names:
        row = previous[name]
        if row["birth_key"] is not None:
            removed[row["birth_key"]].append(row)
    newcomers = Counter(u.birth_key for u in users if u.name_key not in previous)
    return previous, by_generation, removed, newcomers


def _observe_users(conn, panel_id: int, users: list[User], owners, aliases, before: int, stamp: int):
    previous, by_generation, removed, newcomers = _prior_users(conn, panel_id, users)
    totals, active, used, gaps = Counter(), Counter(), Counter(), set()
    first_time = before == stamp
    updates = []
    for user in users:
        old = previous.get(user.name_key)
        if old is not None and old["generation"] != user.generation:
            # A renamed account may already carry the fallback generation of its old name.
            if user.upstream_identity or old["birth_key"] is None or old["birth_key"] != user.birth_key:
                old = None
        if old is None:
            same_created = removed[user.birth_key]
            old = by_generation.get(user.generation)
            if old is None and not user.upstream_identity and len(same_created) == newcomers[user.birth_key] == 1:
                old = same_created[0]
        generation = old["generation"] if old else user.generation
        owner = owners.get(user.owner)
        key = owner["customer_key"] if owner else None
        if key is None and old and (user.owner, old["customer_key"]) in aliases:
            # A local admin rename can precede the matching change in Marzban.
            # Keep known users with the same owner without assigning newly seen users by alias.
            key = old["customer_key"]
        delta = 0
        if key:
            totals[key] += 1
            active[key] += user.status == "active"

        if old is not None:
            old_key = old["customer_key"]
            if old_key != key:
                gaps.update(k for k in (old_key, key) if k)
                for k, kind in ((old_key, "transferred_out"), (key, "transferred_in")):
                    if k:
                        _event(conn, _digest(panel_id, stamp, generation, kind), panel_id,
                               k, kind, stamp, "observed", generation)
            elif key:
                if user.lifetime is None or old["lifetime"] is None or user.lifetime < old["lifetime"]:
                    gaps.add(key)
                else:
                    delta = user.lifetime - old["lifetime"]
                kind = None
                if user.status != old["status"]:
                    kind = {"disabled": "disabled", "expired": "expired", "active": "reactivated"}.get(user.status)
                if kind:
                    _event(conn, _digest(panel_id, stamp, generation, kind), panel_id,
                           key, kind, stamp, "observed", generation)
                if user.expires and old["expires"] and user.expires > old["expires"]:
                    _event(conn, _digest(panel_id, stamp, generation, "renewed"), panel_id,
                           key, "renewed", stamp, "observed", generation)
                if user.quota and old["quota"] and user.quota > old["quota"]:
                    _event(conn, _digest(panel_id, stamp, generation, "quota_extended"), panel_id,
                           key, "quota_extended", stamp, "observed", generation)
        elif key and not first_time:
            if user.created_at is not None and before <= user.created_at <= stamp:
                _event(conn, _digest(panel_id, "created", generation), panel_id, key, "created",
                       user.created_at, "observed", generation)
                delta = user.lifetime or 0
                if user.lifetime is None:
                    gaps.add(key)
            else:
                # An existing account returning to the listing has no attributable delta.
                gaps.add(key)

        if delta:
            used[key] += delta
            _unique(conn, key, "consuming", generation, stamp)
        current = previous.pop(user.name_key, None)
        if current and current["customer_key"] and old is None:
            # The username was reused by a different account between polls.
            gaps.add(current["customer_key"])
        values = (generation, user.created_at, user.birth_key, key, user.status, user.lifetime, user.quota, user.expires)
        if current is None or tuple(current)[2:] != values:
            updates.append((panel_id, user.name_key, *values))

    # Missing users are neither deletions nor resets. Their final usage is unknown.
    live_generations = {values[2] for values in updates}
    gaps.update(row["customer_key"] for row in previous.values()
                if row["customer_key"] and row["generation"] not in live_generations)
    conn.executemany("DELETE FROM retention_users WHERE panel_id = ? AND name_key = ?",
                     ((panel_id, name) for name in previous))
    conn.executemany(
        "INSERT OR REPLACE INTO retention_users VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", updates
    )
    return totals, active, used, gaps


def record_inventory(panel_id: int, panel_name: str, users: list[User], now: datetime) -> None:
    stamp = utc_stamp(now)
    day = day_at(stamp).isoformat()
    if len({user.name_key for user in users}) != len(users):
        raise MarzbanAPIError("Duplicate users in customer inventory")
    with closing(db._connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        poll = conn.execute("SELECT sampled_at FROM retention_polls WHERE panel_id = ?", (panel_id,)).fetchone()
        before = poll[0] if poll else stamp
        if poll and stamp <= before:
            return
        owners = _owners(conn, panel_name)
        aliases = {
            tuple(row) for row in conn.execute(
                "SELECT x.username, x.customer_key FROM retention_aliases x "
                "JOIN retention_customers c USING(customer_key) JOIN admins a ON c.admin_id = a.id "
                "WHERE a.panel = ?", (panel_name,)
            )
        }
        debts = _receivables(conn)
        totals, active, used, gaps = _observe_users(conn, panel_id, users, owners, aliases, before, stamp)
        prior_day, prior_seconds, seconds = _coverage(before, stamp)
        polling_gap = int(stamp - before > MAX_GAP)
        rows = []
        for name, owner in owners.items():
            key = owner["customer_key"]
            rows.append((day, key, seconds, int(key in gaps), polling_gap, used[key], totals[key], active[key],
                         owner["balance"], debts.get(name, 0), stamp, stamp if used[key] else None))
        conn.executemany(
            "INSERT INTO retention_days VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(day, customer_key) DO UPDATE SET covered = covered + excluded.covered, "
            "counter_gap = counter_gap + excluded.counter_gap, polling_gap = polling_gap + excluded.polling_gap, "
            "bytes = bytes + excluded.bytes, "
            "users = excluded.users, active = excluded.active, balance = excluded.balance, "
            "receivables = excluded.receivables, sampled_at = excluded.sampled_at, "
            "activity_at = coalesce(excluded.activity_at, activity_at)",
            rows,
        )
        if prior_day:
            conn.executemany(
                "UPDATE retention_days SET covered = covered + ? WHERE day = ? AND customer_key = ?",
                ((prior_seconds, prior_day, row[1]) for row in rows),
            )
        elif polling_gap and day_at(before).isoformat() != day:
            conn.executemany(
                "UPDATE retention_days SET polling_gap = polling_gap + 1 WHERE day = ? AND customer_key = ?",
                ((day_at(before).isoformat(), row[1]) for row in rows),
            )
        conn.execute(
            "INSERT INTO retention_polls VALUES (?, ?, ?) "
            "ON CONFLICT(panel_id) DO UPDATE SET sampled_at = excluded.sampled_at",
            (panel_id, stamp, stamp),
        )


def prune(now: datetime) -> None:
    stamp = utc_stamp(now)
    cutoff = day_at(stamp) - timedelta(days=SUMMARY_DAYS)
    with closing(db._connect()) as conn, conn:
        conn.execute("DELETE FROM retention_events WHERE observed_at < ?", (stamp - DETAIL_DAYS * 86400,))
        conn.execute("DELETE FROM retention_event_days WHERE day < ?", (cutoff.isoformat(),))
        conn.execute("DELETE FROM retention_days WHERE day < ?", (cutoff.isoformat(),))
        conn.execute("DELETE FROM retention_unique_users WHERE month < ?", (month_of(cutoff),))
        conn.execute("DELETE FROM retention_users WHERE panel_id NOT IN (SELECT id FROM panels WHERE is_active = 1)")
        conn.execute("DELETE FROM retention_polls WHERE panel_id NOT IN (SELECT id FROM panels WHERE is_active = 1)")
