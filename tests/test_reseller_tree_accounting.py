"""Regression tests for reseller byte conservation and final metering reads."""

import asyncio
import threading
import time
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from backend.bot import db, panel_client, reseller, reseller_billing, reseller_metering
from backend.bot.metering import MeteringError
from backend.bot.reseller import GB, ResellerError
from backend.bot.reseller_bots import sales
from backend.bot.reseller_bots.topups import Quote
from backend.bot.consumption_ledger import BillingDeferred
from backend.db import crud
from backend.db.model import Admins, AdminTrafficLog


def run(coro):
    return asyncio.run(coro)


def test_metered_tree_refuses_to_drop_members_after_a_partial_read(rs, monkeypatch):
    root = rs.make_reseller("root", panels=["p1"])
    first, second = rs.admin("first"), rs.admin("second")
    monkeypatch.setattr("backend.bot.metering.is_metered", lambda admin_id: True)

    async def partial(rows):
        return {first: 100}

    monkeypatch.setattr(reseller_metering, "read_members", partial)
    with pytest.raises(ResellerError) as refused:
        run(reseller_metering.read_for_drop(root, [
            {"admin_id": first, "username": "first", "panel": "p1"},
            {"admin_id": second, "username": "second", "panel": "p1"},
        ]))
    assert refused.value.code == "upstream"


def test_final_metered_read_refuses_to_close_parts_on_a_partial_read(monkeypatch):
    rows = [
        {"admin_id": 1, "username": "first", "panel": "p1"},
        {"admin_id": 2, "username": "second", "panel": "p1"},
    ]
    monkeypatch.setattr(reseller_metering, "_rows", lambda _root: rows)

    async def partial(_rows):
        return {1: 100}

    monkeypatch.setattr(reseller_metering, "read_members", partial)
    with pytest.raises(MeteringError):
        run(reseller_metering.final_readings(99))


def test_startup_recovers_a_stranded_creation_reservation(rs):
    root = rs.make_reseller("root", traffic=10 * GB)
    with rs.db._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE admins SET traffic = traffic - ? WHERE id = ?", (4 * GB, root))
        conn.execute(
            "INSERT INTO reseller_reservations (reseller_id, username, panel, bytes, debited, at) "
            "VALUES (?, 'never-created', 'p1', ?, ?, '2026-12-01T00:00:00+00:00')",
            (root, 4 * GB, 4 * GB),
        )
    db.init_db()
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (root,))["traffic"] == 10 * GB
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_reservations")["n"] == 0


def test_recovery_scan_leaves_an_in_flight_create_alone(rs, monkeypatch):
    root = rs.make_reseller("root", traffic=10 * GB)
    entered, finish = threading.Event(), threading.Event()
    outcome = {}

    async def create_admin(*, username, panel, **kwargs):
        entered.set()
        await asyncio.to_thread(finish.wait, 10)
        rs.admin(username, panel=panel)

    monkeypatch.setattr(panel_client, "create_admin", create_admin)

    def create():
        outcome["row"] = run(reseller.create_member(
            root, username="waiting", password="Passw0rd!x", panel="p1", gb=4,
        ))

    worker = threading.Thread(target=create)
    worker.start()
    assert entered.wait(5)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and rs.one(
        "SELECT COUNT(*) AS n FROM reseller_reservations"
    )["n"] != 1:
        time.sleep(0.01)
    reseller.recover_reservations()
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_reservations")["n"] == 1
    finish.set()
    worker.join(10)
    assert not worker.is_alive()
    assert outcome["row"]["username"] == "waiting"
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (root,))["traffic"] == 6 * GB


def test_legacy_null_grants_in_metered_period_are_not_weekly_billed(rs):
    root = rs.make_reseller("root", telegram_id=900)
    member = rs.make_member(root, "member")
    rs.execute(
        "INSERT INTO metered_accounts (admin_id, username, panel, enabled, enabled_at) "
        "VALUES (?, 'root', 'p1', 1, '2026-11-10T00:00:00+00:00')", (root,),
    )
    rs.execute(
        "INSERT INTO metered_events (admin_id, kind, at) VALUES (?, 'enable', '2026-11-10T00:00:00+00:00')",
        (root,),
    )
    rs.execute(
        "INSERT INTO reseller_grants (reseller_id, admin_id, bytes, source, at, invoice_id) "
        "VALUES (?, ?, ?, 'grant', '2026-11-01T00:00:00+00:00', NULL), "
        "       (?, ?, ?, 'grant', '2026-11-15T00:00:00+00:00', NULL)",
        (root, member, 10 * GB, root, member, 20 * GB),
    )
    result = reseller_billing.bill_one(
        {"reseller_id": root, "username": "root", "telegram_id": 900},
        "r:2026-51", datetime(2026, 12, 18, tzinfo=timezone.utc), 3000,
    )
    assert result.gb == 10
    grants = rs.query("SELECT bytes, invoice_id FROM reseller_grants ORDER BY id")
    assert grants[0]["invoice_id"] == result.invoice_id
    assert grants[1]["invoice_id"] == reseller.METERED_COVERED


def test_sale_reopens_with_password_if_balance_is_spent_during_username_check(rs, monkeypatch):
    root = rs.make_reseller("root", telegram_id=900, traffic=10 * GB)
    member = rs.make_member(root, "existing")
    row = reseller.get_active(root)
    sale_id = sales.create(
        row, 901, "buyer", "Buy3rPass!", Quote(10, 1000, 0, 1000, None), "file-id",
    )

    async def check_taken(_username):
        reseller.grant_volume(root, member, 10)
        return False

    monkeypatch.setattr(panel_client, "check_username_taken", check_taken)
    with pytest.raises(sales.SaleError) as refused:
        run(sales.approve(root, sale_id))
    assert refused.value.code == "insufficient"
    with rs.db._connect() as conn:
        sale = conn.execute("SELECT status, password FROM reseller_sales WHERE id = ?", (sale_id,)).fetchone()
    assert tuple(sale) == ("pending", "Buy3rPass!")
    assert refused.value.missing_bytes == 10 * GB


def test_delete_refuses_to_erase_unsettled_metered_identity(rs):
    root = rs.make_reseller("root")
    with rs.db._connect() as conn:
        conn.execute(
            "INSERT INTO metered_accounts (admin_id, username, panel, enabled) VALUES (?, 'root', 'p1', 1)",
            (root,),
        )
    session = rs.factory()
    try:
        with pytest.raises(BillingDeferred):
            crud.remove_admin(session, root)
        assert session.query(Admins).filter(Admins.id == root).one()
    finally:
        session.close()


def test_stale_admin_model_does_not_overwrite_a_concurrent_transfer(rs):
    admin_id = rs.admin("stale", traffic=100)
    session = rs.factory()
    try:
        admin = session.query(Admins).filter(Admins.id == admin_id).one()
        # Mimic a transfer committed after this ORM object was read.
        session.execute(text("UPDATE admins SET traffic = 30 WHERE id = :id"), {"id": admin_id})
        admin.traffic = 100
        crud.reduce_admin_traffic(session, admin, 10)
        session.expire_all()
        assert session.query(Admins).filter(Admins.id == admin_id).one().traffic == 20
        sale = session.query(AdminTrafficLog).one()
        assert sale.amount == 10
    finally:
        session.close()
