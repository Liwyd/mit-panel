"""Heartbeat ingestion: auth, v1 compatibility, v2 samples, rates, clamping."""

import json
from datetime import timedelta

import pytest

from backend.config import config
from backend.db import crud
from backend.services.monitoring import ingest, store
from tests.mon_support import Agent, GB, rows, samples, state

URL = f"/{config.URLPATH}/agent/heartbeat"
V1 = {"cpu_percent": 12.5, "cpu_cores": 2, "ram_used": 1_000, "ram_total": 2_000, "swap_used": 0,
      "swap_total": 100, "disk_used": 1_000, "disk_total": 2_000}


@pytest.fixture()
def http(mon):
    from fastapi.testclient import TestClient

    from backend.app import app

    return TestClient(app, raise_server_exceptions=False)


def beat_http(http, server, body=None, *, token=None, **kw):
    headers = {"X-Agent-Token": token or server.token}
    if isinstance(body, (bytes, str)):
        return http.post(URL, content=body, headers={**headers, "Content-Type": "application/json"}, **kw)
    return http.post(URL, json=body, headers=headers, **kw)


# --- authentication ------------------------------------------------------

def test_a_wrong_token_is_a_401_and_writes_nothing(http, server):
    assert beat_http(http, server, V1, token="nope").status_code == 401
    assert samples(server.id) == []


def test_a_missing_token_is_refused(http, server):
    assert http.post(URL, json=V1).status_code in (401, 422)
    assert samples(server.id) == []


# --- v1 compatibility ----------------------------------------------------

def test_a_v1_heartbeat_is_stored_with_only_its_own_fields(http, server, db_session, clock):
    resp = beat_http(http, server, V1)
    assert resp.status_code == 200 and resp.json() == {"reboot": False}
    (row,) = samples(server.id)
    assert row["cpu"] == 12.5 and row["mem_total"] == 2_000 and row["mem_avail"] == 1_000
    assert row["swap_total"] == 100 and row["disk_total"] == 2_000 and row["disk_avail"] == 1_000
    # everything v1 doesn't know stays unknown, not zero
    assert row["load1"] is None and row["net_rx_bps"] is None and row["psi_cpu10"] is None
    db_session.expire_all()
    legacy = crud.get_server_by_id(db_session, server.id)
    assert legacy.cpu_percent == 12.5 and legacy.ram_total == 2_000 and legacy.last_seen_at is not None


def test_an_invalid_v1_body_is_a_422(http, server):
    assert beat_http(http, server, {"cpu_percent": 5}).status_code == 422
    assert beat_http(http, server, b"not json").status_code == 422
    assert beat_http(http, server, [1, 2]).status_code == 422
    assert samples(server.id) == []


# --- v2 ------------------------------------------------------------------

def test_a_v2_heartbeat_stores_a_sample_the_state_and_answers_with_config(http, server, clock, db_session):
    agent = Agent(clock, server)
    resp = beat_http(http, server, agent.payload(cpu=23.5, mem_avail=GB // 2, psi_cpu60=3.0))
    assert resp.status_code == 200
    body = resp.json()
    assert body["reboot"] is False and body["commands"] == []
    assert body["config"]["interval_s"] == 10 and body["config"]["services"] == []
    (row,) = samples(server.id)
    assert row["cpu"] == 23.5 and row["mem_avail"] == GB // 2 and row["psi_cpu60"] == 3.0
    assert row["disk_total"] == 100 * GB and row["inode_pct"] == 10.0 and row["conntrack_pct"] == 10.0
    assert row["tcp_estab"] == 50 and row["load1"] == 0.5
    # the first beat has nothing to compute a rate against
    assert row["net_rx_bps"] is None and row["swapin_ps"] is None
    st = state(server.id)
    assert st["boot_id"] == "boot-1" and st["seq"] == 1 and st["agent_version"] == "2.0.0"
    assert "reboot" in json.loads(st["capabilities"])
    db_session.expire_all()
    legacy = crud.get_server_by_id(db_session, server.id)
    assert legacy.cpu_percent == 23.5 and legacy.cpu_cores == 2 and legacy.disk_total == 100 * GB


def test_rates_come_from_counter_deltas(mon, server, clock):
    agent = Agent(clock, server)
    agent.send()
    agent.tick(rx_rate=2000, tx_rate=500, swap_rate=40, io_rate=3000, retrans_pct=2.0, err_rate=3, drop_rate=1)
    row = samples(server.id)[-1]
    assert row["net_rx_bps"] == 2000 and row["net_tx_bps"] == 500
    assert row["net_rx_bytes"] == 20_000 and row["net_tx_bytes"] == 5_000
    assert row["swapin_ps"] == 20 and row["swapout_ps"] == 20
    assert row["disk_read_bps"] == 3000 and row["disk_write_bps"] == 3000
    assert row["tcp_retrans_pct"] == 2.0
    assert row["net_errs"] == 3 and row["net_drops"] == 1


def test_a_counter_reset_gives_null_rates_not_a_spike(mon, server, clock):
    agent = Agent(clock, server)
    agent.send()
    agent.tick()
    assert samples(server.id)[-1]["net_rx_bps"] is not None
    agent.rx = agent.tx = 5          # the interface counters restarted
    agent.tick(rx_rate=0, tx_rate=0)
    row = samples(server.id)[-1]
    assert row["net_rx_bps"] is None and row["net_rx_bytes"] is None
    agent.tick()                     # and the next beat is good again
    assert samples(server.id)[-1]["net_rx_bps"] == 1000


def test_a_new_boot_id_gives_null_rates(mon, server, clock):
    agent = Agent(clock, server)
    agent.send()
    agent.tick()
    agent.boot = "boot-2"
    agent.tick()
    row = samples(server.id)[-1]
    assert row["net_rx_bps"] is None and row["swapin_ps"] is None and row["disk_read_bps"] is None
    assert row["cpu"] is not None   # the gauges are still stored


def test_a_gap_over_five_intervals_gives_null_rates(mon, server, clock):
    agent = Agent(clock, server)
    agent.send()
    clock.advance(seconds=60)        # six intervals of silence
    agent.send()
    assert samples(server.id)[-1]["net_rx_bps"] is None
    agent.tick()
    assert samples(server.id)[-1]["net_rx_bps"] is not None


def test_the_totals_leave_out_tunnels_loopback_and_bridges(mon, server, clock):
    agent = Agent(clock, server)
    ifaces = lambda n: [
        {"name": "eth0", "rx_bytes": 1000 * n, "tx_bytes": 0},
        {"name": "wg0", "rx_bytes": 9_999_999 * n, "tx_bytes": 0},
        {"name": "tailscale0", "rx_bytes": 9_999_999 * n, "tx_bytes": 0},
        {"name": "docker0", "rx_bytes": 9_999_999 * n, "tx_bytes": 0},
        {"name": "tun0", "rx_bytes": 9_999_999 * n, "tx_bytes": 0},
    ]
    agent.send(ifaces=ifaces(1))
    agent.tick(ifaces=ifaces(11))
    assert samples(server.id)[-1]["net_rx_bytes"] == 10_000


def test_configured_interfaces_replace_the_default_selection(mon, server, clock):
    from backend.services.monitoring import admin

    with store.connect() as conn:
        admin.put_config(conn, server.id, admin.ConfigIn(ifaces=["wg0"]))
    agent = Agent(clock, server)
    agent.send()
    agent.tick(rx_rate=1000)
    # only wg0 counts, and the fake agent grows it at twice eth0's rate
    assert samples(server.id)[-1]["net_rx_bytes"] == 20_000


def test_a_duplicate_seq_is_dropped_and_gets_the_same_answer(mon, server, clock):
    agent = Agent(clock, server)
    agent.send()
    clock.advance(seconds=10)
    payload = agent.payload()
    first = agent.send_raw(payload)
    second = agent.send_raw(payload)            # the retry after a lost response
    assert second == first
    assert len(samples(server.id)) == 2
    assert state(server.id)["seq"] == 2


def test_a_restarted_agent_process_restarts_seq_without_losing_beats(mon, server, clock):
    agent = Agent(clock, server)
    agent.run(30)
    n = len(samples(server.id))
    agent.seq = 0                                # same boot, new process
    agent.tick()
    assert len(samples(server.id)) == n + 1


def test_an_agent_clock_far_in_the_future_is_clamped_and_the_skew_remembered(mon, server, clock):
    agent = Agent(clock, server)
    agent.send(ts=clock() + timedelta(hours=3))
    (row,) = samples(server.id)
    assert row["ts"] == store.iso(clock())
    assert 10_000 < state(server.id)["clock_skew_s"] < 11_000


def test_a_small_clock_skew_keeps_the_agent_time(mon, server, clock):
    agent = Agent(clock, server)
    agent.send(ts=clock() - timedelta(seconds=30))
    assert samples(server.id)[0]["ts"] == store.iso(clock() - timedelta(seconds=30))
    assert state(server.id)["clock_skew_s"] == -30


def test_a_beat_that_goes_back_in_time_is_stored_after_the_last_one(mon, server, clock):
    agent = Agent(clock, server)
    agent.send()
    clock.advance(seconds=10)
    agent.send(ts=clock() - timedelta(seconds=40))   # the agent's clock stepped back
    stamps = [s["ts"] for s in samples(server.id)]
    assert len(stamps) == 2 and stamps[0] < stamps[1]


def test_a_body_over_256_kib_is_a_413(http, server):
    assert beat_http(http, server, b"x" * (ingest.MAX_BODY_BYTES + 1)).status_code == 413
    padded = json.dumps({**V1, "pad": "x" * (ingest.MAX_BODY_BYTES)})
    assert beat_http(http, server, padded).status_code == 413
    assert samples(server.id) == []


def test_chunked_bodies_are_limited_too(http, server):
    def chunks():
        for _ in range(70):
            yield b"x" * 4096
    resp = http.post(URL, content=chunks(), headers={"X-Agent-Token": server.token})
    assert resp.status_code == 413


def test_unknown_fields_are_ignored_and_not_stored(mon, server, clock):
    agent = Agent(clock, server)
    payload = agent.payload()
    payload["fast"]["cpu"]["secret_field"] = "hunter2"
    payload["environ"] = {"TOKEN": "abc"}
    payload["fast"]["future_thing"] = {"x": 1}
    agent.send_raw(payload)
    assert "hunter2" not in json.dumps(state(server.id)) and "abc" not in json.dumps(state(server.id))
    assert len(samples(server.id)) == 1


def test_out_of_range_values_are_clamped_or_rejected(mon, server, clock):
    agent = Agent(clock, server)
    agent.send(cpu=100.0000001)
    assert samples(server.id)[0]["cpu"] == 100.0
    bad = agent.payload()
    bad["fast"]["mem"]["total"] = -5
    with pytest.raises(ingest.IngestError) as err:
        agent.send_raw(bad)
    assert err.value.status_code == 422
    too_many = agent.payload()
    too_many["fast"]["net"]["ifaces"] = [{"name": f"e{i}"} for i in range(65)]
    with pytest.raises(ingest.IngestError):
        agent.send_raw(too_many)


def test_heartbeats_closer_than_two_seconds_are_ignored(mon, server, clock, monkeypatch):
    monkeypatch.setattr(ingest, "MIN_BEAT_GAP_S", 2.0)
    now = [100.0]
    monkeypatch.setattr(store, "monotonic", lambda: now[0])
    agent = Agent(clock, server)
    first = agent.send()
    now[0] += 0.5
    clock.advance(seconds=10)
    second = agent.send()
    assert len(samples(server.id)) == 1                      # nothing written
    assert second["config"] == first["config"] and second["reboot"] is False
    now[0] += 2.5
    agent.send()
    assert len(samples(server.id)) == 2


def test_snapshots_are_kept_between_the_beats_that_refresh_them(mon, server, clock):
    agent = Agent(clock, server)
    agent.send(
        docker={"available": True, "containers": [{"name": "xray", "state": "running", "restart_count": 0}]},
        services=[{"name": "nginx.service", "active": "active", "sub": "running"}],
        checks=[{"id": "xray-443", "ok": True, "ms": 3}],
        static={"hostname": "web-1", "os": "Ubuntu 22.04"},
    )
    agent.tick()                                # a plain beat: nothing refreshed
    st = state(server.id)
    assert json.loads(st["docker_json"])["containers"][0]["name"] == "xray"
    assert json.loads(st["services_json"])["services"][0]["name"] == "nginx.service"
    assert json.loads(st["checks_json"])["checks"][0]["id"] == "xray-443"
    assert json.loads(st["static_json"])["hostname"] == "web-1"


def test_top_processes_are_stored_only_on_the_beats_that_carry_them(mon, server, clock):
    agent = Agent(clock, server)
    agent.send(top={"processes": [
        {"pid": 1, "name": "xray", "cpu_pct": 12.0, "rss": 100},
        {"pid": 2, "name": "xray", "cpu_pct": 8.0, "rss": 50},    # two workers, one row
        {"pid": 3, "name": "nginx", "cpu_pct": 1.0, "rss": 10},
    ]})
    agent.tick()
    agent.tick()
    procs = rows("mon_proc_samples")
    assert {(p["name"], p["cpu_pct"], p["rss"]) for p in procs} == {("xray", 20.0, 150), ("nginx", 1.0, 10)}


def test_certificates_are_upserted_and_the_scan_is_the_whole_truth(mon, server, clock):
    agent = Agent(clock, server)
    cert = lambda d: {"domain": d, "path": f"/c/{d}.pem", "not_after": "2027-01-01T00:00:00Z",
                      "renewable": True, "source": "acme.sh", "sans": [d]}
    agent.send(certs=[cert("a.example.com"), cert("b.example.com")])
    assert {c["domain"] for c in rows("mon_certs")} == {"a.example.com", "b.example.com"}
    agent.tick(certs=[cert("a.example.com")])
    assert [c["domain"] for c in rows("mon_certs")] == ["a.example.com"]
    agent.tick()                                  # no `certs`: the table is left alone
    assert len(rows("mon_certs")) == 1


def test_an_oom_kill_counter_increase_is_recorded_even_across_a_gap(mon, server, clock):
    agent = Agent(clock, server)
    agent.send()
    agent.tick(oom_inc=2)
    assert samples(server.id)[-1]["oom_kills"] == 2
    clock.advance(seconds=300)                    # the agent was away; rates are NULL, the OOM is not
    agent.send(oom_inc=1)
    last = samples(server.id)[-1]
    assert last["oom_kills"] == 1 and last["net_rx_bps"] is None


def test_a_new_boot_does_not_report_an_oom(mon, server, clock):
    agent = Agent(clock, server)
    agent.run(20, oom_inc=0)
    agent.boot = "boot-2"
    agent.oom = 0
    agent.tick()
    assert samples(server.id)[-1]["oom_kills"] is None
