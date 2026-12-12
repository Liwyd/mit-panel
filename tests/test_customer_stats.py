"""What «تحلیل مشتریان» records: the hourly census, MIT-side counters, the
created-by-day inventory, the hooks that feed them, and the endpoint."""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.auth.hash import hash_password
from backend.bot import customer_stats
from backend.db.model import Admins, AdminUsageHourly
from backend.services.marzban import usage_recorder

from backend.config import config

URL = f"/{config.URLPATH}/superadmin/customers"

# 2026-12-12 09:30 UTC is 13:00 in Tehran, the 21st of Azar.
NOW = datetime(2026, 12, 12, 9, 30)
TODAY = "2026-12-12"


@pytest.fixture(autouse=True)
def fresh_inventory_memo(monkeypatch):
    monkeypatch.setattr(customer_stats, "_created_done", {})


def rows(ledger, table="customer_daily"):
    with ledger._connect() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY day, admin")]


def user(owner="nima", status="active", used=0, online=None, created=None):
    return {"owner": owner, "status": status, "used": used, "online": online, "created": created}


# --- the census ------------------------------------------------------------

def test_the_census_counts_what_the_definitions_say():
    census = customer_stats.census_of(
        [
            user("Nima", "active", used=5),                                  # active, has traffic
            user("nima", "disabled", used=0, online=NOW - timedelta(hours=3)),  # online recently
            user("nima", "active", used=0, online=NOW - timedelta(hours=30)),   # neither
            user("nima", "expired", used=0),
            user("other"),
        ],
        NOW,
    )
    nima = census["nima"]
    assert (nima.total, nima.active, nima.with_traffic) == (4, 2, 2)
    assert census["other"].total == 1


def test_the_census_is_idempotent(ledger):
    census = {"nima": customer_stats.Census(total=4, active=3, with_traffic=2)}
    assert customer_stats.record_census("p", census, NOW) == 1
    first = rows(ledger)
    # Same counts again, a minute later: nothing is written, nothing changes.
    assert customer_stats.record_census("p", census, NOW + timedelta(minutes=1)) == 0
    assert rows(ledger) == first
    assert len(first) == 1
    assert (first[0]["day"], first[0]["users_total"], first[0]["users_active"]) == (TODAY, 4, 3)


def test_it_is_taken_at_most_once_an_hour_per_admin(ledger):
    customer_stats.record_census("p", {"nima": customer_stats.Census(total=4)}, NOW)
    customer_stats.record_census("p", {"nima": customer_stats.Census(total=9)}, NOW + timedelta(minutes=59))
    assert rows(ledger)[0]["users_total"] == 4
    # An hour on it is taken again, replacing the row of the same day.
    customer_stats.record_census("p", {"nima": customer_stats.Census(total=9)}, NOW + timedelta(minutes=61))
    after = rows(ledger)
    assert len(after) == 1 and after[0]["users_total"] == 9


def test_the_census_never_touches_the_counters_nor_they_the_census(ledger):
    customer_stats.record_mutation("nima", "create")
    customer_stats.record_mutation("nima", "reset")
    customer_stats.record_census("p", {"nima": customer_stats.Census(total=4, active=3, with_traffic=2)}, datetime.utcnow())
    customer_stats.record_mutation("nima", "delete")
    row = rows(ledger)[0]
    assert (row["created"], row["resets"], row["deletes"]) == (1, 1, 1)
    assert (row["users_total"], row["users_active"], row["users_with_traffic"]) == (4, 3, 2)


def test_a_day_with_only_counters_has_no_census_numbers(ledger):
    customer_stats.record_mutation("nima", "create")
    row = rows(ledger)[0]
    assert row["users_total"] is None and row["snapshot_at"] is None


def test_the_day_is_the_tehran_day():
    assert customer_stats.tehran_day(datetime(2026, 12, 12, 20, 29)) == "2026-12-12"
    assert customer_stats.tehran_day(datetime(2026, 12, 12, 20, 30)) == "2026-12-13"


# --- created by day ---------------------------------------------------------

def test_created_by_day_is_refreshed_once_a_day_and_never_goes_down(ledger):
    made = datetime(2026, 12, 1, 8, 0)
    two = customer_stats.census_of([user(created=made), user(created=made)], NOW)
    customer_stats.record_census("p", {"nima": two["nima"]}, NOW)
    assert rows(ledger, "customer_created") == [{"day": "2026-12-01", "admin": "nima", "count": 2}]

    # One of them was deleted: a lower count must not erase what was seen. The
    # refresh does not even run again the same day.
    one = customer_stats.census_of([user(created=made)], NOW)
    customer_stats.record_census("p", {"nima": one["nima"]}, NOW + timedelta(hours=2))
    assert rows(ledger, "customer_created")[0]["count"] == 2
    # The next day it runs, and MAX still holds.
    customer_stats.record_census("p", {"nima": one["nima"]}, NOW + timedelta(days=1))
    assert rows(ledger, "customer_created")[0]["count"] == 2
    # A higher count (more users found for that day) is taken.
    more = customer_stats.census_of([user(created=made)] * 3, NOW)
    customer_stats.record_census("p", {"nima": more["nima"]}, NOW + timedelta(days=2))
    assert rows(ledger, "customer_created")[0]["count"] == 3


# --- MIT-side counters -----------------------------------------------------

def test_counters_increment_per_operation_and_ignore_the_rest(ledger):
    for op in ("create", "create", "reset", "delete", "update", "something"):
        customer_stats.record_mutation("nima", op)
    row = rows(ledger)[0]
    assert (row["created"], row["resets"], row["deletes"]) == (2, 1, 1)
    customer_stats.record_mutation(None, "create")
    assert len(rows(ledger)) == 1


def test_a_failing_counter_never_raises(ledger, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(customer_stats, "bump", boom)
    customer_stats.record_mutation("nima", "create")  # must not raise


def fake_marzban_task(status):
    from backend.services.marzban.task import AdminTaskService

    async def respond(*args, **kwargs):
        return status

    task = AdminTaskService.__new__(AdminTaskService)
    task.admin_username = "nima"
    task.api_service = SimpleNamespace(reset_user_traffic=respond, delete_user=respond)
    return task


def test_a_confirmed_reset_and_delete_through_the_panel_are_counted(ledger):
    task = fake_marzban_task(200)
    assert asyncio.run(task.reset_user_usage_in_panel("u1")) is True
    assert asyncio.run(task.delete_user_from_panel("u1")) is True
    row = rows(ledger)[0]
    assert (row["resets"], row["deletes"], row["created"]) == (1, 1, 0)


def test_a_refused_reset_or_delete_is_not_counted(ledger):
    task = fake_marzban_task(500)
    assert asyncio.run(task.reset_user_usage_in_panel("u1")) is False
    assert asyncio.run(task.delete_user_from_panel("u1")) is False
    assert rows(ledger) == []


@pytest.mark.parametrize("code,counted", [(200, True), (404, False), (403, False)])
def test_tracked_accounts_count_only_a_confirmed_change(ledger, monkeypatch, code, counted):
    from backend.services import task_handler

    async def mutate(*args, **kwargs):
        return code, "x"

    monkeypatch.setattr(task_handler.consumption, "mutate", mutate)
    admin = SimpleNamespace(id=1, username="nima")
    task = SimpleNamespace(api_service_for_main_tasks=None)
    asyncio.run(task_handler._consumption_change(admin, task, "u1", "delete", None))
    asyncio.run(task_handler._consumption_change(admin, task, "u1", "update", None))
    got = rows(ledger)
    assert (len(got) == 1 and got[0]["deletes"] == 1) is counted
    assert not counted or got[0]["resets"] == 0


def test_a_new_marzban_user_is_counted_once_it_is_ledgered(ledger, db_session, marzban_panel):
    from backend.services import task_handler

    user_input = SimpleNamespace(email="u1", total=1024)
    check = SimpleNamespace(reduce_usage=lambda *a: None)
    response = task_handler._finalize_marzban_create(db_session, check, "nima", user_input)
    assert response.success is True
    assert rows(ledger)[0]["created"] == 1


# --- the recorder -----------------------------------------------------------

@pytest.fixture()
def panel_admin(db_session, marzban_panel):
    db_session.add(Admins(username="Nima", hashed_password=hash_password("pw"),
                          panel=marzban_panel.name, is_active=True, traffic=10))
    db_session.add(Admins(username="empty", hashed_password=hash_password("pw"),
                          panel=marzban_panel.name, is_active=True, traffic=10))
    db_session.add(Admins(username="elsewhere", hashed_password=hash_password("pw"),
                          panel="another", is_active=True, traffic=10))
    db_session.commit()
    return marzban_panel.name


def test_the_recorder_censuses_its_admins_including_the_empty_ones(ledger, panel_admin):
    slim = [
        {**user("nima", "active", used=3, created=datetime(2026, 12, 2, 8)), "limit": 0},
        {**user("NIMA", "disabled"), "limit": 0},
        {**user("elsewhere", "active"), "limit": 0},
    ]
    usage_recorder._record_census(panel_admin, slim, NOW)
    daily = {r["admin"]: r for r in rows(ledger)}
    assert set(daily) == {"Nima", "empty"}     # another panel's admin is nobody's here
    assert (daily["Nima"]["users_total"], daily["Nima"]["users_active"]) == (2, 1)
    assert daily["empty"]["users_total"] == 0
    assert rows(ledger, "customer_created") == [{"day": "2026-12-02", "admin": "Nima", "count": 1}]
    usage_recorder._record_census(panel_admin, slim, NOW + timedelta(minutes=5))
    assert len(rows(ledger)) == 2


def test_a_failing_census_does_not_break_the_usage_recording(ledger, db_session, panel_admin, monkeypatch):
    monkeypatch.setattr(usage_recorder, "_totals", {})
    monkeypatch.setattr(usage_recorder, "BETWEEN_PANELS", 0)
    admin_id = db_session.query(Admins).filter_by(username="Nima").one().id
    passes = iter([
        [{"owner": "Nima", "used": 1000, "limit": 0, "created": None, "status": "active", "online": None}],
        [{"owner": "Nima", "used": 5000, "limit": 0, "created": None, "status": "active", "online": None}],
    ])

    async def read(panel):
        return next(passes)

    def boom(*args, **kwargs):
        raise RuntimeError("census exploded")

    monkeypatch.setattr(usage_recorder, "_read_panel", read)
    monkeypatch.setattr(usage_recorder, "_record_census", boom)
    asyncio.run(usage_recorder._pass())
    asyncio.run(usage_recorder._pass())      # raised nowhere; the second pass books the growth
    db_session.expire_all()
    booked = db_session.query(AdminUsageHourly).filter_by(admin_id=admin_id).one()
    assert booked.used == 4000


# --- the endpoint -----------------------------------------------------------

@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from backend.api.superadmin import routers
    from backend.app import app
    from backend.auth.auth import get_current_admin

    routers._CUSTOMERS_CACHE.clear()
    app.dependency_overrides[get_current_admin] = lambda: {"role": "superadmin"}
    try:
        yield TestClient(app, raise_server_exceptions=False), routers
    finally:
        app.dependency_overrides.pop(get_current_admin, None)
        routers._CUSTOMERS_CACHE.clear()


@pytest.mark.parametrize("params", [
    {"month": "1405-13"}, {"month": "1405-00"}, {"month": "garbage"}, {"month": "405-09"},
    {"compare": "1405-9"}, {"month": "1405-09", "compare": "1405/08"},
])
def test_a_malformed_month_is_a_400(client, params):
    http, _ = client
    assert http.get(URL, params=params).status_code == 400


def test_months_that_make_no_report_are_a_400(client, ledger):
    http, _ = client
    assert http.get(URL, params={"month": "1405-09", "compare": "1405-09"}).status_code == 400
    assert http.get(URL, params={"month": "1499-01"}).status_code == 400


def test_only_the_superadmin_may_ask(client):
    from backend.app import app
    from backend.auth.auth import get_current_admin

    http, _ = client
    app.dependency_overrides[get_current_admin] = lambda: {"role": "admin", "username": "x"}
    # get_current_superadmin's refusal surfaces as 403 or (existing quirk) 500.
    denied = http.get(URL)
    assert denied.status_code in (403, 500) and "customers" not in denied.text


def test_the_report_is_cached_for_a_minute(client, monkeypatch):
    http, routers = client
    calls = []

    def build(month, compare):
        calls.append((month, compare))
        return {"customers": []}

    monkeypatch.setattr(routers, "_build_customers", build)
    for _ in range(3):
        body = http.get(URL, params={"month": "1405-08", "compare": "1405-07"}).json()
        assert body["success"] is True
    assert calls == [("1405-08", "1405-07")]
    http.get(URL, params={"month": "1405-07"})
    assert len(calls) == 2


def test_a_failing_report_is_a_quiet_failure(client, monkeypatch):
    http, routers = client

    def build(month, compare):
        raise RuntimeError("ledger unreadable")

    monkeypatch.setattr(routers, "_build_customers", build)
    body = http.get(URL).json()
    assert body["success"] is False
