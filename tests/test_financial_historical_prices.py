from fractions import Fraction

import pytest

from backend.bot import black_friday, db


def _weekly_sale(*, sale_id: int, amount: int, gb: float) -> db.Sale:
    return db.Sale(
        id=sale_id,
        telegram_id=101,
        username="synthetic_panel",
        gb=gb,
        amount=amount,
        method="weekly",
        created_at=f"2026-01-0{sale_id}T00:00:00+00:00",
    )


def test_debt_quote_uses_each_retained_sale_price_not_current_price(monkeypatch):
    # Newest-first ledger: the latest 100 GB cost 500,000 Toman (5,000/GB),
    # and the preceding 100 GB cost 200,000 Toman (2,000/GB).
    sales = [
        _weekly_sale(sale_id=2, amount=500_000, gb=100),
        _weekly_sale(sale_id=1, amount=200_000, gb=100),
    ]
    calls = []

    def weekly_rows(username, *, limit):
        calls.append((username, limit))
        return sales

    monkeypatch.setattr(db, "list_weekly_sales_for", weekly_rows)
    monkeypatch.setattr(db, "get_debt", lambda _username: 600_000)
    monkeypatch.setattr(db, "get_effective_price", lambda _username: pytest.fail("current price must not price historical debt"))

    assert black_friday.debt_parts("synthetic_panel", 600_000) == [
        (500_000, Fraction(5000)),
        (100_000, Fraction(2000)),
    ]
    assert black_friday.debt_quote("synthetic_panel") == (600_000, 340_000, 260_000)
    assert calls and all(limit is None for _username, limit in calls)


@pytest.mark.parametrize("current_price", [1_000, 2_400, 9_000])
def test_uncovered_older_debt_stays_unknown_when_current_price_changes(monkeypatch, current_price):
    sales = [_weekly_sale(sale_id=2, amount=100_000, gb=20)]  # 5,000 Toman/GB
    monkeypatch.setattr(db, "list_weekly_sales_for", lambda _username, *, limit: sales)
    monkeypatch.setattr(db, "get_debt", lambda _username: 200_000)
    monkeypatch.setattr(db, "get_effective_price", lambda _username: current_price)

    parts = black_friday.debt_parts("synthetic_panel", 200_000)
    assert parts == [(100_000, Fraction(5000)), (100_000, None)]
    # The known high-price part gets discounted; the unknown remainder stays at face value.
    assert black_friday._discount_parts(parts) == 148_000


def test_debt_with_no_retained_sales_is_fully_unpriced(monkeypatch):
    monkeypatch.setattr(db, "list_weekly_sales_for", lambda _username, *, limit: [])
    monkeypatch.setattr(db, "get_effective_price", lambda _username: 9_000)
    assert black_friday.debt_parts("synthetic_panel", 75_000) == [(75_000, None)]
    assert black_friday._discount_parts([(75_000, None)]) == 75_000
