"""The guarded hooks the reseller tier adds to the rest of the panel.

The first half proves the overriding rule: with no reseller rows, the bot's
menus, broadcast audience, top-up flow and Black Friday behave exactly as
before. The second half proves what changes for a reseller's members."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.bot import black_friday, broadcast, db, keyboards, nav, reseller, reseller_runtime, texts
from backend.bot.routers import topup
from backend.bot.routers import black_friday as bf_router

MEMBER_TG = 5551
OUTSIDER_TG = 7771


def run(coro):
    return asyncio.run(coro)


def labels(markup):
    return [[button.text for button in row] for row in markup.keyboard]


@pytest.fixture()
def event(monkeypatch):
    def _set(active: bool):
        monkeypatch.setattr(black_friday, "is_active", lambda: active)

    _set(True)
    return _set


@pytest.fixture()
def tier(rs):
    boss = rs.make_reseller("boss", telegram_id=900, bot_token="1:T", bot_username="boss_bot")
    rs.make_member(boss, "mine", telegram_id=MEMBER_TG)
    rs.admin("outsider", telegram_id=OUTSIDER_TG)
    return rs


# ------------------------------------------------------------------ nothing changes without resellers


@pytest.mark.parametrize("builder", [keyboards.main_menu_kb, keyboards.unlinked_menu_kb, keyboards.prospect_menu_kb])
@pytest.mark.parametrize("running", [True, False])
def test_every_menu_is_identical_with_or_without_a_user_id_when_there_are_no_resellers(rs, event, builder, running):
    event(running)
    assert labels(builder(MEMBER_TG)) == labels(builder())
    assert builder(MEMBER_TG).model_dump() == builder().model_dump()


def test_the_event_stays_visible_to_everyone_without_resellers(rs, event):
    assert black_friday.is_active_for(MEMBER_TG) is True
    assert black_friday.hidden_for(MEMBER_TG) is False
    assert labels(keyboards.main_menu_kb(MEMBER_TG))[0] == [texts.BTN_BLACK_FRIDAY]


def test_the_broadcast_audience_is_unchanged_without_resellers(rs, monkeypatch):
    monkeypatch.setattr(broadcast.db, "list_known_users", lambda: [1, 2, 3, MEMBER_TG])
    monkeypatch.setattr(broadcast.db, "list_linked_users", lambda: [2, MEMBER_TG])
    monkeypatch.setattr("backend.bot.config.bot_config", SimpleNamespace(superadmin_id_list=[1]), raising=False)
    assert broadcast.audience("all") == [2, 3, MEMBER_TG]
    assert broadcast.audience("linked") == [2, MEMBER_TG]


def test_the_topup_flow_is_untouched_without_resellers(rs):
    message, state = _message(MEMBER_TG), _state()
    run(topup._ask_amount(message, state, "plain-user"))
    assert message.answered[-1][0] == texts.ASK_AMOUNT_GB_CHOICE  # the flow went on to its normal first question


def test_the_new_reply_keyboard_labels_are_menu_texts(rs):
    assert texts.BTN_GRANT_RESELLER in nav.ALL_MENU_TEXTS and texts.BTN_RESELLERS in nav.ALL_MENU_TEXTS
    assert texts.BTN_GRANT_RESELLER in [b for row in labels(keyboards.users_section_kb()) for b in row]
    assert texts.BTN_RESELLERS in [b for row in labels(keyboards.users_section_kb()) for b in row]


# ------------------------------------------------------------------ Black Friday


def test_black_friday_is_hidden_from_members_only(tier, event):
    assert black_friday.is_active_for(OUTSIDER_TG) is True
    assert black_friday.is_active_for(MEMBER_TG) is False
    assert black_friday.is_active_for(None) is True
    assert texts.BTN_BLACK_FRIDAY in [b for row in labels(keyboards.main_menu_kb(OUTSIDER_TG)) for b in row]
    for builder in (keyboards.main_menu_kb, keyboards.unlinked_menu_kb, keyboards.prospect_menu_kb):
        assert texts.BTN_BLACK_FRIDAY not in [b for row in labels(builder(MEMBER_TG)) for b in row]
    event(False)
    assert black_friday.is_active_for(OUTSIDER_TG) is False


def test_a_members_menu_is_exactly_the_quiet_menu(tier, event):
    event(False)
    quiet = labels(keyboards.main_menu_kb())
    event(True)
    assert labels(keyboards.main_menu_kb(MEMBER_TG)) == quiet


def test_menu_kb_for_a_member_has_no_red_button(tier, event, monkeypatch):
    monkeypatch.setattr(db, "is_user_linked", lambda uid: True)
    member_menu = run(nav.menu_kb_for(MEMBER_TG))
    outsider_menu = run(nav.menu_kb_for(OUTSIDER_TG))
    assert texts.BTN_BLACK_FRIDAY not in [b for row in labels(member_menu) for b in row]
    assert texts.BTN_BLACK_FRIDAY in [b for row in labels(outsider_menu) for b in row]


def test_the_black_friday_section_is_closed_for_members(tier, event, monkeypatch):
    monkeypatch.setattr(db, "is_user_linked", lambda uid: True)
    answered = []
    message = SimpleNamespace(answer=AsyncMock(side_effect=lambda text, **kw: answered.append(text)))
    state = SimpleNamespace(clear=AsyncMock())
    run(bf_router._enter(message, state, MEMBER_TG))
    assert answered == [texts.BF_ENDED]


def test_the_start_promo_skips_members_and_still_reaches_everyone_else(tier, event, monkeypatch):
    from backend.bot.routers import start

    monkeypatch.setattr(black_friday, "time_left_text", lambda now=None: "3 روز")
    sent = []
    message = SimpleNamespace(answer=AsyncMock(side_effect=lambda text, **kw: sent.append(text)))
    run(start._black_friday_promo(message, MEMBER_TG))
    assert sent == []
    run(start._black_friday_promo(message, OUTSIDER_TG))
    run(start._black_friday_promo(message, None))
    assert len(sent) == 2


# ------------------------------------------------------------------ broadcast


def test_the_broadcast_leaves_a_resellers_members_out(tier, monkeypatch):
    monkeypatch.setattr(broadcast.db, "list_known_users", lambda: [1, 2, MEMBER_TG, OUTSIDER_TG, 900])
    monkeypatch.setattr(broadcast.db, "list_linked_users", lambda: [MEMBER_TG, OUTSIDER_TG])
    monkeypatch.setattr("backend.bot.config.bot_config", SimpleNamespace(superadmin_id_list=[1]), raising=False)
    assert broadcast.audience("all") == [2, OUTSIDER_TG, 900]  # the reseller themself is not a member
    assert broadcast.audience("linked") == [OUTSIDER_TG]


def test_a_detached_member_is_back_in_the_broadcast(tier, monkeypatch):
    monkeypatch.setattr(broadcast.db, "list_known_users", lambda: [MEMBER_TG])
    monkeypatch.setattr("backend.bot.config.bot_config", SimpleNamespace(superadmin_id_list=[]), raising=False)
    assert broadcast.audience("all") == []
    boss = reseller.get_by_slug("boss")["admin_id"]
    member = reseller.members(boss)[0]["admin_id"]
    run(reseller.detach(boss, member))
    assert broadcast.audience("all") == [MEMBER_TG]


# ------------------------------------------------------------------ top-up redirect


def _message(user_id, text="x"):
    answered = []

    async def answer(reply, **kwargs):
        answered.append((reply, kwargs))

    return SimpleNamespace(
        chat=SimpleNamespace(id=user_id), from_user=SimpleNamespace(id=user_id), answer=answer,
        answered=answered, text=text,
    )


def _state():
    return SimpleNamespace(clear=AsyncMock(), set_state=AsyncMock(), update_data=AsyncMock(), get_data=AsyncMock(return_value={}))


def test_a_member_is_sent_to_the_resellers_bot_when_it_is_switched_on(tier, monkeypatch):
    monkeypatch.setattr(db, "is_user_linked", lambda uid: True)
    message, state = _message(MEMBER_TG), _state()
    run(topup._ask_amount(message, state, "mine"))
    assert message.answered[-1][0] == texts.RS_USE_RESELLER_BOT.format(bot="boss_bot")
    state.clear.assert_awaited()
    state.set_state.assert_not_awaited()  # the flow is over: nothing to type an amount into


def test_no_redirect_when_the_resellers_bot_is_off_or_has_no_username(tier):
    boss = reseller.get_by_slug("boss")["admin_id"]
    tier.execute("UPDATE resellers SET bot_enabled = 0 WHERE admin_id = ?", (boss,))
    assert reseller.topup_redirect_bot("mine") is None
    tier.execute("UPDATE resellers SET bot_enabled = 1, bot_username = NULL WHERE admin_id = ?", (boss,))
    assert reseller.topup_redirect_bot("mine") is None
    tier.execute("UPDATE resellers SET bot_username = '' WHERE admin_id = ?", (boss,))
    assert reseller.topup_redirect_bot("mine") is None
    message = _message(MEMBER_TG)
    run(topup._ask_amount(message, _state(), "mine"))
    assert message.answered[-1][0] == texts.ASK_AMOUNT_GB_CHOICE  # the ordinary flow


def test_the_redirect_never_applies_to_others_or_to_a_revoked_reseller(tier):
    assert reseller.topup_redirect_bot("outsider") is None
    assert reseller.topup_redirect_bot("boss") is None
    assert reseller.topup_redirect_bot("nobody") is None
    boss = reseller.get_by_slug("boss")["admin_id"]
    run(reseller.revoke(boss))
    assert reseller.topup_redirect_bot("mine") is None


# ------------------------------------------------------------------ credit modes and the stub


def _toggle(username, mode="delayed"):
    from backend.bot.routers import admin_settings

    message = _message(1, text=username)
    state = SimpleNamespace(get_data=AsyncMock(return_value={"payment_mode": mode}), clear=AsyncMock())
    run(admin_settings.finish_toggle_payment_mode(message, state))
    return message.answered[-1][0]


@pytest.mark.parametrize("mode", ["delayed", "consumption"])
def test_a_member_cannot_be_given_credit_billing_from_the_bot(tier, mode):
    assert _toggle("mine", mode) == texts.RS_MEMBER_NO_CREDIT.format(username="mine")
    assert db.get_weekly_mode("mine") in (None, "")  # nothing was switched on


def test_credit_billing_still_toggles_for_everyone_else(tier):
    assert _toggle("outsider") == texts.DELAYED_ENABLED_ON.format(username="outsider")
    assert _toggle("outsider") == texts.DELAYED_ENABLED_OFF.format(username="outsider")


def test_the_runtime_hook_is_a_harmless_stub():
    assert run(reseller_runtime.apply(123)) is None
