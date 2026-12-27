"""A reseller's own bot: routers built per dispatcher, who may talk to it, and the
member's top-up from quote to the grant.

Nothing here touches Telegram: the bot is a real aiogram Bot on a recording
session (tests/reseller_bot_support.py) and every external call is a fake.
"""

import asyncio

import pytest
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.methods import GetMe

from backend.bot import reseller, reseller_runtime, texts
from backend.bot.reseller_bots import keyboards, topups
from backend.bot.reseller_bots.factory import build_dispatcher, build_routers
from tests.reseller_bot_support import TOKEN, Harness

GB = 1024**3
OWNER = 500
MEMBER = 11
STRANGER = 99
OTHER_OWNER = 600
OTHER_MEMBER = 12


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def world(rs):
    """Rita (owner 500) with a bot, a card and a price; her member mem1 (tg 11) holding
    10 GB. Sam is another reseller (owner 600) whose member mem2 has tg 12."""
    rita = rs.make_reseller("rita", telegram_id=OWNER, bot_token=TOKEN, bot_username="ritabot")
    reseller.update_settings(rita, {
        "brand_name": "Rita VPN", "card_number": "6037997400000001", "card_holder": "Rita R",
        "price_per_gb": 1000, "min_gb": 5, "max_gb": 500,
    })
    mem1 = rs.make_member(rita, "mem1", telegram_id=MEMBER, traffic=10 * GB)
    sam = rs.make_reseller(
        "sam", telegram_id=OTHER_OWNER, bot_token="987654321:ZYXwvuTSRqponMLKjihGFEdcba_9876543210",
        bot_username="sambot",
    )
    mem2 = rs.make_member(sam, "mem2", telegram_id=OTHER_MEMBER, traffic=20 * GB)
    return {"rs": rs, "rita": rita, "mem1": mem1, "sam": sam, "mem2": mem2}


def harness(world, key="rita") -> Harness:
    return Harness(world[key])


# ------------------------------------------------------------------ routers per dispatcher


def test_the_routers_are_built_fresh_every_time():
    first, second = build_routers(), build_routers()
    assert not {id(r) for r in first} & {id(r) for r in second}
    # the same dispatcher factory can run any number of times, each with its own routers
    dps = [build_dispatcher(1) for _ in range(3)]
    assert len({id(dp) for dp in dps}) == 3
    assert len({id(r) for dp in dps for r in dp.sub_routers}) == 3 * len(first)


def test_no_reseller_router_is_attached_to_the_main_bot():
    from backend.bot.routers import all_routers

    names = {router.name for router in all_routers}
    assert not {name for name in names if name.startswith("rb_")}


def test_callback_data_stays_within_telegram_limits(world):
    member = {"admin_id": 10**12, "username": "x", "locked": False, "is_active": True}
    code = {"code": "A" * 24, "percent": 90, "enabled": True, "uses": 0}
    markups = [
        keyboards.panel_picker_kb([member], "topup"), keyboards.receipt_review_kb(10**15),
        keyboards.bot_request_kb(10**15), keyboards.members_kb([member] * 20, 1),
        keyboards.member_actions_kb(member), keyboards.codes_kb([code] * 20, 1),
        keyboards.code_actions_kb(code), keyboards.settings_kb(), keyboards.occasion_kb(True),
    ]
    for markup in markups:
        for row in markup.inline_keyboard:
            for button in row:
                if button.callback_data:
                    assert len(button.callback_data.encode()) <= 64, button.callback_data


# ------------------------------------------------------------------ the role matrix


def test_roles_owner_member_outsider(world):
    bot = harness(world)
    run(bot.send(OWNER, "/start"))
    assert keyboards.OWNER_LABELS[0] in bot.last_reply_labels(OWNER)
    assert texts.BTN_RB_TOPUP not in bot.last_reply_labels(OWNER)

    run(bot.send(MEMBER, "/start"))
    labels = bot.last_reply_labels(MEMBER)
    assert texts.BTN_RB_TOPUP in labels and texts.BTN_RB_RECEIPTS not in labels

    run(bot.send(STRANGER, "/start"))
    # a stranger is a guest: welcomed by the brand, offered to buy and to ask for support, nothing more
    assert "Rita VPN" in bot.said(STRANGER)[0] and "مخصوص اعضای" not in bot.said(STRANGER)[0]
    assert bot.last_reply_labels(STRANGER) == [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT]


def test_a_member_of_another_reseller_is_a_guest_here(world):
    bot = harness(world)  # Rita's bot
    run(bot.send(OTHER_MEMBER, "/start"))  # Sam's member
    run(bot.send(OTHER_OWNER, "/start"))  # Sam himself
    for person in (OTHER_MEMBER, OTHER_OWNER):
        assert "Rita VPN" in bot.said(person)[0]
        assert bot.last_reply_labels(person) == [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT]
    # and Rita's people are guests on Sam's bot
    sams = harness(world, "sam")
    run(sams.send(MEMBER, "/start"))
    run(sams.send(OWNER, "/start"))
    assert sams.last_reply_labels(MEMBER) == [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT]
    assert sams.last_reply_labels(OWNER) == [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT]


def test_a_guest_reaches_no_member_or_owner_handler(world):
    bot = harness(world)
    for _ in range(3):
        for label in (texts.BTN_RB_TOPUP, texts.BTN_RB_MY_PANELS, texts.BTN_RB_PASSWORD, texts.BTN_RB_RECEIPTS,
                      texts.BTN_RB_SALES, texts.BTN_RB_MEMBERS, texts.BTN_RB_SETTINGS):
            run(bot.send(STRANGER, label))
    for data in ("rbt_ok:1", "rbn_ok:1", "rbm:1", "rbc_add", "rbs:card_number", "rbo_t", "rbq_ok:1", "rbp:topup:1"):
        run(bot.tap(STRANGER, data))
    # every message got the guest menu, and no tap did anything (silently answered)
    assert all(text == texts.RB_FALLBACK.format(brand="Rita VPN") for text in bot.said(STRANGER))
    assert bot.alerts() == [("", False)] * 8
    assert not world["rs"].query("SELECT * FROM reseller_topups")
    assert not world["rs"].query("SELECT * FROM reseller_sales")
    assert reseller.list_codes(world["rita"]) == []


def test_a_detached_member_becomes_a_guest_at_once(world):
    bot = harness(world)
    run(bot.send(MEMBER, "/start"))
    assert texts.BTN_RB_TOPUP in bot.last_reply_labels(MEMBER)
    run(reseller.detach(world["rita"], world["mem1"]))
    bot.clear()
    run(bot.send(MEMBER, "/start"))
    assert "Rita VPN" in bot.said(MEMBER)[0]
    assert texts.BTN_RB_TOPUP not in bot.last_reply_labels(MEMBER)
    assert bot.last_reply_labels(MEMBER) == [texts.BTN_RB_BUY, texts.BTN_RB_SUPPORT]


def test_a_switched_off_or_revoked_bot_answers_nobody(world):
    bot = harness(world)
    world["rs"].execute("UPDATE resellers SET bot_enabled = 0 WHERE admin_id = ?", (world["rita"],))
    run(bot.send(OWNER, "/start"))
    run(bot.send(STRANGER, "/start"))
    assert bot.sent() == []


def test_a_group_chat_is_ignored(world):
    bot = harness(world)

    async def scenario():
        await bot.dp.feed_raw_update(bot.bot, {"update_id": 1, "message": {
            "message_id": 1, "date": 1, "chat": {"id": -100, "type": "group", "title": "g"},
            "from": {"id": OWNER, "is_bot": False, "first_name": "o"}, "text": "/start",
            "entities": [{"type": "bot_command", "offset": 0, "length": 6}],
        }})

    run(scenario())
    assert bot.sent() == []


# ------------------------------------------------------------------ member menu


def test_my_panels_lists_only_this_resellers_panels(world):
    rs = world["rs"]
    rs.admin("loose", telegram_id=MEMBER)  # same person, but not attached to anyone
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_MY_PANELS))
    text = bot.said(MEMBER)[0]
    assert "mem1" in text and "loose" not in text
    assert "10.00" in text and "✅ فعال" in text


def test_my_panels_shows_locked_and_disabled(world):
    rs = world["rs"]
    rs.execute("UPDATE admins SET is_active = 0 WHERE id = ?", (world["mem1"],))
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_MY_PANELS))
    assert "غیرفعال" in bot.said(MEMBER)[0]


def test_support_shows_the_owner(world):
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_SUPPORT))
    assert f"tg://user?id={OWNER}" in bot.said(MEMBER)[0]
    world["rs"].db.upsert_user(OWNER, "rita_support", "Rita")
    run(bot.send(MEMBER, texts.BTN_RB_SUPPORT))
    assert "@rita_support" in bot.said(MEMBER)[-1]


def test_change_password_goes_through_the_panel_function(world, monkeypatch):
    from backend.bot import panel_client

    calls = []

    async def fake_change(**kwargs):
        calls.append(kwargs)
        return {}

    monkeypatch.setattr(panel_client, "change_password", fake_change)
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_PASSWORD))
    run(bot.send(MEMBER, "old-secret1"))
    run(bot.send(MEMBER, "short"))  # too weak: asked again
    assert calls == []
    run(bot.send(MEMBER, "newSecret123"))
    assert calls == [{
        "telegram_id": MEMBER, "current_password": "old-secret1", "new_password": "newSecret123",
        "username": "mem1",
    }]
    assert "تغییر کرد" in bot.said(MEMBER)[-1]


# ------------------------------------------------------------------ top-up: the numbers


def test_amount_parsing_and_limits():
    assert topups.parse_number("۲۰۰") == 200
    assert topups.parse_number("1,5") == 1.5
    assert topups.parse_number(" 12.5 ") == 12.5
    for bad in ("", "abc", "-5", "0", "1e3", "inf", "nan", "5 GB", "٫"):
        assert topups.parse_number(bad) is None, bad


def test_the_price_is_gb_times_price_less_the_code():
    row = {"price_per_gb": 1000}
    plain = topups.quote(row, 100)
    assert (plain.list_amount, plain.amount, plain.percent, plain.code) == (100_000, 100_000, 0, None)
    off = topups.quote(row, 100, {"code": "EID", "percent": 25})
    assert (off.list_amount, off.amount, off.percent, off.code) == (100_000, 75_000, 25, "EID")
    # halves round up, never to zero
    assert topups.quote({"price_per_gb": 3}, 1.5, {"code": "X", "percent": 50}).amount == 2
    assert topups.quote({"price_per_gb": 0.001}, 0.001, {"code": "X", "percent": 90}).amount == 1


def test_limits_fall_back_to_the_panel_settings(world):
    row = reseller.get_active(world["rita"])
    assert topups.limits(row) == (5, 500)
    reseller.update_settings(world["rita"], {"min_gb": None, "max_gb": None})
    row = reseller.get_active(world["rita"])
    from backend.bot.config import bot_config

    assert topups.limits(row) == (bot_config.min_gb, bot_config.max_gb)


# ------------------------------------------------------------------ top-up: the flow


def _start_topup(bot, gb="100", code=None):
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    run(bot.send(MEMBER, gb))
    run(bot.send(MEMBER, code or texts.BTN_RB_NO_CODE))


def test_topup_is_not_offered_until_card_and_price_are_set(world):
    reseller.update_settings(world["rita"], {"card_number": None})
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    assert "هنوز راه‌اندازی نشده" in bot.said(MEMBER)[0]
    reseller.update_settings(world["rita"], {"card_number": "6037997400000001", "price_per_gb": None})
    bot.clear()
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    assert "هنوز راه‌اندازی نشده" in bot.said(MEMBER)[0]


def test_amount_must_be_a_number_within_the_resellers_limits(world):
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    for text, expected in (("abc", "عدد معتبر"), ("2", "حداقل مقدار خرید 5"), ("501", "حداکثر مقدار خرید 500")):
        bot.clear()
        run(bot.send(MEMBER, text))
        assert expected in bot.said(MEMBER)[0], text
    bot.clear()
    run(bot.send(MEMBER, "۵۰"))  # Persian digits are fine
    assert "کد تخفیف" in bot.said(MEMBER)[0]


def test_a_code_discounts_the_price_and_the_card_is_shown(world):
    reseller.add_code(world["rita"], "EID", 25)
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    run(bot.send(MEMBER, "100"))
    run(bot.send(MEMBER, "nope"))
    assert "معتبر نیست" in bot.said(MEMBER)[-1]
    reseller.update_code(world["rita"], "EID", enabled=False)
    run(bot.send(MEMBER, "EID"))  # switched off: not valid either
    assert "معتبر نیست" in bot.said(MEMBER)[-1]
    reseller.update_code(world["rita"], "EID", enabled=True)
    bot.clear()
    run(bot.send(MEMBER, "eid"))
    said = bot.said(MEMBER)
    assert "75,000" in said[0] and "6037 9974 0000 0001" in said[0] and "Rita R" in said[0]
    assert "100,000" in said[0] and "25" in said[0]
    # the card arrives with its copy button
    sent = bot.sent(MEMBER)[0]
    assert sent.reply_markup.inline_keyboard[0][0].copy_text.text == "6037997400000001"


def test_another_resellers_code_is_not_valid_here(world):
    reseller.add_code(world["sam"], "SAMONLY", 50)
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    run(bot.send(MEMBER, "100"))
    run(bot.send(MEMBER, "SAMONLY"))
    assert "معتبر نیست" in bot.said(MEMBER)[-1]


def test_receipt_becomes_a_pending_row_and_goes_to_the_owner(world):
    bot = harness(world)
    _start_topup(bot)
    bot.clear()
    run(bot.photo(MEMBER, "RECEIPT-A"))
    rows = world["rs"].query("SELECT * FROM reseller_topups")
    assert len(rows) == 1
    row = rows[0]
    assert (row["reseller_id"], row["admin_id"], row["telegram_id"], row["gb"], row["amount"]) == (
        world["rita"], world["mem1"], MEMBER, 100.0, 100_000)
    assert (row["status"], row["file_id"], row["code"], row["reviewed_at"]) == ("pending", "RECEIPT-A", None, None)
    # nothing granted yet, the owner holds the receipt with both buttons
    assert world["rs"].one("SELECT traffic FROM admins WHERE id = ?", (world["mem1"],))["traffic"] == 10 * GB
    to_owner = bot.sent(OWNER)
    assert len(to_owner) == 1 and to_owner[0].photo == "RECEIPT-A"
    assert [d for _, d in bot.buttons(OWNER)] == [f"rbt_ok:{row['id']}", f"rbt_no:{row['id']}"]
    assert "ثبت شد" in bot.said(MEMBER)[0]


def test_a_non_photo_where_a_receipt_is_due_is_refused_and_menu_taps_still_work(world):
    bot = harness(world)
    _start_topup(bot)
    bot.clear()
    run(bot.send(MEMBER, "I paid, trust me"))
    assert "تصویر نیست" in bot.said(MEMBER)[0]
    run(bot.send(MEMBER, texts.BTN_RB_MY_PANELS))  # a menu tap leaves the flow
    assert "mem1" in bot.said(MEMBER)[-1]
    assert not world["rs"].query("SELECT * FROM reseller_topups")


def test_a_photo_with_no_request_open_is_not_filed(world):
    bot = harness(world)
    run(bot.photo(MEMBER))
    assert "درخواست شارژ بازی ندارید" in bot.said(MEMBER)[0]
    assert not world["rs"].query("SELECT * FROM reseller_topups")


def test_one_person_cannot_bury_the_queue(world):
    bot = harness(world)
    for _ in range(topups.MAX_PENDING_PER_PAYER):
        _start_topup(bot, "10")
        run(bot.photo(MEMBER))
    _start_topup(bot, "10")
    bot.clear()
    run(bot.photo(MEMBER))
    assert len(world["rs"].query("SELECT * FROM reseller_topups")) == topups.MAX_PENDING_PER_PAYER
    assert "رسید در انتظار" in bot.said(MEMBER)[0]


def test_two_receipts_at_once_are_filed_once(world):
    bot = harness(world)
    _start_topup(bot)

    async def both():
        await asyncio.gather(bot.photo(MEMBER, "R1"), bot.photo(MEMBER, "R2"))

    run(both())
    assert len(world["rs"].query("SELECT * FROM reseller_topups")) == 1


def _filed(world, bot, gb="100", code=None):
    _start_topup(bot, gb, code)
    run(bot.photo(MEMBER))
    return world["rs"].query("SELECT * FROM reseller_topups ORDER BY id DESC")[0]["id"]


def test_approve_grants_once_and_the_double_tap_does_nothing(world):
    reseller.add_code(world["rita"], "EID", 25)
    bot = harness(world)
    topup_id = _filed(world, bot, "100", "EID")
    rs = world["rs"]
    bot.clear()

    run(bot.tap(OWNER, f"rbt_ok:{topup_id}"))
    assert rs.one("SELECT traffic, initial_traffic FROM admins WHERE id = ?", (world["mem1"],)) == {
        "traffic": 110 * GB, "initial_traffic": 110 * GB}
    grants = rs.query("SELECT * FROM reseller_grants WHERE source = 'topup'")
    assert [(g["reseller_id"], g["admin_id"], g["bytes"], g["invoice_id"]) for g in grants] == [
        (world["rita"], world["mem1"], 100 * GB, reseller.PREPAID_COVERED)]
    row = rs.one("SELECT * FROM reseller_topups WHERE id = ?", (topup_id,))
    assert row["status"] == "approved" and row["reviewed_at"]
    assert rs.one("SELECT uses FROM reseller_codes WHERE code = 'EID'")["uses"] == 1
    assert "110.00" in bot.said(MEMBER)[0] and "تأیید شد" in bot.said(MEMBER)[0]

    bot.clear()
    run(bot.tap(OWNER, f"rbt_ok:{topup_id}"))  # the double tap
    run(bot.tap(OWNER, f"rbt_ok:{topup_id}"))
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (world["mem1"],))["traffic"] == 110 * GB
    assert len(rs.query("SELECT * FROM reseller_grants WHERE source = 'topup'")) == 1
    assert rs.one("SELECT uses FROM reseller_codes WHERE code = 'EID'")["uses"] == 1
    assert bot.said(MEMBER) == []
    assert all("قبلاً بررسی" in text for text, _ in bot.alerts())


def test_approving_at_the_same_moment_grants_once(world):
    bot = harness(world)
    topup_id = _filed(world, bot)

    async def both():
        await asyncio.gather(*(bot.tap(OWNER, f"rbt_ok:{topup_id}") for _ in range(4)))

    run(both())
    assert len(world["rs"].query("SELECT * FROM reseller_grants WHERE source = 'topup'")) == 1
    assert world["rs"].one("SELECT traffic FROM admins WHERE id = ?", (world["mem1"],))["traffic"] == 110 * GB


def test_the_approved_grant_is_paid_for_by_the_resellers_balance(world):
    """A prepaid reseller's own balance covers what they hand out: the grant is
    recorded for the audit and never invoiced to them."""
    bot = harness(world)
    _filed(world, bot, "40")
    topup_id = world["rs"].one("SELECT id FROM reseller_topups")["id"]
    before = world["rs"].one("SELECT traffic FROM admins WHERE id = ?", (world["rita"],))["traffic"]
    run(bot.tap(OWNER, f"rbt_ok:{topup_id}"))
    grant = world["rs"].one("SELECT * FROM reseller_grants WHERE source = 'topup'")
    assert grant["invoice_id"] == reseller.PREPAID_COVERED
    assert reseller.stats(world["rita"])["uninvoiced_grant_bytes"] == 0
    after = world["rs"].one("SELECT traffic FROM admins WHERE id = ?", (world["rita"],))["traffic"]
    assert before - after == 40 * GB


def test_reject_grants_nothing_tells_the_member_and_cannot_be_approved_later(world):
    bot = harness(world)
    topup_id = _filed(world, bot)
    bot.clear()
    run(bot.tap(OWNER, f"rbt_no:{topup_id}"))
    rs = world["rs"]
    assert rs.one("SELECT status FROM reseller_topups")["status"] == "rejected"
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (world["mem1"],))["traffic"] == 10 * GB
    assert not rs.query("SELECT * FROM reseller_grants WHERE source = 'topup'")
    assert "رد شد" in bot.said(MEMBER)[0]
    run(bot.tap(OWNER, f"rbt_ok:{topup_id}"))
    assert rs.one("SELECT status FROM reseller_topups")["status"] == "rejected"
    assert not rs.query("SELECT * FROM reseller_grants WHERE source = 'topup'")


def test_a_member_cannot_approve_their_own_receipt(world):
    bot = harness(world)
    topup_id = _filed(world, bot)
    run(bot.tap(MEMBER, f"rbt_ok:{topup_id}"))
    assert world["rs"].one("SELECT status FROM reseller_topups")["status"] == "pending"
    assert world["rs"].one("SELECT traffic FROM admins WHERE id = ?", (world["mem1"],))["traffic"] == 10 * GB


def test_approval_for_a_member_who_left_keeps_the_receipt_open(world):
    bot = harness(world)
    topup_id = _filed(world, bot)
    run(reseller.detach(world["rita"], world["mem1"]))
    bot.clear()
    run(bot.tap(OWNER, f"rbt_ok:{topup_id}"))
    assert world["rs"].one("SELECT status FROM reseller_topups")["status"] == "pending"
    assert not world["rs"].query("SELECT * FROM reseller_grants WHERE source = 'topup'")
    run(bot.tap(OWNER, f"rbt_no:{topup_id}"))
    assert world["rs"].one("SELECT status FROM reseller_topups")["status"] == "rejected"


def test_the_owner_sees_the_pending_receipts(world):
    bot = harness(world)
    first = _filed(world, bot, "10")
    second = _filed(world, bot, "20")
    run(bot.tap(OWNER, f"rbt_no:{first}"))
    bot.clear()
    run(bot.send(OWNER, texts.BTN_RB_RECEIPTS))
    assert [d for _, d in bot.buttons(OWNER)] == [f"rbt_ok:{second}", f"rbt_no:{second}"]
    bot.clear()
    run(bot.tap(OWNER, f"rbt_no:{second}"))
    run(bot.send(OWNER, texts.BTN_RB_RECEIPTS))
    assert "رسیدی در انتظار" in bot.said(OWNER)[-1]


def test_the_domain_approval_grants_once_even_without_the_bots_guard(world):
    bot = harness(world)
    topup_id = _filed(world, bot, "20")
    row, grant = topups.approve(world["rita"], topup_id)
    assert row["status"] == "approved" and grant["added_bytes"] == 20 * GB
    for _ in range(3):
        with pytest.raises(topups.TopupError) as refused:
            topups.approve(world["rita"], topup_id)
        assert refused.value.code == "already_reviewed"
    with pytest.raises(topups.TopupError):
        topups.reject(world["rita"], topup_id)  # closed rows stay closed
    assert world["rs"].one("SELECT traffic FROM admins WHERE id = ?", (world["mem1"],))["traffic"] == 30 * GB
    assert len(world["rs"].query("SELECT * FROM reseller_grants WHERE source = 'topup'")) == 1


def test_a_topup_of_another_reseller_is_not_found_by_id(world):
    sam_topup = world["rs"].execute(
        "INSERT INTO reseller_topups (reseller_id, admin_id, telegram_id, gb, amount, status, created_at) "
        "VALUES (?, ?, ?, 5, 100, 'pending', 'now')", (world["sam"], world["mem2"], OTHER_MEMBER)
    ).lastrowid
    assert topups.get(world["rita"], sam_topup) is None
    for action in (topups.approve, topups.reject):
        with pytest.raises(topups.TopupError) as refused:
            action(world["rita"], sam_topup)
        assert refused.value.code == "not_found"
    assert world["rs"].one("SELECT status FROM reseller_topups")["status"] == "pending"


def test_the_topup_table_and_its_index_exist_and_init_is_repeatable(world):
    world["rs"].db.init_db()
    world["rs"].db.init_db()
    columns = [r["name"] for r in world["rs"].query("PRAGMA table_info(reseller_topups)")]
    assert columns == ["id", "reseller_id", "admin_id", "telegram_id", "gb", "amount", "code",
                       "status", "file_id", "created_at", "reviewed_at"]


def test_the_reseller_bot_labels_are_in_the_main_menu_set_too():
    from backend.bot.nav import ALL_MENU_TEXTS

    assert set(keyboards.MEMBER_LABELS + keyboards.OWNER_LABELS) <= ALL_MENU_TEXTS


# ------------------------------------------------------------------ the owner cannot be turned on a stranger


def test_forged_callbacks_for_another_resellers_receipt_are_refused(world):
    sams = harness(world, "sam")
    reseller.update_settings(world["sam"], {"card_number": "6037997400000002", "price_per_gb": 500, "min_gb": 1})
    run(sams.send(OTHER_MEMBER, texts.BTN_RB_TOPUP))
    run(sams.send(OTHER_MEMBER, "50"))
    run(sams.send(OTHER_MEMBER, texts.BTN_RB_NO_CODE))
    run(sams.photo(OTHER_MEMBER))
    sams_topup = world["rs"].one("SELECT * FROM reseller_topups")
    assert sams_topup["reseller_id"] == world["sam"]

    ritas = harness(world)
    run(ritas.tap(OWNER, f"rbt_ok:{sams_topup['id']}"))
    run(ritas.tap(OWNER, f"rbt_no:{sams_topup['id']}"))
    after = world["rs"].one("SELECT * FROM reseller_topups WHERE id = ?", (sams_topup["id"],))
    assert after["status"] == "pending"
    assert world["rs"].one("SELECT traffic FROM admins WHERE id = ?", (world["mem2"],))["traffic"] == 20 * GB
    assert any("پیدا نشد" in text for text, _ in ritas.alerts())


def test_forged_member_ids_never_reach_another_resellers_admin(world, monkeypatch):
    calls = []

    async def spy(*args):
        calls.append(args)

    monkeypatch.setattr(reseller, "lock_member", spy)
    monkeypatch.setattr(reseller, "unlock_member", spy)
    bot = harness(world)
    foreign = world["mem2"]  # Sam's member
    for data in (f"rbm:{foreign}", f"rbm_lk:{foreign}", f"rbm_ul:{foreign}", f"rbm_en:{foreign}",
                 f"rbm_di:{foreign}", f"rbm_gr:{foreign}", "rbm:abc", "rbm:-1", f"rbm:{10**30}"):
        run(bot.tap(OWNER, data))
    assert calls == []
    assert world["rs"].one("SELECT is_active, traffic FROM admins WHERE id = ?", (foreign,)) == {
        "is_active": 1, "traffic": 20 * GB}
    assert all(shown for _, shown in bot.alerts() if _)  # every refusal is a visible alert

    # a typed grant after a forged start is refused too
    run(bot.send(OWNER, "10"))
    assert world["rs"].one("SELECT traffic FROM admins WHERE id = ?", (foreign,))["traffic"] == 20 * GB


def test_forged_panel_picks_cannot_name_someone_elses_panel(world):
    world["rs"].admin("mem1b", telegram_id=MEMBER)  # a second, but unattached, panel of the same person
    world["rs"].make_member(world["rita"], "mem1c", telegram_id=MEMBER)  # a second attached one
    bot = harness(world)
    run(bot.tap(MEMBER, f"rbp:topup:{world['mem2']}"))  # Sam's member
    run(bot.tap(MEMBER, "rbp:topup:abc"))
    run(bot.tap(MEMBER, f"rbp:nuke:{world['mem1']}"))
    assert bot.said(MEMBER) == []
    assert bot.alerts() and all(shown for _, shown in bot.alerts())
    run(bot.tap(MEMBER, f"rbp:topup:{world['mem1']}"))
    assert "mem1" in bot.said(MEMBER)[0]


def test_two_panels_ask_which_one(world):
    world["rs"].make_member(world["rita"], "mem1c", telegram_id=MEMBER)
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    assert sorted(label for label, _ in bot.buttons(MEMBER)) == ["▪️ mem1", "▪️ mem1c"]


def test_owner_buttons_do_nothing_for_a_member(world):
    bot = harness(world)
    for text in keyboards.OWNER_LABELS:
        run(bot.send(MEMBER, text))
    topup_id = _filed(world, bot)
    for data in (f"rbt_ok:{topup_id}", "rbq_ok:1", "rbc_add", "rbs:card_number", "rbo_t", f"rbm:{world['mem1']}"):
        run(bot.tap(MEMBER, data))
    assert world["rs"].one("SELECT status FROM reseller_topups")["status"] == "pending"
    assert reseller.list_codes(world["rita"]) == []


# ------------------------------------------------------------------ owner menu


def test_owner_lists_members_and_grants_gb(world):
    bot = harness(world)
    run(bot.send(OWNER, texts.BTN_RB_MEMBERS))
    assert ("mem1", f"rbm:{world['mem1']}") in bot.buttons(OWNER)
    run(bot.tap(OWNER, f"rbm:{world['mem1']}"))
    run(bot.tap(OWNER, f"rbm_gr:{world['mem1']}"))
    run(bot.send(OWNER, "abc"))
    run(bot.send(OWNER, "25"))
    rs = world["rs"]
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (world["mem1"],))["traffic"] == 35 * GB
    grant = rs.one("SELECT * FROM reseller_grants WHERE source = 'grant'")
    assert (grant["reseller_id"], grant["admin_id"], grant["bytes"]) == (world["rita"], world["mem1"], 25 * GB)
    assert "35.00" in bot.said(MEMBER)[-1]  # the member is told


def test_long_member_and_code_lists_are_paged(world):
    rs = world["rs"]
    for n in range(keyboards.PAGE_SIZE + 3):
        rs.make_member(world["rita"], f"extra{n:02d}", telegram_id=2000 + n)
        reseller.add_code(world["rita"], f"CODE{n:02d}", 10)
    bot = harness(world)
    run(bot.send(OWNER, texts.BTN_RB_MEMBERS))
    first = [d for _, d in bot.buttons(OWNER)]
    assert first.count("rbm_pg:1") == 1 and sum(1 for d in first if d.startswith("rbm:")) == keyboards.PAGE_SIZE
    bot.clear()
    run(bot.tap(OWNER, "rbm_pg:1"))
    second = [d for _, d in bot.buttons()]
    assert "rbm_pg:0" in second and any(d.startswith("rbm:") for d in second)
    run(bot.tap(OWNER, "rbm_pg:99"))  # past the end clamps to the last page
    run(bot.tap(OWNER, "rbm_pg:abc"))
    bot.clear()
    run(bot.send(OWNER, texts.BTN_RB_CODES))
    assert ("rbc_pg:1" in [d for _, d in bot.buttons(OWNER)])
    run(bot.tap(OWNER, "rbc_pg:1"))
    run(bot.tap(OWNER, "rbc:CODE00"))
    assert "CODE00" in bot.edits()[-1].text


def test_cancel_and_start_leave_any_flow(world):
    bot = harness(world)
    run(bot.send(MEMBER, texts.BTN_RB_TOPUP))
    run(bot.send(MEMBER, texts.BTN_CANCEL))
    run(bot.send(MEMBER, "100"))  # no longer an amount: it is just text
    assert "منوی زیر" in bot.said(MEMBER)[-1] and not world["rs"].query("SELECT * FROM reseller_topups")
    run(bot.tap(OWNER, "rbc_add"))
    run(bot.send(OWNER, "/start"))
    run(bot.send(OWNER, "SOMECODE"))  # not taken as a code name any more
    assert reseller.list_codes(world["rita"]) == []


def test_owner_disables_and_enables_a_member(world):
    bot = harness(world)
    run(bot.tap(OWNER, f"rbm_di:{world['mem1']}"))
    assert world["rs"].one("SELECT is_active FROM admins WHERE id = ?", (world["mem1"],))["is_active"] == 0
    run(bot.tap(OWNER, f"rbm_en:{world['mem1']}"))
    assert world["rs"].one("SELECT is_active FROM admins WHERE id = ?", (world["mem1"],))["is_active"] == 1


def test_owner_locks_and_unlocks_through_the_reseller_functions(world, monkeypatch):
    calls = []

    async def lock(reseller_id, member_id):
        calls.append(("lock", reseller_id, member_id))

    async def unlock(reseller_id, member_id):
        calls.append(("unlock", reseller_id, member_id))

    monkeypatch.setattr(reseller, "lock_member", lock)
    monkeypatch.setattr(reseller, "unlock_member", unlock)
    bot = harness(world)
    run(bot.tap(OWNER, f"rbm_lk:{world['mem1']}"))
    run(bot.tap(OWNER, f"rbm_ul:{world['mem1']}"))
    assert calls == [("lock", world["rita"], world["mem1"]), ("unlock", world["rita"], world["mem1"])]


def test_owner_manages_discount_codes(world):
    bot = harness(world)
    run(bot.send(OWNER, texts.BTN_RB_CODES))
    run(bot.tap(OWNER, "rbc_add"))
    run(bot.send(OWNER, "x"))  # too short
    run(bot.send(OWNER, "Eid-1404"))
    run(bot.send(OWNER, "95"))  # out of range
    run(bot.send(OWNER, "30"))
    assert reseller.list_codes(world["rita"]) == [
        {"code": "EID-1404", "percent": 30, "enabled": True, "uses": 0, "created_at": reseller.list_codes(world["rita"])[0]["created_at"]}]
    run(bot.tap(OWNER, "rbc_t:EID-1404"))
    assert reseller.list_codes(world["rita"])[0]["enabled"] is False
    run(bot.tap(OWNER, "rbc_t:EID-1404"))
    assert reseller.list_codes(world["rita"])[0]["enabled"] is True
    run(bot.tap(OWNER, "rbc_d:EID-1404"))
    assert reseller.list_codes(world["rita"]) == []


def test_owner_cannot_touch_another_resellers_code(world):
    reseller.add_code(world["sam"], "SAMCODE", 40)
    bot = harness(world)
    run(bot.tap(OWNER, "rbc_t:SAMCODE"))
    run(bot.tap(OWNER, "rbc_d:SAMCODE"))
    run(bot.tap(OWNER, "rbc:SAMCODE"))
    assert reseller.list_codes(world["sam"])[0]["enabled"] is True
    assert len(reseller.list_codes(world["sam"])) == 1


def test_owner_edits_the_settings_with_the_domain_validation(world):
    bot = harness(world)
    run(bot.send(OWNER, texts.BTN_RB_SETTINGS))
    assert "6037 9974 0000 0001" in bot.said(OWNER)[0]

    run(bot.tap(OWNER, "rbs:card_number"))
    run(bot.send(OWNER, "12"))  # refused, still asking
    assert reseller.get_settings(world["rita"])["card_number"] == "6037 9974 0000 0001"
    run(bot.send(OWNER, "۶۰۳۷ ۹۹۷۴ ۰۰۰۰ ۰۰۰۲"))
    assert reseller.get_settings(world["rita"])["card_number"] == "6037 9974 0000 0002"

    run(bot.tap(OWNER, "rbs:price_per_gb"))
    run(bot.send(OWNER, "2500"))
    run(bot.tap(OWNER, "rbs:min_gb"))
    run(bot.send(OWNER, "1000"))  # above max (500): the validation says no
    assert reseller.get_settings(world["rita"])["min_gb"] == 5
    run(bot.send(OWNER, "10"))
    run(bot.tap(OWNER, "rbs:max_gb"))
    run(bot.send(OWNER, "-"))  # back to the default
    run(bot.tap(OWNER, "rbs:card_holder"))
    run(bot.send(OWNER, "Rita Rezaei"))
    got = reseller.get_settings(world["rita"])
    assert (got["price_per_gb"], got["min_gb"], got["max_gb"], got["card_holder"]) == (2500, 10, None, "Rita Rezaei")


def test_an_unknown_setting_key_is_ignored(world):
    bot = harness(world)
    run(bot.tap(OWNER, "rbs:bot_token"))
    run(bot.send(OWNER, "stolen"))
    assert reseller.get_active(world["rita"])["bot_token"] == TOKEN


def test_owner_switches_the_inherited_occasions_on_and_off(world):
    bot = harness(world)
    run(bot.send(OWNER, texts.BTN_RB_OCCASION))
    first = bot.said(OWNER)[0]
    assert "آیا می‌خواهید مناسبت‌های تخفیفی روی پنل شما هم اعمال شود؟" in first and "خاموش" in first
    assert reseller.get_settings(world["rita"])["inherit_occasions"] is False
    run(bot.tap(OWNER, "rbo_t"))
    assert reseller.get_settings(world["rita"])["inherit_occasions"] is True
    run(bot.tap(OWNER, "rbo_t"))
    assert reseller.get_settings(world["rita"])["inherit_occasions"] is False
    # the old per-reseller length flow is gone: the one button is the switch
    assert {data for _, data in bot.buttons(OWNER)} == {"rbo_t"}


# ------------------------------------------------------------------ one bot's trouble stays its own


def test_state_is_per_bot(world):
    ritas, sams = harness(world), harness(world, "sam")
    run(ritas.send(MEMBER, texts.BTN_RB_TOPUP))
    run(ritas.send(MEMBER, "100"))
    # Sam's dispatcher knows nothing of Rita's half-finished flow
    assert ritas.dp.fsm.storage is not sams.dp.fsm.storage
    from backend.bot.reseller_bots.common import Guard

    assert Guard().receipts is not Guard().receipts


# ------------------------------------------------------------------ the runtime


class FakeBot:
    """Stands in for aiogram's Bot: it answers getMe/deleteWebhook and records."""

    def __init__(self, token, unauthorized=False):
        self.token = token
        self.unauthorized = unauthorized
        self.closed = False
        self.calls = []
        self.session = self
        self.sent = []

    async def close(self):
        self.closed = True

    async def get_me(self):
        self.calls.append("get_me")
        if self.unauthorized:
            raise TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")
        return object()

    async def delete_webhook(self, drop_pending_updates=False):
        self.calls.append(("delete_webhook", drop_pending_updates))

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))


@pytest.fixture()
def fakes(monkeypatch):
    """The runtime with a fake bot factory and a poller that just waits, and the
    main bot's sender replaced by a recorder."""
    bots: list[FakeBot] = []
    polled: list[FakeBot] = []
    told: list[tuple[int, str]] = []

    def factory(token):
        bot = FakeBot(token, unauthorized=token.startswith("0:"))
        bots.append(bot)
        return bot

    async def poller(bot, dp):
        polled.append(bot)
        await asyncio.Event().wait()

    async def main_send(chat_id, text, **kwargs):
        told.append((chat_id, text))
        return True

    from backend.bot import main_bot

    reseller_runtime.configure(bot_factory=factory, poller=poller)
    monkeypatch.setattr(main_bot, "send", main_send)
    monkeypatch.setattr(reseller_runtime, "RESTART_DELAY_MIN", 0.01)
    monkeypatch.setattr(reseller_runtime, "RESTART_DELAY_MAX", 0.02)
    reseller_runtime._instances.clear()
    yield SimpleBox(bots=bots, polled=polled, told=told)
    reseller_runtime.configure()
    reseller_runtime._instances.clear()


class SimpleBox:
    def __init__(self, **kw):
        self.__dict__.update(kw)


async def settle(times=5):
    for _ in range(times):
        await asyncio.sleep(0.01)


def test_apply_starts_restarts_and_stops(world, fakes):
    async def scenario():
        rid = world["rita"]
        assert not reseller_runtime.is_running(rid)
        await reseller_runtime.apply(rid)
        await settle()
        assert reseller_runtime.is_running(rid) and len(fakes.polled) == 1
        assert fakes.bots[0].token == TOKEN
        assert ("delete_webhook", False) in fakes.bots[0].calls  # queued updates are kept
        assert reseller_runtime.live_bot(rid) is fakes.bots[0]

        await reseller_runtime.apply(rid)  # unchanged: idempotent
        await settle()
        assert len(fakes.bots) == 1

        new_token = "111111111:NEWtokenNEWtokenNEWtokenNEWtoken12"
        reseller.set_bot(rid, new_token, "newbot")
        await reseller_runtime.apply(rid)
        await settle()
        assert reseller_runtime.is_running(rid) and fakes.bots[-1].token == new_token
        assert fakes.bots[0].closed  # the old client was closed, never left polling beside it
        assert len(fakes.polled) == 2

        reseller.set_bot(rid, None, None)
        await reseller_runtime.apply(rid)
        await settle()
        assert not reseller_runtime.is_running(rid) and reseller_runtime.live_bot(rid) is None
        assert fakes.bots[-1].closed
        await reseller_runtime.apply(rid)  # stopping twice is fine
        await reseller_runtime.stop_all()

    run(scenario())


def test_apply_stops_a_revoked_reseller_and_ignores_unknown_ids(world, fakes):
    async def scenario():
        await reseller_runtime.apply(world["rita"])
        await settle()
        assert reseller_runtime.is_running(world["rita"])
        await reseller.revoke(world["rita"])  # calls apply itself
        await settle()
        assert not reseller_runtime.is_running(world["rita"])
        await reseller_runtime.apply(424242)
        assert reseller_runtime.running_ids() == []
        await reseller_runtime.stop_all()

    run(scenario())


def test_two_quick_applies_start_one_bot(world, fakes):
    async def scenario():
        await asyncio.gather(*(reseller_runtime.apply(world["rita"]) for _ in range(5)))
        await settle()
        assert len(fakes.bots) == 1
        await reseller_runtime.stop_all()

    run(scenario())


def test_start_all_starts_only_the_enabled_ones_and_stop_all_ends_them(world, fakes):
    reseller.set_bot(world["sam"], None, None)

    async def scenario():
        await reseller_runtime.start_all()
        await settle()
        assert reseller_runtime.running_ids() == [world["rita"]]
        await reseller_runtime.stop_all()
        assert reseller_runtime.running_ids() == []
        assert all(bot.closed for bot in fakes.bots)

    run(scenario())


def test_start_all_with_no_resellers_does_nothing(rs, fakes):
    async def scenario():
        await reseller_runtime.start_all()
        assert fakes.bots == [] and reseller_runtime.running_ids() == []
        await reseller_runtime.stop_all()

    run(scenario())


def test_start_all_survives_a_broken_database(monkeypatch, fakes):
    def boom():
        raise RuntimeError("database is gone")

    monkeypatch.setattr(reseller, "list_resellers", boom)
    run(reseller_runtime.start_all())  # must not raise
    assert fakes.bots == []


def test_a_refused_token_switches_the_bot_off_and_tells_the_reseller_through_the_main_bot(world, fakes):
    bad = "0:BADtokenBADtokenBADtokenBADtokenBAD12"
    reseller.set_bot(world["rita"], bad, "ritabot")

    async def scenario():
        await reseller_runtime.apply(world["rita"])
        await settle(10)
        assert not reseller_runtime.is_running(world["rita"])
        await reseller_runtime.stop_all()

    run(scenario())
    row = reseller.get_active(world["rita"])
    assert row["bot_enabled"] == 0 and row["bot_token"] == bad
    assert len(fakes.bots) == 1  # not retried
    assert fakes.told and fakes.told[0][0] == OWNER and "@ritabot" in fakes.told[0][1]
    assert fakes.polled == []  # never got as far as polling
    # and a later apply leaves it off until a new token is saved
    run(reseller_runtime.apply(world["rita"]))
    assert fakes.bots[0].closed and len(fakes.bots) == 1


def test_a_token_that_is_not_even_a_token_is_refused_the_same_way(world, fakes, monkeypatch):
    from backend.bot.reseller_runtime import TokenRejected

    def factory(token):
        raise TokenRejected("Token is invalid!")

    reseller_runtime.configure(bot_factory=factory, poller=reseller_runtime._poller)

    async def scenario():
        await reseller_runtime.apply(world["rita"])
        await settle(10)
        await reseller_runtime.stop_all()

    run(scenario())
    assert reseller.get_active(world["rita"])["bot_enabled"] == 0
    assert fakes.told


def test_an_unauthorized_during_polling_stops_it_too(world, fakes):
    async def poller(bot, dp):
        raise reseller_runtime.TokenRejected("Unauthorized")

    reseller_runtime.configure(bot_factory=lambda token: FakeBot(token), poller=poller)

    async def scenario():
        await reseller_runtime.apply(world["rita"])
        await settle(10)
        await reseller_runtime.stop_all()

    run(scenario())
    assert reseller.get_active(world["rita"])["bot_enabled"] == 0
    assert fakes.told


def test_a_token_that_is_the_main_bots_or_already_running_is_not_started(world, fakes, monkeypatch):
    from backend.bot.config import bot_config

    async def scenario():
        monkeypatch.setattr(type(bot_config), "bot_token", property(lambda self: TOKEN))
        await reseller_runtime.apply(world["rita"])  # its token is the main bot's
        await settle()
        assert not reseller_runtime.is_running(world["rita"]) and fakes.bots == []
        monkeypatch.setattr(type(bot_config), "bot_token", property(lambda self: "1:main"))
        await reseller_runtime.apply(world["rita"])
        await settle()
        assert reseller_runtime.is_running(world["rita"])
        reseller.set_bot(world["sam"], TOKEN, "samsbot")  # the same token for someone else
        await reseller_runtime.apply(world["sam"])
        await settle()
        assert not reseller_runtime.is_running(world["sam"]) and len(fakes.bots) == 1
        await reseller_runtime.stop_all()

    run(scenario())


def test_starting_the_resellers_never_disturbs_the_main_bot(monkeypatch):
    from backend.bot import service

    async def broken():
        raise RuntimeError("the reseller table is on fire")

    async def scenario():
        monkeypatch.setattr(reseller_runtime, "start_all", broken)
        service._resellers_task = None
        service._start_reseller_bots()  # returns at once, raises nothing
        await asyncio.sleep(0.01)
        assert service._resellers_task.done()
        service._resellers_task.exception()  # retrieved: the failure stayed in its own task
        service._resellers_task = None

        called = []

        async def fine():
            called.append(1)

        monkeypatch.setattr(reseller_runtime, "start_all", fine)
        service._start_reseller_bots()
        await asyncio.sleep(0.01)
        assert called == [1]
        service._resellers_task = None

    run(scenario())


def test_stop_bot_stops_the_reseller_bots_too(world, fakes):
    from backend.bot import service

    async def scenario():
        await reseller_runtime.apply(world["rita"])
        await settle()
        assert reseller_runtime.is_running(world["rita"])
        await service.stop_bot()
        assert reseller_runtime.running_ids() == []

    run(scenario())


def test_a_late_failure_of_an_old_token_does_not_switch_off_its_replacement(world, fakes):
    assert reseller.disable_bot(world["rita"], "an-old-token") is False
    assert reseller.get_active(world["rita"])["bot_enabled"] == 1


def test_a_crash_is_retried_with_backoff_and_other_bots_are_untouched(world, fakes):
    attempts = {"rita": 0}

    async def poller(bot, dp):
        if bot.token == TOKEN:
            attempts["rita"] += 1
            if attempts["rita"] < 3:
                raise RuntimeError("boom")
        await asyncio.Event().wait()

    def factory(token):
        bot = FakeBot(token)
        fakes.bots.append(bot)
        return bot

    reseller_runtime.configure(bot_factory=factory, poller=poller)

    async def scenario():
        await reseller_runtime.apply(world["rita"])
        await reseller_runtime.apply(world["sam"])
        await settle(30)
        assert reseller_runtime.running_ids() == sorted([world["rita"], world["sam"]])
        assert attempts["rita"] == 3  # failed twice, then stayed up
        await reseller_runtime.stop_all()

    run(scenario())
    assert reseller.get_active(world["rita"])["bot_enabled"] == 1


def test_a_network_failure_before_polling_is_retried_not_disabled(world, fakes):
    tries = []

    def factory(token):
        tries.append(token)
        bot = FakeBot(token)
        if len(tries) < 3:
            async def down():
                raise ConnectionError("no route to Telegram")

            bot.get_me = down
        return bot

    reseller_runtime.configure(bot_factory=factory, poller=lambda b, d: asyncio.Event().wait())

    async def scenario():
        await reseller_runtime.apply(world["rita"])
        await settle(30)
        assert reseller_runtime.is_running(world["rita"])
        await reseller_runtime.stop_all()

    run(scenario())
    assert len(tries) >= 3
    assert reseller.get_active(world["rita"])["bot_enabled"] == 1
    assert fakes.told == []


def test_notify_prefers_the_live_reseller_bot_and_falls_back_to_the_main_bot(world, fakes):
    async def scenario():
        sent = await reseller_runtime.notify(world["rita"], 77, "hello", fallback_text="via main")
        assert sent == "main" and fakes.told == [(77, "via main")]
        await reseller_runtime.apply(world["rita"])
        await settle()
        sent = await reseller_runtime.notify(world["rita"], 77, "hello")
        assert sent == "reseller" and fakes.bots[0].sent == [(77, "hello")]
        await reseller_runtime.stop_all()

    run(scenario())


def test_the_real_poller_ends_on_a_401_instead_of_hammering_telegram(world):
    """The default poller notices an Unauthorized that aiogram itself would
    retry forever."""

    from tests.reseller_bot_support import MockedSession
    from aiogram import Bot

    session = MockedSession()
    session.fail[type(GetMe())] = TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")
    bot = Bot(TOKEN, session=session)

    class Polling:
        async def start_polling(self, bot, **kwargs):
            assert kwargs["handle_signals"] is False
            await bot.get_me()  # what aiogram's loop would do, forever
            await asyncio.sleep(3600)

    async def scenario():
        with pytest.raises(reseller_runtime.TokenRejected):
            await asyncio.wait_for(reseller_runtime._default_poller(bot, Polling()), 2)

    run(scenario())


def test_the_real_aiogram_polling_loop_serves_updates_and_ends_on_a_401(world):
    """aiogram's own `start_polling` against a scripted session: an update is
    dispatched to the real handlers, and the later 401 (which aiogram alone would
    retry for ever) ends the poll with TokenRejected."""
    from datetime import datetime

    from aiogram import Bot
    from aiogram.methods import GetUpdates
    from aiogram.types import Chat, Message, Update, User

    from tests.reseller_bot_support import MockedSession

    class Scripted(MockedSession):
        def __init__(self):
            super().__init__()
            self.polls = 0

        async def make_request(self, bot, method, timeout=None):
            if isinstance(method, GetUpdates):
                self.polls += 1
                if self.polls == 1:
                    user = User(id=MEMBER, is_bot=False, first_name="Mem")
                    from aiogram.types import MessageEntity

                    message = Message(
                        message_id=5, date=datetime.now(), chat=Chat(id=MEMBER, type="private"), from_user=user,
                        text="/start", entities=[MessageEntity(type="bot_command", offset=0, length=6)],
                    )
                    return [Update(update_id=1, message=message)]
                raise TelegramUnauthorizedError(method=method, message="Unauthorized")
            return await super().make_request(bot, method, timeout)

    session = Scripted()
    bot = Bot(TOKEN, session=session)

    async def scenario():
        with pytest.raises(reseller_runtime.TokenRejected):
            await asyncio.wait_for(reseller_runtime._default_poller(bot, build_dispatcher(world["rita"])), 10)

    run(scenario())
    welcomes = [c.text for c in session.calls if getattr(c, "chat_id", None) == MEMBER and getattr(c, "text", None)]
    assert welcomes and "Rita VPN" in welcomes[0]


def test_short_topup_stays_pending_and_can_be_approved_after_refill(world):
    bot = harness(world)
    rs = world["rs"]
    topup_id = _filed(world, bot, "40")
    rs.execute("UPDATE admins SET traffic = ? WHERE id = ?", (35 * GB, world["rita"]))
    run(bot.tap(OWNER, f"rbt_ok:{topup_id}"))
    assert any("5.00" in message for message, _ in bot.alerts())
    assert rs.one("SELECT status FROM reseller_topups WHERE id = ?", (topup_id,))["status"] == "pending"
    assert not rs.query("SELECT * FROM reseller_grants")
    rs.execute("UPDATE admins SET traffic = ? WHERE id = ?", (40 * GB, world["rita"]))
    run(bot.tap(OWNER, f"rbt_ok:{topup_id}"))
    assert rs.one("SELECT status FROM reseller_topups WHERE id = ?", (topup_id,))["status"] == "approved"
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (world["rita"],))["traffic"] == 0
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (world["mem1"],))["traffic"] == 50 * GB
