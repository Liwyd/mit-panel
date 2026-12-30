"""Read-only network overhead estimates and manual vendor snapshots."""
from datetime import timedelta

from backend.services.monitoring import overhead, store


def test_comparison_uses_only_explicit_unambiguous_nodes_and_common_hours(mon, server, clock):
    start = clock() - timedelta(hours=1)
    stamp = store.iso(start)
    with store.connect() as conn:
        conn.execute("INSERT INTO mon_config(server_id,marzban_node_ids_json) VALUES(?,?)",
                     (server.id, '["3:25"]'))
        conn.execute("INSERT INTO mon_rollup(server_id,res,ts,metric,avg,min,max,n) VALUES(?,3600,?,'net_rx_bytes',1000,1000,1000,60)",
                     (server.id, stamp))
        conn.execute("INSERT INTO mon_rollup(server_id,res,ts,metric,avg,min,max,n) VALUES(?,3600,?,'net_tx_bytes',2000,2000,2000,60)",
                     (server.id, stamp))
        conn.execute("INSERT INTO mon_overhead_node_hourly(panel_id,node_id,ts,name,rx_bytes,tx_bytes,user_used_bytes,mapped_coefficients_json) VALUES(3,25,?,'node 25',300,400,700,?)", (stamp, '{"1":{"3:25":1.4}}'))
        overhead.put_config(conn, {"server_id": server.id, "roles": ["gateway", "node"], "route_ids": ["shared-a"],
                                   "route_mode": "shared", "rx_weight": 1, "tx_weight": 0,
                                   "cost_per_gb": 10, "cost_currency": "toman",
                                   "node_coefficients": {"3:25": 1.4}})
        body = overhead.summary(conn, [{"id": server.id, "name": server.name}], 1, clock())
    row = body["servers"][0]
    assert row["roles"] == ["gateway", "node"] and row["route_ids"] == ["shared-a"]
    assert row["rx_bytes"] == 1000 and row["tx_bytes"] == 2000
    assert row["raw_proxy_bytes"] == 700
    assert row["raw_node_bytes"] == 700
    assert row["billed_bytes"] == 1000  # host RX only, as configured
    assert row["weighted_bytes"] == 700  # Marzban used_traffic is already coefficient-weighted
    assert row["raw_user_bytes"] == 500
    assert row["overhead_factor"] == 2
    assert row["nodes"][0]["coefficient"] == 1.4
    assert row["hourly"][0]["ts"] == stamp


def test_missing_or_ambiguous_mapping_is_null_not_zero(mon, server, clock):
    other = server.id + 100
    with store.connect() as conn:
        for sid in (server.id, other):
            conn.execute("INSERT INTO mon_config(server_id,marzban_node_ids_json) VALUES(?,?)", (sid, '["3:25"]'))
            overhead.put_config(conn, {"server_id": sid, "roles": ["node"], "route_ids": [],
                                       "node_coefficients": {"3:25": 1.4}})
            conn.execute("INSERT INTO mon_rollup(server_id,res,ts,metric,avg,min,max,n) VALUES(?,3600,?,'net_rx_bytes',10,10,10,1)",
                         (sid, store.iso(clock() - timedelta(hours=1))))
            conn.execute("INSERT INTO mon_rollup(server_id,res,ts,metric,avg,min,max,n) VALUES(?,3600,?,'net_tx_bytes',10,10,10,1)",
                         (sid, store.iso(clock() - timedelta(hours=1))))
        conn.execute("INSERT INTO mon_overhead_node_hourly(panel_id,node_id,ts,name,rx_bytes,tx_bytes) VALUES(3,25,?,'node 25',300,400)",
                     (store.iso(clock() - timedelta(hours=1)),))
        body = overhead.summary(conn, [{"id": server.id, "name": server.name}, {"id": other, "name": "second"}], 1, clock())
    assert all(x["raw_proxy_bytes"] is None and x["coverage"] == "missing" for x in body["servers"])


def test_host_ingress_hours_remain_visible_without_node_attribution(mon, server, clock):
    ts = store.iso(clock() - timedelta(hours=1))
    with store.connect() as conn:
        overhead.put_config(conn, {"server_id": server.id, "roles": ["iran_ingress"],
                                   "rx_weight": 1, "tx_weight": 0})
        conn.execute("INSERT INTO mon_rollup VALUES(?,3600,?,'net_rx_bytes',1200,1200,1200,60)",
                     (server.id, ts))
        conn.execute("INSERT INTO mon_rollup VALUES(?,3600,?,'net_tx_bytes',300,300,300,60)",
                     (server.id, ts))
        body = overhead.summary(conn, [{"id": server.id, "name": server.name}], 1, clock())
    row = body["servers"][0]
    assert row["coverage"] == "missing"  # no comparison can be claimed
    assert row["host_coverage"] == "measured"
    assert row["attribution_coverage"] == "missing"
    assert row["host_hours"] == 1
    assert row["host_rx_bytes"] == 1200 and row["host_tx_bytes"] == 300
    assert row["host_billed_bytes"] == 1200
    assert row["hourly"] == [{"ts": ts, "rx_bytes": 1200, "tx_bytes": 300,
                              "billed_bytes": 1200, "host_billed_bytes": 1200,
                              "weighted_bytes": None, "weighted_user_bytes": None,
                              "raw_node_bytes": None, "raw_user_bytes": None,
                              "attribution_matched": False}]
    assert row["billed_bytes"] is None and body["totals"]["coverage"] == "partial"


def test_pooled_ingress_is_unique_node_union_and_separate_from_strict_attribution(mon, server, db_session, clock):
    from backend.db import crud

    other = crud.add_server(db_session, "web-2")
    ts = store.iso(clock() - timedelta(hours=1))
    with store.connect() as conn:
        for ingress in (server, other):
            overhead.put_config(conn, {"server_id": ingress.id, "roles": ["iran_ingress"],
                                       "rx_weight": 1, "tx_weight": 0,
                                       "node_coefficients": {"3:25": 1.4}})
            for metric, value in (("net_rx_bytes", 1000), ("net_tx_bytes", 200)):
                conn.execute("INSERT INTO mon_rollup VALUES(?,3600,?,?,?, ?, ?,60)",
                             (ingress.id, ts, metric, value, value, value))
        conn.execute("INSERT INTO mon_overhead_node_hourly(panel_id,node_id,ts,name,rx_bytes,tx_bytes,user_used_bytes,mapped_coefficients_json) VALUES(3,25,?,'x',500,100,700,?)",
                     (ts, store.dumps({str(server.id): {"3:25": 1.4}, str(other.id): {"3:25": 1.4},
                                       "__pooled_ingress__": {"coefficients": {"3:25": 1.4},
                                                              "invalid": True,
                                                              "servers": sorted([server.id, other.id])}})))
        body = overhead.summary(conn, [{"id": other.id, "name": other.name},
                                       {"id": server.id, "name": server.name}], 1, clock())
    pooled = body["pooled_ingress"]
    assert pooled["coverage"] == "measured"
    assert pooled["node_count"] == pooled["matched_hours"] == 1
    assert pooled["host_billed_bytes"] == 2000
    assert pooled["weighted_user_bytes"] == 700
    assert pooled["raw_node_bytes"] == 600
    assert pooled["weighted_user_bytes"] == 700
    assert pooled["factor"] == 2000 / 600
    assert round(pooled["overhead_pct"], 2) == 233.33
    assert pooled["servers"] == [other.id, server.id]
    assert pooled["hourly"][0]["host_billed_bytes"] == 2000
    assert pooled["excess_bytes"] == 1400 and pooled["excess_gb"] == 0.0000014
    assert pooled["sources"] == {"raw_node_bytes": "marzban_nodes_usage",
                                  "weighted_user_bytes": "marzban_users_usage",
                                  "host_billed_bytes": "agent_host_network_rollup"}
    # The shared node appears once in the pooled denominator despite two hosts.


def test_pooled_points_keep_window_gaps_and_zero_raw_denominator_null(mon, server, clock):
    end = clock().replace(minute=0, second=0, microsecond=0)
    ts = store.iso(end - timedelta(hours=2))
    with store.connect() as conn:
        overhead.put_config(conn, {"server_id": server.id, "roles": ["iran_ingress"],
                                   "node_coefficients": {"3:25": 1.4}})
        for metric, value in (("net_rx_bytes", 400), ("net_tx_bytes", 0)):
            conn.execute("INSERT INTO mon_rollup VALUES(?,3600,?,?,?, ?, ?,60)",
                         (server.id, ts, metric, value, value, value))
        conn.execute("INSERT INTO mon_overhead_node_hourly(panel_id,node_id,ts,name,rx_bytes,tx_bytes,user_used_bytes,mapped_coefficients_json) VALUES(3,25,?,'x',0,0,NULL,?)",
                     (ts, store.dumps({"__pooled_ingress__": {
                         "nodes": ["3:25"], "servers": [server.id]}})))
        body = overhead.summary(conn, [{"id": server.id, "name": server.name}], 3, clock())
    pooled = body["pooled_ingress"]
    assert len(pooled["hourly"]) == 3
    point = pooled["hourly"][1]
    assert point["ts"] == ts and point["coverage"] == "measured"
    assert point["raw_node_bytes"] == 0 and point["host_billed_bytes"] == 400
    assert point["weighted_user_bytes"] is None and point["weighted_coverage"] == "missing"
    assert point["factor"] is None and point["overhead_pct"] is None
    assert all(pooled["hourly"][i]["coverage"] == "missing" for i in (0, 2))
    assert pooled["matched_hours"] == 1 and pooled["raw_node_bytes"] == 0
    assert pooled["factor"] is None and pooled["overhead_pct"] is None


def test_network_overhead_api_config_and_manual_snapshot_are_superadmin_only(api, server):
    saved = api.put(f"{api.base}/network-overhead/config", json={
        "server_id": server.id, "roles": ["iran_ingress", "gateway"], "route_ids": ["route-1"],
        "rx_weight": 1, "tx_weight": 0, "node_coefficients": {"3:25": 1.4},
    })
    assert saved.status_code == 200
    config = api.get(f"{api.base}/network-overhead/config").json()
    assert config["servers"][0]["roles"] == ["iran_ingress", "gateway"]
    assert config["servers"][0]["tx_weight"] == 0
    assert api.post(f"{api.base}/network-overhead/snapshots", json={
        "source": "parsabr", "quota_gb": 50, "package_gb": 100,
    }).status_code == 200
    assert api.get(f"{api.base}/network-overhead?hours=1").json()["snapshots"]["parsabr"][0]["quota_gb"] == 50


def test_hourly_poll_checks_sudo_and_stores_raw_proxy_and_weighted_user_usage(mon, server, marzban_panel, clock, monkeypatch):
    import backend.services.monitoring.overhead as module

    class FakeAPI:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def get_nodes_usage(self, start, end):
            assert end == "2026-12-12T07:59:59"
            return [{"node_id": 25, "node_name": "node 25", "downlink": 300, "uplink": 100},
                    {"node_id": 26, "node_name": "node 26", "uplink": 50}]

        async def get_admins(self):
            return [{"username": "sudo", "is_sudo": True}]

        async def get_users_usage(self, start, end, admins):
            assert admins == []
            return [{"node_id": 25, "used_traffic": 700}]

    monkeypatch.setattr("backend.services.marzban.api.APIService", FakeAPI)
    monkeypatch.setattr(module, "_last_poll", 0)
    with store.connect() as conn:
        overhead.put_config(conn, {"server_id": server.id, "roles": ["iran_ingress"],
                                   "node_coefficients": {f"{marzban_panel.id}:25": 1.4,
                                                         f"{marzban_panel.id}:26": 1.4}})
    assert __import__("asyncio").run(module.poll_nodes(clock())) == 1
    with store.connect() as conn:
        rows = conn.execute("SELECT node_id,rx_bytes,tx_bytes,user_used_bytes,mapped_coefficients_json "
                            "FROM mon_overhead_node_hourly ORDER BY node_id").fetchall()
    assert len(rows) == 1 and rows[0]["node_id"] == 25
    assert tuple(rows[0][k] for k in ("rx_bytes", "tx_bytes", "user_used_bytes")) == (300, 100, 700)
    stored = rows[0]["mapped_coefficients_json"]
    assert store.loads(stored)["__pooled_ingress__"] == {
        "nodes": [f"{marzban_panel.id}:25", f"{marzban_panel.id}:26"],
        "servers": [server.id]}


def test_parsabr_quota_uses_accumulated_package_additions_and_rejects_resets(mon, server, clock):
    with store.connect() as conn:
        overhead.add_snapshot(conn, {"source": "parsabr", "server_id": server.id, "quota_gb": 100}, clock())
        overhead.add_snapshot(conn, {"source": "parsabr", "server_id": server.id, "package_gb": 10},
                              clock() + timedelta(hours=1))
        overhead.add_snapshot(conn, {"source": "parsabr", "server_id": server.id, "package_gb": 5},
                              clock() + timedelta(hours=2))
        overhead.add_snapshot(conn, {"source": "parsabr", "server_id": server.id, "quota_gb": 80},
                              clock() + timedelta(hours=3))
        body = overhead.summary(conn, [{"id": server.id, "name": server.name}], 1, clock() + timedelta(hours=4))
    latest = body["snapshots"]["parsabr"][-1]
    assert latest["estimated_usage_gb"] == 35  # 100 + 10 + 5 - 80
    assert latest["quota_interval_start"] == store.iso(clock())

    with store.connect() as conn:
        overhead.add_snapshot(conn, {"source": "parsabr", "server_id": server.id, "quota_gb": 120},
                              clock() + timedelta(hours=4))
        body = overhead.summary(conn, [{"id": server.id, "name": server.name}], 1, clock() + timedelta(hours=5))
    assert body["snapshots"]["parsabr"][-1]["estimated_usage_gb"] is None
    assert body["snapshots"]["parsabr"][-1]["reading_valid"] is False


def test_sustained_ingress_gap_opens_monitoring_alert(mon, server, clock):
    with store.connect() as conn:
        overhead.put_config(conn, {"server_id": server.id, "roles": ["iran_ingress"],
                                   "node_coefficients": {"3:25": 1}, "rx_weight": 1, "tx_weight": 0})
        for offset in (3, 2, 1):
            stamp = store.iso(clock() - timedelta(hours=offset))
            conn.execute("INSERT INTO mon_rollup(server_id,res,ts,metric,avg,min,max,n) VALUES(?,3600,?,'net_rx_bytes',2000000,2000000,2000000,60)",
                         (server.id, stamp))
            conn.execute("INSERT INTO mon_rollup(server_id,res,ts,metric,avg,min,max,n) VALUES(?,3600,?,'net_tx_bytes',0,0,0,60)",
                         (server.id, stamp))
            conn.execute("INSERT INTO mon_overhead_node_hourly(panel_id,node_id,ts,name,rx_bytes,tx_bytes,user_used_bytes,mapped_coefficients_json) VALUES(3,25,?,'node 25',1000,1000,700000,?)",
                         (stamp, '{"' + str(server.id) + '":{"3:25":1}}'))
        assert overhead.evaluate_anomalies(conn, [{"id": server.id, "name": server.name}], clock()) == 1
        event = conn.execute("SELECT kind,severity,detail_json FROM mon_events WHERE server_id=? AND resolved_at IS NULL", (server.id,)).fetchone()
    assert event["kind"] == "traffic_discrepancy" and event["severity"] == "warning"
    assert "3 ساعت" in event["detail_json"]


def test_auto_attribution_parallel_paths_shared_nodes_and_changes():
    from backend.services.monitoring.attribution import resolve
    hosts = [{"server_id": i, "roles": ["iran_ingress" if i < 3 else "gateway"],
              "stale": False, "agent_present": True} for i in range(1, 5)]
    def edge(a, b, kind, address):
        return {"source_key": f"server:{a}", "target_key": f"service:{b}:config",
                "mode": "observed", "service_state": "active", "kind": kind, "remote_address": address, "confidence": "high"}
    graph = {"hosts": hosts, "nodes": [{"panel_id": 1, "node_id": 25, "key": "panel:1:node:25",
             "stale": False, "discovered": {"address": "192.0.2.1", "status": "connected", "usage_coefficient": 1.4}}],
             "routes": [edge(1, 3, "backpack_client", "192.0.2.2"),
                        edge(3, 5, "xray_tunnel", "192.0.2.1"), edge(3, 5, "xray_tunnel", "192.0.2.1")]}
    assert resolve(graph, [])[0] == {"1": {"1:25": 1.4}}
    graph["routes"][0]["service_state"] = "configured"
    assert not resolve(graph, [])[0]
    graph["routes"][0]["service_state"] = "active"
    assert not resolve(graph, [], {"server:3"})[0]
    assert not resolve(graph, [], {"panel:1:node:25"})[0]
    graph["routes"].extend([edge(1, 4, "backpack_client", "192.0.2.2"),
                            edge(4, 5, "xray_tunnel", "192.0.2.1")])
    assert resolve(graph, [])[0] == {"1": {"1:25": 1.4}}
    graph["routes"].append(edge(2, 4, "backpack_l3_dial", "192.0.2.4"))
    mapped, info = resolve(graph, [{"server_id": 1, "node_coefficients": {"1:25": 1.4}}])
    assert mapped == {}
    assert info[1]["mapping_reason"] == info[2]["mapping_reason"] == "shared_node"
    assert info[1]["candidate_coefficients"] == {"1:25": 1.4}
    assert info[2]["candidate_coefficients"] == {"1:25": 1.4}


def test_reject_partial_hour_and_duplicate_snapshot(mon, server, clock):
    with store.connect() as conn:
        ts = store.iso(clock()-timedelta(hours=1))
        sid = server.id
        servers = [{"id": sid, "name": server.name}]
        overhead.put_config(conn, {"server_id": sid, "roles": ["iran_ingress"], "node_coefficients": {"1:25": 1.4}})
        for metric in ("net_rx_bytes", "net_tx_bytes"):
            conn.execute("INSERT INTO mon_rollup VALUES(?,3600,?,?,1250,1,1,2)", (sid,ts,metric))
        conn.execute("INSERT INTO mon_overhead_node_hourly(panel_id,node_id,ts,name,rx_bytes,tx_bytes,user_used_bytes,mapped_coefficients_json) VALUES(1,25,?,'x',500,500,1400,?)", (ts,store.dumps({str(sid): {"1:25": 1.4}})))
        def result():
            return overhead.summary(conn,servers,1,clock())["servers"][0]
        assert result()["mapping_reason"] == "insufficient_samples"
        assert result()["overhead_factor"] is None
        conn.execute("UPDATE mon_rollup SET n=60")
        assert result()["overhead_factor"] == 1.25
        conn.execute("UPDATE mon_overhead_node_hourly SET mapped_coefficients_json=?", (store.dumps({str(sid): {"1:25": 1.4}, "999": {"1:25": 1.4}}),))
        assert result()["overhead_factor"] is None


def test_full_path_from_two_agent_reports_to_marzban_usage(mon, clock):
    from backend.services.monitoring import attribution, topology
    servers = [{"id": i, "name": str(i)} for i in [12,16,9]]
    with store.connect() as c:
        for at in (clock()-timedelta(hours=2), clock()):
            topology.record_marzban_nodes(c,1,[{"id":25,"address":"192.0.2.9","port":62050,
                "api_port":62051,"usage_coefficient":1.4,"status":"connected"}],at)
            for i in (12,9,16):
                body = {"host":{"addresses":[f"192.0.2.{i}"]}, "services":[], "endpoints":[]}
                if i == 16:
                    for kind, remote, port in [("backpack_client",12,8080), ("xray_tunnel",9,4126)]:
                        body["services"].append({"key":kind,"kind":kind,"status":"active"})
                        body["endpoints"].append({"key":kind,"kind":kind,"source_key":kind,
                            "remote_address":f"192.0.2.{remote}","remote_port":port,"evidence":kind})
                topology.record_agent_topology(c,i,body,at)
        plan, info = attribution.plan(c,servers,clock(),clock()-timedelta(hours=1))
        assert plan == {"12":{"1:25":1.4}}, info
        assert info[12]["mapping_source"] == "auto"
