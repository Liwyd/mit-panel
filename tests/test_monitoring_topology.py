"""Evidence-backed Marzban/agent topology, changes, and manual assertions."""
from datetime import timedelta

import pytest

from backend.services.monitoring import store, topology


def test_agent_topology_model_is_bounded_and_rejects_url_credentials(mon):
    from backend.services.monitoring.models import Topology

    body = Topology.model_validate({
        "collected_at": "2026-12-12T08:00:00Z",
        "host": {"hostname": "gw-1", "addresses": ["10.0.0.2"]},
        "services": [{"key": "config:xray", "name": "xray", "kind": "xray", "evidence": "systemd"}],
        "diagnostics": {"status": "partial", "reasons": ["docker_unavailable", "no_host_addresses"]},
        "endpoints": [{"key": "dokodemo:1", "kind": "xray_dokodemo", "source_key": "config:xray",
                       "remote_address": "10.0.0.3", "remote_port": 443, "protocol": "unknown",
                       "evidence": "xray_dokodemo"}],
    })
    assert body.endpoints[0].remote_port == 443
    assert body.diagnostics.status == "partial"
    with pytest.raises(ValueError):
        Topology.model_validate({"host": {"addresses": ["user:secret@example.com"]}})
    with pytest.raises(ValueError):
        Topology.model_validate({"endpoints": [{"key": "x", "kind": "backpack", "evidence": "config",
                                                 "remote_address": "https://user:pass@example.com", "remote_port": 443}]})


def test_marzban_node_changes_replacements_and_manual_override_are_persisted(mon, clock):
    with store.connect() as conn:
        topology.record_marzban_nodes(conn, 7, [{"id": 25, "name": "node25", "address": "10.0.0.25",
            "port": 443, "api_port": 62051, "usage_coefficient": 1.4, "status": "connected"}], clock())
        clock.advance(minutes=1)
        topology.record_marzban_nodes(conn, 7, [{"id": 25, "name": "node25", "address": "10.0.0.26",
            "port": 443, "api_port": 62051, "usage_coefficient": 1.4, "status": "connected"}], clock())
        clock.advance(minutes=1)
        topology.record_marzban_nodes(conn, 7, [{"id": 26, "name": "node26", "address": "10.0.0.26",
            "port": 443, "api_port": 62051, "usage_coefficient": 1.4, "status": "connected"}], clock())
        kinds = [r[0] for r in conn.execute("SELECT kind FROM mon_topology_changes ORDER BY id")]
        assert "node_changed" in kinds and "node_removed" in kinds and "node_replaced" in kinds
        saved = topology.set_override(conn, 7, 26, {"roles": ["node", "gateway"], "protocol": "tcp"}, "manual review", clock())
        assert saved["override"]["roles"] == ["node", "gateway"]
        view = topology.view(conn, [{"id": 7, "name": "panel"}], [], clock())
        node = next(n for n in view["nodes"] if n["node_id"] == 26)
        assert node["effective"]["protocol"] == "tcp" and node["roles"] == ["node", "gateway"]
        assert node["override_stale"] is True
        assert topology.clear_override(conn, 7, 26, clock()) is True
        route = topology.add_manual_route(conn, {"source_key": "server:1", "target_key": node["key"],
            "local_port": 443, "protocol": "tcp", "reason": "owner verified"}, clock())
        assert route["mode"] == "manual" and route["confidence"] == "owner-entered"
        assert topology.delete_manual_route(conn, route["id"], clock()) is True


def test_agent_roles_and_routes_require_unique_address_and_exact_node_port(mon, clock):
    first = {"host": {"hostname": "report-gateway", "addresses": ["10.0.0.2"]},
             "services": [{"key": "config:backpack", "name": "backpack", "kind": "backpack", "listen_port": 8080, "evidence": "backpack_config"},
                         {"key": "config:xray", "name": "xray", "kind": "xray", "evidence": "systemd"}],
             "endpoints": [{"key": "bp", "kind": "backpack_client", "source_key": "config:backpack",
                            "remote_address": "10.0.0.1", "remote_port": 8080, "protocol": "unknown", "evidence": "backpack_config"},
                           {"key": "dok", "kind": "xray_dokodemo", "source_key": "config:xray",
                            "remote_address": "10.0.0.3", "remote_port": 443, "protocol": "unknown", "evidence": "xray_dokodemo"}]}
    iran = {"host": {"hostname": "iran-inbound", "addresses": ["10.0.0.1"]},
            "services": [{"key": "systemd:backpack.service", "name": "backpack", "kind": "backpack",
                          "status": "running", "evidence": "systemd"}], "endpoints": []}
    with store.connect() as conn:
        topology.record_marzban_nodes(conn, 8, [{"id": 25, "name": "node25", "address": "10.0.0.3",
            "port": 443, "api_port": 62051, "usage_coefficient": 1.4, "status": "connected"}], clock())
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock()), **first}, clock())
        topology.record_agent_topology(conn, 2, {"collected_at": store.iso(clock()), **iran}, clock())
        overhead_cfg = {"server_id": 1, "roles": ["gateway"], "route_ids": ["Parsabr → Hetz2:8080"], "node_coefficients": {}}
        from backend.services.monitoring import overhead
        overhead.put_config(conn, overhead_cfg)
        overhead.put_config(conn, {"server_id": 2, "roles": ["iran_ingress"], "route_ids": ["Parsabr → Hetz2:8080"], "node_coefficients": {}})
        body = topology.view(conn, [{"id": 8, "name": "panel"}],
                             [{"id": 1, "name": "iran"}, {"id": 2, "name": "gateway"}, {"id": 3, "name": "agentless"}], clock())
    hosts = {h["server_id"]: h for h in body["hosts"]}
    assert hosts[1]["roles"] == ["gateway"]
    assert hosts[2]["roles"] == ["iran_ingress"]
    assert hosts[3]["agent_present"] is False and hosts[3]["roles"] == []
    routes = {r["id"]: r for r in body["routes"]}
    assert routes["agent:1:bp"]["source_key"] == "server:2"
    assert routes["agent:1:bp"]["target_key"] == "service:1:config:backpack"
    assert routes["agent:1:dok"]["source_key"] == "service:1:config:xray"
    assert routes["agent:1:dok"]["target_key"] == "panel:8:node:25"
    assert routes["agent:1:dok"]["confidence_note"].endswith("not probed.")
    assert hosts[1]["route_ids"] == ["Parsabr → Hetz2:8080"]


def test_topology_refresh_time_does_not_make_old_cache_fresh_or_rewrite_changes(mon, clock):
    with store.connect() as conn:
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock()), "host": {"hostname": "h1", "addresses": []}}, clock())
        clock.advance(minutes=20)
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock() - timedelta(hours=1)), "host": {"hostname": "h2", "addresses": []}}, clock())
        row = conn.execute("SELECT topology_json,discovered_at,last_seen_at FROM mon_topology_agents WHERE server_id=1").fetchone()
    assert '"h1"' in row["topology_json"]
    assert row["discovered_at"] == store.iso(clock() - timedelta(minutes=20))
    assert row["last_seen_at"] == store.iso(clock())


def test_node_host_resolution_requires_one_active_node_and_one_fresh_host_ip(mon, clock):
    with store.connect() as conn:
        topology.record_marzban_nodes(conn, 7, [
            {"id": 25, "name": "a", "address": "10.0.0.25", "status": "connected"},
            {"id": 26, "name": "b", "address": "10.0.0.25", "status": "connected"},
        ], clock())
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock()),
            "host": {"hostname": "node-host", "addresses": ["10.0.0.25"]}}, clock())
        assert topology.resolve_node_host(conn, 7, 25, clock())["reason"] == "multiple_active_nodes_share_address"
        topology.record_marzban_nodes(conn, 7, [
            {"id": 25, "name": "a", "address": "10.0.0.25", "status": "connected"},
        ], clock())
        resolved = topology.resolve_node_host(conn, 7, 25, clock())
        assert resolved["server_id"] == 1 and resolved["status"] == "matched"
        view_node = next(n for n in topology.view(conn, [{"id": 7, "name": "panel"}],
            [{"id": 1, "name": "node-host"}], clock())["nodes"] if n["node_id"] == 25)
        assert view_node["matched_server_id"] == 1
        assert view_node["discovered"]["usage_coefficient"] is None
        assert view_node["discovered"]["status"] == "connected"
        topology.record_agent_topology(conn, 2, {"collected_at": store.iso(clock()),
            "host": {"hostname": "duplicate", "addresses": ["10.0.0.25"]}}, clock())
        ambiguous = topology.resolve_node_host(conn, 7, 25, clock())
        assert ambiguous["server_id"] is None and ambiguous["reason"] == "multiple_fresh_hosts_share_address"
        clock.advance(minutes=46)
        stale = topology.resolve_node_host(conn, 7, 25, clock())
        assert stale["server_id"] is None and stale["reason"] == "no_fresh_host_has_node_address"


def test_node_host_resolution_reports_a_moved_host_ip(mon, clock):
    with store.connect() as conn:
        topology.record_marzban_nodes(conn, 7, [{"id": 25, "name": "a", "address": "10.0.0.25", "status": "connected"}], clock())
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock()),
            "host": {"hostname": "node-host", "addresses": ["10.0.0.25"]}}, clock())
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock()),
            "host": {"hostname": "node-host", "addresses": ["10.0.0.26"]}}, clock())
        match = topology.resolve_node_host(conn, 7, 25, clock())
    assert match["server_id"] is None and match["reason"] == "host_ip_moved"
    assert match["candidate_server_ids"] == [1]


def test_agent_host_address_move_is_recorded_and_routes_remain_explicitly_unresolved(mon, clock):
    with store.connect() as conn:
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock()),
            "host": {"hostname": "gateway", "addresses": ["10.0.0.2"]},
            "services": [{"key": "config:xray", "name": "xray", "kind": "xray", "status": "configured", "evidence": "config"}],
            "endpoints": [{"key": "dok-1", "kind": "xray_dokodemo", "source_key": "config:xray",
                           "remote_address": "10.0.0.99", "protocol": "unknown", "evidence": "xray_dokodemo"}]}, clock())
        clock.advance(minutes=1)
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock()),
            "host": {"hostname": "gateway", "addresses": ["10.0.0.22"]},
            "services": [{"key": "config:xray", "name": "xray", "kind": "xray", "status": "inactive", "evidence": "systemd"}],
            "endpoints": [{"key": "dok-1", "kind": "xray_tunnel", "source_key": "config:xray",
                           "remote_address": "10.0.0.99", "protocol": "unknown", "evidence": "xray_dokodemo"}]}, clock())
        changes = [r["kind"] for r in conn.execute("SELECT kind FROM mon_topology_changes")]
        assert "agent_host_addresses_changed" in changes
        body = topology.view(conn, [], [{"id": 1, "name": "gateway"}], clock())
        assert body["hosts"][0]["addresses"] == ["10.0.0.22"]
        assert body["hosts"][0]["roles_discovered"] == []
        route = body["routes"][0]
        assert route["kind"] == "xray_tunnel" and route["service_state"] == "inactive"
        assert route["target_key"] == "address:10.0.0.99"
        assert route["resolution_status"] == "incomplete_destination"


def test_backpack_l3_dial_is_iran_to_unique_gateway_with_each_port_preserved(mon, clock):
    iran = {"host": {"hostname": "iran-l3", "addresses": ["10.30.0.1"]},
            "services": [{"key": "systemd:backpack-gre-iran.service", "name": "BackPack GRE",
                          "kind": "backpack_l3", "status": "running", "evidence": "systemd"}],
            "endpoints": [
                {"key": "gre-tcp:8080", "kind": "backpack_l3_dial", "source_key": "systemd:backpack-gre-iran.service",
                 "remote_address": "10.30.0.2", "remote_port": 8080, "protocol": "gre/tcp", "evidence": "backpack_config"},
                {"key": "gre-tcp:8081", "kind": "backpack_l3_dial", "source_key": "systemd:backpack-gre-iran.service",
                 "remote_address": "10.30.0.2", "remote_port": 8081, "protocol": "gre/tcp", "evidence": "backpack_config"},
            ]}
    gateway = {"host": {"hostname": "gre-gateway", "addresses": ["10.30.0.2"]}, "services": [], "endpoints": []}
    with store.connect() as conn:
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock()), **iran}, clock())
        topology.record_agent_topology(conn, 2, {"collected_at": store.iso(clock()), **gateway}, clock())
        body = topology.view(conn, [], [{"id": 1, "name": "iran"}, {"id": 2, "name": "gateway"}], clock())
    hosts = {h["server_id"]: h for h in body["hosts"]}
    assert hosts[1]["roles"] == ["iran_ingress"]
    assert hosts[2]["roles"] == ["gateway"]
    routes = [r for r in body["routes"] if r["kind"] == "backpack_l3_dial"]
    assert [r["remote_port"] for r in routes] == [8080, 8081]
    assert all(r["source_key"] == "service:1:systemd:backpack-gre-iran.service" for r in routes)
    assert all(r["target_key"] == "server:2" and r["resolution_status"] == "matched_host" for r in routes)
    assert all(r["protocol"] == "gre/tcp" and r["service_state"] == "active" for r in routes)


def test_backpack_l3_dial_does_not_guess_gateway_on_ambiguous_ip(mon, clock):
    iran = {"host": {"hostname": "iran-l3", "addresses": ["10.31.0.1"]},
            "services": [{"key": "systemd:gre.service", "name": "GRE", "kind": "backpack_l3",
                          "status": "active", "evidence": "systemd"}],
            "endpoints": [{"key": "gre-tcp:8080", "kind": "backpack_l3_dial", "source_key": "systemd:gre.service",
                           "remote_address": "10.31.0.2", "remote_port": 8080, "protocol": "gre/tcp",
                           "evidence": "backpack_config"}]}
    with store.connect() as conn:
        topology.record_agent_topology(conn, 1, {"collected_at": store.iso(clock()), **iran}, clock())
        for sid in (2, 3):
            topology.record_agent_topology(conn, sid, {"collected_at": store.iso(clock()),
                "host": {"hostname": f"candidate-{sid}", "addresses": ["10.31.0.2"]},
                "services": [], "endpoints": []}, clock())
        body = topology.view(conn, [], [{"id": sid, "name": f"host-{sid}"} for sid in (1, 2, 3)], clock())
    hosts = {h["server_id"]: h for h in body["hosts"]}
    route = next(r for r in body["routes"] if r["kind"] == "backpack_l3_dial")
    assert hosts[1]["roles"] == ["iran_ingress"]
    assert hosts[2]["roles"] == hosts[3]["roles"] == []
    assert route["source_key"] == "service:1:systemd:gre.service"
    assert route["target_key"] == "address:10.31.0.2:8080"
    assert route["resolution_status"] == "ambiguous_host"


def test_agent_beat_persists_topology_and_superadmin_api_exposes_manual_controls(mon, api, server, marzban_panel, clock):
    import json

    from backend.services.monitoring import ingest

    payload = {
        "v": 2,
        "agent": {"version": "2.0.0", "boot_id": "topology-boot", "seq": 1, "capabilities": []},
        "ts": store.iso(clock()), "topology": {"collected_at": store.iso(clock()),
            "host": {"hostname": "gw", "addresses": ["10.0.0.2"]}, "services": [],
            "endpoints": [{"key": "bp", "kind": "backpack_client", "source_key": "config:backpack",
                           "remote_address": "10.0.0.1", "remote_port": 8080, "protocol": "unknown",
                           "evidence": "backpack_config"}]},
    }
    assert ingest.handle_heartbeat(server.id, server.name, json.dumps(payload).encode())["reboot"] is False
    with store.connect() as conn:
        topology.record_marzban_nodes(conn, marzban_panel.id, [{"id": 25, "name": "node25", "address": "10.0.0.3",
            "port": 443, "api_port": 62051, "usage_coefficient": 1.4, "status": "connected"}], clock())
    body = api.get(f"{api.base}/network-overhead/topology").json()
    assert body["hosts"][0]["key"] == f"server:{server.id}"
    assert body["nodes"][0]["effective"]["protocol"] is None
    host_override = api.post(f"{api.base}/network-overhead/topology/host-overrides", json={
        "server_id": server.id, "name": "manual gateway", "roles": ["gateway", "iran_ingress"],
        "addresses": ["192.0.2.10"], "reason": "owner verified",
    })
    assert host_override.status_code == 200
    host = next(h for h in api.get(f"{api.base}/network-overhead/topology").json()["hosts"] if h["server_id"] == server.id)
    assert host["effective"]["roles"] == ["gateway", "iran_ingress"]
    assert host["effective"]["addresses"] == ["192.0.2.10"]
    assert api.delete(f"{api.base}/network-overhead/topology/host-overrides/{server.id}").json() == {"cleared": True}
    saved = api.post(f"{api.base}/network-overhead/topology/overrides", json={
        "panel_id": marzban_panel.id, "node_id": 25, "protocol": "tcp", "roles": ["node", "gateway"],
        "reason": "owner verified",
    })
    assert saved.status_code == 200 and saved.json()["override"]["protocol"] == "tcp"
    edge = api.post(f"{api.base}/network-overhead/topology/routes", json={
        "source_key": f"server:{server.id}", "target_key": f"panel:{marzban_panel.id}:node:25", "local_port": 8080,
        "protocol": "tcp", "reason": "owner verified",
    })
    assert edge.status_code == 200 and edge.json()["mode"] == "manual"
    edited = api.put(f"{api.base}/network-overhead/topology/routes/{edge.json()['id']}", json={
        "source_key": f"server:{server.id}", "target_key": f"panel:{marzban_panel.id}:node:25", "local_port": 8443,
        "protocol": "tcp", "reason": "updated owner evidence",
    })
    assert edited.status_code == 200 and edited.json()["local_port"] == 8443
    assert api.delete(f"{api.base}/network-overhead/topology/routes/{edge.json()['id']}").json() == {"deleted": True}
