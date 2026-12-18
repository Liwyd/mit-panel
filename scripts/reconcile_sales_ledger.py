"""Apply explicit, source-verified corrections to historical sales rows.

This script never imports the application or initializes its configured DB.
It opens only the path supplied through --db. Dry-run is the default.

Correction kinds (a manifest entry's "kind"):
  invoice_gb         a paid invoice whose sale row has 0 GB gets the GB it sold
  invoice_service    a paid invoice's sale row is classified as service revenue
  invoice_from_grant a paid invoice whose GB was already delivered by an earlier
                     free `grant` row: exactly what the bot's delivered-traffic
                     payment books (the invoice sale gets the GB and the grant
                     as parent, a `grant_reversal` row cancels the grant's GB
                     at the payment date, and the grant is recorded as
                     reclassified so it cannot be used a second time)
  bf_gift_split      a Black Friday sale row is split into paid GB and gift GB

Example (against a consistent local copy):
    python scripts/reconcile_sales_ledger.py --db /path/to/copy.db

To apply a reviewed manifest, supply --apply, a new --backup path and a new
--report path. The backup is made with SQLite's backup API while a reserved
write lock prevents concurrent writers. The report is an audit receipt and is
also required for a guarded --rollback.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MATCH_TOLERANCE_SECONDS = 5.0
KINDS = ("invoice_gb", "bf_gift_split", "invoice_service", "invoice_from_grant")
GB_TOLERANCE = 1e-5  # the bot's own tolerance when it matches a grant to an invoice


def _registry_source_type(kind: str) -> str:
    return {"bf_gift_split": "black_friday_purchase"}.get(kind, kind)


class ReconciliationError(RuntimeError):
    """A manifest or database precondition did not match the source evidence."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReconciliationError(f"cannot read manifest: {exc}") from exc
    if manifest.get("schema_version") != 1 or not isinstance(manifest.get("corrections"), list):
        raise ReconciliationError("manifest must have schema_version 1 and a corrections list")
    ids = [row.get("correction_id") for row in manifest["corrections"]]
    if not all(isinstance(value, str) and value for value in ids) or len(set(ids)) != len(ids):
        raise ReconciliationError("each correction needs a unique non-empty correction_id")
    sale_ids = [row.get("sale_id") for row in manifest["corrections"]]
    sources = [(row.get("kind", "invoice_gb"), row.get("invoice_id", row.get("purchase_id")))
               for row in manifest["corrections"]]
    if len(set(sale_ids)) != len(sale_ids) or len(set(sources)) != len(sources):
        raise ReconciliationError("sale_id and source IDs must each be unique in the manifest")
    grant_ids = [row.get("grant_sale_id") for row in manifest["corrections"]
                 if row.get("kind") == "invoice_from_grant"]
    if len(set(grant_ids)) != len(grant_ids):
        raise ReconciliationError("a grant can be reclassified by one invoice only")
    for row in manifest["corrections"]:
        kind = row.get("kind", "invoice_gb")
        if kind not in KINDS:
            raise ReconciliationError(f"unsupported correction kind: {kind}")
        if kind == "invoice_from_grant":
            try:
                gb = float(row["corrected_gb"])
                int(row["grant_sale_id"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ReconciliationError("grant reclassification needs corrected_gb and grant_sale_id") from exc
            if not math.isfinite(gb) or gb <= 0:
                raise ReconciliationError("grant reclassification GB must be finite and positive")
            if not str(row.get("source_evidence", "")).strip():
                raise ReconciliationError("grant reclassification needs explicit source evidence")
            continue
        if kind == "invoice_service":
            if not str(row.get("source_evidence", "")).strip():
                raise ReconciliationError("service classification needs explicit source evidence")
            continue
        if kind == "bf_gift_split":
            old, paid, gift = (row.get("sale_gb"), row.get("purchase_paid_gb"), row.get("purchase_gift_gb"))
            try:
                old, paid, gift = float(old), float(paid), float(gift)
            except (TypeError, ValueError) as exc:
                raise ReconciliationError("BF split needs numeric source GB values") from exc
            if any(not math.isfinite(v) for v in (old, paid, gift)) or old <= 0 or paid <= 0 or gift < 0:
                raise ReconciliationError("BF GB values must be finite and positive (gift may be zero)")
            if not math.isclose(paid + gift, old, rel_tol=0, abs_tol=1e-6):
                raise ReconciliationError("BF paid plus gift GB must equal the original sale GB")
            if not str(row.get("source_evidence", "")).strip():
                raise ReconciliationError("each correction needs explicit source evidence")
            continue
        try:
            old = float(row["original_gb"])
            new = float(row["corrected_gb"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ReconciliationError("each correction needs numeric original_gb and corrected_gb") from exc
        if not math.isfinite(old) or not math.isfinite(new) or old < 0 or new <= 0 or old == new:
            raise ReconciliationError("traffic quantities must be finite; original >= 0 and corrected > 0")
        if not str(row.get("source_evidence", "")).strip():
            raise ReconciliationError("each correction needs explicit source evidence")
    return manifest


def _connect_readonly(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def _fetch_and_validate(conn: sqlite3.Connection, item: dict[str, Any]) -> dict[str, Any]:
    # Manual traffic invoices and their allocations are managed by the live
    # ledger. Historical corrections assume a whole, unused grant and cannot
    # safely rewrite either side of a partial allocation.
    cid = item.get("correction_id", "<unknown>")
    if "billing_kind" in _table_columns(conn, "invoices") and item.get("invoice_id") is not None:
        invoice = conn.execute(
            "SELECT billing_kind FROM invoices WHERE id=?", (item["invoice_id"],)
        ).fetchone()
        if invoice and invoice["billing_kind"] == "manual_traffic":
            raise ReconciliationError(f"{cid}: manual traffic invoices cannot be historically corrected")
    if _table_exists(conn, "manual_invoice_allocations"):
        for sale_id in (item.get("sale_id"), item.get("grant_sale_id")):
            if sale_id is not None and conn.execute(
                "SELECT 1 FROM manual_invoice_allocations WHERE source_grant_sale_id=?",
                (sale_id,),
            ).fetchone():
                raise ReconciliationError(f"{cid}: grant {sale_id} has manual invoice allocations")
    if item.get("kind") == "bf_gift_split":
        return _fetch_bf_and_validate(conn, item)
    if item.get("kind") == "invoice_service":
        return _fetch_invoice_service_and_validate(conn, item)
    if item.get("kind") == "invoice_from_grant":
        return _fetch_invoice_from_grant_and_validate(conn, item)
    required = (
        "correction_id", "sale_id", "invoice_id", "username", "amount", "method",
        "original_gb", "corrected_gb", "sale_created_at", "invoice_paid_at",
        "invoice_status", "invoice_created_at", "invoice_traffic_gb", "invoice_usage_gb",
        "invoice_week_stamp", "invoice_description_sha256", "source_evidence",
    )
    missing = [key for key in required if key not in item]
    if missing:
        raise ReconciliationError(f"{item.get('correction_id', '<unknown>')}: missing fields {missing}")
    sales_cols = _table_columns(conn, "sales")
    invoices_cols = _table_columns(conn, "invoices")
    if not {"id", "username", "amount", "method", "gb", "created_at"} <= sales_cols:
        raise ReconciliationError("sales table is missing required columns")
    invoice_expected_cols = {
        "id", "admin_username", "amount", "status", "created_at", "paid_at", "traffic_gb",
        "usage_gb", "week_stamp", "description",
    }
    if not invoice_expected_cols <= invoices_cols:
        raise ReconciliationError("invoices table is missing required source-evidence columns")

    sale = conn.execute(
        "SELECT id, username, amount, method, gb, created_at FROM sales WHERE id = ?",
        (item["sale_id"],),
    ).fetchone()
    invoice = conn.execute(
        "SELECT id, admin_username, amount, status, created_at, paid_at, traffic_gb, usage_gb, "
        "week_stamp, description FROM invoices WHERE id = ?",
        (item["invoice_id"],),
    ).fetchone()
    if sale is None or invoice is None:
        raise ReconciliationError(f"{item['correction_id']}: source sale or invoice row is missing")

    sale_expected = {
        "username": item["username"], "amount": item["amount"], "method": item["method"],
        "created_at": item["sale_created_at"],
    }
    for key, expected in sale_expected.items():
        if sale[key] != expected:
            raise ReconciliationError(
                f"{item['correction_id']}: sales.{key} mismatch (expected {expected!r}, found {sale[key]!r})"
            )
    if float(sale["gb"]) not in (float(item["original_gb"]), float(item["corrected_gb"])):
        raise ReconciliationError(f"{item['correction_id']}: sales.gb changed to an unexpected value")

    invoice_expected = {
        "admin_username": item["username"], "amount": item["amount"],
        "status": item["invoice_status"], "created_at": item["invoice_created_at"],
        "paid_at": item["invoice_paid_at"], "traffic_gb": item["invoice_traffic_gb"],
        "usage_gb": item["invoice_usage_gb"], "week_stamp": item["invoice_week_stamp"],
    }
    for key, expected in invoice_expected.items():
        found = invoice[key]
        if key.endswith("_gb"):
            matches = float(found or 0) == float(expected or 0)
        else:
            matches = found == expected
        if not matches:
            raise ReconciliationError(
                f"{item['correction_id']}: invoices.{key} mismatch (expected {expected!r}, found {found!r})"
            )
    description_hash = _sha256((invoice["description"] or "").encode("utf-8"))
    if description_hash != item["invoice_description_sha256"]:
        raise ReconciliationError(f"{item['correction_id']}: invoice description fingerprint mismatch")

    try:
        sale_at = datetime.fromisoformat(sale["created_at"])
        paid_at = datetime.fromisoformat(invoice["paid_at"])
    except (TypeError, ValueError) as exc:
        raise ReconciliationError(f"{item['correction_id']}: source timestamps are invalid") from exc
    if sale_at.tzinfo is None or paid_at.tzinfo is None:
        raise ReconciliationError(f"{item['correction_id']}: source timestamps must carry UTC offsets")
    age = abs((sale_at - paid_at).total_seconds())
    if age > MATCH_TOLERANCE_SECONDS:
        raise ReconciliationError(f"{item['correction_id']}: invoice/sale timestamp link is ambiguous ({age:.3f}s)")
    candidates = conn.execute(
        "SELECT id FROM invoices WHERE status = 'paid' AND admin_username = ? AND amount = ? "
        "AND abs(strftime('%s', paid_at) - strftime('%s', ?)) <= ?",
        (item["username"], item["amount"], sale["created_at"], int(MATCH_TOLERANCE_SECONDS)),
    ).fetchall()
    if len(candidates) != 1 or candidates[0]["id"] != item["invoice_id"]:
        raise ReconciliationError(f"{item['correction_id']}: source invoice link is not unique")

    result = {
        "kind": "invoice_gb",
        "correction_id": item["correction_id"],
        "source_id": item["invoice_id"],
        "sale_id": item["sale_id"],
        "invoice_id": item["invoice_id"],
        "username": item["username"],
        "amount": item["amount"],
        "method": item["method"],
        "sale_created_at": sale["created_at"],
        "invoice_paid_at": invoice["paid_at"],
        "original_gb": float(item["original_gb"]),
        "corrected_gb": float(item["corrected_gb"]),
        "current_gb": float(sale["gb"]),
        "invoice_traffic_gb_unchanged": float(invoice["traffic_gb"] or 0),
        "invoice_usage_gb_unchanged": float(invoice["usage_gb"] or 0),
        "source_evidence": item["source_evidence"],
    }
    return result


def _fetch_invoice_service_and_validate(conn: sqlite3.Connection, item: dict[str, Any]) -> dict[str, Any]:
    required = ("correction_id", "sale_id", "invoice_id", "username", "amount", "sale_created_at",
                "invoice_paid_at", "invoice_created_at", "invoice_description_sha256", "source_evidence")
    missing = [key for key in required if key not in item]
    if missing:
        raise ReconciliationError(f"{item.get('correction_id', '<unknown>')}: missing fields {missing}")
    sales_cols = _table_columns(conn, "sales")
    invoice_cols = _table_columns(conn, "invoices")
    if "revenue_class" not in sales_cols and not conn.execute("PRAGMA query_only").fetchone()[0]:
        raise ReconciliationError("sales.revenue_class is missing; run only against a schema-migrated local copy")
    revenue_expr = "revenue_class" if "revenue_class" in sales_cols else "'legacy_unknown' AS revenue_class"
    sale = conn.execute(f"SELECT id,username,amount,method,gb,created_at,{revenue_expr} FROM sales WHERE id=?", (item["sale_id"],)).fetchone()
    invoice = conn.execute("SELECT id,admin_username,amount,status,created_at,paid_at,traffic_gb,usage_gb,week_stamp,description "
                           "FROM invoices WHERE id=?", (item["invoice_id"],)).fetchone()
    if sale is None or invoice is None:
        raise ReconciliationError(f"{item['correction_id']}: invoice service source is missing")
    # Invoices paid before the ledger booked a panel's sales under it have a
    # sales row with no username. Such a row is named explicitly with
    # "sale_username": null; by default the sale must carry the invoice's panel.
    sale_username = item.get("sale_username", item["username"])
    expected_sale = {"username": sale_username, "amount": item["amount"], "method": "invoice",
                     "created_at": item["sale_created_at"]}
    for key, expected in expected_sale.items():
        if sale[key] != expected:
            raise ReconciliationError(f"{item['correction_id']}: sales.{key} mismatch")
    if float(sale["gb"] or 0) != 0:
        raise ReconciliationError(f"{item['correction_id']}: service invoice sale now has traffic GB")
    expected_invoice = {"admin_username": item["username"], "amount": item["amount"], "status": "paid",
                       "created_at": item["invoice_created_at"], "paid_at": item["invoice_paid_at"]}
    for key, expected in expected_invoice.items():
        if invoice[key] != expected:
            raise ReconciliationError(f"{item['correction_id']}: invoices.{key} mismatch")
    if float(invoice["traffic_gb"] or 0) or float(invoice["usage_gb"] or 0) or invoice["week_stamp"] is not None:
        raise ReconciliationError(f"{item['correction_id']}: service invoice has structured traffic/usage")
    if _sha256((invoice["description"] or "").encode()) != item["invoice_description_sha256"]:
        raise ReconciliationError(f"{item['correction_id']}: invoice description fingerprint mismatch")
    if sale["revenue_class"] not in ("legacy_unknown", "service"):
        raise ReconciliationError(f"{item['correction_id']}: revenue_class has unexpected value")
    try:
        sale_at = datetime.fromisoformat(sale["created_at"])
        paid_at = datetime.fromisoformat(invoice["paid_at"])
    except (TypeError, ValueError) as exc:
        raise ReconciliationError(f"{item['correction_id']}: service invoice timestamps are invalid") from exc
    if sale_at.tzinfo is None or paid_at.tzinfo is None or abs((sale_at-paid_at).total_seconds()) > MATCH_TOLERANCE_SECONDS:
        raise ReconciliationError(f"{item['correction_id']}: service invoice/sale timestamp link is ambiguous")
    candidates = []
    for candidate in conn.execute("SELECT id,paid_at FROM invoices WHERE status='paid' AND admin_username=? AND amount=?",
                                  (item["username"], item["amount"])):
        try:
            candidate_at = datetime.fromisoformat(candidate["paid_at"])
        except (TypeError, ValueError):
            continue
        if candidate_at.tzinfo is not None and abs((sale_at-candidate_at).total_seconds()) <= MATCH_TOLERANCE_SECONDS:
            candidates.append(candidate["id"])
    if candidates != [item["invoice_id"]]:
        raise ReconciliationError(f"{item['correction_id']}: service invoice link is not unique")
    return {"kind": "invoice_service", "correction_id": item["correction_id"], "source_id": item["invoice_id"],
            "sale_id": item["sale_id"], "invoice_id": item["invoice_id"], "username": item["username"],
            "sale_username": sale_username,
            "amount": item["amount"], "method": "invoice", "sale_created_at": sale["created_at"],
            "original_gb": 0.0, "corrected_gb": 0.0, "current_gb": 0.0,
            "original_revenue_class": "legacy_unknown", "corrected_revenue_class": "service",
            "current_revenue_class": sale["revenue_class"], "source_evidence": item["source_evidence"]}


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _fetch_invoice_from_grant_and_validate(conn: sqlite3.Connection, item: dict[str, Any]) -> dict[str, Any]:
    """A paid invoice for GB that an earlier free grant row already delivered.

    The checks mirror what the bot's delivered-traffic path (db.insert_invoice
    and _book_invoice_sale_conn) enforces: the grant is a `grant` row of the
    same panel and exactly the same GB, and nothing has used it yet."""
    cid = item.get("correction_id", "<unknown>")
    required = ("correction_id", "sale_id", "invoice_id", "grant_sale_id", "username", "amount",
                "corrected_gb", "sale_created_at", "invoice_paid_at", "invoice_created_at",
                "grant_created_at", "invoice_description_sha256", "source_evidence")
    missing = [key for key in required if key not in item]
    if missing:
        raise ReconciliationError(f"{cid}: missing fields {missing}")
    for table in ("invoice_grant_reclassifications", "invoice_grant_reservations", "sales_source_keys"):
        if not _table_exists(conn, table):
            raise ReconciliationError(f"{table} is missing; run only against a schema-migrated local copy")
    sales_cols = _table_columns(conn, "sales")
    if not {"id", "telegram_id", "username", "amount", "method", "gb", "created_at",
            "parent_sale_id", "revenue_class"} <= sales_cols:
        raise ReconciliationError("sales table is missing columns needed for a grant reclassification")
    gb = float(item["corrected_gb"])
    sale_id, invoice_id, grant_id = int(item["sale_id"]), int(item["invoice_id"]), int(item["grant_sale_id"])
    sale = conn.execute(
        "SELECT id,telegram_id,username,amount,method,gb,created_at,parent_sale_id,revenue_class "
        "FROM sales WHERE id=?", (sale_id,)).fetchone()
    invoice = conn.execute(
        "SELECT id,admin_username,amount,status,created_at,paid_at,traffic_gb,usage_gb,week_stamp,description "
        "FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    grant = conn.execute(
        "SELECT id,telegram_id,username,amount,method,gb,created_at,parent_sale_id,revenue_class "
        "FROM sales WHERE id=?", (grant_id,)).fetchone()
    if sale is None or invoice is None:
        raise ReconciliationError(f"{cid}: source sale or invoice row is missing")
    if grant is None:
        raise ReconciliationError(f"{cid}: source grant row {grant_id} does not exist")
    for key, expected in {"username": item["username"], "amount": item["amount"], "method": "invoice",
                          "created_at": item["sale_created_at"]}.items():
        if sale[key] != expected:
            raise ReconciliationError(f"{cid}: sales.{key} mismatch (expected {expected!r}, found {sale[key]!r})")
    for key, expected in {"admin_username": item["username"], "amount": item["amount"], "status": "paid",
                          "created_at": item["invoice_created_at"], "paid_at": item["invoice_paid_at"]}.items():
        if invoice[key] != expected:
            raise ReconciliationError(f"{cid}: invoices.{key} mismatch (expected {expected!r}, found {invoice[key]!r})")
    if float(invoice["traffic_gb"] or 0) or float(invoice["usage_gb"] or 0) or invoice["week_stamp"] is not None:
        raise ReconciliationError(f"{cid}: invoice carries structured traffic/usage of its own")
    if _sha256((invoice["description"] or "").encode()) != item["invoice_description_sha256"]:
        raise ReconciliationError(f"{cid}: invoice description fingerprint mismatch")
    try:
        sale_at = datetime.fromisoformat(sale["created_at"])
        paid_at = datetime.fromisoformat(invoice["paid_at"])
    except (TypeError, ValueError) as exc:
        raise ReconciliationError(f"{cid}: source timestamps are invalid") from exc
    if sale_at.tzinfo is None or paid_at.tzinfo is None or abs((sale_at - paid_at).total_seconds()) > MATCH_TOLERANCE_SECONDS:
        raise ReconciliationError(f"{cid}: invoice/sale timestamp link is ambiguous")
    candidates = []
    for candidate in conn.execute("SELECT id,paid_at FROM invoices WHERE status='paid' AND admin_username=? AND amount=?",
                                  (item["username"], item["amount"])):
        try:
            candidate_at = datetime.fromisoformat(candidate["paid_at"])
        except (TypeError, ValueError):
            continue
        if candidate_at.tzinfo is not None and abs((sale_at - candidate_at).total_seconds()) <= MATCH_TOLERANCE_SECONDS:
            candidates.append(candidate["id"])
    if candidates != [invoice_id]:
        raise ReconciliationError(f"{cid}: source invoice link is not unique")

    # The grant: a free grant row of this panel for exactly the invoiced GB.
    if grant["method"] != "grant" or grant["username"] != item["username"]:
        raise ReconciliationError(f"{cid}: grant {grant_id} is not a grant row of {item['username']}")
    if abs(float(grant["gb"]) - gb) > GB_TOLERANCE or int(grant["amount"] or 0) != 0:
        raise ReconciliationError(f"{cid}: grant {grant_id} GB does not match the invoiced {gb:g} GB")
    if grant["created_at"] != item["grant_created_at"]:
        raise ReconciliationError(f"{cid}: grant {grant_id} created_at mismatch")
    if grant["telegram_id"] is not None and grant["telegram_id"] != sale["telegram_id"]:
        raise ReconciliationError(f"{cid}: grant belongs to another Telegram account")
    if grant["parent_sale_id"] is not None:
        raise ReconciliationError(f"{cid}: grant {grant_id} is itself a derived row")

    current_gb = float(sale["gb"])
    reversal = conn.execute(
        "SELECT s.id,s.telegram_id,s.username,s.gb,s.amount,s.method,s.created_at,s.parent_sale_id,s.revenue_class "
        "FROM sales_source_keys k JOIN sales s ON s.id=k.sale_id "
        "WHERE k.source_type='invoice_grant_reversal' AND k.source_id=?", (str(invoice_id),)).fetchone()
    reclass = conn.execute(
        "SELECT invoice_id,source_grant_sale_id,grant_reversal_sale_id,invoice_sale_id "
        "FROM invoice_grant_reclassifications WHERE invoice_id=? OR source_grant_sale_id=? OR invoice_sale_id=?",
        (invoice_id, grant_id, sale_id)).fetchall()
    result = {
        "kind": "invoice_from_grant", "correction_id": item["correction_id"], "source_id": invoice_id,
        "sale_id": sale_id, "invoice_id": invoice_id, "grant_sale_id": grant_id,
        "username": item["username"], "amount": item["amount"], "method": "invoice",
        "sale_created_at": sale["created_at"], "sale_telegram_id": sale["telegram_id"],
        "invoice_paid_at": invoice["paid_at"], "grant_created_at": grant["created_at"],
        "original_gb": float(item.get("original_gb", 0.0)), "corrected_gb": gb, "current_gb": current_gb,
        "source_evidence": item["source_evidence"],
    }
    if result["original_gb"] != 0.0:
        raise ReconciliationError(f"{cid}: original_gb of a grant reclassification must be 0")

    if current_gb == gb and sale["parent_sale_id"] == grant_id:
        # Already in the corrected state: it must be the exact shape this tool (and
        # the bot) writes, otherwise something else changed these rows.
        ok = (
            reversal is not None and reversal["method"] == "grant_reversal"
            and reversal["username"] == item["username"] and reversal["parent_sale_id"] == grant_id
            and abs(float(reversal["gb"]) + gb) <= GB_TOLERANCE and int(reversal["amount"] or 0) == 0
            and reversal["created_at"] == sale["created_at"] and sale["revenue_class"] == "traffic"
            and len(reclass) == 1 and tuple(reclass[0]) == (invoice_id, grant_id, reversal["id"], sale_id)
        )
        if not ok:
            raise ReconciliationError(f"{cid}: corrected rows exist but do not match the grant reclassification shape")
        result.update(is_corrected=True, reversal_sale_id=int(reversal["id"]), current_revenue_class="traffic")
        return result
    if current_gb != 0.0 or sale["parent_sale_id"] is not None or sale["revenue_class"] != "legacy_unknown":
        raise ReconciliationError(f"{cid}: invoice sale is neither in its original nor its corrected state")

    # Original state: the grant must still be free to use.
    if reclass:
        raise ReconciliationError(f"{cid}: invoice or grant was already reclassified")
    if reversal is not None:
        raise ReconciliationError(f"{cid}: a grant reversal already exists for invoice {invoice_id}")
    if conn.execute("SELECT 1 FROM invoice_grant_reservations WHERE source_grant_sale_id=? OR invoice_id=?",
                    (grant_id, invoice_id)).fetchone():
        raise ReconciliationError(f"{cid}: grant {grant_id} is reserved by a pending invoice")
    if conn.execute("SELECT 1 FROM sales WHERE parent_sale_id=? AND id!=?", (grant_id, sale_id)).fetchone():
        raise ReconciliationError(f"{cid}: grant {grant_id} already has derived sales rows (reversed or reclassified)")
    result.update(is_corrected=False, reversal_sale_id=None, current_revenue_class=sale["revenue_class"])
    return result


def _fetch_bf_and_validate(conn: sqlite3.Connection, item: dict[str, Any]) -> dict[str, Any]:
    required = ("correction_id", "sale_id", "purchase_id", "username", "sale_method",
                "sale_amount", "sale_gb", "sale_created_at", "purchase_kind", "purchase_amount",
                "purchase_list_amount", "purchase_paid_gb", "purchase_gift_gb", "purchase_method",
                "purchase_created_at", "source_evidence")
    missing = [key for key in required if key not in item]
    if missing:
        raise ReconciliationError(f"{item.get('correction_id', '<unknown>')}: missing fields {missing}")
    sales_cols = _table_columns(conn, "sales")
    purchase_cols = _table_columns(conn, "black_friday_purchases")
    if not {"id", "telegram_id", "username", "amount", "method", "gb", "created_at"} <= sales_cols:
        raise ReconciliationError("sales table lacks BF split evidence columns")
    if not {"id", "telegram_id", "username", "kind", "amount", "list_amount", "paid_gb", "gift_gb", "method", "created_at"} <= purchase_cols:
        raise ReconciliationError("black_friday_purchases table lacks required source evidence columns")
    sale = conn.execute("SELECT id,telegram_id,username,amount,method,gb,created_at FROM sales WHERE id=?",
                        (item["sale_id"],)).fetchone()
    purchase = conn.execute("SELECT id,telegram_id,username,kind,amount,list_amount,paid_gb,gift_gb,method,created_at "
                            "FROM black_friday_purchases WHERE id=?", (item["purchase_id"],)).fetchone()
    if sale is None or purchase is None:
        raise ReconciliationError(f"{item['correction_id']}: BF source sale or purchase is missing")
    for key, expected in {"username": item["username"], "amount": item["sale_amount"],
                          "method": item["sale_method"], "created_at": item["sale_created_at"]}.items():
        if sale[key] != expected:
            raise ReconciliationError(f"{item['correction_id']}: sales.{key} mismatch")
    for key, expected in {"username": item["username"], "kind": item["purchase_kind"],
                          "amount": item["purchase_amount"], "list_amount": item["purchase_list_amount"],
                          "paid_gb": item["purchase_paid_gb"], "gift_gb": item["purchase_gift_gb"],
                          "method": item["purchase_method"], "created_at": item["purchase_created_at"]}.items():
        found = purchase[key]
        if key.endswith("_gb"):
            equal = math.isclose(float(found or 0), float(expected or 0), rel_tol=0, abs_tol=1e-6)
        else:
            equal = found == expected
        if not equal:
            raise ReconciliationError(f"{item['correction_id']}: black_friday_purchases.{key} mismatch")
    if sale["telegram_id"] != purchase["telegram_id"]:
        raise ReconciliationError(f"{item['correction_id']}: BF telegram ID mismatch")
    current = float(sale["gb"])
    if not (math.isclose(current, float(item["sale_gb"]), abs_tol=1e-6) or
            math.isclose(current, float(item["purchase_paid_gb"]), abs_tol=1e-6)):
        raise ReconciliationError(f"{item['correction_id']}: sales.gb differs from original and corrected values")
    try:
        delta = abs((datetime.fromisoformat(purchase["created_at"]) - datetime.fromisoformat(sale["created_at"])).total_seconds())
    except (TypeError, ValueError) as exc:
        raise ReconciliationError(f"{item['correction_id']}: BF source timestamps invalid") from exc
    if delta * 1000 - float(item.get("max_link_delta_ms", 10)) > 0.001:
        raise ReconciliationError(f"{item['correction_id']}: BF linkage timestamp gap exceeds reviewed bound")
    candidates = conn.execute("SELECT id,created_at FROM sales WHERE username=? AND amount=? AND method=?",
                              (item["username"], item["sale_amount"], item["sale_method"])).fetchall()
    paired = []
    for candidate in candidates:
        try:
            gap = abs((datetime.fromisoformat(candidate["created_at"]) - datetime.fromisoformat(purchase["created_at"])).total_seconds())
        except (TypeError, ValueError):
            continue
        if gap * 1000 < 10.0:
            paired.append(candidate["id"])
    if len(paired) != 1 or paired[0] != item["sale_id"]:
        raise ReconciliationError(f"{item['correction_id']}: BF sale link is not unique")
    return {"kind": "bf_gift_split", "correction_id": item["correction_id"], "source_id": item["purchase_id"], "sale_id": item["sale_id"],
            "purchase_id": item["purchase_id"], "username": item["username"], "amount": item["sale_amount"],
            "sale_created_at": sale["created_at"], "original_gb": float(item["sale_gb"]),
            "corrected_gb": float(item["purchase_paid_gb"]), "gift_gb": float(item["purchase_gift_gb"]),
            "current_gb": current, "source_evidence": item["source_evidence"], "link_delta_ms": round(delta*1000, 3)}


def _backup_locked(conn: sqlite3.Connection, destination: Path) -> dict[str, Any]:
    if destination.exists():
        raise ReconciliationError(f"backup destination already exists: {destination}")
    if not destination.parent.exists():
        raise ReconciliationError("backup parent directory does not exist")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(destination, flags, 0o600)
    os.close(fd)
    try:
        source = _connect_readonly(Path(conn.execute("PRAGMA database_list").fetchone()[2]))
        target = sqlite3.connect(destination, timeout=10)
        try:
            # Use a distinct read-only connection. Calling backup() on the
            # write transaction itself can stall on some SQLite versions.
            source.backup(target)
            check = target.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                raise ReconciliationError(f"backup integrity_check failed: {check}")
        finally:
            target.close()
            source.close()
        os.chmod(destination, 0o600)
        return {
            "path": str(destination.resolve()),
            "sha256": _file_sha256(destination),
            "bytes": destination.stat().st_size,
            "integrity_check": check,
        }
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def _write_json_reserved(path: Path, value: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    if tmp.exists():
        raise ReconciliationError(f"temporary report path already exists: {tmp}")
    data = (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _load_rollback_receipt(path: Path) -> dict[str, Any]:
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReconciliationError(f"cannot read rollback receipt: {exc}") from exc
    if receipt.get("status") not in ("applied", "prepared") or not receipt.get("corrections"):
        raise ReconciliationError("rollback receipt must be a successful or prepared apply report")
    return receipt


def reconcile(
    db_path: Path,
    manifest_path: Path,
    *,
    apply: bool = False,
    rollback_receipt: Path | None = None,
    backup_path: Path | None = None,
    report_path: Path | None = None,
) -> dict[str, Any]:
    manifest = _read_manifest(manifest_path)
    mode = "rollback" if rollback_receipt else ("apply" if apply else "dry_run")
    rollback = _load_rollback_receipt(rollback_receipt) if rollback_receipt else None
    manifest_hash = _file_sha256(manifest_path)
    if rollback and rollback.get("manifest_sha256") != manifest_hash:
        raise ReconciliationError("rollback receipt manifest fingerprint does not match")
    if apply and backup_path is None:
        raise ReconciliationError("--backup is required with --apply")
    if apply and report_path is None:
        raise ReconciliationError("--report is required with --apply")
    if rollback_receipt and not apply:
        raise ReconciliationError("--rollback-report requires --apply")
    if rollback_receipt and (backup_path is None or report_path is None):
        raise ReconciliationError("--backup and --report are required with --rollback-report")
    if not db_path.is_file():
        raise ReconciliationError(f"database file does not exist: {db_path}")

    reserved_report = False
    if apply:
        if report_path is None or not report_path.parent.exists():
            raise ReconciliationError("report parent directory must already exist")
        if backup_path is None or not backup_path.parent.exists():
            raise ReconciliationError("backup parent directory must already exist")
        report_resolved = report_path.resolve()
        backup_resolved = backup_path.resolve()
        db_resolved = db_path.resolve()
        if report_resolved in (backup_resolved, db_resolved) or backup_resolved == db_resolved:
            raise ReconciliationError("database, backup and report must be different files")
        try:
            fd = os.open(report_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            reserved_report = True
        except FileExistsError as exc:
            raise ReconciliationError(f"report destination already exists: {report_path}") from exc

    if mode == "dry_run":
        conn = _connect_readonly(db_path)
    else:
        conn = sqlite3.connect(db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
    actions = []
    backup_info = None
    try:
        if mode == "dry_run":
            conn.execute("BEGIN")
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ReconciliationError(f"database integrity_check failed: {integrity}")
        if mode != "dry_run":
            conn.execute("BEGIN IMMEDIATE")
            required_tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('financial_reconciliations','sales_source_keys')")}
            if required_tables != {"financial_reconciliations", "sales_source_keys"}:
                raise ReconciliationError("financial reconciliation/source-key schema is missing; initialize a disposable migrated DB first")
        items = manifest["corrections"]
        if rollback:
            by_id = {row.get("correction_id"): row for row in rollback["corrections"]}
            if set(by_id) != {row["correction_id"] for row in items}:
                raise ReconciliationError("rollback receipt correction IDs do not match manifest")
        for item in items:
            state = _fetch_and_validate(conn, item)
            if mode != "dry_run":
                registry = conn.execute(
                    "SELECT correction_id, source_type, source_id, sale_id, original_gb, corrected_gb, "
                    "grant_sale_id, manifest_sha256, status FROM financial_reconciliations "
                    "WHERE correction_id = ? OR (source_type = ? AND source_id = ?)",
                    (state["correction_id"], _registry_source_type(state["kind"]),
                     item.get("purchase_id", item.get("invoice_id"))),
                ).fetchall()
                if len(registry) > 1:
                    raise ReconciliationError(f"{item['correction_id']}: conflicting reconciliation registry rows")
                if registry:
                    reg = registry[0]
                    if (reg["correction_id"] != state["correction_id"] or
                            reg["source_type"] != _registry_source_type(state["kind"]) or
                            int(reg["source_id"]) != int(item.get("purchase_id", item.get("invoice_id"))) or
                            reg["sale_id"] != state["sale_id"] or
                            float(reg["original_gb"]) != state["original_gb"] or
                            float(reg["corrected_gb"]) != state["corrected_gb"] or
                            reg["manifest_sha256"] != manifest_hash):
                        raise ReconciliationError(f"{item['correction_id']}: reconciliation registry conflicts with manifest")
                    if state["kind"] == "invoice_from_grant" and reg["grant_sale_id"] != state["grant_sale_id"]:
                        raise ReconciliationError(f"{item['correction_id']}: reconciliation registry names another grant")
                    state["registry_status"] = reg["status"]
                    state["grant_sale_id"] = reg["grant_sale_id"]
                    if reg["status"] == "applied":
                        if state["kind"] == "bf_gift_split" and state["gift_gb"] > 0:
                            key = conn.execute("SELECT sale_id FROM sales_source_keys WHERE source_type='historical_bf_gift' AND source_id=?", (str(item["purchase_id"]),)).fetchone()
                            grant = conn.execute("SELECT username,gb,amount,method,created_at,parent_sale_id,source_type,source_id FROM sales WHERE id=?", (reg["grant_sale_id"],)).fetchone()
                            if (key is None or key["sale_id"] != reg["grant_sale_id"] or grant is None or
                                    grant["username"] != state["username"] or float(grant["gb"]) != state["gift_gb"] or
                                    grant["amount"] != 0 or grant["method"] != "grant" or
                                    grant["created_at"] != state["sale_created_at"] or
                                    grant["parent_sale_id"] != state["sale_id"] or
                                    grant["source_type"] != "historical_bf_gift" or grant["source_id"] != str(item["purchase_id"])):
                                raise ReconciliationError(f"{item['correction_id']}: registered historical BF gift row/key mismatch")
                        elif state["kind"] == "bf_gift_split" and reg["grant_sale_id"] is not None:
                            raise ReconciliationError(f"{item['correction_id']}: zero-gift correction has an unexpected grant row")
                    if reg["status"] == "rolled_back" and not rollback:
                        raise ReconciliationError(f"{item['correction_id']}: prior rollback is recorded; create a new reviewed correction")
            if rollback:
                receipt_row = by_id[item["correction_id"]]
                expected_source = item.get("purchase_id", item.get("invoice_id"))
                if receipt_row.get("sale_id") != item["sale_id"] or receipt_row.get("source_id") != expected_source:
                    raise ReconciliationError(f"{item['correction_id']}: rollback receipt IDs mismatch")
                if (receipt_row.get("original_gb") != state["original_gb"] or
                        receipt_row.get("corrected_gb") != state["corrected_gb"] or
                        receipt_row.get("username") != state["username"] or
                        receipt_row.get("amount") != state["amount"]):
                    raise ReconciliationError(f"{item['correction_id']}: rollback receipt fields mismatch")
                if state["current_gb"] != state["corrected_gb"]:
                    raise ReconciliationError(f"{item['correction_id']}: corrected row changed; refusing rollback")
                if state["kind"] == "invoice_service" and state["current_revenue_class"] != "service":
                    raise ReconciliationError(f"{item['correction_id']}: service classification changed; refusing rollback")
                if state.get("registry_status") != "applied":
                    raise ReconciliationError(f"{item['correction_id']}: active applied reconciliation record is missing")
                action = "rollback"
            elif state["kind"] == "invoice_from_grant":
                if state["is_corrected"]:
                    if mode != "dry_run" and state.get("registry_status") != "applied":
                        raise ReconciliationError(f"{item['correction_id']}: corrected data exists without matching reconciliation record")
                    action = "already_applied"
                else:
                    action = "would_apply" if mode == "dry_run" else "applied"
            elif state["current_gb"] == state["corrected_gb"]:
                corrected_state = (state.get("current_revenue_class") == state.get("corrected_revenue_class")
                                   if state["kind"] == "invoice_service" else True)
                original_state = (state.get("current_revenue_class") == state.get("original_revenue_class")
                                  if state["kind"] == "invoice_service" else False)
                if corrected_state:
                    if (state["kind"] == "bf_gift_split" and state["gift_gb"] == 0 and
                            state.get("registry_status") is None):
                        action = "would_apply" if mode == "dry_run" else "applied"
                    else:
                        if mode != "dry_run" and state.get("registry_status") != "applied":
                            raise ReconciliationError(f"{item['correction_id']}: corrected data exists without matching reconciliation record")
                        action = "already_applied"
                elif original_state:
                    action = "would_apply" if mode == "dry_run" else "applied"
                else:
                    raise ReconciliationError(f"{item['correction_id']}: classification does not match original/corrected state")
            else:
                action = "would_apply" if mode == "dry_run" else "applied"
            state["action"] = action
            actions.append(state)

        mutating = any(row["action"] in ("applied", "rollback") for row in actions)
        if mode != "dry_run" and mutating:
            backup_info = _backup_locked(conn, backup_path)
            if any(row["action"] == "applied" and row["kind"] in ("bf_gift_split", "invoice_from_grant")
                   for row in actions):
                next_id = int(conn.execute("SELECT coalesce(max(id),0)+1 FROM sales").fetchone()[0])
                for state in actions:
                    if state["kind"] == "bf_gift_split" and state["action"] == "applied" and state["gift_gb"] > 0:
                        state["grant_sale_id"] = next_id
                        next_id += 1
                    elif state["kind"] == "invoice_from_grant" and state["action"] == "applied":
                        # The reversal row this correction inserts; the prepared
                        # receipt records its exact ID for recovery.
                        state["reversal_sale_id"] = next_id
                        next_id += 1
            report = {
                "report_version": 1,
                "status": "prepared",
                "created_at": _utc_now(),
                "mode": mode,
                "database": str(db_path.resolve()),
                "manifest_sha256": manifest_hash,
                "backup": backup_info,
                "sqlite_integrity_check": integrity,
                "corrections": actions,
                "rollback_source_report": str(rollback_receipt.resolve()) if rollback_receipt else None,
            }
            # This durable prepare receipt plus the database backup survives a
            # crash between the transaction commit and the final report write.
            _write_json_reserved(report_path, report)
            for item, state in zip(items, actions):
                if state["action"] == "applied":
                    if state["kind"] == "invoice_from_grant":
                        cur = conn.execute("UPDATE sales SET gb=?, parent_sale_id=?, revenue_class='traffic' "
                                           "WHERE id=? AND gb=0 AND parent_sale_id IS NULL AND revenue_class='legacy_unknown' "
                                           "AND username=? AND amount=? AND method='invoice' AND created_at=?",
                                           (state["corrected_gb"], state["grant_sale_id"], state["sale_id"],
                                            state["username"], state["amount"], state["sale_created_at"]))
                    elif state["kind"] == "invoice_service":
                        cur = conn.execute("UPDATE sales SET revenue_class='service' WHERE id=? AND gb=0 AND revenue_class='legacy_unknown' "
                                           "AND username IS ? AND amount=? AND method='invoice' AND created_at=?",
                                           (state["sale_id"], state["sale_username"], state["amount"], state["sale_created_at"]))
                    else:
                        cur = conn.execute("UPDATE sales SET gb=? WHERE id=? AND gb=? AND username=? AND amount=? AND created_at=?",
                                           (state["corrected_gb"], state["sale_id"], state["original_gb"],
                                            state["username"], state["amount"], state["sale_created_at"]))
                elif state["action"] == "rollback":
                    if state["kind"] == "invoice_from_grant":
                        cur = conn.execute("UPDATE sales SET gb=0, parent_sale_id=NULL, revenue_class='legacy_unknown' "
                                           "WHERE id=? AND gb=? AND parent_sale_id=? AND revenue_class='traffic' "
                                           "AND username=? AND amount=? AND method='invoice' AND created_at=?",
                                           (state["sale_id"], state["corrected_gb"], state["grant_sale_id"],
                                            state["username"], state["amount"], state["sale_created_at"]))
                    elif state["kind"] == "invoice_service":
                        cur = conn.execute("UPDATE sales SET revenue_class='legacy_unknown' WHERE id=? AND gb=0 AND revenue_class='service' "
                                           "AND username IS ? AND amount=? AND method='invoice' AND created_at=?",
                                           (state["sale_id"], state["sale_username"], state["amount"], state["sale_created_at"]))
                    else:
                        cur = conn.execute("UPDATE sales SET gb=? WHERE id=? AND gb=? AND username=? AND amount=? AND created_at=?",
                                           (state["original_gb"], state["sale_id"], state["corrected_gb"],
                                            state["username"], state["amount"], state["sale_created_at"]))
                else:
                    continue
                if cur.rowcount != 1:
                    raise ReconciliationError(f"{item['correction_id']}: guarded update affected {cur.rowcount} rows")
                src_type = _registry_source_type(state["kind"])
                src_id = str(item.get("purchase_id", item.get("invoice_id")))
                grant_id = None
                if state["action"] == "applied" and state["kind"] == "invoice_from_grant":
                    # Registry: the grant this invoice reclassified. grant_sale_id is
                    # UNIQUE, so one grant can never back two corrections.
                    grant_id = state["grant_sale_id"]
                    # Exactly the rows the bot's delivered-traffic payment writes: a
                    # grant_reversal dated at the payment (so the cost moves there),
                    # the reclassification record, and the invoice sale pointing at
                    # the grant as its parent.
                    conn.execute("INSERT INTO sales (id,telegram_id,username,gb,amount,method,created_at,source_type,source_id,"
                                 "parent_sale_id,source_event_at,revenue_class) "
                                 "VALUES (?,?,?,?,0,'grant_reversal',?,'invoice_grant_reversal',?,?,?,'adjustment')",
                                 (state["reversal_sale_id"], state["sale_telegram_id"], state["username"],
                                  -state["corrected_gb"], state["sale_created_at"], src_id, grant_id,
                                  state["sale_created_at"]))
                    conn.execute("INSERT INTO sales_source_keys (source_type,source_id,sale_id) VALUES ('invoice_grant_reversal',?,?)",
                                 (src_id, state["reversal_sale_id"]))
                    conn.execute("INSERT INTO invoice_grant_reclassifications "
                                 "(invoice_id,source_grant_sale_id,grant_reversal_sale_id,invoice_sale_id,applied_at) "
                                 "VALUES (?,?,?,?,?)",
                                 (state["invoice_id"], grant_id, state["reversal_sale_id"], state["sale_id"],
                                  state["sale_created_at"]))
                if state["action"] == "applied" and state["kind"] == "bf_gift_split" and state["gift_gb"] > 0:
                    grant_id = state["grant_sale_id"]
                    # The prepared receipt already records this exact ID for recovery.
                    conn.execute("INSERT INTO sales (id,telegram_id,username,gb,amount,method,created_at,source_type,source_id,parent_sale_id,source_event_at) "
                                 "SELECT ?,telegram_id,username,?,0,'grant',created_at,'historical_bf_gift',?,id,created_at FROM sales WHERE id=?",
                                 (grant_id, state["gift_gb"], src_id, state["sale_id"]))
                    conn.execute("INSERT INTO sales_source_keys (source_type,source_id,sale_id) VALUES ('historical_bf_gift',?,?)",
                                 (src_id, grant_id))
                if state["action"] == "applied":
                    conn.execute("INSERT INTO financial_reconciliations "
                                 "(correction_id,source_type,source_id,sale_id,original_gb,corrected_gb,grant_sale_id,applied_at,manifest_sha256,status) "
                                 "VALUES (?,?,?,?,?,?,?,?,?,'applied')",
                                 (state["correction_id"], src_type, int(src_id), state["sale_id"],
                                  state["original_gb"], state["corrected_gb"], grant_id, _utc_now(), manifest_hash))
                    if state["kind"] in ("invoice_gb", "invoice_service", "invoice_from_grant"):
                        source_key_type = {"invoice_service": "historical_invoice_service",
                                           "invoice_from_grant": "historical_invoice_from_grant"}.get(state["kind"], "historical_invoice_gb")
                        conn.execute("UPDATE sales SET source_type=?,source_id=? WHERE id=? AND source_type IS NULL AND source_id IS NULL",
                                     (source_key_type, src_id, state["sale_id"]))
                        conn.execute("INSERT OR IGNORE INTO sales_source_keys (source_type,source_id,sale_id) VALUES (?,?,?)",
                                     (source_key_type, src_id, state["sale_id"]))
                else:
                    if state["kind"] == "invoice_from_grant":
                        # Undo exactly what apply inserted; _fetch has just verified these rows.
                        reversal_id = state["reversal_sale_id"]
                        conn.execute("DELETE FROM invoice_grant_reclassifications WHERE invoice_id=? AND source_grant_sale_id=? "
                                     "AND grant_reversal_sale_id=? AND invoice_sale_id=?",
                                     (state["invoice_id"], state["grant_sale_id"], reversal_id, state["sale_id"]))
                        conn.execute("DELETE FROM sales_source_keys WHERE source_type='invoice_grant_reversal' AND source_id=? AND sale_id=?",
                                     (src_id, reversal_id))
                        gone = conn.execute("DELETE FROM sales WHERE id=? AND method='grant_reversal' AND parent_sale_id=? AND gb=? AND amount=0",
                                            (reversal_id, state["grant_sale_id"], -state["corrected_gb"]))
                        if gone.rowcount != 1:
                            raise ReconciliationError(f"{item['correction_id']}: grant reversal row differs; refusing rollback")
                    if state["kind"] == "bf_gift_split":
                        if state["gift_gb"] > 0:
                            key = conn.execute("SELECT sale_id FROM sales_source_keys WHERE source_type='historical_bf_gift' AND source_id=?", (src_id,)).fetchone()
                            if key is None or key["sale_id"] != state.get("grant_sale_id"):
                                raise ReconciliationError(f"{item['correction_id']}: historical BF grant source key changed")
                            grant = conn.execute("SELECT id,username,gb,amount,method,created_at,parent_sale_id,source_type,source_id FROM sales WHERE id=?", (state["grant_sale_id"],)).fetchone()
                            if grant is None or grant["username"] != state["username"] or float(grant["gb"]) != state["gift_gb"] or grant["amount"] != 0 or grant["method"] != "grant" or grant["parent_sale_id"] != state["sale_id"] or grant["source_type"] != "historical_bf_gift" or grant["source_id"] != src_id:
                                raise ReconciliationError(f"{item['correction_id']}: historical BF grant row differs; refusing rollback")
                            conn.execute("DELETE FROM sales WHERE id=?", (state["grant_sale_id"],))
                    conn.execute("UPDATE financial_reconciliations SET status='rolled_back',rolled_back_at=? WHERE correction_id=? AND status='applied'",
                                 (_utc_now(), state["correction_id"]))
            for state in actions:
                if state["action"] == "applied":
                    state["current_gb_after"] = state["corrected_gb"]
                    if state["kind"] == "invoice_service":
                        state["current_revenue_class_after"] = "service"
                    elif state["kind"] == "invoice_from_grant":
                        state["current_revenue_class_after"] = "traffic"
                elif state["action"] == "rollback":
                    state["current_gb_after"] = state["original_gb"]
                    if state["kind"] in ("invoice_service", "invoice_from_grant"):
                        state["current_revenue_class_after"] = "legacy_unknown"
            check = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                raise ReconciliationError(f"target integrity_check failed before commit: {check}")
            conn.commit()
        elif mode != "dry_run":
            conn.commit()

        if mode == "dry_run":
            status = "dry_run"
        elif rollback:
            status = "rolled_back" if mutating else "already_rolled_back"
        else:
            status = "applied" if mutating else "already_applied"
        report = {
            "report_version": 1,
            "status": status,
            "created_at": _utc_now(),
            "mode": mode,
            "database": str(db_path.resolve()),
            "manifest_sha256": manifest_hash,
            "backup": backup_info,
            "sqlite_integrity_check": integrity,
            "corrections": actions,
            "rollback_source_report": str(rollback_receipt.resolve()) if rollback_receipt else None,
        }
    except Exception:
        if mode != "dry_run":
            conn.rollback()
        if reserved_report and report_path.exists():
            try:
                json.loads(report_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                report_path.unlink(missing_ok=True)
        raise
    finally:
        conn.close()

    if report_path:
        if apply:
            _write_json_reserved(report_path, report)
        else:
            if report_path.exists():
                raise ReconciliationError(f"report destination already exists: {report_path}")
            fd = os.open(report_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            try:
                _write_json_reserved(report_path, report)
            except Exception:
                report_path.unlink(missing_ok=True)
                raise
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True, help="SQLite file to inspect/repair; never inferred")
    parser.add_argument("--manifest", type=Path, required=True, help="explicit reviewed correction manifest")
    parser.add_argument("--apply", action="store_true", help="apply the manifest after making a backup")
    parser.add_argument("--backup", type=Path, help="new SQLite backup path (required for --apply)")
    parser.add_argument("--report", type=Path, help="write detailed JSON report; required for --apply")
    parser.add_argument("--rollback-report", type=Path, help="rollback only a previously applied report")
    args = parser.parse_args(argv)
    try:
        report = reconcile(
            args.db, args.manifest, apply=args.apply,
            rollback_receipt=args.rollback_report, backup_path=args.backup,
            report_path=args.report,
        )
    except (ReconciliationError, sqlite3.Error, OSError) as exc:
        print(f"reconciliation refused: {exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report is None:
        print(rendered)
    else:
        print(f"{report['status']}: detailed report written to {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
