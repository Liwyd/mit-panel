"""Compatibility checks for invoices and delayed settlement."""

import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.bot import db, weekly
from backend.bot.routers import topup

STAMP = "2026-42"


def test_consumption_invoice_uniqueness_is_enforced(ledger):
    db.create_invoice(
        telegram_id=1, amount=100, description="x", due_at=None,
        admin_username="fuad", week_stamp=STAMP,
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.create_invoice(
            telegram_id=1, amount=100, description="y", due_at=None,
            admin_username="fuad", week_stamp=STAMP,
        )
    # A different week, or a panel-less invoice, is unaffected.
    db.create_invoice(
        telegram_id=1, amount=100, description="x", due_at=None,
        admin_username="fuad", week_stamp="2026-43",
    )
    db.create_invoice(telegram_id=1, amount=100, description="hand", due_at=None)


def test_idempotency_match_is_exact_not_a_substring(ledger):
    db.create_invoice(
        telegram_id=1, amount=100, description="x", due_at=None,
        admin_username="fuad", week_stamp="2026-41",
    )
    assert db.consumption_invoice_exists("fuad", "2026-41")
    assert not db.consumption_invoice_exists("fuadx", "2026-41")
    assert not db.consumption_invoice_exists("fuad", "2026-42")


def test_delayed_topup_bills_full_price_and_friday_settles_existing_debt(ledger, monkeypatch):
    with ledger._connect() as conn:
        conn.execute(
            "CREATE TABLE admins (id INTEGER PRIMARY KEY, telegram_id INTEGER, username TEXT, "
            "traffic INTEGER, initial_traffic INTEGER)"
        )
        conn.execute("INSERT INTO admins VALUES (1, 123, 'reseller', 0, 0)")
    ledger.set_weekly_mode("reseller", "delayed")
    grant = AsyncMock(side_effect=AssertionError("topup must be one local transaction"))
    monkeypatch.setattr(topup.panel_client, "topup", grant)
    monkeypatch.setattr(topup.consumption, "grant", AsyncMock(side_effect=AssertionError("wrong mode")))
    call = SimpleNamespace(
        id="weekly-offer-1", from_user=SimpleNamespace(id=123), answer=AsyncMock(),
        message=SimpleNamespace(message_id=22, answer=AsyncMock()),
    )
    state = SimpleNamespace(get_data=AsyncMock(return_value={
        "panel_username": "reseller", "total_price": 123_000, "amount_gb": 1024,
        "payment_attempt_id": "weekly-offer-1", "payment_methods_message_id": 22,
    }), clear=AsyncMock())
    bot = SimpleNamespace(send_message=AsyncMock())

    asyncio.run(topup.pay_weekly_credit(call, state, bot))
    grant.assert_not_awaited()
    assert ledger.get_debt("reseller") == 123_000
    assert ledger.list_pending_invoices() == []


def _wallet_topup_call():
    return SimpleNamespace(
        id="callback-1", from_user=SimpleNamespace(id=123), answer=AsyncMock(),
        message=SimpleNamespace(message_id=22, answer=AsyncMock()),
    )


def _wallet_topup_state():
    return SimpleNamespace(
        get_data=AsyncMock(return_value={
            "panel_username": "reseller", "total_price": 100_000, "amount_gb": 50,
            "payment_attempt_id": "offer-1", "payment_methods_message_id": 22,
        }),
        clear=AsyncMock(), update_data=AsyncMock(),
    )


def test_wallet_topup_debit_and_sale_complete_once_for_a_stable_offer(ledger, monkeypatch):
    with ledger._connect() as conn:
        conn.execute(
            "CREATE TABLE admins (id INTEGER PRIMARY KEY, telegram_id INTEGER, username TEXT, "
            "traffic INTEGER, initial_traffic INTEGER)"
        )
        conn.execute("INSERT INTO admins VALUES (1, 123, 'reseller', 0, 0)")
    ledger.add_wallet_balance(123, 100_000)
    grant = AsyncMock(side_effect=AssertionError("topup must be one local transaction"))
    monkeypatch.setattr(topup.panel_client, "topup", grant)
    monkeypatch.setattr(topup, "settings", SimpleNamespace(superadmin_id_list=[]))
    topup._in_flight_payments.discard(123)
    call, state = _wallet_topup_call(), _wallet_topup_state()
    bot = SimpleNamespace(send_message=AsyncMock())

    asyncio.run(topup.pay_from_wallet(call, state, bot))
    # A redelivered callback with the same durable offer identity cannot debit
    # or grant twice, even after the handler has left its in-memory guard.
    asyncio.run(topup.pay_from_wallet(call, state, bot))

    grant.assert_not_awaited()
    assert ledger.get_wallet_balance(123) == 0
    [sale] = ledger.list_sales_since("")
    assert (sale.amount, sale.gb, sale.method, sale.source_id) == (
        100_000, 50, "wallet", "offer-1:sale"
    )
    with ledger._connect() as conn:
        op = conn.execute(
            "SELECT status FROM financial_operations WHERE source_type = 'wallet_offer'"
        ).fetchone()
    assert op["status"] == "completed"


def test_empty_debt_settlement_credits_excess_only_once_and_pins_amount(ledger):
    kwargs = dict(
        telegram_id=123, username="reseller", payment_amount=500,
        source_type="manual_payment", source_id="receipt-1",
    )
    assert ledger.settle_weekly_debt(**kwargs) == (0, 0, 500)
    assert ledger.settle_weekly_debt(**kwargs) == (0, 0, 500)
    assert ledger.get_wallet_balance(123) == 500
    with pytest.raises(ValueError, match="conflicting settlement intent"):
        ledger.settle_weekly_debt(**{**kwargs, "payment_amount": 501})
    assert ledger.get_wallet_balance(123) == 500


def test_partial_settlement_and_wallet_excess_replay_as_one_event(ledger):
    ledger.add_debt("reseller", 123, 400)
    kwargs = dict(
        telegram_id=123, username="reseller", payment_amount=600,
        source_type="manual_payment", source_id="receipt-2",
    )
    assert ledger.settle_weekly_debt(**kwargs) == (0, 400, 200)
    assert ledger.settle_weekly_debt(**kwargs) == (0, 400, 200)
    assert ledger.get_debt("reseller") == 0
    assert ledger.get_wallet_balance(123) == 200
    [settlement] = ledger.list_sales_since("")
    assert (settlement.method, settlement.amount) == ("settlement", 400)


def test_supervised_restarts_a_crashed_runner(monkeypatch):
    from backend.bot import service

    monkeypatch.setattr(service, "SUPERVISOR_RESTART_DELAY", 0.001)
    calls = []

    async def crashy():
        calls.append(1)
        if len(calls) >= 2:
            raise asyncio.CancelledError
        raise RuntimeError("boom")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(service._supervised("crashy", crashy))
    assert len(calls) == 2


def test_supervised_restarts_a_normally_returning_runner(monkeypatch):
    from backend.bot import service

    monkeypatch.setattr(service, "SUPERVISOR_RESTART_DELAY", 0.001)
    calls = []

    async def returns():
        calls.append(1)
        if len(calls) >= 2:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(service._supervised("returns", returns))
    assert len(calls) == 2
