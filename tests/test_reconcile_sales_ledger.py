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
