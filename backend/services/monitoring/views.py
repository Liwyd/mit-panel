"""Read side of the monitoring API: fleet, detail, history, traffic, events.

Rules the numbers follow (docs/monitoring.md): missing is not zero (a bucket
with no data is absent from a series, never filled in), stale is not live (a
server whose agent has gone quiet is flagged `stale` and its severity is never
"ok"), and every response is bounded (series, points, rows).
"""

from __future__ import annotations

import math
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from backend.services.monitoring import renewals, rollup, store

MAX_SERIES = 8
MAX_POINTS = 2000

RANGES = {"1h": 3600, "6h": 6 * 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "90d": 90 * 86400}
# raw up to 6 h, then the coarsest rollup that still gives a readable chart
RESOLUTION_FOR = {"1h": 0, "6h": 0, "24h": 60, "7d": 300, "30d": 3600, "90d": 3600}
TRAFFIC_RANGES = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
PROCESS_RANGES = {"1h": 3600, "6h": 6 * 3600, "24h": 86400, "7d": 7 * 86400}

ONLINE_BEATS = 3
STALE_AFTER_S = 600
CONNECTING_GRACE_S = 300


# ------------------------------------------------------------------- status


def _naive_utc(moment: datetime | None) -> datetime | None:
    return moment.replace(tzinfo=timezone.utc) if moment is not None and moment.tzinfo is None else moment


def status_of(last_beat: datetime | None, interval_s: int, created_at: datetime | None, at: datetime) -> str:
    """online (a beat within 3 intervals), stale (within 10 min), offline;
    connecting for a server that has never reported and is under 5 min old."""
    if last_beat is None:
        created = _naive_utc(created_at)
        if created is not None and (at - created).total_seconds() <= CONNECTING_GRACE_S:
            return "connecting"
        return "offline"
    age = (at - last_beat).total_seconds()
    if age <= ONLINE_BEATS * (interval_s or 10):
        return "online"
    return "stale" if age <= STALE_AFTER_S else "offline"


def _worst(*severities: str) -> str:
    return max(severities, key=lambda s: store.SEVERITY_RANK.get(s, 0))


def _latest_sample(conn: sqlite3.Connection, server_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM mon_samples WHERE server_id = ? ORDER BY ts DESC LIMIT 1", (server_id,)
    ).fetchone()
    return dict(row) if row else None


def _latest_block(sample: dict | None, cores, stale: bool) -> dict | None:
    if sample is None:
        return None
    total, avail = sample.get("mem_total"), sample.get("mem_avail")
    dtotal, dused = sample.get("disk_total"), sample.get("disk_used")
    return {
        "ts": sample["ts"],
        "cpu": sample.get("cpu"),
        "cores": cores,
        "mem_used_pct": round((total - avail) * 100.0 / total, 2) if total and avail is not None else None,
        "mem_avail": avail,
        "swap_used": sample.get("swap_used"),
        "disk_pct": round(dused * 100.0 / dtotal, 2) if dtotal and dused is not None else None,
        "net_rx_bps": sample.get("net_rx_bps"),
        "net_tx_bps": sample.get("net_tx_bps"),
        "psi_cpu10": sample.get("psi_cpu10"),
        "load1": sample.get("load1"),
        "stale": stale,
    }


def _open_events(conn: sqlite3.Connection) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for row in conn.execute(
        "SELECT id, server_id, kind, key, severity, title, detail_json, started_at, updated_at, acked_at"
        " FROM mon_events WHERE resolved_at IS NULL ORDER BY started_at"
    ):
        ev = dict(row)
        ev["detail"] = store.loads(ev.pop("detail_json"), {}) or {}
        out.setdefault(ev["server_id"], []).append(ev)
    return out


def _cert_days(conn: sqlite3.Connection, at: datetime) -> dict[int, list[float]]:
    """Days left of every watched certificate; the ignored ones don't count."""
    out: dict[int, list[float]] = {}
    ignored = store.ignored_certs(conn)
    for row in conn.execute("SELECT server_id, domain, not_after FROM mon_certs"):
        if (row["server_id"], row["domain"]) in ignored:
            continue
        expires = store.parse_iso(row["not_after"])
        if expires is not None:
            out.setdefault(row["server_id"], []).append(store.days_between(expires, at))
    return out


def fleet(conn: sqlite3.Connection, servers: list[dict], at: datetime) -> dict:
    """`servers`: id, name, created_at, last_seen_at (legacy), cpu_cores."""
    events = _open_events(conn)
    certs = _cert_days(conn, at)
    warn_days = store.settings()["rules"]["cert_expiry"]["warn_days"]
    states = {r["server_id"]: dict(r) for r in conn.execute("SELECT * FROM mon_state")}
    configs = {r["server_id"]: dict(r) for r in conn.execute(
        "SELECT server_id, role, location, overrides_json FROM mon_config")}
    cfg = store.settings()
    since = store.iso(at - timedelta(hours=24))

    out = []
    summary = dict(total=0, online=0, stale=0, offline=0, connecting=0, warning=0, critical=0, no_data=0,
                   alerts=0, oom_24h=0, unhealthy_services=0, certs_expiring=0)
    for srv in servers:
        sid = srv["id"]
        state = states.get(sid)
        last_beat = store.parse_iso(state["updated_at"]) if state and state.get("updated_at") else None
        if last_beat is None and srv.get("last_seen_at") is not None:
            last_beat = _naive_utc(srv["last_seen_at"])
        # An agent that has not yet picked up a raised interval still beats at the old one.
        interval = store.effective_interval(
            (state or {}).get("interval_s"), cfg,
            store.loads((configs.get(sid) or {}).get("overrides_json"), {}) or {})
        status = status_of(last_beat, interval, srv.get("created_at"), at)
        sample = _latest_sample(conn, sid)
        mine = [e for e in events.get(sid, [])]

        severity = "ok"
        for e in mine:
            severity = _worst(severity, e["severity"])
        if status in ("stale", "offline"):
            severity = _worst(severity, "warning" if status == "stale" or sample is None else "critical")

        services = store.loads((state or {}).get("services_json"), {}).get("services", []) if state else []
        # Same rule as the service_failed alert: a failed unit, or one with an open
        # incident (it was running and stopped). Units that are simply off or not
        # installed are a choice, not an outage.
        bad_names = {s.get("name") for s in services
                     if (s.get("active") or "") == "failed" and (s.get("load") or "") != "not-found"}
        bad_names |= {e.get("key") for e in mine if e.get("kind") == "service_failed"}
        bad = len({n for n in bad_names if n})
        days = certs.get(sid, [])
        cfg = configs.get(sid, {})
        out.append({
            "id": sid,
            "name": srv["name"],
            "renewal": renewals.state(conn, sid, srv.get("token", ""), renewals.today(at)),
            "role": cfg.get("role") or "",
            "location": cfg.get("location") or "",
            "status": status,
            "last_seen_at": store.iso(last_beat) if last_beat else None,
            "agent_version": (state or {}).get("agent_version"),
            "severity": severity,
            "latest": _latest_block(sample, (state or {}).get("cpu_cores") or srv.get("cpu_cores"),
                                    stale=status != "online"),
            "alerts": [{"kind": e["kind"], "severity": e["severity"], "title": e["title"]} for e in mine],
            "services_bad": bad,
            "certs_min_days": round(min(days), 1) if days else None,
        })
        summary["total"] += 1
        summary[status] += 1
        if sample is None:
            summary["no_data"] += 1
        if severity in ("warning", "critical"):
            summary[severity] += 1
        summary["alerts"] += sum(1 for e in mine if e["severity"] in ("warning", "critical"))
        summary["unhealthy_services"] += bad
        summary["certs_expiring"] += sum(1 for d in days if d < warn_days)

    for row in conn.execute(
        "SELECT detail_json FROM mon_events WHERE kind = 'oom_kill' AND started_at >= ?", (since,)
    ):
        summary["oom_24h"] += int((store.loads(row["detail_json"], {}) or {}).get("count", 1))
    # incidents that belong to no monitored server (Marzban nodes not mapped to one)
    unmapped = events.get(0, [])
    summary["alerts"] += sum(1 for e in unmapped if e["severity"] in ("warning", "critical"))
    return {
        "generated_at": store.iso(at),
        "summary": summary,
        "servers": out,
        "node_alerts": [{"kind": e["kind"], "severity": e["severity"], "title": e["title"],
                         "key": e["key"], "text": e["detail"].get("text")} for e in unmapped],
    }


# ------------------------------------------------------------------- detail


def server_detail(conn: sqlite3.Connection, server: dict, at: datetime) -> dict:
    sid = server["id"]
    state_row = conn.execute("SELECT * FROM mon_state WHERE server_id = ?", (sid,)).fetchone()
    state = dict(state_row) if state_row else {}
    last_beat = store.parse_iso(state.get("updated_at")) or _naive_utc(server.get("last_seen_at"))
    config = store.get_config(conn, sid)
    interval = store.effective_interval(state.get("interval_s"), store.settings(), config["overrides"])
    status = status_of(last_beat, interval, server.get("created_at"), at)
    sample = _latest_sample(conn, sid)
    ignored = store.ignored_certs(conn, sid)
    certs = [_cert_row(dict(row), ignored, at)
             for row in conn.execute("SELECT * FROM mon_certs WHERE server_id = ? ORDER BY not_after", (sid,))]
    active = []
    for row in conn.execute(
        "SELECT * FROM mon_events WHERE server_id = ? AND resolved_at IS NULL ORDER BY started_at DESC", (sid,)
    ):
        ev = dict(row)
        ev["detail"] = store.loads(ev.pop("detail_json"), {}) or {}
        active.append(ev)
    severity = "ok"
    for e in active:
        severity = _worst(severity, e["severity"])
    if status in ("stale", "offline"):
        severity = _worst(severity, "warning" if status == "stale" or sample is None else "critical")
    return {
        "id": sid,
        "name": server["name"],
        "renewal": renewals.state(conn, sid, server.get("token", ""), renewals.today(at)),
        "status": status,
        "severity": severity,
        "last_seen_at": store.iso(last_beat) if last_beat else None,
        "agent": {
            "version": state.get("agent_version"),
            "boot_id": state.get("boot_id"),
            "capabilities": store.loads(state.get("capabilities"), []) or [],
            "interval_s": state.get("interval_s"),
            "clock_skew_s": state.get("clock_skew_s"),
        },
        "latest": _latest_block(sample, state.get("cpu_cores") or server.get("cpu_cores"), status != "online"),
        "sample": sample,
        "static": store.loads(state.get("static_json"), None),
        "docker": store.loads(state.get("docker_json"), None),
        "services": store.loads(state.get("services_json"), None),
        "checks": store.loads(state.get("checks_json"), None),
        "top": store.loads(state.get("top_json"), None),
        "certs": certs,
        "config": config,
        "events": active,
    }


# ------------------------------------------------------------------ history


def _group(points: list[tuple], width: int, kind: str) -> list[tuple]:
    """Merge buckets that fall in the same `width`-second slot.
    points: (epoch, avg, min, max, n). An "avg" metric merges as the mean
    weighted by n; a "sum" metric adds the sums."""
    merged: dict[int, list] = {}
    for t, avg, mn, mx, n in points:
        b = int(t) // width * width
        slot = merged.get(b)
        add = avg * n if kind == "avg" else avg
        if slot is None:
            merged[b] = [add, mn, mx, n]
        else:
            slot[0] += add
            slot[1], slot[2], slot[3] = min(slot[1], mn), max(slot[2], mx), slot[3] + n
    return [(b, (s[0] / s[3] if kind == "avg" else s[0]), s[1], s[2], s[3]) for b, s in sorted(merged.items())]


def _fit(lists: list[tuple[list[tuple], str]], base_res: int) -> tuple[list[list[tuple]], int]:
    """Coarsen every series by the same factor until none has more than
    MAX_POINTS points, so all series of one response share one resolution."""
    longest = max((len(p) for p, _ in lists), default=0)
    if longest <= MAX_POINTS:
        return [p for p, _ in lists], base_res
    factor = math.ceil(longest / MAX_POINTS)
    while True:
        grouped = [_group(p, base_res * factor, k) for p, k in lists]
        if all(len(g) <= MAX_POINTS for g in grouped):
            return grouped, base_res * factor
        factor += 1


def history(conn: sqlite3.Connection, server_ids: list[int], metrics: list[str], range_: str,
            at: datetime) -> dict:
    res = RESOLUTION_FOR[range_]
    start = at - timedelta(seconds=RANGES[range_])
    base = res or int(store.settings()["interval_s"])
    keys, lists = [], []
    for sid in server_ids:
        for name in metrics:
            metric = store.METRIC_BY_NAME[name]
            if res == 0:
                rows = conn.execute(
                    f"SELECT ts, v FROM (SELECT ts, {metric.expr} AS v FROM mon_samples"
                    f" WHERE server_id = ? AND ts >= ? AND ts <= ?) WHERE v IS NOT NULL ORDER BY ts",
                    (sid, store.iso(start), store.iso(at)),
                ).fetchall()
                points = [(store.epoch(r["ts"]), r["v"], r["v"], r["v"], 1) for r in rows]
            else:
                rows = conn.execute(
                    "SELECT ts, avg, min, max, n FROM mon_rollup WHERE server_id = ? AND res = ?"
                    " AND metric = ? AND ts >= ? AND ts <= ? AND n > 0 ORDER BY ts",
                    (sid, res, name, store.iso(start), store.iso(at)),
                ).fetchall()
                points = [(store.epoch(r["ts"]), r["avg"], r["min"], r["max"], r["n"]) for r in rows]
            keys.append((sid, name, metric.kind))
            lists.append((points, metric.kind))
    grouped, effective = _fit(lists, base)
    series = [{
        "server_id": sid,
        "metric": name,
        "kind": kind,
        "points": [
            [store.iso(datetime.fromtimestamp(t, tz=timezone.utc)), _r(a), _r(lo), _r(hi)]
            for t, a, lo, hi, _n in pts
        ],
    } for (sid, name, kind), pts in zip(keys, grouped)]
    return {
        "range": range_,
        "res": effective,
        "source": "raw" if res == 0 else "rollup",
        "from": store.iso(start),
        "to": store.iso(at),
        "series": series,
    }


def _r(value):
    return None if value is None else round(float(value), 4)


# ------------------------------------------------------------------ traffic


def traffic(conn: sqlite3.Connection, server_ids: list[int], range_: str, at: datetime) -> dict:
    """Daily rx/tx totals (UTC days) per server, summed from the finest data
    that is available for each stretch of time, without counting any twice."""
    start = at - timedelta(seconds=TRAFFIC_RANGES[range_])
    start = start.replace(minute=0, second=0)
    marks = rollup.watermarks(conn)
    b3600 = max(marks[3600] or start, start)
    b300 = max(marks[300] or b3600, b3600)
    b60 = max(marks[60] or b300, b300)
    segments = [(3600, start, b3600), (300, b3600, b300), (60, b300, b60)]
    ids = ",".join(str(int(i)) for i in server_ids)
    totals: dict[tuple[int, str], list[float]] = {}

    def add(sid, day, rx, tx):
        slot = totals.setdefault((sid, day), [0.0, 0.0])
        slot[0] += rx or 0
        slot[1] += tx or 0

    for res, lo, hi in segments:
        if lo >= hi:
            continue
        for row in conn.execute(
            f"SELECT server_id, substr(ts, 1, 10) AS day,"
            f" SUM(CASE WHEN metric = 'net_rx_bytes' THEN avg END) AS rx,"
            f" SUM(CASE WHEN metric = 'net_tx_bytes' THEN avg END) AS tx"
            f" FROM mon_rollup WHERE res = ? AND ts >= ? AND ts < ? AND server_id IN ({ids})"
            f" AND metric IN ('net_rx_bytes', 'net_tx_bytes') GROUP BY server_id, day",
            (res, store.iso(lo), store.iso(hi)),
        ):
            add(row["server_id"], row["day"], row["rx"], row["tx"])
    for row in conn.execute(
        f"SELECT server_id, substr(ts, 1, 10) AS day, SUM(net_rx_bytes) AS rx, SUM(net_tx_bytes) AS tx"
        f" FROM mon_samples WHERE ts >= ? AND ts <= ? AND server_id IN ({ids}) GROUP BY server_id, day",
        (store.iso(b60), store.iso(at)),
    ):
        add(row["server_id"], row["day"], row["rx"], row["tx"])

    servers = []
    for sid in server_ids:
        days = [{"day": d, "rx": int(v[0]), "tx": int(v[1])}
                for (s, d), v in sorted(totals.items()) if s == sid]
        servers.append({
            "server_id": sid, "days": days,
            "rx_total": sum(d["rx"] for d in days), "tx_total": sum(d["tx"] for d in days),
        })
    return {"range": range_, "from": store.iso(start), "to": store.iso(at), "tz": "UTC", "servers": servers}


# ---------------------------------------------------------------- processes


def processes(conn: sqlite3.Connection, server_id: int, range_: str, at: datetime) -> dict:
    rows = conn.execute(
        "SELECT name, AVG(cpu_pct) AS avg_cpu, MAX(cpu_pct) AS max_cpu, MAX(rss) AS max_rss,"
        " AVG(rss) AS avg_rss, COUNT(*) AS samples FROM mon_proc_samples"
        " WHERE server_id = ? AND ts >= ? AND ts <= ? GROUP BY name ORDER BY avg_cpu DESC LIMIT 50",
        (server_id, store.iso(at - timedelta(seconds=PROCESS_RANGES[range_])), store.iso(at)),
    ).fetchall()
    return {
        "range": range_,
        "processes": [{
            "name": r["name"], "avg_cpu": _r(r["avg_cpu"]), "max_cpu": _r(r["max_cpu"]),
            "max_rss": r["max_rss"], "avg_rss": int(r["avg_rss"] or 0), "samples": r["samples"],
        } for r in rows],
    }


# ------------------------------------------------------------------- events


def events(conn: sqlite3.Connection, *, server_id=None, severity=None, kind=None, status="all",
           start=None, end=None, limit=200) -> list[dict]:
    where, params = [], []
    if server_id is not None:
        where.append("e.server_id = ?")
        params.append(server_id)
    if severity:
        where.append("e.severity = ?")
        params.append(severity)
    if kind:
        where.append("e.kind = ?")
        params.append(kind)
    if status == "active":
        where.append("e.resolved_at IS NULL")
    elif status == "resolved":
        where.append("e.resolved_at IS NOT NULL")
    if start:
        where.append("e.started_at >= ?")
        params.append(start)
    if end:
        where.append("e.started_at <= ?")
        params.append(end)
    sql = "SELECT e.* FROM mon_events e" + (" WHERE " + " AND ".join(where) if where else "")
    rows = conn.execute(sql + " ORDER BY e.started_at DESC, e.id DESC LIMIT ?", (*params, limit)).fetchall()
    out = []
    for row in rows:
        ev = dict(row)
        ev["detail"] = store.loads(ev.pop("detail_json"), {}) or {}
        out.append(ev)
    return out


def ack_event(conn: sqlite3.Connection, event_id: int, by: str, at: datetime) -> dict | None:
    row = conn.execute("SELECT id FROM mon_events WHERE id = ?", (event_id,)).fetchone()
    if row is None:
        return None
    conn.execute(
        "UPDATE mon_events SET acked_at = ?, acked_by = ? WHERE id = ? AND acked_at IS NULL",
        (store.iso(at), by, event_id),
    )
    conn.commit()
    ev = dict(conn.execute("SELECT * FROM mon_events WHERE id = ?", (event_id,)).fetchone())
    ev["detail"] = store.loads(ev.pop("detail_json"), {}) or {}
    return ev


# -------------------------------------------------------------- certs, cmds


def _cert_row(c: dict, ignored: dict[tuple[int, str], dict], at: datetime) -> dict:
    """One mon_certs row as the API shows it, with its ignore state."""
    c["sans"] = store.loads(c.pop("sans_json"), []) or []
    expires = store.parse_iso(c["not_after"])
    c["days_left"] = round(store.days_between(expires, at), 1) if expires else None
    c["renewable"], c["auto_renew"] = bool(c["renewable"]), bool(c["auto_renew"])
    ign = ignored.get((c["server_id"], c["domain"]))
    c["ignored"] = ign is not None
    c["ignored_at"] = ign["ignored_at"] if ign else None
    c["ignored_by"] = ign["ignored_by"] if ign else None
    c["ignored_reason"] = ign["reason"] if ign else None
    return c


def certs(conn: sqlite3.Connection, names: dict[int, str], at: datetime) -> list[dict]:
    ignored = store.ignored_certs(conn)
    out = []
    for row in conn.execute("SELECT * FROM mon_certs ORDER BY not_after"):
        c = _cert_row(dict(row), ignored, at)
        c["server_name"] = names.get(c["server_id"])
        out.append(c)
    return out


def command_log(conn: sqlite3.Connection, server_id: int | None, limit: int = 100) -> list[dict]:
    sql = "SELECT * FROM mon_commands" + (" WHERE server_id = ?" if server_id is not None else "")
    rows = conn.execute(sql + " ORDER BY id DESC LIMIT ?",
                        ((server_id, limit) if server_id is not None else (limit,))).fetchall()
    out = []
    for row in rows:
        c = dict(row)
        c["args"] = store.loads(c.pop("args_json"), {}) or {}
        out.append(c)
    return out


# ------------------------------------------------------------------ storage

_TABLES = ("mon_samples", "mon_rollup", "mon_state", "mon_proc_samples", "mon_events", "mon_certs",
           "mon_cert_ignores", "mon_commands", "mon_config", "mon_silences", "mon_nodes")


def storage(conn: sqlite3.Connection) -> dict:
    tables = []
    for name in _TABLES:
        rows = conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        size = None
        try:  # dbstat is a compile-time option: absent on some builds
            names = [name] + [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = ?", (name,))]
            size = sum(conn.execute("SELECT COALESCE(SUM(pgsize), 0) FROM dbstat WHERE name = ?", (n,)).fetchone()[0]
                       for n in names)
        except sqlite3.Error:
            size = None
        tables.append({"table": name, "rows": rows, "bytes": size})
    path = store.bot_db.bot_config.sqlite_path
    sizes = {}
    for label, suffix in (("db_bytes", ""), ("wal_bytes", "-wal")):
        try:
            sizes[label] = os.path.getsize(path + suffix)
        except OSError:
            sizes[label] = None
    return {
        "tables": tables,
        **sizes,
        "retention": store.settings()["retention"],
        "rollup_watermarks": {str(r): (store.iso(w) if w else None) for r, w in rollup.watermarks(conn).items()},
    }
