"""The manual invoice wizard makes revenue purpose and delivered GB explicit."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.bot import approvals, keyboards, profit, texts
from backend.bot.nav import ALL_MENU_TEXTS
from backend.bot.routers import admin_settings
from backend.bot.routers import shop as shop_router
from backend.db.model import Admins
from backend.db.engin import Base


class State:
    def __init__(self, data=None):
        self.data = data or {}
        self.current = None

    async def update_data(self, **kwargs):
        self.data.update(kwargs)

    async def get_data(self):
        return dict(self.data)

    async def set_state(self, value):
        self.current = value

    async def clear(self):
        self.data = {}
        self.current = None


class Message:
    def __init__(self, text=""):
        self.text = text
        self.from_user = SimpleNamespace(id=999)
        self.chat = SimpleNamespace(id=999)
        self.message_id = 55
        self.answers = []
        self.markups = []

    async def answer(self, text, **kwargs):
        self.answers.append(text)
        self.markups.append(kwargs.get("reply_markup"))


class Call:
    def __init__(self, data):
        self.data = data
        self.from_user = SimpleNamespace(id=999)
        self.message = Message()
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append(text)


class Bot:
    async def send_message(self, *args, **kwargs):
        return None


def _seed_ledger_admin(ledger, username, telegram_id):
    engine = create_engine(f"sqlite:///{ledger.bot_config.sqlite_path}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(Admins(
        username=username, hashed_password="x", telegram_id=telegram_id,
        panel="touch", is_active=True, traffic=0, initial_traffic=0,
    ))
    session.commit()
    session.close()
    engine.dispose()


def test_delivered_traffic_invoice_wizard_records_paid_volume_without_grant(
    ledger, monkeypatch, db_session
):
    monkeypatch.setattr(
        admin_settings, "settings", SimpleNamespace(superadmin_id_list=[999])
    )
    monkeypatch.setattr(
        admin_settings, "sessionLocal",
        sessionmaker(bind=db_session.get_bind(), autoflush=False),
    )
    state = State({"invoice_target": 111})
    _seed_ledger_admin(ledger, "hosein", 111)
    db_session.add(Admins(
        username="hosein", hashed_password="x", telegram_id=111,
        panel="touch", is_active=True, traffic=5000 * 1024**3,
        initial_traffic=5000 * 1024**3,
    ))
    db_session.commit()
    ledger.record_sale(
        telegram_id=111, username="hosein", gb=2000, amount=0,
        method="grant", source_type="manual_grant", source_id="hosein-delivered-2000",
    )
    asyncio.run(admin_settings.invoice_kind(
        Call("invoice_kind:delivered_traffic"), state
    ))
    amount_message = Message("4000000")
    asyncio.run(admin_settings.invoice_amount(amount_message, state))
    gb_message = Message("۲۰۰۰")
    asyncio.run(admin_settings.invoice_sold_gb(gb_message, state))
    description_message = Message("هزینه ترافیک تحویل‌شده")
    asyncio.run(admin_settings.invoice_description(description_message, state))
    bot = Bot()
    due_call = Call("invoice_due:none")
    asyncio.run(admin_settings.invoice_due(due_call, state, bot))
    assert state.current == admin_settings.NewInvoice.source_grant
    assert ledger.list_pending_invoices(111) == []
    grant_rows = ledger.list_unreclassified_grants("hosein")
    [grant] = grant_rows
    callback_ids = [
        button.callback_data
        for row in due_call.message.markups[-1].inline_keyboard
        for button in row
    ]
    assert callback_ids == ["invoice_grant:link", "invoice_grant:none"]
    source_call = Call("invoice_grant:link")
    asyncio.run(admin_settings.invoice_grant_source(source_call, state, bot))

    [invoice] = ledger.list_pending_invoices(111)
    assert (invoice.billing_kind, invoice.sold_gb, invoice.traffic_gb,
            invoice.source_grant_sale_id) == (
        "manual_traffic", 2000.0, 0.0, None,
    )
    assert "اتصال پیشنهادی" in due_call.message.answers[-1]

    request_id = ledger.create_request(
        admin_telegram_id=111, admin_username=None, requested_gb=0,
        toman_amount=invoice.amount, receipt_path="", kind="invoice", invoice_id=invoice.id,
    )
    outcome = asyncio.run(approvals.approve_request(bot, request_id, 999))

    assert outcome.ok
    with ledger._connect() as conn:
        [admin_row] = conn.execute(
            "SELECT traffic, initial_traffic FROM admins WHERE username = 'hosein'"
        ).fetchall()
    assert tuple(admin_row) == (0, 0)
    [sale] = [row for row in ledger.list_sales_since("") if row.method == "invoice"]
    assert (sale.username, sale.gb, sale.amount, sale.revenue_class) == (
        "hosein", 2000.0, 4_000_000, "traffic",
    )
    [original_grant] = [
        row for row in ledger.list_sales_since("")
        if row.source_type == "manual_grant" and row.source_id == "hosein-delivered-2000"
    ]
    assert original_grant.method == "grant" and original_grant.gb == 2000
    [reversal] = [row for row in ledger.list_sales_since("") if row.method == "grant_reversal"]
    assert (reversal.gb, reversal.parent_sale_id) == (-2000.0, original_grant.id)
    assert sale.parent_sale_id in (None, original_grant.id)
    monkeypatch.setattr(profit.settings_store, "get_settings", lambda: {
        "cost_per_gb": 1000,
        "traffic_multiplier": 1,
        "fixed_monthly_cost": 0,
        "monthly_revenue_target": 0,
    })
    [report] = profit.monthly_report(1)["months"]
    assert (report["gb_sold"], report["gb_free_granted"],
            report["gb_free_reclassified"], report["gb_free"], report["cost"]) == (
        2000, 2000, 2000, 0, 2_000_000,
    )


def test_weekly_debt_invoice_choice_only_guides_to_existing_settlement(ledger, monkeypatch):
    monkeypatch.setattr(
        admin_settings, "settings", SimpleNamespace(superadmin_id_list=[999])
    )
    state = State({"invoice_target": 111})
    call = Call("invoice_kind:weekly_debt")

    asyncio.run(admin_settings.invoice_kind(call, state))

    assert state.data == {}
    assert "فاکتور تازه نسازید" in call.message.answers[0]
    assert ledger.list_pending_invoices(111) == []


def test_manual_traffic_invoice_can_precede_delivery(ledger, monkeypatch, db_session):
    monkeypatch.setattr(
        admin_settings, "sessionLocal",
        sessionmaker(bind=db_session.get_bind(), autoflush=False),
    )
    _seed_ledger_admin(ledger, "hosein", 111)
    db_session.add(Admins(
        username="hosein", hashed_password="x", telegram_id=111,
        panel="touch", is_active=True, traffic=0, initial_traffic=0,
    ))
    db_session.commit()
    state = State({
        "invoice_target": 111,
        "invoice_billing_kind": "manual_traffic",
        "invoice_amount": 4_000_000,
        "invoice_sold_gb": 2000,
        "invoice_description": "manual review required",
    })
    asyncio.run(admin_settings.invoice_due(Call("invoice_due:none"), state, Bot()))
    [invoice] = ledger.list_pending_invoices(111)
    assert (invoice.billing_kind, invoice.sold_gb, invoice.admin_username) == (
        "manual_traffic", 2000, "hosein",
    )


def test_nontraffic_invoice_is_created_with_zero_volume_and_explicit_kind(
    ledger, monkeypatch, db_session
):
    monkeypatch.setattr(
        admin_settings, "settings", SimpleNamespace(superadmin_id_list=[999])
    )
    monkeypatch.setattr(
        admin_settings, "sessionLocal",
        sessionmaker(bind=db_session.get_bind(), autoflush=False),
    )
    state = State({"invoice_target": 111})
    asyncio.run(admin_settings.invoice_kind(Call("invoice_kind:nontraffic_service"), state))
    asyncio.run(admin_settings.invoice_amount(Message("329000"), state))
    asyncio.run(admin_settings.invoice_description(Message("سرویس پشتیبانی"), state))
    asyncio.run(admin_settings.invoice_due(Call("invoice_due:none"), state, Bot()))

    [invoice] = ledger.list_pending_invoices(111)
    assert (invoice.billing_kind, invoice.sold_gb, invoice.traffic_gb) == (
        "nontraffic_service", 0.0, 0.0,
    )


def test_wizard_refuses_an_unknown_invoice_kind_and_creates_nothing(ledger, monkeypatch):
    monkeypatch.setattr(
        admin_settings, "settings", SimpleNamespace(superadmin_id_list=[999])
    )
    for bad in ("legacy_unknown", "usage_traffic", "grant_traffic", ""):
        state = State({"invoice_target": 111})
        call = Call(f"invoice_kind:{bad}")

        asyncio.run(admin_settings.invoice_kind(call, state))

        # No kind is stored and the wizard does not move on to the amount step,
        # so no hand-written invoice can end up as untyped ("unknown GB") money.
        assert "invoice_billing_kind" not in state.data
        assert state.current is None
        assert call.message.answers == []
        assert call.answers == ["نوع فاکتور نامعتبر است."]
    assert ledger.list_pending_invoices(111) == []


def test_traffic_invoice_cannot_skip_or_zero_its_gb(ledger, monkeypatch):
    monkeypatch.setattr(
        admin_settings, "settings", SimpleNamespace(superadmin_id_list=[999])
    )
    state = State({"invoice_target": 111})
    asyncio.run(admin_settings.invoice_kind(Call("invoice_kind:delivered_traffic"), state))
    assert state.data["invoice_billing_kind"] == "manual_traffic"
    assert state.data["invoice_sold_gb"] is None
    asyncio.run(admin_settings.invoice_amount(Message("4000000"), state))
    assert state.current == admin_settings.NewInvoice.sold_gb

    for bad in ("0", "-5", "abc", "", "nan", "inf"):
        message = Message(bad)
        asyncio.run(admin_settings.invoice_sold_gb(message, state))
        assert state.current == admin_settings.NewInvoice.sold_gb
        assert state.data["invoice_sold_gb"] is None
        assert message.answers == [texts.ASK_INVOICE_SOLD_GB]

    asyncio.run(admin_settings.invoice_sold_gb(Message("۱٬۵۰۰"), state))
    assert state.data["invoice_sold_gb"] == 1500.0
    assert state.current == admin_settings.NewInvoice.description
    assert ledger.list_pending_invoices(111) == []


def test_paid_nontraffic_wizard_invoice_is_booked_as_service_revenue(
    ledger, monkeypatch, db_session
):
    monkeypatch.setattr(
        admin_settings, "settings", SimpleNamespace(superadmin_id_list=[999])
    )
    monkeypatch.setattr(
        admin_settings, "sessionLocal",
        sessionmaker(bind=db_session.get_bind(), autoflush=False),
    )
    _seed_ledger_admin(ledger, "hosein", 111)
    db_session.add(Admins(
        username="hosein", hashed_password="x", telegram_id=111,
        panel="touch", is_active=True, traffic=0, initial_traffic=0,
    ))
    db_session.commit()
    state = State({"invoice_target": 111})
    asyncio.run(admin_settings.invoice_kind(Call("invoice_kind:nontraffic_service"), state))
    asyncio.run(admin_settings.invoice_amount(Message("329000"), state))
    asyncio.run(admin_settings.invoice_description(Message("سرویس پشتیبانی"), state))
    asyncio.run(admin_settings.invoice_due(Call("invoice_due:none"), state, Bot()))
    [invoice] = ledger.list_pending_invoices(111)
    assert (invoice.billing_kind, invoice.admin_username) == ("nontraffic_service", "hosein")

    request_id = ledger.create_request(
        admin_telegram_id=111, admin_username=None, requested_gb=0,
        toman_amount=invoice.amount, receipt_path="", kind="invoice", invoice_id=invoice.id,
    )
    assert asyncio.run(approvals.approve_request(Bot(), request_id, 999)).ok

    [sale] = [row for row in ledger.list_sales_since("") if row.method == "invoice"]
    assert (sale.username, sale.gb, sale.amount, sale.revenue_class) == (
        "hosein", 0.0, 329_000, "service",
    )
    monkeypatch.setattr(profit.settings_store, "get_settings", lambda: {
        "cost_per_gb": 1000, "traffic_multiplier": 1,
        "fixed_monthly_cost": 0, "monthly_revenue_target": 0,
    })
    [report] = profit.monthly_report(1)["months"]
    assert (report["service_revenue"], report["unknown_gb_revenue"]) == (329_000, 0)


def test_invoice_kind_picker_is_inline_and_distinguishes_the_existing_debt_path():
    callbacks = [
        button.callback_data
        for row in keyboards.invoice_kind_kb().inline_keyboard
        for button in row
    ]
    assert callbacks == [
        "invoice_kind:delivered_traffic",
        "invoice_kind:nontraffic_service",
        "invoice_kind:weekly_debt",
    ]
    assert not {
        texts.BTN_INVOICE_DELIVERED_TRAFFIC,
        texts.BTN_INVOICE_NONTRAFFIC,
        texts.BTN_INVOICE_EXISTING_DEBT,
    } & ALL_MENU_TEXTS


def test_manual_admin_grant_records_quota_and_free_ledger_once_for_message_source(
    ledger, monkeypatch
):
    _seed_ledger_admin(ledger, "hosein", 111)
    grant = AsyncMock()
    monkeypatch.setattr(admin_settings.panel_client, "grant", grant)
    first_state = State({"grant_username": "hosein"})
    message = Message("10")

    asyncio.run(admin_settings.finish_grant(message, first_state, Bot()))
    asyncio.run(admin_settings.finish_grant(message, State({"grant_username": "hosein"}), Bot()))

    with ledger._connect() as conn:
        [admin_row] = conn.execute(
            "SELECT traffic, initial_traffic FROM admins WHERE username = 'hosein'"
        ).fetchall()
    assert tuple(admin_row) == (10 * 1024**3, 10 * 1024**3)
    [sale] = [row for row in ledger.list_sales_since("") if row.method == "grant"]
    assert (
        sale.username, sale.telegram_id, sale.gb, sale.amount, sale.source_type, sale.source_id
    ) == (
        "hosein", 111, 10.0, 0, "manual_grant", "999:55",
    )
    assert grant.await_count == 0


def test_manual_admin_grant_ledger_failure_rolls_back_quota(ledger, monkeypatch):
    _seed_ledger_admin(ledger, "hosein", 111)
    with ledger._connect() as conn:
        conn.execute(
            "CREATE TRIGGER reject_manual_grant BEFORE INSERT ON sales "
            "WHEN NEW.method = 'grant' BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
    state = State({"grant_username": "hosein"})

    asyncio.run(admin_settings.finish_grant(Message("10"), state, Bot()))

    with ledger._connect() as conn:
        [admin_row] = conn.execute(
            "SELECT traffic, initial_traffic FROM admins WHERE username = 'hosein'"
        ).fetchall()
    assert tuple(admin_row) == (0, 0)
    assert ledger.list_sales_since("") == []
    assert ledger.list_pending_financial_operations() == []
    assert state.data == {"grant_username": "hosein"}


def test_admin_wallet_adjustment_is_idempotent_and_not_counted_as_cash(ledger):
    first = ledger.grant_wallet_balance(
        111, 250_000, source_type="manual_wallet_adjustment",
        source_id="999:77", actor_telegram_id=999,
    )
    replay = ledger.grant_wallet_balance(
        111, 250_000, source_type="manual_wallet_adjustment",
        source_id="999:77", actor_telegram_id=999,
    )

    assert first["wallet_balance"] == 250_000
    assert first["replayed"] is False
    assert replay["wallet_balance"] == 250_000
    assert replay["replayed"] is True
    assert len([row for row in ledger.list_sales_since("") if row.method == "wallet_charge"]) == 1
    figures = profit.overview(1, now=profit.datetime.now(profit.TEHRAN))["selected"]
    assert figures["wallet_adjustments"] == 250_000
    assert figures["wallet_deposits"] == 0
    assert figures["cash_received_recorded"] == 0
    assert figures["cash_receipts_complete"] is False


def test_admin_wallet_adjustment_rolls_back_if_ledger_write_fails(ledger):
    with ledger._connect() as conn:
        conn.execute(
            "CREATE TRIGGER reject_wallet_adjustment BEFORE INSERT ON sales "
            "WHEN NEW.method = 'wallet_charge' BEGIN SELECT RAISE(ABORT, 'ledger unavailable'); END"
        )

    try:
        ledger.grant_wallet_balance(
            111, 250_000, source_type="manual_wallet_adjustment",
            source_id="999:78", actor_telegram_id=999,
        )
    except Exception as exc:
        assert "ledger unavailable" in str(exc)
    else:
        raise AssertionError("expected atomic wallet adjustment to fail")

    assert ledger.get_wallet_balance(111) == 0
    assert ledger.list_sales_since("") == []


def test_manual_wallet_credit_handler_uses_incoming_message_as_idempotency_key(
    ledger, monkeypatch
):
    monkeypatch.setattr(admin_settings, "apply_wallet_to_debts", lambda _user_id: None)
    state_data = {"target_telegram_id": 111}
    message = Message("250000")

    asyncio.run(admin_settings.finish_grant_wallet(message, State(state_data), Bot()))
    asyncio.run(admin_settings.finish_grant_wallet(message, State(state_data), Bot()))

    assert ledger.get_wallet_balance(111) == 250_000
    [row] = [sale for sale in ledger.list_sales_since("") if sale.method == "wallet_charge"]
    assert (row.amount, row.source_type, row.source_id, row.revenue_class) == (
        250_000, "manual_wallet_adjustment", "999:55", "adjustment",
    )
    assert "واریز نقدی محسوب نمی‌شود" in message.answers[0]
    assert "واریز نقدی محسوب نمی‌شود" in message.answers[1]


def test_shop_approval_cash_source_only_counts_confirmed_card_payment(monkeypatch):
    base = {
        "id": 12, "telegram_id": 111, "panel_name": "touch", "traffic_gb": 5,
        "desired_username": "hosein", "bf_total": 10_000,
        "bf_paid_gb": 4, "bf_gift_gb": 1, "bf_list_amount": 12_000,
    }
    wallet = {**base, "paid_method": "wallet"}
    card = {**base, "paid_method": "card"}

    wallet_payload, _, _ = shop_router._panel_sale_payload(wallet, "hosein")
    card_payload, _, _ = shop_router._panel_sale_payload(card, "hosein")
    assert wallet_payload["cash_received_amount"] == 0
    assert card_payload["cash_received_amount"] == 10_000

    monkeypatch.setattr(shop_router, "_resolve_price", lambda *_args: 2000)
    ordinary = {
        "id": 13, "telegram_id": 111, "panel_name": "touch", "traffic_gb": 5,
        "desired_username": "hosein",
    }
    ordinary_payload, _, _ = shop_router._panel_sale_payload(ordinary, "hosein")
    assert ordinary_payload["cash_received_amount"] == 10_000


def test_new_panel_initial_volume_is_an_invoiceable_grant(ledger, monkeypatch, db_session):
    monkeypatch.setattr(
        admin_settings, "sessionLocal",
        sessionmaker(bind=db_session.get_bind(), autoflush=False),
    )
    _seed_ledger_admin(ledger, "mosi", 222)
    db_session.add(Admins(
        username="mosi", hashed_password="x", telegram_id=222,
        panel="touch", is_active=True, traffic=200 * 1024**3,
        initial_traffic=200 * 1024**3,
    ))
    db_session.commit()

    admin_settings._record_initial_grant("mosi", 200)
    admin_settings._record_initial_grant("mosi", 200)  # replay writes nothing
    admin_settings._record_initial_grant("mosi", 0)

    [grant] = ledger.list_unreclassified_grants("mosi", sold_gb=200)
    assert grant["source_type"] == "admin_create"


def _setup_panels(ledger, monkeypatch, db_session, names):
    monkeypatch.setattr(
        admin_settings, "sessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False),
    )
    for name in names:
        _seed_ledger_admin(ledger, name, 111)
        db_session.add(Admins(
            username=name, hashed_password="x", telegram_id=111,
            panel="touch", is_active=True, traffic=0, initial_traffic=0,
        ))
    db_session.commit()


def _traffic_state():
    return State({
        "invoice_target": 111, "invoice_billing_kind": "manual_traffic",
        "invoice_amount": 4_000_000, "invoice_sold_gb": 2000,
        "invoice_description": "<support & traffic>",
    })


def test_multi_panel_selects_specific_grant_and_splits_remaining(ledger, monkeypatch, db_session):
    _setup_panels(ledger, monkeypatch, db_session, ["one", "two"])
    for source_id, gb, source_type in [
        ("promo:gift", 900, "panel_request"), ("manual1", 5100, "manual_grant"),
        ("manual2", 100, "manual_grant"),
    ]:
        ledger.record_sale(telegram_id=111, username="two", gb=gb, amount=0,
                           method="grant", source_type=source_type, source_id=source_id)
    grants = {r["source_id"]: r for r in ledger.list_unreclassified_grants("two")}
    state = _traffic_state()
    due = Call("invoice_due:none")
    asyncio.run(admin_settings.invoice_due(due, state, Bot()))
    assert state.current == admin_settings.NewInvoice.panel
    panel = Call("invoice_panel:two")
    asyncio.run(admin_settings.invoice_panel(panel, state, Bot()))
    assert state.current == admin_settings.NewInvoice.source_grant
    callbacks = [
        b.callback_data for row in panel.message.markups[-1].inline_keyboard for b in row
    ]
    assert f"invoice_grant:{grants['promo:gift']['id']}" not in callbacks
    pick = Call(f"invoice_grant:{grants['manual1']['id']}")
    asyncio.run(admin_settings.invoice_grant_source(pick, state, Bot()))
    confirm = Call("invoice_grant:link")
    asyncio.run(admin_settings.invoice_grant_source(confirm, state, Bot()))
    [invoice] = ledger.list_pending_invoices(111)
    assert (invoice.admin_username, invoice.sold_gb) == ("two", 2000)
    remaining = {r["source_id"]: r["available_gb"] for r in ledger.list_unreclassified_grants("two")}
    assert remaining == {"promo:gift": 900, "manual1": 3100, "manual2": 100}

    state = _traffic_state()
    state.data["invoice_sold_gb"] = 3100
    asyncio.run(admin_settings.invoice_due(Call("invoice_due:none"), state, Bot()))
    asyncio.run(admin_settings.invoice_panel(Call("invoice_panel:two"), state, Bot()))
    asyncio.run(admin_settings.invoice_grant_source(
        Call(f"invoice_grant:{grants['manual1']['id']}"), state, Bot()
    ))
    asyncio.run(admin_settings.invoice_grant_source(Call("invoice_grant:link"), state, Bot()))
    assert len(ledger.list_pending_invoices(111)) == 2
    assert {r["source_id"] for r in ledger.list_unreclassified_grants("two")} == {
        "promo:gift", "manual2",
    }


def test_grant_after_invoice_can_allocate_fifo_or_be_gift(ledger, monkeypatch):
    _seed_ledger_admin(ledger, "hosein", 111)
    first = ledger.create_invoice(telegram_id=111, admin_username="hosein", amount=10,
                                  description="a", due_at=None, sold_gb=2000,
                                  billing_kind="manual_traffic")
    second = ledger.create_invoice(telegram_id=111, admin_username="hosein", amount=20,
                                   description="b", due_at=None, sold_gb=3100,
                                   billing_kind="manual_traffic")
    state = State({"grant_username": "hosein"})
    msg = Message("5200")
    asyncio.run(admin_settings.finish_grant(msg, state, Bot()))
    assert state.current == admin_settings.GrantTraffic.allocation
    asyncio.run(admin_settings.grant_allocation(Call("grant_allocation:link"), state, Bot()))
    assert ledger.list_outstanding_manual_traffic("hosein") == []
    with ledger._connect() as conn:
        rows = conn.execute(
            "SELECT invoice_id, gb FROM manual_invoice_allocations ORDER BY invoice_id"
        ).fetchall()
    assert [tuple(r) for r in rows] == [(first, 2000), (second, 3100)]
    [grant] = ledger.list_unreclassified_grants("hosein")
    assert grant["available_gb"] == 100

    third = ledger.create_invoice(telegram_id=111, admin_username="hosein", amount=30,
                                   description="c", due_at=None, sold_gb=50,
                                   billing_kind="manual_traffic")
    state = State({"grant_username": "hosein"})
    msg = Message("75")
    msg.message_id = 56
    asyncio.run(admin_settings.finish_grant(msg, state, Bot()))
    asyncio.run(admin_settings.grant_allocation(Call("grant_allocation:gift"), state, Bot()))
    [outstanding] = ledger.list_outstanding_manual_traffic("hosein")
    assert (outstanding["id"], outstanding["outstanding_gb"]) == (third, 50)


def test_stale_prompt_cannot_select_or_create_invoice(ledger, monkeypatch, db_session):
    _setup_panels(ledger, monkeypatch, db_session, ["one", "two"])
    state = _traffic_state()
    state.data["prompt_message_id"] = 123
    call = Call("invoice_due:none")
    asyncio.run(admin_settings.invoice_due(call, state, Bot()))
    assert call.answers == [texts.STALE_ACTION]
    assert ledger.list_pending_invoices(111) == []
