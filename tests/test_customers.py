"""«تحلیل مشتریان»: the engine's calendar, change classes, health rules and the
loader, with hand-made inputs so every number can be checked by eye."""

from datetime import datetime, timedelta, timezone
from itertools import count

import pytest

from backend.bot import customers, db, profit
from backend.bot.customers import Inputs, analyze, change, month_span
from backend.bot.sales import TEHRAN, to_gregorian

UTC = timezone.utc
# Half way through Azar 1405 (30 days): midnight at the start of its 16th day.
HALF = datetime(2026, 12, 7, 0, 0, tzinfo=TEHRAN)
# Azar is running but neither month under test is Azar, so nothing is cut.
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=TEHRAN)
ids = count(1)


def day(key, d, hour=12):
    year, month = profit.parse_month_key(key)
    return datetime(*to_gregorian(year, month, d), hour, tzinfo=TEHRAN)


def sale(user, method, amount, gb, at):
    return db.Sale(
        id=next(ids), telegram_id=1, username=user, gb=gb, amount=amount, method=method,
        created_at=at.astimezone(UTC).isoformat(),
    )


def card(user, key, amount=1_000_000, gb=100.0, d=10):
    return sale(user, "card", amount, gb, day(key, d))


def use(user, key, gb, d=10):
    return (user, day(key, d).astimezone(UTC).replace(tzinfo=None), gb)


def run(sales=(), usage=(), month="1405-08", compare="1405-07", now=NOW,
        usage_from=datetime(2026, 4, 1), daily=(), created=(), remaining=None, debts=None,
        limit=10.0):
    # An anchor sale three months back, so the ledger is deep enough for "new".
    anchor = [card("anchor", "1405-03")]
    rows = list(usage)

    def usage_in(start, end):
        out = {}
        for admin, hour, gb in rows:
            if start <= hour < end:
                out[admin] = out.get(admin, 0.0) + gb
        return out

    report = analyze(Inputs(
        now=now, month=month, compare=compare, threshold=limit, unit_cost=1000.0,
        sales=anchor + list(sales), usage=usage_in, usage_from=usage_from,
        daily=list(daily), created=list(created),
        remaining_gb=remaining or {}, debts=debts or {},
    ))
    return report, {c["username"]: c for c in report["customers"]}


def health(user, **kwargs):
    return run(**kwargs)[1][user]["health"]


# --- calendar ---------------------------------------------------------------

def test_a_month_starts_at_tehran_midnight():
    span = month_span("1405-09")
    assert span.start == datetime(2026, 11, 21, 20, 30, tzinfo=UTC)
    assert span.end == datetime(2026, 12, 21, 20, 30, tzinfo=UTC)
    assert span.first_day == "2026-11-22"
    assert span.last_day == "2026-12-21"


@pytest.mark.parametrize("key,days", [("1404-12", 29), ("1403-12", 30), ("1405-07", 30), ("1405-01", 31)])
def test_half_of_any_month_is_half_of_its_own_length(key, days):
    span = month_span(key, 0.5)
    assert span.end - span.start == timedelta(days=days)
    assert span.cut - span.start == timedelta(days=days / 2)


def test_the_elapsed_fraction_counts_seconds():
    assert customers.elapsed_fraction("1405-09", HALF) == pytest.approx(0.5)
    assert customers.elapsed_fraction("1405-09", day("1405-10", 1)) == 1.0


def test_a_ledger_row_at_a_tehran_midnight_belongs_to_the_new_month():
    just_before = datetime(2026, 11, 21, 20, 29, 59, tzinfo=UTC)  # 23:59:59 Tehran
    at = datetime(2026, 11, 21, 20, 30, tzinfo=UTC)               # 00:00 Tehran, 1 Azar
    report, by = run(
        [sale("a", "card", 100, 1, just_before), sale("a", "card", 700, 7, at)],
        month="1405-09", compare="1405-08", now=day("1405-10", 2),
    )
    assert by["a"]["metrics"]["revenue"]["cur"] == 700
    assert by["a"]["metrics"]["revenue"]["prev"] == 100


# --- change classes ---------------------------------------------------------

def test_exactly_the_threshold_is_stable_and_beyond_it_is_not():
    assert change(110, 100)["cls"] == "stable"
    assert change(90, 100)["cls"] == "stable"
    assert change(33.0, 30.0)["cls"] == "stable"          # float noise must not tip it
    assert change(111, 100)["cls"] == "up"
    assert change(89, 100)["cls"] == "down"
    assert change(110, 100, 5)["cls"] == "up"


def test_strong_and_severe_levels():
    assert change(125, 100)["cls"] == "strong_up"
    assert change(124, 100)["cls"] == "up"
    assert change(75, 100)["cls"] == "strong_down"
    assert change(76, 100)["cls"] == "down"
    assert change(50, 100)["cls"] == "severe_down"
    assert change(0, 100) == {**change(0, 100), "pct": -100.0, "cls": "severe_down", "state": "ok"}


def test_missing_and_zero_baselines():
    assert change(5, None)["state"] == "insufficient"
    assert change(None, 5)["state"] == "insufficient"
    assert change(None, 5)["abs"] is None
    new = change(5, 0)
    assert (new["state"], new["pct"], new["abs"]) == ("new", None, 5)
    quiet = change(0, 0)
    assert (quiet["state"], quiet["pct"], quiet["abs"]) == ("inactive", None, 0)


def test_a_negative_baseline_has_no_percentage_only_the_absolute_change():
    loss = change(300, -200)
    assert (loss["state"], loss["pct"], loss["abs"]) == ("no_pct", None, 500)
    deeper = change(-50, 0)
    assert (deeper["state"], deeper["pct"], deeper["abs"]) == ("no_pct", None, -50)
    assert change(-100, 100)["pct"] == -200.0  # a positive baseline still has one


# --- money ------------------------------------------------------------------

def test_a_settlement_is_a_collection_and_never_a_sale():
    _, by = run([
        card("a", "1405-08", 500_000, 50),
        sale("a", "weekly", 1_000_000, 100, day("1405-08", 11)),
        sale("a", "settlement", 1_000_000, 0, day("1405-08", 12)),
    ])
    m = by["a"]["metrics"]
    assert m["revenue"]["cur"] == 1_500_000          # card + the weekly sale, once
    assert m["credit_purchases"]["cur"] == 1_000_000  # the weekly sale, once
    assert m["collections"]["cur"] == 1_000_000
    assert m["purchases"]["cur"] == 2                # the settlement is no purchase
    assert m["gb_sold"]["cur"] == 150
    assert m["profit"]["cur"] == 1_500_000 - 150 * 1000


def test_grants_and_adjustments_are_no_purchases():
    _, by = run([
        card("a", "1405-08"),
        sale("a", "grant", 0, 40, day("1405-08", 11)),
        sale("a", "bf_discount", -100_000, 0, day("1405-08", 12)),
        sale("a", "wallet_charge", 500_000, 0, day("1405-08", 13)),
    ])
    m = by["a"]["metrics"]
    assert m["purchases"]["cur"] == 1
    assert m["revenue"]["cur"] == 900_000            # the discount is taken off
    assert m["profit"]["cur"] == 900_000 - 140 * 1000  # a grant costs, earns nothing


def test_every_qualifying_customer_is_listed_and_the_unassigned_bucket_is_not():
    sales = [card(f"admin{i:02d}", "1405-08") for i in range(60)]
    sales.append(sale(None, "card", 5, 1, day("1405-08", 3)))
    sales.append(sale("—", "card", 5, 1, day("1405-08", 3)))
    report, by = run(sales)
    assert {f"admin{i:02d}" for i in range(60)} <= set(by)
    assert "—" not in by and None not in by
    assert report["summary"]["total"] == len(by)


def test_months_without_ledger_data_are_no_data_not_zero():
    # The ledger's first row is in Khordad 1405 (the anchor): Ordibehesht is before it.
    _, by = run([card("a", "1405-08")], month="1405-08", compare="1405-01")
    prev = by["a"]["metrics"]["revenue"]
    assert prev["prev"] is None and prev["state"] == "insufficient"


def test_the_trend_is_twelve_months_ending_at_the_selected_month():
    _, by = run([card("a", "1405-08"), card("a", "1405-07", 400_000)])
    trend = by["a"]["trend"]
    assert [t["key"] for t in trend][-2:] == ["1405-07", "1405-08"]
    assert len(trend) == 12
    assert trend[-1]["revenue"] == 1_000_000 and trend[-2]["revenue"] == 400_000


# --- month to date ----------------------------------------------------------

def test_the_running_month_is_compared_with_the_same_share_of_the_other():
    report, by = run(
        [
            sale("a", "card", 2_000_000, 100, day("1405-09", 3)),
            sale("a", "card", 2_000_000, 100, day("1405-08", 5)),   # inside the first half
            sale("a", "card", 3_000_000, 150, day("1405-08", 20)),  # after the cut: left out
        ],
        month="1405-09", compare="1405-08", now=HALF,
    )
    assert report["month"]["mtd"] is True and report["month"]["fraction"] == 0.5
    revenue = by["a"]["metrics"]["revenue"]
    assert (revenue["cur"], revenue["prev"], revenue["cls"]) == (2_000_000, 2_000_000, "stable")
    assert "همین مقطع از ماه قبل" in by["a"]["insight"]


def test_a_finished_month_is_compared_whole():
    report, by = run(
        [card("a", "1405-08", 2_000_000), card("a", "1405-07", 1_000_000, d=5), card("a", "1405-07", 1_000_000, d=25)],
        month="1405-08", compare="1405-07",
    )
    assert report["month"]["mtd"] is False
    assert by["a"]["metrics"]["revenue"]["prev"] == 2_000_000


def test_a_31_day_month_against_a_30_day_one_cuts_at_the_same_fraction():
    # Farvardin 1405 (31 days) running, half way: Esfand 1404 (29 days) is cut
    # at 14.5 days, not at 15.5.
    now = month_span("1405-01", 0.5).cut.astimezone(TEHRAN)
    inside = day("1404-12", 14, hour=1)   # 13 days + 1h in
    outside = day("1404-12", 15, hour=23)  # 14 days + 23h in
    _, by = run(
        [sale("a", "card", 10, 1, inside), sale("a", "card", 90, 9, outside)],
        month="1405-01", compare="1404-12", now=now,
    )
    assert by["a"]["metrics"]["revenue"]["prev"] == 10


# --- coverage ---------------------------------------------------------------

def test_consumption_before_the_log_started_is_no_data_never_zero():
    # The log starts in the middle of Aban: Aban is not covered, Azar is.
    report, by = run(
        [card("a", "1405-09", d=2), card("a", "1405-08")],
        usage=[use("a", "1405-09", 50, d=3)],
        usage_from=day("1405-08", 20, 1).astimezone(UTC).replace(tzinfo=None),
        month="1405-09", compare="1405-08", now=HALF,
    )
    cons = by["a"]["metrics"]["consumption_gb"]
    assert cons["cur"] == 50 and cons["prev"] is None and cons["state"] == "insufficient"
    assert report["coverage"]["consumption_from"] == "2026-11-11"
    assert any("آمار مصرف" in r for r in by["a"]["health_reasons"])


def test_users_and_mit_counters_are_no_data_before_they_started():
    daily = [
        {"day": "2026-12-01", "admin": "a", "users_total": 5, "users_active": 4, "users_with_traffic": 3,
         "created": 2, "resets": 1, "deletes": 0, "snapshot_at": "2026-12-01T10:00:00Z"},
        {"day": "2026-12-05", "admin": "a", "users_total": 6, "users_active": 5, "users_with_traffic": 3,
         "created": 0, "resets": 2, "deletes": 1, "snapshot_at": "2026-12-05T10:00:00Z"},
    ]
    report, by = run([card("a", "1405-09", d=2)], daily=daily, month="1405-09", compare="1405-08", now=HALF)
    m = by["a"]["metrics"]
    assert m["users_active"]["cur"] == 5            # the latest snapshot of the span
    assert m["resets"]["cur"] is None               # Azar began before the counters did
    assert m["users_active"]["prev"] is None and m["deletes"]["prev"] is None
    assert report["coverage"]["snapshots_from"] == "2026-12-01"
    assert report["coverage"]["mutations_from"] == "2026-12-01"

    later = run([card("a", "1405-10", d=2)], daily=daily, month="1405-10", compare="1405-09",
                now=day("1405-10", 29))[1]["a"]["metrics"]
    assert later["resets"]["cur"] == 0 and later["resets"]["prev"] is None


def test_created_users_come_from_the_inventory_and_reach_back():
    created = [{"day": "2026-11-05", "admin": "a", "count": 3}, {"day": "2026-12-02", "admin": "a", "count": 1}]
    daily = [{"day": "2026-12-06", "admin": "a", "users_total": 9, "users_active": 7, "users_with_traffic": 4,
              "created": 0, "resets": 0, "deletes": 0, "snapshot_at": "2026-12-06T10:00:00Z"}]
    _, by = run([card("a", "1405-09", d=2)], daily=daily, created=created,
                month="1405-09", compare="1405-08", now=HALF)
    m = by["a"]["metrics"]
    assert (m["created"]["cur"], m["created"]["prev"]) == (1, 3)


# --- health -----------------------------------------------------------------

def test_no_activity_in_either_month_is_insufficient_data():
    assert health("idle", sales=[sale("idle", "grant", 0, 10, day("1405-07", 4))]) == "insufficient"


def test_a_first_ever_purchase_is_a_new_customer():
    assert health("fresh", sales=[card("fresh", "1405-08")]) == "new"


def test_new_needs_a_ledger_deep_enough_to_know():
    # No anchor three months back: an old customer who had not bought yet could
    # be mistaken for a new one, so it is not called new.
    report = analyze(Inputs(
        now=NOW, month="1405-04", compare="1405-03", threshold=10.0, unit_cost=1000.0,
        sales=[card("fresh", "1405-04")], usage=lambda s, e: {}, usage_from=None,
    ))
    assert report["customers"][0]["health"] != "new"


def test_a_customer_back_after_a_quiet_month_is_returned():
    sales = [card("back", "1405-05"), card("back", "1405-08")]
    assert health("back", sales=sales) == "returned"


def test_a_customer_who_stopped_buying_and_using_is_probably_inactive():
    sales = [card("gone", "1405-07")]
    usage = [use("gone", "1405-07", 80), use("gone", "1405-08", 0.2)]
    report, by = run(sales, usage)
    assert by["gone"]["health"] == "inactive"
    assert by["gone"]["priority"] == 1_000_000 + 500 * 0 + round(0.5 * (1_000_000 - 100_000))


def test_inactive_is_not_claimed_when_usage_was_not_measured():
    sales = [card("gone", "1405-07")]
    _, by = run(sales, usage_from=None)
    assert by["gone"]["health"] != "inactive"


def steady(user, key, gb_used, amount=1_000_000, gb=100.0):
    return [card(user, key, amount, gb)], [use(user, key, gb_used)]


def test_falling_use_and_falling_purchases_together_are_churn_risk():
    s1, u1 = steady("risky", "1405-07", 100, 2_000_000, 200)
    s2, u2 = steady("risky", "1405-08", 60, 1_000_000, 100)
    report, by = run(s1 + s2, u1 + u2)
    c = by["risky"]
    assert c["health"] == "churn_risk"
    assert any("مصرف" in r for r in c["health_reasons"])
    assert any("درآمد" in r or "حجم" in r for r in c["health_reasons"])


def test_gb_and_revenue_falling_together_are_one_signal_not_two():
    s1, u1 = steady("p", "1405-07", 100, 2_000_000, 200)
    s2, u2 = steady("p", "1405-08", 98, 1_000_000, 100)
    assert health("p", sales=s1 + s2, usage=u1 + u2) != "churn_risk"


def test_two_months_of_falling_use_is_churn_risk_even_if_purchases_hold():
    sales, usage = [], []
    for key, gb in (("1405-06", 100), ("1405-07", 70), ("1405-08", 50)):
        s, u = steady("slide", key, gb)
        sales += s
        usage += u
    report, by = run(sales, usage)
    assert by["slide"]["consecutive"] == {"direction": "down", "months": 2, "metric": "consumption_gb"}
    assert by["slide"]["health"] == "churn_risk"
    assert "دو ماه متوالی" in by["slide"]["insight"]


def test_one_month_of_falling_use_is_not_a_run():
    sales, usage = [], []
    for key, gb in (("1405-06", 100), ("1405-07", 100), ("1405-08", 70)):
        s, u = steady("one", key, gb)
        sales += s
        usage += u
    _, by = run(sales, usage)
    assert by["one"]["consecutive"]["months"] == 1
    assert by["one"]["health"] != "churn_risk"


def test_living_off_balance_is_not_churn():
    s1, u1 = steady("saver", "1405-07", 50, 1_000_000, 100)
    s2, u2 = steady("saver", "1405-08", 52, 300_000, 30)
    sales, usage = s1 + s2, u1 + u2
    _, by = run(sales, usage, remaining={"saver": 500.0})
    assert by["saver"]["health"] == "stable"
    assert any("موجودی کافی" in r for r in by["saver"]["health_reasons"])
    assert "موجودی کافی" in by["saver"]["insight"]

    # The same buying and using with next to nothing left is a plain drop.
    _, poor = run(sales, usage, remaining={"saver": 5.0})
    assert poor["saver"]["health"] == "drop"
    # ...and with the balance unknown nothing is assumed.
    _, unknown = run(sales, usage)
    assert unknown["saver"]["health"] == "drop"


@pytest.mark.parametrize("prev_gb,cur_gb,expected", [
    (100, 20, "severe_drop"),     # -80% use, revenue flat: score -56
    (100, 80, "drop"),            # -20%
    (100, 105, "stable"),
    (100, 115, "growth"),
    (100, 150, "strong_growth"),
])
def test_the_trend_labels_follow_consumption(prev_gb, cur_gb, expected):
    s1, u1 = steady("t", "1405-07", prev_gb)
    s2, u2 = steady("t", "1405-08", cur_gb)
    assert health("t", sales=s1 + s2, usage=u1 + u2) == expected


def test_without_usage_data_the_label_comes_from_revenue():
    sales = [card("r", "1405-07", 1_000_000), card("r", "1405-08", 1_300_000, 130)]
    report, by = run(sales, usage_from=None)
    assert by["r"]["health"] == "strong_growth"
    assert by["r"]["metrics"]["consumption_gb"]["state"] == "insufficient"


def test_payment_risk_is_separate_from_health():
    sales = [
        sale("p", "weekly", 1_000_000, 100, day("1405-07", 5)),
        sale("p", "settlement", 1_000_000, 0, day("1405-07", 20)),
        sale("p", "weekly", 3_000_000, 300, day("1405-08", 5)),
    ]
    _, by = run(sales, debts={"p": 3_000_000})
    assert by["p"]["payment_risk"] is True
    assert by["p"]["payment_note"]
    assert by["p"]["debt"] == 3_000_000
    _, none = run(sales, debts={})
    assert none["p"]["payment_risk"] is False


# --- ordering, summary, insight --------------------------------------------

def test_a_five_million_loss_outranks_a_twenty_thousand_one():
    sales = [
        card("big", "1405-07", 6_000_000, 600), card("big", "1405-08", 1_000_000, 100),
        card("small", "1405-07", 1_020_000, 102), card("small", "1405-08", 1_000_000, 100),
    ]
    report, by = run(sales)
    order = [c["username"] for c in report["customers"]]
    assert order.index("big") < order.index("small")
    assert by["big"]["priority"] > 100 * by["small"]["priority"]
    assert by["small"]["priority"] > 0


def test_the_summary_counts_and_totals():
    sales = [
        card("up", "1405-07", 1_000_000, 100), card("up", "1405-08", 3_000_000, 300),
        card("down", "1405-07", 4_000_000, 400), card("down", "1405-08", 1_000_000, 100),
    ]
    report, _ = run(sales)
    s = report["summary"]
    assert s["revenue_up_total"] == 2_000_000
    assert s["revenue_down_total"] == -3_000_000
    assert s["net_revenue_change"] == -1_000_000
    assert s["net_profit_change"] == -900_000  # +1.8M for "up", -2.7M for "down", each net of 1000/GB
    assert sum(s["counts"].values()) == s["total"]


def test_the_insight_is_built_from_the_real_numbers():
    sales, usage = [], []
    for key, gb, amount, size in (("1405-07", 100, 1_000_000, 100), ("1405-08", 65, 600_000, 60)):
        sales.append(card("w", key, amount, size))
        usage.append(use("w", key, gb))
    _, by = run(sales, usage)
    insight = by["w"]["insight"]
    assert "۳۵٪ کاهش" in insight and "۴۰٪ کاهش" in insight
    assert insight.startswith("مصرف این مشتری نسبت به ماه قبل")
    assert insight.endswith(".")


def test_the_pickers_cover_the_ledger_up_to_the_running_month():
    report, _ = run([card("a", "1405-08")])
    keys = [m["key"] for m in report["months"]]
    assert keys[0] == "1405-09" and keys[-1] == "1405-03"
    assert report["compare"]["key"] == "1405-07" and report["month"]["is_current"] is False


# --- the loader -------------------------------------------------------------

def test_report_reads_the_ledger_usage_balances_and_debts(ledger, db_session, monkeypatch):
    from backend.auth.hash import hash_password
    from backend.db.model import Admins, AdminUsageHourly

    monkeypatch.setattr(profit.settings_store, "get_settings", lambda: {"cost_per_gb": 1000})
    admin = Admins(username="nima", hashed_password=hash_password("pw"), panel="p", is_active=True,
                   traffic=250 * 1024 ** 3)
    db_session.add(admin)
    db_session.commit()
    for key, gb in (("1405-07", 40), ("1405-08", 30)):
        db_session.add(AdminUsageHourly(
            admin_id=admin.id, hour=day(key, 10).astimezone(UTC).replace(tzinfo=None), used=gb * 1024 ** 3,
        ))
    db_session.commit()
    for key, amount in (("1405-07", 1_000_000), ("1405-08", 800_000)):
        with ledger._connect() as conn:
            conn.execute(
                "INSERT INTO sales (telegram_id, username, gb, amount, method, created_at) VALUES (1, 'nima', 100, ?, 'card', ?)",
                (amount, day(key, 10).astimezone(UTC).isoformat()),
            )
    with ledger._connect() as conn:
        conn.execute("INSERT INTO debts (username, telegram_id, amount, updated_at) VALUES ('nima', 1, 500, '2026-12-01')")

    report = customers.report("1405-08", "1405-07", now=NOW)
    nima = next(c for c in report["customers"] if c["username"] == "nima")
    assert nima["remaining_gb"] == 250
    assert nima["debt"] == 500
    assert nima["metrics"]["consumption_gb"]["cur"] == 30
    assert nima["metrics"]["revenue"]["pct"] == -20.0
    assert report["coverage"]["ledger_from"] == "2026-10-02"


def test_report_refuses_future_equal_and_malformed_months(ledger):
    with pytest.raises(customers.ReportRequestError):
        customers.report("1405-10", "1405-09", now=NOW)
    with pytest.raises(customers.ReportRequestError):
        customers.report("1405-08", "1405-08", now=NOW)
    with pytest.raises(ValueError):
        customers.report("garbage", "1405-08", now=NOW)
    # A month alone compares with the one before it.
    assert customers.report("1405-08", None, now=NOW)["compare"]["key"] == "1405-07"
