"""The historical grant->sale correction leaves exactly the rows the bot's own
delivered-traffic payment leaves, so reports cannot tell the two apart."""

import asyncio
import hashlib
import json
import sqlite3

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.bot import approvals
from backend.db.engin import Base
from backend.db.model import Admins
from scripts.reconcile_sales_ledger import reconcile


class Bot:
    async def send_message(self, *args, **kwargs):
        return None


def _seed_admins(ledger, *admins):
    engine = create_engine(f"sqlite:///{ledger.bot_config.sqlite_path}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    for username, telegram_id in admins:
        session.add(Admins(
            username=username, hashed_password="x", telegram_id=telegram_id,
            panel="touch", is_active=True, traffic=0, initial_traffic=0,
        ))
    session.commit()
    session.close()
    engine.dispose()


def _pay(ledger, invoice_id, telegram_id, amount):
    request_id = ledger.create_request(
        admin_telegram_id=telegram_id, admin_username=None, requested_gb=0,
        toman_amount=amount, receipt_path="", kind="invoice", invoice_id=invoice_id,
    )
    assert asyncio.run(approvals.approve_request(Bot(), request_id, 999)).ok


def _shape(ledger, username):
    """A panel's ledger rows with ids replaced by what they point at."""
    with ledger._connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM sales WHERE username = ? ORDER BY id", (username,))]
        payment = next(r for r in rows if r["method"] == "invoice")
        by_id = {r["id"]: r for r in rows}
        # Ordered by kind: the bot books the reversal just before the sale, a
        # correction can only add it afterwards, so their ids differ in order.
        shape = sorted(
            (
                r["method"], r["gb"], r["amount"], r["revenue_class"],
                by_id[r["parent_sale_id"]]["method"] if r["parent_sale_id"] else "",
                r["created_at"] == payment["created_at"],
                r["source_event_at"] == r["created_at"] if r["source_event_at"] else False,
                r["source_type"] if r["method"] == "grant_reversal" else "",
            )
            for r in rows
        )
        [reclass] = [dict(r) for r in conn.execute(
            "SELECT * FROM invoice_grant_reclassifications WHERE invoice_sale_id = ?", (payment["id"],))]
        reversal = next(r for r in rows if r["method"] == "grant_reversal")
        grant = next(r for r in rows if r["method"] == "grant")
        link = (
            reclass["source_grant_sale_id"] == grant["id"],
            reclass["grant_reversal_sale_id"] == reversal["id"],
            reclass["applied_at"] == payment["created_at"],
            reversal["source_id"] == str(reclass["invoice_id"]),
            conn.execute(
                "SELECT sale_id FROM sales_source_keys WHERE source_type = 'invoice_grant_reversal' AND source_id = ?",
                (str(reclass["invoice_id"]),),
            ).fetchone()[0] == reversal["id"],
        )
        return shape, link


def test_corrected_legacy_invoice_looks_like_a_live_delivered_traffic_payment(ledger):
    _seed_admins(ledger, ("live_panel", 111), ("legacy_panel", 222))

    # The bot's own path: a delivered-traffic invoice linked to the grant, then paid.
    live_grant = ledger.record_sale(
        telegram_id=111, username="live_panel", gb=50, amount=0, method="grant",
        source_type="manual_grant", source_id="live-grant",
    )
    assert live_grant is not None
    with ledger._connect() as conn:
        live_grant_id = conn.execute("SELECT id FROM sales WHERE username = 'live_panel'").fetchone()[0]
    live_invoice = ledger.create_invoice(
        telegram_id=111, amount=125_000, description="live", due_at=None,
        admin_username="live_panel", sold_gb=50, billing_kind="delivered_traffic",
        source_grant_sale_id=live_grant_id,
    )
    _pay(ledger, live_invoice, 111, 125_000)

    # The old path: a hand-written invoice paid with no GB, after a grant of the same GB.
    ledger.record_sale(
        telegram_id=222, username="legacy_panel", gb=50, amount=0, method="grant",
        source_type="manual_grant", source_id="legacy-grant",
    )
    legacy_invoice = ledger.create_invoice(
        telegram_id=222, amount=125_000, description="legacy", due_at=None,
        admin_username="legacy_panel",
    )
    _pay(ledger, legacy_invoice, 222, 125_000)
    with ledger._connect() as conn:
        grant = dict(conn.execute("SELECT * FROM sales WHERE username = 'legacy_panel' AND method = 'grant'").fetchone())
        sale = dict(conn.execute("SELECT * FROM sales WHERE username = 'legacy_panel' AND method = 'invoice'").fetchone())
        invoice = dict(conn.execute("SELECT * FROM invoices WHERE id = ?", (legacy_invoice,)).fetchone())
    assert sale["gb"] == 0 and sale["revenue_class"] == "legacy_unknown"

    manifest = ledger.bot_config.sqlite_path + ".manifest.json"
    with open(manifest, "w", encoding="utf-8") as handle:
        json.dump({"schema_version": 1, "corrections": [{
            "correction_id": "parity", "kind": "invoice_from_grant",
            "sale_id": sale["id"], "invoice_id": legacy_invoice, "grant_sale_id": grant["id"],
            "username": "legacy_panel", "amount": 125_000, "corrected_gb": 50.0,
            "sale_created_at": sale["created_at"], "invoice_paid_at": invoice["paid_at"],
            "invoice_created_at": invoice["created_at"], "grant_created_at": grant["created_at"],
            "invoice_description_sha256": hashlib.sha256(b"legacy").hexdigest(),
            "source_evidence": "Parity test: the grant delivered the GB the invoice charged for.",
        }]}, handle)
    from pathlib import Path

    db_path = Path(ledger.bot_config.sqlite_path)
    result = reconcile(db_path, Path(manifest), apply=True,
                       backup_path=db_path.with_name("parity-backup.db"),
                       report_path=db_path.with_name("parity-report.json"))
    assert result["status"] == "applied"

    assert _shape(ledger, "legacy_panel") == _shape(ledger, "live_panel")
    # And the bot itself now treats the grant as taken.
    assert ledger.list_unreclassified_grants("legacy_panel") == []
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
