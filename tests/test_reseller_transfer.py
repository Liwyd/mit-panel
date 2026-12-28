"""Transfers preserve the previous contract and only redirect future purchases."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.auth.auth import create_access_token
from backend.bot import db, reseller, reseller_metering, usage_sync
from backend.config import config

GB = 2**30


def auth(username="root", role="superadmin"):
    token = create_access_token({"sub": username, "role": role, "panel": "p1"})
    return {"Authorization": f"Bearer {token}"}


def test_preview_and_confirm_weekly_transfer_with_one_telegram(rs):
    owner = rs.make_reseller("owner", traffic=20*GB, telegram_id=123)
    child = rs.admin("second", traffic=100*GB, telegram_id=123)
    db.set_weekly_mode("owner", "delayed")
    db.set_weekly_mode("second", "delayed")
    db.add_debt("second", 123, 120000)
    invoice = db.create_invoice(telegram_id=123, admin_username="second", amount=400000,
                                description="Previous debt", due_at=None, billing_kind="nontraffic_service")
    url = f"/{config.URLPATH}/superadmin/resellers/{owner}/attach"
    client = TestClient(app)
    body = {"admin_id": child}
    assert client.post(url+"-preview", json=body, headers=auth("owner", "admin")).status_code == 403
    plan = client.post(url+"-preview", json=body, headers=auth()).json()["data"]
    assert plan["debt_toman"] == 120000 and plan["pending_invoices_toman"] == 400000
    assert plan["shared_telegram"] and plan["can_attach"] and not plan["blockers"]
    assert plan["weekly_mode"] == "delayed" and plan["traffic_bytes"] == 100*GB
    assert client.post(url, json=body, headers=auth()).status_code == 409
    assert db.is_weekly_enabled("second") and not reseller.is_member(child)
    body["confirm_transfer"] = True
    assert client.post(url, json=body, headers=auth()).status_code == 200
    assert client.post(url, json=body, headers=auth()).status_code == 409
    assert db.is_weekly_enabled("owner") and not db.is_weekly_enabled("second")
    assert db.get_debt("second") == 120000 and db.get_debt("owner") == 0
    assert db.get_invoice(invoice).status == "pending"
    assert db.get_invoice(invoice).admin_username == "second"
    assert not rs.query("SELECT * FROM reseller_grants")
    assert not rs.query("SELECT * FROM sales")
    assert reseller.member_of(owner, child)["traffic"] == 100*GB
    reseller.grant_volume(owner, child, 15)
    assert reseller.member_of(owner, child)["traffic"] == 115*GB
    assert rs.one("SELECT traffic FROM admins WHERE id=?", (owner,))["traffic"] == 5*GB
    assert not rs.query("SELECT * FROM reseller_grants WHERE invoice_id IS NULL")
    assert not rs.query("SELECT * FROM sales")
    assert len(rs.query("SELECT * FROM invoices")) == 1


def test_transfer_rechecks_pending_receipts_before_changing_billing(rs, monkeypatch):
    owner = rs.make_reseller("owner")
    child = rs.admin("second", traffic=10*GB)
    db.set_weekly_mode("second", "delayed")

    async def pending(*_):
        rs.execute("INSERT INTO topup_requests (admin_telegram_id,admin_username,requested_gb,"
                   "toman_amount,receipt_path,created_at) VALUES (123,'second',100,210000,'test','2026-12-28')")
        return None

    monkeypatch.setattr(reseller_metering, "baseline_for_attach", pending)
    with pytest.raises(reseller.ResellerError, match="210,000"):
        asyncio.run(reseller.attach(owner, child, confirm_transfer=True))
    assert db.is_weekly_enabled("second")
    assert not reseller.is_member(child)


def test_attach_rolls_back_weekly_setting_on_failure(rs, monkeypatch):
    owner = rs.make_reseller("owner")
    child = rs.admin("second", traffic=GB)
    db.set_weekly_mode("second", "delayed")

    def abort(*_):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(reseller_metering, "add_part", abort)
    with pytest.raises(RuntimeError, match="interrupted"):
        asyncio.run(reseller.attach(owner, child, confirm_transfer=True))
    assert db.is_weekly_enabled("second") and not reseller.is_member(child)


def test_member_overdraft_does_not_issue_independent_invoice(rs):
    owner = rs.make_reseller("owner")
    rs.make_member(owner, "second", telegram_id=123)
    db.set_setting("price_per_gb", "2000")
    admin = SimpleNamespace(username="second", telegram_id=123)
    assert usage_sync._issue_invoice(admin, 10*GB, 3*GB) is None
    assert not rs.query("SELECT * FROM invoices")


def test_pending_quota_delivery_blocks_transfer_with_amount(rs):
    owner = rs.make_reseller("owner")
    child = rs.admin("second", telegram_id=200)
    db.create_invoice(telegram_id=200, admin_username="second", amount=32000,
                      traffic_gb=16, description="Deliver quota", due_at=None)
    plan = reseller.preview_attach(owner, child)
    assert not plan["can_attach"]
    assert "32,000" in plan["blockers"][0]


def test_same_telegram_does_not_move_historical_invoice_to_owner_dashboard(rs):
    owner = rs.make_reseller("owner", telegram_id=123)
    child = rs.admin("child", telegram_id=123)
    for name in ("owner", "child"):
        db.create_invoice(telegram_id=123, admin_username=name, amount=10,
                          description="Old debt", due_at=None)
    asyncio.run(reseller.attach(owner, child))
    result = TestClient(app).get(f"/{config.URLPATH}/reseller/invoices", headers=auth("owner", "admin"))
    assert [i["admin_username"] for i in result.json()["data"]] == ["owner"]
    assert len(db.list_pending_invoices(123)) == 2


def test_paid_member_with_legacy_dummy_meter_part_is_not_permanently_stuck(rs):
    from backend.db import crud
    from backend.bot.consumption_ledger import BillingDeferred

    owner = rs.make_reseller("owner", telegram_id=123)
    child = rs.make_member(owner, "child", telegram_id=123)
    rs.execute("INSERT INTO reseller_meter_parts(reseller_id,admin_id,last_raw) VALUES(?,?,0)", (owner,child))
    db.add_debt("child", 123, 300)
    with rs.factory() as session, pytest.raises(BillingDeferred):
        crud.remove_admin(session, child)
    db.clear_debt("child")
    with rs.factory() as session:
        assert crud.remove_admin(session, child)


def test_main_login_transfer_rehearsal(rs):
    owner = rs.make_reseller("owner", traffic=2000*GB, telegram_id=123)
    rs.make_member(owner, "existing")
    db.set_weekly_mode("owner", "delayed")
    client = TestClient(app)
    base = f"/{config.URLPATH}/reseller"
    response = client.put(base+"/settings", json={"branding_enabled": False}, headers=auth("owner", "admin"))
    assert response.status_code == 200
    db.init_db()
    for index in range(6):
        username = f"second{index}"
        child = rs.admin(username, traffic=(index+1)*GB, telegram_id=123)
        if index >= 3:
            db.set_weekly_mode(username, "delayed")
        asyncio.run(reseller.attach(owner, child, confirm_transfer=True))
        assert not db.is_weekly_enabled(username)
        assert reseller.member_of(owner, child)["traffic"] == (index+1)*GB
        assert not reseller.requires_branded_login(username)
        assert client.get(base+"/me", headers=auth(username, "admin")).json()["detail"] == "Reseller access required"
    assert db.is_weekly_enabled("owner") and len(reseller.descendants(owner)) == 7
    reseller.grant_volume(owner, child, 1000)
    with pytest.raises(reseller.ResellerError):
        reseller.grant_volume(owner, child, 1001)
    assert reseller.billing_info(owner) == ("prepaid", 1000*GB)
    assert not rs.query("SELECT * FROM reseller_grants WHERE invoice_id IS NULL")
    assert not rs.query("SELECT * FROM invoices")


def test_metered_member_capacity_does_not_reduce_real_weekly_usage(rs):
    from datetime import datetime, timezone
    from backend.bot import metering, profit

    owner = rs.make_reseller("owner", traffic=0, telegram_id=123)
    child = rs.make_member(owner, "second", traffic=500*GB)
    now = datetime(2027, 1, 1, 8, tzinfo=timezone.utc)
    with db._connect() as conn:
        conn.execute("INSERT INTO metered_accounts(admin_id,username,panel,enabled,last_raw) "
                     "VALUES (?,'owner','p1',1,?)", (owner, 30*GB))
        reseller_metering.add_part(conn, owner, child, 100*GB)
    db.grant_admin_traffic(username="second", amount_gb=10000, source_type="manual_grant", source_id="limit")
    [capacity] = db.list_sales_for("second")
    assert capacity.method == db.METERED_CAPACITY_METHOD
    bucket = profit._new_bucket()
    profit._add(bucket, capacity)
    assert bucket["gb_sold"] == bucket["gb_free"] == bucket["revenue"] == 0
    with db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert reseller_metering.fold(conn, owner, {child: 170*GB}, now) == 70*GB
        stamp = metering.week_stamp(now)
        bill = metering.settle(conn, owner, stamp, now, 2000)
        assert bill.amount == 200000 and bill.covered == 0
        assert metering.settle(conn, owner, stamp, now, 2000).skipped
    assert [i["admin_username"] for i in rs.query("SELECT * FROM invoices")] == ["owner"]


def test_negative_quota_preview_estimates_cost_without_creating_debt(rs):
    owner = rs.make_reseller("owner")
    child = rs.admin("second", traffic=-5*GB)
    db.set_setting("price_per_gb", "2000")
    plan = reseller.preview_attach(owner, child)
    assert not plan["can_attach"] and "10,000" in plan["blockers"][0]
    assert not db.get_debt("second")
