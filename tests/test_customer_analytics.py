"""Contract coverage for calendar reports, collector state and customer retention."""

import asyncio
import shutil
import subprocess
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.bot import customer_analytics as analytics, customer_health as health
from backend.bot.sales import TEHRAN, to_gregorian
from backend.bot.units import GIB
from backend.services.marzban import customer_activity as activity
from backend.services.marzban.api import APIService, MarzbanAPIError

MEHR, ABAN, AZAR = ("1405-07", "1405-08", "1405-09")


def at(month, day, hour=0):
    year, number = map(int, month.split("-"))
    return datetime(*to_gregorian(year, number, day), hour, tzinfo=TEHRAN)


@pytest.fixture
def customers(ledger, monkeypatch):
    monkeypatch.setattr(analytics.profit.settings_store, "get_settings", lambda: {
        "cost_per_gb": 1000, "retention_change_threshold": 10,
    })
    with closing(ledger._connect()) as conn, conn:
        conn.execute("CREATE TABLE admins (id INTEGER PRIMARY KEY, username TEXT, panel TEXT, traffic INTEGER)")
        conn.executemany("INSERT INTO admins VALUES (?, ?, 'main', ?)", [(1, "alpha", 35 * GIB), (2, "beta", 12 * GIB)])
    ledger.init_db()
    return ledger


def customer_key(ledger, admin_id):
    with closing(ledger._connect()) as conn:
        return conn.execute("SELECT customer_key FROM retention_customers WHERE admin_id = ?", (admin_id,)).fetchone()[0]


def user(username, *, created=None, owner="alpha", used=0, status="active", expires=None, quota=100, **extra):
    return activity.inventory_user({
        "username": username, "created_at": (created or at(MEHR, 1)).isoformat(),
        "admin": {"username": owner}, "used_traffic": 1, "lifetime_used_traffic": used,
        "proxies": {"vless": {}, "vmess": {}, "trojan": {}}, "status": status, "expire": expires,
        "data_limit": quota, **extra,
    })


def pass_at(when, *users):
    activity.record_inventory(1, "main", list(users), when)


def row_for(report, name):
    return next(row for row in report["customers"] if row["username"] == name)


def book(ledger, when, method, amount, gb=0, name="alpha"):
    return ledger.record_sale(telegram_id=101, username=name, gb=gb, amount=amount, method=method,
                              created_at=when.isoformat())


def test_tehran_jalali_boundaries_and_partial_windows():
    month, previous, partial = analytics.comparison_windows(AZAR, ABAN, at(AZAR, 2, 20))
    assert partial and month.days == previous.days == 1
    assert month.start_time == datetime(2026, 11, 21, 20, 30, tzinfo=timezone.utc)
    assert month.end_time == datetime(2026, 11, 22, 20, 30, tzinfo=timezone.utc)
    assert previous.end_time == at(ABAN, 2).astimezone(timezone.utc)
    assert analytics.comparison_windows(ABAN, AZAR, at(AZAR, 2, 20))[:2] == (previous, month)
    month, previous, partial = analytics.comparison_windows(ABAN, MEHR, at(AZAR, 2))
    assert (month.days, previous.days, partial) == (30, 30, False)
    with pytest.raises(ValueError):
        analytics.comparison_windows(AZAR, "1405-10", at(AZAR, 2))


def test_matched_days_cap_at_shorter_month_and_leap_month():
    window, compare, partial = analytics.comparison_windows("1404-01", "1402-12", at("1404-01", 31))
    assert (window.days, compare.days, partial) == (29, 29, True)
    leap, short, partial = analytics.comparison_windows("1403-12", "1402-12", at("1404-01", 1))
    assert (leap.days, short.days, partial) == (30, 29, False)
    window, compare, partial = analytics.comparison_windows("1404-01", "1403-12", at("1404-01", 1, 23))
    assert (window.days, compare.days, partial) == (0, 0, True)


@pytest.mark.parametrize(("cur", "prev", "category", "percent"), [
    (11, 10, "stable", 10), (9, 10, "stable", -10), (11.01, 10, "increase", 10.1),
    (8.99, 10, "decrease", -10.1), (125, 100, "strong_increase", 25),
    (75, 100, "strong_decrease", -25), (50, 100, "severe_decrease", -50),
    (1, 0, "new_activity", None), (0, 10, "severe_decrease", -100),
    (0, 0, "inactive", None), (0, None, "missing", None), (None, 42, "missing", None),
    (-3, -9, "absolute_only", None), (-1, 0, "absolute_only", None),
])
def test_changes(cur, prev, category, percent):
    result = health.change(cur, prev)
    assert result["severity"] == category
    assert result["percent"] == (pytest.approx(percent) if percent is not None else None)
    if cur is not None and prev is not None:
        assert result["absolute"] == cur - prev


def test_threshold_does_not_change_fixed_strong_severity():
    assert health.change(115, 100, 15)["severity"] == "stable"
    assert health.change(84, 100, 15)["severity"] == "decrease"
    assert health.change(125, 100, 24)["severity"] == "strong_increase"


def test_retries_restarts_resets_renames_and_recreation(customers):
    start = at(AZAR, 2)
    old = user("a", used=15)
    pass_at(start, old)
    assert activity.timestamp(start.isoformat()) == activity.utc_stamp(start)
    # Changing current usage after a reset must preserve lifetime consumption.
    after = user("a", used=28, status="disabled")
    pass_at(start + timedelta(minutes=5), after)
    pass_at(start + timedelta(minutes=5), after)
    customers.init_db()
    pass_at(start + timedelta(minutes=10), user("renamed-a", used=31))
    # Recreate with same name and a different sub-second creation stamp.
    created = start + timedelta(minutes=12, microseconds=190)
    pass_at(start + timedelta(minutes=15), user("renamed-a", used=5, created=created))
    with closing(customers._connect()) as conn:
        days = conn.execute("SELECT bytes, users, counter_gap FROM retention_days WHERE customer_key = ?",
                            (customer_key(customers, 1),)).fetchone()
        assert tuple(days) == (21, 1, 1)
        events = dict(conn.execute("SELECT kind, count FROM retention_event_days"))
        assert events == {"created": 1, "disabled": 1, "reactivated": 1}
        assert conn.execute("SELECT count(*) FROM retention_unique_users WHERE kind = 'created'").fetchone()[0] == 1


def test_confirmed_mutation_retry_and_two_real_resets_count_one_user(customers, monkeypatch):
    now = datetime.now(TEHRAN)
    pass_at(now, user("one"))
    birth = {"created_at": at(MEHR, 1).isoformat()}
    activity.confirmed(1, 1, "one", "reset", birth, "upstream-reply-a")
    activity.confirmed(1, 1, "one", "reset", birth, "upstream-reply-a")
    activity.confirmed(1, 1, "one", "reset", birth, "upstream-reply-b")
    activity.confirmed(1, 1, "one", "deleted", {}, "upstream-delete")
    fresh = now + timedelta(minutes=1)
    activity.confirmed(1, 1, "two", "created", {"created_at": fresh.isoformat()}, "upstream-create")
    pass_at(now + timedelta(minutes=5), user("two", created=fresh))
    with closing(customers._connect()) as conn:
        result = dict(conn.execute("SELECT kind, SUM(count) FROM retention_event_days GROUP BY kind"))
        assert result == {"created": 1, "deleted": 1, "reset": 2}
        result = dict(conn.execute("SELECT kind, count(*) FROM retention_unique_users GROUP BY kind"))
        assert result == {"created": 1, "reset": 1}
        event_ids = conn.execute("SELECT DISTINCT panel_id, generation FROM retention_events WHERE kind = 'reset'").fetchall()
        assert len(event_ids) == 1 and event_ids[0][0] == 1 and len(event_ids[0][1]) == 32


def test_transfer_discontinuities_and_missing_user_are_never_reset_or_delete(customers):
    start = at(AZAR, 3)
    pass_at(start, user("one", used=100), user("two", used=100))
    pass_at(start + timedelta(minutes=5), user("one", owner="beta", used=105), user("two", used=130))
    pass_at(start + timedelta(minutes=10), user("one", owner="beta", used=109), user("two", used=10))
    pass_at(start + timedelta(minutes=15), user("one", owner="beta", used=120))
    with closing(customers._connect()) as conn:
        keys = [customer_key(customers, admin) for admin in (1, 2)]
        stats = {row["customer_key"]: (row["bytes"], row["counter_gap"], row["users"])
                 for row in conn.execute("SELECT * FROM retention_days")}
        assert stats[keys[0]] == (30, 3, 0)
        assert stats[keys[1]] == (15, 1, 1)
        assert set(row[0] for row in conn.execute("SELECT kind FROM retention_events")) == {"transferred_out", "transferred_in"}


def test_partial_or_duplicate_inventory_does_not_mutate_baselines(customers):
    start = at(AZAR, 3)
    pass_at(start, user("one", used=100))
    with pytest.raises(MarzbanAPIError):
        pass_at(start + timedelta(minutes=5), user("one"), user("one"))
    with pytest.raises(MarzbanAPIError):
        activity.inventory_user({"username": "one", "status": "active"})
    with pytest.raises(MarzbanAPIError, match="generation"):
        activity.inventory_user({"username": "one", "status": "active", "admin": None})
    pass_at(start + timedelta(minutes=25), user("one", used=145))
    with closing(customers._connect()) as conn:
        row = conn.execute("SELECT bytes, covered, polling_gap FROM retention_days WHERE customer_key = ?",
                           (customer_key(customers, 1),)).fetchone()
        assert tuple(row) == (45, 0, 1)


def test_lifecycle_snapshot_renewal_and_quota_are_separate_observations(customers):
    moment = at(AZAR, 4)
    pass_at(moment, user("a", expires=100, quota=100))
    pass_at(moment + timedelta(minutes=5), user("a", expires=200, quota=150, status="expired"))
    with closing(customers._connect()) as conn:
        assert {tuple(row) for row in conn.execute("SELECT kind, source FROM retention_events")} == {
            ("renewed", "observed"), ("quota_extended", "observed"), ("expired", "observed"),
        }


def test_same_matched_tehran_day_boundaries_for_all_ledger_metrics(customers):
    now = at(AZAR, 3, 16)
    book(customers, at(MEHR, 1), "card", 20_000, 10)
    book(customers, at(ABAN, 1), "weekly", 30_000, 10)
    book(customers, at(ABAN, 2, 23), "card", 20_000, 10)
    book(customers, at(ABAN, 3), "card", 80_000, 30)
    book(customers, at(AZAR, 1), "wallet_charge", 90_000)
    book(customers, at(AZAR, 1), "weekly", 40_000, 10)
    book(customers, at(AZAR, 2), "settlement", 40_000)
    book(customers, at(AZAR, 2, 23), "wallet", 20_000, 10)
    book(customers, at(AZAR, 2, 23), "grant", 0, 5)
    book(customers, at(AZAR, 3), "card", 100_000, 20)
    customers.record_cash_receipt(source_type="test", source_id="deposit", amount=90_000, username="alpha",
                                  telegram_id=101, channel="card_receipt", purpose="wallet_deposit",
                                  created_at=at(AZAR, 1).isoformat())
    result = analytics.report(AZAR, ABAN, 3, now)
    row = row_for(result, "alpha")
    assert result["matched_days"] and result["selected"]["days"] == 2
    assert row["current"]["revenue"] == 60_000
    assert row["current"]["profit"] == 35_000
    assert row["current"]["credit"] == row["current"]["settlements"] == 40_000
    assert row["current"]["cash_received"] is None and row["current"]["cash_received_recorded"] == 90_000
    assert row["current"]["purchased_gb"] == 20 and row["current"]["gifted_gb"] == 5
    assert row["current"]["consumption_gb"] is None and row["current"]["receivables"] is None
    assert row["comparison"]["revenue"] == 50_000
    assert row["comparison"]["profit"] == 30_000
    assert row["changes"]["revenue"] == {"absolute": 10_000, "percent": 20, "severity": "increase"}
    assert row["changes"]["profit"]["absolute"] == 5_000
    assert row["changes"]["consumption_gb"]["severity"] == "missing"
    assert len(row["trend"]) == 3


def test_legacy_named_rows_resolve_through_rename_and_keep_orphans(customers):
    book(customers, at(MEHR, 1), "card", 5_000, 1, "unknown reseller")
    with closing(customers._connect()) as conn, conn:
        conn.execute("INSERT INTO sales (username, gb, amount, method, created_at) VALUES (?, ?, ?, ?, ?)",
                     ("alpha", 2, 9_000, "card", at(ABAN, 1).isoformat()))
        old_key = customer_key(customers, 1)
        conn.execute("INSERT INTO retention_aliases VALUES ('alpha', ?)", (old_key,))
        conn.execute("UPDATE admins SET username = 'alpha renamed' WHERE id = 1")
        conn.execute("UPDATE retention_customers SET username = 'alpha renamed' WHERE customer_key = ?", (old_key,))
    book(customers, at(AZAR, 1), "card", 14_000, 3, "alpha renamed")
    result = analytics.report(AZAR, ABAN, 3, at(AZAR, 3))
    row = row_for(result, "alpha renamed")
    assert row["current"]["revenue"] == 14_000 and row["comparison"]["revenue"] == 9_000
    assert row_for(result, "unknown reseller")["unresolved"]
    with closing(customers._connect()) as conn, conn:
        conn.execute("UPDATE retention_customers SET admin_id = NULL WHERE admin_id = 1")
        conn.execute("UPDATE admins SET username = 'new owner' WHERE id = 1")
    book(customers, at(AZAR, 1), "card", 77_000, 7, "new owner")
    result = analytics.report(AZAR, ABAN, 3, at(AZAR, 3))
    assert row_for(result, "alpha renamed")["archived"]
    assert row_for(result, "new owner")["current"]["revenue"] == 77_000


def test_first_ledger_month_visible_but_comparison_is_unknown(customers):
    book(customers, at(ABAN, 2), "card", 4_000, 1)
    book(customers, at(AZAR, 2), "card", 8_000, 2)
    result = analytics.report(AZAR, ABAN, 6, at(AZAR, 5))
    row = row_for(result, "alpha")
    assert row["comparison"]["revenue"] == 4_000
    assert row["changes"]["revenue"]["severity"] == "missing"
    assert result["summary"]["revenue_change"] is None


def test_sample_aggregates_remain_consistent_at_midnight(customers):
    first = at(ABAN, 2)
    pass_at(first - timedelta(minutes=5), user("a", used=0))
    for minutes in range(0, 1441, 5):
        pass_at(first + timedelta(minutes=minutes), user("a", used=minutes * GIB))
    with closing(customers._connect()) as conn:
        result = analytics._aggregate_inventory(
            conn, analytics.Window(ABAN, first.date(), (first + timedelta(days=1)).date()),
        )[customer_key(customers, 1)]
    assert result["coverage"]["coverage"] == 1.0
    assert result["values"]["active"] == 1 and result["values"]["consumers"] == 1
    assert result["values"]["consumption_gb"] == 1435
    assert result["values"]["balance_end"] == 35
    assert result["values"]["receivables"] == 0


def classify(before, current, history=()):
    old = {key: before.get(key) for key in analytics.METRICS}
    values = {key: current.get(key) for key in analytics.METRICS}
    changes = {key: health.change(values[key], old[key]) for key in old}
    return health.classify(values, changes, list(history), list(history), old, 10)


def test_health_uses_operational_financial_and_historical_signals():
    old = {key: 100 for key in (*health.OPERATIONS, *health.SECONDARY)}
    assert classify(old, {key: 140 for key in old})["category"] == "strong_growth"
    assert classify(old, {key: 40 for key in old})["category"] == "high_churn_risk"
    falls = {**old, "created": 75, "resets": 80, "active": 85}
    assert classify(old, falls)["category"] == "significant_decline"
    assert classify(old, {**old, "purchased_gb": 60, "balance_days": 30})["signals"] == ["existing_balance"]
    assert classify(old, {**old, "purchased_gb": 60, "balance_days": 30})["category"] == "stable"
    assert "collection_risk" in classify(
        {**old, "credit": 20, "receivables": 100, "settlements": 100},
        {**old, "consumption_gb": 150, "credit": 40, "receivables": 200, "settlements": 60},
    )["signals"]
    assert classify({"revenue": 100}, {"revenue": 1})["category"] == "insufficient"
    assert health.streak([falls, old, {key: 150 for key in old}, {key: 200 for key in old}], 10)["declining"] == 3


def test_incomplete_listing_report_and_mutation_error_do_not_hide_upstream_result(monkeypatch):
    svc = APIService("http://mock", "u", "p")

    async def page(offset, limit, **kwargs):
        return ([{"username": "user", "admin": None}], 2) if offset == 0 else ([], 2)

    monkeypatch.setattr(svc, "get_users_page", page)
    with pytest.raises(MarzbanAPIError, match="Incomplete"):
        asyncio.run(svc.get_all_users_paginated(page_size=1))
    assert not svc.user_inventory_verified

    class Response:
        status_code = 200

        def json(self):
            return {}

    svc.customer_tracking = (1, 1)

    def fail(*args):
        raise RuntimeError("analytics unavailable")

    monkeypatch.setattr(activity, "confirmed", fail)
    asyncio.run(svc._record_mutation(Response(), "one", "reset"))


def test_frontend_filter_sort_and_csv_keep_full_qualifying_report():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    frontend = Path(__file__).parents[1] / "frontend"
    script = r"""
const { filterCustomers, metricKeys, reportCsv } = await import('./src/pages/profit/customerReport.ts')
const rows = Array.from({length: 28}, (_, index) => {
    const sign = index % 2 ? 1 : -1
    return {
        username: index === 0 ? '=SUM(A1)' : 'Customer ' + index,
        current: Object.fromEntries(metricKeys.map(key => [key, index])),
        comparison: Object.fromEntries(metricKeys.map(key => [key, 100])),
        changes: Object.fromEntries(metricKeys.map(key => [key, {absolute: sign * (index + 1), percent: sign * 25, severity: sign > 0 ? 'strong_increase' : 'strong_decrease'}])),
        coverage: { current: {ledger_complete: true}, comparison: {ledger_complete: true}},
        health: {category: 'stable'},
    }
})
const sorted = filterCustomers(rows, '', 'significant', 'revenue', 'all', 'revenue_loss')
if (sorted.length !== 28 || sorted[0].username !== 'Customer 26') throw Error('missing or misordered customers')
if (filterCustomers(rows, '', 'decrease', 'revenue', 'all', 'risk').length !== 14) throw Error('lost declines')
const period = {key: '1405-09', days: 15}
const csv = reportCsv({selected: period, comparison: period}, sorted)
if (csv.split('\r\n').length !== 29 || !csv.includes(`"'=SUM(A1)"`)) throw Error('export truncated or unsafe')
"""
    subprocess.run([node, "--experimental-strip-types", "--input-type=module", "-e", script],
                   cwd=frontend, check=True, capture_output=True, text=True)


def test_new_reactivated_and_inactive_require_their_own_history():
    inactive = {key: 0 for key in (*health.OPERATIONS, *health.SECONDARY)}
    active = {key: 10 for key in inactive}
    first = classify(inactive, active, [inactive, inactive])
    back = classify(inactive, active, [active, inactive])
    paused = classify(active, inactive, [active])
    assert first["category"] == "newly_active" and "first_observed_activity" in first["signals"]
    assert back["category"] == "reactivated" and "resumed_activity" in back["signals"]
    assert paused["category"] == "potentially_inactive" and "observed_inactivity" in paused["signals"]
    assert classify(active, inactive, [dict.fromkeys(active)])["category"] == "high_churn_risk"
    # Missing observation history alone can never establish inactivity or reactivation.
    assert classify({}, inactive)["category"] == "insufficient"
    assert classify({}, active, [active])["category"] == "insufficient"


def test_chart_display_range_does_not_change_customer_assessment_or_averages(customers):
    book(customers, at("1404-12", 1), "card", 75_000, 1)
    book(customers, at("1405-04", 5), "card", 30_000, 1)
    book(customers, at(MEHR, 4), "card", 10_000, 1)
    book(customers, at(AZAR, 1), "card", 2_000, 1)
    short = row_for(analytics.report(AZAR, ABAN, 3, at(AZAR, 3)), "alpha")
    long = row_for(analytics.report(AZAR, ABAN, 12, at(AZAR, 3)), "alpha")
    assert len(short.pop("trend")) == 3 and len(long.pop("trend")) == 12
    assert short == long


def test_full_report_keeps_every_qualifying_customer_and_legacy_balance_is_context(customers):
    names = [f"small-{index}" for index in range(3, 32)]
    with closing(customers._connect()) as conn, conn:
        conn.executemany(
            "INSERT INTO admins (id, username, panel, traffic) VALUES (?, ?, 'main', ?)",
            [(i, name, GIB) for i, name in enumerate(names, 3)],
        )
    book(customers, at(MEHR, 1), "card", 10_000, 1)
    for index, name in enumerate(names):
        book(customers, at(ABAN, 1), "card", 1_000 + index, 1, name=name)
        book(customers, at(AZAR, 1), "card", (500 if index % 2 else 1_500) + index, 1, name=name)
    customers.record_traffic_snapshot(names[0], at(AZAR, 2).date().isoformat(), 3 * GIB, 9 * GIB)
    result = analytics.report(AZAR, ABAN, 3, at(AZAR, 3))
    rows = [row for row in result["customers"] if (row["changes"]["revenue"]["percent"] or 0) > 10
            or (row["changes"]["revenue"]["percent"] or 0) < -10]
    assert len(rows) == len(names)
    assert {row["username"] for row in rows} == set(names)
    context = row_for(result, names[0])
    assert context["coverage"]["current"]["legacy_balance_gb"] == 3
    assert context["current"]["balance_end"] is None


def test_month_boundary_handles_legacy_iso_and_sub_millisecond_rows(customers):
    book(customers, at(MEHR, 1), "card", 1, 1)
    boundary = at(AZAR, 1).astimezone(timezone.utc)
    book(customers, boundary - timedelta(microseconds=100), "card", 500, 1)
    book(customers, boundary + timedelta(microseconds=100), "card", 900, 1)
    with closing(customers._connect()) as conn, conn:
        conn.execute("INSERT INTO sales (username, gb, amount, method, created_at) VALUES (?, ?, ?, ?, ?)",
                     ("alpha", 1, 300, "card", boundary.replace(tzinfo=None).isoformat(sep=" ")))
    result = analytics.report(AZAR, ABAN, 3, at(AZAR, 3))
    alpha = row_for(result, "alpha")
    assert alpha["comparison"]["revenue"] == 0  # Last day of Aban falls outside the two-day baseline.
    assert alpha["current"]["revenue"] == 1200


def test_detailed_events_prune_without_losing_historical_rollups(customers):
    start = datetime.now(TEHRAN)
    activity.confirmed(1, 1, "one", "reset", {}, "test-reset")
    with closing(customers._connect()) as conn, conn:
        conn.execute("CREATE TABLE panels (id INTEGER PRIMARY KEY, is_active INTEGER)")
    activity.prune(start + timedelta(days=95))
    with closing(customers._connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM retention_events").fetchone()[0] == 0
        assert conn.execute("SELECT count FROM retention_event_days WHERE kind = 'reset'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM retention_unique_users WHERE kind = 'reset'").fetchone()[0] == 1


def test_customer_report_route_preserves_superadmin_auth_and_validates_calendar(customers):
    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.auth.auth import get_current_admin
    from backend.config import config

    client = TestClient(app, raise_server_exceptions=False)
    url = f"/{config.URLPATH}/superadmin/profit/customers"
    assert client.get(url).status_code == 401
    try:
        app.dependency_overrides[get_current_admin] = lambda: {"role": "admin", "username": "alpha"}
        assert client.get(url).status_code == 403
        app.dependency_overrides[get_current_admin] = lambda: {"role": "superadmin"}
        response = client.get(url, params={"month": ABAN, "trend": 6})
        assert response.status_code == 200 and response.json()["success"]
        assert len(response.json()["data"]["months"]) == 6
        assert client.get(url, params={"month": ABAN, "comparison": ABAN}).status_code == 422
        assert client.get(url, params={"month": "1405-99", "trend": 6}).status_code == 422
        assert client.get(url, params={"month": ABAN, "trend": 5}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_admin, None)


def test_financial_sidecars_leave_legacy_sale_and_cash_reader_shapes_intact(customers):
    booked = at(AZAR, 1)
    book(customers, booked, "card", 12_000, 2)
    customers.record_cash_receipt(
        source_type="test", source_id="receipt", amount=12_000, telegram_id=101,
        username="alpha", channel="card_receipt", created_at=booked.isoformat(),
    )
    expected = customer_key(customers, 1)
    with closing(customers._connect()) as conn:
        sale = dict(conn.execute("SELECT * FROM sales").fetchone())
        assert "customer_key" not in sale and customers.Sale(**sale).amount == 12_000
        receipt = dict(conn.execute("SELECT * FROM financial_cash_receipts").fetchone())
        assert "customer_key" not in receipt and receipt["amount"] == 12_000
        assert conn.execute("SELECT customer_key FROM retention_sale_owners WHERE sale_id = ?",
                            (sale["id"],)).fetchone()[0] == expected
        assert conn.execute("SELECT customer_key FROM retention_cash_owners WHERE source_type = ? AND source_id = ?",
                            ("test", "receipt")).fetchone()[0] == expected

    usage_invoice = customers.create_invoice(
        telegram_id=101, amount=9_000, description=None, due_at=None, admin_username="alpha",
        usage_gb=3, billing_kind="usage_traffic",
    )
    customers.record_sale(
        telegram_id=101, username="alpha", gb=3, amount=9_000, method="invoice",
        source_type="invoice", source_id=usage_invoice, created_at=booked.isoformat(),
    )
    result = row_for(analytics.report(AZAR, ABAN, 3, at(AZAR, 3)), "alpha")
    assert result["current"]["revenue"] == 21_000
    assert result["current"]["cost"] == 5_000
    assert result["current"]["purchased_gb"] == 2 and result["current"]["purchases"] == 1
