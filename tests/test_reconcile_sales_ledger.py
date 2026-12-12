import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.reconcile_sales_ledger import ReconciliationError, reconcile


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "reconcile_sales_ledger.py"
SALE_ID = 2
INVOICE_ID = 7
USERNAME = "demo_panel"
AMOUNT = 12345
SALE_AT = "2026-01-02T10:00:00.002000+00:00"
PAID_AT = "2026-01-02T10:00:00.001000+00:00"
INVOICE_CREATED_AT = "2026-01-01T10:00:00+00:00"
DESCRIPTION = "Demo 12.5 GB order"


@pytest.fixture
def manifest(tmp_path):
    import hashlib

    data = {
        "schema_version": 1,
        "corrections": [{
            "correction_id": "synthetic-invoice-gb-correction",
            "sale_id": SALE_ID,
            "invoice_id": INVOICE_ID,
            "username": USERNAME,
            "amount": AMOUNT,
            "method": "invoice",
            "original_gb": 0.0,
            "corrected_gb": 12.5,
            "sale_created_at": SALE_AT,
            "invoice_paid_at": PAID_AT,
            "invoice_status": "paid",
            "invoice_created_at": INVOICE_CREATED_AT,
            "invoice_traffic_gb": 0.0,
            "invoice_usage_gb": 0.0,
            "invoice_week_stamp": None,
            "invoice_description_sha256": hashlib.sha256(DESCRIPTION.encode()).hexdigest(),
            "source_evidence": "Synthetic test fixture; no production correction data.",
        }],
    }
    path = tmp_path / "synthetic-manifest.json"
    path.write_text(json.dumps(data))
    return path


def _database(path: Path) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE sales (
            id INTEGER PRIMARY KEY, telegram_id INTEGER, username TEXT, gb REAL NOT NULL DEFAULT 0,
            amount INTEGER NOT NULL, method TEXT NOT NULL, created_at TEXT NOT NULL,
            source_type TEXT, source_id TEXT, parent_sale_id INTEGER, source_event_at TEXT
        );
        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY, admin_username TEXT, amount INTEGER NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL, paid_at TEXT,
            traffic_gb REAL NOT NULL DEFAULT 0, usage_gb REAL NOT NULL DEFAULT 0,
            week_stamp TEXT, description TEXT
        );
        CREATE TABLE sales_source_keys(source_type TEXT NOT NULL, source_id TEXT NOT NULL, sale_id INTEGER NOT NULL, PRIMARY KEY(source_type,source_id));
        CREATE TABLE financial_reconciliations(
            correction_id TEXT PRIMARY KEY, source_type TEXT NOT NULL, source_id INTEGER NOT NULL,
            sale_id INTEGER NOT NULL UNIQUE, original_gb REAL NOT NULL, corrected_gb REAL NOT NULL,
            grant_sale_id INTEGER UNIQUE, applied_at TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'applied', rolled_back_at TEXT,
            UNIQUE(source_type,source_id));
        INSERT INTO sales VALUES
            (2, 555, 'demo_panel', 0.0, 12345, 'invoice', '2026-01-02T10:00:00.002000+00:00', NULL, NULL, NULL, NULL);
        INSERT INTO invoices VALUES
            (7, 'demo_panel', 12345, 'paid', '2026-01-01T10:00:00+00:00',
             '2026-01-02T10:00:00.001000+00:00', 0.0, 0.0, NULL, 'Demo 12.5 GB order');
        """
    )
    conn.commit()
    conn.close()
    return path


def _gb(path: Path) -> float:
    with sqlite3.connect(path) as conn:
        return conn.execute("SELECT gb FROM sales WHERE id = ?", (SALE_ID,)).fetchone()[0]


def test_dry_run_is_read_only_and_reports_proposed_correction(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    result = reconcile(path, manifest)
    assert result["status"] == "dry_run"
    assert result["corrections"][0]["action"] == "would_apply"
    assert result["corrections"][0]["original_gb"] == 0
    assert result["corrections"][0]["corrected_gb"] == 12.5
    assert result["corrections"][0]["invoice_traffic_gb_unchanged"] == 0
    assert _gb(path) == 0


def test_apply_requires_backup_and_report(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    with pytest.raises(ReconciliationError, match="--backup is required"):
        reconcile(path, manifest, apply=True, report_path=tmp_path / "report.json")
    with pytest.raises(ReconciliationError, match="--report is required"):
        reconcile(path, manifest, apply=True, backup_path=tmp_path / "backup.db")
    assert _gb(path) == 0


def test_apply_makes_backup_applies_once_and_guarded_rollback(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    report_path = tmp_path / "applied.json"
    backup = tmp_path / "before.db"
    result = reconcile(path, manifest, apply=True, backup_path=backup, report_path=report_path)
    assert result["status"] == "applied"
    assert result["backup"]["integrity_check"] == "ok"
    assert result["backup"]["bytes"] > 0
    assert backup.stat().st_mode & 0o777 == 0o600
    assert _gb(path) == 12.5

    repeated = reconcile(path, manifest, apply=True,
                         backup_path=tmp_path / "unused.db", report_path=tmp_path / "repeat.json")
    assert repeated["status"] == "already_applied"
    assert not (tmp_path / "unused.db").exists()

    rollback = reconcile(
        path, manifest, apply=True, rollback_receipt=report_path,
        backup_path=tmp_path / "before-rollback.db", report_path=tmp_path / "rolled-back.json",
    )
    assert rollback["status"] == "rolled_back"
    assert _gb(path) == 0


def test_apply_refuses_source_mismatch_without_partial_update(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE invoices SET traffic_gb = 10 WHERE id = ?", (INVOICE_ID,))
    with pytest.raises(ReconciliationError, match="invoices.traffic_gb mismatch"):
        reconcile(path, manifest, apply=True,
                  backup_path=tmp_path / "backup.db", report_path=tmp_path / "report.json")
    assert _gb(path) == 0
    assert not (tmp_path / "backup.db").exists()


def test_apply_failure_rolls_back_transaction(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TRIGGER reject_sales_update BEFORE UPDATE ON sales "
            "BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END"
        )
    report = tmp_path / "prepared.json"
    with pytest.raises(sqlite3.IntegrityError, match="simulated write failure"):
        reconcile(path, manifest, apply=True,
                  backup_path=tmp_path / "backup.db", report_path=report)
    assert _gb(path) == 0
    assert (tmp_path / "backup.db").is_file()
    assert json.loads(report.read_text())["status"] == "prepared"
    with sqlite3.connect(tmp_path / "backup.db") as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT gb FROM sales WHERE id=?", (SALE_ID,)).fetchone()[0] == 0


def test_cli_apply_uses_separate_read_only_backup_connection_without_hanging(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    report = tmp_path / "apply.json"
    backup = tmp_path / "backup.db"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--db", str(path), "--manifest", str(manifest), "--apply", "--backup", str(backup),
         "--report", str(report)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(report.read_text())["status"] == "applied"
    assert _gb(path) == 12.5


def test_rollback_refuses_if_row_changed_after_apply(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    applied = tmp_path / "applied.json"
    reconcile(path, manifest, apply=True, backup_path=tmp_path / "before.db", report_path=applied)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE sales SET amount = amount + 1 WHERE id = ?", (SALE_ID,))
    with pytest.raises(ReconciliationError, match="sales.amount mismatch"):
        reconcile(path, manifest, apply=True, rollback_receipt=applied,
                  backup_path=tmp_path / "before-rollback.db", report_path=tmp_path / "rollback.json")
    assert _gb(path) == 12.5
    assert not (tmp_path / "before-rollback.db").exists()


def test_existing_report_is_refused_before_any_mutation(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    report = tmp_path / "already-there.json"
    report.write_text("keep this report")
    with pytest.raises(ReconciliationError, match="report destination already exists"):
        reconcile(path, manifest, apply=True, backup_path=tmp_path / "backup.db", report_path=report)
    assert report.read_text() == "keep this report"
    assert _gb(path) == 0
    assert not (tmp_path / "backup.db").exists()


def test_rollback_refuses_manifest_with_changed_correction_amount(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    receipt = tmp_path / "applied.json"
    reconcile(path, manifest, apply=True, backup_path=tmp_path / "before.db", report_path=receipt)
    changed = tmp_path / "changed-manifest.json"
    changed_data = json.loads(manifest.read_text())
    changed_data["corrections"][0]["corrected_gb"] = 15
    changed.write_text(json.dumps(changed_data))
    with pytest.raises(ReconciliationError, match="manifest fingerprint does not match"):
        reconcile(path, changed, apply=True, rollback_receipt=receipt,
                  backup_path=tmp_path / "before-rollback.db", report_path=tmp_path / "rollback.json")
    assert _gb(path) == 12.5
    assert not (tmp_path / "before-rollback.db").exists()


def test_manifest_rejects_nonfinite_quantities_and_duplicate_sale_ids(tmp_path, manifest):
    path = _database(tmp_path / "copy.db")
    malformed = tmp_path / "bad-manifest.json"
    manifest_data = json.loads(manifest.read_text())
    manifest_data["corrections"][0]["corrected_gb"] = float("nan")
    malformed.write_text(json.dumps(manifest_data))
    with pytest.raises(ReconciliationError, match="traffic quantities must be finite"):
        reconcile(path, malformed)
    manifest_data = json.loads(manifest.read_text())
    manifest_data["corrections"].append(dict(manifest_data["corrections"][0], correction_id="duplicate"))
    malformed.write_text(json.dumps(manifest_data))
    with pytest.raises(ReconciliationError, match="sale_id and source IDs must each be unique"):
        reconcile(path, malformed)
    assert _gb(path) == 0


def _bf_fixture(tmp_path):
    path = _database(tmp_path / "bf-copy.db")
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO sales VALUES (9,555,'demo_panel',12,2400,'bf_card','2026-01-02T10:00:00.002000+00:00',NULL,NULL,NULL,NULL)")
        conn.execute("CREATE TABLE black_friday_purchases (id INTEGER PRIMARY KEY,telegram_id INTEGER,username TEXT,kind TEXT,amount INTEGER,list_amount INTEGER,paid_gb REAL,gift_gb REAL,method TEXT,created_at TEXT)")
        conn.execute("INSERT INTO black_friday_purchases VALUES (4,555,'demo_panel','new_panel',2400,2900,10,2,'card','2026-01-02T10:00:00.004000+00:00')")
    return path


def _bf_manifest(tmp_path):
    data = {"schema_version": 1, "corrections": [{
        "correction_id": "synthetic-bf-split", "kind": "bf_gift_split", "sale_id": 9,
        "purchase_id": 4, "username": "demo_panel", "sale_method": "bf_card", "sale_amount": 2400,
        "sale_gb": 12, "sale_created_at": "2026-01-02T10:00:00.002000+00:00",
        "purchase_kind": "new_panel", "purchase_amount": 2400, "purchase_list_amount": 2900,
        "purchase_paid_gb": 10, "purchase_gift_gb": 2, "purchase_method": "card",
        "purchase_created_at": "2026-01-02T10:00:00.004000+00:00", "max_link_delta_ms": 10,
        "source_evidence": "Synthetic fixture with explicit source IDs.",
    }]}
    p = tmp_path / "synthetic-bf-manifest.json"; p.write_text(json.dumps(data)); return p


def test_bf_split_apply_is_idempotent_and_rollback_preserves_registry(tmp_path):
    path = _bf_fixture(tmp_path); manifest_path = _bf_manifest(tmp_path)
    receipt = tmp_path / "bf-applied.json"
    result = reconcile(path, manifest_path, apply=True, backup_path=tmp_path / "bf-before.db", report_path=receipt)
    assert result["status"] == "applied"
    grant_id = result["corrections"][0]["grant_sale_id"]
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT gb FROM sales WHERE id=9").fetchone()[0] == 10
        assert conn.execute("SELECT username,gb,amount,method,parent_sale_id,source_type,source_id FROM sales WHERE id=?", (grant_id,)).fetchone() == ("demo_panel",2,0,"grant",9,"historical_bf_gift","4")
        assert conn.execute("SELECT sale_id FROM sales_source_keys WHERE source_type='historical_bf_gift' AND source_id='4'").fetchone()[0] == grant_id
    again = reconcile(path, manifest_path, apply=True, backup_path=tmp_path / "unused.db", report_path=tmp_path / "again.json")
    assert again["status"] == "already_applied"
    rolled = reconcile(path, manifest_path, apply=True, rollback_receipt=receipt,
                       backup_path=tmp_path / "bf-rollback-backup.db", report_path=tmp_path / "bf-rolled.json")
    assert rolled["status"] == "rolled_back"
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT gb FROM sales WHERE id=9").fetchone()[0] == 12
        assert conn.execute("SELECT count(*) FROM sales WHERE id=?", (grant_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT status FROM financial_reconciliations WHERE correction_id='synthetic-bf-split'").fetchone()[0] == "rolled_back"
        assert conn.execute("SELECT sale_id FROM sales_source_keys WHERE source_type='historical_bf_gift' AND source_id='4'").fetchone()[0] == grant_id


def test_invoice_service_classification_preserves_amount_and_gb(tmp_path, manifest):
    import hashlib
    path = _database(tmp_path / "service-copy.db")
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE sales ADD COLUMN revenue_class TEXT NOT NULL DEFAULT 'legacy_unknown'")
    item = json.loads(manifest.read_text())["corrections"][0]
    item.update({"kind": "invoice_service", "correction_id": "synthetic-service-classification",
                "invoice_description_sha256": hashlib.sha256(DESCRIPTION.encode()).hexdigest()})
    for key in ("original_gb", "corrected_gb", "method", "invoice_status", "invoice_traffic_gb",
                "invoice_usage_gb", "invoice_week_stamp"):
        item.pop(key, None)
    data = {"schema_version": 1, "corrections": [item]}
    service_manifest = tmp_path / "service-manifest.json"; service_manifest.write_text(json.dumps(data))
    dry = reconcile(path, service_manifest)
    assert dry["corrections"][0]["action"] == "would_apply"
    receipt = tmp_path / "service-applied.json"
    applied = reconcile(path, service_manifest, apply=True, backup_path=tmp_path / "service-before.db", report_path=receipt)
    assert applied["corrections"][0]["current_revenue_class_after"] == "service"
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT gb,amount,revenue_class FROM sales WHERE id=?", (SALE_ID,)).fetchone() == (0,AMOUNT,"service")
    rollback = reconcile(path, service_manifest, apply=True, rollback_receipt=receipt,
                         backup_path=tmp_path / "service-rollback.db", report_path=tmp_path / "service-rolled.json")
    assert rollback["status"] == "rolled_back"
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT gb,amount,revenue_class FROM sales WHERE id=?", (SALE_ID,)).fetchone() == (0,AMOUNT,"legacy_unknown")


def test_bf_apply_failure_rolls_back_sale_and_registry_atomically(tmp_path):
    path = _bf_fixture(tmp_path); manifest_path = _bf_manifest(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TRIGGER reject_bf_grant BEFORE INSERT ON sales WHEN new.method='grant' "
                     "BEGIN SELECT RAISE(ABORT,'synthetic grant failure'); END")
    receipt = tmp_path / "bf-prepared.json"
    with pytest.raises(sqlite3.IntegrityError, match="synthetic grant failure"):
        reconcile(path, manifest_path, apply=True, backup_path=tmp_path / "bf-failure-backup.db", report_path=receipt)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT gb FROM sales WHERE id=9").fetchone()[0] == 12
        assert conn.execute("SELECT count(*) FROM financial_reconciliations").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM sales_source_keys WHERE source_type='historical_bf_gift'").fetchone()[0] == 0
    assert json.loads(receipt.read_text())["status"] == "prepared"


def test_service_sale_with_no_panel_name_is_named_explicitly_and_rolls_back(tmp_path, manifest):
    import hashlib

    path = _database(tmp_path / "unnamed-sale.db")
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE sales ADD COLUMN revenue_class TEXT NOT NULL DEFAULT 'legacy_unknown'")
        # An invoice paid before sales were booked under their panel: no username.
        conn.execute("UPDATE sales SET username = NULL WHERE id = ?", (SALE_ID,))
    item = json.loads(manifest.read_text())["corrections"][0]
    item.update({"kind": "invoice_service", "correction_id": "synthetic-unnamed-service",
                 "invoice_description_sha256": hashlib.sha256(DESCRIPTION.encode()).hexdigest()})
    for key in ("original_gb", "corrected_gb", "method", "invoice_status", "invoice_traffic_gb",
                "invoice_usage_gb", "invoice_week_stamp"):
        item.pop(key, None)

    # Without the explicit null the sale is expected to carry the invoice's panel.
    strict = tmp_path / "strict.json"
    strict.write_text(json.dumps({"schema_version": 1, "corrections": [item]}))
    with pytest.raises(ReconciliationError, match="sales.username mismatch"):
        reconcile(path, strict)

    item["sale_username"] = None
    explicit = tmp_path / "explicit.json"
    explicit.write_text(json.dumps({"schema_version": 1, "corrections": [item]}))
    assert reconcile(path, explicit)["corrections"][0]["action"] == "would_apply"
    receipt = tmp_path / "applied.json"
    reconcile(path, explicit, apply=True, backup_path=tmp_path / "before.db", report_path=receipt)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT username, gb, amount, revenue_class FROM sales WHERE id=?",
                            (SALE_ID,)).fetchone() == (None, 0, AMOUNT, "service")
    again = reconcile(path, explicit, apply=True,
                      backup_path=tmp_path / "unused.db", report_path=tmp_path / "again.json")
    assert again["status"] == "already_applied"
    reconcile(path, explicit, apply=True, rollback_receipt=receipt,
              backup_path=tmp_path / "before-rollback.db", report_path=tmp_path / "rolled-back.json")
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT username, revenue_class FROM sales WHERE id=?",
                            (SALE_ID,)).fetchone() == (None, "legacy_unknown")


# --- grant -> sale reclassification (invoice_from_grant) -------------------

GRANT_ID = 1
GRANT_AT = "2026-01-02T09:58:00.100000+00:00"
LIVE_DESCRIPTION = "Demo 12.5 GB order"


def _grant_database(path: Path) -> Path:
    """A schema-migrated DB: a free 12.5 GB grant, then a paid invoice for it booked with 0 GB."""
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE sales (
            id INTEGER PRIMARY KEY, telegram_id INTEGER, username TEXT, gb REAL NOT NULL DEFAULT 0,
            amount INTEGER NOT NULL, method TEXT NOT NULL, created_at TEXT NOT NULL,
            source_type TEXT, source_id TEXT, parent_sale_id INTEGER, source_event_at TEXT,
            revenue_class TEXT NOT NULL DEFAULT 'legacy_unknown'
        );
        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY, admin_username TEXT, amount INTEGER NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL, paid_at TEXT,
            traffic_gb REAL NOT NULL DEFAULT 0, usage_gb REAL NOT NULL DEFAULT 0,
            week_stamp TEXT, description TEXT
        );
        CREATE TABLE sales_source_keys(source_type TEXT NOT NULL, source_id TEXT NOT NULL, sale_id INTEGER NOT NULL, PRIMARY KEY(source_type,source_id));
        CREATE TABLE financial_reconciliations(
            correction_id TEXT PRIMARY KEY, source_type TEXT NOT NULL, source_id INTEGER NOT NULL,
            sale_id INTEGER NOT NULL UNIQUE, original_gb REAL NOT NULL, corrected_gb REAL NOT NULL,
            grant_sale_id INTEGER UNIQUE, applied_at TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'applied', rolled_back_at TEXT,
            UNIQUE(source_type,source_id));
        CREATE TABLE invoice_grant_reclassifications (
            invoice_id INTEGER PRIMARY KEY, source_grant_sale_id INTEGER NOT NULL UNIQUE,
            grant_reversal_sale_id INTEGER NOT NULL UNIQUE, invoice_sale_id INTEGER NOT NULL UNIQUE,
            applied_at TEXT NOT NULL);
        CREATE TABLE invoice_grant_reservations (
            source_grant_sale_id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL UNIQUE,
            created_at TEXT NOT NULL);
        """
    )
    conn.execute(
        "INSERT INTO sales (id, telegram_id, username, gb, amount, method, created_at) "
        "VALUES (?, 555, 'demo_panel', 12.5, 0, 'grant', ?)", (GRANT_ID, GRANT_AT))
    conn.execute(
        "INSERT INTO sales (id, telegram_id, username, gb, amount, method, created_at) "
        "VALUES (?, 555, 'demo_panel', 0, ?, 'invoice', ?)", (SALE_ID, AMOUNT, SALE_AT))
    conn.execute(
        "INSERT INTO invoices (id, admin_username, amount, status, created_at, paid_at, description) "
        "VALUES (?, 'demo_panel', ?, 'paid', ?, ?, ?)",
        (INVOICE_ID, AMOUNT, INVOICE_CREATED_AT, PAID_AT, LIVE_DESCRIPTION))
    conn.commit()
    conn.close()
    return path


def _grant_manifest(tmp_path: Path, **changes) -> Path:
    import hashlib

    item = {
        "correction_id": "synthetic-invoice-from-grant",
        "kind": "invoice_from_grant",
        "sale_id": SALE_ID, "invoice_id": INVOICE_ID, "grant_sale_id": GRANT_ID,
        "username": USERNAME, "amount": AMOUNT, "corrected_gb": 12.5,
        "sale_created_at": SALE_AT, "invoice_paid_at": PAID_AT,
        "invoice_created_at": INVOICE_CREATED_AT, "grant_created_at": GRANT_AT,
        "invoice_description_sha256": hashlib.sha256(LIVE_DESCRIPTION.encode()).hexdigest(),
        "source_evidence": "Synthetic fixture: the grant row delivered the GB this invoice charges for.",
    }
    item.update(changes)
    path = tmp_path / f"grant-manifest-{len(list(tmp_path.glob('grant-manifest-*')))}.json"
    path.write_text(json.dumps({"schema_version": 1, "corrections": [item]}))
    return path


def _rows(path: Path, query: str, args=()):
    with sqlite3.connect(path) as conn:
        return conn.execute(query, args).fetchall()


def _grant_state(path: Path):
    return {
        "sales": _rows(path, "SELECT id, username, gb, amount, method, created_at, source_type, source_id, "
                             "parent_sale_id, source_event_at, revenue_class FROM sales ORDER BY id"),
        "reclassifications": _rows(path, "SELECT * FROM invoice_grant_reclassifications"),
        "keys": _rows(path, "SELECT * FROM sales_source_keys ORDER BY source_type, source_id"),
    }


def test_grant_reclassification_writes_what_the_live_delivered_traffic_payment_writes(tmp_path):
    path = _grant_database(tmp_path / "grant.db")
    manifest_path = _grant_manifest(tmp_path)

    dry = reconcile(path, manifest_path)
    assert dry["status"] == "dry_run" and dry["corrections"][0]["action"] == "would_apply"
    assert dry["corrections"][0]["grant_sale_id"] == GRANT_ID
    before = _grant_state(path)
    assert before["reclassifications"] == [] and len(before["sales"]) == 2  # a dry run writes nothing

    applied = reconcile(path, manifest_path, apply=True,
                        backup_path=tmp_path / "before.db", report_path=tmp_path / "applied.json")
    assert applied["status"] == "applied"
    after = _grant_state(path)
    [reversal_id] = [row[0] for row in after["sales"] if row[4] == "grant_reversal"]
    assert reversal_id == 3
    by_id = {row[0]: row for row in after["sales"]}
    # The grant itself is untouched.
    assert by_id[GRANT_ID] == before["sales"][0]
    # The invoice sale now sells the GB, with the grant as its parent.
    assert by_id[SALE_ID][1:4] == (USERNAME, 12.5, AMOUNT)
    assert by_id[SALE_ID][8] == GRANT_ID and by_id[SALE_ID][10] == "traffic"
    # The reversal cancels the grant's GB on the payment date, at no money.
    assert by_id[reversal_id] == (
        reversal_id, USERNAME, -12.5, 0, "grant_reversal", SALE_AT,
        "invoice_grant_reversal", str(INVOICE_ID), GRANT_ID, SALE_AT, "adjustment",
    )
    assert after["reclassifications"] == [(INVOICE_ID, GRANT_ID, reversal_id, SALE_ID, SALE_AT)]
    assert ("invoice_grant_reversal", str(INVOICE_ID), reversal_id) in after["keys"]
    assert _rows(path, "SELECT correction_id, source_type, source_id, sale_id, original_gb, corrected_gb, "
                       "grant_sale_id, status FROM financial_reconciliations") == [
        ("synthetic-invoice-from-grant", "invoice_from_grant", INVOICE_ID, SALE_ID, 0.0, 12.5, GRANT_ID, "applied")]
    # Net GB of the panel: the grant (+12.5) and its reversal (-12.5) cancel, the sale carries 12.5.
    assert sum(row[2] for row in after["sales"] if row[4] in ("grant", "grant_reversal")) == 0
    assert applied["corrections"][0]["reversal_sale_id"] == reversal_id

    repeated = reconcile(path, manifest_path, apply=True,
                         backup_path=tmp_path / "unused.db", report_path=tmp_path / "repeat.json")
    assert repeated["status"] == "already_applied"
    assert repeated["corrections"][0]["action"] == "already_applied"
    assert not (tmp_path / "unused.db").exists()
    assert _grant_state(path) == after
    assert reconcile(path, manifest_path)["corrections"][0]["action"] == "already_applied"

    rolled = reconcile(path, manifest_path, apply=True, rollback_receipt=tmp_path / "applied.json",
                       backup_path=tmp_path / "before-rollback.db", report_path=tmp_path / "rolled-back.json")
    assert rolled["status"] == "rolled_back"
    restored = _grant_state(path)
    assert restored["reclassifications"] == []
    assert len(restored["sales"]) == 2
    # Everything but the audit source key (columns 6-7) is back as it was; that key
    # stays on the invoice sale, as it does for the other invoice corrections.
    strip = lambda rows: [row[:6] + row[8:] for row in rows]  # noqa: E731
    assert strip(restored["sales"]) == strip(before["sales"])
    assert restored["sales"][1][6:8] == ("historical_invoice_from_grant", str(INVOICE_ID))
    assert not [key for key in restored["keys"] if key[0] == "invoice_grant_reversal"]
    assert _rows(path, "SELECT status FROM financial_reconciliations") == [("rolled_back",)]


def test_grant_reclassification_refuses_a_grant_that_was_already_reclassified(tmp_path):
    path = _grant_database(tmp_path / "grant.db")
    manifest_path = _grant_manifest(tmp_path)
    with sqlite3.connect(path) as conn:
        # Another invoice (id 99) already took this grant, the way the bot records it.
        conn.execute("INSERT INTO sales (id, telegram_id, username, gb, amount, method, created_at, parent_sale_id) "
                     "VALUES (50, 555, 'demo_panel', -12.5, 0, 'grant_reversal', '2026-01-01T00:00:00+00:00', ?)",
                     (GRANT_ID,))
        conn.execute("INSERT INTO invoice_grant_reclassifications VALUES (99, ?, 50, 51, '2026-01-01T00:00:00+00:00')",
                     (GRANT_ID,))
    before = _grant_state(path)
    with pytest.raises(ReconciliationError, match="already reclassified"):
        reconcile(path, manifest_path)
    with pytest.raises(ReconciliationError, match="already reclassified"):
        reconcile(path, manifest_path, apply=True,
                  backup_path=tmp_path / "backup.db", report_path=tmp_path / "report.json")
    assert _grant_state(path) == before
    assert not (tmp_path / "backup.db").exists()


@pytest.mark.parametrize("statement, message", [
    ("INSERT INTO invoice_grant_reservations VALUES (1, 98, '2026-01-01T00:00:00+00:00')", "reserved by a pending invoice"),
    ("INSERT INTO sales (id, telegram_id, username, gb, amount, method, created_at, parent_sale_id) "
     "VALUES (50, 555, 'demo_panel', -12.5, 0, 'grant_reversal', '2026-01-01T00:00:00+00:00', 1)",
     "already has derived sales rows"),
    ("INSERT INTO sales_source_keys VALUES ('invoice_grant_reversal', '7', 50)", "grant reversal already exists"),
])
def test_grant_reclassification_refuses_a_grant_that_is_reserved_or_reversed(tmp_path, statement, message):
    path = _grant_database(tmp_path / "grant.db")
    with sqlite3.connect(path) as conn:
        if "sales_source_keys" in statement:
            conn.execute("INSERT INTO sales (id, telegram_id, username, gb, amount, method, created_at) "
                         "VALUES (50, 555, 'demo_panel', -12.5, 0, 'grant_reversal', '2026-01-01T00:00:00+00:00')")
        conn.execute(statement)
    with pytest.raises(ReconciliationError, match=message):
        reconcile(path, _grant_manifest(tmp_path))


def test_grant_reclassification_refuses_gb_mismatch_wrong_user_and_non_grant_rows(tmp_path):
    path = _grant_database(tmp_path / "grant.db")
    before = _grant_state(path)
    # The invoiced GB differs from the grant's.
    with pytest.raises(ReconciliationError, match="GB does not match"):
        reconcile(path, _grant_manifest(tmp_path, corrected_gb=12.0))
    # The grant belongs to another panel.
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE sales SET username = 'someone_else' WHERE id = ?", (GRANT_ID,))
    with pytest.raises(ReconciliationError, match="not a grant row of demo_panel"):
        reconcile(path, _grant_manifest(tmp_path))
    # A grant of the right panel, but sent to another Telegram account.
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE sales SET username = 'demo_panel', telegram_id = 556 WHERE id = ?", (GRANT_ID,))
    with pytest.raises(ReconciliationError, match="another Telegram account"):
        reconcile(path, _grant_manifest(tmp_path))
    # The row is not a free grant at all.
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE sales SET telegram_id = 555, method = 'card' WHERE id = ?", (GRANT_ID,))
    with pytest.raises(ReconciliationError, match="not a grant row"):
        reconcile(path, _grant_manifest(tmp_path))
    # The named grant does not exist.
    with pytest.raises(ReconciliationError, match="does not exist"):
        reconcile(path, _grant_manifest(tmp_path, grant_sale_id=404))
    # The invoice sale belongs to another panel than the manifest says.
    with pytest.raises(ReconciliationError, match="sales.username mismatch"):
        reconcile(path, _grant_manifest(tmp_path, username="someone_else"))
    assert _grant_state(path)["reclassifications"] == before["reclassifications"]
    assert [row[2] for row in _grant_state(path)["sales"]] == [12.5, 0]


def test_grant_reclassification_manifest_rules(tmp_path):
    path = _grant_database(tmp_path / "grant.db")
    for bad in (0, -1, float("nan")):
        with pytest.raises(ReconciliationError, match="GB must be finite and positive"):
            reconcile(path, _grant_manifest(tmp_path, corrected_gb=bad))
    with pytest.raises(ReconciliationError, match="needs explicit source evidence"):
        reconcile(path, _grant_manifest(tmp_path, source_evidence=" "))
    # Two invoices cannot both claim the same grant.
    item = json.loads(_grant_manifest(tmp_path).read_text())["corrections"][0]
    twin = dict(item, correction_id="second", sale_id=8, invoice_id=8)
    both = tmp_path / "both.json"
    both.write_text(json.dumps({"schema_version": 1, "corrections": [item, twin]}))
    with pytest.raises(ReconciliationError, match="one invoice only"):
        reconcile(path, both)


def test_grant_reclassification_refuses_rollback_after_the_rows_changed(tmp_path):
    path = _grant_database(tmp_path / "grant.db")
    manifest_path = _grant_manifest(tmp_path)
    receipt = tmp_path / "applied.json"
    reconcile(path, manifest_path, apply=True, backup_path=tmp_path / "before.db", report_path=receipt)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE sales SET gb = -1 WHERE method = 'grant_reversal'")
    with pytest.raises(ReconciliationError, match="do not match the grant reclassification shape"):
        reconcile(path, manifest_path, apply=True, rollback_receipt=receipt,
                  backup_path=tmp_path / "before-rollback.db", report_path=tmp_path / "rollback.json")
    assert not (tmp_path / "before-rollback.db").exists()


def test_grant_reclassification_apply_failure_leaves_nothing_behind(tmp_path):
    path = _grant_database(tmp_path / "grant.db")
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TRIGGER reject_reclass BEFORE INSERT ON invoice_grant_reclassifications "
                     "BEGIN SELECT RAISE(ABORT, 'synthetic reclassification failure'); END")
    before = _grant_state(path)
    with pytest.raises(sqlite3.IntegrityError, match="synthetic reclassification failure"):
        reconcile(path, _grant_manifest(tmp_path), apply=True,
                  backup_path=tmp_path / "backup.db", report_path=tmp_path / "prepared.json")
    assert _grant_state(path) == before
    assert _rows(path, "SELECT count(*) FROM financial_reconciliations") == [(0,)]


def test_mixed_manifest_applies_every_kind_once_and_rolls_back_together(tmp_path):
    """The shape of a real clean-up: traffic from a grant, traffic with no grant, and upkeep service."""
    import hashlib

    path = _grant_database(tmp_path / "mixed.db")
    texts = {20: "Plain 60 GB invoice", 21: "Bot upkeep invoice"}
    with sqlite3.connect(path) as conn:
        # Invoice 20: traffic with no grant row behind it.
        conn.execute("INSERT INTO sales (id, telegram_id, username, gb, amount, method, created_at) "
                     "VALUES (20, 556, 'other_panel', 0, 174000, 'invoice', '2026-01-03T10:00:00.002000+00:00')")
        conn.execute("INSERT INTO invoices (id, admin_username, amount, status, created_at, paid_at, description) "
                     "VALUES (20, 'other_panel', 174000, 'paid', '2026-01-03T09:00:00+00:00', "
                     "'2026-01-03T10:00:00.001000+00:00', ?)", (texts[20],))
        # Invoice 21: upkeep whose sale predates panel attribution (no username).
        conn.execute("INSERT INTO sales (id, telegram_id, username, gb, amount, method, created_at) "
                     "VALUES (21, 557, NULL, 0, 292350, 'invoice', '2026-01-04T10:00:00.002000+00:00')")
        conn.execute("INSERT INTO invoices (id, admin_username, amount, status, created_at, paid_at, description) "
                     "VALUES (21, 'upkeep_panel', 292350, 'paid', '2026-01-04T09:00:00+00:00', "
                     "'2026-01-04T10:00:00.001000+00:00', ?)", (texts[21],))
    base = json.loads(_grant_manifest(tmp_path).read_text())["corrections"][0]
    gb_item = {
        "correction_id": "mixed-gb", "kind": "invoice_gb", "sale_id": 20, "invoice_id": 20,
        "username": "other_panel", "amount": 174000, "method": "invoice", "original_gb": 0.0,
        "corrected_gb": 60.0, "sale_created_at": "2026-01-03T10:00:00.002000+00:00",
        "invoice_paid_at": "2026-01-03T10:00:00.001000+00:00", "invoice_status": "paid",
        "invoice_created_at": "2026-01-03T09:00:00+00:00", "invoice_traffic_gb": 0.0,
        "invoice_usage_gb": 0.0, "invoice_week_stamp": None,
        "invoice_description_sha256": hashlib.sha256(texts[20].encode()).hexdigest(),
        "source_evidence": "Synthetic: no grant row exists for this panel.",
    }
    service_item = {
        "correction_id": "mixed-service", "kind": "invoice_service", "sale_id": 21, "invoice_id": 21,
        "username": "upkeep_panel", "sale_username": None, "amount": 292350,
        "sale_created_at": "2026-01-04T10:00:00.002000+00:00",
        "invoice_paid_at": "2026-01-04T10:00:00.001000+00:00",
        "invoice_created_at": "2026-01-04T09:00:00+00:00",
        "invoice_description_sha256": hashlib.sha256(texts[21].encode()).hexdigest(),
        "source_evidence": "Synthetic: bot upkeep invoice.",
    }
    manifest_path = tmp_path / "mixed.json"
    manifest_path.write_text(json.dumps(
        {"schema_version": 1, "corrections": [base, gb_item, service_item]}))
    before = _grant_state(path)

    dry = reconcile(path, manifest_path)
    assert [row["action"] for row in dry["corrections"]] == ["would_apply"] * 3
    assert _grant_state(path) == before

    applied = reconcile(path, manifest_path, apply=True,
                        backup_path=tmp_path / "before.db", report_path=tmp_path / "applied.json")
    assert applied["status"] == "applied"
    sales = {row[0]: row for row in _grant_state(path)["sales"]}
    assert (sales[SALE_ID][2], sales[SALE_ID][8]) == (12.5, GRANT_ID)
    assert (sales[20][2], sales[20][8], sales[20][10]) == (60.0, None, "legacy_unknown")
    assert (sales[21][1], sales[21][2], sales[21][10]) == (None, 0, "service")
    assert len([row for row in sales.values() if row[4] == "grant_reversal"]) == 1

    again = reconcile(path, manifest_path, apply=True,
                      backup_path=tmp_path / "unused.db", report_path=tmp_path / "again.json")
    assert again["status"] == "already_applied"
    assert [row["action"] for row in again["corrections"]] == ["already_applied"] * 3

    rolled = reconcile(path, manifest_path, apply=True, rollback_receipt=tmp_path / "applied.json",
                       backup_path=tmp_path / "before-rollback.db", report_path=tmp_path / "rolled-back.json")
    assert rolled["status"] == "rolled_back"
    assert [row[:5] for row in _grant_state(path)["sales"]] == [row[:5] for row in before["sales"]]
    assert [row[10] for row in _grant_state(path)["sales"]] == [row[10] for row in before["sales"]]
