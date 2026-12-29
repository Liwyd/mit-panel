"""Marzban node health as monitoring events.

Every active Marzban panel is asked for its nodes at most once a minute
(read-only `GET /api/nodes`, the same call the dashboard makes). The latest
status of each node lives in `mon_nodes`; a node that is neither connected nor
connecting for `down_min` minutes becomes a `node_down` incident, which closes
when the node is connected again. `disabled` nodes are ignored (that is a
decision, not a failure), and a panel that can't be read changes nothing: an
unreachable panel says nothing about its nodes.

A node can be tied to one of the monitored servers through the `marzban_node_ids`
list of that server's config, as "<panel id>:<node id>" or just "<node id>";
otherwise its incidents belong to server 0 ("not mapped").
"""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime

from backend.db import crud, engin
from backend.services.monitoring import alerts, store, topology
from backend.utils.logger import logger

POLL_EVERY_S = 60
PANEL_TIMEOUT_S = 25
OK_STATUSES = ("connected", "connecting")

_last_poll: float | None = None


def _mapping(conn: sqlite3.Connection) -> list[tuple[int, set[str]]]:
    out = []
    for row in conn.execute("SELECT server_id, marzban_node_ids_json FROM mon_config"):
        ids = store.loads(row["marzban_node_ids_json"], []) or []
        out.append((row["server_id"], {str(i) for i in ids}))
    return out


def _server_for(mapping, panel_id: int, node_id: int) -> int | None:
    for server_id, ids in mapping:
        if f"{panel_id}:{node_id}" in ids or str(node_id) in ids:
            return server_id
    return None


def record_nodes(conn: sqlite3.Connection, panel_id: int, panel_name: str, nodes: list[dict],
                 at: datetime, server_names: dict[int, str] | None = None) -> None:
    """Store one panel's node statuses and raise/resolve `node_down`."""
    if not nodes:
        # Marzban answers with an empty list for "no nodes" and for "couldn't
        # tell"; neither is a reason to forget what we knew.
        return
    cfg = store.settings()
    p = cfg["rules"]["node_down"]
    names = server_names or {}
    mapping = _mapping(conn)
    seen = set()
    for node in nodes:
        try:
            node_id = int(node.get("id"))
        except (TypeError, ValueError):
            continue
        seen.add(node_id)
        status = str(node.get("status") or "unknown")
        label = node.get("name") or f"node {node_id}"
        server_id = _server_for(mapping, panel_id, node_id)
        row = conn.execute(
            "SELECT status, changed_at FROM mon_nodes WHERE panel_id = ? AND node_id = ?",
            (panel_id, node_id),
        ).fetchone()
        changed_at = store.iso(at)
        if row is not None and row["status"] == status:
            changed_at = row["changed_at"]
        conn.execute(
            "INSERT INTO mon_nodes (node_id, panel_id, name, status, message, server_id, changed_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(panel_id, node_id) DO UPDATE SET name = excluded.name, status = excluded.status,"
            " message = excluded.message, server_id = excluded.server_id, changed_at = excluded.changed_at",
            (node_id, panel_id, label, status, node.get("message"), server_id, changed_at),
        )
        _judge(conn, p, panel_id, panel_name, node_id, label, status, node.get("message"),
               store.parse_iso(changed_at), server_id, names, at)

    topology.record_marzban_nodes(conn, panel_id, nodes, at)

    # nodes that no longer exist on the panel
    for row in conn.execute("SELECT node_id, server_id FROM mon_nodes WHERE panel_id = ?", (panel_id,)).fetchall():
        if row["node_id"] not in seen:
            conn.execute("DELETE FROM mon_nodes WHERE panel_id = ? AND node_id = ?", (panel_id, row["node_id"]))
            alerts.resolve_event(conn, row["server_id"] or 0, panel_name, "node_down", at,
                                 key=f"{panel_id}:{row['node_id']}", announce=False)
    conn.commit()


def _judge(conn, p, panel_id, panel_name, node_id, label, status, message, since, server_id, names, at):
    key = f"{panel_id}:{node_id}"
    owner = server_id or 0
    shown = names.get(owner) or panel_name
    if not p.get("enabled", True):
        alerts.resolve_kind_silently(conn, owner, "node_down", at)
    elif status in OK_STATUSES:
        alerts.resolve_event(conn, owner, shown, "node_down", at, key=key)
    elif status == "disabled":
        alerts.resolve_event(conn, owner, shown, "node_down", at, key=key, announce=False)
    elif since is not None and (at - since).total_seconds() >= p["down_min"] * 60:
        minutes = (at - since).total_seconds() / 60
        alerts.raise_event(conn, owner, f"{shown} / {label}", "node_down", "critical", {
            "text": f"نود «{label}» پنل {panel_name} {minutes:.0f} دقیقه است که وضعیت «{status}» دارد"
            + (f" ({message})" if message else ""),
            "node": label, "status": status, "message": message,
        }, at, key=key)


async def poll(now: datetime | None = None) -> int:
    """Read every active Marzban panel's nodes, if the last read is at least a
    minute old. Returns how many panels were read."""
    global _last_poll
    mono = store.monotonic()
    if _last_poll is not None and mono - _last_poll < POLL_EVERY_S:
        return 0
    _last_poll = mono
    at = now or store.now()

    def load():
        session = engin.sessionLocal()
        try:
            panels = [
                (p.id, p.name, p.url, p.username, p.password)
                for p in crud.get_all_panels(session)
                if p.panel_type == "marzban" and p.is_active is not False
            ]
            servers = {s.id: s.name for s in crud.get_all_servers(session)}
            return panels, servers
        finally:
            session.close()

    panels, servers = await asyncio.to_thread(load)
    read = 0
    for panel_id, name, url, username, password in panels:
        try:
            from backend.services.marzban.api import APIService

            api = APIService(url=url, username=username, password=password)
            nodes = await asyncio.wait_for(api.get_nodes_status(), PANEL_TIMEOUT_S)
        except Exception as exc:
            logger.warning("monitoring: could not read the nodes of panel %s: %s", name, exc)
            continue

        def write(nodes=nodes, panel_id=panel_id, name=name):
            with store.connect() as conn:
                record_nodes(conn, panel_id, name, nodes, at, servers)

        await asyncio.to_thread(write)
        read += 1
    return read
