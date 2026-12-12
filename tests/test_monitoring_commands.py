"""The command channel: certificate renewal, reboot, expiry, the audit log."""

from datetime import timedelta

import pytest

from backend.config import config
from backend.db import crud
from backend.services.monitoring import ingest, store
from tests.mon_support import Agent, rows

HEARTBEAT = f"/{config.URLPATH}/agent/heartbeat"
CERT = {"domain": "panel.example.com", "path": "/etc/ssl/panel.pem", "not_after": "2027-03-01T00:00:00Z",
        "renewable": True, "auto_renew": True, "source": "acme.sh", "sans": ["panel.example.com"]}


def renew(api, server, domain="panel.example.com", force=False):
    return api.post(f"{api.base}/servers/{server.id}/certs/renew", json={"domain": domain, "force": force})


def command(command_id):
    (row,) = rows("mon_commands", "id = ?", (command_id,))
    return row


@pytest.fixture()
def agent(api, server, clock):
    a = Agent(clock, server)
    a.send(certs=[CERT])
    return a


def test_a_renew_is_pending_then_delivered_then_closed_by_the_result(api, server, agent):
    resp = renew(api, server, force=True)
    assert resp.status_code == 200
    cid = resp.json()["id"]
    assert command(cid)["status"] == "pending" and command(cid)["requested_by"] == "root"

    answer = agent.tick()
    assert answer["commands"] == [{"id": cid, "type": "cert_renew",
                                   "args": {"domain": "panel.example.com", "force": True}}]
    assert command(cid)["status"] == "delivered" and command(cid)["delivered_at"]

    # not answered yet: it is sent again (at-least-once)
    assert agent.tick()["commands"][0]["id"] == cid

    answer = agent.tick(results=[{"id": cid, "status": "ok", "exit_code": 0, "output": "renewed",
                                  "finished_at": "2026-12-12T08:01:00Z"}])
    assert answer["commands"] == []
    done = command(cid)
    assert done["status"] == "ok" and done["exit_code"] == 0 and done["output"] == "renewed"
    assert agent.tick()["commands"] == []


def test_a_failed_result_is_recorded_with_its_error(api, server, agent):
    cid = renew(api, server).json()["id"]
    agent.tick()
    agent.tick(results=[{"id": cid, "status": "failed", "exit_code": 1, "error": "rate limited",
                         "output": "token=abc123 something"}])
    row = command(cid)
    assert row["status"] == "failed" and row["error"] == "rate limited"
    assert "abc123" not in row["output"] and "[redacted]" in row["output"]


def test_a_rejected_result_is_final(api, server, agent):
    cid = renew(api, server).json()["id"]
    agent.tick()
    agent.tick(results=[{"id": cid, "status": "rejected", "error": "not renewable"}])
    assert command(cid)["status"] == "rejected"


def test_a_second_renew_while_one_is_pending_is_a_409(api, server, agent):
    assert renew(api, server).status_code == 200
    assert renew(api, server).status_code == 409
    agent.tick()                                   # delivered is still in flight
    assert renew(api, server).status_code == 409


def test_a_new_renew_is_allowed_once_the_first_finished(api, server, agent):
    cid = renew(api, server).json()["id"]
    agent.tick()
    agent.tick(results=[{"id": cid, "status": "ok", "exit_code": 0}])
    assert renew(api, server).status_code == 200


@pytest.mark.parametrize("domain", ["unknown.example.com", "bad domain", "a;b", "x" * 300, "$(id).com"])
def test_a_domain_outside_the_scan_or_with_odd_characters_is_a_400(api, server, agent, domain):
    assert renew(api, server, domain).status_code in (400, 422)
    assert rows("mon_commands") == []


def test_a_certificate_the_agent_cannot_renew_is_a_400(api, server, clock):
    a = Agent(clock, server)
    a.send(certs=[{**CERT, "renewable": False, "source": "file"}])
    assert renew(api, server).status_code == 400


def test_an_agent_without_the_capability_is_a_400(api, server, clock):
    a = Agent(clock, server, caps=("psi",))
    a.send(certs=[CERT])
    assert renew(api, server).status_code == 400


def test_an_unknown_server_is_a_404(api):
    assert api.post(f"{api.base}/servers/999/certs/renew", json={"domain": "a.com"}).status_code == 404


def test_a_command_nobody_picks_up_expires_after_15_minutes(api, server, agent, clock):
    cid = renew(api, server).json()["id"]
    clock.advance(minutes=16)
    answer = agent.send()
    assert answer["commands"] == []
    row = command(cid)
    assert row["status"] == "expired" and row["delivered_at"] is None
    assert renew(api, server).status_code == 200      # and it no longer blocks a new one


def test_a_delivered_command_without_a_result_expires_after_an_hour(api, server, agent, clock):
    cid = renew(api, server).json()["id"]
    agent.tick()
    clock.advance(minutes=61)
    assert agent.send()["commands"] == []
    assert command(cid)["status"] == "expired"


def test_a_result_for_another_servers_command_is_ignored(api, server, agent, db_session, clock):
    other = crud.add_server(db_session, "web-2")
    cid = renew(api, server).json()["id"]
    Agent(clock, other).send(results=[{"id": cid, "status": "ok", "exit_code": 0}])
    assert command(cid)["status"] == "pending"


def test_a_repeated_result_changes_nothing(api, server, agent):
    cid = renew(api, server).json()["id"]
    agent.tick()
    agent.tick(results=[{"id": cid, "status": "ok", "exit_code": 0, "output": "first"}])
    agent.tick(results=[{"id": cid, "status": "failed", "exit_code": 9, "output": "second"}])
    assert command(cid)["status"] == "ok" and command(cid)["output"] == "first"


def test_the_command_log_lists_requests_newest_first(api, server, agent):
    cid = renew(api, server).json()["id"]
    body = api.get(f"{api.base}/commands", params={"server_id": server.id}).json()
    assert body["commands"][0]["id"] == cid and body["commands"][0]["args"]["domain"] == "panel.example.com"


# --- reboot ------------------------------------------------------------------

def reboot(api, server):
    return api.post(f"{api.root}/superadmin/servers/{server.id}/reboot")


def test_a_v1_agent_gets_the_reboot_through_the_legacy_flag_once(api, server, db_session):
    v1 = {"cpu_percent": 1, "cpu_cores": 1, "ram_used": 1, "ram_total": 2, "swap_used": 0, "swap_total": 0,
          "disk_used": 1, "disk_total": 2}
    assert api.post(HEARTBEAT, json=v1, headers={"X-Agent-Token": server.token}).json() == {"reboot": False}
    assert reboot(api, server).status_code == 200
    (row,) = rows("mon_commands")
    assert row["type"] == "reboot" and row["status"] == "pending" and row["requested_by"] == "root"

    assert api.post(HEARTBEAT, json=v1, headers={"X-Agent-Token": server.token}).json() == {"reboot": True}
    assert api.post(HEARTBEAT, json=v1, headers={"X-Agent-Token": server.token}).json() == {"reboot": False}
    assert command(row["id"])["status"] == "delivered"
    assert "legacy" in command(row["id"])["output"]


def test_a_v2_agent_gets_the_reboot_as_a_command_and_never_the_legacy_flag(api, server, clock, db_session):
    agent = Agent(clock, server)
    agent.send()
    assert reboot(api, server).status_code == 200
    (row,) = rows("mon_commands")

    answer = agent.tick()
    assert answer["reboot"] is False
    assert answer["commands"] == [{"id": row["id"], "type": "reboot", "args": {}}]
    db_session.expire_all()
    assert crud.get_server_by_id(db_session, server.id).reboot_requested is False   # cleared, not sent

    answer = agent.tick(results=[{"id": row["id"], "status": "ok", "exit_code": 0}])
    assert answer["commands"] == [] and answer["reboot"] is False
    assert command(row["id"])["status"] == "ok"


def test_a_v2_agent_that_cannot_take_commands_falls_back_to_the_legacy_flag(api, server, clock):
    agent = Agent(clock, server, caps=("psi",))
    agent.send()
    reboot(api, server)
    answer = agent.tick()
    assert answer["reboot"] is True and answer["commands"] == []
    assert agent.tick()["reboot"] is False


def test_asking_twice_does_not_queue_two_reboots(api, server, clock):
    Agent(clock, server).send()
    reboot(api, server)
    reboot(api, server)
    assert len(rows("mon_commands")) == 1


def test_rebooting_an_unknown_server_is_a_404(api):
    assert api.post(f"{api.root}/superadmin/servers/404/reboot").status_code == 404
    assert rows("mon_commands") == []
