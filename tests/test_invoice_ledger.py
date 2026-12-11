"""A paid invoice goes into the sales ledger under its panel.

An invoice used to be booked with no panel and 0 GB unless paying it granted
traffic, so the profit report showed its money as «بدون پنل» with no cost —
100% profit — while the panel it was for looked like a loss. Every payment
path (card receipt, «پرداخت شد», Black Friday wallet) now books the panel and
the GB the invoice sold through `db.invoice_ledger_fields`.
"""

from __future__ import annotations

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest

from backend.bot import approvals, bills


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))


def _invoice_sales(ledger):
    return [
        (s.username, s.gb, s.amount)
        for s in ledger.list_sales_since("")
        if s.method == "invoice"
    ]


def _seed_admin(ledger, username: str, telegram_id: int = 111):
    with ledger._connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS admins (id INTEGER PRIMARY KEY, telegram_id INTEGER, "
            "username TEXT UNIQUE, traffic INTEGER DEFAULT 0, initial_traffic INTEGER DEFAULT 0)"
        )
        conn.execute(
            "INSERT OR IGNORE INTO admins (telegram_id, username, traffic, initial_traffic) "
            "VALUES (?, ?, 0, 0)", (telegram_id, username),
        )


def _pay_by_receipt(ledger, invoice_id, monkeypatch):
    topup = AsyncMock()
    request = ledger.create_request(
        admin_telegram_id=111,
        admin_username=None,
        requested_gb=0,
        toman_amount=ledger.get_invoice(invoice_id).amount,
        receipt_path="",
        kind="invoice",
        invoice_id=invoice_id,
    )
    assert asyncio.run(approvals.approve_request(FakeBot(), request, 999)).ok
    return topup


def test_ledger_fields_for_every_kind_of_invoice(ledger):
    _seed_admin(ledger, "hoss", telegram_id=1)
    hand = ledger.get_invoice(ledger.create_invoice(
        telegram_id=1, amount=10, description="x", due_at=None, admin_username="kara"))
    usage = ledger.get_invoice(ledger.create_invoice(
        telegram_id=1, amount=10, description="x", due_at=None, admin_username="hkab",
        usage_gb=86.4))
    grant = ledger.get_invoice(ledger.create_invoice(
        telegram_id=1, amount=10, description="x", due_at=None, admin_username="fuad",
        traffic_gb=50))
    loose = ledger.get_invoice(ledger.create_invoice(
        telegram_id=1, amount=10, description="x", due_at=None))
    ledger.record_sale(telegram_id=1, username="hoss", gb=2000, amount=0, method="grant")
    [grant_row] = ledger.list_sales_since("")
    delivered = ledger.get_invoice(ledger.create_invoice(
        telegram_id=1, amount=10, description="delivered", due_at=None,
        admin_username="hoss", billing_kind="delivered_traffic", sold_gb=2000,
        source_grant_sale_id=grant_row.id))
    service = ledger.get_invoice(ledger.create_invoice(
        telegram_id=1, amount=10, description="service", due_at=None,
        admin_username="sorena", billing_kind="nontraffic_service"))

    assert ledger.invoice_ledger_fields(hand, grants_gb=False) == ("kara", 0.0)
    assert ledger.invoice_ledger_fields(usage, grants_gb=False) == ("hkab", 86.4)
    assert ledger.invoice_ledger_fields(grant, grants_gb=True) == ("fuad", 50.0)
    assert ledger.invoice_ledger_fields(loose, grants_gb=False) == (None, 0.0)
    assert ledger.invoice_ledger_fields(None, grants_gb=False) == (None, 0.0)
    assert ledger.invoice_ledger_fields(delivered, grants_gb=False) == ("hoss", 2000.0)
    assert ledger.invoice_revenue_class(delivered, grants_gb=False) == "traffic"
    assert ledger.invoice_ledger_fields(service, grants_gb=False) == ("sorena", 0.0)
    assert ledger.invoice_revenue_class(service, grants_gb=False) == "service"


def test_a_hand_raised_invoice_is_booked_under_its_panel(ledger, monkeypatch):
    invoice = ledger.create_invoice(
        telegram_id=111, amount=1_300_000, description="شارژ پنل ۵۰۰ گیگ",
        due_at=None, admin_username="mehranz",
    )
    topup = _pay_by_receipt(ledger, invoice, monkeypatch)
    assert topup.await_count == 0  # it grants nothing
    assert _invoice_sales(ledger) == [("mehranz", 0.0, 1_300_000)]


def test_a_usage_invoice_is_costed_with_the_gb_it_bills(ledger, monkeypatch):
    invoice = ledger.create_invoice(
        telegram_id=111, amount=250_545, description="مصرف هفتگی پنل Hkab",
        due_at=None, admin_username="Hkab", usage_gb=86.4,
    )
    topup = _pay_by_receipt(ledger, invoice, monkeypatch)
    assert topup.await_count == 0  # the traffic was used already
    assert _invoice_sales(ledger) == [("Hkab", 86.4, 250_545)]


def test_an_invoice_that_grants_traffic_keeps_its_gb(ledger, monkeypatch):
    _seed_admin(ledger, "fuad")
    invoice = ledger.create_invoice(
        telegram_id=111, amount=100_000, description="x", due_at=None,
        admin_username="fuad", traffic_gb=40,
    )
    topup = _pay_by_receipt(ledger, invoice, monkeypatch)
    assert topup.await_count == 0  # the local quota grant is in the same SQLite transaction
    with ledger._connect() as conn:
        admin = conn.execute("SELECT traffic, initial_traffic FROM admins WHERE username='fuad'").fetchone()
    assert tuple(admin) == (40 * 1024**3, 40 * 1024**3)
    assert _invoice_sales(ledger) == [("fuad", 40.0, 100_000)]


def test_marking_an_invoice_paid_books_it_under_its_panel(ledger):
    invoice = ledger.create_invoice(
        telegram_id=111, amount=500_000, description="بدهی پنل ۲۰۰ گیگ",
        due_at=None, admin_username="saedport", usage_gb=0,
    )
    bill = next(b for b in bills.open_bills(111) if b.invoice_id == invoice)
    assert bills.mark_paid(bill) is not None
    assert _invoice_sales(ledger) == [("saedport", 0.0, 500_000)]
    assert ledger.list_cash_receipts_since("")[0]["amount"] == 500_000


def test_only_an_invoice_with_no_panel_stays_panel_less(ledger):
    invoice = ledger.create_invoice(
        telegram_id=111, amount=292_350, description="نگهداری ربات", due_at=None,
    )
    bill = next(b for b in bills.open_bills(111) if b.invoice_id == invoice)
    bills.mark_paid(bill)
    assert _invoice_sales(ledger) == [(None, 0.0, 292_350)]


def test_previously_delivered_traffic_invoice_tracks_sale_without_reattribution(ledger):
    _seed_admin(ledger, "hoss")
    ledger.record_sale(telegram_id=111, username="hoss", gb=2000, amount=0, method="grant")
    [grant] = ledger.list_sales_since("")
    invoice = ledger.create_invoice(
        telegram_id=111, amount=4_000_000, description="delivered config",
        due_at=None, admin_username="hoss", billing_kind="delivered_traffic", sold_gb=2000,
        source_grant_sale_id=grant.id,
    )
    bill = next(b for b in bills.open_bills(111) if b.invoice_id == invoice)
    assert bills.mark_paid(bill) is not None
    [sale] = [row for row in ledger.list_sales_since("") if row.method == "invoice"]
    assert (sale.username, sale.gb, sale.amount, sale.revenue_class) == (
        "hoss", 2000.0, 4_000_000, "traffic"
    )
    assert ledger.list_cash_receipts_since("")[0]["amount"] == 4_000_000
    assert ledger.list_unreclassified_grants("hoss") == []


def test_delivered_invoice_reserves_exact_grant_until_cancelled(ledger):
    _seed_admin(ledger, "hoss")
    ledger.record_sale(telegram_id=111, username="hoss", gb=100, amount=0, method="grant")
    [grant] = ledger.list_sales_since("")
    assert ledger.list_unreclassified_grants("hoss")[0]["id"] == grant.id
    invoice = ledger.create_invoice(
        telegram_id=111, amount=50_000, description="x", due_at=None,
        admin_username="hoss", billing_kind="delivered_traffic", sold_gb=100,
        source_grant_sale_id=grant.id,
    )
    assert ledger.list_unreclassified_grants("hoss") == []
    with pytest.raises(sqlite3.IntegrityError):
        ledger.create_invoice(
            telegram_id=111, amount=50_000, description="duplicate", due_at=None,
            admin_username="hoss", billing_kind="delivered_traffic", sold_gb=100,
            source_grant_sale_id=grant.id,
        )
    assert ledger.cancel_invoice(invoice)
    assert ledger.list_unreclassified_grants("hoss")[0]["id"] == grant.id


def test_concurrent_invoices_cannot_reserve_one_grant_twice(ledger):
    _seed_admin(ledger, "hoss")
    ledger.record_sale(telegram_id=111, username="hoss", gb=100, amount=0, method="grant")
    [grant] = ledger.list_sales_since("")

    def create(description):
        return ledger.create_invoice(
            telegram_id=111, amount=50_000, description=description, due_at=None,
            admin_username="hoss", billing_kind="delivered_traffic", sold_gb=100,
            source_grant_sale_id=grant.id,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create, name) for name in ("one", "two")]
        results = [future.exception() for future in futures]
    assert sum(error is None for error in results) == 1
    assert sum(isinstance(error, sqlite3.IntegrityError) for error in results) == 1
    assert len(ledger.list_pending_invoices()) == 1


def test_delivered_invoice_rejects_mismatched_customer_and_volume(ledger):
    _seed_admin(ledger, "hoss")
    ledger.record_sale(telegram_id=111, username="hoss", gb=100, amount=0, method="grant")
    [grant] = ledger.list_sales_since("")
    with pytest.raises(ValueError, match="declared GB"):
        ledger.create_invoice(
            telegram_id=111, amount=50_000, description="x", due_at=None,
            admin_username="hoss", billing_kind="delivered_traffic", sold_gb=99,
            source_grant_sale_id=grant.id,
        )
    with pytest.raises(ValueError, match="another Telegram account"):
        ledger.create_invoice(
            telegram_id=222, amount=50_000, description="x", due_at=None,
            admin_username="hoss", billing_kind="delivered_traffic", sold_gb=100,
            source_grant_sale_id=grant.id,
        )


def test_nontraffic_service_invoice_is_explicit_not_unknown_gb_revenue(ledger):
    invoice = ledger.create_invoice(
        telegram_id=111, amount=329_000, description="maintenance",
        due_at=None, admin_username="sorena", billing_kind="nontraffic_service",
    )
    bill = next(b for b in bills.open_bills(111) if b.invoice_id == invoice)
    bills.mark_paid(bill)
    [sale] = ledger.list_sales_since("")
    assert (sale.gb, sale.revenue_class) == (0.0, "service")


def test_invoice_receipt_failure_rolls_back_paid_status_quota_cash_and_sale(ledger, monkeypatch):
    _seed_admin(ledger, "fuad")
    invoice = ledger.create_invoice(
        telegram_id=111, amount=100_000, description="x", due_at=None,
        admin_username="fuad", traffic_gb=40,
    )
    request = ledger.create_request(
        admin_telegram_id=111, admin_username=None, requested_gb=0,
        toman_amount=100_000, receipt_path="", kind="invoice", invoice_id=invoice,
    )

    def fail_cash(*_args, **_kwargs):
        raise RuntimeError("injected cash persistence failure")

    monkeypatch.setattr(ledger, "_record_cash_receipt_conn", fail_cash)
    with pytest.raises(RuntimeError, match="cash persistence"):
        ledger.approve_invoice_receipt(request, 999)
    assert ledger.get_invoice(invoice).status == "pending"
    assert ledger.get_request(request).status == "pending"
    assert ledger.list_sales_since("") == []
    assert ledger.list_cash_receipts_since("") == []
    with ledger._connect() as conn:
        admin = conn.execute("SELECT traffic,initial_traffic FROM admins WHERE username='fuad'").fetchone()
    assert tuple(admin) == (0, 0)


def test_concurrent_invoice_receipt_approval_commits_once(ledger):
    _seed_admin(ledger, "fuad")
    invoice = ledger.create_invoice(
        telegram_id=111, amount=100_000, description="x", due_at=None,
        admin_username="fuad", traffic_gb=40,
    )
    request = ledger.create_request(
        admin_telegram_id=111, admin_username=None, requested_gb=0,
        toman_amount=100_000, receipt_path="", kind="invoice", invoice_id=invoice,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: ledger.approve_invoice_receipt(request, 999), range(2)))

    assert sum(result is not None for result in results) == 1
    assert ledger.get_invoice(invoice).status == "paid"
    assert ledger.get_request(request).status == "approved"
    assert _invoice_sales(ledger) == [("fuad", 40.0, 100_000)]
    [receipt] = ledger.list_cash_receipts_since("")
    assert receipt["amount"] == 100_000
    with ledger._connect() as conn:
        admin = conn.execute(
            "SELECT traffic,initial_traffic FROM admins WHERE username='fuad'"
        ).fetchone()
    assert tuple(admin) == (40 * 1024**3, 40 * 1024**3)


def test_the_correction_script_attributes_only_sure_matches(ledger):
    import importlib.util
    import sqlite3
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "attribute_invoice_sales", Path(__file__).parent.parent / "scripts" / "attribute_invoice_sales.py"
    )
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    panel_inv = ledger.create_invoice(
        telegram_id=111, amount=1_300_000, description="x", due_at=None, admin_username="mehranz")
    loose_inv = ledger.create_invoice(telegram_id=222, amount=292_350, description="x", due_at=None)
    for inv in (panel_inv, loose_inv):
        ledger.mark_invoice_paid(inv)
    # The rows the old code wrote: no panel, 0 GB.
    ledger.record_sale(telegram_id=111, username=None, gb=0, amount=1_300_000, method="invoice")
    ledger.record_sale(telegram_id=222, username=None, gb=0, amount=292_350, method="invoice")

    conn = sqlite3.connect(ledger.bot_config.sqlite_path)
    changes = script.plan(conn, "1970-01-01T00:00:00+00:00")
    assert [(panel, gb) for _, panel, gb in changes] == [("mehranz", 0.0)]
    assert script.plan(conn, "2999-01-01T00:00:00+00:00") == []
