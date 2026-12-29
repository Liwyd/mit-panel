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
    if row is None:
        conn.execute("INSERT INTO mon_topology_agents(server_id,topology_json,discovered_at,last_seen_at) VALUES(?,?,?,?)",
                     (server_id, encoded, store.iso(collected), store.iso(at)))
        _insert_change(conn, "agent", f"server:{server_id}", "agent_topology_added", None, body, at)
    else:
        previous = store.loads(row["topology_json"], {}) or {}
        previous_collected = store.parse_iso(row["discovered_at"])
        if previous_collected is not None and collected < previous_collected:
            conn.execute("UPDATE mon_topology_agents SET last_seen_at=? WHERE server_id=?", (store.iso(at), server_id))
            return
        changed = previous != body
        latest_collected = max(collected, previous_collected) if previous_collected else collected
        conn.execute("UPDATE mon_topology_agents SET topology_json=?,discovered_at=?,last_seen_at=? WHERE server_id=?",
                     (encoded if changed else row["topology_json"], store.iso(latest_collected),
                      store.iso(at), server_id))
        if changed:
            _insert_change(conn, "agent", f"server:{server_id}", "agent_topology_changed", previous, body, at)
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
        for address in (payload.get("host") or {}).get("addresses", []):
            addresses.setdefault(str(address).lower(), []).append(sid)
    nodes = []
    for row in node_rows:
        discovered = store.loads(row["discovery_json"], {}) or {}
        override = store.loads(row["manual_override_json"], {}) or {}
        effective = {**discovered, **override}
        key = f"panel:{row['panel_id']}:node:{row['node_id']}"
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
        nodes.append({"key": key, "panel_id": row["panel_id"], "panel_name": panel_names.get(row["panel_id"]),
                      "node_id": row["node_id"], "discovered": discovered, "manual_override": override or None,
                      "effective": effective, "roles_discovered": ["node"], "roles_fallback": fallback_roles,
                      "roles": roles, "route_ids": route_ids,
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
                        "confidence": "high" if not stale else "low"})
        for service in payload.get("services", []):
            services.append({**service, "server_id": sid, "server_name": server_names.get(sid),
                             "source": "agent", "discovered_at": row["discovered_at"],
                             "last_seen_at": row["last_seen_at"], "stale": stale,
                             "confidence": "high" if not stale else "low"})
            kind = str(service.get("kind") or "").lower().replace("-", "_")
            role = {"marzban": "master", "marzban_node": "node", "mit_panel": "mit"}.get(kind)
            active = str(service.get("status") or "").lower() in {"running", "active", "configured", "started"}
            if not active:
                continue
            if role:
                inferred_roles.setdefault(sid, {}).setdefault(role, []).append({
                    "evidence": service.get("evidence"), "service_key": service.get("key"),
                    "confidence": "high" if not stale else "low",
                })
            elif kind == "xray":
                matching_nodes = [n for n in nodes if n["discovered"].get("address")
                                  and str(n["discovered"].get("address")).lower() in
                                  {str(a).lower() for a in host.get("addresses", [])}]
                if matching_nodes:
                    inferred_roles.setdefault(sid, {}).setdefault("node", []).append({
                        "evidence": service.get("evidence"), "service_key": service.get("key"),
                        "confidence": "high" if not stale else "low",
                        "marzban_node_keys": [n["key"] for n in matching_nodes],
                    })
        for endpoint in payload.get("endpoints", []):
            address = str(endpoint.get("remote_address") or "").lower()
            hosts = addresses.get(address, [])
            target_server = hosts[0] if len(hosts) == 1 else None
            target_node = next((node for node in nodes if node["discovered"].get("address")
                                and str(node["discovered"].get("address")).lower() == address
                                and endpoint.get("remote_port") in (node["discovered"].get("port"), node["discovered"].get("api_port"))), None)
            kind = str(endpoint.get("kind") or "").lower()
            evidence = str(endpoint.get("evidence") or "")
            is_backpack = kind == "backpack_client" or "backpack_client" in evidence.lower()
            is_dokodemo = "dokodemo" in kind or "dokodemo" in evidence.lower()
            service = next((s for s in payload.get("services", []) if s.get("key") == endpoint.get("source_key")), None)
            service_active = service is not None and str(service.get("status") or "").lower() in {"running", "active", "configured", "started"}
            if is_backpack and service_active:
                inferred_roles.setdefault(sid, {}).setdefault("gateway", []).append({"evidence": evidence, "endpoint_key": endpoint.get("key"), "confidence": "high"})
                if target_server is not None:
                    inferred_roles.setdefault(target_server, {}).setdefault("iran_ingress", []).append({"evidence": evidence, "endpoint_key": endpoint.get("key"), "confidence": "high"})
            if is_dokodemo and service_active:
                inferred_roles.setdefault(sid, {}).setdefault("gateway", []).append({"evidence": evidence, "endpoint_key": endpoint.get("key"), "confidence": "high"})
                if target_node is not None and target_server is not None:
                    inferred_roles.setdefault(target_server, {}).setdefault("node", []).append({
                        "evidence": evidence, "endpoint_key": endpoint.get("key"), "confidence": "high",
                        "marzban_node_key": target_node["key"],
                    })
            if not endpoint.get("remote_address") or not endpoint.get("remote_port"):
                continue
            service_key = endpoint.get("source_key")
            if is_backpack:
                # The reporting host is the gateway; remote_addr identifies
                # the Iran-side ingress. Draw the user traffic direction.
                source_key = (f"server:{target_server}" if target_server is not None
                              else f"address:{endpoint.get('remote_address')}:{endpoint.get('remote_port')}")
                target_key = f"service:{sid}:{service_key}" if service_key else f"server:{sid}"
            else:
                source_key = f"service:{sid}:{service_key}" if service_key else f"server:{sid}"
                target_key = target_node["key"] if target_node else (f"server:{target_server}" if target_server is not None else None)
            routes.append({"id": f"agent:{sid}:{endpoint.get('key')}", "mode": "observed",
                           "source_key": source_key, "target_key": target_key,
                           "local_port": endpoint.get("local_port"),
                           "remote_address": endpoint.get("remote_address"), "remote_port": endpoint.get("remote_port"),
                           "protocol": endpoint.get("protocol"), "evidence": evidence,
                           "confidence": "low" if stale or not service_active else ("high" if target_key else "medium"),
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
        role_evidence = [{"role": role, "source": "agent_config", "confidence": "high", "details": items}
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
                      "roles_discovered": discovered_roles, "roles_fallback": fallback_roles,
                      "roles": effective_roles, "role_evidence": role_evidence,
                      "route_ids": manual_override.get("route_ids", cfg.get("route_ids", [])), "confidence": "high" if discovered_roles and not stale else ("low" if fallback_roles or row else "unknown"),
                      "confidence_note": "Roles inferred only from configured BackPack or Xray dokodemo evidence." if discovered_roles else "No agent topology evidence yet; configured roles are owner-entered fallback.",
                      "agent_present": row is not None, "discovered_at": row["discovered_at"] if row else None,
                      "last_seen_at": row["last_seen_at"] if row else None, "stale": stale,
                      "stale_after_hours": AGENT_STALE_S / 3600 if row else None})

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
