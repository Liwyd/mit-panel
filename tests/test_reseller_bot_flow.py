"""The superadmin's buttons: «🤝 دادن نمایندگی» and «👥 نماینده‌ها»."""

import asyncio
from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from backend.bot import db, reseller, reseller_runtime, texts
from backend.bot.filters import SuperadminFilter
from backend.bot.reseller import ResellerError
from backend.bot.routers import reseller_admin as flow
from backend.bot.states import GrantReseller, ResellerManage

OWNER = 1451599691
TOKEN = "123456789:ABCdefGHIjklMNOpqrSTUvwxYZ_0123456789"


def run(coro):
    return asyncio.run(coro)


class FakeMessage:
    def __init__(self, text=None, user=OWNER):
        self.text = text
        self.from_user = SimpleNamespace(id=user)
        self.chat = SimpleNamespace(id=user)
        self.message_id = 77
        self.answers: list[tuple[str, object]] = []
        self.edits: list[tuple[str, object]] = []
        self.deleted = False

    async def answer(self, text, reply_markup=None, **kw):
        self.answers.append((text, reply_markup))
        return SimpleNamespace(message_id=99)

    async def edit_text(self, text, reply_markup=None, **kw):
        self.edits.append((text, reply_markup))

    async def edit_reply_markup(self, reply_markup=None, **kw):
        self.edits.append((None, reply_markup))

    async def delete(self):
        self.deleted = True


class FakeCall:
    def __init__(self, data, user=OWNER):
        self.data = data
        self.from_user = SimpleNamespace(id=user)
        self.message = FakeMessage(user=user)
        self.alerts: list[str] = []

    async def answer(self, text=None, show_alert=False, **kw):
        if text:
            self.alerts.append(text)

    @property
    def shown(self):
        return [t for t, _ in self.message.edits + self.message.answers if t]


def _state():
    return FSMContext(storage=MemoryStorage(), key=StorageKey(chat_id=1, user_id=1, bot_id=1))


@pytest.fixture()
def applied(monkeypatch):
    calls = []

    async def spy(reseller_id):
        calls.append(reseller_id)

    monkeypatch.setattr(reseller_runtime, "apply", spy)
    return calls


def _buttons(markup):
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


def _pick(call_markup_owner, text_part):
    for label, data in _buttons(call_markup_owner):
        if text_part in label:
            return data
    raise AssertionError(f"no button with {text_part!r}")


# ------------------------------------------------------------------ wiring


def test_the_router_is_registered_and_superadmin_only():
    from backend.bot.routers import all_routers

    assert flow.router in all_routers
    for observer in (flow.router.message, flow.router.callback_query):
        assert any(isinstance(f.callback, SuperadminFilter) for f in observer._handler.filters)


def test_a_stranger_does_not_pass_the_filter(monkeypatch):
    from backend.bot.config import bot_config

    monkeypatch.setattr(type(bot_config), "superadmin_id_list", property(lambda self: [OWNER]))
    assert run(SuperadminFilter()(SimpleNamespace(from_user=SimpleNamespace(id=OWNER)))) is True
    assert run(SuperadminFilter()(SimpleNamespace(from_user=SimpleNamespace(id=42)))) is False


# ------------------------------------------------------------------ granting


@pytest.fixture()
def world(rs, applied, monkeypatch):
    from backend.bot.config import bot_config

    monkeypatch.setattr(type(bot_config), "superadmin_id_list", property(lambda self: [OWNER]))
    rs.panel("p2")
    rs.panel("tx", panel_type="3x-ui")
    rs.admin("alice", panel="p1", telegram_id=11)
    rs.admin("bob", panel="p2", telegram_id=12)
    rs.admin("carl", panel="tx")  # not on a Marzban panel: never offered
    rs.admin("dormant", panel="p1", active=False)
    boss = rs.make_reseller("taken-boss")
    rs.make_member(boss, "taken-member")
    return rs


def test_the_candidate_list_offers_only_free_active_marzban_admins(world):
    message, state = FakeMessage(), _state()
    run(flow.start_grant(message, state))
    text, markup = message.answers[-1]
    assert text == texts.RS_PICK_ADMIN
    offered = [label for label, _ in _buttons(markup)]
    assert offered == ["alice", "bob"]


def test_the_picker_pages_when_there_are_many_candidates(world):
    for n in range(20):
        world.admin(f"user{n:02d}", panel="p1")
    message, state = FakeMessage(), _state()
    run(flow.start_grant(message, state))
    markup = message.answers[-1][1]
    pick = [d for _, d in _buttons(markup) if d.startswith("rsg_pick:")]
    nav = [(l, d) for l, d in _buttons(markup) if d.startswith("rsg_pg:")]
    assert len(pick) == 8 and nav == [(texts.BTN_RS_NEXT, "rsg_pg:1")]
    call = FakeCall("rsg_pg:1")
    run(flow.grant_page(call))
    labels = [d for _, d in _buttons(call.message.edits[-1][1])]
    assert "rsg_pg:0" in labels and "rsg_pg:2" in labels


def test_granting_without_a_bot_walks_through_and_confirms_with_the_login_link(world, applied):
    message, state = FakeMessage(), _state()
    run(flow.start_grant(message, state))
    alice = _pick(message.answers[-1][1], "alice")
    call = FakeCall(alice)
    run(flow.grant_pick_admin(call, state))
    assert run(state.get_state()) == GrantReseller.pick_panels.state
    markup = call.message.edits[-1][1]
    ticked = [t for t, d in _buttons(markup) if d.startswith("rsg_tog:") and t.startswith("✅")]
    assert ticked == ["✅ p1"]  # her own panel is preselected

    tog = FakeCall(_pick(markup, "p2"))
    run(flow.grant_toggle_panel(tog, state))
    ok = FakeCall("rsg_panels_ok")
    run(flow.grant_panels_done(ok, state))
    assert run(state.get_state()) == GrantReseller.ask_bot.state
    assert {d for _, d in _buttons(ok.message.edits[-1][1])} == {"rsg_bot:1", "rsg_bot:0"}

    done = FakeCall("rsg_bot:0")
    run(flow.grant_bot_choice(done, state))
    confirmation = done.message.answers[-1][0]
    row = reseller.get_by_slug("alice")
    assert row["bot_enabled"] == 0 and row["bot_token"] is None
    assert reseller.allowed_panels(row["admin_id"]) == ["p1", "p2"]
    assert "/r/alice/login" in confirmation
    assert applied == [row["admin_id"]]
    assert run(state.get_state()) is None


def test_a_reseller_needs_at_least_one_panel(world):
    message, state = FakeMessage(), _state()
    run(flow.start_grant(message, state))
    call = FakeCall(_pick(message.answers[-1][1], "alice"))
    run(flow.grant_pick_admin(call, state))
    run(flow.grant_toggle_panel(FakeCall(_pick(call.message.edits[-1][1], "p1")), state))  # untick her own
    nothing = FakeCall("rsg_panels_ok")
    run(flow.grant_panels_done(nothing, state))
    assert nothing.alerts == [texts.RS_PANELS_NONE]
    assert run(state.get_state()) == GrantReseller.pick_panels.state


def test_granting_with_a_bot_validates_the_token_and_enables_the_bot(world, applied, monkeypatch):
    async def fake_verify(token):
        assert token == TOKEN
        return "alice_shop_bot"

    monkeypatch.setattr(reseller, "verify_bot_token", fake_verify)
    message, state = FakeMessage(), _state()
    run(flow.start_grant(message, state))
    call = FakeCall(_pick(message.answers[-1][1], "alice"))
    run(flow.grant_pick_admin(call, state))
    run(flow.grant_panels_done(FakeCall("rsg_panels_ok"), state))
    chooser = FakeCall("rsg_bot:1")
    run(flow.grant_bot_choice(chooser, state))
    assert run(state.get_state()) == GrantReseller.token.state

    token_message = FakeMessage(TOKEN)
    run(flow.grant_token(token_message, state))
    assert token_message.deleted is True  # the credential does not stay in the chat
    row = reseller.get_by_slug("alice")
    assert (row["bot_enabled"], row["bot_username"], row["bot_token"]) == (1, "alice_shop_bot", TOKEN)
    assert "alice_shop_bot" in token_message.answers[-1][0]
    assert TOKEN not in " ".join(text for text, _ in token_message.answers)
    assert applied == [row["admin_id"]]


def test_a_bad_or_reused_token_keeps_the_flow_waiting(world, monkeypatch):
    async def reject(token):
        raise ResellerError("invalid", "Telegram did not accept that token")

    monkeypatch.setattr(reseller, "verify_bot_token", reject)
    message, state = FakeMessage(), _state()
    run(flow.start_grant(message, state))
    call = FakeCall(_pick(message.answers[-1][1], "alice"))
    run(flow.grant_pick_admin(call, state))
    run(flow.grant_panels_done(FakeCall("rsg_panels_ok"), state))
    run(flow.grant_bot_choice(FakeCall("rsg_bot:1"), state))
    bad = FakeMessage(TOKEN)
    run(flow.grant_token(bad, state))
    assert run(state.get_state()) == GrantReseller.token.state
    assert reseller.get_by_slug("alice") is None
    assert texts.RS_TOKEN_BAD.split("{")[0] in bad.answers[-1][0]

    async def good(token):
        return "someone_bot"

    monkeypatch.setattr(reseller, "verify_bot_token", good)
    other = world.make_reseller("other", bot_token=TOKEN, bot_username="someone_bot")
    reused = FakeMessage(TOKEN)
    run(flow.grant_token(reused, state))
    assert reused.answers[-1][0] == texts.RS_TOKEN_IN_USE
    assert run(state.get_state()) == GrantReseller.token.state
    assert reseller.get_by_slug("alice") is None and other


def test_a_stale_pick_is_refused(world):
    state = _state()
    run(state.set_state(GrantReseller.pick_admin))
    call = FakeCall("rsg_pick:424242")
    run(flow.grant_pick_admin(call, state))
    assert call.alerts == [texts.RS_GONE]


# ------------------------------------------------------------------ the verification itself


class _Session:
    closed = False

    async def close(self):
        _Session.closed = True


def test_verify_bot_token_checks_the_format_before_calling_telegram(rs, monkeypatch):
    import aiogram

    class Boom:
        def __init__(self, *a, **k):
            raise AssertionError("must not reach Telegram for a malformed token")

    monkeypatch.setattr(aiogram, "Bot", Boom)
    for bad in ("", "abc", "123:short", "x" * 80, None, 12345):
        with pytest.raises(ResellerError):
            run(reseller.verify_bot_token(bad))


def test_verify_bot_token_returns_the_username_and_always_closes_the_session(rs, monkeypatch):
    import aiogram

    class FakeBot:
        def __init__(self, token, session=None):
            self.session = _Session()

        async def get_me(self):
            return SimpleNamespace(username="my_bot")

    monkeypatch.setattr(aiogram, "Bot", FakeBot)
    _Session.closed = False
    assert run(reseller.verify_bot_token(TOKEN)) == "my_bot"
    assert _Session.closed is True

    class Rejecting(FakeBot):
        async def get_me(self):
            raise RuntimeError("Unauthorized")

    monkeypatch.setattr(aiogram, "Bot", Rejecting)
    _Session.closed = False
    with pytest.raises(ResellerError) as refused:
        run(reseller.verify_bot_token(TOKEN))
    assert refused.value.code == "invalid" and _Session.closed is True
    assert TOKEN not in refused.value.message


def test_verify_bot_token_refuses_the_main_bots_own_token(rs, monkeypatch):
    from backend.bot.config import bot_config

    monkeypatch.setattr(type(bot_config), "bot_token", property(lambda self: TOKEN))
    with pytest.raises(ResellerError) as refused:
        run(reseller.verify_bot_token(TOKEN))
    assert refused.value.code == "conflict"


# ------------------------------------------------------------------ managing


@pytest.fixture()
def managed(world):
    boss = world.make_reseller("boss", panels=["p1"], telegram_id=900)
    world.make_member(boss, "kid")
    return boss


def test_the_list_and_detail_screens(managed):
    message, state = FakeMessage(), _state()
    run(flow.list_resellers(message, state))
    text, markup = message.answers[-1]
    assert text == texts.RS_LIST_TITLE.format(count=2)
    assert ("boss (1 ادمین · 0.00 GB مستقیم)", f"rsl_open:{managed}") in _buttons(markup)
    call = FakeCall(f"rsl_open:{managed}")
    run(flow.open_reseller(call, state))
    detail, actions = call.message.edits[-1]
    assert "boss" in detail and "/r/boss/login" in detail
    assert {d.split(":")[0] for _, d in _buttons(actions)} >= {"rsl_mem", "rsl_pan", "rsl_tok", "rsl_rev"}


def test_attach_and_detach_from_the_members_screen(managed, world):
    call = FakeCall(f"rsl_attach:{managed}")
    run(flow.attach_screen(call))
    markup = call.message.edits[-1][1]
    offered = [label for label, _ in _buttons(markup)]
    assert "alice" in offered and "kid" not in offered and "taken-member" not in offered
    attach = FakeCall(_pick(markup, "alice"))
    run(flow.attach_member(attach, _state()))
    assert reseller.is_member("alice")
    assert any("alice" in text for text in attach.shown)
    alice_id = world.one("SELECT id FROM admins WHERE username = 'alice'")["id"]
    run(flow.detach_member(FakeCall(f"rsl_det:{managed}:{alice_id}")))
    assert not reseller.is_member("alice") and reseller.is_member("kid")


def test_attaching_refused_by_a_guard_shows_the_reason(managed, world):
    world.execute(
        "INSERT INTO metered_accounts (admin_id, username, panel, enabled) "
        "SELECT id, username, panel, 1 FROM admins WHERE username = 'alice'"
    )
    attach = FakeCall(f"rsl_att:{managed}:{world.one('SELECT id FROM admins WHERE username = ?', ('alice',))['id']}")
    run(flow.attach_member(attach, _state()))
    assert not reseller.is_member("alice")
    assert attach.shown and attach.shown[0].startswith("❌ ")
    assert "مصرف ویژه" in attach.shown[0]


def test_weekly_attach_requires_explicit_confirmation(managed, world):
    db.set_weekly_mode("alice", "delayed")
    admin_id = world.one("SELECT id FROM admins WHERE username = 'alice'")["id"]
    state = _state()
    attach = FakeCall(f"rsl_att:{managed}:{admin_id}")
    run(flow.attach_member(attach, state))
    assert not reseller.is_member("alice")
    prompt, markup = attach.message.answers[-1]
    assert "انتقال" in prompt and "خرید اعتباری" in prompt
    confirm = next(data for label, data in _buttons(markup) if "تأیید" in label)
    confirm_call = FakeCall(confirm)
    confirm_call.message.message_id = 99
    run(flow.attach_member_confirm(confirm_call, state))
    assert reseller.is_member("alice")


def test_editing_the_panels(managed, world):
    state = _state()
    call = FakeCall(f"rsl_pan:{managed}")
    run(flow.panels_screen(call, state))
    assert run(state.get_state()) == ResellerManage.panels.state
    run(flow.panels_toggle(FakeCall(_pick(call.message.edits[-1][1], "p2")), state))
    save = FakeCall("rsm_ok")
    run(flow.panels_save(save, state))
    assert reseller.allowed_panels(managed) == ["p1", "p2"]


def test_setting_replacing_and_removing_the_bot(managed, applied, monkeypatch):
    async def verified(token):
        return "boss_bot"

    monkeypatch.setattr(reseller, "verify_bot_token", verified)
    state = _state()
    run(flow.token_screen(FakeCall(f"rsl_tok:{managed}"), state))
    assert run(state.get_state()) == ResellerManage.token.state
    message = FakeMessage(TOKEN)
    run(flow.token_received(message, state))
    row = reseller.get_active(managed)
    assert (row["bot_enabled"], row["bot_username"]) == (1, "boss_bot") and message.deleted
    assert applied == [managed]

    run(flow.remove_bot(FakeCall(f"rsl_rmbot:{managed}")))
    row = reseller.get_active(managed)
    assert (row["bot_enabled"], row["bot_token"], row["bot_username"]) == (0, None, None)
    assert applied == [managed, managed]


def test_revoking_needs_a_confirmation_and_frees_the_members(managed, applied):
    ask = FakeCall(f"rsl_rev:{managed}")
    run(flow.revoke_ask(ask))
    assert reseller.get_active(managed) is not None  # nothing happened yet
    assert {d.split(":")[0] for _, d in _buttons(ask.message.edits[-1][1])} == {"rsl_revok", "rsl_open"}
    run(flow.revoke_do(FakeCall(f"rsl_revok:{managed}")))
    assert reseller.get_active(managed) is None and not reseller.is_member("kid")
    assert applied == [managed]
    gone = FakeCall(f"rsl_open:{managed}")
    run(flow.open_reseller(gone, _state()))
    assert texts.RS_GONE in gone.shown


def test_every_callback_for_a_missing_reseller_is_handled_quietly(world):
    state = _state()
    for handler, data in (
        (flow.members_screen, "rsl_mem:999"), (flow.revoke_ask, "rsl_rev:999"), (flow.attach_screen, "rsl_attach:999"),
    ):
        run(handler(FakeCall(data)))
    for handler, data in ((flow.panels_screen, "rsl_pan:999"), (flow.token_screen, "rsl_tok:999")):
        call = FakeCall(data)
        run(handler(call, state))
        assert call.alerts == [texts.RS_GONE]


def test_the_empty_member_screen_and_the_nothing_to_attach_notice(world):
    lonely = world.make_reseller("lonely")
    screen = FakeCall(f"rsl_mem:{lonely}")
    run(flow.members_screen(screen))
    assert screen.message.edits[-1][0] == texts.RS_MEMBERS_NONE.format(username="lonely")
    world.execute("DELETE FROM admins WHERE username IN ('alice', 'bob', 'dormant', 'carl')")
    nothing = FakeCall(f"rsl_attach:{lonely}")
    run(flow.attach_screen(nothing))
    assert nothing.message.answers[-1][0] == texts.RS_ATTACH_NONE


def test_every_bot_text_formats_with_the_arguments_the_flow_passes():
    samples = {
        "RS_PICK_PANELS": {"username": "u"}, "RS_GRANTED": {"username": "u", "brand": "b", "panels": "p", "bot_line": "x", "links": "l"},
        "RS_BOT_LINE_ON": {"bot": "b"}, "RS_REVOKED": {"username": "u", "count": 1}, "RS_LIST_TITLE": {"count": 1},
        "RS_DETAIL": {"username": "u", "brand": "b", "theme": "t", "members": 1, "panels": "p", "bot": "b", "pending_gb": 1.0, "links": "l"},
        "RS_BOT_ON": {"bot": "b"}, "RS_MEMBERS_TITLE": {"username": "u", "count": 1}, "RS_MEMBERS_NONE": {"username": "u"},
        "RS_ATTACH_PICK": {"username": "u"}, "RS_ATTACHED": {"member": "m", "username": "u"},
        "RS_DETACHED": {"member": "m", "username": "u"}, "RS_PANELS_SAVED": {"username": "u", "panels": "p"},
        "RS_TOKEN_SAVED": {"username": "u", "bot": "b"}, "RS_BOT_REMOVED": {"username": "u"},
        "RS_REVOKE_CONFIRM": {"username": "u", "count": 1}, "RS_TOKEN_BAD": {"error": "e"}, "RS_FAILED": {"error": "e"},
        "RS_MEMBER_NO_CREDIT": {"username": "u"}, "RS_USE_RESELLER_BOT": {"bot": "b"},
    }
    for name, kwargs in samples.items():
        assert getattr(texts, name).format(**kwargs)
