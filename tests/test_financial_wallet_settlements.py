import pytest

from backend.bot import billing, black_friday, db


def test_bf_wallet_settlement_delegates_to_atomic_source_bound_transaction(monkeypatch):
    expected = {"cancelled": 900_000, "applied": 720_000, "excess": 0,
                "remaining": 100_000, "discount": 180_000}
    calls = []
    monkeypatch.setattr(db, "settle_black_friday_wallet_debt",
                        lambda **kwargs: calls.append(kwargs) or expected)
    monkeypatch.setattr(db, "reduce_debt", lambda *_: pytest.fail("debt must not be changed separately"))
    monkeypatch.setattr(db, "record_sale", lambda **_kwargs: pytest.fail("settlement row must be atomic"))

    result = black_friday.settle_debt(
        101, "synthetic_panel", 720_000, 900_000, black_friday.METHOD_WALLET,
        source_id="synthetic-wallet-offer-1",
    )

    assert result == black_friday.DebtSettlement(
        cancelled=900_000, applied=720_000, excess=0, remaining=100_000, discount=180_000,
    )
    assert calls == [{"telegram_id": 101, "username": "synthetic_panel", "paid": 720_000,
                      "credit": 900_000, "source_id": "synthetic-wallet-offer-1"}]


def test_bf_wallet_settlement_requires_stable_offer_source(monkeypatch):
    monkeypatch.setattr(db, "settle_black_friday_wallet_debt",
                        lambda **_kwargs: pytest.fail("missing source must fail before mutation"))
    with pytest.raises(ValueError, match="stable Black Friday settlement source ID"):
        black_friday.settle_debt(
            101, "synthetic_panel", 100, 120, black_friday.METHOD_WALLET,
        )


def test_bf_wallet_autodrain_uses_atomic_helper_and_keeps_public_result_shape(monkeypatch):
    calls = []
    monkeypatch.setattr(black_friday, "debt_quote", lambda _username: (500_000, 400_000, 100_000))
    monkeypatch.setattr(db, "drain_wallet_into_black_friday_debt",
                        lambda **kwargs: calls.append(kwargs) or {
                            "username": "synthetic_panel", "paid": 400_000,
                            "remaining": 0, "cancelled": 500_000,
                            "discount": 100_000, "excess": 0,
                        })
    monkeypatch.setattr(db, "drain_wallet", lambda *_: pytest.fail("wallet must not be drained separately"))
    monkeypatch.setattr(db, "reduce_debt", lambda *_: pytest.fail("debt must not be reduced separately"))
    monkeypatch.setattr(db, "record_sale", lambda **_kwargs: pytest.fail("ledger rows must be atomic"))

    assert black_friday.drain_wallet_into_debt(
        101, {"username": "synthetic_panel"}
    ) == {"username": "synthetic_panel", "paid": 400_000, "remaining": 0}
    assert calls == [{"telegram_id": 101, "username": "synthetic_panel",
                      "original": 500_000, "needed": 400_000}]


def test_normal_wallet_autodrain_uses_atomic_debt_helper(monkeypatch):
    debt = {"telegram_id": 101, "username": "synthetic_panel", "amount": 100_000}
    calls = []
    monkeypatch.setattr(black_friday, "is_active", lambda: False)
    monkeypatch.setattr(db, "list_outstanding_debts", lambda: [debt])
    monkeypatch.setattr(db, "get_wallet_balance", lambda _telegram_id: 100_000)
    monkeypatch.setattr(db, "drain_wallet_into_weekly_debt",
                        lambda telegram_id, username: calls.append((telegram_id, username)) or {
                            "username": username, "paid": 100_000, "remaining": 0,
                        })
    monkeypatch.setattr(db, "drain_wallet", lambda *_: pytest.fail("wallet must not be drained separately"))
    monkeypatch.setattr(db, "reduce_debt", lambda *_: pytest.fail("debt must not be reduced separately"))
    monkeypatch.setattr(db, "record_sale", lambda **_kwargs: pytest.fail("settlement row must be atomic"))

    assert billing.apply_wallet_to_debts(101) == [
        {"username": "synthetic_panel", "paid": 100_000, "remaining": 0}
    ]
    assert calls == [(101, "synthetic_panel")]
