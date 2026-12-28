"""Multi-level (nested) resellers.

A nested reseller is an admin who is both a member and a reseller, so the tree
is walked rather than stored. This file covers who may appoint, see, lock and
bill whom across levels; the holds and slugs that cross one; the bot-request
chain; re-parenting on demote, revoke and delete; and the billing rules for
prepaid, metered and deferred accounts.

Everything runs against the shared temp database of the `rs` fixture; the
panel's own databases, Marzban and Telegram are never touched.
"""

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.auth.auth import create_access_token
from backend.bot import (
    bot_requests, db, forecast, main_bot, panel_client, reseller,
    reseller_billing, reseller_metering, texts,
)
from backend.bot.config import bot_config
from backend.bot.consumption_ledger import transaction
from backend.bot.reseller import GB, ResellerError
from backend.config import config
from backend.utils import settings_store

P = f"/{config.URLPATH}"
NOW = datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc)  # a Friday
STAMP = "2026-50"


def run(coro):
    return asyncio.run(coro)


def auth(username, role="admin"):
    return {"Authorization": "Bearer " + create_access_token({"sub": username, "role": role, "panel": "p1"})}


def rpath(username: str) -> str:
    """Where that reseller's own API calls go: `/r/<slug>`.

    A nested reseller is also a member, and a member's token is refused on the
    panel's main address with `reseller_link`, so every
    reseller here — level 1 or not — is called through their own link."""
    return f"/r/{reseller.active_by_username(username)['slug']}"


def wait_for(predicate, timeout=10):
    """Wait for a condition another thread has to reach first."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("timed out waiting for the test's own condition")


class _FakeSession:
    async def close(self):
        pass


class _FakeMainBot:
    """What the main bot would have said, per chat."""

    def __init__(self):
        self.sent: list[tuple[int, str]] = []
        self.session = _FakeSession()

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((int(chat_id), text))
        return True


@pytest.fixture()
def client(rs):
    yield TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def tree(rs, monkeypatch):
    """alpha (level 1) > bravo (level 2) > charlie, plus alpha's plain member
    alpha2, a rival tree delta > delta1 and a sub-admin nobody owns.

    `bravo` starts as alpha's ordinary member and is appointed, which is the
    path a level-1 reseller's «تبدیل به نماینده» takes."""
    rs.panel("p2")
    rs.panel("p3")
    main = _FakeMainBot()
    monkeypatch.setattr(main_bot, "_new_bot", lambda token: main)
    monkeypatch.setattr(type(bot_config), "bot_token", property(lambda self: "1:main-bot-token"))
    monkeypatch.setattr(type(bot_config), "superadmin_id_list", property(lambda self: [111]))

    alpha = rs.make_reseller("alpha", panels=["p1", "p2"], telegram_id=900, traffic=1000 * GB)
    bravo = rs.make_member(alpha, "bravo", traffic=100 * GB)
    charlie = rs.make_member(bravo, "charlie")
    alpha2 = rs.make_member(alpha, "alpha2")
    delta = rs.make_reseller("delta", telegram_id=901)
    delta1 = rs.make_member(delta, "delta1")
    plain = rs.admin("plain")

    async def appoint():
        reseller.appoint(alpha, bravo, panels=["p1"])
        await asyncio.gather(*reseller._notice_tasks)  # the notice runs in its own task

    run(appoint())
    return SimpleNamespace(
        rs=rs, env=main, alpha=alpha, bravo=bravo, charlie=charlie, alpha2=alpha2,
        delta=delta, delta1=delta1, plain=plain,
    )


# ------------------------------------------------------------------ the tree


def test_the_levels_and_depths_of_a_three_deep_tree(tree):
    alpha, bravo, charlie = tree.alpha, tree.bravo, tree.charlie
    assert reseller.level_of(alpha) == 1 and reseller.parent_of(alpha) is None
    assert reseller.level_of(bravo) == 2 and reseller.parent_of(bravo) == alpha
    assert reseller.root_of(charlie) == alpha and reseller.root_of(bravo) == alpha
    assert reseller.root_of(alpha) == alpha and reseller.root_of(tree.plain) is None

    below = {r["admin_id"]: r for r in reseller.descendants(alpha)}
    assert set(below) == {bravo, charlie, tree.alpha2}
    assert below[bravo]["depth"] == 1 and below[tree.alpha2]["depth"] == 1
    assert below[charlie]["depth"] == 2 and below[charlie]["parent_id"] == bravo

    assert reseller.in_subtree(alpha, charlie) and reseller.in_subtree(alpha, bravo)
    assert not reseller.in_subtree(bravo, tree.alpha2)  # a nephew is not below his uncle
    assert not reseller.in_subtree(alpha, alpha)  # a reseller is not their own subtree
    assert not reseller.in_subtree(bravo, tree.delta1)


def test_panels_are_intersected_with_every_ancestor(tree):
    assert reseller.allowed_panels(tree.alpha) == ["p1", "p2"]
    assert reseller.allowed_panels(tree.bravo) == ["p1"]  # its own rows, inside its parent's
    # A panel the parent does not have is refused to the child, whoever asks.
    with pytest.raises(ResellerError) as outside:
        reseller.set_panels(tree.bravo, ["p3"])
    assert outside.value.code == "forbidden"
    with pytest.raises(ResellerError) as outside:
        reseller.appoint(tree.alpha, tree.alpha2, panels=["p3"])
    assert outside.value.code == "forbidden"


def test_only_a_level_one_reseller_may_appoint_and_only_a_direct_member(tree):
    # A level-2 reseller may not appoint at all.
    with pytest.raises(ResellerError) as nested:
        reseller.appoint(tree.bravo, tree.charlie, panels=["p1"])
    assert nested.value.code == "forbidden"
    # Nor may a level-1 one appoint somebody else's member...
    with pytest.raises(ResellerError) as foreign:
        reseller.appoint(tree.alpha, tree.delta1, panels=["p1"])
    assert foreign.value.code == "not_found"
    # ...or one of their own members who is already a level below them.
    with pytest.raises(ResellerError) as indirect:
        reseller.appoint(tree.alpha, tree.charlie, panels=["p1"])
    assert indirect.value.code == "forbidden"
    assert reseller.level_of(tree.bravo) == 2  # nothing moved


def test_a_nested_reseller_may_not_have_a_bot(tree):
    with pytest.raises(ResellerError) as refused:
        reseller.set_bot(tree.bravo, "123456:TOKEN", "bravobot")
    assert refused.value.code == "forbidden"
    # The superadmin's grant path is refused too, at any level.
    with pytest.raises(ResellerError) as granted:
        reseller.grant_reseller(
            tree.bravo, panels=["p1"], nested=True, bot_token="123456:TOKEN", bot_username="bravobot"
        )
    assert granted.value.code == "forbidden"
    assert reseller.get_active(tree.bravo)["bot_enabled"] == 0


def test_an_active_reseller_still_cannot_become_someone_s_member(tree):
    for parent in (tree.alpha, tree.delta):
        with pytest.raises(ResellerError) as refused:
            run(reseller.attach(parent, tree.bravo))
        assert refused.value.code == "conflict"
    assert reseller.reseller_of_admin("bravo")["admin_id"] == tree.alpha


# ------------------------------------------------------------------ who sees what


def test_a_slug_belongs_to_the_reseller_and_their_direct_members_only(tree):
    alpha_slug = reseller.get_active(tree.alpha)["slug"]
    bravo_slug = reseller.get_active(tree.bravo)["slug"]
    assert reseller.may_use_slug("alpha", alpha_slug)
    assert reseller.may_use_slug("bravo", alpha_slug)  # a direct member of alpha
    assert not reseller.may_use_slug("charlie", alpha_slug)  # B's member: only B's slug
    assert reseller.may_use_slug("charlie", bravo_slug)
    assert reseller.may_use_slug("bravo", bravo_slug)  # a reseller in their own right too
    assert not reseller.may_use_slug("alpha", bravo_slug)  # a parent never uses the child's
    assert not reseller.may_use_slug("delta1", alpha_slug)  # another tree
    assert not reseller.may_use_slug("plain", alpha_slug)  # nobody's member


def test_the_dashboard_context_of_a_nested_reseller_and_of_its_members(tree):
    own = reseller.dashboard_context(tree.bravo)
    assert own["reseller"] is True and own["member"] is True  # still a member: no news, no MIT banners
    assert own["under_reseller"] is True
    assert own["branding"]["brand_name"] == "bravo"  # their own, not alpha's

    member = reseller.dashboard_context(tree.charlie)
    assert "reseller" not in member and member["under_reseller"] is True
    assert member["branding"]["brand_name"] == "bravo"

    top = reseller.dashboard_context(tree.alpha)
    assert top["reseller"] is True and "under_reseller" not in top
    assert reseller.dashboard_context(tree.plain) is None  # everyone else is untouched


def test_an_upper_reseller_sees_the_whole_subtree_and_a_nested_one_only_its_own(tree):
    assert {r["username"] for r in reseller.subtree_members(tree.alpha)} == {"bravo", "charlie", "alpha2"}
    assert {r["username"] for r in reseller.subtree_members(tree.bravo)} == {"charlie"}
    # The one number the screens show covers the subtree, not each admin alone.
    assert reseller.subtree_totals(tree.alpha)["subtree_admins"] == 3
    assert reseller.subtree_totals(tree.bravo)["subtree_admins"] == 1


def test_a_nested_resellers_occasion_follows_its_parent_not_the_main_panel(tree):
    end = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    settings_store.update_settings({"black_friday_enabled": True, "black_friday_ends_at": end})
    reseller.update_settings(tree.alpha, {"inherit_occasions": True})
    reseller.update_settings(tree.bravo, {"inherit_occasions": True})
    # alpha inherits the main event, so bravo, inheriting from alpha, shows it.
    assert reseller.branding_of(reseller.get_active(tree.alpha))["bf"]["enabled"] is True
    assert reseller.branding_of(reseller.get_active(tree.bravo))["bf"]["enabled"] is True
    # alpha opting out hides it for alpha as well: bravo never reads the main
    # panel, so nothing above it showing means nothing for it either.
    reseller.update_settings(tree.alpha, {"inherit_occasions": False})
    assert reseller.branding_of(reseller.get_active(tree.alpha))["bf"]["enabled"] is False
    assert reseller.branding_of(reseller.get_active(tree.bravo))["bf"]["enabled"] is False
    # alpha back in, bravo out: only bravo goes dark.
    reseller.update_settings(tree.alpha, {"inherit_occasions": True})
    reseller.update_settings(tree.bravo, {"inherit_occasions": False})
    assert reseller.branding_of(reseller.get_active(tree.alpha))["bf"]["enabled"] is True
    assert reseller.branding_of(reseller.get_active(tree.bravo))["bf"]["enabled"] is False


# ------------------------------------------------------------------ the web API


def test_giving_volume_deeper_than_your_own_members_is_refused(client, tree):
    def grant(who, target, gb=5):
        return client.post(
            f"{rpath(who)}/reseller/members/{target}/grant", json={"gb": gb}, headers=auth(who)
        )

    assert grant("alpha", tree.bravo).status_code == 200  # a direct member
    assert grant("alpha", tree.charlie).status_code == 403  # deeper than that
    assert grant("bravo", tree.charlie).status_code == 200  # their own direct member
    assert grant("bravo", tree.alpha).status_code == 404  # their parent
    assert grant("bravo", tree.delta1).status_code == 404  # another tree


MATRIX = [
    # caller, target, action, expected — the subtree rules of section 2.
    ("bravo", "charlie", "lock", 200),       # own direct member
    ("bravo", "alpha", "lock", 404),         # the reseller above
    ("bravo", "bravo", "lock", 404),         # self
    ("bravo", "delta1", "lock", 404),        # a sibling tree
    ("bravo", "plain", "lock", 404),         # nobody's member
    ("alpha", "charlie", "enable", 200),     # the whole subtree is visible
    ("alpha", "delta1", "enable", 404),
    ("alpha", "alpha", "enable", 404),
    ("bravo", "charlie", "enable", 200),
    ("bravo", "alpha", "enable", 404),
    ("alpha", "charlie", "grant", 403),      # visible, but only direct members are sold to
    ("bravo", "charlie", "grant", 200),
    ("bravo", "delta1", "grant", 404),
    ("bravo", "alpha", "grant", 404),
    ("alpha", "delta1", "users", 404),
    ("bravo", "alpha", "users", 404),
]


@pytest.mark.parametrize("caller,target,action,expected", MATRIX)
def test_no_endpoint_reaches_out_of_the_callers_own_subtree(client, tree, caller, target, action, expected):
    target_id = getattr(tree, target)
    path = f"{rpath(caller)}/reseller/members/{target_id}"
    if action == "users":
        response = client.get(f"{path}/users", headers=auth(caller))
    elif action == "grant":
        response = client.post(f"{path}/grant", json={"gb": 1}, headers=auth(caller))
    else:
        response = client.post(f"{path}/{action}", headers=auth(caller))
    assert response.status_code == expected, response.text


def test_the_members_list_says_where_everybody_sits(client, tree):
    def members(who):
        return {r["username"]: r for r in client.get(
            f"{rpath(who)}/reseller/members", headers=auth(who)
        ).json()["data"]}

    rows = members("alpha")
    assert rows["bravo"]["depth"] == 1 and rows["bravo"]["direct"] is True
    assert rows["bravo"]["is_reseller"] is True and rows["bravo"]["parent_username"] == "alpha"
    assert rows["charlie"]["depth"] == 2 and rows["charlie"]["direct"] is False
    assert rows["charlie"]["parent_username"] == "bravo" and rows["charlie"]["is_reseller"] is False
    # bravo's own list is only its own subtree
    assert list(members("bravo")) == ["charlie"]


def test_me_reports_the_level_the_parent_and_the_balance(client, tree):
    nested = client.get(f"{rpath('bravo')}/reseller/me", headers=auth("bravo")).json()["data"]
    assert nested["level"] == 2
    assert nested["can_appoint"] is False and nested["has_bot_features"] is False
    assert nested["under_reseller"] is True and nested["parent_brand"] == "alpha"
    assert nested["billing"] == "prepaid" and nested["balance_bytes"] == 100 * GB

    top = client.get(f"{rpath('alpha')}/reseller/me", headers=auth("alpha")).json()["data"]
    assert top["level"] == 1
    assert top["can_appoint"] is True and top["has_bot_features"] is True
    assert top["under_reseller"] is False and top["parent_brand"] is None
    assert top["balance_bytes"] == 1000 * GB


def test_a_short_balance_is_a_409_with_the_amount_missing(client, rs):
    boss = rs.make_reseller("boss", traffic=2 * GB)
    member = rs.make_member(boss, "mem")
    response = client.post(f"{P}/reseller/members/{member}/grant", json={"gb": 10}, headers=auth("boss"))
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "insufficient" and body["missing_bytes"] == 8 * GB
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (boss,))["traffic"] == 2 * GB


# ------------------------------------------------------------------ holds across levels


def test_a_lock_from_above_cannot_be_lifted_from_below(tree):
    run(reseller.lock_member(tree.alpha, tree.charlie))
    assert rs_holds(tree)["lock"] == tree.alpha
    with pytest.raises(ResellerError) as refused:
        run(reseller.unlock_member(tree.bravo, tree.charlie))
    assert refused.value.code == "forbidden"
    # the one who placed it (and anyone above them) may lift it
    run(reseller.unlock_member(tree.alpha, tree.charlie))
    assert db.get_admin_lock("charlie") is None
    assert rs_holds(tree) == {}


def test_a_lock_from_below_can_be_lifted_from_above(tree):
    run(reseller.lock_member(tree.bravo, tree.charlie))
    assert rs_holds(tree)["lock"] == tree.bravo
    run(reseller.unlock_member(tree.alpha, tree.charlie))
    assert db.get_admin_lock("charlie") is None


def test_a_disable_from_above_cannot_be_undone_from_below(tree):
    reseller.set_member_active(tree.alpha, tree.charlie, False)
    assert rs_holds(tree)["disable"] == tree.alpha
    with pytest.raises(ResellerError) as refused:
        reseller.set_member_active(tree.bravo, tree.charlie, True)
    assert refused.value.code == "forbidden"
    reseller.set_member_active(tree.alpha, tree.charlie, True)
    assert rs_holds(tree) == {}
    assert reseller.subtree_member(tree.bravo, tree.charlie)["is_active"]


def test_a_member_held_from_above_is_marked_for_the_lower_reseller(tree):
    reseller.set_member_active(tree.alpha, tree.charlie, False)
    below = {r["admin_id"]: r for r in reseller.subtree_members(tree.bravo)}
    assert below[tree.charlie]["held_by_upper"] is True
    # alpha placed it, so it is not out of alpha's reach
    above = {r["admin_id"]: r for r in reseller.subtree_members(tree.alpha)}
    assert above[tree.charlie]["held_by_upper"] is False


def test_a_hold_never_outlives_whoever_could_lift_it(tree):
    # alpha holds charlie, who lives under bravo; the whole branch then leaves.
    reseller.set_member_active(tree.alpha, tree.charlie, False)
    run(reseller.detach(tree.alpha, tree.bravo))
    assert rs_holds(tree) == {}  # nobody above charlie could lift alpha's hold, so it went
    reseller.set_member_active(tree.bravo, tree.charlie, True)  # and it can be enabled again
    assert reseller.subtree_member(tree.bravo, tree.charlie)["is_active"]


def rs_holds(tree):
    """{kind: who placed it} for charlie, the member both levels can reach."""
    rows = tree.rs.query("SELECT kind, by_reseller_id FROM reseller_holds WHERE admin_id = ?", (tree.charlie,))
    return {r["kind"]: r["by_reseller_id"] for r in rows}


# ------------------------------------------------------------------ bot requests


def test_a_members_request_climbs_one_level_at_a_time(tree, monkeypatch):
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(main_bot, "send", sent)
    tree.env.sent.clear()  # the appointment notice is fixture business, not this test's
    request_id = db.create_bot_request(
        telegram_id=77, username="charlie", stage="reseller", reseller_id=tree.bravo
    )

    # bravo approves: it goes up to alpha, not to the superadmin.
    assert run(bot_requests.approve(tree.bravo, request_id)) is True
    row = db.get_bot_request(request_id)
    assert (row["stage"], row["reseller_id"], row["status"]) == ("reseller", tree.alpha, "pending")
    assert run(bot_requests.approve(tree.bravo, request_id)) is False  # a second tap moves nothing
    assert not [text for chat, text in tree.env.sent if chat == 111]  # the superadmin has not heard yet

    # alpha approves: now it reaches the superadmin, exactly as for a level 1.
    assert run(bot_requests.approve(tree.alpha, request_id)) is True
    row = db.get_bot_request(request_id)
    assert row["stage"] == "superadmin" and row["reseller_id"] == tree.alpha
    assert run(bot_requests.approve(tree.alpha, request_id)) is False
    assert [text for chat, text in tree.env.sent if chat == 111] == [
        texts.BOT_REQUEST_REVIEW.format(name="charlie", telegram_id=77)
    ]


def test_appointing_tells_the_superadmins_once(tree):
    notices = [text for chat, text in tree.env.sent if chat == 111]
    assert notices == [
        texts.RESELLER_APPOINTED_NOTICE.format(parent="alpha", username="bravo")
    ]


# ------------------------------------------------------------------ re-parenting


def test_demoting_moves_the_members_up_and_keeps_the_reseller_a_member(tree):
    moved = run(reseller.demote(tree.bravo, by=tree.alpha))
    assert moved == ["charlie"]  # only its own direct members move
    assert reseller.reseller_of_admin("charlie")["admin_id"] == tree.alpha
    assert not reseller.is_reseller(tree.bravo)
    # bravo stays alpha's member, and charlie is now alpha's direct member
    assert reseller.reseller_of_admin("bravo")["admin_id"] == tree.alpha
    assert {r["username"] for r in reseller.subtree_members(tree.alpha)} == {"bravo", "charlie", "alpha2"}
    assert reseller.descendants(tree.alpha) and all(
        r["depth"] == 1 for r in reseller.descendants(tree.alpha)
    )


def test_only_the_reseller_above_may_demote(tree):
    with pytest.raises(ResellerError) as wrong:
        run(reseller.demote(tree.bravo, by=tree.delta))
    assert wrong.value.code == "forbidden"
    with pytest.raises(ResellerError) as level_one:
        run(reseller.demote(tree.alpha))
    assert level_one.value.code == "forbidden"
    assert reseller.is_reseller(tree.bravo)


def test_revoking_a_level_one_hands_a_sub_reseller_back_with_its_own_members(tree):
    detached = run(reseller.revoke(tree.alpha))
    assert sorted(detached) == ["alpha2", "bravo"]  # alpha's direct members only
    assert not reseller.is_reseller(tree.alpha)
    # bravo, a reseller among them, becomes level 1 and keeps charlie
    assert reseller.is_reseller(tree.bravo)
    assert reseller.level_of(tree.bravo) == 1 and reseller.parent_of(tree.bravo) is None
    assert reseller.reseller_of_admin("charlie")["admin_id"] == tree.bravo
    assert reseller.allowed_panels(tree.bravo) == ["p1"]  # still inside alpha's, which no longer constrain it


def test_deleting_a_nested_reseller_hands_its_members_to_the_reseller_above(tree):
    from backend.db import crud

    reseller.set_member_active(tree.bravo, tree.charlie, False)  # a hold bravo placed
    assert crud.remove_admin(tree.rs.factory(), tree.bravo) is True
    assert reseller.reseller_of_admin("charlie")["admin_id"] == tree.alpha
    # the hold moved with the member, so alpha can still lift it
    assert rs_holds(tree) == {"disable": tree.alpha}
    reseller.set_member_active(tree.alpha, tree.charlie, True)
    assert reseller.subtree_member(tree.alpha, tree.charlie)["is_active"]


def test_deleting_a_level_one_leaves_no_hold_nobody_can_lift(rs):
    from backend.db import crud

    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem")
    run(reseller.lock_member(boss, member))
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_holds")["n"] == 1
    assert crud.remove_admin(rs.factory(), boss) is True
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_holds")["n"] == 0
    assert db.get_admin_lock("mem") is None  # and the lock itself was released


def test_the_web_api_promotes_and_demotes_only_direct_members(client, tree):
    def promote(who, target, panels):
        return client.post(
            f"{rpath(who)}/reseller/members/{target}/promote",
            json={"panels": panels}, headers=auth(who),
        )

    # a level-2 reseller may not appoint, and a panel outside the parent's is refused
    assert promote("bravo", tree.charlie, ["p1"]).status_code == 403
    assert promote("alpha", tree.alpha2, ["p3"]).status_code == 403
    assert promote("alpha", tree.delta1, ["p1"]).status_code == 404
    assert promote("alpha", tree.alpha2, ["p1"]).status_code == 200
    assert reseller.level_of(tree.alpha2) == 2

    def demote(who, target):
        return client.post(f"{rpath(who)}/reseller/members/{target}/demote", headers=auth(who))

    assert demote("bravo", tree.alpha2).status_code == 404  # not bravo's member
    assert demote("alpha", tree.alpha2).status_code == 200
    assert not reseller.is_reseller(tree.alpha2)


# ------------------------------------------------------------------ the superadmin side


def test_the_superadmin_list_carries_the_tree_and_the_subtree_totals(client, tree):
    reseller.grant_volume(tree.alpha, tree.alpha2, 40)
    reseller.grant_volume(tree.alpha, tree.bravo, 10)
    reseller.grant_volume(tree.bravo, tree.charlie, 5)
    body = client.get(f"{P}/superadmin/resellers", headers=auth("root", "superadmin")).json()["data"]
    by_name = {r["username"]: r for r in body}
    assert by_name["alpha"]["level"] == 1 and by_name["alpha"]["parent_id"] is None
    assert by_name["alpha"]["parent_username"] is None
    assert by_name["alpha"]["subtree_admins"] == 3 and by_name["alpha"]["subtree_granted_gb"] == 50.0
    assert by_name["bravo"]["level"] == 2 and by_name["bravo"]["parent_id"] == tree.alpha
    assert by_name["bravo"]["parent_username"] == "alpha"
    assert by_name["bravo"]["subtree_admins"] == 1 and by_name["bravo"]["subtree_granted_gb"] == 5.0
    assert by_name["delta"]["level"] == 1 and by_name["delta"]["subtree_admins"] == 1


def test_the_superadmin_can_promote_a_member_of_another_reseller_and_they_stay_put(client, tree):
    headers = auth("root", "superadmin")
    # a plain sub-admin becomes a level-1 reseller
    assert client.post(
        f"{P}/superadmin/resellers", json={"admin_id": tree.plain, "panels": ["p1"]}, headers=headers
    ).status_code == 200
    assert reseller.level_of(tree.plain) == 1 and reseller.parent_of(tree.plain) is None
    # alpha's member stays alpha's member, one level down
    assert client.post(
        f"{P}/superadmin/resellers", json={"admin_id": tree.alpha2, "panels": ["p1"]}, headers=headers
    ).status_code == 200
    assert reseller.level_of(tree.alpha2) == 2 and reseller.parent_of(tree.alpha2) == tree.alpha
    # panels of a nested reseller stay inside its parent's
    wider = client.put(
        f"{P}/superadmin/resellers/{tree.bravo}/panels", json={"panels": ["p3"]}, headers=headers
    )
    assert wider.status_code == 403 and wider.json()["code"] == "forbidden"
    assert reseller.allowed_panels(tree.bravo) == ["p1"]


def test_a_reseller_token_is_never_returned_by_the_superadmin_list(client, rs):
    rs.make_reseller("tokeny", bot_token="123456:SECRET", bot_username="tokeny_bot")
    listing = client.get(f"{P}/superadmin/resellers", headers=auth("root", "superadmin"))
    assert "SECRET" not in listing.text
    assert listing.json()["data"][0]["has_token"] is True


# ------------------------------------------------------------------ billing


def test_the_billing_mode_of_every_kind_of_reseller(rs):
    plain = rs.make_reseller("plainres")
    metered = rs.make_reseller("meteredres")
    later = rs.make_reseller("laterres", billing="billed_later")
    weekly = rs.make_reseller("weeklyres")
    rs.execute(
        "INSERT INTO metered_accounts (admin_id, username, panel, enabled) VALUES (?, 'meteredres', 'p1', 1)",
        (metered,),
    )
    db.set_weekly_mode("weeklyres", "delayed")
    with rs.db._connect() as conn:
        assert reseller.billing_mode(conn, plain) == reseller.BILLING_PREPAID
        assert reseller.billing_mode(conn, metered) == reseller.BILLING_METERED
        assert reseller.billing_mode(conn, later) == reseller.BILLING_PREPAID
        assert reseller.billing_mode(conn, weekly) == reseller.BILLING_PREPAID
    assert reseller.billing_info(plain) == (reseller.BILLING_PREPAID, 1_000_000 * GB)
    assert reseller.billing_info(metered) == (reseller.BILLING_METERED, None)
    assert reseller.billing_info(later) == (reseller.BILLING_PREPAID, 1_000_000 * GB)


def test_delayed_reseller_grants_debit_balance_and_are_not_deferred(rs):
    boss = rs.make_reseller("boss", traffic=20 * GB, billing="billed_later")
    member = rs.make_member(boss, "mem")
    reseller.grant_volume(boss, member, 8)
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (boss,))["traffic"] == 12 * GB
    assert rs.one("SELECT invoice_id FROM reseller_grants")["invoice_id"] == reseller.PREPAID_COVERED


def test_reseller_grants_cannot_spend_consumption_reserved_bytes(rs):
    boss = rs.make_reseller("boss", traffic=10 * GB, billing="billed_later")
    member = rs.make_member(boss, "mem")
    rs.execute("UPDATE consumption_accounts SET available_bytes = ? WHERE admin_id = ?", (4 * GB, boss))
    reseller.grant_volume(boss, member, 6)
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (boss,))["traffic"] == 4 * GB
    assert rs.one("SELECT available_bytes FROM consumption_accounts WHERE admin_id = ?", (boss,))["available_bytes"] == 4 * GB
    with pytest.raises(ResellerError) as refused:
        reseller.grant_volume(boss, member, 1)
    assert refused.value.missing_bytes == 1 * GB


def test_a_prepaid_grant_moves_exactly_the_same_bytes(rs):
    boss = rs.make_reseller("boss", traffic=100 * GB)
    member = rs.make_member(boss, "mem", traffic=10 * GB)
    reseller.grant_volume(boss, member, 40)

    assert rs.one("SELECT traffic, initial_traffic FROM admins WHERE id = ?", (boss,)) == {
        "traffic": 60 * GB, "initial_traffic": 100 * GB,  # the reseller's own granted total never moves
    }
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (member,))["traffic"] == 50 * GB
    [grant] = rs.query("SELECT * FROM reseller_grants")
    assert grant["invoice_id"] == reseller.PREPAID_COVERED  # never enters a weekly invoice
    assert reseller.stats(boss)["uninvoiced_grant_bytes"] == 0
    # bytes are conserved exactly: what the reseller kept plus what they gave out
    assert (60 * GB + 50 * GB) == (100 * GB + 10 * GB)


def test_a_short_balance_refuses_and_nothing_moves(rs):
    boss = rs.make_reseller("boss", traffic=5 * GB)
    member = rs.make_member(boss, "mem", traffic=3 * GB)
    with pytest.raises(ResellerError) as short:
        reseller.grant_volume(boss, member, 6)
    assert short.value.code == "insufficient"
    assert short.value.missing_bytes == 1 * GB
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (boss,))["traffic"] == 5 * GB
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (member,))["traffic"] == 3 * GB
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 0


def test_two_concurrent_grants_cannot_overspend(rs):
    boss = rs.make_reseller("boss", traffic=10 * GB)
    first, second = rs.make_member(boss, "m1"), rs.make_member(boss, "m2")
    barrier = threading.Barrier(2, timeout=20)
    refused = []

    def grant(member):
        barrier.wait()
        try:
            reseller.grant_volume(boss, member, 6)
        except ResellerError as exc:
            refused.append(exc)

    threads = [threading.Thread(target=grant, args=(m,)) for m in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert [exc.code for exc in refused] == ["insufficient"]
    assert refused[0].missing_bytes == 2 * GB
    handed_out = sum(r["traffic"] for r in rs.query("SELECT traffic FROM admins WHERE id IN (?, ?)", (first, second)))
    kept = rs.one("SELECT traffic FROM admins WHERE id = ?", (boss,))["traffic"]
    assert kept + handed_out == 10 * GB  # exactly one grant went through
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 1


def test_a_failed_creation_gives_the_reserved_bytes_back(rs, monkeypatch):
    boss = rs.make_reseller("boss", traffic=10 * GB)

    async def refuse(**kwargs):
        raise panel_client.PanelClientError("the panel said no")

    monkeypatch.setattr(panel_client, "create_admin", refuse)
    with pytest.raises(ResellerError) as failed:
        run(reseller.create_member(boss, username="newbie", password="Passw0rd!x", panel="p1", gb=8))
    assert failed.value.code == "upstream"
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (boss,))["traffic"] == 10 * GB
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_reservations")["n"] == 0
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 0
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_members WHERE reseller_id = ?", (boss,))["n"] == 0


def test_concurrent_creations_cannot_overspend(rs, monkeypatch):
    boss = rs.make_reseller("boss", traffic=10 * GB)
    gate = threading.Event()

    async def create_admin(*, username, password, panel, traffic_gb, expiry_days=None, telegram_id=None):
        if username == "slow":
            await asyncio.to_thread(gate.wait, 20)
        rs.admin(username, panel=panel)

    monkeypatch.setattr(panel_client, "create_admin", create_admin)
    outcome = {}

    def slow():
        try:
            outcome["slow"] = run(
                reseller.create_member(boss, username="slow", password="Passw0rd!x", panel="p1", gb=8)
            )
        except BaseException as exc:  # noqa: BLE001 - the assertion is on it
            outcome["slow"] = exc

    worker = threading.Thread(target=slow)
    worker.start()
    # The first creation has reserved (debited) its bytes and is inside the panel
    # call; a second one for more than is left must be refused before any call.
    wait_for(
        lambda: rs.one("SELECT COUNT(*) AS n FROM reseller_reservations")["n"] == 1
        and len(reseller._in_flight) == 1
    )
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (boss,))["traffic"] == 2 * GB
    with pytest.raises(ResellerError) as short:
        run(reseller.create_member(boss, username="fast", password="Passw0rd!x", panel="p1", gb=8))
    assert short.value.code == "insufficient"

    gate.set()
    worker.join(timeout=30)
    assert isinstance(outcome["slow"], dict) and outcome["slow"]["username"] == "slow"
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (boss,))["traffic"] == 2 * GB
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_reservations")["n"] == 0
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 1


def test_creating_a_member_for_nothing_needs_no_balance(rs, monkeypatch):
    boss = rs.make_reseller("boss", traffic=0)

    async def create_admin(*, username, password, panel, traffic_gb, expiry_days=None, telegram_id=None):
        rs.admin(username, panel=panel)

    monkeypatch.setattr(panel_client, "create_admin", create_admin)
    member = run(reseller.create_member(boss, username="freebie", password="Passw0rd!x", panel="p1", gb=0))
    assert member["admin_id"]
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (boss,))["traffic"] == 0
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 0  # nothing handed out, nothing recorded


def test_legacy_uninvoiced_grants_are_still_invoiced_once(rs, monkeypatch):
    """Grants written before the prepaid rule carry no sentinel: they were
    handed out without a deduction, so the weekly run still bills them exactly
    once — while a new prepaid grant is never billed at all."""
    boss = rs.make_reseller("boss", telegram_id=900, traffic=100 * GB)
    member = rs.make_member(boss, "m1")
    rs.execute(
        "INSERT INTO reseller_grants (reseller_id, admin_id, bytes, source, at, invoice_id) "
        "VALUES (?, ?, ?, 'grant', ?, NULL)",
        (boss, member, 10 * GB, "2026-11-01T00:00:00+00:00"),
    )
    reseller.grant_volume(boss, member, 5)  # today's rule: prepaid, covered

    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(main_bot, "send", sent)
    db.set_setting("price_per_gb", "3000")
    bot = SimpleNamespace(send_message=AsyncMock(return_value=True))

    run(reseller_billing.run_weekly(bot, STAMP, NOW))
    invoices = rs.query("SELECT * FROM invoices")
    assert len(invoices) == 1
    assert invoices[0]["amount"] == round((10 * GB / GB) * 3000)  # only the legacy row is owed
    rows = {r["bytes"]: r["invoice_id"] for r in rs.query("SELECT bytes, invoice_id FROM reseller_grants")}
    assert rows[10 * GB] == invoices[0]["id"]
    assert rows[5 * GB] == reseller.PREPAID_COVERED  # never invoiced, now or later

    run(reseller_billing.run_weekly(bot, STAMP, NOW))  # the same week again
    run(reseller_billing.run_weekly(bot, "2026-51", NOW + timedelta(days=7)))
    assert len(rs.query("SELECT * FROM invoices")) == 1


def test_a_prepaid_hand_out_is_not_the_resellers_own_consumption(rs):
    """The forecast turns `traffic` into usage; a reseller passing volume down
    the chain has sold it, not burned it."""
    boss = rs.make_reseller("boss", traffic=100 * GB)
    member = rs.make_member(boss, "m1")
    today = datetime.now(forecast.TEHRAN).date()
    earlier = (today - timedelta(days=6)).isoformat()
    db.record_traffic_snapshot("boss", earlier, 100 * GB, 100 * GB)

    reseller.grant_volume(boss, member, 40)  # the balance drops by exactly what left it

    db.record_traffic_snapshot("boss", today.isoformat(), 60 * GB, 100 * GB)
    assert db.get_traffic_history("boss", earlier)[-1]["prepaid_bytes"] == 40 * GB
    data = forecast.forecast_for("boss", 60 * GB)
    assert data is not None
    assert data["used_gb"] == 0 and data["days_left"] is None  # not 40 GB of "usage"


# ------------------------------------------------------------------ metered roots


@pytest.fixture()
def metered_tree(rs, monkeypatch):
    """alpha, metered, with bravo nested under it. Marzban's counters are read
    through a stub, so nothing here is real."""
    readings: dict[int, int] = {}

    async def read_members(rows):
        return {r["admin_id"]: readings.get(r["admin_id"], 0) for r in rows}

    monkeypatch.setattr(reseller_metering, "read_members", read_members)
    alpha = rs.make_reseller("alpha", panels=["p1"], telegram_id=900)
    rs.execute(
        "INSERT INTO metered_accounts (admin_id, username, panel, enabled) VALUES (?, 'alpha', 'p1', 1)",
        (alpha,),
    )
    bravo = rs.make_member(alpha, "bravo")
    run(_appoint(alpha, bravo, ["p1"]))
    return SimpleNamespace(rs=rs, alpha=alpha, bravo=bravo, readings=readings)


async def _appoint(alpha, bravo, panels):
    reseller.appoint(alpha, bravo, panels=panels)
    await asyncio.gather(*reseller._notice_tasks)


def parts(env):
    return {
        (r["reseller_id"], r["admin_id"]): r["last_raw"]
        for r in env.rs.query("SELECT reseller_id, admin_id, last_raw FROM reseller_meter_parts")
    }


def test_a_metered_roots_counters_cover_the_whole_subtree(metered_tree):
    env = metered_tree
    first = env.rs.admin("first")
    run(reseller.attach(env.bravo, first))  # a member of the nested reseller
    assert parts(env) == {(env.alpha, first): 0}  # keyed on the ROOT, not on bravo

    # promoting a member of the root adds a reseller to the tree; the counters follow
    promoted = env.rs.admin("promoted")
    run(reseller.attach(env.alpha, promoted))
    run(_appoint(env.alpha, promoted, ["p1"]))
    deep = env.rs.admin("deep")
    run(reseller.attach(promoted, deep))
    assert set(parts(env)) == {(env.alpha, first), (env.alpha, promoted), (env.alpha, deep)}

    # demoting changes nothing for the root: the subtree is the same
    run(reseller.demote(promoted, by=env.alpha))
    assert set(parts(env)) == {(env.alpha, first), (env.alpha, promoted), (env.alpha, deep)}

    # detaching drops the branch that leaves, and only that branch: `deep` was
    # promoted's member, so the demote moved it up to alpha and it stays.
    run(reseller.detach(env.alpha, promoted))
    assert set(parts(env)) == {(env.alpha, first), (env.alpha, deep)}

    # detaching a branch that is still a subtree drops every part below it,
    # after one last reading of each.
    run(reseller.detach(env.alpha, env.bravo))
    assert set(parts(env)) == {(env.alpha, deep)}

    # and revoking the root clears what is left
    run(reseller.revoke(env.alpha))
    assert parts(env) == {}


def test_what_a_member_used_is_folded_into_the_roots_account_once(metered_tree):
    env = metered_tree
    member = env.rs.admin("m1")
    run(reseller.attach(env.alpha, member))
    now = datetime.now(timezone.utc)
    with transaction() as conn:
        assert reseller_metering.fold(conn, env.alpha, {member: 120}, now) == 120
    assert env.rs.one('SELECT "offset" FROM metered_accounts WHERE admin_id = ?', (env.alpha,))["offset"] == 120
    with transaction() as conn:
        # a second reading of the same counter adds only what is new in it
        assert reseller_metering.fold(conn, env.alpha, {member: 150}, now) == 30
    assert env.rs.one('SELECT "offset" FROM metered_accounts WHERE admin_id = ?', (env.alpha,))["offset"] == 150
    assert parts(env) == {(env.alpha, member): 150}


def test_a_nested_reseller_under_a_metered_root_is_prepaid(metered_tree):
    env = metered_tree
    with env.rs.db._connect() as conn:
        assert reseller.billing_mode(conn, env.alpha) == reseller.BILLING_METERED
        assert reseller.billing_mode(conn, env.bravo) == reseller.BILLING_PREPAID
    # so handing volume out of bravo costs bravo, and is marked covered
    env.rs.execute("UPDATE admins SET traffic = ? WHERE id = ?", (50 * GB, env.bravo))
    member = env.rs.admin("m1")
    run(reseller.attach(env.bravo, member))
    reseller.grant_volume(env.bravo, member, 20)
    assert env.rs.one("SELECT traffic FROM admins WHERE id = ?", (env.bravo,))["traffic"] == 30 * GB
    assert env.rs.one("SELECT invoice_id FROM reseller_grants ORDER BY id DESC")["invoice_id"] == (
        reseller.PREPAID_COVERED
    )
    # while the root's own grants cost it nothing
    root_member = env.rs.admin("m2")
    run(reseller.attach(env.alpha, root_member))
    reseller.grant_volume(env.alpha, root_member, 20)
    assert env.rs.one("SELECT invoice_id FROM reseller_grants ORDER BY id DESC")["invoice_id"] == (
        reseller.METERED_COVERED
    )


def test_attaching_a_sub_admin_changes_nothing_about_it(rs):
    boss = rs.make_reseller("boss")
    mem = rs.admin("mem", traffic=42 * GB)
    rs.execute(
        "UPDATE admins SET expiry_date = '2027-06-01', initial_traffic = ? WHERE id = ?", (42 * GB, mem)
    )
    before = rs.one("SELECT traffic, initial_traffic, expiry_date, is_active, panel FROM admins WHERE id = ?", (mem,))
    attached = run(reseller.attach(boss, mem))
    assert attached["username"] == "mem"
    after = rs.one("SELECT traffic, initial_traffic, expiry_date, is_active, panel FROM admins WHERE id = ?", (mem,))
    assert after == before
    assert reseller.reseller_of_admin("mem")["admin_id"] == boss


def test_nested_reseller_cannot_demote_superadmin_appointed_child(client, tree):
    reseller.grant_reseller(tree.charlie, panels=["p1"], nested=True)
    path = f"{rpath('bravo')}/reseller/members/{tree.charlie}/demote"
    assert client.post(path, headers=auth("bravo")).status_code == 403
    assert reseller.level_of(tree.charlie) == 3
    run(reseller.revoke(tree.charlie))
    assert reseller.parent_of(tree.charlie) == tree.bravo
    assert not reseller.is_reseller(tree.charlie)


def test_nested_reseller_cannot_access_bot_finances_via_api(client, tree):
    path = f"{rpath('bravo')}/reseller"
    headers = auth("bravo")
    for route in ("invoices", "codes"):
        assert client.get(f"{path}/{route}", headers=headers).status_code == 403
    assert client.post(f"{path}/codes", json={"code": "SALE", "percent": 5}, headers=headers).status_code == 403
    assert client.put(f"{path}/settings", json={"price_per_gb": 42}, headers=headers).status_code == 403
    assert client.put(f"{path}/settings", json={"theme": "green"}, headers=headers).status_code == 200
    assert client.get(f"{path}/bot-requests", headers=headers).status_code == 200


def test_revoke_rechecks_tree_after_reading_usage(tree, monkeypatch):
    async def concurrent_change(root, members):
        tree.rs.make_member(root, "arrival")
        return {}

    monkeypatch.setattr(reseller_metering, "read_for_drop", concurrent_change)
    with pytest.raises(ResellerError) as conflict:
        run(reseller.revoke(tree.alpha))
    assert conflict.value.code == "conflict"
    assert reseller.get_active(tree.alpha)
    assert reseller.reseller_of_admin("arrival")["admin_id"] == tree.alpha


def test_attaching_rechecks_billing_after_waiting_for_marzban(tree, monkeypatch):
    async def concurrent_change(root, member):
        tree.rs.execute(
            "INSERT INTO consumption_accounts (admin_id, username, panel) VALUES (?, ?, ?)",
            (tree.plain, "plain", "p1"),
        )
        return None

    monkeypatch.setattr(reseller_metering, "baseline_for_attach", concurrent_change)
    with pytest.raises(ResellerError) as conflict:
        run(reseller.attach(tree.bravo, tree.plain))
    assert conflict.value.code == "conflict"
    assert not reseller.is_member(tree.plain)


def test_detaching_releases_only_requests_that_left_the_reviewer(tree):
    tree.rs.execute("UPDATE admins SET telegram_id = 123 WHERE id = ?", (tree.charlie,))
    tree.rs.execute("UPDATE admins SET telegram_id = 124 WHERE id = ?", (tree.alpha2,))
    moved = db.create_bot_request(123, stage="reseller", reseller_id=tree.alpha)
    stays = db.create_bot_request(124, stage="reseller", reseller_id=tree.alpha)
    run(reseller.detach(tree.alpha, tree.bravo))
    assert db.get_bot_request(moved)["stage"] == "superadmin"
    assert db.get_bot_request(stays)["stage"] == "reseller"
    assert not run(bot_requests.approve(tree.alpha, moved))
    run(reseller.revoke(tree.alpha))
    assert db.get_bot_request(stays)["stage"] == "superadmin"


def test_detaching_one_of_two_panels_keeps_their_shared_reviewer(tree):
    tree.rs.execute("UPDATE admins SET telegram_id = 125 WHERE id IN (?, ?)", (tree.alpha2, tree.charlie))
    waiting = db.create_bot_request(125, stage="reseller", reseller_id=tree.alpha)
    run(reseller.detach(tree.alpha, tree.bravo))
    assert db.get_bot_request(waiting)["stage"] == "reseller"


def test_attach_refuses_stale_baseline_if_metering_was_disabled(metered_tree, monkeypatch):
    env = metered_tree
    late = env.rs.admin("late")

    async def disable_during_read(root, member):
        env.rs.execute("UPDATE metered_accounts SET enabled = 0 WHERE admin_id = ?", (root,))
        return 42

    monkeypatch.setattr(reseller_metering, "baseline_for_attach", disable_during_read)
    with pytest.raises(ResellerError) as conflict:
        run(reseller.attach(env.bravo, late))
    assert conflict.value.code == "conflict"
    assert not reseller.is_member(late)


def test_forecast_does_not_subtract_grants_outside_the_snapshot_window(rs):
    boss = rs.make_reseller("boss", traffic=100 * GB)
    member = rs.make_member(boss, "member")
    today = datetime.now(forecast.TEHRAN).date()
    reseller.grant_volume(boss, member, 15)
    db.record_traffic_snapshot("boss", (today - timedelta(days=2)).isoformat(), 85 * GB, 100 * GB)
    rs.execute("UPDATE admins SET traffic = traffic - ? WHERE id = ?", (5 * GB, boss))
    reseller.grant_volume(boss, member, 10)
    db.record_traffic_snapshot("boss", today.isoformat(), 70 * GB, 100 * GB)
    reseller.grant_volume(boss, member, 20)
    assert forecast.forecast_for("boss", 50 * GB)["used_gb"] == 5


def test_reserved_creation_holds_the_last_slot_and_blocks_revoke(rs, monkeypatch):
    boss = rs.make_reseller("boss", traffic=10 * GB)
    monkeypatch.setattr(reseller, "MAX_MEMBERS", 1)

    async def create_admin(**kwargs):
        with pytest.raises(ResellerError) as full:
            await reseller.create_member(boss, username="extra", password="Passw0rd!x", panel="p1", gb=0)
        assert full.value.code == "conflict"
        with pytest.raises(ResellerError) as busy:
            await reseller.revoke(boss)
        assert busy.value.code == "conflict"
        rs.admin(kwargs["username"], panel="p1")

    monkeypatch.setattr(panel_client, "create_admin", create_admin)
    run(reseller.create_member(boss, username="first", password="Passw0rd!x", panel="p1", gb=1))
    assert [row["username"] for row in reseller.members(boss)] == ["first"]
