"""A reseller's bot next to the main one: the login handed over with link buttons,
the member menu a buyer gets the moment they become a member, and the notice the
reseller gets when someone starts their bot.

Nothing here touches Telegram or a panel: the bot is a real aiogram Bot on a
recording session (tests/reseller_bot_support.py), `create_member` is mocked
where the test is about the bot, and `panel_client.create_admin` is faked where
the member has to be real.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from aiogram.types import InlineKeyboardMarkup

from backend.bot import main_bot, panel_client, reseller, reseller_runtime, texts
from backend.bot.config import bot_config
from backend.bot.reseller_bots import delivery, keyboards
from backend.bot.reseller_bots.middleware import role_of
from backend.config import config
from backend.utils import settings_store
from tests.reseller_bot_support import TOKEN, Harness

GB = 1024**3
OWNER = 500
MEMBER = 11
BUYER = 99
STRANGER = 321
OTHER_OWNER = 600
SAM_TOKEN = "987654321:ZYXwvuTSRqponMLKjihGFEdcba_9876543210"
VPN_URL = "https://vpn.example:4000/panpan/"
DIRECT_URL = "https://direct.example:4000/panpan/"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def world(rs, monkeypatch):
    """Rita (owner 500; card, price 1000/GB) with a member (tg 11), and Sam,
    another reseller (owner 600). The login addresses are settled and the
    username check stubbed: nothing is taken and no Marzban is asked."""
    settings_store.update_settings({"bot_panel_login_vpn_url": VPN_URL, "bot_panel_login_direct_url": DIRECT_URL})
    rita = rs.make_reseller("rita", telegram_id=OWNER, bot_token=TOKEN, bot_username="ritabot")
    reseller.update_settings(rita, {
        "brand_name": "Rita VPN", "card_number": "6037997400000001", "card_holder": "Rita R",
        "price_per_gb": 1000, "min_gb": 5, "max_gb": 500,
    })
    mem1 = rs.make_member(rita, "mem1", telegram_id=MEMBER, traffic=10 * GB)
    sam = rs.make_reseller("sam", telegram_id=OTHER_OWNER, bot_token=SAM_TOKEN, bot_username="sambot")
    monkeypatch.setattr(panel_client, "check_username_taken", AsyncMock(return_value=False))
    return {"rs": rs, "rita": rita, "mem1": mem1, "sam": sam, "slug": reseller.get_active(rita)["slug"]}


@pytest.fixture()
def made(monkeypatch):
    """`create_member` mocked: the panel appears as admin 900."""
    mock = AsyncMock(side_effect=lambda rid, **kw: {"admin_id": 900, "username": kw["username"], "reseller_id": rid})
    monkeypatch.setattr(reseller, "create_member", mock)
    return mock


def harness(world, key="rita") -> Harness:
    return Harness(world[key])


def expected_links(world) -> list[tuple[str, str]]:
    slug = world["slug"]
    return [
        (texts.BTN_PANEL_LOGIN_VPN, f"https://vpn.example:4000/r/{slug}/login"),
        (texts.BTN_PANEL_LOGIN_DIRECT, f"https://direct.example:4000/r/{slug}/login"),
    ]


def buy(bot, user=BUYER, gb="100", username="NewUser", password="Passw0rd1"):
    async def go():
        await bot.send(user, texts.BTN_RB_BUY)
        await bot.send(user, gb)
        await bot.tap(user, "rbg_nc")
        await bot.send(user, username)
        await bot.send(user, password)
        await bot.photo(user, "RECEIPT-1")

    run(go())


def only_sale(world):
    rows = world["rs"].query("SELECT * FROM reseller_sales ORDER BY id")
    assert len(rows) == 1
    return rows[0]


def refuse_buttons(bot):
    """Telegram refusing every message that carries a link button."""
    original = bot.bot.send_message

    async def selective(chat_id, *args, **kwargs):
        markup = kwargs.get("reply_markup")
        if isinstance(markup, InlineKeyboardMarkup) and any(b.url for row in markup.inline_keyboard for b in row):
            raise TelegramBadRequest(
                method=SendMessage(chat_id=chat_id, text="x"), message="Bad Request: BUTTON_URL_INVALID"
            )
        return await original(chat_id, *args, **kwargs)

    object.__setattr__(bot.bot, "send_message", selective)


# ------------------------------------------------------------------ the buttons


def test_login_buttons_are_labelled_and_ordered_like_the_main_bots(world):
    assert reseller.login_buttons(world["slug"]) == expected_links(world)
    # the same addresses login_links hands the reseller, labelled
    assert {url for _, url in reseller.login_buttons(world["slug"])} <= set(reseller.login_links(world["slug"]))


def test_identical_addresses_are_offered_once(world):
    settings_store.update_settings({"bot_panel_login_direct_url": VPN_URL})
    buttons = reseller.login_buttons(world["slug"])
    assert buttons == [(texts.BTN_PANEL_LOGIN_VPN, f"https://vpn.example:4000/r/{world['slug']}/login")]


def test_a_single_address_is_labelled_for_what_it_is(world):
    settings_store.update_settings({"bot_panel_login_vpn_url": "not a url"})
    assert reseller.login_buttons(world["slug"]) == expected_links(world)[1:]


def test_the_general_panel_link_is_the_generic_button_only_when_the_two_give_nothing(world):
    settings_store.update_settings({
        "bot_panel_login_vpn_url": "nonsense", "bot_panel_login_direct_url": "ftp://nope",
        "bot_panel_link_url": "https://general.example:4000/panpan/",
    })
    assert reseller.login_buttons(world["slug"]) == [
        (texts.BTN_RB_LOGIN, f"https://general.example:4000/r/{world['slug']}/login")
    ]
    # with the two in place the general link adds nothing, as in the main bot
    settings_store.update_settings({"bot_panel_login_vpn_url": VPN_URL, "bot_panel_login_direct_url": DIRECT_URL})
    assert reseller.login_buttons(world["slug"]) == expected_links(world)


def test_the_login_kb_has_one_link_button_per_row_and_never_the_main_path(world):
    markup = keyboards.reseller_login_kb(world["slug"])
    rows = markup.inline_keyboard
    assert [[(b.text, b.url) for b in row] for row in rows] == [[link] for link in expected_links(world)]
    for row in rows:
        assert row[0].callback_data is None
        assert row[0].url.endswith(f"/r/{world['slug']}/login")
        assert f"/{config.URLPATH}/" not in row[0].url and "panpan" not in row[0].url


def test_the_login_kb_is_none_without_a_slug_or_an_address(world, monkeypatch):
    assert keyboards.reseller_login_kb(None) is None and keyboards.reseller_login_kb("") is None
    monkeypatch.setattr(reseller, "login_buttons", lambda slug: [])
    assert keyboards.reseller_login_kb(world["slug"]) is None
    monkeypatch.setattr(reseller, "login_buttons", MagicMock(side_effect=RuntimeError("settings unreadable")))
    assert keyboards.reseller_login_kb(world["slug"]) is None  # never raises


def test_the_message_user_button_needs_a_telegram_username():
    assert keyboards.message_user_kb(None) is None and keyboards.message_user_kb("") is None
    assert keyboards.message_user_kb("has space") is None and keyboards.message_user_kb("a" * 40) is None
    button = keyboards.message_user_kb("some_one").inline_keyboard[0][0]
    assert (button.text, button.url) == (texts.BTN_RB_MESSAGE_USER, "https://t.me/some_one")


# ------------------------------------------------------------------ approving a purchase


def test_the_buyer_gets_the_login_with_buttons_then_the_member_menu(world, made):
    bot = harness(world)
    buy(bot)
    assert bot.last_reply_labels(BUYER) == [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT]  # still the guest's
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{only_sale(world)['id']}"))
    said = bot.said(BUYER)
    assert len(said) == 2
    assert said[0].startswith("🎉 پنل شما آماده است!")
    assert "<code>newuser</code>" in said[0] and "<code>Passw0rd1</code>" in said[0] and "100" in said[0]
    assert "برای مدیریت پنل خود از منوی زیر استفاده کنید." in said[0]
    assert "http" not in said[0] and "/r/" not in said[0]  # no raw links in the text
    assert bot.url_buttons(BUYER) == expected_links(world)
    assert said[1] == texts.RB_MEMBER_MENU_PROMPT
    assert bot.last_reply_labels(BUYER) == list(keyboards.MEMBER_LABELS)


def test_the_owner_gets_the_login_the_buyer_and_the_server_with_the_same_buttons(world, made):
    world["rs"].db.upsert_user(BUYER, "buyer_u", "Buyer Name")
    bot = harness(world)
    buy(bot)
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{only_sale(world)['id']}"))
    said = bot.said(OWNER)
    assert len(said) == 2
    assert "تأیید شد" in said[0] and "Passw0rd1" not in said[0]
    block = said[1]
    assert "<code>newuser</code>" in block and "<code>Passw0rd1</code>" in block and "100" in block
    assert "Buyer Name" in block and "@buyer_u" in block and f"<code>{BUYER}</code>" in block and "p1" in block
    assert "http" not in block
    assert bot.url_buttons(OWNER) == expected_links(world)
    assert [b for b in bot.buttons(OWNER) if b[1]] == []  # no callback buttons on it


def test_the_login_is_still_delivered_when_telegram_refuses_the_link_buttons(world, made):
    bot = harness(world)
    buy(bot)
    refuse_buttons(bot)
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{only_sale(world)['id']}"))
    assert "<code>Passw0rd1</code>" in bot.said(BUYER)[0] and bot.said(BUYER)[1] == texts.RB_MEMBER_MENU_PROMPT
    assert "<code>Passw0rd1</code>" in bot.said(OWNER)[-1]
    assert bot.url_buttons() == []
    assert bot.last_reply_labels(BUYER) == list(keyboards.MEMBER_LABELS)


def test_an_unreachable_buyer_is_flagged_to_the_owner_who_still_has_the_login(world, made):
    bot = harness(world)
    buy(bot)
    original = bot.bot.send_message

    async def selective(chat_id, *args, **kwargs):
        if chat_id == BUYER:
            raise RuntimeError("bot was blocked by the user")
        return await original(chat_id, *args, **kwargs)

    object.__setattr__(bot.bot, "send_message", selective)
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{only_sale(world)['id']}"))
    said = bot.said(OWNER)
    assert len(said) == 2 and texts.RB_SALE_NOT_SENT_OWNER.strip() in said[0]
    assert "Passw0rd1" not in said[0] and "<code>Passw0rd1</code>" in said[1]
    assert only_sale(world)["status"] == "approved"


# ------------------------------------------------------------------ the superadmin's notice


@pytest.fixture()
def creation(world, monkeypatch):
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(main_bot, "send", sent)
    monkeypatch.setattr(type(bot_config), "superadmin_id_list", property(lambda self: [111, 222]))

    async def fake_create_admin(*, username, password, panel, traffic_gb, expiry_days=None, telegram_id=None):
        world["rs"].admin(username, panel=panel, telegram_id=telegram_id)

    monkeypatch.setattr(panel_client, "create_admin", fake_create_admin)
    return sent


def create(world, **kwargs):
    async def go():
        member = await reseller.create_member(
            world["rita"], username="newmember", password="Passw0rd!x", panel="p1", gb=25, **kwargs
        )
        await asyncio.gather(*reseller._notice_tasks)  # the notice runs in its own task
        return member

    return run(go())


def test_the_superadmins_notice_carries_the_resellers_login_buttons(world, creation):
    create(world)
    calls = creation.await_args_list
    assert [c.args[0] for c in calls] == [111, 222]
    for call in calls:
        markup = call.kwargs["reply_markup"]
        assert [(b.text, b.url) for row in markup.inline_keyboard for b in row] == expected_links(world)
        assert "<code>Passw0rd!x</code>" in call.args[1] and "http" not in call.args[1]  # the text is unchanged


def test_a_reseller_without_a_slug_gets_the_plain_notice(world, creation):
    world["rs"].execute("UPDATE resellers SET slug = NULL WHERE admin_id = ?", (world["rita"],))
    create(world)
    assert len(creation.await_args_list) == 2
    assert all(call.kwargs["reply_markup"] is None for call in creation.await_args_list)


def test_a_refused_notice_is_sent_again_without_the_buttons_and_never_breaks_the_creation(world, creation):
    creation.return_value = False  # main_bot.send reports a send Telegram did not take
    member = create(world)
    assert member["username"] == "newmember"
    calls = creation.await_args_list
    assert len(calls) == 4  # each superadmin: with the buttons, then without
    assert [c.kwargs.get("reply_markup") is not None for c in calls] == [True, False, True, False]
    assert world["rs"].one("SELECT COUNT(*) AS n FROM reseller_members WHERE reseller_id = ?", (world["rita"],))["n"] == 2


def test_a_raising_send_never_breaks_the_creation(world, creation):
    creation.side_effect = RuntimeError("telegram is down")
    assert create(world)["username"] == "newmember"


def test_a_failing_button_builder_still_sends_the_notice(world, creation, monkeypatch):
    monkeypatch.setattr(reseller, "login_buttons", MagicMock(side_effect=RuntimeError("settings unreadable")))
    create(world)
    assert len(creation.await_args_list) == 2
    assert all(call.kwargs["reply_markup"] is None for call in creation.await_args_list)


# ------------------------------------------------------------------ a member made in the web panel


@pytest.fixture()
def live(world, monkeypatch):
    """Rita's bot up, as the runtime registry sees it."""
    bot = harness(world)
    monkeypatch.setattr(reseller_runtime, "live_bot", lambda rid: bot.bot if rid == world["rita"] else None)
    return bot


def test_a_web_created_member_is_told_through_the_resellers_bot(world, live):
    ok = run(delivery.deliver_new_member(world["rita"], 777, username="webuser", password="Passw0rd!x", gb=12))
    assert ok is True
    said = live.said(777)
    assert len(said) == 2 and "<code>webuser</code>" in said[0] and "<code>Passw0rd!x</code>" in said[0]
    assert "12" in said[0] and "http" not in said[0]
    assert live.url_buttons(777) == expected_links(world)
    assert said[1] == texts.RB_MEMBER_MENU_PROMPT and live.last_reply_labels(777) == list(keyboards.MEMBER_LABELS)


def test_nothing_is_sent_while_the_resellers_bot_is_down_or_for_the_reseller_themselves(world, live, monkeypatch):
    assert run(delivery.deliver_new_member(world["rita"], OWNER, username="mine", password="Passw0rd!x", gb=1)) is False
    assert not live.sent()
    monkeypatch.setattr(reseller_runtime, "live_bot", lambda rid: None)
    assert run(delivery.deliver_new_member(world["rita"], 777, username="x", password="Passw0rd!x", gb=1)) is False
    world["rs"].execute("UPDATE resellers SET bot_enabled = 0 WHERE admin_id = ?", (world["rita"],))
    monkeypatch.setattr(reseller_runtime, "live_bot", lambda rid: live.bot)
    assert run(delivery.deliver_new_member(world["rita"], 777, username="x", password="Passw0rd!x", gb=1)) is False
    assert not live.sent()


def test_a_failing_delivery_to_a_web_created_member_is_only_logged(world, live):
    async def blocked(*args, **kwargs):
        raise RuntimeError("bot can't initiate conversation with a user")

    object.__setattr__(live.bot, "send_message", blocked)
    assert run(delivery.deliver_new_member(world["rita"], 777, username="x", password="Passw0rd!x", gb=1)) is False

    async def many():
        delivery.deliver_new_member_later(world["rita"], 777, username="x", password="Passw0rd!x", gb=1)
        await asyncio.gather(*delivery._tasks)

    run(many())  # nothing raised


def test_the_web_api_delivers_only_when_a_telegram_id_was_given(world, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.auth.auth import create_access_token

    async def fake_create_admin(*, username, password, panel, traffic_gb, expiry_days=None, telegram_id=None):
        world["rs"].admin(username, panel=panel, telegram_id=telegram_id)
        return {}

    monkeypatch.setattr(panel_client, "create_admin", fake_create_admin)
    monkeypatch.setattr(main_bot, "send", AsyncMock(return_value=True))
    later = MagicMock()
    monkeypatch.setattr(delivery, "deliver_new_member_later", later)
    client = TestClient(app, raise_server_exceptions=False)
    headers = {"Authorization": "Bearer " + create_access_token({"sub": "rita", "role": "admin", "panel": "p1"})}
    url = f"/{config.URLPATH}/reseller/members"
    body = {"username": "withtg", "password": "Passw0rd!x", "panel": "p1", "gb": 5}
    assert client.post(url, json=body, headers=headers).status_code == 201
    later.assert_not_called()
    created = client.post(url, json={**body, "username": "withtg2", "telegram_id": 777}, headers=headers)
    assert created.status_code == 201
    later.assert_called_once_with(world["rita"], 777, username="withtg2", password="Passw0rd!x", gb=5)
    # a delivery that cannot even be queued never fails the creation
    later.side_effect = RuntimeError("no loop")
    assert client.post(url, json={**body, "username": "withtg3", "telegram_id": 778}, headers=headers).status_code == 201


# ------------------------------------------------------------------ a buyer becomes a member


@pytest.fixture()
def real_creation(world, monkeypatch):
    """The real `create_member`, with the panel faked: the way the web panel makes one."""
    monkeypatch.setattr(main_bot, "send", AsyncMock(return_value=True))
    monkeypatch.setattr(type(bot_config), "superadmin_id_list", property(lambda self: [111]))

    async def fake_create_admin(*, username, password, panel, traffic_gb, expiry_days=None, telegram_id=None):
        world["rs"].admin(username, panel=panel, telegram_id=telegram_id, traffic=int(traffic_gb * GB))

    monkeypatch.setattr(panel_client, "create_admin", fake_create_admin)


def test_a_buyer_whose_sale_was_approved_has_the_whole_member_path(world, real_creation, monkeypatch):
    rs = world["rs"]
    bot = harness(world)
    assert role_of(reseller.get_active(world["rita"]), BUYER) == "guest"
    buy(bot)
    sale = only_sale(world)

    async def approve():
        await bot.tap(OWNER, f"rbn_ok:{sale['id']}")
        await asyncio.gather(*reseller._notice_tasks)

    run(approve())

    # a member in the data: the account's id on the admin, attached to this reseller
    admin = rs.one("SELECT id, telegram_id FROM admins WHERE username = 'newuser'")
    assert admin["telegram_id"] == BUYER
    assert rs.one("SELECT reseller_id FROM reseller_members WHERE admin_id = ?", (admin["id"],))["reseller_id"] == world["rita"]
    assert role_of(reseller.get_active(world["rita"]), BUYER) == "member"
    assert bot.url_buttons(BUYER) == expected_links(world)
    assert bot.last_reply_labels(BUYER) == list(keyboards.MEMBER_LABELS)

    # a guest-menu keyboard left over from before, and anything unrecognised, get the member menu
    bot.clear()
    run(bot.send(BUYER, "something nobody planned for"))
    assert bot.said(BUYER) == [texts.RB_FALLBACK.format(brand="Rita VPN")]
    assert bot.last_reply_labels(BUYER) == list(keyboards.MEMBER_LABELS)

    # «☎️ پشتیبانی» of the guest menu answers a member too, and leaves the member menu
    bot.clear()
    run(bot.send(BUYER, texts.BTN_RB_SUPPORT))
    assert f"tg://user?id={OWNER}" in bot.said(BUYER)[0] and bot.last_reply_labels(BUYER) == list(keyboards.MEMBER_LABELS)

    # «📊 پنل‌های من»: the new panel, with the login buttons under it
    bot.clear()
    run(bot.send(BUYER, texts.BTN_RB_MY_PANELS))
    listing = bot.said(BUYER)[0]
    assert "newuser" in listing and "100.00" in listing and "✅ فعال" in listing
    assert bot.url_buttons(BUYER) == expected_links(world)

    # top-up: start, the amount, no code, the receipt
    bot.clear()
    run(bot.send(BUYER, texts.BTN_RB_TOPUP))
    assert "newuser" in bot.said(BUYER)[0] and "5" in bot.said(BUYER)[0]
    run(bot.send(BUYER, "50"))
    assert bot.said(BUYER)[-1] == texts.RB_ASK_CODE
    run(bot.send(BUYER, texts.BTN_RB_NO_CODE))
    assert "50,000" in bot.said(BUYER)[-2] or "50,000" in bot.said(BUYER)[-1]
    run(bot.photo(BUYER, "TOPUP-RECEIPT"))
    assert bot.said(BUYER)[-1] == texts.RB_RECEIPT_SUBMITTED
    topup = rs.one("SELECT * FROM reseller_topups")
    assert (topup["admin_id"], topup["telegram_id"], topup["gb"], topup["amount"], topup["status"]) == (
        admin["id"], BUYER, 50.0, 50_000, "pending")
    assert bot.sent(OWNER)[-1].photo == "TOPUP-RECEIPT"
    assert bot.last_reply_labels(BUYER) == list(keyboards.MEMBER_LABELS)

    # change password: start, the current one, the new one
    calls = []

    async def fake_change(**kwargs):
        calls.append(kwargs)
        return {}

    monkeypatch.setattr(panel_client, "change_password", fake_change)
    bot.clear()
    run(bot.send(BUYER, texts.BTN_RB_PASSWORD))
    assert "newuser" in bot.said(BUYER)[0]
    run(bot.send(BUYER, "Passw0rd1"))
    run(bot.send(BUYER, "NewPassw0rd2"))
    assert calls == [{
        "telegram_id": BUYER, "current_password": "Passw0rd1", "new_password": "NewPassw0rd2", "username": "newuser",
    }]
    assert "تغییر کرد" in bot.said(BUYER)[-1] and bot.last_reply_labels(BUYER) == list(keyboards.MEMBER_LABELS)


def test_the_menu_follows_the_role_at_every_step(world):
    rs = world["rs"]
    bot = harness(world)
    guest_menu, member_menu = [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT], list(keyboards.MEMBER_LABELS)
    row = reseller.get_active(world["rita"])
    assert [keyboards.menu_for(role_of(row, who)) for who in (STRANGER, MEMBER, OWNER)] == [
        keyboards.guest_menu_kb(), keyboards.member_menu_kb(), keyboards.owner_menu_kb()]

    run(bot.send(STRANGER, "hello"))
    assert bot.last_reply_labels(STRANGER) == guest_menu
    # becomes a member while their keyboard is still the guest's
    admin_id = rs.make_member(world["rita"], "later", telegram_id=STRANGER)
    for label in ("hello again", texts.BTN_CANCEL, texts.BTN_RB_SUPPORT):
        bot.clear()
        run(bot.send(STRANGER, label))
        assert bot.last_reply_labels(STRANGER) == member_menu, label
    # and a member who is detached is a guest again at once
    rs.execute("DELETE FROM reseller_members WHERE admin_id = ?", (admin_id,))
    for label in ("hello again", texts.BTN_CANCEL, texts.BTN_RB_SUPPORT):
        bot.clear()
        run(bot.send(STRANGER, label))
        assert bot.last_reply_labels(STRANGER) == guest_menu, label


def test_a_member_buying_another_panel_keeps_the_member_menu(world, made):
    bot = harness(world)
    buy(bot, user=MEMBER, username="second1")
    assert bot.last_reply_labels(MEMBER) == list(keyboards.MEMBER_LABELS)
    run(bot.send(MEMBER, texts.BTN_RB_BUY))
    run(bot.send(MEMBER, texts.BTN_CANCEL))
    assert bot.last_reply_labels(MEMBER) == list(keyboards.MEMBER_LABELS)


def test_the_member_menu_has_everything_the_guest_menu_has_and_the_member_features():
    labels = set(keyboards.MEMBER_LABELS)
    assert set(keyboards.GUEST_LABELS) <= labels
    assert {
        texts.BTN_RB_TOPUP, texts.BTN_RB_BUY, texts.BTN_RB_MY_PANELS, texts.BTN_RB_PASSWORD,
        texts.BTN_RB_REQUEST_BOT, texts.BTN_RB_SUPPORT,
    } == labels


# ------------------------------------------------------------------ «someone started your bot»


def notices(bot):
    return bot.said(OWNER)


def test_the_owner_hears_once_about_each_new_starter(world):
    bot = harness(world)
    run(bot.send(BUYER, "/start"))
    said = notices(bot)
    assert len(said) == 1
    assert said[0] == texts.RB_NEW_START_NOTICE.format(
        full_name="Person", username="@u99", telegram_id=BUYER, status=texts.RB_NEW_START_UNLINKED)
    assert "👤 کاربر جدیدی ربات شما را استارت کرد" in said[0] and "<code>99</code>" in said[0] and "متصل نشده ⚠️" in said[0]
    button = bot.sent(OWNER)[0].reply_markup.inline_keyboard[0][0]
    assert (button.text, button.url) == (texts.BTN_RB_MESSAGE_USER, "https://t.me/u99")
    bot.clear()
    run(bot.send(BUYER, "/start"))
    run(bot.send(BUYER, "/start"))
    assert notices(bot) == []
    run(bot.send(BUYER + 1, "/start"))  # someone else is new
    assert len(notices(bot)) == 1
    assert world["rs"].one("SELECT COUNT(*) AS n FROM reseller_bot_users")["n"] == 2


def test_a_member_is_reported_as_connected_with_their_panels(world):
    world["rs"].make_member(world["rita"], "second", telegram_id=MEMBER)
    bot = harness(world)
    run(bot.send(MEMBER, "/start"))
    assert notices(bot) == [texts.RB_NEW_START_NOTICE.format(
        full_name="Person", username="@u11", telegram_id=MEMBER,
        status=texts.RB_NEW_START_LINKED.format(panels="mem1, second"))]
    assert "متصل ✅ (پنل‌ها: mem1, second)" in notices(bot)[0]


def test_the_owner_is_never_told_about_their_own_start(world):
    bot = harness(world)
    run(bot.send(OWNER, "/start"))
    assert bot.said(OWNER) == [texts.RB_WELCOME_OWNER.format(name="Person", brand="Rita VPN")]
    assert world["rs"].one("SELECT COUNT(*) AS n FROM reseller_bot_users")["n"] == 0
    # nor when the notice is asked for directly with the owner's own id
    run(delivery.notify_first_start(bot.bot, reseller.get_active(world["rita"]), SimpleNamespace(
        id=OWNER, full_name="Rita", username="rita")))
    assert bot.said(OWNER) == [texts.RB_WELCOME_OWNER.format(name="Person", brand="Rita VPN")]


def test_each_reseller_is_told_about_the_same_person_once_each(world):
    ritas, sams = harness(world), harness(world, "sam")
    run(ritas.send(BUYER, "/start"))
    run(sams.send(BUYER, "/start"))
    run(sams.send(BUYER, "/start"))
    assert len(ritas.said(OWNER)) == 1 and len(sams.said(OTHER_OWNER)) == 1
    assert world["rs"].one("SELECT COUNT(*) AS n FROM reseller_bot_users")["n"] == 2


def test_the_notice_escapes_the_name_and_skips_the_button_without_a_username(world):
    bot = harness(world)
    row = reseller.get_active(world["rita"])
    run(delivery.notify_first_start(bot.bot, row, SimpleNamespace(id=4242, full_name="<b>Eve</b> & co", username=None)))
    said = notices(bot)
    assert len(said) == 1 and "&lt;b&gt;Eve&lt;/b&gt; &amp; co" in said[0] and "یوزرنیم: —" in said[0]
    assert bot.sent(OWNER)[0].reply_markup is None
    run(delivery.notify_first_start(bot.bot, row, SimpleNamespace(id=4243, full_name=None, username="a_b")))
    assert "نام: —" in notices(bot)[-1] and "@a_b" in notices(bot)[-1]


def test_a_failed_notice_never_affects_the_users_start(world):
    bot = harness(world)
    original = bot.bot.send_message

    async def selective(chat_id, *args, **kwargs):
        if chat_id == OWNER:
            raise RuntimeError("the reseller never started their own bot")
        return await original(chat_id, *args, **kwargs)

    object.__setattr__(bot.bot, "send_message", selective)
    run(bot.send(BUYER, "/start"))
    assert "Rita VPN" in bot.said(BUYER)[0] and bot.last_reply_labels(BUYER) == [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT]
    run(bot.send(MEMBER, "/start"))
    assert bot.last_reply_labels(MEMBER) == list(keyboards.MEMBER_LABELS)
    # recorded all the same: a later /start is not "new" again
    assert world["rs"].one("SELECT COUNT(*) AS n FROM reseller_bot_users")["n"] == 2


def test_a_broken_table_never_affects_the_users_start(world):
    world["rs"].execute("DROP TABLE reseller_bot_users")
    bot = harness(world)
    run(bot.send(BUYER, "/start"))
    assert "Rita VPN" in bot.said(BUYER)[0] and notices(bot) == []


def test_a_reseller_without_a_telegram_account_has_nobody_to_tell(world):
    world["rs"].execute("UPDATE resellers SET telegram_id = NULL WHERE admin_id = ?", (world["rita"],))
    world["rs"].execute("UPDATE admins SET telegram_id = NULL WHERE id = ?", (world["rita"],))
    bot = harness(world)
    run(bot.send(BUYER, "/start"))
    assert "Rita VPN" in bot.said(BUYER)[0] and len(bot.sent()) == 1


def test_the_start_table_is_created_idempotently(world):
    from backend.bot import db

    db.init_db()
    db.init_db()
    assert world["rs"].one("SELECT COUNT(*) AS n FROM reseller_bot_users")["n"] == 0
