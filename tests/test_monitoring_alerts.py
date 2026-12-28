"""Alert rules: durations, hysteresis, dedupe, the one-off events, notifications."""

import json
from datetime import timedelta

import pytest

from backend.services.monitoring import admin, alerts, nodes, notify, store
from tests.mon_support import Agent, GB, events, insert_samples, rows

pytestmark = pytest.mark.usefixtures("mon")


@pytest.fixture()
def agent(clock, server):
    a = Agent(clock, server)
    a.send()
    return a


def kinds(server, open_only=True):
    return sorted(e["kind"] for e in events(server.id, open_only=open_only))


def one(server, kind):
    (event,) = events(server.id, kind)
    return event


def fleet(server, clock):
    with store.connect() as conn:
        alerts.fleet_pass(conn, [(server.id, server.name)], clock())


# --- cpu_high: durations -------------------------------------------------------

def test_80_percent_for_15_minutes_is_a_warning(agent, server):
    agent.run(600, cpu=85)
    assert "cpu_high" not in kinds(server)           # 10 minutes is not 15
    agent.run(360, cpu=85)
    event = one(server, "cpu_high")
    assert event["severity"] == "warning" and event["resolved_at"] is None
    assert json.loads(event["detail_json"])["avg"] == pytest.approx(85)


def test_90_percent_for_10_minutes_is_critical(agent, server):
    agent.run(420, cpu=95)
    assert "cpu_high" not in kinds(server)           # 7 minutes is not 10
    agent.run(240, cpu=95)
    assert one(server, "cpu_high")["severity"] == "critical"


def test_a_single_spike_or_a_short_burst_does_nothing(agent, server):
    agent.run(1000, cpu=20)
    agent.tick(cpu=99)
    agent.run(500, cpu=20)
    agent.run(40, cpu=99)
    agent.run(900, cpu=20)
    assert events(server.id, "cpu_high") == []


def test_a_window_that_is_mostly_missing_is_not_evidence(agent, server, clock):
    for _ in range(100):                              # hot, but only one beat in three arrives
        clock.advance(seconds=30)
        agent.send(cpu=95)
    assert events(server.id, "cpu_high") == []


def test_gaps_are_not_counted_as_idle(agent, server, clock):
    agent.run(480, cpu=95)
    clock.advance(seconds=100)                        # a short outage in the middle of a hot spell
    agent.run(300, cpu=95)
    assert one(server, "cpu_high")["severity"] == "critical"


def test_the_warning_escalates_on_the_same_incident(agent, server):
    agent.run(960, cpu=85)
    first = one(server, "cpu_high")
    agent.run(660, cpu=95)
    after = one(server, "cpu_high")                   # still exactly one row
    assert after["id"] == first["id"] and after["severity"] == "critical"
    assert after["started_at"] == first["started_at"]


# --- hysteresis and recovery ----------------------------------------------------

def test_recovery_needs_75_percent_for_10_minutes_not_just_below_80(agent, server):
    agent.run(960, cpu=85)
    assert one(server, "cpu_high")["resolved_at"] is None
    agent.run(900, cpu=78)                            # under the trigger, over the recovery line
    stamp = one(server, "cpu_high")["updated_at"]     # the old 85 % samples have left the window by now
    agent.run(300, cpu=78)
    event = one(server, "cpu_high")
    assert event["resolved_at"] is None and event["updated_at"] == stamp   # left alone in the band
    agent.run(300, cpu=50)
    assert one(server, "cpu_high")["resolved_at"] is None                  # 5 minutes is not 10
    agent.run(420, cpu=50)
    assert one(server, "cpu_high")["resolved_at"] is not None


def test_a_condition_that_stays_active_refreshes_one_row_instead_of_adding_more(agent, server):
    agent.run(960, cpu=85)
    first = one(server, "cpu_high")
    agent.run(300, cpu=85)
    rows_ = events(server.id, "cpu_high")
    assert len(rows_) == 1 and rows_[0]["updated_at"] > first["updated_at"]
    assert rows_[0]["started_at"] == first["started_at"]


def test_after_recovery_a_new_problem_is_a_new_incident(agent, server):
    agent.run(960, cpu=85)
    agent.run(900, cpu=40)
    agent.run(960, cpu=85)
    rows_ = events(server.id, "cpu_high")
    assert len(rows_) == 2 and rows_[0]["resolved_at"] and rows_[1]["resolved_at"] is None


def test_a_rule_can_be_turned_off_for_one_server(agent, server):
    with store.connect() as conn:
        admin.put_config(conn, server.id, admin.ConfigIn(overrides={"cpu_high": {"enabled": False}}))
    agent.run(1000, cpu=97)
    assert events(server.id, "cpu_high") == []


def test_a_per_server_threshold_override_applies(agent, server):
    with store.connect() as conn:
        admin.put_config(conn, server.id, admin.ConfigIn(overrides={"cpu_high": {"warn_pct": 60, "warn_min": 5}}))
    agent.run(420, cpu=65)
    assert one(server, "cpu_high")["severity"] == "warning"


def test_turning_a_rule_off_closes_its_open_incident_quietly(agent, server):
    agent.run(960, cpu=85)
    notify.outbox.clear()
    with store.connect() as conn:
        admin.put_config(conn, server.id, admin.ConfigIn(overrides={"cpu_high": {"enabled": False}}))
    agent.tick(cpu=85)
    assert one(server, "cpu_high")["resolved_at"] is not None and list(notify.outbox) == []


# --- the other level rules ------------------------------------------------------

def test_memory_pressure_and_low_memory(agent, server):
    agent.run(360, mem_avail=int(0.08 * 2 * GB), psi_mem60=12, psi_memfull60=1)
    assert kinds(server) == ["mem_low", "mem_pressure"]
    assert one(server, "mem_low")["severity"] == "warning"
    agent.run(360, mem_avail=int(0.04 * 2 * GB), psi_mem60=12, psi_memfull60=6)
    assert one(server, "mem_low")["severity"] == "critical"
    assert one(server, "mem_pressure")["severity"] == "critical"


def test_a_small_machine_is_judged_by_megabytes_too(agent, server):
    agent.run(360, mem_total=512 * 1024 ** 2, mem_avail=140 * 1024 ** 2)   # 27 % free but under 150 MB
    assert one(server, "mem_low")["severity"] == "warning"


def test_swap_thrash_needs_pressure_as_well(agent, server):
    agent.run(400, swap_rate=500, psi_mem60=0)
    assert "swap_thrash" not in kinds(server)
    agent.run(400, swap_rate=500, psi_mem60=15)
    assert "swap_thrash" in kinds(server)


def test_cpu_pressure_net_errors_and_conntrack(agent, server):
    # cpu_pressure now means a sustained stall: >= 60 % for 30 minutes (85 % for critical)
    agent.run(1980, psi_cpu60=65, err_rate=8, drop_rate=5, conntrack=(850, 1000))
    assert {"cpu_pressure", "net_errors", "conntrack"} <= set(kinds(server))
    assert one(server, "cpu_pressure")["severity"] == "warning"
    agent.run(1980, conntrack=(980, 1000), psi_cpu60=90, err_rate=8, drop_rate=5)
    assert one(server, "conntrack")["severity"] == "critical"
    assert one(server, "cpu_pressure")["severity"] == "critical"


def test_the_pressure_a_busy_but_healthy_vps_carries_all_day_is_not_an_incident(agent, server):
    agent.run(3600, cpu=72, psi_cpu60=55)            # 72 % CPU, 55 % pressure for an hour: normal here
    assert events(server.id, "cpu_pressure") == [] and events(server.id, "cpu_high") == []


def test_tcp_retransmits_must_also_stand_out_from_the_servers_own_norm(agent, server):
    agent.run(1000, retrans_pct=6)                   # always bad: that is simply how this host is
    assert "tcp_retrans" not in kinds(server)
    with store.connect() as conn:                    # a calm day behind it, then a bad spell
        insert_samples(server.id, agent.clock() - timedelta(hours=20), 200, step=300, tcp_retrans_pct=0.3)
    agent.run(660, retrans_pct=6)
    assert "tcp_retrans" in kinds(server)


def test_disk_full_warning_critical_and_recovery(agent, server):
    agent.run(180, disk_pct=85)
    assert one(server, "disk_full")["severity"] == "warning"
    agent.run(180, disk_pct=92)
    assert one(server, "disk_full")["severity"] == "critical"
    agent.run(420, disk_pct=76)                      # below critical, above the 75 % recovery line
    assert one(server, "disk_full")["resolved_at"] is None
    agent.run(360, disk_pct=50)
    assert one(server, "disk_full")["resolved_at"] is not None


def test_less_than_two_gb_free_is_critical_even_at_a_modest_percentage(agent, server):
    agent.run(180, disk_pct=85, disk_total=10 * GB)   # 1.5 GB free
    assert one(server, "disk_full")["severity"] == "critical"


def test_inode_exhaustion_is_a_disk_warning(agent, server):
    agent.run(180, disk_pct=40, inodes_pct=95)
    event = one(server, "disk_full")
    assert event["severity"] == "warning" and "inode" in json.loads(event["detail_json"])["text"]


def test_a_metric_the_agent_does_not_send_never_raises_anything(clock, server):
    a = Agent(clock, server, caps=())
    a.send()
    for _ in range(100):
        clock.advance(seconds=10)
        payload = a.payload()
        payload["fast"].pop("psi")
        payload["fast"].pop("net")
        a.send_raw(payload)
    assert events(server.id) == []


# --- instant events --------------------------------------------------------------

def test_an_oom_kill_is_a_critical_event_that_resolves_itself_after_30_minutes(agent, server, clock):
    agent.tick(oom_inc=1)
    event = one(server, "oom_kill")
    assert event["severity"] == "critical" and json.loads(event["detail_json"])["count"] == 1
    agent.tick(oom_inc=2)
    assert json.loads(one(server, "oom_kill")["detail_json"])["count"] == 3     # same incident
    agent.run(1500)
    assert one(server, "oom_kill")["resolved_at"] is None
    clock.advance(minutes=6)
    fleet(server, clock)
    assert one(server, "oom_kill")["resolved_at"] is not None


def test_a_reboot_and_an_agent_upgrade_are_logged_not_alerted(agent, server):
    agent.boot, agent.version = "boot-2", "2.1.0"
    agent.oom = 0
    agent.tick()
    rows_ = {e["kind"]: e for e in events(server.id)}
    assert rows_["reboot_detected"]["severity"] == "info" and rows_["reboot_detected"]["resolved_at"]
    assert rows_["agent_version"]["resolved_at"]
    assert kinds(server) == []                                    # nothing left open by them
    assert list(notify.outbox) == []


def test_no_swap_on_a_small_machine_is_an_info_that_clears_when_swap_appears(agent, server):
    agent.tick(swap_total=0, mem_total=1 * GB)
    assert one(server, "no_swap")["severity"] == "info"
    agent.tick(swap_total=1 * GB, mem_total=1 * GB)
    assert one(server, "no_swap")["resolved_at"] is not None


def test_a_big_machine_without_swap_is_fine(agent, server):
    agent.tick(swap_total=0, mem_total=16 * GB)
    assert events(server.id, "no_swap") == []


# --- certificates ----------------------------------------------------------------

def cert(clock, days, domain="panel.example.com"):
    return {"domain": domain, "path": f"/c/{domain}", "not_after": store.iso(clock() + timedelta(days=days)),
            "renewable": True}


def test_certificates_warn_under_14_days_and_are_critical_under_5(agent, server, clock):
    agent.tick(certs=[cert(clock, 30)])
    assert events(server.id, "cert_expiry") == []
    agent.tick(certs=[cert(clock, 10)])
    assert one(server, "cert_expiry")["severity"] == "warning"
    agent.tick(certs=[cert(clock, 3)])
    event = one(server, "cert_expiry")
    assert event["severity"] == "critical" and event["key"] == "panel.example.com"
    agent.tick(certs=[cert(clock, -2)])
    assert "منقضی شده" in json.loads(one(server, "cert_expiry")["detail_json"])["text"]
    agent.tick(certs=[cert(clock, 80)])               # renewed
    assert one(server, "cert_expiry")["resolved_at"] is not None


def test_the_certificate_clock_keeps_ticking_between_scans(agent, server, clock):
    agent.tick(certs=[cert(clock, 20)])
    assert events(server.id, "cert_expiry") == []
    clock.advance(days=8)
    fleet(server, clock)
    assert one(server, "cert_expiry")["severity"] == "warning"


def test_a_certificate_that_leaves_the_scan_closes_its_incident(agent, server, clock):
    agent.tick(certs=[cert(clock, 3)])
    agent.tick(certs=[])
    assert one(server, "cert_expiry")["resolved_at"] is not None


# --- containers, services, checks -------------------------------------------------

def docker(*containers):
    return {"available": True, "containers": list(containers)}


def box(name="xray", state="running", status="Up 3 days", restarts=0, oom=False):
    return {"name": name, "state": state, "status": status, "restart_count": restarts, "oom_killed": oom}


def test_a_container_that_dies_is_down_until_it_runs_again(agent, server):
    agent.tick(docker=docker(box()))
    agent.tick(docker=docker(box(state="exited", status="Exited (137) 2 seconds ago")))
    event = one(server, "container_down")
    assert event["key"] == "xray" and event["severity"] == "warning"
    agent.tick(docker=docker(box(state="exited", status="Exited (137) 1 minute ago")))
    assert len(events(server.id, "container_down")) == 1
    agent.tick(docker=docker(box()))
    assert one(server, "container_down")["resolved_at"] is not None


def test_a_clean_exit_or_a_container_never_seen_running_is_not_an_alert(agent, server):
    agent.tick(docker=docker(box(name="job")))
    agent.tick(docker=docker(box(name="job", state="exited", status="Exited (0) 5 seconds ago"),
                             box(name="never", state="exited", status="Exited (1) 3 days ago")))
    assert events(server.id, "container_down") == []


def test_a_removed_container_is_not_reported_down(agent, server):
    agent.tick(docker=docker(box()))
    agent.tick(docker=docker(box(state="exited", status="Exited (1) now")))
    agent.tick(docker=docker())
    assert one(server, "container_down")["resolved_at"] is not None


def test_a_container_oom_is_critical(agent, server):
    agent.tick(docker=docker(box(oom=True)))
    assert one(server, "container_oom")["severity"] == "critical"
    agent.tick(docker=docker(box(oom=False)))
    assert one(server, "container_oom")["resolved_at"] is not None


def test_three_restarts_in_15_minutes_is_a_loop_and_30_quiet_minutes_end_it(agent, server, clock):
    for count in range(4):
        agent.tick(docker=docker(box(restarts=count)))
    event = one(server, "container_restart")
    assert event["severity"] == "warning" and json.loads(event["detail_json"])["restarts"] == 3
    for _ in range(20):                               # twenty minutes of calm: still open
        clock.advance(seconds=60)
        agent.send(docker=docker(box(restarts=3)))
    assert one(server, "container_restart")["resolved_at"] is None
    for _ in range(12):
        clock.advance(seconds=60)
        agent.send(docker=docker(box(restarts=3)))
    assert one(server, "container_restart")["resolved_at"] is not None


def test_one_restart_is_not_a_loop(agent, server):
    agent.tick(docker=docker(box(restarts=0)))
    agent.tick(docker=docker(box(restarts=1)))
    assert events(server.id, "container_restart") == []


def service(name="nginx.service", active="active", sub="running"):
    return {"name": name, "active": active, "sub": sub}


def test_a_failed_service_is_critical_and_recovers(agent, server):
    agent.tick(services=[service()])
    agent.tick(services=[service(active="failed", sub="failed")])
    assert one(server, "service_failed")["severity"] == "critical"
    agent.tick(services=[service()])
    assert one(server, "service_failed")["resolved_at"] is not None


def test_a_service_that_was_active_and_is_now_inactive_is_reported_but_one_that_never_ran_is_not(agent, server):
    agent.tick(services=[service("a.service"), service("b.service", active="inactive", sub="dead")])
    assert events(server.id, "service_failed") == []
    agent.tick(services=[service("a.service", active="inactive", sub="dead"),
                         service("b.service", active="inactive", sub="dead")])
    assert [e["key"] for e in events(server.id, "service_failed")] == ["a.service"]
    agent.tick(services=[service("a.service", active="inactive", sub="dead")])     # still down: still one row
    assert len(events(server.id, "service_failed")) == 1


def test_a_check_must_fail_three_times_in_a_row_and_recovers_after_two_successes(agent, server):
    fail = {"id": "xray-443", "ok": False, "error": "refused"}
    good = {"id": "xray-443", "ok": True, "ms": 3}
    agent.tick(checks=[fail])
    agent.tick(checks=[fail])
    agent.tick(checks=[good])                         # the streak is broken
    agent.tick(checks=[fail])
    agent.tick(checks=[fail])
    assert events(server.id, "check_failed") == []
    agent.tick(checks=[fail])
    assert one(server, "check_failed")["key"] == "xray-443"
    agent.tick(checks=[good])
    assert one(server, "check_failed")["resolved_at"] is None
    agent.tick(checks=[good])
    assert one(server, "check_failed")["resolved_at"] is not None


# --- offline -----------------------------------------------------------------------

def test_a_silent_agent_is_a_warning_after_three_intervals_and_critical_after_ten_minutes(agent, server, clock):
    clock.advance(seconds=20)
    fleet(server, clock)
    assert events(server.id, "agent_offline") == []
    clock.advance(seconds=15)
    fleet(server, clock)
    assert one(server, "agent_offline")["severity"] == "warning"
    clock.advance(minutes=11)
    fleet(server, clock)
    assert one(server, "agent_offline")["severity"] == "critical"
    assert len(events(server.id, "agent_offline")) == 1
    agent.tick()
    assert one(server, "agent_offline")["resolved_at"] is not None     # the next beat recovers it


def test_a_server_that_never_reported_has_no_agent_offline_incident(server, clock):
    fleet(server, clock)
    clock.advance(hours=1)
    fleet(server, clock)
    assert events(server.id) == []


def test_right_after_a_panel_start_missing_beats_say_nothing(agent, server, clock, monkeypatch):
    monkeypatch.setattr(alerts, "_started_at", store.monotonic())
    clock.advance(minutes=3)
    fleet(server, clock)
    assert events(server.id, "agent_offline") == []


# --- disk growth ---------------------------------------------------------------------

def fill_rollup(server, clock, hours, start_pct, end_pct):
    n = hours * 60
    with store.connect() as conn:
        for i in range(n):
            ts = clock() - timedelta(minutes=n - i)
            pct = start_pct + (end_pct - start_pct) * i / n
            conn.execute("INSERT OR REPLACE INTO mon_rollup VALUES (?, 60, ?, 'disk_used_pct', ?, ?, ?, 6)",
                         (server.id, store.iso(ts), pct, pct, pct))
        conn.commit()


def test_a_disk_that_fills_within_a_week_at_the_current_pace_is_a_warning(server, clock):
    fill_rollup(server, clock, 30, 50, 80)            # 24 % a day
    with store.connect() as conn:
        alerts.eval_disk_growth(conn, server.id, server.name, clock(), store.settings()["rules"]["disk_growth"])
        conn.commit()
    event = one(server, "disk_growth")
    assert event["severity"] == "warning" and json.loads(event["detail_json"])["eta_days"] < 1


def test_less_than_a_day_of_data_is_not_enough_for_a_prediction(server, clock):
    fill_rollup(server, clock, 10, 50, 90)
    with store.connect() as conn:
        alerts.eval_disk_growth(conn, server.id, server.name, clock(), store.settings()["rules"]["disk_growth"])
    assert events(server.id, "disk_growth") == []


def test_a_flat_or_slow_disk_is_fine_and_clears_the_warning(server, clock):
    fill_rollup(server, clock, 30, 50, 80)
    p = store.settings()["rules"]["disk_growth"]
    with store.connect() as conn:
        alerts.eval_disk_growth(conn, server.id, server.name, clock(), p)
        conn.execute("DELETE FROM mon_rollup")
        conn.commit()
    fill_rollup(server, clock, 30, 50, 50.2)
    with store.connect() as conn:
        alerts.eval_disk_growth(conn, server.id, server.name, clock(), p)
        conn.commit()
    assert one(server, "disk_growth")["resolved_at"] is not None


# --- marzban nodes -----------------------------------------------------------------------

def node(status, node_id=1, message=None):
    return {"id": node_id, "name": f"node-{node_id}", "status": status, "message": message}


def record(clock, *nodes_, panel_id=1):
    with store.connect() as conn:
        nodes.record_nodes(conn, panel_id, "panel-one", list(nodes_), clock())


def test_a_node_down_for_three_minutes_is_critical_and_recovers_when_connected(server, clock):
    record(clock, node("error", message="timeout"))
    clock.advance(minutes=2)
    record(clock, node("error", message="timeout"))
    assert events(0, "node_down") == []
    clock.advance(minutes=1)
    record(clock, node("error", message="timeout"))
    event = events(0, "node_down")[0]
    assert event["severity"] == "critical" and event["key"] == "1:1"
    assert len(events(0, "node_down")) == 1
    clock.advance(minutes=1)
    record(clock, node("connected"))
    assert events(0, "node_down")[0]["resolved_at"] is not None


def test_connecting_and_disabled_nodes_are_not_failures(server, clock):
    record(clock, node("connecting"), node("disabled", 2))
    clock.advance(minutes=10)
    record(clock, node("connecting"), node("disabled", 2))
    assert events(0, "node_down") == []


def test_a_node_that_flaps_back_resets_the_three_minutes(server, clock):
    record(clock, node("error"))
    clock.advance(minutes=2)
    record(clock, node("connected"))
    clock.advance(minutes=2)
    record(clock, node("error"))
    clock.advance(minutes=2)
    record(clock, node("error"))
    assert events(0, "node_down") == []


def test_a_node_mapped_to_a_server_raises_its_incident_there(server, clock):
    with store.connect() as conn:
        admin.put_config(conn, server.id, admin.ConfigIn(marzban_node_ids=["1:1"]))
    record(clock, node("error"))
    clock.advance(minutes=4)
    record(clock, node("error"))
    assert events(server.id, "node_down")[0]["server_id"] == server.id


def test_an_empty_answer_from_a_panel_changes_nothing(server, clock):
    record(clock, node("error"))
    clock.advance(minutes=4)
    record(clock, node("error"))
    record(clock)                                       # the panel answered with no nodes
    assert len(rows("mon_nodes")) == 1 and events(0, "node_down")[0]["resolved_at"] is None


# --- notifications -------------------------------------------------------------------------


def telegram_for_cpu_high(level="all"):
    """cpu_high defaults to critical-only; these tests are about the pipeline itself."""
    from backend.utils import settings_store

    settings_store.update_monitoring_settings({"rules": {"cpu_high": {"notify": level}}})


def test_a_warning_is_announced_once_in_persian_with_the_server_name(agent, server):
    telegram_for_cpu_high()
    agent.run(960, cpu=85)
    agent.run(300, cpu=85)
    assert len(notify.outbox) == 1
    text = notify.outbox[0]
    assert "<b>مصرف بالای CPU</b>" in text and "<b>web-1</b>" in text and "هشدار" in text
    assert one(server, "cpu_high")["notified_at"]


def test_a_recovery_message_follows_an_announced_incident(agent, server):
    telegram_for_cpu_high()
    agent.run(960, cpu=85)
    agent.run(900, cpu=40)
    assert len(notify.outbox) == 2 and "برطرف شد" in notify.outbox[1]


def test_info_events_are_never_sent(agent, server):
    agent.tick(swap_total=0, mem_total=1 * GB)
    assert one(server, "no_swap") and list(notify.outbox) == []


def test_notifications_can_be_switched_off_or_limited_to_critical(agent, server):
    from backend.utils import settings_store

    settings_store.update_monitoring_settings({"notify": {"severities": ["critical"]}})
    agent.run(960, cpu=85)
    assert list(notify.outbox) == []
    agent.run(660, cpu=95)
    assert len(notify.outbox) == 1
    notify.outbox.clear()
    settings_store.update_monitoring_settings({"notify": {"enabled": False}})
    agent.tick(oom_inc=1)
    assert list(notify.outbox) == []


def test_a_silence_suppresses_the_message_but_the_incident_is_still_recorded(agent, server, clock):
    with store.connect() as conn:
        admin.create_silence(conn, admin.SilenceIn(server_id=server.id, kind="cpu_high", minutes=120), "root", clock())
    agent.run(960, cpu=85)
    assert one(server, "cpu_high")["severity"] == "warning" and list(notify.outbox) == []
    agent.tick(oom_inc=1)                              # another kind is not silenced
    assert len(notify.outbox) == 1


def test_a_silence_for_everything_and_an_expired_one(agent, server, clock):
    with store.connect() as conn:
        admin.create_silence(conn, admin.SilenceIn(minutes=10), "root", clock())
    agent.tick(oom_inc=1)
    assert list(notify.outbox) == []
    assert one(server, "oom_kill")
    clock.advance(minutes=11)
    with store.connect() as conn:
        assert store.is_silenced(conn, server.id, "oom_kill", clock()) is False


def test_an_acknowledged_incident_stays_quiet(agent, server):
    agent.tick(oom_inc=1)
    assert len(notify.outbox) == 1
    from backend.services.monitoring import views

    notify.outbox.clear()
    with store.connect() as conn:
        views.ack_event(conn, one(server, "oom_kill")["id"], "root", store.now())
    agent.tick(oom_inc=1)
    assert list(notify.outbox) == []


def test_at_most_one_message_per_server_and_kind_every_30_minutes(agent, server, clock):
    fail = {"id": "web", "ok": False}
    good = {"id": "web", "ok": True}
    for _ in range(3):
        agent.tick(checks=[fail])
    assert len(notify.outbox) == 1                    # announced
    for _ in range(2):
        agent.tick(checks=[good])
    assert len(notify.outbox) == 2                    # the recovery
    for _ in range(3):
        agent.tick(checks=[fail])
    assert len(events(server.id, "check_failed")) == 2
    assert len(notify.outbox) == 2                    # a new incident, but inside the 30 minutes
    clock.advance(minutes=31)
    agent.send(checks=[fail])
    assert len(notify.outbox) == 3                    # still open once the cooldown is over


def test_a_worse_severity_is_announced_again_after_the_cooldown(agent, server, clock):
    telegram_for_cpu_high()
    agent.run(960, cpu=85)
    assert len(notify.outbox) == 1
    agent.run(660, cpu=95)                              # now critical, but only ~10 minutes after the warning
    assert len(notify.outbox) == 1
    agent.run(1300, cpu=95)
    assert len(notify.outbox) == 2 and "بحرانی" in notify.outbox[1]


def test_queued_messages_are_delivered_through_the_bot(monkeypatch):
    import asyncio

    sent = []

    async def fake_deliver(texts):
        sent.extend(texts)
        return len(texts)

    monkeypatch.setattr(notify, "deliver", fake_deliver)
    notify.enqueue("a")
    notify.enqueue("b")
    assert asyncio.run(notify.flush()) == 2 and sent == ["a", "b"] and not notify.outbox


def test_delivery_without_a_bot_token_sends_nothing_and_does_not_fail(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    monkeypatch.setattr(notify, "bot_config", SimpleNamespace(bot_token="", superadmin_id_list=[1]))
    notify.enqueue("x")
    assert asyncio.run(notify.flush()) == 0


def test_monitoring_delivery_uses_only_the_configured_channel(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    sent = []

    class FakeSession:
        async def close(self):
            pass

    class FakeBot:
        session = FakeSession()

        async def send_message(self, chat_id, text):
            sent.append((chat_id, text))

    monkeypatch.setattr(notify, "bot_config", SimpleNamespace(bot_token="token", superadmin_id_list=[17]))
    monkeypatch.setattr(notify, "store", SimpleNamespace(settings=lambda: {"notify": {"channel_id": -1005817026134}}))
    monkeypatch.setattr(notify, "_create_bot", lambda token: FakeBot())

    assert asyncio.run(notify.deliver(["alert", "recovery"])) == 2
    assert sent == [(-1005817026134, "alert"), (-1005817026134, "recovery")]


def test_monitoring_delivery_retries_a_bounded_number_of_times(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    attempts = []
    delays = []

    class FakeSession:
        async def close(self):
            pass

    class FakeBot:
        session = FakeSession()

        async def send_message(self, chat_id, text):
            attempts.append((chat_id, text))
            if len(attempts) < 3:
                raise RuntimeError("temporary Telegram error")

    async def fake_sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(notify, "bot_config", SimpleNamespace(bot_token="token", superadmin_id_list=[17]))
    monkeypatch.setattr(notify, "store", SimpleNamespace(settings=lambda: {"notify": {"channel_id": -1005817026134}}))
    monkeypatch.setattr(notify, "_create_bot", lambda token: FakeBot())
    monkeypatch.setattr(notify.asyncio, "sleep", fake_sleep)

    assert asyncio.run(notify.deliver(["alert"])) == 1
    assert len(attempts) == 3
    assert delays == [notify.RETRY_DELAY_SECONDS, notify.RETRY_DELAY_SECONDS * 2]


def test_monitoring_delivery_does_not_fall_back_to_direct_messages(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    attempts = []

    class FakeSession:
        async def close(self):
            pass

    class FakeBot:
        session = FakeSession()

        async def send_message(self, chat_id, text):
            attempts.append(chat_id)
            raise RuntimeError("channel unavailable")

    async def fake_sleep(_seconds):
        pass

    monkeypatch.setattr(notify, "bot_config", SimpleNamespace(bot_token="token", superadmin_id_list=[17, 18]))
    monkeypatch.setattr(notify, "store", SimpleNamespace(settings=lambda: {"notify": {"channel_id": -1005817026134}}))
    monkeypatch.setattr(notify, "_create_bot", lambda token: FakeBot())
    monkeypatch.setattr(notify.asyncio, "sleep", fake_sleep)

    assert asyncio.run(notify.deliver(["alert"])) == 0
    assert attempts == [-1005817026134] * notify.MAX_ATTEMPTS

