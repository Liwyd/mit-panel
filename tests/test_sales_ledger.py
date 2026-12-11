"""The sales ledger: what was written down, and that it is seeded exactly once.

`backend.bot.db` opens its own SQLite file at a path derived from the live
installation, so the fixture points it at a temp file. Without that a test
would append rows to the panel's real data volume.
"""

import pytest


def _clear_backfill_flag(db) -> None:
    """`init_db` already ran the backfill once (finding nothing), so the guard
    row exists. Tests that exercise it directly start from the un-seeded state."""
    with db._connect() as conn:
        conn.execute("DELETE FROM bot_settings WHERE key = 'sales_backfilled'")
        conn.execute("DELETE FROM sales")


def _approve_card(db, *, gb: float, amount: int) -> None:
    request_id = db.create_request(
        admin_telegram_id=111,
        admin_username="alice",
        requested_gb=gb,
        toman_amount=amount,
        receipt_path="/tmp/receipt.jpg",
    )
    db.mark_reviewed(request_id, status="approved", reviewed_by=1)


def test_init_db_is_idempotent(ledger):
    ledger.init_db()
    with ledger._connect() as conn:
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert "sales" in tables


def test_backfill_seeds_the_ledger_once(ledger):
    _clear_backfill_flag(ledger)
    _approve_card(ledger, gb=100, amount=50_000)
    _approve_card(ledger, gb=250, amount=125_000)

    assert ledger.backfill_sales_from_requests() == 2
    # Guard row is stamped, so a restart cannot seed the same receipts again.
    assert ledger.backfill_sales_from_requests() == 0

    sales = ledger.list_sales_since("1970-01-01T00:00:00+00:00")
    assert [(s.gb, s.amount, s.method) for s in sales] == [
        (100, 50_000, "card"),
        (250, 125_000, "card"),
    ]
    assert [(s.source_type, s.source_id) for s in sales] == [
        ("topup_request", "1"), ("topup_request", "2")
    ]


def test_backfill_source_identity_survives_a_retried_backfill(ledger):
    _clear_backfill_flag(ledger)
    _approve_card(ledger, gb=100, amount=50_000)

    assert ledger.backfill_sales_from_requests() == 1
    with ledger._connect() as conn:
        conn.execute("DELETE FROM bot_settings WHERE key = 'sales_backfilled'")
    assert ledger.backfill_sales_from_requests() == 0
    assert len(ledger.list_sales_since("")) == 1


def test_backfill_refuses_to_guess_against_legacy_source_less_sales(ledger):
    _clear_backfill_flag(ledger)
    _approve_card(ledger, gb=100, amount=50_000)
    ledger.record_sale(
        telegram_id=111, username="alice", gb=100, amount=50_000, method="card"
    )

    assert ledger.backfill_sales_from_requests() == 0
    assert len(ledger.list_sales_since("")) == 1
    with ledger._connect() as conn:
        assert not conn.execute(
            "SELECT 1 FROM bot_settings WHERE key = 'sales_backfilled'"
        ).fetchone()


def test_only_approved_card_receipts_are_seeded(ledger):
    _clear_backfill_flag(ledger)
    pending = ledger.create_request(
        admin_telegram_id=222,
        admin_username="bob",
        requested_gb=10,
        toman_amount=1_000,
        receipt_path="/tmp/receipt.jpg",
    )
    approved = ledger.create_request(
        admin_telegram_id=333,
        admin_username="carol",
        requested_gb=20,
        toman_amount=2_000,
        receipt_path="/tmp/receipt.jpg",
    )
    ledger.mark_reviewed(approved, status="approved", reviewed_by=1)
    # An approved invoice payment is money in, but not a traffic sale: the
    # backfill only ever seeded card receipts, because those are the only past
    # sales written down anywhere.
    invoice = ledger.create_request(
        admin_telegram_id=333,
        admin_username=None,
        requested_gb=0,
        toman_amount=2_000,
        receipt_path="/tmp/receipt.jpg",
        kind="invoice",
    )
    ledger.mark_reviewed(invoice, status="approved", reviewed_by=1)

    ledger.backfill_sales_from_requests()
    sales = ledger.list_sales_since("1970-01-01T00:00:00+00:00")
    assert len(sales) == 1
    assert sales[0].username == "carol"
    assert ledger.get_request(pending).status == "pending"


def test_settlements_are_recorded_but_stay_out_of_a_panels_history(ledger):
    ledger.record_sale(
        telegram_id=111, username="alice", gb=100, amount=50_000, method="weekly"
    )
    ledger.record_sale(
        telegram_id=111, username="alice", gb=0, amount=50_000, method="settlement"
    )

    history = ledger.list_sales_for("alice")
    assert [(s.gb, s.method) for s in history] == [(100, "weekly")]

    # The report reads everything since a cutoff and filters the payments out
    # itself, so the settlement is visible there.
    everything = ledger.list_sales_since("1970-01-01T00:00:00+00:00")
    assert {s.method for s in everything} == {"weekly", "settlement"}
    assert ledger.NOT_SALES == (
        "grant", "settlement", "wallet_charge", "bf_discount", "debt_waiver"
    )


def test_record_sale_deduplicates_only_exact_stable_source_identity(ledger):
    values = dict(
        telegram_id=111, username="alice", gb=100, amount=50_000,
        method="card", source_type="topup_request",
    )
    assert ledger.record_sale(**values, source_id=42)
    assert not ledger.record_sale(**values, source_id="42")
    assert ledger.record_sale(**values, source_id=43)
    # Two same-price purchases with distinct source IDs are both legitimate.
    assert len(ledger.list_sales_since("")) == 2
    with pytest.raises(ValueError, match="conflicting sales payload"):
        ledger.record_sale(**{**values, "amount": 60_000}, source_id=42)


def _create_admin(ledger, *, telegram_id=111, username="alice", traffic=0, initial=0):
    with ledger._connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS admins ("
            "id INTEGER PRIMARY KEY, telegram_id INTEGER, username TEXT UNIQUE, "
            "traffic INTEGER, initial_traffic INTEGER)"
        )
        conn.execute(
            "INSERT INTO admins (telegram_id, username, traffic, initial_traffic) "
            "VALUES (?, ?, ?, ?)",
            (telegram_id, username, traffic, initial),
        )


def test_wallet_topup_grant_debit_and_ledger_are_atomic_and_idempotent(ledger):
    _create_admin(ledger)
    ledger.add_wallet_balance(111, 200_000)
    kwargs = dict(
        telegram_id=111, username="alice", paid_gb=100, amount=200_000,
        method="wallet", source_type="wallet_offer", source_id="offer-1", wallet_debit=True,
    )

    first = ledger.complete_topup_purchase(**kwargs)
    replay = ledger.complete_topup_purchase(**kwargs)

    assert first["replayed"] is False and replay["replayed"] is True
    assert ledger.get_wallet_balance(111) == 0
    assert first["new_traffic_bytes"] == 100 * 1024**3
    assert len(ledger.list_sales_since("")) == 1
    with ledger._connect() as conn:
        admin = conn.execute("SELECT traffic, initial_traffic FROM admins WHERE username='alice'").fetchone()
    assert tuple(admin) == (100 * 1024**3, 100 * 1024**3)

    with pytest.raises(ValueError, match="conflicting intent"):
        ledger.complete_topup_purchase(**{**kwargs, "amount": 201_000})


def test_weekly_credit_grant_and_receivable_are_atomic_and_idempotent(ledger):
    _create_admin(ledger)
    ledger.set_weekly_mode("alice", "delayed")
    kwargs = dict(
        telegram_id=111, username="alice", paid_gb=1000, amount=2_000_000,
        method="weekly", source_type="weekly_offer", source_id="offer-2", credit_debt=True,
    )

    first = ledger.complete_topup_purchase(**kwargs)
    replay = ledger.complete_topup_purchase(**kwargs)

    assert first["debt"] == replay["debt"] == 2_000_000
    assert replay["replayed"] is True
    [sale] = ledger.list_sales_since("")
    assert (sale.method, sale.gb, sale.amount) == ("weekly", 1000, 2_000_000)
    with ledger._connect() as conn:
        admin = conn.execute("SELECT traffic, initial_traffic FROM admins WHERE username='alice'").fetchone()
    assert tuple(admin) == (1000 * 1024**3, 1000 * 1024**3)


def test_wallet_topup_rolls_back_every_local_change_on_insufficient_wallet(ledger):
    _create_admin(ledger)
    with pytest.raises(ValueError, match="insufficient"):
        ledger.complete_topup_purchase(
            telegram_id=111, username="alice", paid_gb=100, amount=200_000,
            method="wallet", source_type="wallet_offer", source_id="offer-3", wallet_debit=True,
        )
    assert ledger.list_sales_since("") == []
    with ledger._connect() as conn:
        admin = conn.execute("SELECT traffic, initial_traffic FROM admins WHERE username='alice'").fetchone()
        assert tuple(admin) == (0, 0)
        assert not conn.execute("SELECT 1 FROM financial_operations").fetchone()


def test_to_jalali_turns_nowruz_into_the_first_of_the_year(ledger):
    from datetime import date

    from backend.bot import sales

    assert sales.to_jalali(2026, 3, 21) == (1405, 1, 1)
    # 21 March 2026 is a Saturday, the first day of 1405.
    assert sales.format_day(date(2026, 3, 21)) == "1405/01/01 · شنبه"
    assert sales.day_of("2026-03-21T20:30:00+00:00") == date(2026, 3, 22)


def test_naive_ledger_timestamps_are_interpreted_as_utc(ledger):
    from datetime import date

    from backend.bot.sales import day_of

    # Legacy SQLite datetime('now') values are naive UTC. 20:30 UTC is
    # midnight at the start of 22 November in Tehran.
    assert day_of("2026-11-21 20:30:00") == date(2026, 11, 22)


def test_report_counts_takings_and_keeps_payments_beside_them(ledger):
    from backend.bot import sales, texts

    assert sales.report() == texts.SALES_EMPTY

    ledger.record_sale(telegram_id=111, username="alice", gb=100, amount=50_000, method="card")
    ledger.record_sale(telegram_id=111, username="alice", gb=0, amount=50_000, method="settlement")
    # Handing traffic over costs nothing, so it is history and not takings.
    ledger.record_sale(telegram_id=111, username="alice", gb=10, amount=0, method="grant")

    text = sales.report()
    assert texts.SALES_HEADER.strip() in text
    # One sale, not two: the grant and the settlement stay out of the count.
    assert "کارت 1" in text
    assert texts.SALES_SETTLED_TOTAL.format(total=50_000, count=1) in text


def test_history_lists_one_panel_and_omits_debt_payments(ledger):
    from backend.bot import sales, texts

    ledger.record_sale(telegram_id=111, username="alice", gb=100, amount=50_000, method="card")
    ledger.record_sale(telegram_id=111, username="alice", gb=0, amount=50_000, method="settlement")
    ledger.record_sale(telegram_id=111, username="bob", gb=10, amount=5_000, method="wallet")

    text = sales.history("alice")
    assert texts.HISTORY_HEADER.format(username="alice").strip() in text
    assert "+100 گیگ · کارت · 50,000 تومان" in text
    # A settlement moves no traffic, so it is not one of the charges.
    assert "تسویه‌ی هفتگی" not in text
    assert texts.HISTORY_FOOTER.format(gb=100, count=1) in text

    assert texts.HISTORY_EMPTY.format(username="nobody") == sales.history("nobody")


def test_sales_since_compares_iso_and_sqlite_timestamp_formats_chronologically(ledger):
    with ledger._connect() as conn:
        conn.executemany(
            "INSERT INTO sales (telegram_id, username, gb, amount, method, created_at) "
            "VALUES (1, 'alice', 1, ?, 'card', ?)",
            [
                (1, "2026-11-21 20:29:59"),
                (2, "2026-11-21 20:30:00"),
                (3, "2026-11-21T20:30:00+00:00"),
            ],
        )

    rows = ledger.list_sales_since("2026-11-21T20:30:00+00:00")

    assert [row.amount for row in rows] == [2, 3]
