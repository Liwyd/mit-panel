from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
import asyncio

import pytest

from backend.services.monitoring import renewals as r


@pytest.fixture
def servers(ledger):
    with ledger._connect() as conn:
        conn.execute("CREATE TABLE servers (id INTEGER PRIMARY KEY, name TEXT, token TEXT)")
        conn.execute("INSERT INTO servers VALUES (1, 'alpha', 'secret')")
    return ledger


def test_gregorian_clamping():
    assert r.next_date(date(2028, 2, 1), 31) == date(2028, 2, 29)
    assert r.next_date(date(2027, 2, 1), 31) == date(2027, 2, 28)
    assert r.next_date(date(2027, 2, 28), 31) == date(2027, 2, 28)
    assert r.next_date(date(2027, 3, 1), 31) == date(2027, 3, 31)
    assert r.today(datetime(2026, 12, 17, 21, tzinfo=timezone.utc)) == date(2026, 12, 18)


def test_toman_booking_is_idempotent_and_preserves_history(servers):
    on = date(2026, 1, 31)
    state = r.configure(1, "secret", "alpha", Decimal(1000), "TOMAN", 31, on)
    assert state["status"] == "recorded"
    assert state["cost_toman"] == 1000
    r.materialize(on)
    r.materialize(date(2026, 2, 28))
    r.materialize(date(2026, 3, 31))
    r.configure(1, "secret", "renamed", Decimal(2000), "TOMAN", 31, date(2026, 4, 1))
    costs = r.monthly_costs(date(2026, 1, 1), date(2026, 5, 1), date(2026, 4, 1))
    assert costs["total_toman"] == 3000
    assert [i["renewal_date"] for i in costs["items"]] == [
        "2026-04-30", "2026-03-31", "2026-02-28", "2026-01-31"
    ]
    assert costs["items"][0]["status"] == "scheduled"
    assert costs["items"][0]["cost_toman"] is None
    assert costs["items"][-1]["server_name"] == "alpha"


def test_fx_pending_and_quote_provenance(servers):
    on = date(2026, 12, 18)
    r.configure(1, "secret", "alpha", Decimal("12.5"), "USD", 18, on)
    quote = SimpleNamespace(rate_irr=Decimal("9500000"), time=datetime(2026, 12, 17, 13, tzinfo=timezone.utc))
    # A spot quote acquired the next day cannot fill the prior day's expense.
    r.save_quote("USD", quote, datetime(2026, 12, 19, 12, tzinfo=timezone.utc), on)
    r.settle_quotes()
    costs = r.monthly_costs(on, on + timedelta(days=1), on)
    assert costs["pending_count"] == 1
    assert costs["total_toman"] == 0
    # A market-closure quote can have an older source timestamp, provided it
    # was fetched on the actual Tehran renewal day.
    fetched = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
    r.save_quote("USD", quote, fetched, on)
    r.settle_quotes()
    r.settle_quotes()
    costs = r.monthly_costs(on, on + timedelta(days=1), on)
    assert costs["pending_count"] == 0
    assert costs["total_toman"] == 11875000
    assert costs["items"][0]["rate_toman"] == 950000
    assert costs["items"][0]["quote_fetched_at"] == fetched.isoformat()


def test_server_identity_and_config_changes(servers):
    on = date(2026, 12, 15)
    state = r.configure(1, "secret", "alpha", Decimal(5), "EUR", 18, on)
    assert state["days_until"] == 3 and state["due_soon"]
    assert r.state(servers._connect(), 1, "new-token", on)["status"] == "disabled"
    with servers._connect() as conn:
        conn.execute("UPDATE servers SET token = 'new-token' WHERE id = 1")
    r.materialize(date(2026, 12, 18))
    assert r.monthly_costs(on, date(2027, 1, 1), on)["items"] == []
    r.configure(1, "new-token", "new", Decimal(7), "TOMAN", 18, on)
    r.configure(1, "new-token", "new", None, "TOMAN", None, on)
    r.materialize(date(2026, 12, 18))
    assert r.monthly_costs(on, date(2027, 1, 1), on)["items"] == []


def test_late_materialization_never_uses_current_spot(servers):
    r.configure(1, "secret", "alpha", Decimal(3), "EUR", 18, date(2026, 12, 15))
    r.materialize(date(2027, 1, 20))
    costs = r.monthly_costs(date(2026, 12, 1), date(2027, 2, 1), date(2027, 1, 20))
    assert costs["pending_count"] == 2
    assert r.pending_currencies(date(2027, 1, 20)) == []
    assert r.pending_currencies(date(2027, 1, 18)) == ["EUR"]


@pytest.mark.parametrize("amount,currency,day", [
    (Decimal("NaN"), "USD", 1), (Decimal(-1), "TOMAN", 1),
    (Decimal(1), "USD", 32), (None, "USD", 1), (Decimal(1), "GBP", 1),
])
def test_invalid_configuration(servers, amount, currency, day):
    with pytest.raises(ValueError):
        r.configure(1, "secret", "alpha", amount, currency, day, date(2026, 12, 1))


def test_bot_only_database_without_server_table(ledger):
    assert r.monthly_costs(date(2026, 1, 1), date(2026, 2, 1)) == {
        "total_toman": 0, "estimated_total_toman": 0, "pending_count": 0, "items": []
    }


def test_renewal_endpoints(api, server, clock):
    url = f"{api.base}/servers/{server.id}/renewal"
    assert api.get(url).json()["status"] == "disabled"
    response = api.put(url, json={"amount": 20, "currency": "USD", "day": 15})
    assert response.status_code == 200
    assert response.json()["next_renewal_date"] == "2026-12-15"
    assert response.json()["due_soon"]
    items = api.get(f"{api.base}/renewals").json()["items"]
    assert items[0]["server_id"] == server.id
    assert api.get(f"{api.base}/fleet").json()["servers"][0]["renewal"]["currency"] == "USD"
    assert api.put(url, json={"amount": 1, "day": 32}).status_code == 422
    assert api.put(url, json={"amount": 1}).status_code == 422
    assert api.put(url, json={"amount": None, "day": None}).json()["status"] == "disabled"


def test_estimates_are_current_month_only_and_never_book_actuals(servers, monkeypatch):
    now = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(r, "utcnow", lambda: now)
    on = now.date()
    r.configure(1, "secret", "alpha", Decimal("12.5"), "USD", 18, on)
    quote = SimpleNamespace(rate_irr=Decimal("9500000"), time=now - timedelta(hours=12))
    r._save_estimate("USD", quote, now)
    costs = r.monthly_costs(date(2026, 12, 1), date(2027, 1, 21), on)
    current = next(i for i in costs["items"] if i["renewal_date"] == "2026-12-18")
    future = next(i for i in costs["items"] if i["renewal_date"] == "2027-01-18")
    assert current["cost_toman"] is None
    assert current["estimated_cost_toman"] == 11875000
    assert current["estimate_rate_toman"] == 950000
    assert current["estimate_fetched_at"] == now.isoformat()
    assert future["estimated_cost_toman"] is None
    assert costs["total_toman"] == 0
    assert costs["estimated_total_toman"] == 11875000
    r.materialize(date(2026, 12, 18))
    r.settle_quotes()
    costs = r.monthly_costs(date(2026, 12, 1), date(2027, 1, 21), date(2026, 12, 18))
    booked = next(i for i in costs["items"] if i["renewal_date"] == "2026-12-18")
    assert booked["status"] == "pending" and booked["cost_toman"] is None
    assert costs["total_toman"] == costs["estimated_total_toman"] == 0


def test_estimate_cache_expiration_and_warm(servers, monkeypatch):
    now = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(r, "utcnow", lambda: now)
    r.configure(1, "secret", "alpha", Decimal(5), "EUR", 18, now.date())
    calls = []

    async def fetch(currency, at):
        calls.append(currency)
        return SimpleNamespace(rate_irr=Decimal("12000000"), time=at)

    monkeypatch.setattr(r, "fetch_quote", fetch)
    asyncio.run(r.warm_estimates())
    asyncio.run(r.warm_estimates())
    assert calls == ["EUR"]
    now += timedelta(days=7, seconds=1)
    costs = r.monthly_costs(date(2026, 12, 1), date(2027, 1, 1), date(2026, 12, 16))
    assert costs["estimated_total_toman"] == 0
    asyncio.run(r.warm_estimates("EUR"))
    assert calls == ["EUR", "EUR"]
    costs = r.monthly_costs(date(2026, 12, 1), date(2027, 1, 1), date(2026, 12, 16))
    assert costs["estimated_total_toman"] == 6000000


def test_toman_estimate_needs_no_quote(servers):
    on = date(2026, 12, 15)
    r.configure(1, "secret", "alpha", Decimal(12345), "TOMAN", 18, on)
    costs = r.monthly_costs(date(2026, 12, 1), date(2026, 12, 22), on)
    assert costs["estimated_total_toman"] == 12345
    assert costs["items"][0]["estimate_rate_toman"] == 1
    assert costs["items"][0]["estimate_fetched_at"] is None
    assert costs["total_toman"] == 0
