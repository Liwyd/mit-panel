"""The /superadmin/monitoring API: permissions, fleet, history, settings, cleanup."""

import json
from datetime import timedelta

import pytest

from backend.db import crud
from backend.services.monitoring import admin, alerts, rollup, store
from tests.mon_support import Agent, GB, events, insert_samples, rows, samples

SAFE_GET = [
    "fleet", "servers/1", "servers/1/insights", "history?server_ids=1&metrics=cpu&range=1h", "traffic",
    "processes/1", "events", "settings", "servers/1/config", "silences", "certs", "commands", "storage",
]


def make_server(db_session, clock, name, *, age_minutes=0):
    srv = crud.add_server(db_session, name)
    srv.created_at = clock().replace(tzinfo=None) - timedelta(minutes=age_minutes)
    db_session.commit()
    return srv


# --- permissions -----------------------------------------------------------------

@pytest.fixture()
def anonymous(mon):
    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.config import config

    client = TestClient(app, raise_server_exceptions=False)
    client.base = f"/{config.URLPATH}/superadmin/monitoring"
    return client


@pytest.mark.parametrize("path", SAFE_GET)
def test_every_read_needs_a_login(anonymous, server, path):
    assert anonymous.get(f"{anonymous.base}/{path}").status_code == 401


@pytest.mark.parametrize("method,path", [
    ("post", "events/1/ack"), ("put", "settings"), ("put", "servers/1/config"), ("post", "silences"),
    ("delete", "silences/1"), ("post", "servers/1/certs/renew"), ("post", "servers/1/certs/remove"),
    ("post", "servers/1/certs/ignore"), ("delete", "servers/1/certs/ignore"),
])
def test_every_write_needs_a_login(anonymous, server, method, path):
    assert getattr(anonymous, method)(f"{anonymous.base}/{path}").status_code == 401


@pytest.mark.parametrize("path", SAFE_GET)
def test_an_admin_who_is_not_the_superadmin_is_refused(api, server, path):
    from backend.app import app
    from backend.auth.auth import get_current_admin

    app.dependency_overrides[get_current_admin] = lambda: {"role": "admin", "username": "x"}
    resp = api.get(f"{api.base}/{path}")
    assert resp.status_code in (403, 500) and "generated_at" not in resp.text and "tables" not in resp.text


def test_an_admin_cannot_write_either(api, server):
    from backend.app import app
    from backend.auth.auth import get_current_admin

    app.dependency_overrides[get_current_admin] = lambda: {"role": "admin", "username": "x"}
    assert api.put(f"{api.base}/settings", json={"interval_s": 30}).status_code in (403, 500)
    assert api.post(f"{api.base}/servers/{server.id}/certs/renew", json={"domain": "a.com"}).status_code in (403, 500)
    assert store.settings()["interval_s"] == 10


# --- fleet -----------------------------------------------------------------------

def test_fleet_status_levels_and_stale_numbers_are_never_presented_as_live(api, db_session, clock):
    start = clock()
    online = make_server(db_session, clock, "online", age_minutes=60)
    stale = make_server(db_session, clock, "stale", age_minutes=60)
    gone = make_server(db_session, clock, "gone", age_minutes=60)
    fresh = make_server(db_session, clock, "fresh", age_minutes=1)          # never reported, brand new
    silent = make_server(db_session, clock, "silent", age_minutes=60)        # never reported, old

    clock.t = start - timedelta(minutes=30)
    Agent(clock, gone).send(cpu=33)
    clock.t = start - timedelta(minutes=5)
    Agent(clock, stale).send(cpu=44)
    clock.t = start
    Agent(clock, online).send(cpu=55, mem_avail=GB // 2)

    body = api.get(f"{api.base}/fleet").json()
    by_name = {s["name"]: s for s in body["servers"]}
    assert {n: s["status"] for n, s in by_name.items()} == {
        "online": "online", "stale": "stale", "gone": "offline", "fresh": "connecting", "silent": "offline"}

    assert by_name["online"]["severity"] == "ok" and by_name["online"]["latest"]["stale"] is False
    latest = by_name["online"]["latest"]
    assert latest["cpu"] == 55 and latest["cores"] == 2 and latest["mem_used_pct"] == 75.0
    assert latest["disk_pct"] == 40.0 and latest["load1"] == 0.5

    # the last values are still shown, but flagged, and the server is not "ok"
    assert by_name["stale"]["latest"]["cpu"] == 44 and by_name["stale"]["latest"]["stale"] is True
    assert by_name["stale"]["severity"] == "warning"
    assert by_name["gone"]["latest"]["cpu"] == 33 and by_name["gone"]["latest"]["stale"] is True
    assert by_name["gone"]["severity"] == "critical"
    assert by_name["fresh"]["latest"] is None and by_name["fresh"]["severity"] == "ok"
    assert by_name["silent"]["latest"] is None and by_name["silent"]["severity"] != "ok"

    s = body["summary"]
    assert (s["total"], s["online"], s["stale"], s["offline"], s["connecting"], s["no_data"]) == (5, 1, 1, 2, 1, 2)
    assert body["generated_at"] == store.iso(start)


def test_a_server_is_online_for_three_intervals(api, server, clock):
    agent = Agent(clock, server)
    agent.send()
    clock.advance(seconds=30)
    assert api.get(f"{api.base}/fleet").json()["servers"][0]["status"] == "online"
    clock.advance(seconds=1)
    assert api.get(f"{api.base}/fleet").json()["servers"][0]["status"] == "stale"
    clock.advance(minutes=10)
    assert api.get(f"{api.base}/fleet").json()["servers"][0]["status"] == "offline"


def test_fleet_carries_alerts_certs_services_and_the_summary_counts(api, server, clock):
    agent = Agent(clock, server)
    agent.send(certs=[{"domain": "a.com", "path": "/a", "not_after": store.iso(clock() + timedelta(days=3))}],
               services=[{"name": "nginx.service", "active": "failed"}, {"name": "x.service", "active": "active"}])
    agent.tick(oom_inc=2)
    body = api.get(f"{api.base}/fleet").json()
    s = body["servers"][0]
    assert s["severity"] == "critical" and s["services_bad"] == 1 and s["certs_min_days"] == pytest.approx(3, abs=0.1)
    assert {a["kind"] for a in s["alerts"]} >= {"oom_kill", "cert_expiry", "service_failed"}
    assert all(a["title"] for a in s["alerts"])
    sm = body["summary"]
    assert sm["critical"] == 1 and sm["oom_24h"] == 2 and sm["unhealthy_services"] == 1 and sm["certs_expiring"] == 1
    assert sm["alerts"] == 3


def test_a_fleet_with_no_servers_is_empty_not_an_error(api):
    body = api.get(f"{api.base}/fleet").json()
    assert body["servers"] == [] and body["summary"]["total"] == 0


def test_server_detail_has_the_latest_state_certs_config_and_events(api, server, clock):
    agent = Agent(clock, server)
    agent.send(static={"hostname": "web-1"}, top={"processes": [{"name": "xray", "cpu_pct": 5, "rss": 9}]},
               docker={"available": True, "containers": [{"name": "xray", "state": "running"}]},
               certs=[{"domain": "a.com", "path": "/a", "not_after": "2030-01-01T00:00:00Z", "renewable": True}])
    agent.tick(oom_inc=1)
    body = api.get(f"{api.base}/servers/{server.id}").json()
    assert body["name"] == "web-1" and body["status"] == "online"
    assert body["static"]["hostname"] == "web-1" and body["top"]["processes"][0]["name"] == "xray"
    assert body["docker"]["containers"][0]["name"] == "xray"
    assert body["certs"][0]["domain"] == "a.com" and body["certs"][0]["renewable"] is True
    assert body["certs"][0]["days_left"] > 365
    assert body["agent"]["version"] == "2.0.0" and "reboot" in body["agent"]["capabilities"]
    assert [e["kind"] for e in body["events"]] == ["oom_kill"]
    assert body["config"]["services"] == [] and body["sample"]["cpu"] == 10.0
    assert api.get(f"{api.base}/servers/999").status_code == 404


# --- history ---------------------------------------------------------------------

def put_rollups(server_id, res, start, count, metric="cpu", **cols):
    with store.connect() as conn:
        for i in range(count):
            ts = store.iso(start + timedelta(seconds=res * i))
            v = cols["avg"](i) if callable(cols.get("avg")) else cols.get("avg", 10.0)
            conn.execute("INSERT OR REPLACE INTO mon_rollup VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (server_id, res, ts, metric, v, cols.get("min", v), cols.get("max", v), cols.get("n", 6)))
        conn.commit()


def history(api, server_ids, metrics, range_):
    return api.get(f"{api.base}/history", params={"server_ids": server_ids, "metrics": metrics, "range": range_})


@pytest.mark.parametrize("range_,source,res", [
    ("1h", "raw", 10), ("6h", "raw", 10), ("24h", "rollup", 60), ("7d", "rollup", 300),
    ("30d", "rollup", 3600), ("90d", "rollup", 3600),
])
def test_the_resolution_is_chosen_from_the_range(api, server, clock, range_, source, res):
    insert_samples(server.id, clock() - timedelta(minutes=30), 60, step=10, cpu=11.0)
    for r in (60, 300, 3600):
        put_rollups(server.id, r, clock() - timedelta(hours=1), 3)
    body = history(api, str(server.id), "cpu", range_).json()
    assert body["source"] == source and body["res"] == res and body["range"] == range_
    (series,) = body["series"]
    assert series["server_id"] == server.id and series["metric"] == "cpu" and series["points"]
    ts, avg, lo, hi = series["points"][0]
    assert ts.endswith("Z") and avg == lo == hi


def test_missing_data_is_a_gap_never_a_zero(api, server, clock):
    start = clock() - timedelta(hours=2)
    put_rollups(server.id, 60, start, 5)
    put_rollups(server.id, 60, start + timedelta(minutes=30), 5)
    with store.connect() as conn:                    # a bucket row that holds no samples
        conn.execute("INSERT INTO mon_rollup VALUES (?, 60, ?, 'cpu', 0, 0, 0, 0)",
                     (server.id, store.iso(start + timedelta(minutes=10))))
        conn.commit()
    points = history(api, str(server.id), "cpu", "24h").json()["series"][0]["points"]
    stamps = [p[0] for p in points]
    assert len(points) == 10 and store.iso(start + timedelta(minutes=10)) not in stamps
    assert history(api, str(server.id), "load1", "24h").json()["series"][0]["points"] == []


def test_raw_history_is_downsampled_to_at_most_2000_points_keeping_the_peak(api, server, clock):
    insert_samples(server.id, clock() - timedelta(hours=6), 2150, step=10,
                   cpu=lambda i: 99.0 if i == 1000 else 10.0)
    body = history(api, str(server.id), "cpu", "6h").json()
    points = body["series"][0]["points"]
    assert 1000 < len(points) <= 2000 and body["res"] == 20
    assert max(p[3] for p in points) == 99.0         # the spike survives in max
    assert max(p[1] for p in points) < 99.0          # while avg is smoothed


def test_rollup_history_is_downsampled_too(api, server, clock):
    put_rollups(server.id, 300, clock() - timedelta(days=7), 2016, avg=lambda i: i % 7)
    body = history(api, str(server.id), "cpu", "7d").json()
    assert len(body["series"][0]["points"]) <= 2000 and body["res"] == 600


def test_summed_metrics_add_when_buckets_are_merged(api, server, clock):
    put_rollups(server.id, 300, clock() - timedelta(days=7), 2016, metric="net_rx_bytes", avg=100.0, min=1, max=9)
    points = history(api, str(server.id), "net_rx_bytes", "7d").json()["series"][0]["points"]
    assert points[0][1] == 200.0 and points[0][2] == 1 and points[0][3] == 9


def test_history_limits_and_validation(api, server):
    assert history(api, "1", "cpu,mem_avail,load1,net_rx_bps,net_tx_bps,cpu_steal,cpu_iowait,swap_used", "1h").status_code == 200
    assert history(api, "1", "cpu,mem_avail,load1,net_rx_bps,net_tx_bps,cpu_steal,cpu_iowait,swap_used,tcp_estab", "1h").status_code == 400
    assert history(api, "1,2,3", "cpu,load1,mem_avail", "1h").status_code == 400          # 9 series
    assert history(api, ",".join(str(i) for i in range(1, 10)), "cpu", "1h").status_code == 400
    assert history(api, "1", "not_a_metric", "1h").status_code == 400
    assert history(api, "1", "cpu", "2h").status_code == 400
    assert history(api, "x", "cpu", "1h").status_code == 400
    assert history(api, "1", "cpu; DROP TABLE mon_samples", "1h").status_code == 400
    assert api.get(f"{api.base}/history", params={"metrics": "cpu"}).status_code == 422


def test_derived_metrics_work_on_raw_data(api, server, clock):
    insert_samples(server.id, clock() - timedelta(minutes=5), 3, mem_total=1000, mem_avail=250,
                   disk_total=100, disk_used=40)
    mem = history(api, str(server.id), "mem_used_pct,disk_used_pct", "1h").json()["series"]
    assert mem[0]["points"][0][1] == 75.0 and mem[1]["points"][0][1] == 40.0


# --- traffic ---------------------------------------------------------------------

def test_traffic_is_the_sum_of_every_sample_with_none_counted_twice(api, server, clock):
    clock.t = clock().replace(hour=8, minute=0, second=0)
    insert_samples(server.id, clock() - timedelta(hours=26), 26 * 360, step=10, net_rx_bytes=100, net_tx_bytes=10)
    with store.connect() as conn:
        rollup.roll_up(conn, clock())
    body = api.get(f"{api.base}/traffic", params={"range": "7d", "server_ids": str(server.id)}).json()
    (srv,) = body["servers"]
    assert {d["day"]: d["rx"] for d in srv["days"]} == {"2026-12-11": 648_000, "2026-12-12": 288_000}
    assert srv["rx_total"] == 936_000 and srv["tx_total"] == 93_600
    assert body["tz"] == "UTC"


def test_traffic_defaults_to_every_server_and_validates_the_range(api, server, db_session, clock):
    other = crud.add_server(db_session, "web-2")
    body = api.get(f"{api.base}/traffic", params={"range": "24h"}).json()
    assert {s["server_id"] for s in body["servers"]} == {server.id, other.id}
    assert api.get(f"{api.base}/traffic", params={"range": "90d"}).status_code == 400


# --- processes -------------------------------------------------------------------

def test_processes_are_aggregated_over_the_range(api, server, clock):
    agent = Agent(clock, server)
    for cpu, rss in ((10.0, 100), (30.0, 300), (20.0, 200)):
        agent.tick(top={"processes": [{"name": "xray", "cpu_pct": cpu, "rss": rss},
                                      {"name": "nginx", "cpu_pct": 1.0, "rss": 5}]})
    body = api.get(f"{api.base}/processes/{server.id}", params={"range": "24h"}).json()
    top = body["processes"][0]
    assert top["name"] == "xray" and top["avg_cpu"] == 20.0 and top["max_cpu"] == 30.0 and top["max_rss"] == 300
    assert api.get(f"{api.base}/processes/{server.id}", params={"range": "30d"}).status_code == 400
    assert api.get(f"{api.base}/processes/999").status_code == 404


# --- events ----------------------------------------------------------------------

def test_events_can_be_filtered_and_acknowledged(api, server, clock):
    agent = Agent(clock, server)
    agent.send(certs=[{"domain": "a.com", "path": "/a", "not_after": store.iso(clock() + timedelta(days=10))}])
    agent.tick(oom_inc=1)
    agent.boot = "b2"
    agent.tick()
    get = lambda **p: api.get(f"{api.base}/events", params=p).json()["events"]
    assert {e["kind"] for e in get()} == {"cert_expiry", "oom_kill", "reboot_detected"}
    assert [e["kind"] for e in get(severity="critical")] == ["oom_kill"]
    assert [e["kind"] for e in get(kind="cert_expiry")] == ["cert_expiry"]
    assert {e["kind"] for e in get(status="active")} == {"cert_expiry", "oom_kill"}
    assert [e["kind"] for e in get(status="resolved")] == ["reboot_detected"]
    assert len(get(limit=1)) == 1 and get(server_id=999) == []
    assert get(**{"from": store.iso(clock() + timedelta(hours=1))}) == []
    assert api.get(f"{api.base}/events", params={"severity": "bad"}).status_code == 422
    assert api.get(f"{api.base}/events", params={"from": "yesterday"}).status_code == 400

    oom = get(kind="oom_kill")[0]
    assert oom["acked_at"] is None and oom["detail"]["count"] == 1
    acked = api.post(f"{api.base}/events/{oom['id']}/ack").json()
    assert acked["acked_by"] == "root" and acked["acked_at"]
    again = api.post(f"{api.base}/events/{oom['id']}/ack").json()
    assert again["acked_at"] == acked["acked_at"]
    assert api.post(f"{api.base}/events/9999/ack").status_code == 404


# --- settings and config -----------------------------------------------------------

def test_settings_are_defaults_until_changed_and_merge_partial_changes(api):
    base = api.get(f"{api.base}/settings").json()
    assert base["interval_s"] == 10 and base["rules"]["cpu_high"]["warn_pct"] == 80
    assert base["notify"]["severities"] == ["warning", "critical"] and base["retention"]["raw_hours"] == 48
    resp = api.put(f"{api.base}/settings", json={"rules": {"cpu_high": {"warn_pct": 70}}, "notify": {"cooldown_min": 10}})
    assert resp.status_code == 200
    now = api.get(f"{api.base}/settings").json()
    assert now["rules"]["cpu_high"]["warn_pct"] == 70 and now["rules"]["cpu_high"]["crit_pct"] == 90
    assert now["notify"]["cooldown_min"] == 10 and now["notify"]["enabled"] is True
    assert now["rules"]["disk_full"] == base["rules"]["disk_full"]


@pytest.mark.parametrize("bad", [
    {"interval_s": 1}, {"interval_s": "fast"}, {"notify": {"severities": ["fatal"]}}, {"rules": {"nope": {"x": 1}}},
    {"rules": {"cpu_high": {"warn_pct": -5}}}, {"rules": {"cpu_high": {"made_up": 1}}}, {"retention": {"raw_hours": 1}},
    {"surprise": 1}, {"rules": {"cpu_high": {"enabled": "yes"}}},
])
def test_invalid_settings_are_rejected_and_change_nothing(api, bad):
    assert api.put(f"{api.base}/settings", json=bad).status_code == 422
    assert api.get(f"{api.base}/settings").json()["interval_s"] == 10


def test_changing_the_interval_changes_what_agents_are_told(api, server, clock):
    agent = Agent(clock, server)
    before = agent.send()["config"]
    api.put(f"{api.base}/settings", json={"interval_s": 30, "top_interval_s": 120})
    after = agent.tick()["config"]
    assert after["interval_s"] == 30 and after["top_interval_s"] == 120 and after["version"] > before["version"]
    api.put(f"{api.base}/settings", json={"notify": {"enabled": False}})
    assert agent.tick()["config"]["version"] == after["version"]      # not an agent setting


def test_server_config_round_trip_and_the_agent_sees_it(api, server, clock):
    agent = Agent(clock, server)
    v0 = agent.send()["config"]["version"]
    body = {
        "role": "marzban-node", "location": "Frankfurt",
        "services": ["nginx.service", "docker.service"],
        "checks": [{"id": "xray-443", "type": "tcp", "target": "127.0.0.1:443", "timeout_ms": 2000},
                   {"id": "panel", "type": "http", "target": "http://127.0.0.1:8000/", "timeout_ms": 3000}],
        "cert_paths": ["/etc/ssl/custom/fullchain.pem"],
        "ifaces": ["eth0"], "overrides": {"cpu_high": {"warn_pct": 85}}, "marzban_node_ids": ["1:4", "7"],
    }
    assert api.put(f"{api.base}/servers/{server.id}/config", json=body).status_code == 200
    got = api.get(f"{api.base}/servers/{server.id}/config").json()
    assert got["role"] == "marzban-node" and got["services"] == body["services"] and got["ifaces"] == ["eth0"]
    assert got["overrides"] == {"cpu_high": {"warn_pct": 85}} and got["marzban_node_ids"] == ["1:4", "7"]
    sent = agent.tick()["config"]
    assert sent["services"] == body["services"] and sent["checks"] == body["checks"]
    assert sent["cert_paths"] == body["cert_paths"] and sent["version"] > v0
    assert sent["topology_v3"] is True

    again = api.put(f"{api.base}/servers/{server.id}/config", json={"role": "web"})   # a partial change
    assert again.json()["services"] == body["services"] and again.json()["role"] == "web"
    assert agent.tick()["config"]["version"] == sent["version"]      # role is not the agent's business
    api.put(f"{api.base}/servers/{server.id}/config", json={"services": ["a.service"]})
    assert agent.tick()["config"]["version"] > sent["version"]


@pytest.mark.parametrize("bad", [
    {"services": ["nginx; rm -rf /"]}, {"services": ["a b"]}, {"cert_paths": ["relative/path.pem"]},
    {"cert_paths": ["/etc/../etc/shadow"]}, {"cert_paths": ["/a b"]},
    {"checks": [{"id": "x", "type": "tcp", "target": "no-port"}]},
    {"checks": [{"id": "x", "type": "tcp", "target": "h:99999"}]},
    {"checks": [{"id": "x", "type": "http", "target": "ftp://h/"}]},
    {"checks": [{"id": "bad id", "type": "http", "target": "http://h/"}]},
    {"checks": [{"id": "x", "type": "exec", "target": "id"}]},
    {"ifaces": ["eth0; x"]}, {"marzban_node_ids": ["abc"]}, {"overrides": {"cpu_high": {"warn_pct": "x"}}},
    {"unknown": 1}, {"services": [f"s{i}" for i in range(51)]},
])
def test_config_values_the_agent_will_use_are_validated(api, server, bad):
    assert api.put(f"{api.base}/servers/{server.id}/config", json=bad).status_code == 422
    assert api.get(f"{api.base}/servers/{server.id}/config").json()["services"] == []


def test_config_of_an_unknown_server_is_a_404(api):
    assert api.get(f"{api.base}/servers/9/config").status_code == 404
    assert api.put(f"{api.base}/servers/9/config", json={"role": "x"}).status_code == 404


# --- silences ----------------------------------------------------------------------

def test_silences_can_be_created_listed_and_removed(api, server):
    made = api.post(f"{api.base}/silences", json={"server_id": server.id, "kind": "cpu_high", "minutes": 30,
                                                   "reason": "deploy"}).json()
    assert made["created_by"] == "root" and made["kind"] == "cpu_high" and made["reason"] == "deploy"
    listed = api.get(f"{api.base}/silences").json()["silences"]
    assert [s["id"] for s in listed] == [made["id"]]
    assert api.delete(f"{api.base}/silences/{made['id']}").status_code == 200
    assert api.get(f"{api.base}/silences").json()["silences"] == []
    assert api.delete(f"{api.base}/silences/{made['id']}").status_code == 404


def test_silence_validation(api, server):
    assert api.post(f"{api.base}/silences", json={"kind": "made_up"}).status_code == 422
    assert api.post(f"{api.base}/silences", json={"minutes": 0}).status_code == 422
    assert api.post(f"{api.base}/silences", json={"minutes": 10_000_000}).status_code == 422
    assert api.post(f"{api.base}/silences", json={"server_id": 999}).status_code == 404
    assert api.post(f"{api.base}/silences", json={}).status_code == 200      # everything, for an hour


def test_expired_silences_are_not_listed(api, clock):
    api.post(f"{api.base}/silences", json={"minutes": 5})
    clock.advance(minutes=6)
    assert api.get(f"{api.base}/silences").json()["silences"] == []


# --- certs, storage, insights -----------------------------------------------------------

def test_the_certificate_list_spans_every_server(api, server, db_session, clock):
    other = crud.add_server(db_session, "web-2")
    Agent(clock, server).send(certs=[{"domain": "b.com", "path": "/b", "not_after": "2027-06-01T00:00:00Z"}])
    Agent(clock, other).send(certs=[{"domain": "a.com", "path": "/a", "not_after": "2027-01-01T00:00:00Z",
                                     "renewable": True}])
    certs = api.get(f"{api.base}/certs").json()["certs"]
    assert [(c["domain"], c["server_name"]) for c in certs] == [("a.com", "web-2"), ("b.com", "web-1")]
    assert certs[0]["days_left"] == pytest.approx(19.7, abs=0.5) and certs[0]["renewable"] is True


def test_storage_reports_counts_and_sizes(api, server, clock):
    Agent(clock, server).run(60)
    body = api.get(f"{api.base}/storage").json()
    tables = {t["table"]: t for t in body["tables"]}
    assert tables["mon_samples"]["rows"] == 6 and tables["mon_state"]["rows"] == 1
    assert tables["mon_samples"]["bytes"] is None or tables["mon_samples"]["bytes"] > 0
    assert body["retention"]["raw_hours"] == 48 and body["db_bytes"] > 0
    assert set(body["rollup_watermarks"]) == {"60", "300", "3600"}


def test_insights_say_so_when_there_is_too_little_data(api, server, clock):
    put_rollups(server.id, 60, clock() - timedelta(hours=3), 180)            # 3 of 24 hours
    body = api.get(f"{api.base}/servers/{server.id}/insights").json()
    assert body["insufficient"] is True and body["coverage"] < 0.5
    assert [i["kind"] for i in body["insights"]] == ["insufficient_data"]
    assert api.get(f"{api.base}/servers/{server.id}/insights", params={"window": "1y"}).status_code == 422


def day_of(server, clock, metric, fn, res=60, n=6):
    count = 86400 // res
    with store.connect() as conn:
        for i in range(count):
            avg, lo, hi = fn(i)
            conn.execute("INSERT OR REPLACE INTO mon_rollup VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (server.id, res, store.iso(clock() - timedelta(seconds=res * (count - i))), metric, avg, lo, hi, n))
        conn.commit()


def insight_kinds(api, server):
    body = api.get(f"{api.base}/servers/{server.id}/insights").json()
    assert body["insufficient"] is False
    for item in body["insights"]:
        assert set(item) == {"kind", "severity", "title_fa", "detail_fa", "evidence", "window"}
        assert item["severity"] in ("info", "warning") and item["evidence"] and item["window"] == "24h"
        assert all(set(e) == {"label", "value"} for e in item["evidence"])
    return {i["kind"]: i for i in body["insights"]}


def test_a_brief_cpu_spike_is_reported_as_not_sustained(api, server, clock):
    day_of(server, clock, "cpu", lambda i: (20, 10, 95) if i % 300 == 0 else (20, 10, 30))
    found = insight_kinds(api, server)
    assert "cpu_spike_not_sustained" in found and found["cpu_spike_not_sustained"]["severity"] == "info"
    assert "cpu_sustained_high" not in found and "needs_more_cpu" not in found


def test_more_cpu_is_only_suggested_with_corroborating_evidence(api, server, clock):
    day_of(server, clock, "cpu", lambda i: (92, 80, 99) if i < 700 else (30, 20, 40))
    found = insight_kinds(api, server)
    assert "cpu_sustained_high" in found and "needs_more_cpu" not in found       # CPU alone is not proof
    day_of(server, clock, "psi_cpu10", lambda i: (12, 5, 30))
    found = insight_kinds(api, server)
    assert "needs_more_cpu" in found
    assert any(e["label"].startswith("میانگین فشار CPU") for e in found["needs_more_cpu"]["evidence"])


def test_pressure_with_idle_cpu_and_idle_swap_and_ram(api, server, clock):
    day_of(server, clock, "cpu", lambda i: (30, 20, 40))
    day_of(server, clock, "psi_cpu10", lambda i: (20, 10, 40))
    day_of(server, clock, "cpu_steal", lambda i: (6, 2, 10))
    day_of(server, clock, "swap_used", lambda i: (300 * 1024 ** 2, 300 * 1024 ** 2, 300 * 1024 ** 2))
    day_of(server, clock, "swapin_ps", lambda i: (0, 0, 0))
    day_of(server, clock, "swapout_ps", lambda i: (0, 0, 0))
    found = insight_kinds(api, server)
    assert "pressure_with_idle_cpu" in found and "steal" in found["pressure_with_idle_cpu"]["detail_fa"]
    assert "swap_used_idle" in found and "needs_more_ram" not in found


def test_memory_that_is_short_with_pressure_oom_and_a_disk_filling_up(api, server, clock):
    day_of(server, clock, "mem_used_pct", lambda i: (96, 94, 99))
    day_of(server, clock, "psi_mem10", lambda i: (1, 0, 2) if i < 480 else (9, 5, 20))
    day_of(server, clock, "disk_used_pct", lambda i: (60 + 10 * i / 1440, 60, 70))
    with store.connect() as conn:
        alerts.record_one_off(conn, server.id, "oom_kill", "critical", {"count": 2}, clock() - timedelta(hours=2))
        conn.commit()
    found = insight_kinds(api, server)
    assert "needs_more_ram" in found and "oom_recent" in found and "memory_pressure_rising" in found
    assert found["disk_growth_eta"]["severity"] == "warning"
    assert any("روز" in e["value"] for e in found["disk_growth_eta"]["evidence"])


def test_incident_history_becomes_insights(api, server, clock):
    day_of(server, clock, "cpu", lambda i: (20, 10, 30))
    with store.connect() as conn:
        t = clock() - timedelta(hours=5)
        alerts.record_one_off(conn, server.id, "container_restart", "warning", {}, t, key="xray")
        conn.execute("INSERT INTO mon_events (server_id, kind, key, severity, title, started_at, updated_at, resolved_at)"
                     " VALUES (?, 'service_failed', 'nginx.service', 'critical', 't', ?, ?, ?)",
                     (server.id, store.iso(t), store.iso(t), store.iso(t + timedelta(minutes=12))))
        for hours in (6, 4, 2):
            alerts.record_one_off(conn, server.id, "net_errors", "warning", {}, clock() - timedelta(hours=hours))
        conn.commit()
    found = insight_kinds(api, server)
    assert "container_restart_loop" in found and "recurring_net_errors" in found
    assert found["service_recovered"]["title_fa"].endswith("دوباره برگشت") and "12" in str(found["service_recovered"]["evidence"])


# --- cleanup and schema ----------------------------------------------------------------------

def test_deleting_a_server_deletes_its_monitoring_data_and_only_its_own(api, server, db_session, clock):
    other = crud.add_server(db_session, "web-2")
    for srv in (server, other):
        agent = Agent(clock, srv)
        agent.send(certs=[{"domain": f"{srv.name}.com", "path": "/p", "not_after": "2030-01-01T00:00:00Z"}],
                   top={"processes": [{"name": "xray", "cpu_pct": 1, "rss": 1}]})
        agent.tick(oom_inc=1)
        with store.connect() as conn:
            conn.execute("INSERT INTO mon_rollup VALUES (?, 60, '2026-12-12T07:00:00Z', 'cpu', 1, 1, 1, 1)", (srv.id,))
            conn.execute("INSERT INTO mon_commands (server_id, type, requested_at) VALUES (?, 'reboot', '2026-12-12T07:00:00Z')", (srv.id,))
            conn.execute("INSERT INTO mon_silences (server_id, starts_at, ends_at) VALUES (?, 'a', 'b')", (srv.id,))
            conn.execute("INSERT INTO mon_cert_ignores (server_id, domain, ignored_at) VALUES (?, 'a.com', 'x')", (srv.id,))
            conn.commit()
    with store.connect() as conn:
        admin.put_config(conn, server.id, admin.ConfigIn(role="x", marzban_node_ids=["1:1"]))
        conn.execute("INSERT INTO mon_nodes VALUES (1, 1, 'n', 'connected', NULL, ?, 'x')", (server.id,))
        conn.commit()

    assert api.delete(f"{api.root}/superadmin/servers/{server.id}").status_code == 200
    for table in ("mon_samples", "mon_rollup", "mon_proc_samples", "mon_events", "mon_certs", "mon_commands",
                  "mon_state", "mon_config", "mon_silences", "mon_cert_ignores"):
        assert rows(table, "server_id = ?", (server.id,)) == [], table
        if table != "mon_config":                       # only the first server had a config
            assert rows(table, "server_id = ?", (other.id,)), table
    assert rows("mon_nodes")[0]["server_id"] is None       # the node itself is still there
    assert api.delete(f"{api.root}/superadmin/servers/{server.id}").status_code == 404


def test_init_db_is_idempotent_and_keeps_existing_data(ledger):
    with store.connect() as conn:
        conn.execute("INSERT INTO mon_samples (server_id, ts, cpu) VALUES (1, '2026-12-12T08:00:00Z', 5)")
        conn.execute("INSERT INTO mon_state (server_id, boot_id) VALUES (1, 'b')")
        conn.execute("INSERT INTO mon_events (server_id, kind, key, severity, title, started_at, updated_at)"
                     " VALUES (1, 'cpu_high', '', 'warning', 't', 'a', 'a')")
        conn.commit()
    for _ in range(2):
        ledger.init_db()
    assert [r["cpu"] for r in rows("mon_samples")] == [5.0] and rows("mon_state")[0]["boot_id"] == "b"
    with store.connect() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert {"ix_mon_samples_ts", "ux_mon_events_open", "ix_mon_rollup_res_ts"} <= names
        # the one-open-incident rule is enforced by the database as well
        with pytest.raises(Exception):
            conn.execute("INSERT INTO mon_events (server_id, kind, key, severity, title, started_at, updated_at)"
                         " VALUES (1, 'cpu_high', '', 'warning', 't', 'b', 'b')")


def test_init_db_adds_the_monitoring_tables_to_an_existing_database(ledger):
    with store.connect() as conn:
        for table in ("mon_samples", "mon_rollup", "mon_state", "mon_events", "mon_certs", "mon_commands",
                      "mon_config", "mon_silences", "mon_nodes", "mon_proc_samples", "mon_rollup_state",
                      "mon_cert_ignores"):
            conn.execute(f"DROP TABLE {table}")
        conn.commit()
    ledger.init_db()
    with store.connect() as conn:
        for table in ("mon_samples", "mon_rollup", "mon_state", "mon_events", "mon_certs", "mon_commands",
                      "mon_config", "mon_silences", "mon_nodes", "mon_proc_samples", "mon_rollup_state",
                      "mon_cert_ignores"):
            conn.execute(f"SELECT COUNT(*) FROM {table}")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(mon_samples)")}
    assert {"cpu", "psi_cpu10", "net_rx_bytes", "tcp_retrans_pct", "procs_blocked", "oom_kills"} <= cols


# --- settings helper ----------------------------------------------------------------------------

def test_partial_saved_settings_get_the_defaults_for_the_rest():
    from backend.utils import settings_store

    merged = settings_store.merge_monitoring({"rules": {"cpu_high": {"warn_pct": 70, "bogus": 1}},
                                              "interval_s": "fast", "extra": True, "notify": {"enabled": False}})
    assert merged["rules"]["cpu_high"]["warn_pct"] == 70 and merged["rules"]["cpu_high"]["crit_pct"] == 90
    assert "bogus" not in merged["rules"]["cpu_high"] and "extra" not in merged
    assert merged["interval_s"] == 10                       # wrong type: the default
    assert merged["notify"] == {**settings_store.MONITORING_DEFAULTS["notify"], "enabled": False}
    assert settings_store.merge_monitoring(None) == settings_store.MONITORING_DEFAULTS
    assert settings_store.merge_monitoring("garbage") == settings_store.MONITORING_DEFAULTS


def test_saving_settings_never_changes_the_shared_defaults(mon):
    from backend.utils import settings_store

    settings_store.update_monitoring_settings({"rules": {"cpu_high": {"warn_pct": 51}}})
    assert settings_store.MONITORING_DEFAULTS["rules"]["cpu_high"]["warn_pct"] == 80
    assert settings_store.DEFAULTS["monitoring"]["rules"]["cpu_high"]["warn_pct"] == 80
    saved = json.load(open(settings_store.SETTINGS_PATH))
    assert saved["monitoring"]["rules"]["cpu_high"]["warn_pct"] == 51


# --- the legacy status and the background passes ---------------------------------------------

def test_the_legacy_server_status_still_works_and_follows_a_slower_interval(mon, server, db_session):
    from datetime import datetime

    from backend.utils import settings_store
    from backend.utils.servers import server_status

    server.last_seen_at = datetime.utcnow() - timedelta(seconds=40)
    assert server_status(server) == "disconnected"
    settings_store.update_monitoring_settings({"interval_s": 30})
    assert server_status(server) == "connected"
    server.last_seen_at = datetime.utcnow() - timedelta(seconds=100)
    assert server_status(server) == "disconnected"


def test_the_background_passes_run_end_to_end(mon, server, clock):
    from backend.services.monitoring import runner

    agent = Agent(clock, server)
    agent.run(180)
    clock.advance(minutes=2)
    assert runner.rollup_once()[60] > 0
    assert "statements" in runner.prune_once()
    runner.fleet_once()
    assert [e["kind"] for e in events(server.id)] == ["agent_offline"]


def test_marzban_nodes_are_read_at_most_once_a_minute(mon, marzban_panel, clock, monkeypatch):
    import asyncio

    from backend.services.marzban import api as marzban_api
    from backend.services.monitoring import nodes

    calls = []

    class FakeAPI:
        def __init__(self, url, username, password):
            calls.append(url)

        async def get_nodes_status(self):
            return [{"id": 3, "name": "de-1", "status": "error", "message": "timeout"}]

    monkeypatch.setattr(marzban_api, "APIService", FakeAPI)
    now = [1000.0]
    monkeypatch.setattr(store, "monotonic", lambda: now[0])
    assert asyncio.run(nodes.poll()) == 1
    now[0] += 30
    assert asyncio.run(nodes.poll()) == 0 and len(calls) == 1
    now[0] += 31
    clock.advance(minutes=4)
    assert asyncio.run(nodes.poll()) == 1
    assert rows("mon_nodes")[0]["status"] == "error"
    assert events(0, "node_down")[0]["severity"] == "critical"


def test_an_unreachable_marzban_panel_changes_nothing(mon, marzban_panel, clock, monkeypatch):
    import asyncio

    from backend.services.marzban import api as marzban_api
    from backend.services.monitoring import nodes

    class Broken:
        def __init__(self, **kw):
            pass

        async def get_nodes_status(self):
            raise RuntimeError("down")

    monkeypatch.setattr(marzban_api, "APIService", Broken)
    assert asyncio.run(nodes.poll()) == 0
    assert rows("mon_nodes") == [] and events(0) == []
