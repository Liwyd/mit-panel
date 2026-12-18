"""Transactional manual traffic allocations and invoice settlement."""
from concurrent.futures import ThreadPoolExecutor

import pytest


def seed(ledger, username="panel", owner=111):
    with ledger._connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS admins (id INTEGER PRIMARY KEY, telegram_id INTEGER, "
            "username TEXT UNIQUE, traffic INTEGER DEFAULT 0, initial_traffic INTEGER DEFAULT 0)"
        )
        conn.execute("INSERT INTO admins (telegram_id,username) VALUES (?,?)", (owner, username))


def grant(ledger, gb, key, **kwargs):
    return ledger.grant_admin_traffic(
        username="panel", amount_gb=gb, source_type="manual_grant", source_id=key, **kwargs
    )


def invoice(ledger, gb, **kwargs):
    return ledger.create_invoice(
        telegram_id=111, admin_username="panel", amount=100, description="traffic",
        due_at=None, sold_gb=gb, billing_kind="manual_traffic", **kwargs
    )


def rows(ledger, method):
    with ledger._connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM sales WHERE method=? ORDER BY id", (method,)
        )]


def test_split_existing_grant_and_cancel_release(ledger):
    seed(ledger)
    grant(ledger, 5100, "original")
    source = rows(ledger, "grant")[0]["id"]
    first = invoice(ledger, 2000, manual_grant_allocations=[{"source_grant_sale_id": source, "gb": 2000}])
    second = invoice(ledger, 3100, manual_grant_allocations=[{"source_grant_sale_id": source, "gb": 3100}])
    assert ledger.list_unreclassified_grants("panel") == []
    with pytest.raises(ValueError):
        invoice(ledger, 1, manual_grant_allocations=[{"source_grant_sale_id": source, "gb": 1}])
    assert ledger.cancel_invoice(second)
    assert ledger.list_unreclassified_grants("panel")[0]["available_gb"] == 3100
    assert ledger.mark_invoice_paid(first)
    assert not ledger.mark_invoice_paid(first)
    assert [r["gb"] for r in rows(ledger, "grant_reversal")] == [-2000]
    assert [r["gb"] for r in rows(ledger, "invoice")] == [2000]


def test_fifo_grant_after_invoices_paid_and_pending(ledger):
    seed(ledger)
    first, second = invoice(ledger, 2000), invoice(ledger, 3100)
    assert ledger.mark_invoice_paid(first)
    grant(ledger, 20, "unrelated-gift")
    assert ledger.list_outstanding_manual_traffic("panel")[0]["outstanding_gb"] == 2000
    result = grant(ledger, 5100, "delivery", allocate_outstanding=True)
    assert result["allocations"] == [{"invoice_id": first, "gb": 2000}, {"invoice_id": second, "gb": 3100}]
    assert grant(ledger, 5100, "delivery", allocate_outstanding=True)["replayed"]
    with pytest.raises(ValueError):
        grant(ledger, 5100, "delivery")
    assert [r["gb"] for r in rows(ledger, "grant_reversal")] == [-2000]
    assert ledger.mark_invoice_paid(second)
    assert [r["gb"] for r in rows(ledger, "grant_reversal")] == [-2000, -3100]
    assert [r["gb"] for r in rows(ledger, "invoice")] == [2000, 3100]
    assert ledger.list_outstanding_manual_traffic("panel") == []
    assert ledger.list_unreclassified_grants("panel")[0]["available_gb"] == 20


def test_partial_deliveries_and_owner_change(ledger):
    seed(ledger)
    bill = invoice(ledger, 100)
    grant(ledger, 30, "one", allocate_invoice_id=bill)
    grant(ledger, 50, "two", allocate_invoice_id=bill)
    assert ledger.list_outstanding_manual_traffic("panel")[0]["outstanding_gb"] == 20
    with ledger._connect() as conn:
        conn.execute("UPDATE admins SET telegram_id=222 WHERE username='panel'")
    with pytest.raises(ValueError):
        ledger.mark_invoice_paid(bill)
    assert ledger.get_invoice(bill).status == "pending"
    assert rows(ledger, "invoice") == []
    with pytest.raises(ValueError):
        grant(ledger, 20, "wrong-owner", allocate_invoice_id=bill)


def test_creation_key_concurrency_and_legacy_exclusion(ledger):
    seed(ledger)
    grant(ledger, 100, "original")
    source = rows(ledger, "grant")[0]["id"]
    def create(_):
        return invoice(ledger, 40, creation_key="stable",
                       manual_grant_allocations=[{"source_grant_sale_id": source, "gb": 40}])
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(create, range(8)))
    assert len(set(ids)) == 1
    with pytest.raises(ValueError):
        invoice(ledger, 41, creation_key="stable")
    with pytest.raises(ValueError):
        ledger.create_invoice(telegram_id=111, admin_username="panel", amount=100,
                              description="legacy", due_at=None, sold_gb=100,
                              billing_kind="delivered_traffic", source_grant_sale_id=source)
    assert ledger.list_unreclassified_grants("panel", sold_gb=100) == []


def test_stale_grant_confirmation_and_no_reopen(ledger):
    seed(ledger)
    bill = invoice(ledger, 100)
    snapshot = ledger.list_outstanding_manual_traffic("panel")
    grant(ledger, 20, "partial", allocate_invoice_id=bill)
    with pytest.raises(ValueError, match="outstanding invoices changed"):
        grant(ledger, 80, "stale", allocate_outstanding=True,
              expected_telegram_id=111, expected_outstanding=snapshot)
    assert len(rows(ledger, "grant")) == 1
    with ledger._connect() as conn:
        conn.execute("UPDATE admins SET telegram_id=222 WHERE username='panel'")
    with pytest.raises(ValueError, match="owner changed"):
        grant(ledger, 80, "new-owner", expected_telegram_id=111)
    with ledger._connect() as conn:
        conn.execute("UPDATE admins SET telegram_id=111 WHERE username='panel'")
    assert ledger.mark_invoice_paid(bill)
    assert not ledger.revert_invoice_to_pending(bill)
    assert ledger.get_invoice(bill).status == "paid"
