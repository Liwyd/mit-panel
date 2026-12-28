"""Main and reseller bot gates for nested reseller trees."""

import asyncio
from types import SimpleNamespace

import pytest

from backend.bot import bot_requests, db, reseller, reseller_runtime, texts
from backend.bot.routers import black_friday, bot_provision, reseller_admin, topup


TOKEN = "123456789:ABCdefGHIjklMNOPQRSTuvwxYZ_1234567890"


def run(coro):
    return asyncio.run(coro)


class State:
    def __init__(self, data=None):
        self.data = data or {}
        self.cleared = False

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **data):
        self.data.update(data)

    async def set_state(self, value):
        self.value = value

    async def clear(self):
        self.cleared = True
        self.data.clear()


class Message:
    def __init__(self, user_id=31, *, photo=None):
        self.chat = SimpleNamespace(id=user_id)
        self.from_user = SimpleNamespace(id=user_id, username="nested_member", full_name="Nested Member")
        self.bot = object()
        self.photo = photo or []
        self.message_id = 7
        self.answers = []

    async def answer(self, text, **kwargs):
        self.answers.append((text, kwargs))
        return SimpleNamespace(message_id=8)


class Call:
    def __init__(self, user_id, message):
        self.from_user = SimpleNamespace(id=user_id)
        self.message = message
        self.answered = []

    async def answer(self, text=None, show_alert=False):
        self.answered.append((text, show_alert))


@pytest.fixture

def nested_tree(rs):
    root = rs.make_reseller(
        "top", telegram_id=900, bot_token=TOKEN, bot_username="topbot"
    )
    nested = rs.make_member(root, "middle", telegram_id=901)
    reseller.grant_reseller(nested, panels=["p1"], parent_id=root)
    member = rs.make_member(nested, "leaf", telegram_id=31)
    return SimpleNamespace(root=root, nested=nested, member=member)


async def no_menu(_user_id):
    return None


def test_main_topup_refuses_nested_before_trying_a_reseller_bot(monkeypatch):
    state = State({"stale": True})
    message = Message()
    monkeypatch.setattr(topup.reseller, "reseller_of_admin", lambda _username: {"admin_id": 12})
    monkeypatch.setattr(
        topup.reseller, "topup_redirect_bot",
        lambda _username: None,
    )
    monkeypatch.setattr(topup, "menu_kb_for", no_menu)

    run(topup._ask_amount(message, state, "leaf"))

    assert state.cleared
    assert message.answers[0][0] == texts.RS_ASK_OWN_RESELLER


def test_main_wallet_topup_rechecks_nested_membership_before_debit(monkeypatch):
    state = State({
        "panel_username": "leaf", "amount_gb": 3, "total_price": 300,
        "payment_attempt_id": "attempt", "payment_methods_message_id": 7,
    })
    message = Message()
    call = Call(31, message)
    monkeypatch.setattr(topup.reseller, "reseller_of_admin", lambda _username: {"admin_id": 12})
    monkeypatch.setattr(topup, "menu_kb_for", no_menu)
    monkeypatch.setattr(
        topup.db, "complete_topup_purchase",
        lambda **_kwargs: pytest.fail("nested top-up must not debit the wallet"),
    )

    run(topup.pay_from_wallet(call, state, bot=object()))

    assert state.cleared
    assert message.answers[0][0] == texts.RS_ASK_OWN_RESELLER


def test_main_quote_rechecks_nested_membership_before_showing_an_invoice(monkeypatch):
    state = State({"panel_username": "leaf"})
    message = Message()
    monkeypatch.setattr(topup.reseller, "reseller_of_admin", lambda _username: {"admin_id": 12})
    monkeypatch.setattr(topup, "menu_kb_for", no_menu)
    monkeypatch.setattr(
        topup.db, "get_effective_price",
        lambda _username: pytest.fail("no quote should be created for a nested member"),
    )

    run(topup._price_and_invoice(message, state, 5))

    assert state.cleared and message.answers[0][0] == texts.RS_ASK_OWN_RESELLER


def test_main_card_receipt_rechecks_nested_membership_before_request_creation(monkeypatch):
    state = State({"panel_username": "leaf", "amount_gb": 3, "total_price": 300})
    message = Message(photo=[object()])
    monkeypatch.setattr(topup.reseller, "reseller_of_admin", lambda _username: {"admin_id": 12})
    monkeypatch.setattr(topup, "menu_kb_for", no_menu)

    class NoDownload:
        async def download(self, *_args, **_kwargs):
            pytest.fail("receipt must stop before downloading or submitting")

    run(topup.get_receipt(message, state, NoDownload()))

    assert state.cleared and message.answers[0][0] == texts.RS_ASK_OWN_RESELLER


def test_black_friday_card_receipt_rechecks_before_submitting_existing_panel_topup(monkeypatch):
    state = State({"bf": {"kind": "topup", "panel_username": "leaf"}})
    message = Message(photo=[object()])
    monkeypatch.setattr(black_friday.black_friday, "has_open_bills", lambda _user: False)
    monkeypatch.setattr(black_friday.reseller, "reseller_of_admin", lambda _username: {"admin_id": 12})
    monkeypatch.setattr(black_friday, "menu_kb_for", no_menu)

    class NoDownload:
        async def download(self, *_args, **_kwargs):
            pytest.fail("receipt must be stopped before upload or request creation")

    run(black_friday.get_receipt(message, state, NoDownload()))

    assert state.cleared
    assert message.answers[0][0] == texts.RS_ASK_OWN_RESELLER


def test_nested_reseller_runtime_is_never_started_from_a_legacy_enabled_row(rs, nested_tree):
    rs.execute(
        "UPDATE resellers SET bot_enabled = 1, bot_token = ?, bot_username = ? WHERE admin_id = ?",
        ("987654321:legacy-token", "legacybot", nested_tree.nested),
    )

    run(reseller_runtime.apply(nested_tree.nested))

    assert nested_tree.nested not in reseller_runtime.running_ids()


def test_financially_locked_reseller_bot_stops_receipts_and_owner_actions(monkeypatch):
    from backend.bot.reseller_bots.middleware import ResellerContext

    row = {"admin_id": 42, "username": "boss", "telegram_id": 900, "bot_enabled": True}
    monkeypatch.setattr(reseller, "get_active", lambda _id: row)
    monkeypatch.setattr(db, "get_admin_lock", lambda _username: {"reason": "unpaid_debt"})
    event = SimpleNamespace(chat=SimpleNamespace(type="private"), answers=[])

    async def answer(text, **kwargs):
        event.answers.append((text, kwargs))

    event.answer = answer
    invoked = []

    async def handler(_event, _data):
        invoked.append(True)

    result = run(ResellerContext(42)(handler, event, {"event_from_user": SimpleNamespace(id=900)}))
    assert result is None and not invoked
    assert event.answers[0][0] == texts.RB_FINANCIAL_LOCKED

    monkeypatch.setattr(reseller, "members_of_telegram", lambda _rid, uid: [{"telegram_id": uid}])
    member_event = SimpleNamespace(chat=SimpleNamespace(type="private"), answers=[])

    async def member_answer(text, **kwargs):
        member_event.answers.append((text, kwargs))

    member_event.answer = member_answer
    result = run(ResellerContext(42)(handler, member_event, {"event_from_user": SimpleNamespace(id=31)}))
    assert invoked and result is None
    assert not member_event.answers


def test_start_all_only_schedules_level_one_reseller_bots(monkeypatch, nested_tree):
    started = []

    async def capture(reseller_id):
        started.append(reseller_id)

    monkeypatch.setattr(reseller_runtime, "apply", capture)

    run(reseller_runtime.start_all())

    assert started == [nested_tree.root]


def test_nested_bot_request_approval_moves_to_parent_then_superadmin(nested_tree, monkeypatch):
    request_id = db.create_bot_request(
        telegram_id=31, username="leaf", stage="reseller", reseller_id=nested_tree.nested
    )
    reseller_notices = []
    requester_notices = []
    superadmin_notices = []

    async def tell_reseller(row, request_id, telegram_id, name, **_kwargs):
        reseller_notices.append((row["admin_id"], request_id, telegram_id, name))

    async def tell_requester(reseller_id, telegram_id, text, **_kwargs):
        requester_notices.append((reseller_id, telegram_id, text))

    async def tell_superadmin(telegram_id, name, **_kwargs):
        superadmin_notices.append((telegram_id, name))
        return 1

    monkeypatch.setattr(bot_requests, "notify_reseller_of_request", tell_reseller)
    monkeypatch.setattr(bot_requests, "_tell_requester", tell_requester)
    monkeypatch.setattr(bot_requests, "notify_superadmins", tell_superadmin)

    assert run(bot_requests.approve(nested_tree.nested, request_id))
    row = db.get_bot_request(request_id)
    assert (row["stage"], row["reseller_id"]) == ("reseller", nested_tree.root)
    assert reseller_notices[0][0] == nested_tree.root
    assert requester_notices[-1] == (nested_tree.nested, 31, texts.RB_BOTREQ_ESCALATED)
    assert superadmin_notices == []

    assert run(bot_requests.approve(nested_tree.root, request_id))
    assert db.get_bot_request(request_id)["stage"] == "superadmin"
    assert superadmin_notices == [(31, "leaf")]
    assert run(bot_requests.approve(nested_tree.root, request_id)) is False
    assert len(superadmin_notices) == 1


def test_main_bot_keeps_saved_reseller_request_when_its_notice_fails(nested_tree, monkeypatch):
    message = Message()
    monkeypatch.setattr(bot_provision, "_is_superadmin", lambda _user: False)

    async def failed_notice(*_args, **_kwargs):
        raise RuntimeError("synthetic Telegram failure")

    monkeypatch.setattr(bot_requests, "notify_reseller_of_request", failed_notice)

    run(bot_provision.request_bot(message))

    pending = db.get_pending_bot_request(message.from_user.id)
    assert pending["stage"] == "reseller" and pending["reseller_id"] == nested_tree.nested
    assert len(db.list_pending_bot_requests("reseller", nested_tree.nested)) == 1
    assert "درخواست شما" in message.answers[0][0]


def test_superadmin_bot_reseller_list_names_nested_parent_and_subtree_totals(nested_tree):
    items = dict(reseller_admin._reseller_items())

    assert items[nested_tree.root] == "top (2 ادمین · 0.00 GB مستقیم)"
    assert "middle" in items[nested_tree.nested]
    assert "top" in items[nested_tree.nested]
    assert "سطح 2" in items[nested_tree.nested]
    assert "1 ادمین" in items[nested_tree.nested]
    assert "مستقیم" in items[nested_tree.nested]
