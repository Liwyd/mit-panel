"""Cross-period accounting invariants used by the profit dashboard."""

from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess

import pytest

from backend.bot import profit
from backend.bot.sales import TEHRAN

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=TEHRAN)  # 2 Azar 1405


def _record(
    ledger, *, username="hosein", method="card", amount, gb=0, at=None,
    revenue_class=None,
):
    ledger.record_sale(
        telegram_id=7,
        username=username,
        gb=gb,
        amount=amount,
        method=method,
        revenue_class=revenue_class,
        created_at=(at or datetime(2026, 11, 23, 8, 0, tzinfo=timezone.utc)).isoformat(),
    )


def _cost(monkeypatch, **overrides):
    settings = {
        "cost_per_gb": 1000,
        "traffic_multiplier": 1,
        "fixed_monthly_cost": 0,
        "monthly_revenue_target": 0,
    }
    settings.update(overrides)
    monkeypatch.setattr(profit.settings_store, "get_settings", lambda: settings)


def _month(report, key):
    return next(item for item in report["months"] if item["key"] == key)


def test_prepaid_sale_uses_the_recorded_price_and_paid_volume(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(ledger, amount=10_000_000, gb=5_000)

    report = _month(profit.monthly_report(1, now=NOW), "1405-09")

    assert report["revenue"] == 10_000_000
    assert report["traffic_revenue_gross"] == 10_000_000
    assert report["traffic_discount"] == 0
    assert report["traffic_revenue_net"] == 10_000_000
    assert report["gb_sold"] == 5_000
    assert report["avg_price_per_gb"] == 2_000
    assert report["cost"] == 5_000_000
    assert report["profit"] == 5_000_000


def test_credit_sale_and_later_collection_recognize_revenue_once(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(ledger, method="weekly", amount=2_000_000, gb=1_000)
    _record(
        ledger,
        method="settlement",
        amount=2_000_000,
        at=datetime(2026, 11, 24, 8, 0, tzinfo=timezone.utc),
    )

    report = _month(profit.monthly_report(1, now=NOW), "1405-09")

    assert report["revenue"] == 2_000_000
    assert report["gb_sold"] == 1_000
    assert report["profit"] == 1_000_000


def test_cross_month_collection_stays_out_of_new_month_sales(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(
        ledger,
        method="weekly",
        amount=2_000_000,
        gb=1_000,
        at=datetime(2026, 11, 21, 20, 0, tzinfo=timezone.utc),  # last day of Aban
    )
    _record(
        ledger,
        method="settlement",
        amount=2_000_000,
        at=datetime(2026, 11, 21, 21, 0, tzinfo=timezone.utc),  # first day of Azar in Tehran
    )

    report = profit.monthly_report(2, now=NOW)

    assert _month(report, "1405-08")["revenue"] == 2_000_000
    assert _month(report, "1405-09")["revenue"] == 0
    assert _month(report, "1405-09")["gb_sold"] == 0


def test_month_daily_panel_and_volume_revenue_totals_reconcile(ledger, monkeypatch):
    _cost(monkeypatch, cost_per_gb=564.2857142857)
    _record(ledger, amount=10_000_000, gb=5_000)
    _record(ledger, method="invoice", amount=4_000_000, gb=0)
    _record(ledger, method="settlement", amount=10_000_000, gb=0)
    _record(ledger, username=None, amount=100_000, gb=100)
    _record(ledger, method="grant", amount=0, gb=20)

    selected = profit.overview(1, month_key="1405-09", now=NOW)["selected"]

    assert selected["revenue"] == 14_100_000
    assert selected["traffic_revenue_gross"] == 10_100_000
    assert selected["traffic_discount"] == 0
    assert selected["traffic_revenue_net"] == 10_100_000
    assert selected["unknown_gb_revenue"] == 4_000_000
    assert selected["gb_sold"] == 5_100
    assert selected["gb_free"] == 20
    assert selected["avg_price_per_gb"] == 10_100_000 / 5_100
    assert sum(day["revenue"] for day in selected["daily"]) == selected["revenue"]
    assert sum(row["revenue"] for row in selected["per_admin"]) == selected["revenue"]
    assert sum(row["traffic_revenue_gross"] for row in selected["per_admin"]) == selected["traffic_revenue_gross"]
    assert sum(row["traffic_discount"] for row in selected["per_admin"]) == selected["traffic_discount"]
    assert sum(row["traffic_revenue_net"] for row in selected["per_admin"]) == selected["traffic_revenue_net"]
    assert sum(row["unknown_gb_revenue"] for row in selected["per_admin"]) == selected["unknown_gb_revenue"]
    assert sum(row["gb_sold"] for row in selected["per_admin"]) == selected["gb_sold"]
    assert selected["profit"] == selected["revenue"] - selected["cost"]
    assert (
        selected["traffic_revenue_net"]
        + selected["unknown_gb_revenue"]
        + selected["service_revenue"]
        == selected["revenue"]
    )


def test_traffic_discount_reduces_period_net_price_once(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(ledger, method="weekly", amount=2_000_000, gb=1_000)
    _record(ledger, method="bf_discount", amount=-200_000, gb=0)

    report = _month(profit.monthly_report(1, now=NOW), "1405-09")

    assert report["traffic_revenue_gross"] == 2_000_000
    assert report["traffic_discount"] == 200_000
    assert report["traffic_revenue_net"] == 1_800_000
    assert report["avg_price_per_gb"] == 1_800
    assert report["revenue"] == 1_800_000


def test_no_volume_period_keeps_traffic_adjustment_visible_and_price_null(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(ledger, method="invoice", amount=300_000, gb=0)
    _record(ledger, method="bf_discount", amount=-400_000, gb=0)

    report = _month(profit.monthly_report(1, now=NOW), "1405-09")

    assert report["gb_sold"] == 0
    assert report["traffic_revenue_gross"] == 0
    assert report["traffic_discount"] == 400_000
    assert report["traffic_revenue_net"] == -400_000
    assert report["avg_price_per_gb"] is None
    assert report["revenue"] == -100_000


def test_explicit_service_revenue_is_separate_from_legacy_unknown_gb_revenue(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(ledger, method="invoice", amount=329_000, revenue_class="service")
    _record(ledger, method="invoice", amount=120_000)

    selected = profit.overview(1, month_key="1405-09", now=NOW)["selected"]

    assert selected["revenue"] == 449_000
    assert selected["service_revenue"] == 329_000
    assert selected["unknown_gb_revenue"] == 120_000
    assert selected["avg_price_per_gb"] is None


def test_free_volume_summary_separates_grants_from_reclassified_paid_volume(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(ledger, method="grant", amount=0, gb=500)
    _record(ledger, method="grant_reversal", amount=0, gb=-500)

    selected = profit.overview(1, month_key="1405-09", now=NOW)["selected"]

    assert selected["gb_free_granted"] == 500
    assert selected["gb_free_reclassified"] == 500
    assert selected["gb_free"] == 0
    assert selected["gb_sold"] == 0  # the paired invoice paid row is a separate sale


def test_cash_is_not_inferred_from_sales_and_history_is_marked_incomplete(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(ledger, method="card", amount=2_000_000, gb=1000)

    selected = profit.overview(1, month_key="1405-09", now=NOW)["selected"]

    assert selected["cash_received_recorded"] == 0
    assert selected["cash_receipts_complete"] is False
    assert selected["revenue"] == 2_000_000


def test_per_panel_data_distinguishes_paid_volume_from_revenue_ranking(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(ledger, username="hosein", amount=10_000_000, gb=5_000)
    _record(ledger, username="sorena", amount=5_000_000, gb=6_300)

    selected = profit.overview(1, month_key="1405-09", now=NOW)["selected"]
    rows = {row["username"]: row for row in selected["per_admin"]}

    assert max(rows, key=lambda name: rows[name]["gb_sold"]) == "sorena"
    assert max(rows, key=lambda name: rows[name]["revenue"]) == "hosein"


def test_recorded_sale_price_survives_a_current_price_change(ledger, monkeypatch):
    from backend.bot import db as bot_db

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(bot_db, "datetime", FrozenDateTime)
    _cost(monkeypatch)
    ledger.set_setting("price_per_gb", "2000")
    with ledger._connect() as conn:
        conn.execute(
            "CREATE TABLE admins (id INTEGER PRIMARY KEY, telegram_id INTEGER, "
            "username TEXT UNIQUE, traffic INTEGER, initial_traffic INTEGER)"
        )
        conn.execute(
            "INSERT INTO admins (telegram_id, username, traffic, initial_traffic) "
            "VALUES (7, 'hosein', 0, 0)"
        )
    request_id = ledger.create_request(
        admin_telegram_id=7, admin_username="hosein", requested_gb=5_000,
        toman_amount=10_000_000, receipt_path="receipt.jpg",
    )
    assert ledger.approve_topup_receipt(request_id, reviewer_id=99)
    ledger.set_setting("price_per_gb", "9000")

    report = _month(profit.monthly_report(1, now=NOW), "1405-09")

    assert report["revenue"] == 10_000_000
    assert report["gb_sold"] == 5_000
    assert report["avg_price_per_gb"] == 2_000


def test_pending_rejected_and_cancelled_requests_do_not_become_sales(ledger):
    pending = ledger.create_request(
        admin_telegram_id=7, admin_username="hosein", requested_gb=100,
        toman_amount=200_000, receipt_path="pending.jpg",
    )
    rejected = ledger.create_request(
        admin_telegram_id=7, admin_username="hosein", requested_gb=100,
        toman_amount=200_000, receipt_path="rejected.jpg",
    )
    cancelled = ledger.create_request(
        admin_telegram_id=7, admin_username="hosein", requested_gb=100,
        toman_amount=200_000, receipt_path="cancelled.jpg",
    )
    failed = ledger.create_request(
        admin_telegram_id=7, admin_username="hosein", requested_gb=100,
        toman_amount=200_000, receipt_path="failed.jpg",
    )
    assert ledger.mark_reviewed(rejected, status="rejected", reviewed_by=99)
    assert ledger.mark_reviewed(cancelled, status="cancelled", reviewed_by=99)
    assert ledger.mark_reviewed(failed, status="failed", reviewed_by=99)

    assert ledger.get_request(pending).status == "pending"
    assert ledger.get_request(rejected).status == "rejected"
    assert ledger.get_request(cancelled).status == "cancelled"
    assert ledger.get_request(failed).status == "failed"
    assert ledger.list_sales_since("") == []


def test_transactions_at_tehran_midnight_land_in_the_correct_day_and_month(ledger, monkeypatch):
    _cost(monkeypatch)
    _record(
        ledger, amount=10, gb=1,
        at=datetime(2026, 11, 21, 20, 29, tzinfo=timezone.utc),
    )  # 23:59 Tehran, last day of Aban.
    _record(
        ledger, amount=20, gb=2,
        at=datetime(2026, 11, 21, 20, 30, tzinfo=timezone.utc),
    )  # 00:00 Tehran, first day of Azar.

    report = profit.overview(2, month_key="1405-08", now=NOW)
    aban = report["selected"]
    azar = profit.overview(2, month_key="1405-09", now=NOW)["selected"]
    aban_last = next(day for day in aban["daily"] if day["day"] == 30)
    azar_first = next(day for day in azar["daily"] if day["day"] == 1)

    assert (aban_last["date"], aban_last["revenue"], aban_last["gb_sold"]) == (
        "2026-11-21", 10, 1,
    )
    assert (azar_first["date"], azar_first["revenue"], azar_first["gb_sold"]) == (
        "2026-11-22", 20, 2,
    )
    assert sum(day["revenue"] for day in aban["daily"]) == aban["revenue"]
    assert sum(day["revenue"] for day in azar["daily"]) == azar["revenue"]


def test_frontend_ranking_and_signed_bar_math_run_with_node_typescript():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    frontend = Path(__file__).parents[1] / "frontend"
    script = r'''
const { rankPanels } = await import('./src/pages/profit/panelRanking.ts')
const { signedBarScale, signedBarGeometry } = await import('./src/pages/profit/rankedBarsScale.ts')
const rows = [
  { username: 'hosein', gb_sold: 5000, revenue: 14000000, profit: 10000000 },
  { username: 'sorena', gb_sold: 6300, revenue: 5000000, profit: -1000000 },
  { username: '—', gb_sold: 9000, revenue: 20000000, profit: 20000000 },
]
if (rankPanels(rows, 'gb_sold')[0].username !== 'sorena') throw new Error('GB ranking is not primary')
if (rankPanels(rows, 'revenue')[0].username !== 'hosein') throw new Error('revenue ranking is wrong')
const scale = signedBarScale([-10, 5])
const loss = signedBarGeometry(-10, scale)
const gain = signedBarGeometry(5, scale)
if (scale.zeroPercent !== 66.66666666666666 || loss.widthPercent <= 0 || gain.widthPercent <= 0) {
  throw new Error('signed bars lost their zero axis')
}
'''
    subprocess.run(
        [node, "--experimental-strip-types", "--input-type=module", "-e", script],
        cwd=frontend,
        check=True,
        capture_output=True,
        text=True,
    )
