"""Plumbing shared by every part of infrastructure monitoring.

The contract is docs/monitoring.md. Everything here is synchronous: the
callers (the heartbeat handler, the API, the background loops) run it in a
worker thread, never on the event loop.

Time is UTC ISO text with a trailing Z and whole seconds, so that comparing
two stamps as strings is comparing them as times (every range query relies on
it). `now()` is the only clock the package reads; tests replace it.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from backend.bot import db as bot_db
from backend.utils import settings_store

ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
BUSY_TIMEOUT_MS = 5000

SEVERITY_RANK = {"ok": 0, "info": 1, "warning": 2, "critical": 3}


# --------------------------------------------------------------------- time


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime(ISO_FORMAT)


def parse_iso(value) -> datetime | None:
    """An aware UTC datetime from an ISO string; None if it isn't one.
    A stamp without an offset is read as UTC."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).replace(microsecond=0)


def epoch(value: str | None) -> float | None:
    moment = parse_iso(value)
    return moment.timestamp() if moment else None


def monotonic() -> float:
    return time.monotonic()


# ----------------------------------------------------------------- database


@contextmanager
def connect():
    """A short-lived connection to the shared database file.

    Opened per operation (WAL makes that cheap) with a 5 s busy timeout, so a
    writer waits for another instead of failing; always closed, unlike the
    bare `with conn:` the rest of the codebase uses."""
    conn = bot_db._connect()
    try:
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        yield conn
    finally:
        conn.close()


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def loads(text, default=None):
    if text is None or text == "":
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def rows_to_dicts(rows) -> list[dict]:
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ metrics

# Every column of mon_samples that holds a measurement (not the key).
SAMPLE_COLUMNS = tuple(bot_db._MON_SAMPLE_REAL + bot_db._MON_SAMPLE_INT)


@dataclass(frozen=True)
class Metric:
    name: str
    # "avg": the bucket stores avg/min/max of the per-sample value.
    # "sum": the bucket's `avg` column holds the SUM over the bucket (traffic
    #        bytes) and min/max the smallest/largest per-sample value, so a
    #        sum over any period is the total for that period.
    kind: str
    expr: str  # SQL over mon_samples columns


def _pct(num: str, den: str) -> str:
    return f"CASE WHEN {den} > 0 AND {num} IS NOT NULL THEN ({num}) * 100.0 / {den} END"


METRICS: tuple[Metric, ...] = (
    Metric("cpu", "avg", "cpu"),
    Metric("cpu_user", "avg", "cpu_user"),
    Metric("cpu_sys", "avg", "cpu_sys"),
    Metric("cpu_iowait", "avg", "cpu_iowait"),
    Metric("cpu_steal", "avg", "cpu_steal"),
    Metric("load1", "avg", "load1"),
    Metric("psi_cpu10", "avg", "psi_cpu10"),
    Metric("psi_mem10", "avg", "psi_mem10"),
    Metric("psi_memfull10", "avg", "psi_memfull10"),
    Metric("psi_io10", "avg", "psi_io10"),
    Metric("mem_avail", "avg", "mem_avail"),
    Metric("mem_used_pct", "avg", _pct("mem_total - mem_avail", "mem_total")),
    Metric("swap_used", "avg", "swap_used"),
    Metric("swapin_ps", "avg", "swapin_ps"),
    Metric("swapout_ps", "avg", "swapout_ps"),
    Metric("disk_used_pct", "avg", _pct("disk_used", "disk_total")),
    Metric("disk_read_bps", "avg", "disk_read_bps"),
    Metric("disk_write_bps", "avg", "disk_write_bps"),
    Metric("net_rx_bps", "avg", "net_rx_bps"),
    Metric("net_tx_bps", "avg", "net_tx_bps"),
    Metric("net_rx_bytes", "sum", "net_rx_bytes"),
    Metric("net_tx_bytes", "sum", "net_tx_bytes"),
    Metric("tcp_retrans_pct", "avg", "tcp_retrans_pct"),
    Metric("tcp_estab", "avg", "tcp_estab"),
    Metric("conntrack_pct", "avg", "conntrack_pct"),
    Metric("net_errs", "avg", "net_errs"),
    Metric("net_drops", "avg", "net_drops"),
)
METRIC_BY_NAME = {m.name: m for m in METRICS}

# Rollup resolutions (bucket width in seconds) and the retention setting that
# bounds each; res 0 is the raw sample table.
RESOLUTIONS = (60, 300, 3600)
RETENTION_KEY = {0: "raw_hours", 60: "m1_days", 300: "m5_days", 3600: "h1_days"}


def retention_seconds(res: int, cfg: dict | None = None) -> int:
    cfg = cfg or settings()["retention"]
    value = cfg[RETENTION_KEY[res]]
    return int(value * (3600 if res == 0 else 86400))


# ----------------------------------------------------------------- settings


def settings() -> dict:
    return settings_store.get_monitoring_settings()


def rule_params(cfg: dict, overrides: dict | None, kind: str) -> dict:
    """The effective parameters of one alert rule: the global settings with a
    server's overrides laid over them (numbers and `enabled` only)."""
    params = dict(cfg["rules"].get(kind, {"enabled": True}))
    extra = (overrides or {}).get(kind)
    if isinstance(extra, dict):
        for key, value in extra.items():
            if key not in params:
                continue
            if key == "notify":
                if value in settings_store.NOTIFY_LEVELS:
                    params[key] = value
            elif isinstance(value, (bool, int, float)):
                params[key] = value
    return params


def notify_level(cfg: dict, overrides: dict | None, kind: str) -> str:
    """What reaches Telegram for this rule on this server: all | critical | none."""
    level = rule_params(cfg, overrides, kind).get("notify", "all")
    return level if level in settings_store.NOTIFY_LEVELS else "all"


def effective_interval(state_interval, cfg: dict | None = None, overrides: dict | None = None) -> int:
    """The beat spacing "late" is judged against: the larger of what the agent
    last reported, the interval configured now (an agent that has not yet picked
    up a raised interval is still beating at the old one, and must not look
    late meanwhile) and a per-server `interval_s` override, if there is one."""
    cfg = cfg or settings()
    values = [state_interval or 10, cfg.get("interval_s") or 0]
    extra = (overrides or {}).get("interval_s")
    if isinstance(extra, (int, float)) and not isinstance(extra, bool) and extra > 0:
        values.append(extra)
    return int(max(values))


# ------------------------------------------------------------ server config

CONFIG_DEFAULT = {
    "role": "",
    "location": "",
    "services": [],
    "checks": [],
    "cert_paths": [],
    "ifaces": [],
    "overrides": {},
    "marzban_node_ids": [],
    "version": 0,
}


def get_config(conn: sqlite3.Connection, server_id: int) -> dict:
    row = conn.execute("SELECT * FROM mon_config WHERE server_id = ?", (server_id,)).fetchone()
    config = {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v)
              for k, v in CONFIG_DEFAULT.items()}
    if row is None:
        return config
    config["role"] = row["role"] or ""
    config["location"] = row["location"] or ""
    config["services"] = loads(row["services_json"], []) or []
    config["checks"] = loads(row["checks_json"], []) or []
    config["cert_paths"] = loads(row["cert_paths_json"], []) or []
    config["ifaces"] = loads(row["ifaces_json"], []) or []
    config["overrides"] = loads(row["overrides_json"], {}) or {}
    config["marzban_node_ids"] = loads(row["marzban_node_ids_json"], []) or []
    config["version"] = int(row["version"] or 0)
    return config


def agent_config(conn: sqlite3.Connection, server_id: int) -> dict:
    """The `config` object of the heartbeat response (docs section 1.3)."""
    cfg = settings()
    stored = get_config(conn, server_id)
    return {
        # Two counters that only ever grow, so the sum changes exactly when
        # either the server's own config or the global intervals did.
        "version": 1 + stored["version"] + int(cfg.get("rev", 0)),
        "interval_s": int(cfg["interval_s"]),
        "top_interval_s": int(cfg["top_interval_s"]),
        "docker_interval_s": int(cfg["docker_interval_s"]),
        "topology_v3": True,
        "services": stored["services"],
        "checks": stored["checks"],
        "cert_paths": stored["cert_paths"],
    }


# ----------------------------------------------------------------- silences


def is_silenced(conn: sqlite3.Connection, server_id: int, kind: str, at: datetime) -> bool:
    stamp = iso(at)
    row = conn.execute(
        "SELECT 1 FROM mon_silences WHERE starts_at <= ? AND ends_at > ?"
        " AND (server_id IS NULL OR server_id = ?) AND (kind IS NULL OR kind = ?) LIMIT 1",
        (stamp, stamp, server_id, kind),
    ).fetchone()
    return row is not None


# --------------------------------------------------------- batched deletion

BATCH = 5000

# The columns that identify a row, for the tables with no rowid alias.
_ROW_KEY = {
    "mon_samples": "server_id, ts",
    "mon_rollup": "server_id, res, ts, metric",
    "mon_proc_samples": "server_id, ts, name",
    "mon_events": "id",
    "mon_commands": "id",
    "mon_silences": "id",
    "mon_certs": "server_id, domain, path",
    "mon_cert_ignores": "server_id, domain",
    "mon_dismissals": "server_id, kind, key",
}


def delete_in_batches(
    conn: sqlite3.Connection, table: str, where: str, params: tuple = (), batch: int | None = None
) -> tuple[int, int]:
    """DELETE ... WHERE `where`, at most `batch` rows per statement, each in
    its own short transaction so a big prune never holds the write lock for
    long. Returns (rows deleted, statements run)."""
    size = batch or BATCH
    key = _ROW_KEY[table]
    total = statements = 0
    while True:
        cur = conn.execute(
            f"DELETE FROM {table} WHERE ({key}) IN "
            f"(SELECT {key} FROM {table} WHERE {where} LIMIT ?)",
            (*params, size),
        )
        conn.commit()
        statements += 1
        total += cur.rowcount
        if cur.rowcount < size:
            return total, statements
        time.sleep(0.01)  # let the heartbeat writers in between batches


def purge_server(server_id: int) -> dict[str, int]:
    """Delete everything monitoring holds for a server that was removed."""
    removed: dict[str, int] = {}
    with connect() as conn:
        for table in ("mon_samples", "mon_rollup", "mon_proc_samples", "mon_events",
                      "mon_commands", "mon_certs", "mon_cert_ignores", "mon_silences",
                      "mon_dismissals"):
            removed[table], _ = delete_in_batches(conn, table, "server_id = ?", (server_id,))
        for table in ("mon_state", "mon_config"):
            cur = conn.execute(f"DELETE FROM {table} WHERE server_id = ?", (server_id,))
            removed[table] = cur.rowcount
        # A Marzban node mapped to the server is still a node: just unmap it.
        cur = conn.execute("UPDATE mon_nodes SET server_id = NULL WHERE server_id = ?", (server_id,))
        removed["mon_nodes"] = cur.rowcount
        conn.commit()
    return removed


# ------------------------------------------------------------ ignored certs


def ignored_certs(conn: sqlite3.Connection, server_id: int | None = None) -> dict[tuple[int, str], dict]:
    """The certificates the superadmin stopped watching, by (server_id, domain)."""
    sql, params = "SELECT * FROM mon_cert_ignores", ()
    if server_id is not None:
        sql, params = sql + " WHERE server_id = ?", (server_id,)
    return {(r["server_id"], r["domain"]): dict(r) for r in conn.execute(sql, params)}


def ignore_cert(conn: sqlite3.Connection, server_id: int, domain: str, by: str | None,
                reason: str | None, at: datetime, replace: bool = True) -> dict:
    """Stop watching a certificate. `replace` is a person doing it (their
    name, time and reason win); without it an existing entry is left alone,
    which is how the automatic one after a remove-from-renewal behaves."""
    conn.execute(
        "INSERT INTO mon_cert_ignores (server_id, domain, ignored_by, ignored_at, reason)"
        " VALUES (?, ?, ?, ?, ?)"
        + (" ON CONFLICT(server_id, domain) DO UPDATE SET ignored_by = excluded.ignored_by,"
           " ignored_at = excluded.ignored_at, reason = excluded.reason"
           if replace else " ON CONFLICT(server_id, domain) DO NOTHING"),
        (server_id, domain, by, iso(at), reason),
    )
    return dict(conn.execute(
        "SELECT * FROM mon_cert_ignores WHERE server_id = ? AND domain = ?", (server_id, domain)
    ).fetchone())


def unignore_cert(conn: sqlite3.Connection, server_id: int, domain: str) -> bool:
    return conn.execute(
        "DELETE FROM mon_cert_ignores WHERE server_id = ? AND domain = ?", (server_id, domain)
    ).rowcount > 0


def days_between(later: datetime, earlier: datetime) -> float:
    return (later - earlier) / timedelta(days=1)
