"""Evidence-backed infrastructure topology discovery and owner overrides.

This module stores only Marzban node metadata and topology records reported by
the monitoring agent from local service/config evidence. It never probes a
remote endpoint and never joins two hosts into a route without direct evidence.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import timedelta

from backend.services.monitoring import store

NODE_STALE_S = 2 * 3600
AGENT_STALE_S = 45 * 60
CHANGE_RETENTION_DAYS = 90
ADDRESS_RE = re.compile(r"^[A-Za-z0-9._:%-]{1,253}$")
PROTOCOL_RE = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")


class TopologyError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _insert_change(conn, source_type: str, entity_key: str, kind: str, old, new, at) -> None:
    conn.execute(
        "INSERT INTO mon_topology_changes(source_type,entity_key,kind,old_json,new_json,detected_at)"
        " VALUES(?,?,?,?,?,?)",
        (source_type, entity_key, kind, _json(old) if old is not None else None,
         _json(new) if new is not None else None, store.iso(at)),
    )


def _prune_changes(conn: sqlite3.Connection, at) -> None:
    conn.execute("DELETE FROM mon_topology_changes WHERE detected_at < ?",
                 (store.iso(at - timedelta(days=CHANGE_RETENTION_DAYS)),))


def _address_key(value: str | None) -> str | None:
    if not value:
        return None
    return value.strip().rstrip(".").lower() or None


def _address_endpoint_key(address: str | None, port: int | None) -> str | None:
    normalized = _address_key(address)
    return f"address:{normalized}:{port}" if normalized and port else (f"address:{normalized}" if normalized else None)


def _is_passive_endpoint(endpoint: dict) -> bool:
    kind = str(endpoint.get("kind") or "").lower()
    evidence = str(endpoint.get("evidence") or "").lower()
    return kind.startswith("passive_") or evidence.startswith("passive_")


def _stable_agent_body(body: dict) -> dict:
    """Exclude volatile passive counters from persisted change history only."""
    stable = dict(body)
    stable["endpoints"] = [endpoint for endpoint in (body.get("endpoints") or [])
                           if not _is_passive_endpoint(endpoint)]
    return stable


def _endpoint_group(endpoint: dict) -> tuple[str, str, str]:
    """Stable per-config group for primary/fallback endpoint alternatives."""
    key = str(endpoint.get("key") or "")
    parts = key.split(":")
    config_hash = parts[2] if len(parts) > 3 and parts[0] == "backpack" else ""
    return str(endpoint.get("source_key") or ""), str(endpoint.get("kind") or ""), config_hash


def _passive_relation(a: dict, b: dict, address_hosts: dict[str, list[int]]) -> str | None:
    if a["server_id"] == b["server_id"]:
        return None
    if a["stale"] or b["stale"]:
        return None
    left, right = a["endpoint"], b["endpoint"]
    left_kind = str(left.get("kind") or "").lower()
    right_kind = str(right.get("kind") or "").lower()
    protocol_matches = str(left.get("protocol") or "").lower() == str(right.get("protocol") or "").lower()
    if not protocol_matches:
        return None
    if left_kind == "passive_socket" and right_kind == "passive_socket":
        a_targets = address_hosts.get(_address_key(left.get("remote_address")), [])
        b_targets = address_hosts.get(_address_key(right.get("remote_address")), [])
        if a_targets != [b["server_id"]] or b_targets != [a["server_id"]]:
            return None
        if left.get("direction") not in {"egress", "ingress"} or right.get("direction") not in {"egress", "ingress"}:
            return None
        if left["direction"] == right["direction"]:
            return None
        if not left.get("local_port") or not left.get("remote_port") or not right.get("local_port") or not right.get("remote_port"):
            return None
        if left["local_port"] == right["remote_port"] and left["remote_port"] == right["local_port"]:
            return "reciprocal_tuple"
        return None
    pairs = ((a, b), (b, a))
    for dial, listener in pairs:
        outgoing, incoming = dial["endpoint"], listener["endpoint"]
        if (str(outgoing.get("kind") or "").lower() == "passive_socket"
                and outgoing.get("direction") == "egress"
                and str(incoming.get("kind") or "").lower() == "passive_listener"
                and incoming.get("direction") == "ingress"
                and address_hosts.get(_address_key(outgoing.get("remote_address")), []) == [listener["server_id"]]
                and outgoing.get("remote_port") is not None
                and outgoing.get("remote_port") == incoming.get("local_port")
                and listener.get("service_active")):
            return "destination_listener"
    return None


def _passive_summary(side: dict) -> dict:
    endpoint = side["endpoint"]
    return {
        "server_id": side["server_id"], "host_key": f"server:{side['server_id']}",
        "endpoint_key": endpoint.get("key"), "source_key": endpoint.get("source_key"),
        "direction": endpoint.get("direction"), "local_port": endpoint.get("local_port"),
        "remote_address": endpoint.get("remote_address"), "remote_port": endpoint.get("remote_port"),
        "protocol": endpoint.get("protocol"), "evidence": endpoint.get("evidence"),
        "observed_at": side["observed_at"], "established_count": endpoint.get("established_count"),
        "conntrack_flows": endpoint.get("conntrack_flows"), "tx_bytes": endpoint.get("tx_bytes"),
        "rx_bytes": endpoint.get("rx_bytes"), "interface_name": endpoint.get("interface_name"),
        "interface_rx_bytes": endpoint.get("interface_rx_bytes"),
        "interface_tx_bytes": endpoint.get("interface_tx_bytes"),
        "interface_counters_scope": "interface_wide",
        "service_active": side.get("service_active", False),
    }


def _node_active(status: str | None) -> bool:
    return (status or "").strip().lower() in {"connected", "online", "active", "healthy", "running", "ok"}


def resolve_node_host(conn: sqlite3.Connection, panel_id: int, node_id: int, at) -> dict:
    """Resolve an active Marzban node to one fresh reporting host by unique IP.

    Marzban's node/API ports are deliberately ignored. A None server_id means
    that evidence is missing or ambiguous; callers must not guess from ports.
    """
    row = conn.execute("SELECT * FROM mon_topology_nodes WHERE panel_id=? AND node_id=?", (panel_id, node_id)).fetchone()
    result = {"server_id": None, "address": None, "status": "unmatched", "reason": "node_not_observed", "candidate_server_ids": []}
    if row is None:
        return result
    address = _address_key(row["address"])
    result["address"] = row["address"]
    node_age = (at - (store.parse_iso(row["last_seen_at"]) or at)).total_seconds()
    if row["removed_at"] is not None or node_age > NODE_STALE_S:
        result.update(status="stale", reason="node_inventory_stale_or_removed")
        return result
    if not _node_active(row["status"]):
        result.update(status="inactive", reason="node_not_active")
        return result
    if not address:
        result.update(reason="node_address_missing")
        return result
    peers = conn.execute("SELECT panel_id,node_id,address,status,last_seen_at,removed_at FROM mon_topology_nodes").fetchall()
    same_nodes = [peer for peer in peers if peer["removed_at"] is None
                  and (at - (store.parse_iso(peer["last_seen_at"]) or at)).total_seconds() <= NODE_STALE_S
                  and _node_active(peer["status"]) and _address_key(peer["address"]) == address]
    if len(same_nodes) != 1:
        result.update(status="ambiguous", reason="multiple_active_nodes_share_address")
        return result
    hosts = []
    for agent in conn.execute("SELECT server_id,topology_json,discovered_at FROM mon_topology_agents"):
        seen = store.parse_iso(agent["discovered_at"])
        if seen is None or (at - seen).total_seconds() > AGENT_STALE_S:
            continue
        payload = store.loads(agent["topology_json"], {}) or {}
        host_addresses = (payload.get("host") or {}).get("addresses", [])
        if any(_address_key(candidate) == address for candidate in host_addresses):
            hosts.append(agent["server_id"])
    if len(hosts) != 1:
        reason = "multiple_fresh_hosts_share_address" if hosts else "no_fresh_host_has_node_address"
        candidates = hosts
        if not hosts:
            for change in conn.execute(
                "SELECT entity_key,old_json,new_json FROM mon_topology_changes "
                "WHERE source_type='agent' AND kind='agent_host_addresses_changed' ORDER BY id DESC LIMIT 200"
            ):
                old_addresses = store.loads(change["old_json"], {}).get("addresses", [])
                new_addresses = store.loads(change["new_json"], {}).get("addresses", [])
                if any(_address_key(candidate) == address for candidate in old_addresses) and not any(
                    _address_key(candidate) == address for candidate in new_addresses
                ):
                    reason = "host_ip_moved"
                    try:
                        candidates = [int(change["entity_key"].split(":", 1)[1])]
                    except (IndexError, ValueError):
                        candidates = []
                    break
        result.update(status="ambiguous" if hosts else "unmatched", reason=reason,
                      candidate_server_ids=candidates)
        return result
    result.update(server_id=hosts[0], status="matched", reason="unique_active_node_ip_matches_fresh_host",
                  candidate_server_ids=hosts)
    return result


def record_marzban_nodes(conn: sqlite3.Connection, panel_id: int, nodes: list[dict], at) -> int:
    """Upsert a successful `/api/nodes` response and record add/change/remove."""
    stamp = store.iso(at)
    seen: set[int] = set()
    recorded = 0
    newly_added: list[tuple[int, dict]] = []
    for raw in nodes:
        try:
            node_id = int(raw.get("id"))
        except (TypeError, ValueError):
            continue
        if node_id <= 0:
            continue
        seen.add(node_id)
        current = {
            "name": str(raw.get("name") or f"node {node_id}")[:128],
            "address": raw.get("address"), "port": raw.get("port"),
            "api_port": raw.get("api_port"), "protocol": raw.get("protocol"),
            "usage_coefficient": raw.get("usage_coefficient"),
            "status": str(raw.get("status") or "unknown")[:64],
            "xray_version": raw.get("xray_version"),
        }
        # Protocol is only stored when the source explicitly supplies it. The
        # current Marzban NodeResponse does not, so it remains null.
        for field in ("address", "xray_version"):
            if current[field] is not None:
                current[field] = str(current[field])[:253]
        for field in ("port", "api_port"):
            try:
                current[field] = int(current[field]) if current[field] is not None else None
            except (TypeError, ValueError):
                current[field] = None
        try:
            current["usage_coefficient"] = float(current["usage_coefficient"])
        except (TypeError, ValueError):
            current["usage_coefficient"] = None
        key = f"panel:{panel_id}:node:{node_id}"
        row = conn.execute(
            "SELECT discovery_json,first_seen_at,removed_at FROM mon_topology_nodes WHERE panel_id=? AND node_id=?",
            (panel_id, node_id),
        ).fetchone()
        encoded = _json(current)
        if row is None:
            newly_added.append((node_id, current))
            conn.execute(
                "INSERT INTO mon_topology_nodes(panel_id,node_id,name,address,port,api_port,protocol,usage_coefficient,status,xray_version,discovery_json,first_seen_at,last_seen_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (panel_id, node_id, current["name"], current["address"], current["port"], current["api_port"],
                 current["protocol"], current["usage_coefficient"], current["status"], current["xray_version"],
                 encoded, stamp, stamp),
            )
            _insert_change(conn, "marzban", key, "node_added", None, current, at)
        else:
            previous = store.loads(row["discovery_json"], {}) or {}
            if previous != current:
                kind = "node_restored" if row["removed_at"] else "node_changed"
                _insert_change(conn, "marzban", key, kind, previous, current, at)
            conn.execute(
                "UPDATE mon_topology_nodes SET name=?,address=?,port=?,api_port=?,protocol=?,usage_coefficient=?,status=?,xray_version=?,"
                " discovery_json=?,last_seen_at=?,removed_at=NULL WHERE panel_id=? AND node_id=?",
                (current["name"], current["address"], current["port"], current["api_port"], current["protocol"],
                 current["usage_coefficient"], current["status"], current["xray_version"], encoded, stamp, panel_id, node_id),
            )
        recorded += 1
    old_rows = conn.execute(
        "SELECT panel_id,node_id,discovery_json,removed_at FROM mon_topology_nodes WHERE panel_id=?",
        (panel_id,),
    ).fetchall()
    newly_removed: list[tuple[int, dict]] = []
    for row in old_rows:
        if row["node_id"] in seen or row["removed_at"] is not None:
            continue
        old = store.loads(row["discovery_json"], {}) or {}
        newly_removed.append((row["node_id"], old))
        conn.execute("UPDATE mon_topology_nodes SET removed_at=? WHERE panel_id=? AND node_id=?",
                     (stamp, panel_id, row["node_id"]))
        _insert_change(conn, "marzban", f"panel:{panel_id}:node:{row['node_id']}", "node_removed", old, None, at)
    for new_id, new_node in newly_added:
        for old_id, old_node in newly_removed:
            if old_id != new_id and new_node.get("address") and new_node.get("address") == old_node.get("address"):
                _insert_change(conn, "marzban", f"panel:{panel_id}:node:{old_id}->{new_id}", "node_replaced",
                               {"node_id": old_id, **old_node}, {"node_id": new_id, **new_node}, at)
    _prune_changes(conn, at)
    conn.commit()
    return recorded


def record_agent_topology(conn: sqlite3.Connection, server_id: int, topology, at) -> None:
    raw = topology.model_dump(mode="json", exclude_none=True) if hasattr(topology, "model_dump") else dict(topology)
    collected = store.parse_iso(raw.get("collected_at")) or at
    body = {k: v for k, v in raw.items() if k != "collected_at"}
    host = body.get("host") or {}
    if "addresses" in host:
        host["addresses"] = sorted(set(host["addresses"]))
    body["services"] = sorted(body.get("services") or [], key=lambda x: x.get("key", ""))
    body["endpoints"] = sorted(body.get("endpoints") or [], key=lambda x: x.get("key", ""))
    encoded = _json(body)
    row = conn.execute("SELECT topology_json,discovered_at FROM mon_topology_agents WHERE server_id=?", (server_id,)).fetchone()
    stable_body = _stable_agent_body(body)
    if row is None:
        conn.execute("INSERT INTO mon_topology_agents(server_id,topology_json,discovered_at,last_seen_at) VALUES(?,?,?,?)",
                     (server_id, encoded, store.iso(collected), store.iso(at)))
        _insert_change(conn, "agent", f"server:{server_id}", "agent_topology_added", None, stable_body, at)
    else:
        previous = store.loads(row["topology_json"], {}) or {}
        previous_collected = store.parse_iso(row["discovered_at"])
        if previous_collected is not None and collected < previous_collected:
            conn.execute("UPDATE mon_topology_agents SET last_seen_at=? WHERE server_id=?", (store.iso(at), server_id))
            return
        changed = previous != body
        stable_changed = _stable_agent_body(previous) != stable_body
        latest_collected = max(collected, previous_collected) if previous_collected else collected
        conn.execute("UPDATE mon_topology_agents SET topology_json=?,discovered_at=?,last_seen_at=? WHERE server_id=?",
                     (encoded if changed else row["topology_json"], store.iso(latest_collected),
                      store.iso(at), server_id))
        if stable_changed:
            _insert_change(conn, "agent", f"server:{server_id}", "agent_topology_changed",
                           _stable_agent_body(previous), stable_body, at)
            old_addresses = {_address_key(x) for x in (previous.get("host") or {}).get("addresses", [])}
            new_addresses = {_address_key(x) for x in (body.get("host") or {}).get("addresses", [])}
            if old_addresses != new_addresses:
                _insert_change(conn, "agent", f"server:{server_id}", "agent_host_addresses_changed",
                               {"addresses": sorted(x for x in old_addresses if x)},
                               {"addresses": sorted(x for x in new_addresses if x)}, at)
    _prune_changes(conn, at)


def set_override(conn: sqlite3.Connection, panel_id: int, node_id: int, patch: dict, reason: str | None, at) -> dict:
    row = conn.execute("SELECT manual_override_json FROM mon_topology_nodes WHERE panel_id=? AND node_id=?",
                       (panel_id, node_id)).fetchone()
    if row is None:
        raise TopologyError(404, "topology node not found")
    previous = store.loads(row["manual_override_json"], {}) or {}
    current = {**previous, **patch}
    stamp = store.iso(at)
    conn.execute("UPDATE mon_topology_nodes SET manual_override_json=?,manual_override_reason=?,manual_override_updated_at=? WHERE panel_id=? AND node_id=?",
                 (_json(current), reason, stamp, panel_id, node_id))
    _insert_change(conn, "manual", f"panel:{panel_id}:node:{node_id}", "manual_override_changed", previous or None, current, at)
    _prune_changes(conn, at)
    conn.commit()
    return {"panel_id": panel_id, "node_id": node_id, "override": current, "reason": reason, "updated_at": stamp}


def clear_override(conn: sqlite3.Connection, panel_id: int, node_id: int, at) -> bool:
    row = conn.execute("SELECT manual_override_json FROM mon_topology_nodes WHERE panel_id=? AND node_id=?",
                       (panel_id, node_id)).fetchone()
    if row is None:
        raise TopologyError(404, "topology node not found")
    previous = store.loads(row["manual_override_json"], {}) or {}
    if not previous:
        return False
    conn.execute("UPDATE mon_topology_nodes SET manual_override_json=NULL,manual_override_reason=NULL,manual_override_updated_at=NULL WHERE panel_id=? AND node_id=?",
                 (panel_id, node_id))
    _insert_change(conn, "manual", f"panel:{panel_id}:node:{node_id}", "manual_override_cleared", previous, None, at)
    _prune_changes(conn, at)
    conn.commit()
    return True


def set_host_override(conn: sqlite3.Connection, server_id: int, patch: dict, reason: str | None, at) -> dict:
    row = conn.execute("SELECT manual_override_json FROM mon_topology_agents WHERE server_id=?", (server_id,)).fetchone()
    if row is None:
        # Permit owner labeling before the first agent heartbeat.
        conn.execute("INSERT INTO mon_topology_agents(server_id,topology_json,discovered_at,last_seen_at) VALUES(?,?,?,?)",
                     (server_id, "{}", store.iso(at), store.iso(at)))
        previous = {}
    else:
        previous = store.loads(row["manual_override_json"], {}) or {}
    current = {**previous, **patch}
    stamp = store.iso(at)
    conn.execute("UPDATE mon_topology_agents SET manual_override_json=?,manual_override_reason=?,manual_override_updated_at=? WHERE server_id=?",
                 (_json(current), reason, stamp, server_id))
    _insert_change(conn, "manual", f"server:{server_id}", "host_override_changed", previous or None, current, at)
    _prune_changes(conn, at)
    conn.commit()
    return {"server_id": server_id, "override": current, "reason": reason, "updated_at": stamp}


def clear_host_override(conn: sqlite3.Connection, server_id: int, at) -> bool:
    row = conn.execute("SELECT manual_override_json FROM mon_topology_agents WHERE server_id=?", (server_id,)).fetchone()
    if row is None:
        return False
    previous = store.loads(row["manual_override_json"], {}) or {}
    if not previous:
        return False
    conn.execute("UPDATE mon_topology_agents SET manual_override_json=NULL,manual_override_reason=NULL,manual_override_updated_at=NULL WHERE server_id=?",
                 (server_id,))
    _insert_change(conn, "manual", f"server:{server_id}", "host_override_cleared", previous, None, at)
    _prune_changes(conn, at)
    conn.commit()
    return True


def add_manual_route(conn: sqlite3.Connection, data: dict, at) -> dict:
    route_id = "manual:" + uuid.uuid4().hex
    stamp = store.iso(at)
    conn.execute("INSERT INTO mon_topology_routes(route_id,source_key,target_key,local_port,remote_address,remote_port,protocol,reason,created_at,updated_at)"
                 " VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (route_id, data["source_key"], data.get("target_key"), data.get("local_port"),
                  data.get("remote_address"), data.get("remote_port"), data.get("protocol"), data.get("reason"), stamp, stamp))
    _insert_change(conn, "manual", route_id, "manual_route_added", None, data, at)
    _prune_changes(conn, at)
    conn.commit()
    return {"id": route_id, "mode": "manual", **data, "first_seen_at": stamp, "last_seen_at": stamp,
            "stale": False, "confidence": "owner-entered", "evidence": "manual_override"}


def delete_manual_route(conn: sqlite3.Connection, route_id: str, at) -> bool:
    row = conn.execute("SELECT * FROM mon_topology_routes WHERE route_id=?", (route_id,)).fetchone()
    if row is None:
        return False
    conn.execute("DELETE FROM mon_topology_routes WHERE route_id=?", (route_id,))
    _insert_change(conn, "manual", route_id, "manual_route_removed", dict(row), None, at)
    _prune_changes(conn, at)
    conn.commit()
    return True


def update_manual_route(conn: sqlite3.Connection, route_id: str, data: dict, at) -> dict:
    row = conn.execute("SELECT * FROM mon_topology_routes WHERE route_id=?", (route_id,)).fetchone()
    if row is None:
        raise TopologyError(404, "manual route not found")
    previous = dict(row)
    stamp = store.iso(at)
    conn.execute("UPDATE mon_topology_routes SET source_key=?,target_key=?,local_port=?,remote_address=?,remote_port=?,protocol=?,reason=?,updated_at=? WHERE route_id=?",
                 (data["source_key"], data.get("target_key"), data.get("local_port"), data.get("remote_address"),
                  data.get("remote_port"), data.get("protocol"), data.get("reason"), stamp, route_id))
    _insert_change(conn, "manual", route_id, "manual_route_changed", previous, data, at)
    _prune_changes(conn, at)
    conn.commit()
    return {"id": route_id, "mode": "manual", **data, "first_seen_at": row["created_at"],
            "last_seen_at": stamp, "stale": False, "confidence": "owner-entered",
            "confidence_note": data.get("reason"), "evidence": "manual_override", "manual_override": True}


def acknowledge_change(conn: sqlite3.Connection, change_id: int, at) -> bool:
    return conn.execute("UPDATE mon_topology_changes SET acknowledged_at=? WHERE id=? AND acknowledged_at IS NULL",
                        (store.iso(at), change_id)).rowcount > 0


def view(conn: sqlite3.Connection, panels: list[dict], servers: list[dict], at) -> dict:
    panel_names = {x["id"]: x["name"] for x in panels}
    server_names = {x["id"]: x["name"] for x in servers}
    from backend.services.monitoring import overhead
    server_config = {x["server_id"]: x for x in overhead.get_config(conn)}
    server_mapping: dict[tuple[int, int], list[int]] = {}
    for row in conn.execute("SELECT server_id,marzban_node_ids_json FROM mon_config"):
        for raw in store.loads(row["marzban_node_ids_json"], []) or []:
            parts = str(raw).split(":")
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                server_mapping.setdefault((int(parts[0]), int(parts[1])), []).append(row["server_id"])

    node_rows = conn.execute("SELECT * FROM mon_topology_nodes ORDER BY panel_id,node_id").fetchall()
    agent_rows = conn.execute("SELECT * FROM mon_topology_agents ORDER BY server_id").fetchall()
    agent_by_server = {r["server_id"]: r for r in agent_rows}
    agents = {r["server_id"]: store.loads(r["topology_json"], {}) or {} for r in agent_rows}
    addresses: dict[str, list[int]] = {}
    for sid, payload in agents.items():
        agent_row = agent_by_server[sid]
        discovered_at = store.parse_iso(agent_row["discovered_at"])
        if discovered_at is None or (at - discovered_at).total_seconds() > AGENT_STALE_S:
            continue
        for address in (payload.get("host") or {}).get("addresses", []):
            normalized = _address_key(address)
            if normalized:
                addresses.setdefault(normalized, []).append(sid)
    node_resolution: dict[tuple[int, int], dict] = {}
    nodes = []
    for row in node_rows:
        discovered = store.loads(row["discovery_json"], {}) or {}
        override = store.loads(row["manual_override_json"], {}) or {}
        effective = {**discovered, **override}
        key = f"panel:{row['panel_id']}:node:{row['node_id']}"
        resolution = resolve_node_host(conn, row["panel_id"], row["node_id"], at)
        node_resolution[(row["panel_id"], row["node_id"])] = resolution
        owners = server_mapping.get((row["panel_id"], row["node_id"]), [])
        owner_id = owners[0] if len(owners) == 1 else None
        fallback = server_config.get(owner_id, {}) if owner_id else {}
        fallback_roles = fallback.get("roles", [])
        fallback_routes = fallback.get("route_ids", [])
        roles = override.get("roles") if "roles" in override else list(dict.fromkeys(["node", *fallback_roles]))
        route_ids = override.get("route_ids") if "route_ids" in override else fallback_routes
        age = (at - (store.parse_iso(row["last_seen_at"]) or at)).total_seconds()
        stale = age > NODE_STALE_S or row["removed_at"] is not None
        override_stale = any(field not in discovered or discovered.get(field) != value
                             for field, value in override.items() if field in ("address", "port", "api_port", "protocol"))
        manual_conflicts = []
        if "address" in override and _address_key(override.get("address")) != _address_key(discovered.get("address")):
            manual_conflicts.append("address_override_differs_from_discovery")
        if "roles" in override and set(override["roles"]) != {"node", *fallback_roles}:
            manual_conflicts.append("role_override_differs_from_observed_or_owner_roles")
        nodes.append({"key": key, "panel_id": row["panel_id"], "panel_name": panel_names.get(row["panel_id"]),
                      "node_id": row["node_id"], "discovered": discovered, "manual_override": override or None,
                      "effective": effective, "roles_discovered": ["node"], "roles_fallback": fallback_roles,
                      "roles": roles, "route_ids": route_ids,
                      "matched_server_id": resolution["server_id"], "match_status": resolution["status"],
                      "match_reason": resolution["reason"], "match_candidates": resolution["candidate_server_ids"],
                      "manual_conflicts": manual_conflicts,
                      "fallback_server_id": owner_id, "fallback_server_name": server_names.get(owner_id),
                      "fallback_confidence": "low" if owner_id else None,
                      "first_seen_at": row["first_seen_at"], "last_seen_at": row["last_seen_at"],
                      "removed_at": row["removed_at"], "stale": stale,
                      "confidence": "high" if not stale else "low", "confidence_note": "Observed from Marzban NodeResponse; protocol is not exposed.",
                      "evidence": "marzban_api", "override_reason": row["manual_override_reason"],
                      "override_updated_at": row["manual_override_updated_at"], "override_stale": bool(override_stale)})

    sources = []
    for panel in panels:
        rows = [r for r in node_rows if r["panel_id"] == panel["id"]]
        last = max((r["last_seen_at"] for r in rows), default=None)
        age = (at - (store.parse_iso(last) or at)).total_seconds() if last else None
        sources.append({"type": "marzban", "panel_id": panel["id"], "name": panel["name"],
                        "last_seen_at": last, "stale": age is None or age > NODE_STALE_S,
                        "stale_after_hours": NODE_STALE_S // 3600})

    routes = []
    services = []
    inferred_roles: dict[int, dict[str, list[dict]]] = {sid: {} for sid in server_names}
    failover_groups_by_server: dict[int, set[tuple[str, str, str]]] = {}
    for sid, payload in agents.items():
        failover_groups_by_server[sid] = {
            _endpoint_group(endpoint) for endpoint in payload.get("endpoints", [])
            if "failover" in str(endpoint.get("evidence") or "").lower()
        }
    actual_passive_dials: dict[int, set[tuple[str, str, int, str]]] = {}
    for sid, payload in agents.items():
        actual_passive_dials[sid] = {
            (str(endpoint.get("source_key") or ""), _address_key(endpoint.get("remote_address")) or "",
             endpoint.get("remote_port"), str(endpoint.get("protocol") or "").lower())
            for endpoint in payload.get("endpoints", [])
            if (str(endpoint.get("kind") or "").lower() == "passive_socket"
                and endpoint.get("direction") == "egress"
                and str(endpoint.get("evidence") or "").lower() == "passive_proc_tcp"
                and (endpoint.get("established_count") or 0) > 0
                and endpoint.get("remote_port") is not None)
        }
    for row in agent_rows:
        sid = row["server_id"]
        payload = agents[sid]
        host_override = store.loads(row["manual_override_json"], {}) or {}
        collected = store.parse_iso(row["discovered_at"])
        stale = collected is None or (at - collected).total_seconds() > AGENT_STALE_S
        host = payload.get("host") or {}
        sources.append({"type": "agent", "server_id": sid, "name": server_names.get(sid),
                        "hostname": host.get("hostname"), "addresses": host.get("addresses", []),
                        "discovered_at": row["discovered_at"], "last_seen_at": row["last_seen_at"],
                        "stale": stale, "stale_after_hours": AGENT_STALE_S / 3600,
                        "confidence": "high" if not stale else "low",
                        "diagnostics": payload.get("diagnostics"),
                        "missing_evidence": (payload.get("diagnostics") or {}).get("reasons", [])})
        for service in payload.get("services", []):
            services.append({**service, "server_id": sid, "server_name": server_names.get(sid),
                             "source": "agent", "discovered_at": row["discovered_at"],
                             "last_seen_at": row["last_seen_at"], "stale": stale,
                             "evidence_state": "active" if str(service.get("status") or "").lower() in {"active", "running", "started"}
                             else ("configured" if str(service.get("status") or "").lower() == "configured" else
                                   ("inactive" if str(service.get("status") or "").lower() in {"inactive", "stopped", "dead", "failed", "exited"} else "unknown")),
                             "confidence": "high" if not stale and str(service.get("status") or "").lower() in {"active", "running", "started"}
                             else ("medium" if not stale and str(service.get("status") or "").lower() == "configured" else "low")})
            kind = str(service.get("kind") or "").lower().replace("-", "_")
            role = {"marzban": "master", "marzban_node": "node", "mit_panel": "mit"}.get(kind)
            state = str(service.get("status") or "").lower()
            active = state in {"running", "active", "configured", "started"}
            if not active:
                continue
            role_confidence = "low" if stale else ("high" if state in {"running", "active", "started"} else "medium")
            if role:
                inferred_roles.setdefault(sid, {}).setdefault(role, []).append({
                    "evidence": service.get("evidence"), "service_key": service.get("key"),
                    "confidence": role_confidence,
                })
            elif kind == "xray":
                matching_nodes = [n for n in nodes if n["discovered"].get("address")
                                  and str(n["discovered"].get("address")).lower() in
                                  {str(a).lower() for a in host.get("addresses", [])}]
                if matching_nodes:
                    inferred_roles.setdefault(sid, {}).setdefault("node", []).append({
                        "evidence": service.get("evidence"), "service_key": service.get("key"),
                        "confidence": role_confidence,
                        "marzban_node_keys": [n["key"] for n in matching_nodes],
                    })
        for endpoint in payload.get("endpoints", []):
            if _is_passive_endpoint(endpoint):
                continue
            address = _address_key(endpoint.get("remote_address"))
            hosts = addresses.get(address, []) if address else []
            target_server = hosts[0] if len(hosts) == 1 else None
            matching_nodes = [node for node in nodes if node["match_status"] != "stale"
                              and _node_active(node["discovered"].get("status"))
                              and _address_key(node["discovered"].get("address")) == address] if address else []
            target_node = matching_nodes[0] if len(matching_nodes) == 1 else None
            kind = str(endpoint.get("kind") or "").lower()
            evidence = str(endpoint.get("evidence") or "")
            is_backpack = kind == "backpack_client" or "backpack_client" in evidence.lower()
            is_backpack_l3_dial = kind == "backpack_l3_dial"
            is_dokodemo = "dokodemo" in kind or "dokodemo" in evidence.lower() or kind == "xray_tunnel"
            is_kernel_peer = kind == "backpack_kernel_peer"
            failover_candidate = ("failover" in evidence.lower()
                                  or _endpoint_group(endpoint) in failover_groups_by_server.get(sid, set()))
            protocol = str(endpoint.get("protocol") or "").lower()
            endpoint_direction = str(endpoint.get("direction") or "").lower()
            service = next((s for s in payload.get("services", []) if s.get("key") == endpoint.get("source_key")), None)
            service_state = str((service or {}).get("status") or "").lower()
            service_active = service_state in {"running", "active", "configured", "started"}
            service_confidence = "high" if service_state in {"running", "active", "started"} else "medium"
            if is_backpack and service_active and endpoint_direction in {"", "dial"} and not failover_candidate:
                inferred_roles.setdefault(sid, {}).setdefault("gateway", []).append({"evidence": evidence, "endpoint_key": endpoint.get("key"), "confidence": "low" if stale else service_confidence})
                if target_server is not None:
                    inferred_roles.setdefault(target_server, {}).setdefault("iran_ingress", []).append({"evidence": evidence, "endpoint_key": endpoint.get("key"), "confidence": "low" if stale else service_confidence})
            is_gre_dial = is_backpack_l3_dial and endpoint_direction in {"", "dial"} and (protocol == "gre" or protocol.startswith("gre/"))
            is_masque_dial = is_backpack_l3_dial and endpoint_direction == "dial" and protocol.startswith("masque")
            is_direct_l3_dial = is_backpack_l3_dial and endpoint_direction in {"", "dial"} and not is_masque_dial
            passive_dial_key = (str(endpoint.get("source_key") or ""), _address_key(endpoint.get("remote_address")) or "",
                                endpoint.get("remote_port"), protocol)
            actual_direct_dial = (is_direct_l3_dial and not is_gre_dial
                                  and passive_dial_key in actual_passive_dials.get(sid, set()))
            if is_gre_dial and service_active and not failover_candidate:
                inferred_roles.setdefault(sid, {}).setdefault("iran_ingress", []).append({
                    "evidence": evidence, "endpoint_key": endpoint.get("key"),
                    "confidence": "low" if stale else service_confidence,
                })
                if target_server is not None:
                    inferred_roles.setdefault(target_server, {}).setdefault("gateway", []).append({
                        "evidence": evidence, "endpoint_key": endpoint.get("key"),
                        "confidence": "low" if stale else service_confidence,
                    })
            if actual_direct_dial and service_active and not failover_candidate:
                inferred_roles.setdefault(sid, {}).setdefault("iran_ingress", []).append({
                    "evidence": evidence, "endpoint_key": endpoint.get("key"),
                    "confidence": "low" if stale else service_confidence,
                })
                if target_server is not None:
                    inferred_roles.setdefault(target_server, {}).setdefault("gateway", []).append({
                        "evidence": evidence, "endpoint_key": endpoint.get("key"),
                        "confidence": "low" if stale else service_confidence,
                    })
            if is_masque_dial and service_active and not failover_candidate:
                # MASQUE dial is user-flow reversed from the transport dial:
                # the remote ingress feeds the local gateway.
                inferred_roles.setdefault(sid, {}).setdefault("gateway", []).append({
                    "evidence": evidence, "endpoint_key": endpoint.get("key"),
                    "confidence": "low" if stale else service_confidence,
                })
                if target_server is not None:
                    inferred_roles.setdefault(target_server, {}).setdefault("iran_ingress", []).append({
                        "evidence": evidence, "endpoint_key": endpoint.get("key"),
                        "confidence": "low" if stale else service_confidence,
                    })
            kernel_role = endpoint.get("role")
            if is_kernel_peer and kernel_role is None:
                if evidence.endswith(":role_iran"):
                    kernel_role = "iran"
                elif evidence.endswith(":role_kharej"):
                    kernel_role = "kharej"
            if is_kernel_peer and service_active and kernel_role in {"iran", "kharej"} and not failover_candidate:
                local_role, remote_role = (("iran_ingress", "gateway") if kernel_role == "iran"
                                           else ("gateway", "iran_ingress"))
                inferred_roles.setdefault(sid, {}).setdefault(local_role, []).append({
                    "evidence": evidence, "endpoint_key": endpoint.get("key"),
                    "confidence": "low" if stale else service_confidence,
                })
                if target_server is not None:
                    inferred_roles.setdefault(target_server, {}).setdefault(remote_role, []).append({
                        "evidence": evidence, "endpoint_key": endpoint.get("key"),
                        "confidence": "low" if stale else service_confidence,
                    })
            if is_dokodemo and service_active:
                inferred_roles.setdefault(sid, {}).setdefault("gateway", []).append({"evidence": evidence, "endpoint_key": endpoint.get("key"), "confidence": "low" if stale else service_confidence})
                if target_node is not None and target_node.get("matched_server_id") is not None:
                    inferred_roles.setdefault(target_node["matched_server_id"], {}).setdefault("node", []).append({
                        "evidence": evidence, "endpoint_key": endpoint.get("key"), "confidence": "low" if stale else service_confidence,
                        "marzban_node_key": target_node["key"],
                    })
            service_key = endpoint.get("source_key")
            if failover_candidate:
                # Configured fallback choices are candidates; this beat does
                # not establish which address/transport is currently active.
                source_key = f"passive-observation:{sid}:{endpoint.get('key')}"
                target_key = None
            elif is_backpack:
                # The reporting host is the gateway; remote_addr identifies
                # the Iran-side ingress. Draw the user traffic direction.
                source_key = (f"server:{target_server}" if target_server is not None else
                              _address_endpoint_key(endpoint.get("remote_address"), endpoint.get("remote_port")))
                target_key = f"service:{sid}:{service_key}" if service_key else f"server:{sid}"
            elif is_gre_dial:
                # L3 dial runs on Iran ingress; its configured gateway address
                # is the user-traffic destination. Preserve one edge per port.
                source_key = f"service:{sid}:{service_key}" if service_key else f"server:{sid}"
                target_key = (f"server:{target_server}" if target_server is not None else
                              _address_endpoint_key(endpoint.get("remote_address"), endpoint.get("remote_port")))
            elif is_masque_dial:
                # MASQUE's configured user flow is opposite its dial transport.
                source_key = (f"server:{target_server}" if target_server is not None else
                              _address_endpoint_key(endpoint.get("remote_address"), endpoint.get("remote_port")))
                target_key = f"service:{sid}:{service_key}" if service_key else f"server:{sid}"
            elif actual_direct_dial:
                source_key = f"service:{sid}:{service_key}" if service_key else f"server:{sid}"
                target_key = (f"server:{target_server}" if target_server is not None else
                              _address_endpoint_key(endpoint.get("remote_address"), endpoint.get("remote_port")))
            elif is_kernel_peer and kernel_role in {"iran", "kharej"}:
                local_key = f"service:{sid}:{service_key}" if service_key else f"server:{sid}"
                remote_key = (f"server:{target_server}" if target_server is not None else
                              _address_endpoint_key(endpoint.get("remote_address"), endpoint.get("remote_port")))
                source_key, target_key = ((local_key, remote_key) if kernel_role == "iran" else (remote_key, local_key))
            elif is_kernel_peer or endpoint_direction == "peer" or kind in {
                "backpack_server", "backpack_l3_listen", "backpack_awg_dial", "backpack_awg_listen",
                "backpack_naive_dial", "backpack_naive_listen", "backpack_xray_dial", "backpack_xray_listen",
                "backpack_chameleon_cover",
            }:
                source_key = f"passive-observation:{sid}:{endpoint.get('key')}"
                target_key = None
            else:
                source_key = f"service:{sid}:{service_key}" if service_key else f"server:{sid}"
                target_key = target_node["key"] if target_node else (f"server:{target_server}" if target_server is not None else
                             _address_endpoint_key(endpoint.get("remote_address"), endpoint.get("remote_port")))
            if failover_candidate:
                resolution_status, resolution_reason = "failover_candidate", "configured_fallback_not_proven_active"
            elif source_key.startswith("passive-observation:"):
                resolution_status, resolution_reason = "direction_unknown", "peer_or_listener_has_no_geographic_direction"
            elif target_node is not None:
                resolution_status, resolution_reason = "matched_node", "unique_active_node_ip"
            elif len(matching_nodes) > 1:
                resolution_status, resolution_reason = "ambiguous_node", "multiple_active_nodes_share_destination_ip"
            elif len(hosts) > 1:
                resolution_status, resolution_reason = "ambiguous_host", "multiple_fresh_hosts_share_destination_ip"
            elif target_server is not None:
                resolution_status, resolution_reason = "matched_host", "unique_fresh_host_ip"
            elif not address:
                resolution_status, resolution_reason = "missing_destination", "remote_address_missing"
            elif not endpoint.get("remote_port"):
                resolution_status, resolution_reason = "incomplete_destination", "remote_port_missing"
            else:
                resolution_status, resolution_reason = "unresolved_destination", "no_unique_active_node_or_fresh_host_ip"
            route_kind = kind or "unknown"
            service_state_out = ("active" if service_state in {"running", "active", "started"} else
                                 ("configured" if service_state == "configured" else
                                  ("inactive" if service_state in {"inactive", "stopped", "dead", "failed", "exited"} else "unknown")))
            direction_candidate = source_key.startswith("passive-observation:") and not failover_candidate
            route_mode = "candidate" if (failover_candidate or direction_candidate
                                           or (is_direct_l3_dial and not is_gre_dial and not is_masque_dial and not actual_direct_dial)) else "observed"
            target_candidate_key = (f"server:{target_server}" if target_server is not None else
                                    _address_endpoint_key(endpoint.get("remote_address"), endpoint.get("remote_port")))
            group = _endpoint_group(endpoint)
            routes.append({"id": f"agent:{sid}:{endpoint.get('key')}", "mode": route_mode, "kind": route_kind,
                           "source_key": source_key, "target_key": target_key,
                           "observed_host_key": f"server:{sid}",
                           "candidate_keys": [target_candidate_key] if target_candidate_key else [],
                           "config_group": "|".join(group),
                           "direction_status": ("failover_unresolved" if failover_candidate else
                                                ("direction_unknown" if source_key.startswith("passive-observation:") else "configured_direction")),
                           "local_port": endpoint.get("local_port"),
                           "remote_address": endpoint.get("remote_address"), "remote_port": endpoint.get("remote_port"),
                           "protocol": endpoint.get("protocol"), "evidence": evidence,
                           "service_state": service_state_out,
                           "confidence": ("low" if stale or not service_active else
                                         ("high" if service_state in {"running", "active", "started"} and target_key and resolution_status.startswith("matched")
                                          else "medium")),
                           "resolution_status": resolution_status, "resolution_reason": resolution_reason,
                           "confidence_note": "Configured endpoint evidence; connectivity was not probed.",
                           "first_seen_at": row["discovered_at"], "last_seen_at": row["last_seen_at"],
                           "stale": stale, "manual_override": False})

    hosts = []
    for server in servers:
        sid = server["id"]
        row = agent_by_server.get(sid)
        payload = agents.get(sid, {})
        host = payload.get("host") or {}
        discovered_roles = sorted(inferred_roles.get(sid, {}))
        role_evidence = [{"role": role, "items": items} for role, items in inferred_roles.get(sid, {}).items()]
        cfg = server_config.get(sid, {})
        fallback_roles = cfg.get("roles", [])
        stale = True
        if row:
            collected = store.parse_iso(row["discovered_at"])
            stale = collected is None or (at - collected).total_seconds() > AGENT_STALE_S
        manual_override = store.loads(row["manual_override_json"], {}) or {} if row else {}
        effective_roles = manual_override.get("roles") if "roles" in manual_override else list(dict.fromkeys([*discovered_roles, *fallback_roles]))
        effective_name = manual_override.get("name", host.get("hostname") or server["name"])
        effective_addresses = manual_override.get("addresses", host.get("addresses", []))
        override_stale = "addresses" in manual_override and bool(host.get("addresses")) and set(manual_override["addresses"]) != set(host.get("addresses", []))
        manual_conflicts = []
        if override_stale:
            manual_conflicts.append("address_override_differs_from_discovery")
        if "roles" in manual_override and set(manual_override["roles"]) != set(discovered_roles or fallback_roles):
            manual_conflicts.append("role_override_differs_from_observed_or_owner_roles")
        endpoints = payload.get("endpoints", [])
        actual_ports = {p for e in endpoints for p in (e.get("local_port"), e.get("remote_port")) if p}
        route_label_checks = []
        for label in manual_override.get("route_ids", cfg.get("route_ids", [])):
            found = re.search(r":(\d{1,5})(?:\b|$)", label)
            port = int(found.group(1)) if found else None
            state = "matched" if port is not None and port in actual_ports else ("stale" if port is not None and endpoints else "unverifiable")
            route_label_checks.append({"label": label, "status": state, "port": port})
        role_evidence = [{"role": role, "source": "agent_config",
                          "confidence": "high" if any(item.get("confidence") == "high" for item in items) else
                          ("medium" if any(item.get("confidence") == "medium" for item in items) else "low"),
                          "details": items}
                         for role, items in inferred_roles.get(sid, {}).items()]
        role_evidence.extend({"role": role, "source": "owner_config_fallback", "confidence": "low"}
                             for role in fallback_roles if role not in discovered_roles)
        hosts.append({"key": f"server:{sid}", "server_id": sid, "name": effective_name,
                      "hostname": host.get("hostname"), "addresses": effective_addresses,
                      "discovered": {"name": host.get("hostname"), "addresses": host.get("addresses", [])},
                      "manual_override": manual_override or None,
                      "effective": {"name": effective_name, "addresses": effective_addresses, "roles": effective_roles,
                                    "route_ids": manual_override.get("route_ids", cfg.get("route_ids", []))},
                      "override_reason": row["manual_override_reason"] if row else None,
                      "override_updated_at": row["manual_override_updated_at"] if row else None,
                      "override_stale": bool(override_stale),
                      "manual_conflicts": manual_conflicts,
                      "route_label_checks": route_label_checks,
                      "roles_discovered": discovered_roles, "roles_fallback": fallback_roles,
                      "roles": effective_roles, "role_evidence": role_evidence,
                      "route_ids": manual_override.get("route_ids", cfg.get("route_ids", [])),
                      "confidence": ("high" if discovered_roles and not stale and any(e["confidence"] == "high" for e in role_evidence)
                                     else ("medium" if discovered_roles and not stale else ("low" if fallback_roles or row else "unknown"))),
                      "confidence_note": "Roles use active service and configured endpoint evidence; endpoint reachability is not probed." if discovered_roles else "No active service role evidence yet; configured roles are owner-entered fallback.",
                      "agent_present": row is not None, "discovered_at": row["discovered_at"] if row else None,
                      "last_seen_at": row["last_seen_at"] if row else None, "stale": stale,
                      "diagnostics": payload.get("diagnostics"),
                      "missing_evidence": (payload.get("diagnostics") or {}).get("reasons", []) if row else ["topology_not_received"],
                      "stale_after_hours": AGENT_STALE_S / 3600 if row else None})

    # Passive sockets are transient corroboration. Keep only the latest bounded
    # rows already present in each agent snapshot; do not infer roles or add
    # their counters to overhead ownership.
    passive_sides = []
    for row in agent_rows:
        sid = row["server_id"]
        payload = agents[sid]
        for endpoint in payload.get("endpoints", []):
            if not _is_passive_endpoint(endpoint):
                continue
            observed_at = store.parse_iso(endpoint.get("observed_at")) or store.parse_iso(row["discovered_at"])
            side_stale = observed_at is None or (at - observed_at).total_seconds() > AGENT_STALE_S
            service = next((s for s in payload.get("services", []) if s.get("key") == endpoint.get("source_key")), None)
            state = str((service or {}).get("status") or "").lower()
            passive_sides.append({"server_id": sid, "endpoint": endpoint,
                                  "observed_at": store.iso(observed_at) if observed_at else None,
                                  "stale": side_stale,
                                  "service_active": state in {"active", "running", "started"}})

    passive_matches: dict[int, list[tuple[int, str]]] = {i: [] for i in range(len(passive_sides))}
    passive_index: dict[tuple, list[int]] = {}
    host_addresses_by_server = {}
    for sid, payload in agents.items():
        agent_row = agent_by_server[sid]
        discovered_at = store.parse_iso(agent_row["discovered_at"])
        if discovered_at is None or (at - discovered_at).total_seconds() > AGENT_STALE_S:
            continue
        host_addresses_by_server[sid] = [_address_key(x) for x in (payload.get("host") or {}).get("addresses", [])]
    for i, side in enumerate(passive_sides):
        endpoint = side["endpoint"]
        key = (side["server_id"], str(endpoint.get("kind") or "").lower(),
               str(endpoint.get("direction") or "").lower(), str(endpoint.get("protocol") or "").lower(),
               endpoint.get("local_port"), endpoint.get("remote_port"), _address_key(endpoint.get("remote_address")))
        passive_index.setdefault(key, []).append(i)
    for i, outgoing in enumerate(passive_sides):
        endpoint = outgoing["endpoint"]
        if (outgoing["stale"] or str(endpoint.get("kind") or "").lower() != "passive_socket"
                or endpoint.get("direction") != "egress" or not endpoint.get("remote_port")):
            continue
        candidates = addresses.get(_address_key(endpoint.get("remote_address")), [])
        if len(candidates) != 1:
            continue
        target_server = candidates[0]
        expected = []
        # A true reciprocal socket row must reverse both tuple ports and point
        # back at this host; incoming listener rows only attest local service.
        if endpoint.get("local_port"):
            for local_address in host_addresses_by_server.get(outgoing["server_id"], []):
                expected.append((target_server, "passive_socket", "ingress", str(endpoint.get("protocol") or "").lower(),
                                 endpoint.get("remote_port"), endpoint.get("local_port"), local_address))
        expected.append((target_server, "passive_listener", "ingress", str(endpoint.get("protocol") or "").lower(),
                         endpoint.get("remote_port"), None, None))
        possible = {j for key in expected for j in passive_index.get(key, [])}
        for j in possible:
            relation = _passive_relation(outgoing, passive_sides[j], addresses)
            if relation:
                passive_matches[i].append((j, relation))
                passive_matches[j].append((i, relation))

    host_by_id = {h["server_id"]: h for h in hosts}

    def supported_roles(server_id: int) -> tuple[set[str], str | None]:
        host = host_by_id.get(server_id, {})
        manual = host.get("manual_override") or {}
        if "roles" in manual:
            return set(manual.get("roles") or []), "manual_override"
        return set(host.get("roles_discovered") or []), "discovered_role_evidence"

    def user_direction(left_id: int, right_id: int) -> tuple[int | None, int | None, str]:
        left_roles, left_source = supported_roles(left_id)
        right_roles, right_source = supported_roles(right_id)
        if left_roles == {"iran_ingress"} and right_roles == {"gateway"}:
            return left_id, right_id, left_source or right_source or "role_evidence"
        if right_roles == {"iran_ingress"} and left_roles == {"gateway"}:
            return right_id, left_id, right_source or left_source or "role_evidence"
        if left_roles == {"gateway"} and right_roles == {"node"}:
            return left_id, right_id, left_source or right_source or "role_evidence"
        if right_roles == {"gateway"} and left_roles == {"node"}:
            return right_id, left_id, right_source or left_source or "role_evidence"
        if not left_roles or not right_roles:
            return None, None, "roles_missing"
        return None, None, "roles_ambiguous_or_incompatible"

    independently_oriented_kinds = {
        "backpack_awg_dial", "backpack_naive_dial", "backpack_xray_dial", "backpack_chameleon_cover",
        "backpack_kernel_peer",
    }
    for route in routes:
        if route.get("passive") or route.get("kind") not in independently_oriented_kinds:
            continue
        if not str(route.get("source_key") or "").startswith("passive-observation:"):
            continue
        observed_host = route.get("observed_host_key") or ""
        left_parts = observed_host.split(":")
        if len(left_parts) != 2 or not left_parts[1].isdigit():
            continue
        candidate_ids = []
        for key in route.get("candidate_keys", []):
            parts = str(key).split(":")
            if len(parts) == 2 and parts[0] == "server" and parts[1].isdigit():
                candidate_ids.append(int(parts[1]))
        if len(candidate_ids) != 1:
            route["direction_status"] = "target_unresolved" if not candidate_ids else "target_ambiguous"
            route["resolution_status"] = "direction_unknown"
            continue
        reporter_id, remote_id = int(left_parts[1]), candidate_ids[0]
        source_id, target_id, role_source = user_direction(reporter_id, remote_id)
        if source_id is None:
            route["direction_status"] = role_source
            route["resolution_status"] = "direction_unknown"
            continue
        route["source_key"] = f"server:{source_id}"
        route["target_key"] = f"server:{target_id}"
        route["mode"] = "observed"
        route["direction_status"] = "role_supported_independent"
        route["direction_evidence"] = role_source
        route["resolution_status"] = "matched_role_path"
        route["resolution_reason"] = "unique_fresh_host_and_independent_roles"
        route["confidence"] = "low" if role_source == "manual_override" or route.get("stale") else "medium"

    emitted_passive: set[int] = set()
    for i, side in enumerate(passive_sides):
        if i in emitted_passive:
            continue
        endpoint = side["endpoint"]
        remote = _address_key(endpoint.get("remote_address"))
        candidates = addresses.get(remote, []) if remote else []
        mates = passive_matches[i]
        pair = None
        relation_kind = None
        if len(mates) == 1:
            mate_index, candidate_relation = mates[0]
            reverse = [r for index, r in passive_matches[mate_index] if index == i]
            if len(reverse) == 1 and reverse[0] == candidate_relation:
                pair, relation_kind = mate_index, candidate_relation
        if pair is not None:
            emitted_passive.update((i, pair))
            other = passive_sides[pair]
            ordered = sorted((side, other), key=lambda x: (x["server_id"], str(x["endpoint"].get("key", ""))))
            left, right = ordered
            source_id, target_id, direction_evidence = user_direction(left["server_id"], right["server_id"])
            direction_status = "role_supported" if source_id is not None else direction_evidence
            confidence = ("low" if relation_kind == "destination_listener" or side["stale"] or other["stale"]
                          or direction_evidence == "manual_override" else "medium")
            endpoint_keys = sorted(f"{x['server_id']}:{x['endpoint'].get('key')}" for x in ordered)
            passive_pair_id = "passive:" + "|".join(endpoint_keys)
            routes.append({"id": "passive:" + "|".join(endpoint_keys), "mode": "observed",
                           "kind": "passive_correlated", "passive": True,
                           "source_key": f"server:{source_id}" if source_id is not None else "passive-observation:" + passive_pair_id,
                           "target_key": f"server:{target_id}" if target_id is not None else None,
                           "observed_host_keys": [f"server:{left['server_id']}", f"server:{right['server_id']}"],
                           "candidate_keys": [f"server:{left['server_id']}", f"server:{right['server_id']}"],
                           "correlation_state": "correlated", "evidence_strength": relation_kind,
                           "direction_status": direction_status,
                           "direction_evidence": direction_evidence,
                           "resolution_status": ("passive_" + relation_kind if source_id is not None else "passive_direction_unknown"),
                           "resolution_reason": relation_kind if source_id is not None else direction_evidence,
                           "protocol": endpoint.get("protocol"), "remote_address": endpoint.get("remote_address"),
                           "local_port": left["endpoint"].get("local_port"),
                           "remote_port": left["endpoint"].get("remote_port"),
                           "service_state": "unknown", "evidence": "passive_two_sided",
                           "observation_sides": [_passive_summary(left), _passive_summary(right)],
                           "observed_at": max(x["observed_at"] for x in ordered if x["observed_at"]),
                           "confidence": confidence, "confidence_note": "Reciprocal passive socket evidence only; not used for overhead attribution.",
                           "stale": False, "manual_override": False})
            continue

        if side["stale"]:
            correlation_state, resolution_reason = "stale", "passive_observation_stale"
        elif len(candidates) > 1:
            correlation_state, resolution_reason = "ambiguous", "multiple_fresh_hosts_share_remote_address"
        elif not candidates:
            correlation_state, resolution_reason = "unresolved", "remote_address_has_no_unique_fresh_host"
        elif len(mates) > 1:
            correlation_state, resolution_reason = "ambiguous", "multiple_reciprocal_observations"
        elif mates:
            correlation_state, resolution_reason = "ambiguous", "reciprocal_side_has_multiple_candidates"
        elif str(endpoint.get("kind") or "").lower() == "passive_listener":
            correlation_state, resolution_reason = "listener_only", "no_matching_outbound_observation"
        else:
            correlation_state, resolution_reason = "unpaired", "no_reciprocal_observation"
        emitted_passive.add(i)
        route_candidates = [f"server:{candidate}" for candidate in candidates]
        routes.append({"id": f"passive:obs:{side['server_id']}:{endpoint.get('key')}", "mode": "observed",
                       "kind": "passive_socket", "passive": True,
                       "source_key": f"passive-observation:{side['server_id']}:{endpoint.get('key')}", "target_key": None,
                       "observed_host_key": f"server:{side['server_id']}", "candidate_keys": route_candidates,
                       "correlation_state": correlation_state, "direction_status": "unknown",
                       "evidence_strength": "single_side",
                       "resolution_status": "passive_" + correlation_state,
                       "resolution_reason": resolution_reason,
                       "protocol": endpoint.get("protocol"), "remote_address": endpoint.get("remote_address"),
                       "local_port": endpoint.get("local_port"), "remote_port": endpoint.get("remote_port"),
                       "service_state": "unknown", "evidence": endpoint.get("evidence"),
                       "observation_sides": [_passive_summary(side)], "observed_at": side["observed_at"],
                       "confidence": "low", "confidence_note": "One-sided or ambiguous passive evidence; no direction inferred.",
                       "stale": bool(side["stale"]), "manual_override": False})

    for row in conn.execute("SELECT * FROM mon_topology_routes ORDER BY created_at"):
        routes.append({**dict(row), "id": row["route_id"], "mode": "manual", "first_seen_at": row["created_at"],
                       "last_seen_at": row["updated_at"], "stale": False, "confidence": "owner-entered",
                       "confidence_note": row["reason"], "evidence": "manual_override", "manual_override": True})
    changes = []
    for row in conn.execute("SELECT * FROM mon_topology_changes ORDER BY id DESC LIMIT 200"):
        item = dict(row)
        item["old_value"] = store.loads(item.pop("old_json"), None)
        item["new_value"] = store.loads(item.pop("new_json"), None)
        changes.append(item)
    return {"generated_at": store.iso(at), "stale_after_hours": {"marzban": NODE_STALE_S // 3600,
            "agent": AGENT_STALE_S / 3600}, "sources": sources, "hosts": hosts, "nodes": nodes,
            "services": services, "routes": routes, "changes": changes}
