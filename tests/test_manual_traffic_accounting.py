"""Split manual invoices preserve the original delivery cost across payment channels."""

import asyncio
from datetime import datetime, timezone

import pytest

from backend.bot import approvals, bills, profit
from scripts.reconcile_sales_ledger import ReconciliationError, _fetch_and_validate


class Bot:
    async def send_message(self, *args, **kwargs):
        pass


@pytest.fixture
def dated_ledger(ledger, monkeypatch):
    class Clock(datetime):
        day = 1

        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, cls.day, 12, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(ledger, "datetime", Clock)
    with ledger._connect() as conn:
        conn.execute(
            "CREATE TABLE admins (id INTEGER PRIMARY KEY, telegram_id INTEGER, "
            "username TEXT UNIQUE, traffic INTEGER DEFAULT 0, initial_traffic INTEGER DEFAULT 0)"
        )
        conn.execute("INSERT INTO admins (telegram_id, username) VALUES (111, 'panel')")
    return ledger, Clock


def _invoice(ledger, gb, amount, allocations=None):
    return ledger.create_invoice(
        telegram_id=111, amount=amount, description="manual", due_at=None,
        admin_username="panel", billing_kind="manual_traffic", sold_gb=gb,
        manual_grant_allocations=allocations,
    )


def _pay(ledger, invoice_id, amount, channel):
    if channel == "receipt":
        request = ledger.create_request(
            admin_telegram_id=111, admin_username=None, requested_gb=0,
            toman_amount=amount, receipt_path="", kind="invoice", invoice_id=invoice_id,
        )
        assert asyncio.run(approvals.approve_request(Bot(), request, 999)).ok
    elif channel == "wallet":
        ledger.add_wallet_balance(111, amount)
        ledger.pay_invoice_from_wallet(
            invoice_id=invoice_id, telegram_id=111, amount=amount, list_amount=amount,
            source_id=f"offer-{invoice_id}",
        )
    else:
        bill = next(b for b in bills.open_bills(111) if b.invoice_id == invoice_id)
        assert bills.mark_paid(bill)


def _sales(ledger):
    with ledger._connect() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM sales ORDER BY id")]


@pytest.mark.parametrize("channels", [
    ("receipt", "wallet"), ("wallet", "manual"), ("manual", "receipt"),
])
def test_split_and_future_delivery_keep_cost_once(dated_ledger, monkeypatch, channels):
    ledger, clock = dated_ledger
    ledger.grant_admin_traffic(
        username="panel", amount_gb=5100, source_type="manual_grant", source_id="initial",
    )
    grant_id = _sales(ledger)[0]["id"]
    first = _invoice(ledger, 2000, 100_000, [{"source_grant_sale_id": grant_id, "gb": 2000}])
    second = _invoice(ledger, 3100, 200_000, [{"source_grant_sale_id": grant_id, "gb": 3100}])
    with pytest.raises(ValueError):
        _invoice(ledger, 1, 100, [{"source_grant_sale_id": grant_id, "gb": 1}])
    with pytest.raises(ValueError):
        ledger.create_invoice(
            telegram_id=111, amount=100, description="legacy", due_at=None,
            admin_username="panel", billing_kind="delivered_traffic",
            sold_gb=5100, source_grant_sale_id=grant_id,
        )
    clock.day = 3
    _pay(ledger, first, 100_000, channels[0])
    clock.day = 4
    _pay(ledger, second, 200_000, channels[1])
    future = _invoice(ledger, 100, 10_000)
    _pay(ledger, future, 10_000, "manual")
    clock.day = 5
    ledger.grant_admin_traffic(
        username="panel", amount_gb=100, source_type="manual_grant", source_id="future",
        allocate_invoice_id=future,
    )
    # Replaying the same delivery cannot grant or reverse a second time.
    replay = ledger.grant_admin_traffic(
        username="panel", amount_gb=100, source_type="manual_grant", source_id="future",
        allocate_invoice_id=future,
    )
    assert replay["replayed"]

    rows = _sales(ledger)
    invoices = [r for r in rows if r["method"] == "invoice"]
    reversals = [r for r in rows if r["method"] == "grant_reversal"]
    assert sorted((r["gb"], r["amount"]) for r in invoices) == [
        (100, 10_000), (2000, 100_000), (3100, 200_000),
    ]
    assert sorted(r["gb"] for r in reversals) == [-3100, -2000, -100]
    assert sum(r["gb"] for r in rows) == 5200
    assert all(r["revenue_class"] == "traffic" for r in invoices)
    assert sorted(r["created_at"][:10] for r in reversals) == [
        "2026-01-03", "2026-01-04", "2026-01-05",
    ]
    # Different costs on each date exercise the reversal timing. A future
    # invoice is priced at payment and its later delivery cancels its own grant.
    monkeypatch.setattr(profit, "cost_history", lambda: [
        {"start_date": "2026-01-03", "cost_per_gb": 20},
        {"start_date": "2026-01-04", "cost_per_gb": 30},
        {"start_date": "2026-01-05", "cost_per_gb": 40},
    ])
    monkeypatch.setattr(profit, "_legacy_cost", lambda: 10)
    monkeypatch.setattr(profit, "traffic_multiplier", lambda: 1)
    bucket = profit._new_bucket()
    for sale in ledger.list_sales_since(""):
        profit._add(bucket, sale)
    figures = profit._figures(bucket, 10)
    assert figures["cost"] == 54_000
    assert figures["revenue"] == 310_000
    assert figures["gb_sold"] == 5200
    assert figures["gb_free"] == 0


def test_historical_reconciliation_refuses_manual_invoice_and_allocated_grant(dated_ledger):
    ledger, _ = dated_ledger
    ledger.grant_admin_traffic(
        username="panel", amount_gb=5100, source_type="manual_grant", source_id="initial",
    )
    grant_id = _sales(ledger)[0]["id"]
    invoice = _invoice(ledger, 2000, 100_000, [{"source_grant_sale_id": grant_id, "gb": 2000}])
    with ledger._connect() as conn:
        with pytest.raises(ReconciliationError, match="manual traffic"):
            _fetch_and_validate(conn, {"invoice_id": invoice})
        with pytest.raises(ReconciliationError, match="manual invoice allocations"):
            _fetch_and_validate(conn, {"kind": "invoice_from_grant", "grant_sale_id": grant_id})
        with pytest.raises(ReconciliationError, match="manual invoice allocations"):
            _fetch_and_validate(conn, {"kind": "bf_gift_split", "sale_id": grant_id})


def test_fifo_grant_before_payment_and_cancelled_reservation(dated_ledger):
    ledger, clock = dated_ledger
    first = _invoice(ledger, 2000, 100_000)
    second = _invoice(ledger, 3100, 200_000)
    clock.day = 2
    result = ledger.grant_admin_traffic(
        username="panel", amount_gb=5100, source_type="manual_grant", source_id="fifo",
        allocate_outstanding=True,
    )
    assert result["allocations"] == [
        {"invoice_id": first, "gb": 2000}, {"invoice_id": second, "gb": 3100},
    ]
    assert len(_sales(ledger)) == 1
    assert ledger.cancel_invoice(second)
    # Cancelling a pending invoice releases its share for another invoice.
    grant_id = _sales(ledger)[0]["id"]
    assert ledger.list_unreclassified_grants("panel", sold_gb=5100) == []
    replacement = _invoice(ledger, 3100, 210_000, [
        {"source_grant_sale_id": grant_id, "gb": 3100},
    ])
    clock.day = 3
    _pay(ledger, first, 100_000, "manual")
    clock.day = 4
    _pay(ledger, replacement, 210_000, "receipt")
    rows = _sales(ledger)
    assert sum(r["gb"] for r in rows) == 5100
    assert sorted(r["gb"] for r in rows if r["method"] == "grant_reversal") == [-3100, -2000]
    assert ledger.list_unreclassified_grants("panel") == []
