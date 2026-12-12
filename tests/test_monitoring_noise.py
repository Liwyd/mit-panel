"""Fewer, better alerts: a Telegram level per rule, calmer CPU defaults, an interval
change that does not page, and one incident for a reception gap on the panel's side."""

import copy

import pytest

from backend.db import crud
from backend.services.monitoring import admin, alerts, notify, store, views
from backend.utils import settings_store
from tests.mon_support import Agent, events, rows

pytestmark = pytest.mark.usefixtures("mon")

LEVELS = ("all", "critical", "none")


@pytest.fixture()
def agent(clock, server):
    a = Agent(clock, server)
    a.send()
    return a


def set_level(kind, level):
    settings_store.update_monitoring_settings({"rules": {kind: {"notify": level}}})


def one(server, kind):
    (event,) = events(server.id, kind)
    return event


def fleet_pass(servers, clock):
    with store.connect() as conn:
        alerts.fleet_pass(conn, [(s.id, s.name) for s in servers], clock())


def make_fleet(db_session, clock, first, count):
    """`count` servers, each having sent one beat at the current instant."""
    servers = [first] + [crud.add_server(db_session, f"web-{i}") for i in range(2, count + 1)]
    agents = [Agent(clock, s) for s in servers]
    for a in agents:
        a.send()
    return servers, agents


def texts_about(*needles):
    return [m for m in notify.outbox if all(n in m for n in needles)]


# --- the defaults and the merge -------------------------------------------------------------

def test_every_rule_has_a_notify_level_and_the_noisy_ones_default_to_critical():
    rules = settings_store.MONITORING_DEFAULTS["rules"]
    assert rules and all(r["notify"] in LEVELS for r in rules.values())
    assert {k for k, r in rules.items() if r["notify"] != "all"} == {"cpu_high", "cpu_pressure"}
    assert rules["cpu_high"]["notify"] == rules["cpu_pressure"]["notify"] == "critical"


def test_the_new_cpu_defaults():
    rules = settings_store.MONITORING_DEFAULTS["rules"]
    assert rules["cpu_pressure"] == {
        "enabled": True, "warn_pct": 60, "warn_min": 30, "crit_pct": 85, "crit_min": 30,
        "recover_pct": 45, "recover_min": 15, "notify": "critical",
    }
    cpu = rules["cpu_high"]
    assert (cpu["warn_pct"], cpu["crit_pct"], cpu["recover_pct"]) == (80, 90, 75)


def test_saved_settings_without_notify_get_it_filled_in_and_keep_their_own_values():
    # what production holds: a full rules dict saved before `notify` existed
    saved = copy.deepcopy(settings_store.MONITORING_DEFAULTS)
    for params in saved["rules"].values():
        del params["notify"]
    saved["rules"]["cpu_pressure"].update(warn_pct=25, crit_pct=50, warn_min=10, crit_min=10)
    saved["rules"]["cpu_high"]["warn_pct"] = 77
    saved["rules"]["disk_full"]["warn_pct"] = 70

    merged = settings_store.merge_monitoring(saved)
    assert merged["rules"]["cpu_pressure"]["warn_pct"] == 25 and merged["rules"]["cpu_pressure"]["crit_min"] == 10
    assert merged["rules"]["cpu_high"]["warn_pct"] == 77 and merged["rules"]["disk_full"]["warn_pct"] == 70
    for kind, params in settings_store.MONITORING_DEFAULTS["rules"].items():
        assert merged["rules"][kind]["notify"] == params["notify"], kind


def test_a_saved_notify_level_wins_and_a_bad_one_falls_back_to_the_default():
    merged = settings_store.merge_monitoring({"rules": {
        "cpu_high": {"notify": "none"}, "mem_low": {"notify": "loud"}, "disk_full": {"notify": 3},
        "cert_expiry": {"notify": "critical"},
    }})
    rules = merged["rules"]
    assert rules["cpu_high"]["notify"] == "none" and rules["cert_expiry"]["notify"] == "critical"
    assert rules["mem_low"]["notify"] == "all" and rules["disk_full"]["notify"] == "all"


def test_saving_one_rule_keeps_the_saved_levels_of_the_others(api):
    assert api.put(f"{api.base}/settings", json={"rules": {"cpu_high": {"notify": "none"}}}).status_code == 200
    assert api.put(f"{api.base}/settings", json={"rules": {"cpu_pressure": {"warn_pct": 70}}}).status_code == 200
    rules = api.get(f"{api.base}/settings").json()["rules"]
    assert rules["cpu_high"]["notify"] == "none" and rules["cpu_pressure"]["warn_pct"] == 70
    assert rules["cpu_pressure"]["notify"] == "critical"


# --- validation ----------------------------------------------------------------------------

@pytest.mark.parametrize("level", ["loud", "", "ALL", 1, True, None, ["all"]])
def test_an_unknown_notify_level_is_refused_globally_and_per_server(api, server, level):
    assert api.put(f"{api.base}/settings", json={"rules": {"cpu_high": {"notify": level}}}).status_code == 422
    resp = api.put(f"{api.base}/servers/{server.id}/config", json={"overrides": {"cpu_high": {"notify": level}}})
    assert resp.status_code == 422
    assert settings_store.get_monitoring_settings()["rules"]["cpu_high"]["notify"] == "critical"
    with store.connect() as conn:
        assert store.get_config(conn, server.id)["overrides"] == {}


@pytest.mark.parametrize("level", LEVELS)
def test_every_valid_level_is_accepted_and_stored(api, server, level):
    assert api.put(f"{api.base}/settings", json={"rules": {"mem_low": {"notify": level}}}).status_code == 200
    resp = api.put(f"{api.base}/servers/{server.id}/config", json={"overrides": {"cpu_high": {"notify": level}}})
    assert resp.status_code == 200 and resp.json()["overrides"] == {"cpu_high": {"notify": level}}
    assert api.get(f"{api.base}/settings").json()["rules"]["mem_low"]["notify"] == level


# --- the pipeline ---------------------------------------------------------------------------

def test_level_all_sends_warnings_and_their_recovery(agent, server):
    set_level("cpu_high", "all")
    agent.run(960, cpu=85)
    assert len(notify.outbox) == 1 and "هشدار" in notify.outbox[0]
    agent.run(900, cpu=40)
    assert len(notify.outbox) == 2 and "برطرف شد" in notify.outbox[1]


def test_level_critical_sends_only_critical_and_its_recovery(agent, server):
    assert settings_store.get_monitoring_settings()["rules"]["cpu_high"]["notify"] == "critical"
    agent.run(960, cpu=85)
    assert one(server, "cpu_high")["severity"] == "warning" and list(notify.outbox) == []   # on the page only
    agent.run(660, cpu=95)
    assert one(server, "cpu_high")["severity"] == "critical" and len(notify.outbox) == 1
    assert "بحرانی" in notify.outbox[0]
    agent.run(900, cpu=40)
    assert one(server, "cpu_high")["resolved_at"] is not None
    assert len(notify.outbox) == 2 and "برطرف شد" in notify.outbox[1]


def test_level_critical_says_nothing_when_a_warning_resolves_without_ever_being_critical(agent, server):
    agent.run(960, cpu=85)
    agent.run(900, cpu=40)
    assert one(server, "cpu_high")["resolved_at"] is not None
    assert list(notify.outbox) == []


def test_level_none_records_everything_and_sends_nothing(agent, server):
    set_level("cpu_high", "none")
    agent.run(960, cpu=85)
    agent.run(660, cpu=95)
    event = one(server, "cpu_high")
    assert event["severity"] == "critical" and event["resolved_at"] is None and event["notified_at"] is None
    agent.run(900, cpu=40)
    assert one(server, "cpu_high")["resolved_at"] is not None
    assert list(notify.outbox) == []


def test_the_level_belongs_to_the_rule_not_to_the_server_as_a_whole(agent, server):
    set_level("cpu_high", "none")
    agent.run(960, cpu=85)
    agent.tick(oom_inc=1)                               # another rule still speaks
    assert len(notify.outbox) == 1 and "OOM" in notify.outbox[0]


def test_a_server_override_beats_the_global_level(api, db_session, clock, server):
    quiet = Agent(clock, server)
    quiet.send()
    other = crud.add_server(db_session, "web-2")
    loud = Agent(clock, other)
    loud.send()
    set_level("cpu_high", "all")
    resp = api.put(f"{api.base}/servers/{server.id}/config", json={"overrides": {"cpu_high": {"notify": "none"}}})
    assert resp.status_code == 200
    for _ in range(96):                                  # 16 minutes at 85 % on both servers
        clock.advance(seconds=10)
        quiet.send(cpu=85)
        loud.send(cpu=85)
    assert one(server, "cpu_high")["severity"] == "warning" and one(other, "cpu_high")["severity"] == "warning"
    assert len(notify.outbox) == 1 and "web-2" in notify.outbox[0]


def test_an_override_can_also_make_a_quiet_rule_loud_for_one_server(api, agent, server):
    api.put(f"{api.base}/servers/{server.id}/config", json={"overrides": {"cpu_high": {"notify": "all"}}})
    agent.run(960, cpu=85)
    assert len(notify.outbox) == 1


def test_the_level_applies_to_every_kind_of_rule_not_just_the_cpu_ones(agent, server):
    set_level("oom_kill", "none")
    agent.tick(oom_inc=1)
    assert one(server, "oom_kill") and list(notify.outbox) == []


# --- cpu_pressure: a long window needs a long look-back ----------------------------------------

def test_cpu_pressure_needs_the_full_30_minutes(agent, server):
    agent.run(1500, psi_cpu60=70)                       # 25 minutes
    assert events(server.id, "cpu_pressure") == []
    agent.run(420, psi_cpu60=70)                        # 32 minutes
    assert one(server, "cpu_pressure")["severity"] == "warning"
    assert list(notify.outbox) == []                    # critical-only by default


def test_a_rule_window_longer_than_the_old_fixed_look_back_still_works(agent, server):
    settings_store.update_monitoring_settings({"rules": {"cpu_high": {"warn_min": 45}}})
    agent.run(2000, cpu=85)                             # 33 minutes: not enough
    assert events(server.id, "cpu_high") == []
    agent.run(900, cpu=85)                              # 48 minutes
    assert one(server, "cpu_high")["severity"] == "warning"


# --- raising the interval must not page ------------------------------------------------------------

def test_a_raised_interval_does_not_flip_every_agent_to_offline(api, agent, server, clock):
    settings_store.update_monitoring_settings({"interval_s": 59})
    clock.advance(seconds=40)                           # 4 old beats, but only 0.7 of a new one
    fleet_pass([server], clock)
    assert events(server.id, "agent_offline") == []
    (srv,) = api.get(f"{api.base}/fleet").json()["servers"]
    assert srv["status"] == "online"
    detail = api.get(f"{api.base}/servers/{server.id}").json()
    assert detail["status"] == "online"

    clock.advance(seconds=140)                          # 180 s: past three new intervals
    fleet_pass([server], clock)
    assert one(server, "agent_offline")["severity"] == "warning"
    assert api.get(f"{api.base}/fleet").json()["servers"][0]["status"] in ("stale", "offline")


def test_without_a_raised_interval_the_same_silence_is_offline(api, agent, server, clock):
    clock.advance(seconds=40)
    fleet_pass([server], clock)
    assert one(server, "agent_offline")["severity"] == "warning"
    assert api.get(f"{api.base}/fleet").json()["servers"][0]["status"] == "stale"


def test_the_effective_interval_is_the_largest_of_the_three():
    cfg = {"interval_s": 59}
    assert store.effective_interval(10, cfg) == 59
    assert store.effective_interval(120, cfg) == 120
    assert store.effective_interval(None, {"interval_s": 5}) == 10
    assert store.effective_interval(10, cfg, {"interval_s": 300}) == 300
    assert store.effective_interval(10, cfg, {"interval_s": "x"}) == 59
    assert store.effective_interval(10, cfg, {"interval_s": True}) == 59
    assert views.status_of(None, 59, None, None) == "offline"


def test_a_lowered_interval_never_makes_a_slow_agent_late_sooner(agent, server, clock):
    settings_store.update_monitoring_settings({"interval_s": 59})
    agent.send()
    settings_store.update_monitoring_settings({"interval_s": 10})
    clock.advance(seconds=40)
    fleet_pass([server], clock)
    assert events(server.id, "agent_offline")[0]["kind"] == "agent_offline"   # state says 10 s again: judged on it


# --- a gap on the panel's side: one incident, not one per server -----------------------------------------

def test_most_of_the_fleet_going_quiet_together_is_one_panel_gap_incident(db_session, clock, server):
    servers, agents = make_fleet(db_session, clock, server, 5)
    clock.advance(seconds=40)
    fleet_pass(servers, clock)

    (gap,) = events(0, "panel_gap")
    assert gap["severity"] == "warning" and gap["resolved_at"] is None and gap["server_id"] == 0
    assert events(kind="agent_offline") == []
    assert len(notify.outbox) == 1 and "وقفه" in notify.outbox[0]

    clock.advance(seconds=30)
    fleet_pass(servers, clock)                          # still silent: still one incident, still one message
    assert len(events(0, "panel_gap")) == 1 and len(notify.outbox) == 1

    for a in agents:                                    # the panel hears them again
        clock.advance(seconds=1)
        a.send()
    fleet_pass(servers, clock)
    assert events(0, "panel_gap")[0]["resolved_at"] is not None
    assert events(kind="agent_offline") == []
    assert len(notify.outbox) == 1                      # nothing to announce about the end of it


def test_a_gap_that_comes_back_later_is_announced_again_after_the_cooldown(db_session, clock, server):
    servers, agents = make_fleet(db_session, clock, server, 4)
    clock.advance(seconds=40)
    fleet_pass(servers, clock)
    for a in agents:
        a.send()
    fleet_pass(servers, clock)
    clock.advance(minutes=31)
    for a in agents:
        a.send()
    clock.advance(seconds=40)
    fleet_pass(servers, clock)
    assert len(events(0, "panel_gap")) == 2 and len(notify.outbox) == 2


def test_two_quiet_servers_are_just_two_offline_servers(db_session, clock, server):
    servers, agents = make_fleet(db_session, clock, server, 5)
    clock.advance(seconds=20)
    for a in agents[2:]:
        a.send()
    clock.advance(seconds=20)                           # servers 1-2 silent for 40 s, the others for 20 s
    fleet_pass(servers, clock)
    assert events(0, "panel_gap") == []
    assert sorted(e["server_id"] for e in events(kind="agent_offline")) == sorted(s.id for s in servers[:2])
    assert len(notify.outbox) == 2


def test_half_the_fleet_is_not_enough(db_session, clock, server):
    servers, agents = make_fleet(db_session, clock, server, 6)
    clock.advance(seconds=20)
    for a in agents[3:]:
        a.send()
    clock.advance(seconds=20)                           # 3 of 6 silent: 50 %
    fleet_pass(servers, clock)
    assert events(0, "panel_gap") == []
    assert len(events(kind="agent_offline")) == 3


def test_exactly_three_of_five_is_a_gap(db_session, clock, server):
    servers, agents = make_fleet(db_session, clock, server, 5)
    clock.advance(seconds=20)
    for a in agents[3:]:
        a.send()
    clock.advance(seconds=20)                           # 3 of 5 silent: 60 %
    fleet_pass(servers, clock)
    assert len(events(0, "panel_gap")) == 1 and events(kind="agent_offline") == []
    assert len(notify.outbox) == 1


def test_servers_that_went_quiet_minutes_apart_are_not_one_gap(db_session, clock, server):
    servers, agents = make_fleet(db_session, clock, server, 5)
    clock.advance(seconds=130)
    agents[1].send()
    for a in agents[3:]:
        a.send()
    clock.advance(seconds=130)
    agents[2].send()
    for a in agents[3:]:
        a.send()
    clock.advance(seconds=40)                           # last beats: t0, t0+130, t0+260 (the rest are alive)
    for a in agents[3:]:
        a.send()
    fleet_pass(servers, clock)
    assert events(0, "panel_gap") == []
    assert len(events(kind="agent_offline")) == 3


def test_a_gap_swallows_the_offline_incidents_that_started_it(db_session, clock, server):
    servers, agents = make_fleet(db_session, clock, server, 5)
    clock.advance(seconds=20)
    for a in agents[2:]:
        a.send()
    clock.advance(seconds=20)
    fleet_pass(servers, clock)                          # two servers: two ordinary offline incidents
    assert len(events(kind="agent_offline", open_only=True)) == 2 and len(notify.outbox) == 2

    clock.advance(seconds=15)                           # now the other three are late too
    fleet_pass(servers, clock)
    assert len(events(0, "panel_gap")) == 1
    assert events(kind="agent_offline", open_only=True) == []
    assert len(notify.outbox) == 3 and not texts_about("برطرف شد")


def test_a_small_fleet_never_counts_as_a_gap(db_session, clock, server):
    servers, agents = make_fleet(db_session, clock, server, 2)
    clock.advance(seconds=40)
    fleet_pass(servers, clock)
    assert events(0, "panel_gap") == [] and len(events(kind="agent_offline")) == 2


def test_the_gap_is_not_raised_while_the_panel_is_still_starting_up(db_session, clock, server, monkeypatch):
    servers, agents = make_fleet(db_session, clock, server, 5)
    monkeypatch.setattr(alerts, "_started_at", store.monotonic())
    clock.advance(seconds=40)
    fleet_pass(servers, clock)
    assert events(0, "panel_gap") == [] and events(kind="agent_offline") == [] and list(notify.outbox) == []


def test_the_gap_can_be_silenced_like_any_other_kind(db_session, clock, server):
    with store.connect() as conn:
        admin.create_silence(conn, admin.SilenceIn(kind="panel_gap", minutes=60), "root", clock())
    servers, _ = make_fleet(db_session, clock, server, 4)
    clock.advance(seconds=40)
    fleet_pass(servers, clock)
    assert len(events(0, "panel_gap")) == 1 and list(notify.outbox) == []


def test_the_gap_shows_up_among_the_alerts_without_a_server(api, db_session, clock, server):
    servers, _ = make_fleet(db_session, clock, server, 4)
    clock.advance(seconds=40)
    fleet_pass(servers, clock)
    body = api.get(f"{api.base}/fleet").json()
    assert [a["kind"] for a in body["node_alerts"]] == ["panel_gap"]
    assert "هم‌زمان" in body["node_alerts"][0]["text"]
    assert rows("mon_events", "kind = 'panel_gap'")[0]["server_id"] == 0
