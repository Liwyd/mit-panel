"""Read-only network overhead estimates and manually recorded vendor readings.

System traffic comes from the existing agent rollups. Marzban node usage is
sampled once per hour in the background; no traffic counter is reset here.
"""
from __future__ import annotations

import asyncio
import math
from backend.services.monitoring import attribution
import time
from datetime import timedelta

from backend.db import crud, engin
from backend.services.monitoring import alerts, store
from backend.utils.logger import logger

_last_poll = 0.0
POLL_EVERY_S = 3600
RETENTION_HOURS = 48
OVERHEAD_ALERT_THRESHOLD = 0.5
OVERHEAD_ALERT_HOURS = 3
POOLED_KEY = "__pooled_ingress__"


def get_config(conn):
    out = []
    for row in conn.execute("SELECT * FROM mon_overhead_config ORDER BY server_id"):
        item = dict(row)
        item["node_coefficients"] = store.loads(item.pop("node_coefficients_json"), {}) or {}
        item["roles"] = store.loads(item.pop("roles_json", "[]"), []) or ([item["role"]] if item["role"] else [])
        item["route_ids"] = store.loads(item.pop("route_ids_json", "[]"), []) or ([item["route_id"]] if item["route_id"] else [])
        out.append(item)
    return out


def put_config(conn, data: dict) -> dict:
    coeffs = data.get("node_coefficients", {})
    conn.execute(
        "INSERT INTO mon_overhead_config(server_id,role,route_id,route_mode,cost_per_gb,cost_currency,node_coefficients_json,roles_json,route_ids_json,rx_weight,tx_weight)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(server_id) DO UPDATE SET role=excluded.role,route_id=excluded.route_id,"
        " route_mode=excluded.route_mode,cost_per_gb=excluded.cost_per_gb,cost_currency=excluded.cost_currency,"
        " node_coefficients_json=excluded.node_coefficients_json,roles_json=excluded.roles_json,route_ids_json=excluded.route_ids_json,"
        " rx_weight=excluded.rx_weight,tx_weight=excluded.tx_weight",
        (data["server_id"], (data.get("roles") or [data.get("role", "other")])[0], (data.get("route_ids") or [data.get("route_id", "")])[0],
         data.get("route_mode", "shared"), data.get("cost_per_gb"), data.get("cost_currency", "toman"),
         store.dumps(coeffs), store.dumps(data.get("roles") or [data.get("role", "other")]),
         store.dumps(data.get("route_ids") or ([data["route_id"]] if data.get("route_id") else [])),
         data.get("rx_weight", 1), data.get("tx_weight", 0)),
    )
    conn.commit()
    return next(x for x in get_config(conn) if x["server_id"] == data["server_id"])


def add_snapshot(conn, data: dict, at):
    stamp = store.iso(store.parse_iso(data.get("at")) or at)
    conn.execute("INSERT INTO mon_overhead_snapshots(source,server_id,at,quota_gb,package_gb,counter_gb) VALUES(?,?,?,?,?,?)",
                 (data["source"], data.get("server_id"), stamp, data.get("quota_gb"),
                  data.get("package_gb"), data.get("counter_gb")))
    # This is intentionally a small bounded history for manual readings.
    conn.execute("DELETE FROM mon_overhead_snapshots WHERE at < ?", (store.iso(at - timedelta(days=30)),))
    conn.commit()


def _byte_total(conn, server_id: int, metric: str, start: str, end: str) -> int:
    raw = conn.execute(f"SELECT COALESCE(SUM({metric}),0) FROM mon_samples WHERE server_id=? AND ts>=? AND ts<?",
                       (server_id, start, end)).fetchone()[0]
    # Raw coverage is authoritative for the last 48h. Older windows use hourly
    # rollups so the display never silently turns missing data into zero.
    if raw:
        return int(raw)
    return int(conn.execute("SELECT COALESCE(SUM(avg),0) FROM mon_rollup WHERE server_id=? AND res=3600 AND metric=? AND ts>=? AND ts<?",
                            (server_id, metric, start, end)).fetchone()[0])


def summary(conn, servers: list[dict], hours: int, at):
    end = at.replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=hours)
    start_s, end_s = store.iso(start), store.iso(end)
    configs = {x["server_id"]: x for x in get_config(conn)}
    _, info = attribution.plan(conn, servers, at, end - timedelta(hours=1))
    intervals = dict(conn.execute("SELECT server_id,interval_s FROM mon_state"))
    stored_rows = conn.execute("SELECT panel_id,node_id,name,ts,rx_bytes,tx_bytes,user_used_bytes,mapped_coefficients_json FROM mon_overhead_node_hourly WHERE ts>=? AND ts<?", (start_s, end_s)).fetchall()
    expected_by_ts = {}
    pooled_by_ts = {}
    for row in stored_rows:
        stamp = row["ts"]
        snapshot = store.loads(row["mapped_coefficients_json"], {}) or {}
        pooled = snapshot.get(POOLED_KEY)
        if pooled_by_ts.setdefault(stamp, pooled) != pooled:
            pooled_by_ts[stamp] = None
        strict_snapshot = {key: value for key, value in snapshot.items() if key != POOLED_KEY}
        if expected_by_ts.setdefault(stamp, strict_snapshot) != strict_snapshot:
            expected_by_ts[stamp] = {}
    for snapshot in expected_by_ts.values():
        seen = set()
        duplicates = set()
        for keys in snapshot.values():
            duplicates.update(seen.intersection(keys))
            seen.update(keys)
        for sid in list(snapshot):
            if duplicates.intersection(snapshot[sid]):
                del snapshot[sid]
    result = []
    host_hours_by_server = {}
    host_values_by_server = {}
    pool_servers = []
    totals = {k: None for k in ("rx_bytes", "tx_bytes", "billed_bytes", "weighted_bytes", "raw_proxy_bytes", "raw_user_bytes", "raw_node_bytes", "cost_toman")}
    for server in servers:
        sid = server["id"]
        cfg = configs.get(sid, {})
        node_hours = {}
        for row in stored_rows:
            expected = (expected_by_ts.get(row["ts"], {}).get(str(sid)) or {})
            node_key = f"{row['panel_id']}:{row['node_id']}"
            if node_key not in expected:
                continue
            coefficient = float(expected[node_key])
            node_hours[row["ts"]] = node_hours.get(row["ts"], []) + [{
                "panel_id": row["panel_id"], "node_id": row["node_id"], "name": row["name"],
                "rx_bytes": int(row["rx_bytes"] or 0), "tx_bytes": int(row["tx_bytes"] or 0),
                "user_used_bytes": row["user_used_bytes"],
                "coefficient": coefficient, "ts": row["ts"]}]
        host_hours = {}
        minimum = math.ceil(0.90 * 3600 / max(1, intervals.get(sid) or 60))
        sparse = False
        for row in conn.execute("SELECT ts,metric,avg,n FROM mon_rollup WHERE server_id=? AND res=3600 AND metric IN ('net_rx_bytes','net_tx_bytes') AND ts>=? AND ts<?", (sid, start_s, end_s)):
            if row["n"] < minimum:
                sparse |= row["ts"] in node_hours
                continue
            host_hours.setdefault(row["ts"], {})[row["metric"]] = row["avg"]
        measured_host_hours = sorted(
            ts for ts, values in host_hours.items()
            if values.get("net_rx_bytes") is not None and values.get("net_tx_bytes") is not None
        )
        host_hours_by_server[sid] = measured_host_hours
        host_values_by_server[sid] = host_hours
        if "iran_ingress" in (info.get(sid, {}).get("roles") or []) and info.get(sid, {}).get("candidate_coefficients"):
            pool_servers.append(server)
        common_hours = sorted(ts for ts in node_hours if
                              all(n["user_used_bytes"] is not None and n["coefficient"] > 0 for n in node_hours[ts]) and
                              {f"{n['panel_id']}:{n['node_id']}" for n in node_hours[ts]} == set((expected_by_ts.get(ts, {}).get(str(sid)) or {})) and ts in host_hours and
                              host_hours[ts].get("net_rx_bytes") is not None and host_hours[ts].get("net_tx_bytes") is not None)
        rx = sum(int(host_hours[h]["net_rx_bytes"] or 0) for h in common_hours) if common_hours else None
        tx = sum(int(host_hours[h]["net_tx_bytes"] or 0) for h in common_hours) if common_hours else None
        host_rx = sum(int(host_hours[h]["net_rx_bytes"] or 0) for h in measured_host_hours) if measured_host_hours else None
        host_tx = sum(int(host_hours[h]["net_tx_bytes"] or 0) for h in measured_host_hours) if measured_host_hours else None
        nodes = [n for h in common_hours for n in node_hours[h]]
        proxy = sum(n["rx_bytes"] + n["tx_bytes"] for n in nodes) if nodes else None
        user_complete = bool(nodes) and all(n["user_used_bytes"] is not None for n in nodes)
        weighted = sum(n["user_used_bytes"] for n in nodes) if user_complete else None
        raw_user = (sum(round(n["user_used_bytes"] / n["coefficient"]) for n in nodes)
                    if user_complete and all(n["coefficient"] > 0 for n in nodes) else None)
        rx_weight, tx_weight = float(cfg.get("rx_weight", 1)), float(cfg.get("tx_weight", 0))
        billed = round(rx * rx_weight + tx * tx_weight) if rx is not None and tx is not None else None
        cost_estimate = (billed / 1_000_000_000) * float(cfg.get("cost_per_gb") or 0) if billed is not None else None
        currency = cfg.get("cost_currency", "toman")
        cost = cost_estimate if currency == "toman" else None
        coverage = "measured" if common_hours else "missing"
        confidence = "medium" if common_hours else "low"
        item = {"server_id": sid, "name": server["name"], "role": cfg.get("role", "other"), "roles": cfg.get("roles", ["other"]),
                "route": cfg.get("route_id", ""), "route_ids": cfg.get("route_ids", []), "route_mode": cfg.get("route_mode", "shared"),
                "rx_bytes": rx, "tx_bytes": tx, "billed_bytes": billed, "weighted_bytes": weighted,
                # Host counters are independently measured and remain useful when
                # node attribution is unavailable. Comparison totals above stay
                # restricted to common host/node hours.
                "host_rx_bytes": host_rx, "host_tx_bytes": host_tx,
                "host_billed_bytes": (round(host_rx * rx_weight + host_tx * tx_weight)
                                      if host_rx is not None and host_tx is not None else None),
                "host_hours": len(measured_host_hours),
                "raw_proxy_bytes": proxy, "raw_node_bytes": proxy,
                "raw_user_bytes": raw_user, "weighted_user_bytes": weighted,
                "directional_weighted_bytes": billed,
                "cost_toman": round(cost, 2) if cost is not None else None,
                "cost_amount": round(cost_estimate, 2) if cost_estimate is not None else None,
                "cost_currency": currency, "confidence": confidence,
                "weighted_vs_billed_ratio": (weighted / billed) if weighted is not None and billed else None,
                "weighted_minus_billed_bytes": (weighted - billed) if weighted is not None and billed is not None else None,
                "overhead_factor": (billed / raw_user) if billed is not None and raw_user else None,
                "overhead_pct": ((billed / raw_user - 1) * 100) if billed is not None and raw_user else None,
                "user_usage_coverage": "measured" if user_complete else "missing",
                "coverage": coverage,
                "host_coverage": "measured" if measured_host_hours else "missing",
                "attribution_coverage": "measured" if common_hours else "missing",
                "nodes": [{**n, "proxy_bytes": n["rx_bytes"] + n["tx_bytes"],
                    "raw_node_bytes": n["rx_bytes"] + n["tx_bytes"],
                    "user_bytes": n["user_used_bytes"],
                    "raw_user_bytes_estimate": (round(n["user_used_bytes"] / n["coefficient"])
                                                if n["user_used_bytes"] is not None and n["coefficient"] > 0 else None),
                    "usage_bytes": n["user_used_bytes"], "weighted_bytes": n["user_used_bytes"],
                    "weighted_user_bytes": n["user_used_bytes"]} for n in nodes], "hourly": []}
        item.update({key: value for key, value in info[sid].items()
                     if key != "candidate_coefficients"})
        item["matched_hours"] = len(common_hours)
        if item["mapping_reason"] == "ready" and not common_hours:
            item["mapping_reason"] = "insufficient_samples" if sparse else "missing_data"
        result.append(item)
        is_iran_ingress = "iran_ingress" in item["roles"]
        if is_iran_ingress:
            for key in totals:
                if key == "cost_toman" and item["cost_currency"] != "toman":
                    continue
                if item[key] is not None:
                    totals[key] = (totals[key] or 0) + item[key]
        item["hourly"] = [{"ts": h, "rx_bytes": int(host_hours[h]["net_rx_bytes"] or 0),
                           "tx_bytes": int(host_hours[h]["net_tx_bytes"] or 0),
                           "billed_bytes": round(int(host_hours[h]["net_rx_bytes"] or 0) * rx_weight + int(host_hours[h]["net_tx_bytes"] or 0) * tx_weight),
                           "host_billed_bytes": round(int(host_hours[h]["net_rx_bytes"] or 0) * rx_weight + int(host_hours[h]["net_tx_bytes"] or 0) * tx_weight),
                           "weighted_bytes": (sum(n["user_used_bytes"] for n in node_hours[h])
                                              if h in common_hours else None),
                           "weighted_user_bytes": (sum(n["user_used_bytes"] for n in node_hours[h])
                                                   if h in common_hours else None),
                           "raw_node_bytes": (sum(n["rx_bytes"] + n["tx_bytes"] for n in node_hours[h])
                                              if h in common_hours else None),
                           "raw_user_bytes": (sum(round(n["user_used_bytes"] / n["coefficient"]) for n in node_hours[h])
                                              if h in common_hours else None),
                           "attribution_matched": h in common_hours}
                          for h in measured_host_hours]
    pooled = {"host_billed_bytes": None, "weighted_user_bytes": None,
              "raw_node_bytes": None, "factor": None, "overhead_pct": None,
              "excess_bytes": None, "excess_gb": None, "matched_hours": 0,
              "weighted_coverage": "missing", "node_count": 0,
              "coverage": "missing", "servers": [], "hourly": [],
              "sources": {"raw_node_bytes": "marzban_nodes_usage",
                          "weighted_user_bytes": "marzban_users_usage",
                          "host_billed_bytes": "agent_host_network_rollup"},
              "scope_note": "جمع نودهای ریموت یکتای نامزد ورودی‌ها: خام از /nodes/usage، مصرف کاربر با ضریب از /users/usage، و پرداخت مرکز داده برآوردی از شمارنده‌های میزبان؛ master مرزبان در این جمع نیست."}
    pooled_nodes = set()
    for server in pool_servers:
        pooled_nodes.update((info[server["id"]].get("candidate_coefficients") or {}).keys())
    matched_pool_hours = []
    if pool_servers and pooled_nodes:
        pooled["servers"] = [server["id"] for server in pool_servers]
        pooled["node_count"] = len(pooled_nodes)
        for stamp, snapshot in pooled_by_ts.items():
            if not snapshot or sorted(snapshot.get("servers") or []) != sorted(pooled["servers"]):
                continue
            # New snapshots store node keys directly. Older rows stored the same
            # scope alongside coefficients; reuse only raw node counters and the
            # already-weighted user API values, never convert either retroactively.
            expected_nodes = set(snapshot.get("nodes") or
                                 (snapshot.get("coefficients") or {}).keys())
            if expected_nodes != pooled_nodes:
                continue
            rows_by_key = {f"{row['panel_id']}:{row['node_id']}": row
                           for row in stored_rows if row["ts"] == stamp}
            if not expected_nodes.issubset(rows_by_key):
                continue
            if any(stamp not in host_hours_by_server.get(server["id"], [])
                   for server in pool_servers):
                continue
            rows = [rows_by_key[key] for key in sorted(expected_nodes)]
            hour_host_total = 0.0
            for server in pool_servers:
                cfg = configs.get(server["id"], {})
                hh = host_values_by_server[server["id"]][stamp]
                hour_host_total += (int(hh["net_rx_bytes"] or 0) * float(cfg.get("rx_weight", 1))
                                    + int(hh["net_tx_bytes"] or 0) * float(cfg.get("tx_weight", 0)))
            hour_raw = sum(int(row["rx_bytes"] or 0) + int(row["tx_bytes"] or 0) for row in rows)
            weighted_complete = all(row["user_used_bytes"] is not None for row in rows)
            hour_weighted = (sum(int(row["user_used_bytes"]) for row in rows)
                             if weighted_complete else None)
            paid = round(hour_host_total)
            excess = round(hour_host_total - hour_raw)
            matched_pool_hours.append({"ts": stamp, "host_billed_bytes": paid,
                                       "weighted_user_bytes": hour_weighted,
                                       "raw_node_bytes": hour_raw,
                                       "factor": hour_host_total / hour_raw if hour_raw else None,
                                       "overhead_pct": ((hour_host_total / hour_raw - 1) * 100)
                                       if hour_raw else None,
                                       "excess_bytes": excess,
                                       "excess_gb": (hour_host_total - hour_raw) / 1_000_000_000,
                                       "coverage": "measured",
                                       "weighted_coverage": "measured" if weighted_complete else "missing"})
    if matched_pool_hours:
        host_total = sum(p["host_billed_bytes"] for p in matched_pool_hours)
        raw_total = sum(p["raw_node_bytes"] for p in matched_pool_hours)
        weighted_complete = all(p["weighted_coverage"] == "measured" for p in matched_pool_hours)
        pooled.update({"host_billed_bytes": host_total,
                       "raw_node_bytes": raw_total,
                       "weighted_user_bytes": (sum(p["weighted_user_bytes"] for p in matched_pool_hours)
                                               if weighted_complete else None),
                       "factor": host_total / raw_total if raw_total else None,
                       "overhead_pct": ((host_total / raw_total - 1) * 100) if raw_total else None,
                       "excess_bytes": host_total - raw_total,
                       "excess_gb": (host_total - raw_total) / 1_000_000_000,
                       "matched_hours": len(matched_pool_hours),
                       "weighted_coverage": "measured" if weighted_complete else "partial",
                       "coverage": "measured"})
    elif pool_servers:
        pooled["coverage"] = "missing_nodes_or_host_data"
    hour_lookup = {point["ts"]: point for point in matched_pool_hours}
    pooled["hourly"] = [hour_lookup.get(store.iso(start + timedelta(hours=index)), {
        "ts": store.iso(start + timedelta(hours=index)), "host_billed_bytes": None,
        "weighted_user_bytes": None, "raw_node_bytes": None, "factor": None,
        "overhead_pct": None, "excess_bytes": None, "excess_gb": None,
        "coverage": "missing", "weighted_coverage": "missing"})
        for index in range(hours)]
    snapshots = [dict(r) for r in conn.execute("SELECT * FROM mon_overhead_snapshots ORDER BY at DESC LIMIT 100")]
    snapshots.reverse()
    previous = {}
    pending_packages = {}
    last_quota = {}
    last_quota_at = {}
    snapshot_views = {"parsabr": [], "backpack": []}
    for snap in snapshots:
        key = (snap["source"], snap["server_id"])
        prev = previous.get(key)
        snap["interval_start"] = prev["at"] if prev else None
        snap["interval_end"] = snap["at"]
        snap["counter_delta_gb"] = (snap["counter_gb"] - prev["counter_gb"]
                                     if prev and snap["counter_gb"] is not None and prev["counter_gb"] is not None else None)
        snap["quota_change_gb"] = (snap["quota_gb"] - prev["quota_gb"]
                                   if prev and snap["quota_gb"] is not None and prev["quota_gb"] is not None else None)
        # Package-only entries are accumulated until the next remaining-quota
        # reading, so either order of manual entry remains useful.
        key_pending = (snap["source"], snap["server_id"])
        pending_packages[key_pending] = pending_packages.get(key_pending, 0) + max(snap["package_gb"] or 0, 0)
        snap["package_addition_gb"] = snap["package_gb"]
        usage = None
        prior_quota = last_quota.get(key_pending)
        snap["quota_interval_start"] = last_quota_at.get(key_pending)
        if prior_quota is not None and snap["quota_gb"] is not None:
            candidate = prior_quota + pending_packages[key_pending] - snap["quota_gb"]
            usage = candidate if candidate >= 0 else None  # quota reset or inconsistent reading
            pending_packages[key_pending] = 0
        if snap["quota_gb"] is not None:
            last_quota[key_pending] = snap["quota_gb"]
            last_quota_at[key_pending] = snap["at"]
        snap["estimated_usage_gb"] = usage
        snap["reading_valid"] = usage is not None or not prev
        snap["matched_billed_bytes"] = None
        if snap["quota_interval_start"] and snap["server_id"]:
            interval = [r for s in result if s["server_id"] == snap["server_id"] for r in s["hourly"]
                        if snap["quota_interval_start"] <= r["ts"] < snap["at"]]
            snap["matched_billed_bytes"] = sum(r["billed_bytes"] for r in interval) if interval else None
        snapshot_views[snap["source"]].append(snap)
        previous[key] = snap
    routes = {}
    for item in result:
        for route in item["route_ids"]:
            routes.setdefault(route, []).append(item["server_id"])
    recommendations = []
    for route, ids in routes.items():
        if len(ids) > 1 and any(configs.get(i, {}).get("route_mode") == "shared" for i in ids):
            recommendations.append({"kind": "double_count_risk", "text": f"مسیر مشترک «{route}» به چند سرور وصل شده است؛ تا زمان روشن شدن مسیر، جمع آن‌ها ممکن است دوباره‌شماری شود.", "confidence": "high"})
    if any(x["coverage"] == "missing" for x in result if "iran_ingress" in x["roles"]):
        recommendations.append({"kind": "missing_data", "text": "برای بعضی سرورها داده هم‌زمان عامل یا مرزبان موجود نیست؛ مقایسه و برآورد هزینه ناقص است.", "confidence": "high"})
    ingress = [x for x in result if "iran_ingress" in x["roles"]]
    windows = {tuple(p["ts"] for p in x["hourly"] if p["attribution_matched"]) for x in ingress}
    complete = len(windows) == 1 and all(x["coverage"] == "measured" for x in ingress)
    if not complete:
        for key in totals:
            totals[key] = None
    elif any(x["cost_currency"] != "toman" for x in ingress):
        totals["cost_toman"] = None
    return {"generated_at": store.iso(at), "period": {"start": start_s, "end": end_s, "hours": hours},
            "totals": {**totals, "confidence": "low" if not result else "medium", "coverage": "measured" if complete else "partial"},
            "servers": result, "pooled_ingress": pooled,
            "recommendations": recommendations, "snapshots": snapshot_views}


def evaluate_anomalies(conn, servers: list[dict], at) -> int:
    """Alert only after three complete hourly samples agree on a large gap."""
    from backend.services.monitoring import alerts

    body = summary(conn, servers, OVERHEAD_ALERT_HOURS, at)
    changed = 0
    names = {s["id"]: s["name"] for s in servers}
    for item in body["servers"]:
        if "iran_ingress" not in item["roles"]:
            continue
        points = item["hourly"]
        valid = len(points) == OVERHEAD_ALERT_HOURS and all(
            p["raw_user_bytes"] is not None and p["raw_user_bytes"] > 0 and p["billed_bytes"] is not None
            for p in points
        )
        key = "network-overhead"
        if valid:
            gaps = [abs(p["billed_bytes"] / p["raw_user_bytes"] - 1) for p in points]
            if all(gap >= OVERHEAD_ALERT_THRESHOLD for gap in gaps):
                latest = gaps[-1] * 100
                alerts.raise_event(conn, item["server_id"], names.get(item["server_id"], item["name"]),
                                   "traffic_discrepancy", "warning", {
                                       "text": f"در {OVERHEAD_ALERT_HOURS} ساعت کامل اخیر، اختلاف ترافیک صورتحساب سرور با مصرف خام کاربران دست‌کم {OVERHEAD_ALERT_THRESHOLD:.0%} بوده است (آخرین اختلاف {latest:.0f}٪).",
                                       "overhead_pct": latest, "hours": OVERHEAD_ALERT_HOURS,
                                   }, at, key=key)
                changed += 1
                continue
            alerts.resolve_event(conn, item["server_id"], names.get(item["server_id"], item["name"]),
                                 "traffic_discrepancy", at, key=key)
    conn.commit()
    return changed


async def poll_nodes(at=None):
    """Fetch one completed hour per active Marzban panel in a background loop."""
    global _last_poll
    if time.monotonic() - _last_poll < POLL_EVERY_S:
        return 0
    _last_poll = time.monotonic()
    at = at or store.now()
    end = at.replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=1)
    def load():
        session = engin.sessionLocal()
        try:
            panels = [(p.id, p.name, p.url, p.username, p.password) for p in crud.get_all_panels(session)
                      if p.panel_type == "marzban" and p.is_active is not False]
            servers = [{"id": s.id, "name": s.name} for s in crud.get_all_servers(session)]
            return panels, servers
        finally:
            session.close()
    panels, servers = await asyncio.to_thread(load)
    with store.connect() as conn:
        conn.execute("DELETE FROM mon_overhead_node_hourly WHERE ts < ?", (store.iso(at - timedelta(hours=RETENTION_HOURS)),))
        conn.execute("DELETE FROM mon_overhead_snapshots WHERE at < ?", (store.iso(at - timedelta(days=30)),))
        conn.commit()
    with store.connect() as conn:
        mapped_coefficients, mapping_info = attribution.plan(conn, servers, at, start)
    pooled_nodes = set()
    for info in mapping_info.values():
        if "iran_ingress" not in (info.get("roles") or []):
            continue
        pooled_nodes.update((info.get("candidate_coefficients") or {}).keys())
    pooled_server_ids = sorted(
        sid for sid, info in mapping_info.items()
        if "iran_ingress" in (info.get("roles") or []) and info.get("candidate_coefficients")
    )
    pooled_snapshot = {"nodes": sorted(pooled_nodes), "servers": pooled_server_ids}
    count = 0
    for panel_id, name, url, username, password in panels:
        strict_nodes = {key for values in mapped_coefficients.values() for key in values
                        if key.startswith(f"{panel_id}:")}
        pool_nodes = {key for key in pooled_nodes if key.startswith(f"{panel_id}:")}
        if not strict_nodes and not pool_nodes:
            continue
        try:
            from backend.services.marzban.api import APIService
            api = APIService(url=url, username=username, password=password)
            end_inclusive = end - timedelta(seconds=1)
            start_text, end_text = start.strftime("%Y-%m-%dT%H:%M:%S"), end_inclusive.strftime("%Y-%m-%dT%H:%M:%S")
            async def read_panel():
                proxy_rows = await api.get_nodes_usage(start_text, end_text)
                admins = await api.get_admins()
                sudo = any(a.get("username") == username and a.get("is_sudo") is True for a in admins if isinstance(a, dict))
                users = await api.get_users_usage(start_text, end_text, []) if sudo else None
                return proxy_rows, users
            def query():
                return asyncio.run(read_panel())
            entries, users = await asyncio.wait_for(asyncio.to_thread(query), 40)
            user_by_node = {}
            if users is not None:
                for row in users:
                    try:
                        node_id = int(row.get("node_id") or 0)
                        if row.get("used_traffic") is not None:
                            user_by_node[node_id] = int(row.get("used_traffic") or 0)
                        else:
                            user_by_node[node_id] = int(row.get("downlink") or 0) + int(row.get("uplink") or 0)
                    except (TypeError, ValueError):
                        continue
            with store.connect() as conn:
                for row in entries:
                    try:
                        node_id = int(row.get("node_id") or 0)
                        if row.get("downlink") is None or row.get("uplink") is None:
                            continue
                        rx, tx = int(row["downlink"]), int(row["uplink"])
                    except (TypeError, ValueError):
                        continue
                    node_key = f"{panel_id}:{node_id}"
                    if node_key not in strict_nodes and node_key not in pool_nodes:
                        continue
                    user_used = user_by_node.get(node_id) if users is not None else None
                    stored_mapping = dict(mapped_coefficients)
                    if pool_nodes:
                        stored_mapping[POOLED_KEY] = pooled_snapshot
                    conn.execute("INSERT OR IGNORE INTO mon_overhead_node_hourly(panel_id,node_id,ts,name,rx_bytes,tx_bytes,user_used_bytes,mapped_coefficients_json) VALUES(?,?,?,?,?,?,?,?)",
                                 (panel_id, node_id, store.iso(start), row.get("node_name") or name, rx, tx, user_used,
                                  store.dumps(stored_mapping)))
                conn.execute("DELETE FROM mon_overhead_node_hourly WHERE ts < ?", (store.iso(at - timedelta(hours=RETENTION_HOURS)),))
                conn.commit()
            count += 1
        except Exception as exc:
            logger.warning("monitoring overhead: could not read node usage for panel %s: %s", name, exc)
    def check():
        with store.connect() as conn:
            return evaluate_anomalies(conn, servers, at)
    await asyncio.to_thread(check)
    return count
