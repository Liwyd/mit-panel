"""«درخواست ربات فروش» in two stages.

A member's request goes to their reseller first and only an approved one
reaches the superadmin; a buyer who is nobody's member is unchanged. Covered
from the three doors (the reseller's bot, the main bot, the reseller web API)
with nothing real behind any of them.
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.auth.auth import create_access_token
from backend.bot import bot_requests, db, main_bot, reseller, reseller_runtime, texts
from backend.bot.config import bot_config
from backend.bot.routers import bot_provision
from backend.config import config
from tests.reseller_bot_support import TOKEN, Harness

GB = 1024**3
P = f"/{config.URLPATH}"
SUPER = 1451599691
OWNER = 500
MEMBER = 11
BUYER = 7000000099
OTHER_OWNER = 600
OTHER_MEMBER = 12


def run(coro):
    return asyncio.run(coro)


class FakeMainBot:
    """What the main bot would have said, per chat."""

    def __init__(self):
        self.sent: list[tuple[int, str, object]] = []
        self.session = self

    async def close(self):
        pass

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append((int(chat_id), text, reply_markup))


@pytest.fixture()
def world(rs, monkeypatch):
    monkeypatch.setattr(type(bot_config), "superadmin_id_list", property(lambda self: [SUPER]))
    main = FakeMainBot()
    monkeypatch.setattr(main_bot, "_new_bot", lambda token: main)
    monkeypatch.setattr(type(bot_config), "bot_token", property(lambda self: "1:main-bot-token"))
    rita = rs.make_reseller("rita", telegram_id=OWNER, bot_token=TOKEN, bot_username="ritabot")
    sam = rs.make_reseller(
        "sam", telegram_id=OTHER_OWNER, bot_token="987654321:ZYXwvuTSRqponMLKjihGFEdcba_9876543210",
        bot_username="sambot",
    )
    rs.make_member(rita, "mem1", telegram_id=MEMBER)
    rs.make_member(sam, "mem2", telegram_id=OTHER_MEMBER)
    return SimpleNamespace(rs=rs, rita=rita, sam=sam, main=main)


def requests(world):
    return world.rs.query("SELECT * FROM bot_requests ORDER BY id")


def to_superadmin(world):
    return [text for chat, text, _ in world.main.sent if chat == SUPER]


# ------------------------------------------------------------------ schema


def test_the_new_columns_default_old_rows_to_the_superadmin_stage(ledger):
    # A database from before the two stages: the old table, a row in it.
    with ledger._connect() as conn:
        conn.execute("DROP TABLE bot_requests")
        conn.execute(
            "CREATE TABLE bot_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL, "
            "username TEXT, admin_id INTEGER, status TEXT NOT NULL DEFAULT 'pending', reject_reason TEXT, "
            "created_at TEXT NOT NULL DEFAULT (datetime('now')), reviewed_at TEXT, reviewed_by INTEGER)"
        )
        conn.execute("INSERT INTO bot_requests (telegram_id, username) VALUES (5, 'old')")
    ledger.init_db()
    ledger.init_db()  # idempotent
    row = ledger.get_bot_request(1)
    assert row["stage"] == "superadmin" and row["reseller_id"] is None
    assert [r["id"] for r in ledger.list_pending_bot_requests()] == [1]
    assert ledger.list_pending_bot_requests("reseller") == []


# ------------------------------------------------------------------ from the reseller's bot


def test_a_members_request_goes_to_their_reseller_and_not_to_the_superadmin(world):
    bot = Harness(world.rita)
    run(bot.send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    [row] = requests(world)
    assert (row["telegram_id"], row["stage"], row["reseller_id"], row["status"]) == (
        MEMBER, "reseller", world.rita, "pending")
    # the reseller is told in their own bot, with the two buttons
    to_owner = bot.sent(OWNER)
    assert len(to_owner) == 1 and str(MEMBER) in to_owner[0].text
    assert [d for _, d in bot.buttons(OWNER)] == [f"rbq_ok:{row['id']}", f"rbq_no:{row['id']}"]
    assert "برای مدیر" in bot.said(MEMBER)[0]
    assert world.main.sent == []  # nobody at the main bot hears of it yet
    assert db.list_pending_bot_requests() == []  # the superadmin's list does not show it

    bot.clear()
    run(bot.send(MEMBER, texts.BTN_RB_REQUEST_BOT))  # one open request at a time
    assert len(requests(world)) == 1 and "درخواست ربات باز دارید" in bot.said(MEMBER)[0]


def test_the_superadmin_cannot_open_a_request_that_still_waits_for_the_reseller(world, monkeypatch):
    run(Harness(world.rita).send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    [row] = requests(world)
    started = []

    async def ask_token(*args, **kwargs):
        started.append(kwargs.get("request_id"))

    monkeypatch.setattr(bot_provision, "_is_superadmin", lambda user_id: True)
    monkeypatch.setattr(bot_provision, "ask_token", ask_token)
    call = FakeCall(f"bot_req:{row['id']}")
    run(bot_provision.open_bot_request(call, None))
    assert started == [] and call.answered == [(texts.NO_BOT_REQUEST, True)]


def test_approving_passes_it_on_and_tells_the_superadmin_exactly_as_for_an_ordinary_request(world, monkeypatch):
    bot = Harness(world.rita)
    run(bot.send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    [row] = requests(world)
    bot.clear()

    run(bot.tap(OWNER, f"rbq_ok:{row['id']}"))
    moved = db.get_bot_request(row["id"])
    assert (moved["stage"], moved["status"], moved["reseller_id"]) == ("superadmin", "pending", world.rita)
    [notice] = to_superadmin(world)
    assert notice == texts.BOT_REQUEST_REVIEW.format(name=f"u{MEMBER}", telegram_id=MEMBER)
    assert "تأیید شد" in bot.said(MEMBER)[0]  # the member hears it moved on

    # now it is in the superadmin's list and opens like any other
    assert [r["id"] for r in db.list_pending_bot_requests()] == [row["id"]]
    started = []

    async def ask_token(*args, **kwargs):
        started.append(kwargs.get("request_id"))

    monkeypatch.setattr(bot_provision, "_is_superadmin", lambda user_id: True)
    monkeypatch.setattr(bot_provision, "ask_token", ask_token)
    run(bot_provision.open_bot_request(FakeCall(f"bot_req:{row['id']}"), None))
    assert started == [row["id"]]

    bot.clear()
    run(bot.tap(OWNER, f"rbq_ok:{row['id']}"))  # a second tap tells no one again
    run(bot.tap(OWNER, f"rbq_no:{row['id']}"))  # and a late reject cannot undo it
    assert len(to_superadmin(world)) == 1
    assert db.get_bot_request(row["id"])["status"] == "pending"
    assert bot.said(MEMBER) == []


def test_rejecting_closes_it_tells_the_member_and_never_reaches_the_superadmin(world):
    bot = Harness(world.rita)
    run(bot.send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    [row] = requests(world)
    bot.clear()
    run(bot.tap(OWNER, f"rbq_no:{row['id']}"))
    closed = db.get_bot_request(row["id"])
    assert (closed["status"], closed["stage"], closed["reviewed_by"]) == ("rejected", "reseller", OWNER)
    assert "رد شد" in bot.said(MEMBER)[0]
    assert world.main.sent == [] and db.list_pending_bot_requests() == []
    run(bot.tap(OWNER, f"rbq_ok:{row['id']}"))  # too late to approve
    assert db.get_bot_request(row["id"])["status"] == "rejected" and world.main.sent == []
    # and the member may ask again
    run(bot.send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    assert len(requests(world)) == 2


def test_the_owner_lists_the_waiting_requests(world):
    bot = Harness(world.rita)
    run(bot.send(OWNER, texts.BTN_RB_BOT_REQUESTS))
    assert "درخواست رباتی در انتظار نیست" in bot.said(OWNER)[0]
    run(bot.send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    [row] = requests(world)
    bot.clear()
    run(bot.send(OWNER, texts.BTN_RB_BOT_REQUESTS))
    assert [d for _, d in bot.buttons(OWNER)] == [f"rbq_ok:{row['id']}", f"rbq_no:{row['id']}"]


def test_a_reseller_cannot_decide_another_resellers_request(world):
    run(Harness(world.sam).send(OTHER_MEMBER, texts.BTN_RB_REQUEST_BOT))
    [row] = requests(world)
    assert row["reseller_id"] == world.sam
    ritas = Harness(world.rita)
    run(ritas.tap(OWNER, f"rbq_ok:{row['id']}"))
    run(ritas.tap(OWNER, f"rbq_no:{row['id']}"))
    for data in ("rbq_ok:abc", "rbq_no:-3", f"rbq_ok:{10**30}"):
        run(ritas.tap(OWNER, data))
    after = db.get_bot_request(row["id"])
    assert (after["stage"], after["status"]) == ("reseller", "pending") and world.main.sent == []
    assert run(bot_requests.approve(world.rita, row["id"])) is False
    assert run(bot_requests.reject(world.rita, row["id"])) is False


def test_a_member_cannot_decide_their_own_request(world):
    bot = Harness(world.rita)
    run(bot.send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    [row] = requests(world)
    run(bot.tap(MEMBER, f"rbq_ok:{row['id']}"))
    assert db.get_bot_request(row["id"])["stage"] == "reseller" and world.main.sent == []


# ------------------------------------------------------------------ from the main bot


class FakeMessage:
    def __init__(self, user_id, username="buyer", full_name="Some Buyer"):
        self.from_user = SimpleNamespace(id=user_id, username=username, full_name=full_name)
        self.bot = FakeMainBot()
        self.answers: list[str] = []

    async def answer(self, text, reply_markup=None, **kw):
        self.answers.append(text)


class FakeCall:
    def __init__(self, data):
        self.data = data
        self.from_user = SimpleNamespace(id=SUPER)
        self.message = FakeMessage(SUPER)
        self.answered: list[tuple[str, bool]] = []

    async def answer(self, text=None, show_alert=False, **kw):
        self.answered.append((text or "", show_alert))


def test_a_buyer_who_is_nobodys_member_is_unchanged(world):
    message = FakeMessage(BUYER)
    run(bot_provision.request_bot(message))
    [row] = requests(world)
    assert (row["stage"], row["reseller_id"], row["status"]) == ("superadmin", None, "pending")
    assert message.answers == [texts.BOT_REQUEST_RECEIVED]
    # the superadmins are told with the very same text as before
    assert message.bot.sent == [(SUPER, texts.BOT_REQUEST_REVIEW.format(name="Some Buyer", telegram_id=BUYER), None)]
    assert [r["id"] for r in db.list_pending_bot_requests()] == [row["id"]]
    run(bot_provision.request_bot(message))  # still one at a time
    assert len(requests(world)) == 1 and message.answers[-1] == texts.BOT_REQUEST_PENDING


def test_a_member_asking_in_the_main_bot_is_sent_to_their_reseller(world):
    message = FakeMessage(MEMBER, username="memberuser", full_name="Mem Ber")
    run(bot_provision.request_bot(message))
    [row] = requests(world)
    assert (row["stage"], row["reseller_id"]) == ("reseller", world.rita)
    assert "Rita" in message.answers[0] or "rita" in message.answers[0]
    # no reseller bot is running here, so the main bot carries the notice, without buttons
    [(chat, text, markup)] = message.bot.sent
    assert chat == OWNER and str(MEMBER) in text and markup is None
    assert texts.RB_BOTREQ_VIA_PANEL.strip() in text
    assert SUPER not in [c for c, _, _ in message.bot.sent] and db.list_pending_bot_requests() == []


def test_with_the_reseller_bot_running_the_notice_goes_through_it_with_buttons(world, monkeypatch):
    live = FakeMainBot()  # stands in for the reseller's own bot
    monkeypatch.setattr(reseller_runtime, "live_bot", lambda reseller_id: live if reseller_id == world.rita else None)
    message = FakeMessage(MEMBER)
    run(bot_provision.request_bot(message))
    [row] = requests(world)
    assert message.bot.sent == []
    [(chat, text, markup)] = live.sent
    assert chat == OWNER and markup is not None
    assert [b.callback_data for r in markup.inline_keyboard for b in r] == [f"rbq_ok:{row['id']}", f"rbq_no:{row['id']}"]


def test_the_main_bot_falls_back_to_the_superadmin_if_the_member_lookup_breaks(world, monkeypatch):
    def broken(telegram_id):
        raise RuntimeError("lookup failed")

    monkeypatch.setattr(reseller, "reseller_of_telegram", broken)
    message = FakeMessage(MEMBER)
    run(bot_provision.request_bot(message))
    [row] = requests(world)
    assert row["stage"] == "superadmin" and [c for c, _, _ in message.bot.sent] == [SUPER]


def test_a_reseller_asking_for_themselves_is_an_ordinary_request(world):
    message = FakeMessage(OWNER)
    run(bot_provision.request_bot(message))
    [row] = requests(world)
    assert row["stage"] == "superadmin" and [c for c, _, _ in message.bot.sent] == [SUPER]


def test_a_detached_member_asks_the_superadmin_again(world):
    run(reseller.detach(world.rita, world.rs.one("SELECT admin_id FROM reseller_members")["admin_id"]))
    message = FakeMessage(MEMBER)
    run(bot_provision.request_bot(message))
    assert requests(world)[0]["stage"] == "superadmin"


# ------------------------------------------------------------------ the web API


@pytest.fixture()
def client(world):
    yield TestClient(app, raise_server_exceptions=False)


def auth(username, role="admin"):
    return {"Authorization": "Bearer " + create_access_token({"sub": username, "role": role, "panel": "p1"})}


def test_the_api_lists_only_this_resellers_waiting_requests(client, world):
    run(Harness(world.rita).send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    run(Harness(world.sam).send(OTHER_MEMBER, texts.BTN_RB_REQUEST_BOT))
    db.create_bot_request(BUYER, "buyer")  # an ordinary one, never theirs
    body = client.get(f"{P}/reseller/bot-requests", headers=auth("rita")).json()
    assert body["success"] is True
    [item] = body["data"]
    assert item["telegram_id"] == MEMBER and item["members"] == ["mem1"] and item["id"]
    assert {i["telegram_id"] for i in client.get(f"{P}/reseller/bot-requests", headers=auth("sam")).json()["data"]} == {OTHER_MEMBER}
    assert client.get(f"{P}/reseller/bot-requests", headers=auth("mem1")).status_code == 403
    assert client.get(f"{P}/reseller/bot-requests", headers=auth("root", "superadmin")).status_code == 403
    assert client.get(f"{P}/reseller/bot-requests").status_code == 401


def test_the_api_approves_and_rejects_and_is_scoped(client, world):
    run(Harness(world.rita).send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    [mine] = requests(world)
    other = db.create_bot_request(OTHER_MEMBER, "x", stage="reseller", reseller_id=world.sam)
    ordinary = db.create_bot_request(BUYER, "buyer")
    headers = auth("rita")

    for foreign in (other, ordinary, 9999, 10**30):
        for verb in ("approve", "reject"):
            assert client.post(f"{P}/reseller/bot-requests/{foreign}/{verb}", headers=headers).status_code in (404, 422), foreign
    assert db.get_bot_request(other)["stage"] == "reseller" and db.get_bot_request(other)["status"] == "pending"
    assert db.get_bot_request(ordinary)["stage"] == "superadmin"
    assert world.main.sent == [] or all(chat == OWNER for chat, _, _ in world.main.sent)
    assert to_superadmin(world) == []

    assert client.post(f"{P}/reseller/bot-requests/{mine['id']}/approve", headers=auth("mem1")).status_code == 403
    done = client.post(f"{P}/reseller/bot-requests/{mine['id']}/approve", headers=headers)
    assert done.status_code == 200 and done.json()["success"] is True
    assert db.get_bot_request(mine["id"])["stage"] == "superadmin"
    assert len(to_superadmin(world)) == 1
    assert client.post(f"{P}/reseller/bot-requests/{mine['id']}/approve", headers=headers).status_code == 404
    assert client.post(f"{P}/reseller/bot-requests/{mine['id']}/reject", headers=headers).status_code == 404
    assert len(to_superadmin(world)) == 1  # once

    # reject through the API
    second = db.create_bot_request(MEMBER, "again", stage="reseller", reseller_id=world.rita)
    rejected = client.post(f"{P}/reseller/bot-requests/{second}/reject", headers=headers)
    assert rejected.status_code == 200
    assert db.get_bot_request(second)["status"] == "rejected" and len(to_superadmin(world)) == 1
    assert any(chat == MEMBER and texts.RB_BOTREQ_REJECTED in text for chat, text, _ in world.main.sent)


def test_a_revoked_reseller_can_no_longer_decide(client, world):
    run(Harness(world.rita).send(MEMBER, texts.BTN_RB_REQUEST_BOT))
    [mine] = requests(world)
    run(reseller.revoke(world.rita))
    assert client.post(f"{P}/reseller/bot-requests/{mine['id']}/approve", headers=auth("rita")).status_code == 403
