"""Per-certificate actions: ignore (panel-side) and remove from acme.sh auto-renewal."""

from datetime import timedelta

import pytest

from backend.db import crud
from backend.services.monitoring import alerts, commands, notify, store
from tests.mon_support import Agent, events, rows

ALL_CAPS = ("psi", "reboot", "cert_renew", "cert_remove", "docker")


def cert(clock, days, domain="panel.example.com", **extra):
    return {"domain": domain, "path": f"/c/{domain}", "not_after": store.iso(clock() + timedelta(days=days)),
            "renewable": True, "auto_renew": True, "source": "acme.sh", **extra}


def ignore(api, server, domain="panel.example.com", **body):
    return api.post(f"{api.base}/servers/{server.id}/certs/ignore", json={"domain": domain, **body})


def unignore(api, server, domain="panel.example.com"):
    return api.delete(f"{api.base}/servers/{server.id}/certs/ignore", params={"domain": domain})


def remove(api, server, domain="panel.example.com"):
    return api.post(f"{api.base}/servers/{server.id}/certs/remove", json={"domain": domain})


def renew(api, server, domain="panel.example.com"):
    return api.post(f"{api.base}/servers/{server.id}/certs/renew", json={"domain": domain, "force": False})


def cert_messages():
    """The Telegram messages about certificates (a quiet agent also alerts, in these tests)."""
    return [m for m in notify.outbox if "گواهی" in m]


def cert_events(server):
    return events(server.id, "cert_expiry")


def fleet_server(api, server):
    (row,) = [s for s in api.get(f"{api.base}/fleet").json()["servers"] if s["id"] == server.id]
    return row


def command(command_id):
    (row,) = rows("mon_commands", "id = ?", (command_id,))
    return row


@pytest.fixture()
def agent(api, server, clock):
    a = Agent(clock, server, caps=ALL_CAPS, version="2.1.0")
    a.send()
    return a


# --- ignore: the alert rule -----------------------------------------------------------

def test_ignoring_closes_the_open_incident_at_once_and_says_nothing(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 3)])
    (event,) = cert_events(server)
    assert event["resolved_at"] is None and len(cert_messages()) == 1       # the alert went out

    resp = ignore(api, server, reason="  decommissioned  ")
    assert resp.status_code == 200
    body = resp.json()
    assert body["domain"] == "panel.example.com" and body["server_id"] == server.id
    assert body["ignored_by"] == "root" and body["reason"] == "decommissioned" and body["ignored_at"]

    (event,) = cert_events(server)
    assert event["resolved_at"] is not None
    assert len(cert_messages()) == 1                                         # no recovery message


def test_an_ignored_certificate_raises_nothing_however_close_to_expiry(api, server, agent, clock):
    assert ignore(api, server).status_code == 200
    agent.tick(certs=[cert(clock, 3)])
    agent.tick(certs=[cert(clock, -2)])
    clock.advance(minutes=5)
    with store.connect() as conn:
        alerts.fleet_pass(conn, [(server.id, server.name)], clock())
    assert cert_events(server) == [] and cert_messages() == []


def test_other_certificates_on_the_server_still_alert(api, server, agent, clock):
    ignore(api, server, "a.example.com")
    agent.tick(certs=[cert(clock, 3, "a.example.com"), cert(clock, 3, "b.example.com")])
    assert [e["key"] for e in cert_events(server)] == ["b.example.com"]


def test_the_rule_itself_closes_an_incident_silently_when_a_row_appears(agent, server, clock):
    # what the automatic entry after a remove looks like: a row, no API call
    agent.tick(certs=[cert(clock, 3)])
    assert len(cert_messages()) == 1
    with store.connect() as conn:
        store.ignore_cert(conn, server.id, "panel.example.com", "someone", None, clock())
        conn.commit()
    clock.advance(minutes=1)
    with store.connect() as conn:
        alerts.fleet_pass(conn, [(server.id, server.name)], clock())
    (event,) = cert_events(server)
    assert event["resolved_at"] is not None and len(cert_messages()) == 1


def test_un_ignoring_makes_the_normal_rule_apply_again(api, server, agent, clock):
    ignore(api, server)
    agent.tick(certs=[cert(clock, 3)])
    assert cert_events(server) == []

    resp = unignore(api, server)
    assert resp.status_code == 200 and resp.json() == {
        "server_id": server.id, "domain": "panel.example.com", "ignored": False, "removed": True}
    assert rows("mon_cert_ignores") == []
    assert cert_events(server) == []                  # applies on the next evaluation, not instantly

    clock.advance(minutes=1)
    with store.connect() as conn:
        alerts.fleet_pass(conn, [(server.id, server.name)], clock())
    (event,) = cert_events(server)
    assert event["severity"] == "critical" and event["resolved_at"] is None
    assert len(cert_messages()) == 1


def test_an_ignore_survives_every_rescan(api, server, agent, clock):
    ignore(api, server)
    agent.tick(certs=[cert(clock, 3)])
    agent.tick(certs=[])                              # gone from the scan: mon_certs row deleted
    agent.tick(certs=[cert(clock, 3)])                # and back
    assert len(rows("mon_cert_ignores")) == 1
    assert cert_events(server) == []
    (c,) = api.get(f"{api.base}/certs").json()["certs"]
    assert c["ignored"] is True


def test_a_domain_that_is_not_in_the_scan_can_be_ignored(api, server, agent, clock):
    assert ignore(api, server, "later.example.com").status_code == 200
    agent.tick(certs=[cert(clock, 3, "later.example.com")])
    assert cert_events(server) == []


def test_ignoring_again_replaces_the_note_and_un_ignoring_twice_is_harmless(api, server, agent):
    ignore(api, server, reason="first")
    ignore(api, server, reason="second")
    (row,) = rows("mon_cert_ignores")
    assert row["reason"] == "second"
    assert unignore(api, server).json()["removed"] is True
    again = unignore(api, server)
    assert again.status_code == 200 and again.json()["removed"] is False


def test_an_empty_reason_is_stored_as_nothing(api, server):
    ignore(api, server, reason="   ")
    assert rows("mon_cert_ignores")[0]["reason"] is None


# --- ignore: what the screens count ---------------------------------------------------

def test_the_fleet_counts_leave_out_ignored_certificates(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 3, "a.example.com"), cert(clock, 9, "b.example.com"),
                      cert(clock, 90, "c.example.com")])
    summary = api.get(f"{api.base}/fleet").json()["summary"]
    assert summary["certs_expiring"] == 2 and fleet_server(api, server)["certs_min_days"] == pytest.approx(3, abs=0.1)

    ignore(api, server, "a.example.com")
    assert api.get(f"{api.base}/fleet").json()["summary"]["certs_expiring"] == 1
    assert fleet_server(api, server)["certs_min_days"] == pytest.approx(9, abs=0.1)

    ignore(api, server, "b.example.com")
    assert api.get(f"{api.base}/fleet").json()["summary"]["certs_expiring"] == 0
    assert fleet_server(api, server)["certs_min_days"] == pytest.approx(90, abs=0.1)

    ignore(api, server, "c.example.com")                    # nothing watched at all
    assert fleet_server(api, server)["certs_min_days"] is None

    unignore(api, server, "a.example.com")
    assert api.get(f"{api.base}/fleet").json()["summary"]["certs_expiring"] == 1


def test_ignoring_on_one_server_does_not_touch_another(api, server, agent, clock, db_session):
    other = crud.add_server(db_session, "web-2")
    Agent(clock, other, caps=ALL_CAPS).send(certs=[cert(clock, 3)])
    agent.tick(certs=[cert(clock, 3)])
    ignore(api, server)
    assert fleet_server(api, server)["certs_min_days"] is None
    assert fleet_server(api, other)["certs_min_days"] == pytest.approx(3, abs=0.1)
    assert api.get(f"{api.base}/fleet").json()["summary"]["certs_expiring"] == 1


def test_certs_and_the_server_detail_say_who_and_when_it_was_ignored(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 30, "a.example.com"), cert(clock, 40, "b.example.com")])
    ignore(api, server, "a.example.com", reason="old host")

    listed = {c["domain"]: c for c in api.get(f"{api.base}/certs").json()["certs"]}
    assert listed["b.example.com"]["ignored"] is False
    assert listed["b.example.com"]["ignored_at"] is None and listed["b.example.com"]["ignored_by"] is None
    a = listed["a.example.com"]
    assert a["ignored"] is True and a["ignored_by"] == "root" and a["ignored_reason"] == "old host"
    assert a["ignored_at"] == store.iso(clock())

    detail = {c["domain"]: c for c in api.get(f"{api.base}/servers/{server.id}").json()["certs"]}
    assert detail["a.example.com"]["ignored"] is True and detail["a.example.com"]["ignored_by"] == "root"
    assert detail["b.example.com"]["ignored"] is False


def test_insights_do_not_nag_about_an_ignored_certificate(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 3)])
    ignore(api, server)
    body = api.get(f"{api.base}/servers/{server.id}/insights").json()
    assert "گواهی" not in str(body) and "cert" not in str(body).lower()


# --- ignore: validation, permissions, cleanup -----------------------------------------

def test_an_unknown_server_is_a_404(api):
    assert api.post(f"{api.base}/servers/999/certs/ignore", json={"domain": "a.com"}).status_code == 404
    assert api.delete(f"{api.base}/servers/999/certs/ignore", params={"domain": "a.com"}).status_code == 404
    assert api.post(f"{api.base}/servers/999/certs/remove", json={"domain": "a.com"}).status_code == 404
    assert rows("mon_cert_ignores") == []


@pytest.mark.parametrize("domain", ["bad domain", "a;b", "$(id).com", "a/b", "x_y.com"])
def test_a_domain_with_odd_characters_is_a_400(api, server, domain):
    assert ignore(api, server, domain).status_code == 400
    assert unignore(api, server, domain).status_code == 400
    assert rows("mon_cert_ignores") == []


@pytest.mark.parametrize("domain", ["", "x" * 254])
def test_an_empty_or_overlong_domain_is_refused(api, server, domain):
    assert ignore(api, server, domain).status_code == 422
    assert unignore(api, server, domain).status_code == 422


def test_unknown_fields_and_a_long_reason_are_refused(api, server):
    assert ignore(api, server, reason="x" * 201).status_code == 422
    assert api.post(f"{api.base}/servers/{server.id}/certs/ignore",
                    json={"domain": "a.com", "force": True}).status_code == 422
    assert api.delete(f"{api.base}/servers/{server.id}/certs/ignore").status_code == 422


def test_deleting_a_server_deletes_its_ignores_and_only_its_own(api, server, db_session, clock):
    other = crud.add_server(db_session, "web-2")
    for srv in (server, other):
        assert ignore(api, srv).status_code == 200
    assert api.delete(f"{api.root}/superadmin/servers/{server.id}").status_code == 200
    assert rows("mon_cert_ignores", "server_id = ?", (server.id,)) == []
    assert len(rows("mon_cert_ignores", "server_id = ?", (other.id,))) == 1


def test_only_the_superadmin_may_ignore_or_remove(api, server):
    from backend.app import app
    from backend.auth.auth import get_current_admin

    app.dependency_overrides[get_current_admin] = lambda: {"role": "admin", "username": "x"}
    assert ignore(api, server).status_code in (403, 500)
    assert unignore(api, server).status_code in (403, 500)
    assert remove(api, server).status_code in (403, 500)
    assert rows("mon_cert_ignores") == [] and rows("mon_commands") == []


# --- remove from acme.sh auto-renewal -------------------------------------------------

def test_a_remove_is_queued_delivered_and_ignores_the_certificate_when_it_succeeds(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 3)])
    assert len(cert_messages()) == 1

    resp = remove(api, server)
    assert resp.status_code == 200 and resp.json()["status"] == "pending"
    cid = resp.json()["id"]
    row = command(cid)
    assert row["type"] == "cert_remove" and row["status"] == "pending" and row["requested_by"] == "root"

    answer = agent.tick()
    assert answer["commands"] == [{"id": cid, "type": "cert_remove", "args": {"domain": "panel.example.com"}}]
    assert rows("mon_cert_ignores") == []                   # nothing yet: the agent hasn't answered

    agent.tick(results=[{"id": cid, "status": "ok", "exit_code": 0, "output": "removed",
                         "finished_at": "2026-12-12T08:01:00Z"}],
               certs=[cert(clock, 3, renewable=False, auto_renew=False)])
    assert command(cid)["status"] == "ok"
    (ignored,) = rows("mon_cert_ignores")
    assert (ignored["server_id"], ignored["domain"]) == (server.id, "panel.example.com")
    assert ignored["ignored_by"] == "auto: removed from acme.sh"
    assert ignored["reason"] == "removed from auto-renewal" and ignored["ignored_at"]

    (event,) = cert_events(server)
    assert event["resolved_at"] is not None and len(cert_messages()) == 1       # closed without a word
    (c,) = api.get(f"{api.base}/certs").json()["certs"]
    assert c["ignored"] is True and c["ignored_by"] == "auto: removed from acme.sh" and c["renewable"] is False
    assert fleet_server(api, server)["certs_min_days"] is None


def test_the_remove_shows_in_the_command_log(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 30)])
    cid = remove(api, server).json()["id"]
    (entry,) = api.get(f"{api.base}/commands", params={"server_id": server.id}).json()["commands"]
    assert entry["id"] == cid and entry["type"] == "cert_remove" and entry["args"] == {"domain": "panel.example.com"}


@pytest.mark.parametrize("status", ["failed", "rejected"])
def test_a_remove_that_did_not_work_ignores_nothing(api, server, agent, clock, status):
    agent.tick(certs=[cert(clock, 3)])
    cid = remove(api, server).json()["id"]
    agent.tick()
    agent.tick(results=[{"id": cid, "status": status, "exit_code": 1, "error": "remove exited with code 1"}])
    assert command(cid)["status"] == status
    assert rows("mon_cert_ignores") == []
    assert cert_events(server)[0]["resolved_at"] is None


def test_an_expired_remove_ignores_nothing(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 3)])
    cid = remove(api, server).json()["id"]
    clock.advance(minutes=16)
    agent.send()
    assert command(cid)["status"] == "expired" and rows("mon_cert_ignores") == []


def test_a_repeated_ok_result_does_not_change_the_ignore(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 30)])
    cid = remove(api, server).json()["id"]
    agent.tick()
    agent.tick(results=[{"id": cid, "status": "ok", "exit_code": 0}])
    unignore(api, server)
    agent.tick(results=[{"id": cid, "status": "ok", "exit_code": 0}])      # redelivered report
    assert rows("mon_cert_ignores") == []


def test_a_persons_own_ignore_is_not_overwritten_by_the_automatic_one(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 30)])
    ignore(api, server, reason="mine")
    cid = remove(api, server).json()["id"]
    agent.tick()
    agent.tick(results=[{"id": cid, "status": "ok", "exit_code": 0}])
    (row,) = rows("mon_cert_ignores")
    assert row["ignored_by"] == "root" and row["reason"] == "mine"


def test_only_acme_sh_certificates_can_be_removed(api, server, clock):
    a = Agent(clock, server, caps=ALL_CAPS)
    a.send(certs=[cert(clock, 30, "le.example.com", source="certbot"),
                  cert(clock, 30, "f.example.com", source="file", renewable=False)])
    for domain, source in (("le.example.com", "certbot"), ("f.example.com", "file")):
        resp = remove(api, server, domain)
        assert resp.status_code == 400 and "acme.sh" in resp.json()["detail"] and source in resp.json()["detail"]
    assert rows("mon_commands") == []


def test_a_domain_that_is_not_in_the_scan_is_a_400(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 30)])
    resp = remove(api, server, "unknown.example.com")
    assert resp.status_code == 400 and "latest certificate scan" in resp.json()["detail"]
    assert rows("mon_commands") == []


@pytest.mark.parametrize("domain", ["bad domain", "a;b", "$(id).com", "x" * 300])
def test_a_remove_for_an_odd_domain_is_refused(api, server, agent, clock, domain):
    agent.tick(certs=[cert(clock, 30)])
    assert remove(api, server, domain).status_code in (400, 422)
    assert rows("mon_commands") == []


@pytest.mark.parametrize("caps", [("psi", "reboot", "cert_renew"), ()])
def test_an_agent_without_the_capability_must_be_upgraded_first(api, server, clock, caps):
    a = Agent(clock, server, caps=caps, version="2.0.0")
    a.send(certs=[cert(clock, 30)])
    resp = remove(api, server)
    assert resp.status_code == 400
    assert resp.json()["detail"] == "the agent on this server must be upgraded first (install.sh --upgrade)"
    assert rows("mon_commands") == []


def test_a_renew_and_a_remove_block_each_other(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 30, "a.example.com"), cert(clock, 30, "b.example.com")])
    renew_id = renew(api, server, "a.example.com").json()["id"]
    assert remove(api, server, "b.example.com").status_code == 409
    agent.tick()                                             # delivered is still in flight
    assert remove(api, server, "b.example.com").status_code == 409
    agent.tick(results=[{"id": renew_id, "status": "ok", "exit_code": 0}])

    remove_id = remove(api, server, "b.example.com").json()["id"]
    assert renew(api, server, "a.example.com").status_code == 409
    assert remove(api, server, "a.example.com").status_code == 409
    agent.tick()
    agent.tick(results=[{"id": remove_id, "status": "failed", "exit_code": 1}])
    assert renew(api, server, "a.example.com").status_code == 200


def test_a_remove_on_one_server_does_not_block_another(api, server, agent, clock, db_session):
    other = crud.add_server(db_session, "web-2")
    other_agent = Agent(clock, other, caps=ALL_CAPS)
    other_agent.send(certs=[cert(clock, 30)])
    agent.tick(certs=[cert(clock, 30)])
    assert remove(api, server).status_code == 200
    assert remove(api, other).status_code == 200


def test_an_unanswered_remove_stops_blocking_after_15_minutes(api, server, agent, clock):
    agent.tick(certs=[cert(clock, 30)])
    remove(api, server)
    clock.advance(minutes=16)
    assert remove(api, server).status_code == 200


def test_the_command_whitelist_has_exactly_three_types():
    assert commands.COMMAND_TYPES == ("reboot", "cert_renew", "cert_remove")


def test_the_ignore_table_is_created_by_init_db(ledger):
    with store.connect() as conn:
        conn.execute("DROP TABLE mon_cert_ignores")
        conn.commit()
    for _ in range(2):                                      # idempotent
        ledger.init_db()
    with store.connect() as conn:
        cols = [(r[1], r[2], r[3], r[5]) for r in conn.execute("PRAGMA table_info(mon_cert_ignores)")]
    assert cols == [("server_id", "INTEGER", 1, 1), ("domain", "TEXT", 1, 2), ("ignored_by", "TEXT", 0, 0),
                    ("ignored_at", "TEXT", 1, 0), ("reason", "TEXT", 0, 0)]
