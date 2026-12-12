"""Stale container OOM flags, and closing an alert by hand («رفع هشدار»)."""

import pytest

from backend.services.monitoring import store
from tests.mon_support import Agent, events

pytestmark = pytest.mark.usefixtures("mon")

STARTED = "2026-11-23T14:22:54Z"


@pytest.fixture()
def agent(clock, server):
    a = Agent(clock, server)
    a.send()
    return a


def docker(*containers):
    return {"available": True, "containers": list(containers)}


def box(oom=True, started=STARTED, name="marzban-node"):
    return {"name": name, "state": "running", "status": "Up 2 weeks", "restart_count": 0,
            "oom_killed": oom, "started_at": started}


def oom_events(server, open_only=False):
    return events(server.id, "container_oom", open_only=open_only)


# --- container_oom is one alert per container start -------------------------------

def test_a_stale_oom_flag_alerts_once_then_closes_quietly_after_an_hour(agent, server, clock):
    agent.tick(docker=docker(box()))
    assert len(oom_events(server, open_only=True)) == 1
    clock.advance(seconds=30 * 60)
    agent.tick(docker=docker(box()))
    assert len(oom_events(server, open_only=True)) == 1      # still within the hour
    clock.advance(seconds=31 * 60)
    agent.tick(docker=docker(box()))
    assert oom_events(server, open_only=True) == []
    for _ in range(5):                                        # the flag stays true: no new alert
        clock.advance(seconds=600)
        agent.tick(docker=docker(box()))
    assert len(oom_events(server)) == 1


def test_a_new_oom_after_a_restart_alerts_again(agent, server, clock):
    agent.tick(docker=docker(box()))
    clock.advance(seconds=3700)
    agent.tick(docker=docker(box()))
    agent.tick(docker=docker(box(oom=False, started="2026-12-13T00:00:00Z")))
    agent.tick(docker=docker(box(oom=True, started="2026-12-13T00:00:00Z")))
    assert len(oom_events(server)) == 2
    assert len(oom_events(server, open_only=True)) == 1


def test_an_old_open_alert_without_a_start_time_is_adopted_not_duplicated(agent, server, clock):
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO mon_events (server_id, kind, key, severity, title, detail_json, started_at, updated_at)"
            " VALUES (?, 'container_oom', 'marzban-node', 'critical', 't', '{}', ?, ?)",
            (server.id, store.iso(clock()), store.iso(clock())),
        )
        conn.commit()
    clock.advance(seconds=3700)
    agent.tick(docker=docker(box()))
    agent.tick(docker=docker(box()))
    assert oom_events(server, open_only=True) == []
    assert len(oom_events(server)) == 1


# --- «رفع هشدار» -----------------------------------------------------------------

def _cert_event(agent, clock):
    agent.tick(certs=[{"domain": "a.example", "path": "/x/a.pem", "source": "file",
                       "not_after": store.iso(clock() + __import__("datetime").timedelta(days=2)),
                       "sans": ["a.example"]}])


def test_dismiss_closes_quietly_and_keeps_it_closed_while_the_condition_lasts(api, agent, server, clock):
    _cert_event(agent, clock)
    (ev,) = events(server.id, "cert_expiry", open_only=True)
    res = api.post(f"{api.base}/events/{ev['id']}/dismiss")
    assert res.status_code == 200 and res.json()["resolved_at"] is not None
    for _ in range(3):
        clock.advance(seconds=60)
        _cert_event(agent, clock)
    assert events(server.id, "cert_expiry", open_only=True) == []
    assert len(events(server.id, "cert_expiry")) == 1


def test_dismiss_expires_after_24_hours(api, agent, server, clock):
    _cert_event(agent, clock)
    (ev,) = events(server.id, "cert_expiry", open_only=True)
    api.post(f"{api.base}/events/{ev['id']}/dismiss")
    clock.advance(seconds=25 * 3600)
    _cert_event(agent, clock)
    assert len(events(server.id, "cert_expiry", open_only=True)) == 1


def test_a_cleared_condition_lifts_the_dismissal(api, agent, server, clock):
    agent.tick(docker=docker(box()))
    (ev,) = oom_events(server, open_only=True)
    api.post(f"{api.base}/events/{ev['id']}/dismiss")
    agent.tick(docker=docker(box(oom=False, started="2026-12-13T00:00:00Z")))   # restarted: clear
    agent.tick(docker=docker(box(oom=True, started="2026-12-13T00:00:00Z")))    # a real new OOM
    assert len(oom_events(server, open_only=True)) == 1


def test_dismiss_unknown_event_is_404(api):
    assert api.post(f"{api.base}/events/999999/dismiss").status_code == 404


def test_dismissals_are_purged_with_the_server(api, agent, server, clock):
    agent.tick(docker=docker(box()))
    (ev,) = oom_events(server, open_only=True)
    api.post(f"{api.base}/events/{ev['id']}/dismiss")
    store.purge_server(server.id)
    with store.connect() as conn:
        assert conn.execute("SELECT count(*) FROM mon_dismissals").fetchone()[0] == 0
