"""Daily forecast is opt-in (default off, never for metered panels), and the
post-top-up channel reminder works independently of force-join."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.bot import channel_reminder, forecast, keyboards, nav, texts

GB = 1024 ** 3
ALICE, BOB, CAROL = 111, 222, 333


class FakeBot:
    def __init__(self, statuses=None, fail=False):
        self.sent = []
        self.statuses = statuses or {}
        self.fail = fail

    async def send_message(self, chat_id, text, reply_markup=None, **kwargs):
        self.sent.append((chat_id, text, reply_markup))

    async def get_chat_member(self, channel, user_id):
        if self.fail:
            raise RuntimeError("bot is not an admin of the channel")
        return SimpleNamespace(status=self.statuses.get(user_id, "left"))


@pytest.fixture()
def no_bf(monkeypatch):
    monkeypatch.setattr(forecast.black_friday, "is_active", lambda: False)
    monkeypatch.setattr(keyboards.black_friday, "is_active", lambda: False)


def _admins():
    return [
        {"username": "alice", "telegram_id": ALICE, "traffic": 100 * GB, "is_active": True},
        {"username": "bob", "telegram_id": BOB, "traffic": 100 * GB, "is_active": True},
        {"username": "carol", "telegram_id": CAROL, "traffic": 100 * GB, "is_active": True,
         "metered": True},
    ]


# ---- forecast opt-in -----------------------------------------------------------

def test_forecast_subscription_defaults_off(ledger):
    assert ledger.is_forecast_subscribed(ALICE) is False


def test_forecast_subscription_toggles(ledger):
    ledger.set_forecast_subscribed(ALICE, True)
    assert ledger.is_forecast_subscribed(ALICE) is True
    ledger.set_forecast_subscribed(ALICE, False)
    assert ledger.is_forecast_subscribed(ALICE) is False


def test_daily_forecast_goes_only_to_subscribers(ledger, no_bf, monkeypatch):
    monkeypatch.setattr(forecast.panel_client, "list_all_admins", AsyncMock(return_value=_admins()))
    bot = FakeBot()
    assert asyncio.run(forecast.send_daily_forecasts(bot)) == 0
    assert bot.sent == []

    ledger.set_forecast_subscribed(BOB, True)
    assert asyncio.run(forecast.send_daily_forecasts(bot)) == 1
    assert [chat for chat, _, _ in bot.sent] == [BOB]


def test_metered_panels_never_get_the_daily_forecast(ledger, no_bf, monkeypatch):
    monkeypatch.setattr(forecast.panel_client, "list_all_admins", AsyncMock(return_value=_admins()))
    ledger.set_forecast_subscribed(CAROL, True)
    bot = FakeBot()
    assert asyncio.run(forecast.send_daily_forecasts(bot)) == 0


def test_daily_forecast_keyboard_always_offers_unsubscribe(no_bf):
    for show_buy in (True, False):
        markup = keyboards.forecast_kb("alice", show_buy)
        data = [b.callback_data for row in markup.inline_keyboard for b in row]
        assert data[-1] == "fc_sub:off"
        assert ("pick:topup:alice" in data) is show_buy


def test_subscription_keyboard_matches_state():
    on = keyboards.forecast_subscription_kb(True).inline_keyboard[0][0]
    off = keyboards.forecast_subscription_kb(False).inline_keyboard[0][0]
    assert on.callback_data == "fc_sub:off" and on.text == texts.BTN_FORECAST_UNSUBSCRIBE
    assert off.callback_data == "fc_sub:on" and off.text == texts.BTN_FORECAST_SUBSCRIBE


# ---- channel reminder ------------------------------------------------------------

def test_reminder_toggle_is_a_menu_text():
    assert texts.BTN_TOGGLE_CHANNEL_REMINDER in nav.ALL_MENU_TEXTS


def test_reminder_is_on_by_default_and_toggles(ledger):
    assert channel_reminder.is_enabled() is True
    channel_reminder.set_enabled(False)
    assert channel_reminder.is_enabled() is False


def test_reminder_sent_to_non_member_even_with_force_join_off(ledger):
    ledger.set_setting("force_join_channel", "@mitnews")
    ledger.set_setting("force_join_enabled", "0")
    bot = FakeBot()
    assert asyncio.run(channel_reminder.remind_after_topup(bot, ALICE)) is True
    chat, text, markup = bot.sent[0]
    assert chat == ALICE and "@mitnews" in text
    assert markup.inline_keyboard[0][0].url == "https://t.me/mitnews"


@pytest.mark.parametrize("status", ["member", "administrator", "creator"])
def test_no_reminder_for_members(ledger, status):
    ledger.set_setting("force_join_channel", "@mitnews")
    bot = FakeBot(statuses={ALICE: status})
    assert asyncio.run(channel_reminder.remind_after_topup(bot, ALICE)) is False
    assert bot.sent == []


def test_no_reminder_without_a_channel(ledger):
    bot = FakeBot()
    assert asyncio.run(channel_reminder.remind_after_topup(bot, ALICE)) is False


def test_no_reminder_when_turned_off(ledger):
    ledger.set_setting("force_join_channel", "@mitnews")
    channel_reminder.set_enabled(False)
    bot = FakeBot()
    assert asyncio.run(channel_reminder.remind_after_topup(bot, ALICE)) is False


def test_no_reminder_when_membership_cannot_be_checked(ledger):
    ledger.set_setting("force_join_channel", "@mitnews")
    bot = FakeBot(fail=True)
    assert asyncio.run(channel_reminder.remind_after_topup(bot, ALICE)) is False
    assert bot.sent == []


def test_no_reminder_for_superadmins(ledger, monkeypatch):
    ledger.set_setting("force_join_channel", "@mitnews")
    monkeypatch.setattr(
        channel_reminder, "settings", SimpleNamespace(superadmin_id_list=[ALICE])
    )
    bot = FakeBot()
    assert asyncio.run(channel_reminder.remind_after_topup(bot, ALICE)) is False


def test_reminder_never_raises_on_send_failure(ledger):
    ledger.set_setting("force_join_channel", "@mitnews")

    class Broken(FakeBot):
        async def send_message(self, *a, **k):
            raise RuntimeError("blocked by user")

    assert asyncio.run(channel_reminder.remind_after_topup(Broken(), ALICE)) is False
