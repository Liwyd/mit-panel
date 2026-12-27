"""A reseller's own bot sells NEW panels: a stranger picks a size and a login,
pays card-to-card, the reseller approves, and the panel is created as the
reseller's member (volume billed to the reseller later, like any grant).

Nothing here touches Telegram or a panel: the bot is a real aiogram Bot on a
recording session (tests/reseller_bot_support.py), `create_member` is mocked
where the test is about the bot, and `panel_client.create_admin` is faked where
it is about the ledger.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from backend.bot import main_bot, panel_client, reseller, texts
from backend.bot.config import bot_config
from backend.bot.reseller_bots import keyboards, sales, topups
from backend.bot.reseller_bots.factory import build_dispatcher, build_routers
from backend.utils import settings_store
from tests.reseller_bot_support import TOKEN, Harness

GB = 1024**3
OWNER = 500
MEMBER = 11
BUYER = 99
OTHER_OWNER = 600
SAM_TOKEN = "987654321:ZYXwvuTSRqponMLKjihGFEdcba_9876543210"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def world(rs, monkeypatch):
    """Rita (owner 500; card, price 1000/GB, 5-500 GB) with a member (tg 11), and
    Sam, another reseller (owner 600). The username check is stubbed: nothing is
    taken and no Marzban is asked."""
    rita = rs.make_reseller("rita", telegram_id=OWNER, bot_token=TOKEN, bot_username="ritabot")
    reseller.update_settings(rita, {
        "brand_name": "Rita VPN", "card_number": "6037997400000001", "card_holder": "Rita R",
        "price_per_gb": 1000, "min_gb": 5, "max_gb": 500,
    })
    mem1 = rs.make_member(rita, "mem1", telegram_id=MEMBER, traffic=10 * GB)
    sam = rs.make_reseller("sam", telegram_id=OTHER_OWNER, bot_token=SAM_TOKEN, bot_username="sambot")
    reseller.update_settings(sam, {
        "brand_name": "Sam VPN", "card_number": "6037997400000002", "price_per_gb": 500, "min_gb": 1,
    })
    taken = AsyncMock(return_value=False)
    monkeypatch.setattr(panel_client, "check_username_taken", taken)
    return {"rs": rs, "rita": rita, "mem1": mem1, "sam": sam, "taken": taken}


@pytest.fixture()
def made(monkeypatch):
    """`create_member` mocked: the panel appears as admin 900."""
    mock = AsyncMock(side_effect=lambda rid, **kw: {"admin_id": 900, "username": kw["username"], "reseller_id": rid})
    monkeypatch.setattr(reseller, "create_member", mock)
    return mock


def harness(world, key="rita") -> Harness:
    return Harness(world[key])


def buy(bot, user=BUYER, gb="100", code=None, username="NewUser", password="Passw0rd1", photo="RECEIPT-1"):
    """Drive a purchase from the button to the receipt (or stop before it)."""

    async def go():
        await bot.send(user, texts.BTN_RB_BUY)
        await bot.send(user, gb)
        if code is None:
            await bot.tap(user, "rbg_nc")
        else:
            await bot.send(user, code)
        await bot.send(user, username)
        await bot.send(user, password)
        if photo:
            await bot.photo(user, photo)

    run(go())


def sale_rows(world):
    return world["rs"].query("SELECT * FROM reseller_sales ORDER BY id")


def only_sale(world):
    rows = sale_rows(world)
    assert len(rows) == 1
    return rows[0]


def main_occasion(on: bool, days: float = 3):
    end = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
    settings_store.update_settings({"black_friday_enabled": on, "black_friday_ends_at": end})


# ------------------------------------------------------------------ the guest menu


def test_a_stranger_gets_the_guest_menu_not_a_refusal(world):
    bot = harness(world)
    run(bot.send(BUYER, "/start"))
    assert "Rita VPN" in bot.said(BUYER)[0]
    assert bot.last_reply_labels(BUYER) == [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT]
    run(bot.send(BUYER, "anything at all"))
    assert bot.said(BUYER)[-1] == texts.RB_FALLBACK.format(brand="Rita VPN")
    assert bot.last_reply_labels(BUYER) == [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT]


def test_a_guest_can_ask_for_support_and_sees_the_resellers_contact(world):
    bot = harness(world)
    run(bot.send(BUYER, texts.BTN_RB_SUPPORT))
    assert f"tg://user?id={OWNER}" in bot.said(BUYER)[0]
    world["rs"].db.upsert_user(OWNER, "rita_support", "Rita")
    run(bot.send(BUYER, texts.BTN_RB_SUPPORT))
    assert "@rita_support" in bot.said(BUYER)[-1]
    reseller.update_settings(world["rita"], {})
    world["rs"].execute("UPDATE resellers SET telegram_id = NULL WHERE admin_id = ?", (world["rita"],))
    world["rs"].execute("UPDATE admins SET telegram_id = NULL WHERE id = ?", (world["rita"],))
    run(bot.send(BUYER, texts.BTN_RB_SUPPORT))
    assert "Rita VPN" in bot.said(BUYER)[-1] and "tg://" not in bot.said(BUYER)[-1]


def test_a_member_has_the_buy_button_too_and_keeps_every_other(world):
    bot = harness(world)
    run(bot.send(MEMBER, "/start"))
    labels = bot.last_reply_labels(MEMBER)
    assert texts.BTN_RB_BUY in labels
    assert set(labels) == set(keyboards.MEMBER_LABELS) and texts.BTN_RB_TOPUP in labels
    run(bot.send(OWNER, "/start"))
    assert texts.BTN_RB_SALES in bot.last_reply_labels(OWNER) and texts.BTN_RB_BUY not in bot.last_reply_labels(OWNER)


def test_the_new_labels_are_in_the_main_menu_set_too():
    from backend.bot.nav import ALL_MENU_TEXTS

    assert {texts.BTN_RB_BUY, texts.BTN_RB_SALES} <= ALL_MENU_TEXTS
    assert set(keyboards.GUEST_LABELS) <= set(keyboards.MENU_TEXTS)


# ------------------------------------------------------------------ the purchase: asking


def test_buying_is_not_offered_until_card_and_price_are_set(world):
    reseller.update_settings(world["rita"], {"card_number": None})
    bot = harness(world)
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    assert "هنوز راه‌اندازی نشده" in bot.said(BUYER)[0]
    reseller.update_settings(world["rita"], {"card_number": "6037997400000001", "price_per_gb": None})
    bot.clear()
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    assert "هنوز راه‌اندازی نشده" in bot.said(BUYER)[0]
    run(bot.send(BUYER, "100"))  # no flow is open: just text
    assert bot.said(BUYER)[-1] == texts.RB_FALLBACK.format(brand="Rita VPN")


def test_the_gb_must_be_a_number_within_the_resellers_limits(world):
    bot = harness(world)
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    assert "از 5 تا 500" in bot.said(BUYER)[0] and "1,000" in bot.said(BUYER)[0]
    for text, expected in (("abc", "عدد معتبر"), ("2", "حداقل مقدار خرید 5"), ("501", "حداکثر مقدار خرید 500"),
                           ("-5", "عدد معتبر"), ("0", "عدد معتبر")):
        bot.clear()
        run(bot.send(BUYER, text))
        assert expected in bot.said(BUYER)[0], text
    bot.clear()
    run(bot.send(BUYER, "۵۰"))  # Persian digits are fine
    assert "کد تخفیف" in bot.said(BUYER)[0]
    assert [d for _, d in bot.buttons(BUYER)] == ["rbg_nc"]  # the skip is an inline button


def test_persian_digits_reach_the_sale(world, made):
    bot = harness(world)
    buy(bot, gb="۱۲۰")
    row = only_sale(world)
    assert (row["gb"], row["amount"]) == (120.0, 120_000)


def test_a_discount_code_is_looked_up_in_this_resellers_codes_only(world, made):
    reseller.add_code(world["rita"], "EID", 25)
    reseller.add_code(world["sam"], "SAMONLY", 50)
    bot = harness(world)
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    run(bot.send(BUYER, "100"))
    for wrong in ("nope", "SAMONLY"):
        bot.clear()
        run(bot.send(BUYER, wrong))
        assert "معتبر نیست" in bot.said(BUYER)[0]
        assert [d for _, d in bot.buttons(BUYER)] == ["rbg_nc"]  # the skip stays on offer
    reseller.update_code(world["rita"], "EID", enabled=False)
    bot.clear()
    run(bot.send(BUYER, "EID"))  # switched off
    assert "معتبر نیست" in bot.said(BUYER)[0]
    reseller.update_code(world["rita"], "EID", enabled=True)
    bot.clear()
    run(bot.send(BUYER, "eid"))
    assert bot.said(BUYER)[0] == texts.SHOP_ASK_USERNAME


def test_the_username_is_validated_and_checked_like_the_main_shop(world):
    bot = harness(world)
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    run(bot.send(BUYER, "100"))
    run(bot.tap(BUYER, "rbg_nc"))
    bot.clear()
    for bad in ("ab", "has space", "نام", "-start", "x" * 51):
        run(bot.send(BUYER, bad))
        assert bot.said(BUYER)[-1] == texts.USERNAME_INVALID, bad
    world["taken"].return_value = True
    run(bot.send(BUYER, "TakenName"))
    assert bot.said(BUYER)[-1] == texts.SHOP_USERNAME_TAKEN
    world["taken"].assert_awaited_with("takenname")  # lower-cased, as the shop does
    # the check itself failing counts as free, like the shop (creating the panel fails safely later)
    world["taken"].side_effect = RuntimeError("marzban is down")
    run(bot.send(BUYER, "FreeName"))
    assert bot.said(BUYER)[-1] == texts.SHOP_ASK_PASSWORD


def test_the_password_follows_the_shops_rule_and_is_not_left_in_the_chat(world):
    from aiogram.methods import DeleteMessage

    bot = harness(world)
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    run(bot.send(BUYER, "100"))
    run(bot.tap(BUYER, "rbg_nc"))
    run(bot.send(BUYER, "newuser"))
    bot.clear()
    for weak in ("short1", "alllettersnodigit", "12345678", "has a space1", "رمزعبور123"):
        run(bot.send(BUYER, weak))
        assert bot.said(BUYER)[-1] == texts.SHOP_PASSWORD_WEAK, weak
    assert len([c for c in bot.session.calls if isinstance(c, DeleteMessage)]) == 5
    assert not sale_rows(world)
    run(bot.send(BUYER, "Passw0rd1"))
    assert "6037 9974 0000 0001" in bot.said(BUYER)[-2]


def test_cancel_and_menu_taps_leave_the_purchase(world, made):
    bot = harness(world)
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    run(bot.send(BUYER, texts.BTN_CANCEL))
    run(bot.send(BUYER, "100"))  # no longer an amount
    assert bot.said(BUYER)[-1] == texts.RB_FALLBACK.format(brand="Rita VPN")
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    run(bot.send(BUYER, "100"))
    run(bot.send(BUYER, texts.BTN_RB_SUPPORT))  # a menu tap leaves the flow too
    run(bot.send(BUYER, "newuser"))
    assert bot.said(BUYER)[-1] == texts.RB_FALLBACK.format(brand="Rita VPN")
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    run(bot.send(BUYER, "/start"))
    run(bot.send(BUYER, "100"))
    assert bot.said(BUYER)[-1] == texts.RB_FALLBACK.format(brand="Rita VPN")
    assert not sale_rows(world)


# ------------------------------------------------------------------ pricing


def test_the_price_multiplies_the_code_and_the_occasion_and_rounds_once():
    row = {"price_per_gb": 1000}
    both = topups.quote(row, 100, {"code": "EID", "percent": 25}, 20)
    assert (both.list_amount, both.amount, both.percent, both.occasion_percent, both.code) == (
        100_000, 60_000, 25, 20, "EID")  # 100,000 x 0.75 x 0.80, not x 0.55
    assert topups.quote(row, 100, None, 20).amount == 80_000
    assert topups.quote(row, 100, {"code": "X", "percent": 25}).amount == 75_000
    assert topups.quote(row, 100).amount == 100_000
    # one rounding at the end, halves up: 4.5 x 0.9 x 0.9 = 3.645
    assert topups.quote({"price_per_gb": 3}, 1.5, {"code": "X", "percent": 10}, 10).amount == 4
    # never zero
    assert topups.quote({"price_per_gb": 0.001}, 0.001, {"code": "X", "percent": 90}, 90).amount == 1


def test_the_quote_in_the_bot_carries_the_code_and_the_real_occasion(world, made):
    reseller.add_code(world["rita"], "EID", 25)
    reseller.update_settings(world["rita"], {"inherit_occasions": True})
    world["rs"].db.set_setting("price_per_gb", "4000")  # the main price; the event price 2400 is 40% off
    main_occasion(True)
    assert reseller.occasion_discount_percent(reseller.get_active(world["rita"])) == 40
    bot = harness(world)
    run(bot.send(BUYER, texts.BTN_RB_BUY))
    run(bot.send(BUYER, "100"))
    run(bot.send(BUYER, "EID"))
    run(bot.send(BUYER, "newuser"))
    bot.clear()
    run(bot.send(BUYER, "Passw0rd1"))
    card = bot.said(BUYER)[0]
    assert "45,000" in card  # 100,000 x 0.75 x 0.60
    assert "6037 9974 0000 0001" in card and "Rita R" in card and "newuser" in card
    assert "100,000" in card and "25" in card  # the code, and the price without it
    assert "تخفیف مناسبتی: 40" in card
    assert bot.sent(BUYER)[0].reply_markup.inline_keyboard[0][0].copy_text.text == "6037997400000001"
    run(bot.photo(BUYER, "R"))
    row = only_sale(world)
    assert (row["amount"], row["code"], row["occasion_percent"], row["gb"]) == (45_000, "EID", 40, 100.0)


def test_without_the_opt_in_or_without_an_occasion_there_is_no_occasion_discount(world, made):
    world["rs"].db.set_setting("price_per_gb", "4000")
    main_occasion(True)
    bot = harness(world)  # Rita did not opt in
    buy(bot)
    assert (only_sale(world)["amount"], only_sale(world)["occasion_percent"]) == (100_000, 0)
    assert "مناسبتی" not in bot.said(BUYER)[0]
    reseller.update_settings(world["rita"], {"inherit_occasions": True})
    main_occasion(False)
    buy(bot)
    assert sale_rows(world)[1]["occasion_percent"] == 0


def test_a_failing_occasion_lookup_never_breaks_a_quote(world, made, monkeypatch):
    def boom(row):
        raise RuntimeError("settings unreadable")

    monkeypatch.setattr(reseller, "occasion_discount_percent", boom)
    bot = harness(world)
    buy(bot)
    assert only_sale(world)["amount"] == 100_000


def test_the_occasion_applies_to_a_members_topup_too(world, monkeypatch):
    monkeypatch.setattr(reseller, "occasion_discount_percent", lambda row: 20)
    reseller.add_code(world["rita"], "EID", 25)
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    run(bot.send(MEMBER, "100"))
    bot.clear()
    run(bot.send(MEMBER, "EID"))
    assert "60,000" in bot.said(MEMBER)[0] and "تخفیف مناسبتی: 20" in bot.said(MEMBER)[0]
    run(bot.photo(MEMBER, "TOPUP"))
    topup = world["rs"].one("SELECT * FROM reseller_topups")
    assert (topup["amount"], topup["gb"], topup["code"]) == (60_000, 100.0, "EID")
    # and without a code
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    run(bot.send(MEMBER, "100"))
    run(bot.send(MEMBER, texts.BTN_RB_NO_CODE))
    run(bot.photo(MEMBER, "TOPUP2"))
    assert world["rs"].query("SELECT amount FROM reseller_topups ORDER BY id")[1]["amount"] == 80_000


# ------------------------------------------------------------------ the purchase: the receipt


def test_the_receipt_becomes_a_pending_sale_and_goes_to_the_owner(world, made):
    reseller.add_code(world["rita"], "EID", 25)
    bot = harness(world)
    buy(bot, code="EID", photo=None)
    assert not sale_rows(world)  # nothing filed before the receipt
    bot.clear()
    run(bot.photo(BUYER, "RECEIPT-A"))
    row = only_sale(world)
    assert (row["reseller_id"], row["telegram_id"], row["username"], row["gb"], row["amount"]) == (
        world["rita"], BUYER, "newuser", 100.0, 75_000)
    assert (row["status"], row["file_id"], row["code"], row["occasion_percent"]) == ("pending", "RECEIPT-A", "EID", 0)
    assert (row["password"], row["panel"], row["admin_id"], row["error"], row["reviewed_at"]) == (
        "Passw0rd1", None, None, None, None)
    assert "ثبت شد" in bot.said(BUYER)[0] and "Rita VPN" in bot.said(BUYER)[0]
    to_owner = bot.sent(OWNER)
    assert len(to_owner) == 1 and to_owner[0].photo == "RECEIPT-A"
    caption = to_owner[0].caption
    assert "Person" in caption and "@u99" in caption and str(BUYER) in caption  # who
    assert "newuser" in caption and "100" in caption and "75,000" in caption and "EID" in caption
    assert "Passw0rd1" not in caption  # the owner is not shown the buyer's password
    assert [d for _, d in bot.buttons(OWNER)] == [f"rbn_ok:{row['id']}", f"rbn_no:{row['id']}"]
    made.assert_not_called()  # nothing is created before the owner approves


def test_the_owner_caption_names_the_occasion(world, made, monkeypatch):
    monkeypatch.setattr(reseller, "occasion_discount_percent", lambda row: 30)
    bot = harness(world)
    buy(bot)
    assert "مناسبتی: 30" in bot.sent(OWNER)[0].caption and "70,000" in bot.sent(OWNER)[0].caption


def test_a_non_photo_where_a_receipt_is_due_is_refused_and_menu_taps_still_work(world, made):
    bot = harness(world)
    buy(bot, photo=None)
    bot.clear()
    run(bot.send(BUYER, "I paid, trust me"))
    assert bot.said(BUYER) == [texts.RB_NOT_A_PHOTO]
    run(bot.send(BUYER, texts.BTN_RB_SUPPORT))  # a menu tap leaves the flow
    assert not sale_rows(world)


def test_a_photo_with_no_purchase_open_is_not_filed(world, made):
    bot = harness(world)
    run(bot.photo(BUYER))
    assert bot.said(BUYER) == [texts.RB_BUY_STRAY_PHOTO]
    run(bot.photo(MEMBER))  # a member too: the member router's own answer
    assert not sale_rows(world)


def test_two_receipts_at_once_are_filed_once(world, made):
    bot = harness(world)
    buy(bot, photo=None)

    async def both():
        await asyncio.gather(bot.photo(BUYER, "R1"), bot.photo(BUYER, "R2"))

    run(both())
    assert len(sale_rows(world)) == 1


def test_the_fourth_pending_sale_of_one_person_is_refused(world, made):
    bot = harness(world)
    for n in range(sales.MAX_PENDING_PER_BUYER):
        buy(bot, username=f"newuser{n}")
    assert len(sale_rows(world)) == 3
    buy(bot, username="newuser3", photo=None)
    bot.clear()
    run(bot.photo(BUYER))
    assert len(sale_rows(world)) == 3
    assert "3 خرید در انتظار" in bot.said(BUYER)[0]
    assert not bot.sent(OWNER)
    # someone else is not held back by it, and a decided sale frees a place
    buy(bot, user=BUYER + 1, username="another")
    assert len(sale_rows(world)) == 4
    run(bot.tap(OWNER, f"rbn_ok:{sale_rows(world)[0]['id']}"))
    buy(bot, username="newuser4")
    assert len(sale_rows(world)) == 5


def test_the_cap_is_per_reseller(world, made):
    ritas, sams = harness(world), harness(world, "sam")
    for n in range(3):
        buy(ritas, username=f"newuser{n}")
    buy(sams, username="newuser9", gb="10")
    assert [r["reseller_id"] for r in sale_rows(world)].count(world["sam"]) == 1


def test_a_member_can_buy_an_extra_panel_and_the_receipt_is_not_taken_for_a_topup(world, made):
    bot = harness(world)
    buy(bot, user=MEMBER, username="second1", photo=None)
    bot.clear()
    run(bot.photo(MEMBER, "MEMBER-R"))
    row = only_sale(world)
    assert (row["telegram_id"], row["username"], row["file_id"]) == (MEMBER, "second1", "MEMBER-R")
    assert not world["rs"].query("SELECT * FROM reseller_topups")
    assert bot.sent(OWNER)[0].photo == "MEMBER-R"
    assert bot.last_reply_labels(MEMBER) and texts.BTN_RB_TOPUP in bot.last_reply_labels(MEMBER)
    run(bot.tap(OWNER, f"rbn_ok:{row['id']}"))
    assert made.await_args.kwargs["telegram_id"] == MEMBER


# ------------------------------------------------------------------ approving


def test_the_happy_path_creates_the_panel_once_clears_the_password_and_tells_the_buyer(world, made):
    bot = harness(world)
    buy(bot, gb="۱۰۰", username="NewUser")
    sale = only_sale(world)
    assert sale["password"] == "Passw0rd1"
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{sale['id']}"))

    made.assert_awaited_once()
    assert made.await_args.args == (world["rita"],)
    assert made.await_args.kwargs == {
        "username": "newuser", "password": "Passw0rd1", "panel": "p1", "gb": 100.0, "telegram_id": BUYER,
    }
    row = only_sale(world)
    assert (row["status"], row["admin_id"], row["panel"], row["error"]) == ("approved", 900, "p1", None)
    assert row["password"] is None and row["reviewed_at"]
    # the buyer gets the login, then the member menu; the reseller's own addresses are buttons, not text
    said = bot.said(BUYER)
    assert len(said) == 2 and said[1] == texts.RB_MEMBER_MENU_PROMPT
    assert "<code>newuser</code>" in said[0] and "<code>Passw0rd1</code>" in said[0] and "100" in said[0]
    slug = reseller.get_active(world["rita"])["slug"]
    links = reseller.login_links(slug)
    assert links and all(link.endswith(f"/r/{slug}/login") for link in links)
    assert not any(link in said[0] for link in links) and "http" not in said[0]
    assert {url for _, url in bot.url_buttons(BUYER)} <= set(links) and bot.url_buttons(BUYER)
    # the owner is told, then gets the login too, and the buttons are gone
    assert "تأیید شد" in bot.said(OWNER)[-2] and "newuser" in bot.said(OWNER)[-2]
    assert bot.edits() and bot.edits()[0].reply_markup is None
    assert "Passw0rd1" not in bot.said(OWNER)[-2] and "Passw0rd1" in bot.said(OWNER)[-1]
    assert not sales.list_pending(world["rita"])


def test_a_used_code_is_counted_only_for_an_approved_sale(world, made):
    reseller.add_code(world["rita"], "EID", 25)
    bot = harness(world)
    buy(bot, code="EID", username="usera11")
    buy(bot, code="EID", username="userb22")
    first, second = [r["id"] for r in sale_rows(world)]
    run(bot.tap(OWNER, f"rbn_ok:{first}"))
    run(bot.tap(OWNER, f"rbn_no:{second}"))
    run(bot.tap(OWNER, f"rbn_sk:{second}"))
    assert world["rs"].one("SELECT uses FROM reseller_codes WHERE code = 'EID'")["uses"] == 1


def test_the_real_create_member_bills_the_reseller_and_notifies_the_superadmin(world, monkeypatch):
    """Not mocked: the same path the web panel uses."""
    rs = world["rs"]
    made_with = []

    async def fake_create_admin(*, username, password, panel, traffic_gb, expiry_days=None, telegram_id=None):
        made_with.append((username, panel, traffic_gb, telegram_id))
        rs.admin(username, panel=panel, telegram_id=telegram_id)

    notice = AsyncMock(return_value=True)
    monkeypatch.setattr(panel_client, "create_admin", fake_create_admin)
    monkeypatch.setattr(main_bot, "send", notice)
    monkeypatch.setattr(type(bot_config), "superadmin_id_list", property(lambda self: [111]))

    bot = harness(world)
    buy(bot, gb="40")
    sale = only_sale(world)

    async def approve():
        await bot.tap(OWNER, f"rbn_ok:{sale['id']}")
        await asyncio.gather(*reseller._notice_tasks)

    run(approve())
    assert made_with == [("newuser", "p1", 40.0, BUYER)]
    member = rs.one("SELECT * FROM reseller_members WHERE reseller_id = ? AND admin_id = (SELECT id FROM admins WHERE username = 'newuser')", (world["rita"],))
    assert member is not None
    grants = rs.query("SELECT * FROM reseller_grants WHERE reseller_id = ? AND admin_id = ?", (world["rita"], member["admin_id"]))
    assert [(g["bytes"], g["source"], g["invoice_id"]) for g in grants] == [
        (40 * GB, "create", reseller.PREPAID_COVERED)]
    # Covered by rita's own balance: nothing is owed to the superadmin.
    assert reseller.stats(world["rita"])["uninvoiced_grant_bytes"] == 0
    row = only_sale(world)
    assert (row["status"], row["admin_id"], row["password"]) == ("approved", member["admin_id"], None)
    notice.assert_awaited_once()
    assert "Passw0rd1" in notice.await_args.args[1] and notice.await_args.args[0] == 111
    # the buyer owns the panel now, so the bot knows them as a member
    bot.clear()
    run(bot.send(BUYER, "/start"))
    assert texts.BTN_RB_TOPUP in bot.last_reply_labels(BUYER)


def test_a_double_tap_creates_the_panel_once(world, made):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{sale_id}"))
    run(bot.tap(OWNER, f"rbn_ok:{sale_id}"))
    run(bot.tap(OWNER, f"rbn_ok:{sale_id}"))
    assert made.await_count == 1
    assert len(bot.said(BUYER)) == 2  # the login and the member menu, once
    assert sum("قبلاً بررسی" in text for text, _ in bot.alerts()) == 2


def test_approvals_at_the_same_moment_create_the_panel_once(world, made):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]

    async def slow(rid, **kw):
        await asyncio.sleep(0.05)
        return {"admin_id": 900, "username": kw["username"]}

    made.side_effect = slow

    async def together():
        await asyncio.gather(*(bot.tap(OWNER, f"rbn_ok:{sale_id}") for _ in range(5)))

    run(together())
    assert made.await_count == 1
    assert only_sale(world)["status"] == "approved"


def test_the_domain_claim_is_exclusive_even_without_the_bots_guard(world, made):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]

    async def together():
        return await asyncio.gather(
            *(sales.approve(world["rita"], sale_id) for _ in range(4)), return_exceptions=True
        )

    results = run(together())
    assert [type(r) for r in results].count(sales.Outcome) == 1
    assert all(isinstance(r, sales.SaleError) and r.code == "already_reviewed" for r in results if not isinstance(r, sales.Outcome))
    assert made.await_count == 1


def test_claim_takes_the_password_out_of_the_row_at_once(world):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    sale, password = sales.claim(world["rita"], sale_id)
    assert password == "Passw0rd1" and "password" not in sale
    row = only_sale(world)
    assert (row["status"], row["password"]) == ("approving", None)
    with pytest.raises(sales.SaleError) as second:
        sales.claim(world["rita"], sale_id)
    assert second.value.code == "already_reviewed"
    with pytest.raises(sales.SaleError) as other:
        sales.claim(world["sam"], sale_id)
    assert other.value.code == "not_found"
    # reads for display never select the password at all
    assert "password" not in sales.get(world["rita"], sale_id)
    assert all("password" not in r for r in sales.list_pending(world["rita"]))


def test_a_failed_creation_is_recorded_nothing_is_granted_and_both_sides_are_told(world, monkeypatch):
    async def refuse(**kwargs):
        raise panel_client.PanelClientError("Marzban said no")

    monkeypatch.setattr(panel_client, "create_admin", refuse)
    rs = world["rs"]
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{sale_id}"))
    row = only_sale(world)
    assert row["status"] == "failed" and row["password"] is None and row["admin_id"] is None
    assert "upstream" in row["error"] and "Marzban said no" in row["error"] and row["reviewed_at"]
    assert not rs.query("SELECT * FROM reseller_grants")
    assert not rs.query("SELECT * FROM reseller_members WHERE reseller_id = ?", (world["rita"],))[1:]
    assert rs.one("SELECT COUNT(*) AS n FROM admins WHERE username = 'newuser'")["n"] == 0
    owner_text = bot.said(OWNER)[-1]
    assert "هیچ حجمی داده نشد" in owner_text and "Marzban said no" in owner_text
    buyer_text = bot.said(BUYER)[-1]
    assert "در حال بررسی" in buyer_text and "Rita VPN" in buyer_text and f"tg://user?id={OWNER}" in buyer_text
    assert "Passw0rd1" not in buyer_text and "Passw0rd1" not in owner_text
    # a failed row is final: it cannot be approved or rejected afterwards
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{sale_id}"))
    run(bot.tap(OWNER, f"rbn_no:{sale_id}"))
    assert only_sale(world)["status"] == "failed"
    assert any("قبلاً بررسی" in text for text, _ in bot.alerts())


def test_an_unexpected_crash_also_ends_as_failed_never_approving(world, made):
    made.side_effect = RuntimeError("something nobody expected")
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    run(bot.tap(OWNER, f"rbn_ok:{sale_id}"))
    row = only_sale(world)
    assert (row["status"], row["password"]) == ("failed", None) and "internal" in row["error"]
    assert "Passw0rd1" not in row["error"]
    assert "خطای پیش‌بینی‌نشده" in bot.said(OWNER)[-1]


def test_a_cancelled_approval_does_not_leave_the_row_approving(world, made):
    made.side_effect = asyncio.CancelledError()
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]

    async def go():
        with pytest.raises(asyncio.CancelledError):
            await sales.approve(world["rita"], sale_id)

    run(go())
    row = only_sale(world)
    assert (row["status"], row["password"]) == ("failed", None)


def test_nothing_is_created_when_the_reseller_has_no_panel(world, made):
    rs = world["rs"]
    rs.execute("DELETE FROM reseller_panels WHERE reseller_id = ?", (world["rita"],))
    rs.execute("UPDATE admins SET panel = '' WHERE id = ?", (world["rita"],))
    assert reseller.allowed_panels(world["rita"]) == []
    bot = harness(world)
    buy(bot)
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{only_sale(world)['id']}"))
    made.assert_not_called()
    row = only_sale(world)
    assert (row["status"], row["password"]) == ("failed", None) and "no_panel" in row["error"]
    assert "هیچ سروری" in bot.said(OWNER)[-1] and "هیچ حجمی داده نشد" in bot.said(OWNER)[-1]
    assert "در حال بررسی" in bot.said(BUYER)[-1]


def test_the_first_allowed_panel_is_the_one_used(world, made):
    rs = world["rs"]
    rs.panel("a-first")
    rs.execute("INSERT INTO reseller_panels (reseller_id, panel_name) VALUES (?, 'a-first')", (world["rita"],))
    bot = harness(world)
    buy(bot)
    run(bot.tap(OWNER, f"rbn_ok:{only_sale(world)['id']}"))
    assert made.await_args.kwargs["panel"] == "a-first" == only_sale(world)["panel"]


def test_the_username_is_checked_again_when_the_panel_is_made(world, made):
    bot = harness(world)
    buy(bot)
    world["taken"].return_value = True  # somebody took it while the receipt waited
    bot.clear()
    run(bot.tap(OWNER, f"rbn_ok:{only_sale(world)['id']}"))
    made.assert_not_called()
    row = only_sale(world)
    assert (row["status"], row["password"]) == ("failed", None) and "taken" in row["error"]
    assert "دیگر آزاد نیست" in bot.said(OWNER)[-1]
    # if the check itself cannot be made, creating goes ahead (and fails safely on its own)
    world["taken"].return_value = False
    buy(bot, username="otheruser")
    world["taken"].side_effect = RuntimeError("down")
    run(bot.tap(OWNER, f"rbn_ok:{sale_rows(world)[1]['id']}"))
    made.assert_awaited_once()


def test_when_the_buyer_cannot_be_reached_the_owner_gets_the_login(world, made, monkeypatch):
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
    assert only_sale(world)["status"] == "approved"
    text = bot.said(OWNER)[-1]
    assert "<code>newuser</code>" in text and "<code>Passw0rd1</code>" in text


def test_an_approval_after_the_reseller_was_revoked_creates_nothing(world, made):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    world["rs"].execute("UPDATE resellers SET status = 'revoked' WHERE admin_id = ?", (world["rita"],))
    run(bot.tap(OWNER, f"rbn_ok:{sale_id}"))  # the bot is silent for a revoked reseller
    made.assert_not_called()
    assert only_sale(world)["status"] == "pending"
    async def direct():
        return await sales.approve(world["rita"], sale_id)
    outcome = run(direct())  # the domain call itself refuses too
    assert outcome.status == "failed" and only_sale(world)["password"] is None
    made.assert_not_called()


# ------------------------------------------------------------------ rejecting


def test_reject_asks_for_a_reason_then_tells_the_buyer(world, made):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    bot.clear()
    run(bot.tap(OWNER, f"rbn_no:{sale_id}"))
    assert only_sale(world)["status"] == "pending"  # not yet: the reason comes first
    assert f"rbn_sk:{sale_id}" in [d for _, d in bot.buttons(OWNER)]
    bot.clear()
    run(bot.send(OWNER, "رسید خوانا نیست <b>"))
    row = only_sale(world)
    assert (row["status"], row["password"], row["admin_id"]) == ("rejected", None, None) and row["reviewed_at"]
    made.assert_not_called()
    said = bot.said(BUYER)[0]
    assert "رد شد" in said and "رسید خوانا نیست &lt;b&gt;" in said and "Rita VPN" in said
    assert "رد شد" in bot.said(OWNER)[0]
    assert bot.edits() and bot.edits()[0].reply_markup is None  # the receipt's buttons are gone
    # nothing is taken for a reason any more, and it cannot be approved later
    bot.clear()
    run(bot.send(OWNER, "more text"))
    assert bot.said(OWNER) == [texts.RB_FALLBACK.format(brand="Rita VPN")]
    run(bot.tap(OWNER, f"rbn_ok:{sale_id}"))
    assert only_sale(world)["status"] == "rejected"
    made.assert_not_called()


def test_reject_can_skip_the_reason(world, made):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    run(bot.tap(OWNER, f"rbn_no:{sale_id}"))
    bot.clear()
    run(bot.tap(OWNER, f"rbn_sk:{sale_id}"))
    row = only_sale(world)
    assert (row["status"], row["password"]) == ("rejected", None)
    said = bot.said(BUYER)[0]
    assert "رد شد" in said and "دلیل" not in said
    run(bot.send(OWNER, "typed after the skip"))
    assert bot.said(OWNER)[-1] == texts.RB_FALLBACK.format(brand="Rita VPN")
    run(bot.tap(OWNER, f"rbn_sk:{sale_id}"))  # a stale skip does nothing more
    assert only_sale(world)["status"] == "rejected" and len(bot.said(BUYER)) == 1


def test_a_menu_tap_instead_of_a_reason_leaves_the_sale_pending(world, made):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    run(bot.tap(OWNER, f"rbn_no:{sale_id}"))
    run(bot.send(OWNER, texts.BTN_RB_SALES))
    assert only_sale(world)["status"] == "pending"
    assert [d for _, d in bot.buttons(OWNER)][-2:] == [f"rbn_ok:{sale_id}", f"rbn_no:{sale_id}"]
    run(bot.send(OWNER, "this is not a reason now"))
    assert only_sale(world)["status"] == "pending"


def test_approving_clears_a_half_given_rejection_reason(world, made):
    bot = harness(world)
    buy(bot)
    buy(bot, username="newuser2")
    first, second = [r["id"] for r in sale_rows(world)]
    run(bot.tap(OWNER, f"rbn_no:{first}"))
    run(bot.tap(OWNER, f"rbn_ok:{second}"))
    run(bot.send(OWNER, "stray text"))  # no longer the reason of the first one
    assert [r["status"] for r in sale_rows(world)] == ["pending", "approved"]


def test_a_rejection_and_an_approval_race_decides_once(world, made):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    sales.reject(world["rita"], sale_id)
    with pytest.raises(sales.SaleError) as late:
        run(sales.approve(world["rita"], sale_id))
    assert late.value.code == "already_reviewed"
    with pytest.raises(sales.SaleError):
        sales.reject(world["rita"], sale_id)
    made.assert_not_called()


# ------------------------------------------------------------------ the owner's list


def test_the_owner_sees_the_pending_sales_next_to_the_pending_topups(world, made):
    bot = harness(world)
    run(bot.send(OWNER, texts.BTN_RB_SALES))
    assert bot.said(OWNER)[-1] == texts.RB_NO_SALES
    buy(bot, username="usera11", gb="10")
    buy(bot, username="userb22", gb="20", user=MEMBER)
    first, second = [r["id"] for r in sale_rows(world)]
    bot.clear()
    run(bot.send(OWNER, texts.BTN_RB_SALES))
    assert "2 از 2" in bot.said(OWNER)[0]
    assert [d for _, d in bot.buttons(OWNER)] == [
        f"rbn_ok:{first}", f"rbn_no:{first}", f"rbn_ok:{second}", f"rbn_no:{second}"]
    assert "usera11" in bot.said(OWNER)[1] and "userb22" in bot.said(OWNER)[2]
    # the top-up queue is a different list
    run(bot.send(OWNER, texts.BTN_RB_RECEIPTS))
    assert bot.said(OWNER)[-1] == texts.RB_NO_RECEIPTS
    run(bot.tap(OWNER, f"rbn_no:{first}"))
    run(bot.tap(OWNER, f"rbn_sk:{first}"))
    bot.clear()
    run(bot.send(OWNER, texts.BTN_RB_SALES))
    assert "1 از 1" in bot.said(OWNER)[0]


# ------------------------------------------------------------------ scoping by reseller


def test_an_owner_of_another_reseller_cannot_approve_or_reject_this_sale(world, made):
    ritas, sams = harness(world), harness(world, "sam")
    buy(ritas)
    sale_id = only_sale(world)["id"]
    run(sams.tap(OTHER_OWNER, f"rbn_ok:{sale_id}"))
    run(sams.tap(OTHER_OWNER, f"rbn_no:{sale_id}"))
    run(sams.tap(OTHER_OWNER, f"rbn_sk:{sale_id}"))
    run(sams.send(OTHER_OWNER, "typed reason"))
    row = only_sale(world)
    assert (row["status"], row["password"], row["reseller_id"]) == ("pending", "Passw0rd1", world["rita"])
    made.assert_not_called()
    assert sum("پیدا نشد" in text for text, _ in sams.alerts()) == 2
    assert not sams.said(BUYER)
    # the domain functions refuse it as well: another reseller's row is simply not there
    assert sales.get(world["sam"], sale_id) is None
    with pytest.raises(sales.SaleError) as refused:
        run(sales.approve(world["sam"], sale_id))
    assert refused.value.code == "not_found"
    with pytest.raises(sales.SaleError):
        sales.reject(world["sam"], sale_id)
    assert only_sale(world)["status"] == "pending"
    # and Sam's queue does not list it
    run(sams.send(OTHER_OWNER, texts.BTN_RB_SALES))
    assert sams.said(OTHER_OWNER)[-1] == texts.RB_NO_SALES


def test_a_stray_sale_skip_from_a_stale_button_cannot_reject_another_resellers_sale(world, made):
    ritas, sams = harness(world), harness(world, "sam")
    buy(sams, user=BUYER, gb="10", username="samsbuyer")
    sams_sale = only_sale(world)
    assert sams_sale["reseller_id"] == world["sam"]
    run(ritas.tap(OWNER, f"rbn_sk:{sams_sale['id']}"))
    run(ritas.tap(OWNER, f"rbn_no:{sams_sale['id']}"))
    run(ritas.tap(OWNER, f"rbn_ok:{sams_sale['id']}"))
    assert only_sale(world)["status"] == "pending"
    made.assert_not_called()
    assert not ritas.said(BUYER)


def test_neither_a_guest_nor_a_member_can_press_the_owners_sale_buttons(world, made):
    bot = harness(world)
    buy(bot)
    sale_id = only_sale(world)["id"]
    for user in (BUYER, MEMBER):
        for data in (f"rbn_ok:{sale_id}", f"rbn_no:{sale_id}", f"rbn_sk:{sale_id}", "rbn_ok:abc", f"rbn_ok:{10**30}"):
            run(bot.tap(user, data))
    assert only_sale(world)["status"] == "pending"
    made.assert_not_called()


def test_forged_sale_ids_are_just_not_found(world, made):
    bot = harness(world)
    for data in ("rbn_ok:abc", "rbn_ok:-1", f"rbn_ok:{10**30}", "rbn_no:", "rbn_ok:0", "rbn_ok:99999"):
        run(bot.tap(OWNER, data))
    assert all(shown for text, shown in bot.alerts() if text)
    made.assert_not_called()


# ------------------------------------------------------------------ storage


def test_the_sales_table_and_its_index_exist_and_init_is_repeatable(world):
    world["rs"].db.init_db()
    world["rs"].db.init_db()
    columns = [r["name"] for r in world["rs"].query("PRAGMA table_info(reseller_sales)")]
    assert columns == ["id", "reseller_id", "telegram_id", "username", "password", "panel", "gb", "amount", "code",
                       "occasion_percent", "status", "file_id", "admin_id", "error", "created_at", "reviewed_at"]
    index = world["rs"].one("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'ix_reseller_sales_queue'")
    assert index and "reseller_id, status" in index["sql"]


def test_no_closed_row_ever_keeps_a_password(world, monkeypatch):
    """Approved, failed, rejected and abandoned-by-crash alike."""
    made_ok = AsyncMock(side_effect=lambda rid, **kw: {"admin_id": 900, "username": kw["username"]})
    bot = harness(world)
    for n, name in enumerate(("approved1", "failed11", "rejected1", "pending11")):
        buy(bot, user=BUYER + n, username=name)
    ids = {r["username"]: r["id"] for r in sale_rows(world)}
    monkeypatch.setattr(reseller, "create_member", made_ok)
    run(bot.tap(OWNER, f"rbn_ok:{ids['approved1']}"))
    made_ok.side_effect = reseller.ResellerError("conflict", "That username is already taken")
    run(bot.tap(OWNER, f"rbn_ok:{ids['failed11']}"))
    sales.reject(world["rita"], ids["rejected1"])
    by_name = {r["username"]: r for r in sale_rows(world)}
    assert {n: r["status"] for n, r in by_name.items()} == {
        "approved1": "approved", "failed11": "failed", "rejected1": "rejected", "pending11": "pending"}
    for name, row in by_name.items():
        assert (row["password"] is None) == (name != "pending11"), name
    assert not world["rs"].query("SELECT * FROM reseller_sales WHERE status != 'pending' AND password IS NOT NULL")


# ------------------------------------------------------------------ plumbing


def test_the_routers_can_be_built_twice_and_share_nothing():
    first, second = build_routers(), build_routers()
    assert {r.name for r in first} == {"rb_member", "rb_owner", "rb_purchase", "rb_guest", "rb_fallback"}
    assert not {id(r) for r in first} & {id(r) for r in second}
    dps = [build_dispatcher(1) for _ in range(3)]
    assert len({id(r) for dp in dps for r in dp.sub_routers}) == 3 * len(first)


def test_the_new_callback_data_stays_within_telegram_limits():
    markups = [keyboards.sale_review_kb(10**15), keyboards.sale_reason_kb(10**15), keyboards.buy_code_kb()]
    for markup in markups:
        for row in markup.inline_keyboard:
            for button in row:
                assert len(button.callback_data.encode()) <= 64


def test_the_main_bot_never_gets_the_reseller_purchase_routers():
    from backend.bot.routers import all_routers

    assert not {r.name for r in all_routers if r.name.startswith("rb_")}


def test_two_bots_keep_their_purchases_apart(world, made):
    ritas, sams = harness(world), harness(world, "sam")
    run(ritas.send(BUYER, texts.BTN_RB_BUY))
    run(ritas.send(BUYER, "100"))
    run(sams.send(BUYER, "10"))  # Sam's bot knows nothing of Rita's half-finished purchase
    assert sams.said(BUYER) == [texts.RB_FALLBACK.format(brand="Sam VPN")]
    assert ritas.dp.fsm.storage is not sams.dp.fsm.storage


def test_short_sale_preserves_password_and_can_be_approved_after_refill(world, made):
    bot = harness(world)
    rs = world["rs"]
    buy(bot, gb="40")
    sale = only_sale(world)
    rs.execute("UPDATE admins SET traffic = ? WHERE id = ?", (35 * GB, world["rita"]))
    run(bot.tap(OWNER, f"rbn_ok:{sale['id']}"))
    assert any("5.00" in message for message in bot.said(OWNER))
    pending = only_sale(world)
    assert (pending["status"], pending["password"]) == ("pending", sale["password"])
    made.assert_not_awaited()
    rs.execute("UPDATE admins SET traffic = ? WHERE id = ?", (40 * GB, world["rita"]))
    run(bot.tap(OWNER, f"rbn_ok:{sale['id']}"))
    assert only_sale(world)["status"] == "approved"
    assert only_sale(world)["password"] is None
    made.assert_awaited_once()
