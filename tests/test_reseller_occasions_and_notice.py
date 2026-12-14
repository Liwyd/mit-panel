"""A reseller opts in to the main panel's occasions with one switch, and the
superadmins hear about every member a reseller creates."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.auth.auth import create_access_token
from backend.bot import black_friday, main_bot, panel_client, reseller, texts
from backend.bot.config import bot_config
from backend.bot.reseller import ResellerError
from backend.config import config
from backend.utils import settings_store

P = f"/{config.URLPATH}"


def token(username):
    return {"Authorization": "Bearer " + create_access_token({"sub": username, "role": "admin", "panel": "p1"})}


def main_occasion(on: bool, days: float = 3):
    end = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
    settings_store.update_settings({"black_friday_enabled": on, "black_friday_ends_at": end})
    return settings_store.black_friday_state()


@pytest.fixture()
def boss(rs):
    return rs.make_reseller("boss", telegram_id=900)


# ------------------------------------------------------------------ what members are shown


def test_without_the_switch_members_see_no_occasion_even_while_the_main_one_runs(rs, boss):
    main_occasion(True)
    row = reseller.get_active(boss)
    assert reseller.get_settings(boss)["inherit_occasions"] is False
    assert reseller.branding_of(row)["bf"] == {"enabled": False, "ends_at": None}
    rs.make_member(boss, "mine")
    assert reseller.branding_for_admin("mine")["bf"] == {"enabled": False, "ends_at": None}
    assert reseller.dashboard_context(rs.one("SELECT id FROM admins WHERE username = 'mine'")["id"])["branding"]["bf"]["enabled"] is False
    assert reseller.branding_for_slug("boss")["bf"]["enabled"] is False


def test_with_the_switch_members_see_exactly_what_the_main_panel_shows(rs, boss):
    state = main_occasion(True)
    reseller.update_settings(boss, {"inherit_occasions": True})
    assert reseller.get_settings(boss)["inherit_occasions"] is True
    assert reseller.branding_for_slug("boss")["bf"] == {"enabled": True, "ends_at": state["ends_at"]}
    assert reseller.branding_of(reseller.get_active(boss))["bf"] == {"enabled": True, "ends_at": state["ends_at"]}
    # the main occasion ends or is switched off: so does theirs
    state = main_occasion(False)
    assert reseller.branding_for_slug("boss")["bf"] == {"enabled": False, "ends_at": state["ends_at"]}
    state = main_occasion(True, days=-1)  # switched on but already over
    assert reseller.branding_for_slug("boss")["bf"]["enabled"] is False


def test_the_old_per_reseller_occasion_is_no_longer_read(rs, boss):
    end = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    rs.execute("UPDATE resellers SET bf_enabled = 1, bf_ends_at = ? WHERE admin_id = ?", (end, boss))
    assert reseller.branding_of(reseller.get_active(boss))["bf"] == {"enabled": False, "ends_at": None}


def test_the_switch_is_saved_through_the_settings_api(rs, boss):
    client = TestClient(app, raise_server_exceptions=False)
    state = main_occasion(True)
    me = client.get(f"{P}/reseller/me", headers=token("boss")).json()["data"]
    assert me["settings"]["inherit_occasions"] is False
    assert me["settings"]["main_occasion"] == {"active": True, "ends_at": state["ends_at"]}
    saved = client.put(f"{P}/reseller/settings", json={"inherit_occasions": True}, headers=token("boss"))
    assert saved.status_code == 200
    body = saved.json()["data"]
    assert body["settings"]["inherit_occasions"] is True and body["branding"]["bf"]["enabled"] is True
    assert client.put(f"{P}/reseller/settings", json={"inherit_occasions": "maybe"}, headers=token("boss")).status_code == 422
    assert reseller.get_settings(boss)["inherit_occasions"] is True
    # other settings leave it alone
    client.put(f"{P}/reseller/settings", json={"theme": "blue"}, headers=token("boss"))
    assert reseller.get_settings(boss)["inherit_occasions"] is True
    with pytest.raises(ResellerError):
        reseller.update_settings(boss, {"inherit_occasions": 1})


def test_the_column_is_added_to_an_existing_database_without_losing_rows(ledger, rs):
    boss = rs.make_reseller("boss")
    with ledger._connect() as conn:
        conn.execute("ALTER TABLE resellers DROP COLUMN inherit_occasions")
    ledger.init_db()
    ledger.init_db()
    assert reseller.get_settings(boss)["inherit_occasions"] is False


# ------------------------------------------------------------------ the discount


def set_price(rs, value):
    rs.db.set_setting("price_per_gb", str(value))


def test_the_discount_is_the_events_price_against_the_normal_one(rs, boss):
    reseller.update_settings(boss, {"inherit_occasions": True})
    row = lambda: reseller.get_active(boss)  # noqa: E731
    main_occasion(True)
    assert black_friday.BF_PRICE_PER_GB == 2400
    set_price(rs, 4000)
    assert reseller.occasion_discount_percent(row()) == 40
    set_price(rs, 3000)
    assert reseller.occasion_discount_percent(row()) == 20
    set_price(rs, 2400)  # no cheaper than usual: nothing to give
    assert reseller.occasion_discount_percent(row()) == 0
    set_price(rs, 1000)  # the event price is dearer than the normal one: never negative
    assert reseller.occasion_discount_percent(row()) == 0
    set_price(rs, 10**7)  # clamped
    assert reseller.occasion_discount_percent(row()) == 90


def test_the_discount_is_zero_unless_inherited_and_running_and_priced(rs, boss):
    set_price(rs, 4000)
    main_occasion(True)
    assert reseller.occasion_discount_percent(reseller.get_active(boss)) == 0  # not opted in
    reseller.update_settings(boss, {"inherit_occasions": True})
    assert reseller.occasion_discount_percent(reseller.get_active(boss)) == 40
    main_occasion(False)
    assert reseller.occasion_discount_percent(reseller.get_active(boss)) == 0  # no occasion now
    main_occasion(True)
    for value in ("", "0", "abc", "-5"):
        rs.db.set_setting("price_per_gb", value)
        assert reseller.occasion_discount_percent(reseller.get_active(boss)) == 0, value


# ------------------------------------------------------------------ the credentials notice


@pytest.fixture()
def creation(rs, monkeypatch):
    """A reseller whose panel creates admins instantly, and the main bot's send recorded."""
    boss = rs.make_reseller("boss", telegram_id=900)
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(main_bot, "send", sent)
    monkeypatch.setattr(type(bot_config), "superadmin_id_list", property(lambda self: [111, 222]))

    async def fake_create_admin(*, username, password, panel, traffic_gb, expiry_days=None, telegram_id=None):
        rs.admin(username, panel=panel)

    monkeypatch.setattr(panel_client, "create_admin", fake_create_admin)
    return {"id": boss, "sent": sent, "env": rs}


def create(boss_id, **kwargs):
    async def go():
        member = await reseller.create_member(
            boss_id, username=kwargs.get("username", "newmember"), password=kwargs.get("password", "Passw0rd!x"),
            panel="p1", gb=kwargs.get("gb", 25),
        )
        await asyncio.gather(*reseller._notice_tasks)  # the notice runs in its own task
        return member

    return asyncio.run(go())


def test_every_superadmin_gets_the_new_logins_once(creation):
    member = create(creation["id"], username="new_member", password="Passw0rd!x", gb=25)
    assert member["username"] == "new_member"
    calls = creation["sent"].await_args_list
    assert [c.args[0] for c in calls] == [111, 222]
    text = calls[0].args[1]
    assert text == texts.RESELLER_MEMBER_CREATED_NOTICE.format(
        reseller="boss", username="new_member", password="Passw0rd!x", panel="p1", gb="25",
    )
    assert "<code>new_member</code>" in text and "<code>Passw0rd!x</code>" in text and "25 گیگابایت" in text
    assert calls[1].args[1] == text


def test_the_notice_escapes_what_it_carries(creation, monkeypatch):
    env = creation["env"]
    env.panel("p<1>")
    odd = env.make_reseller("b&o<ss", panels=["p<1>"], panel="p<1>")

    async def go():
        await reseller.create_member(odd, username="new_member", password="Pass<w0rd>&x", panel="p<1>", gb=1.5)
        await asyncio.gather(*reseller._notice_tasks)

    asyncio.run(go())
    text = creation["sent"].await_args_list[0].args[1]
    assert "نماینده‌ی b&amp;o&lt;ss " in text
    assert "<code>Pass&lt;w0rd&gt;&amp;x</code>" in text and "پنل: p&lt;1&gt;\n" in text
    assert "1.5 گیگابایت" in text


def test_a_failing_send_never_breaks_or_delays_the_creation(creation, monkeypatch):
    creation["sent"].side_effect = RuntimeError("telegram is down")
    member = create(creation["id"])
    assert member["username"] == "newmember"
    assert creation["env"].one("SELECT COUNT(*) AS n FROM reseller_members")["n"] == 1


def test_the_creation_does_not_wait_for_the_notice(creation):
    async def slow(*_a, **_k):
        await asyncio.sleep(30)

    creation["sent"].side_effect = slow

    async def go():
        started = asyncio.get_running_loop().time()
        member = await reseller.create_member(
            creation["id"], username="newmember", password="Passw0rd!x", panel="p1", gb=1,
        )
        took = asyncio.get_running_loop().time() - started
        for task in list(reseller._notice_tasks):
            task.cancel()
        return member, took

    member, took = asyncio.run(go())
    assert member["username"] == "newmember" and took < 5


def test_a_refused_creation_sends_nothing(creation):
    with pytest.raises(ResellerError):
        create(creation["id"], username="x")  # too short for a panel username
    creation["sent"].assert_not_awaited()


def test_no_superadmin_ids_means_no_messages_and_no_error(creation, monkeypatch):
    monkeypatch.setattr(type(bot_config), "superadmin_id_list", property(lambda self: []))
    assert create(creation["id"])["username"] == "newmember"
    creation["sent"].assert_not_awaited()


def test_the_web_api_creation_is_the_same_call(creation):
    # The request's own event loop ends with it, so whether the notice still
    # gets out is not this test's business; that creation is unaffected is.
    client = TestClient(app, raise_server_exceptions=False)
    response = client.post(
        f"{P}/reseller/members", headers=token("boss"),
        json={"username": "viaapi", "password": "Passw0rd!x", "panel": "p1", "gb": 5},
    )
    assert response.status_code == 201 and response.json()["data"]["username"] == "viaapi"
