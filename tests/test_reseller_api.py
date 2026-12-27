"""The reseller web API: who may call it, that every member endpoint is bound
to the caller's own members, the public branding/logo endpoints, and that the
dashboard payload of everyone who is not part of the tier is unchanged."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.auth.auth import create_access_token
from backend.bot import db, reseller
from backend.config import config
from backend.utils import banners, reseller_logos, settings_store
from tests.reseller_support import jpeg, png, webp

GB = 1024**3
P = f"/{config.URLPATH}"
PUBLIC = f"{P}/dashboard"


@pytest.fixture()
def client(rs):
    yield TestClient(app, raise_server_exceptions=False)


def auth(username, role="admin"):
    return {"Authorization": "Bearer " + create_access_token({"sub": username, "role": role, "panel": "p1"})}


@pytest.fixture()
def tier(rs):
    """Two resellers, each with a member, and a plain sub-admin."""
    boss = rs.make_reseller("boss", telegram_id=900)
    rival = rs.make_reseller("rival", telegram_id=901)
    return {
        "env": rs, "boss": boss, "rival": rival,
        "mine": rs.make_member(boss, "mine"),
        "theirs": rs.make_member(rival, "theirs"),
        "plain": rs.admin("plain"),
    }


# ------------------------------------------------------------------ access


def test_only_an_active_reseller_may_call_the_reseller_api(client, tier):
    assert client.get(f"{P}/reseller/me").status_code == 401
    assert client.get(f"{P}/reseller/me", headers=auth("plain")).status_code == 403
    assert client.get(f"{P}/reseller/me", headers=auth("mine")).status_code == 403  # a member is not a reseller
    assert client.get(f"{P}/reseller/me", headers=auth("root", "superadmin")).status_code == 403
    assert client.get(f"{P}/reseller/me", headers=auth("ghost")).status_code == 403
    assert client.get(f"{P}/reseller/me", headers=auth("boss")).status_code == 200


def test_revoking_blocks_the_reseller_on_the_very_next_request_with_the_same_token(client, tier):
    headers = auth("boss")
    assert client.get(f"{P}/reseller/members", headers=headers).status_code == 200
    import asyncio

    asyncio.run(reseller.revoke(tier["boss"]))
    for path in ("me", "members", "codes", "invoices"):
        assert client.get(f"{P}/reseller/{path}", headers=headers).status_code == 403, path
    assert client.post(f"{P}/reseller/members/{tier['mine']}/grant", json={"gb": 5}, headers=headers).status_code == 403


def test_a_disabled_reseller_account_is_refused(client, tier):
    tier["env"].execute("UPDATE admins SET is_active = 0 WHERE id = ?", (tier["boss"],))
    assert client.get(f"{P}/reseller/me", headers=auth("boss")).status_code == 403


def test_me_has_the_profile_and_never_the_bot_token(client, rs):
    rs.make_reseller("tokeny", telegram_id=7, bot_token="123456:SECRET-TOKEN", bot_username="tokeny_bot")
    body = client.get(f"{P}/reseller/me", headers=auth("tokeny")).json()
    assert body["success"] is True
    data = body["data"]
    assert data["bot"] == {"enabled": True, "username": "tokeny_bot"}
    assert data["panels"] == ["p1"] and data["reseller"]["slug"] == "tokeny"
    # A reseller's link is their own /r/<slug>/ address and never shows the panel's URL path.
    assert data["login_links"] and all(link.endswith("/r/tokeny/login") for link in data["login_links"])
    assert not any(f"/{config.URLPATH}/" in link for link in data["login_links"])
    assert "SECRET-TOKEN" not in client.get(f"{P}/reseller/me", headers=auth("tokeny")).text
    listing = client.get(f"{P}/superadmin/resellers", headers=auth("root", "superadmin"))
    assert "SECRET-TOKEN" not in listing.text and listing.json()["data"][0]["has_token"] is True


# ------------------------------------------------------------------ IDOR


MEMBER_ACTIONS = [
    ("post", "grant", {"gb": 5}),
    ("post", "lock", None),
    ("post", "unlock", None),
    ("post", "enable", None),
    ("post", "disable", None),
    ("post", "password", {"password": "Passw0rd!x"}),
    ("get", "users", None),
]


@pytest.mark.parametrize("victim", ["theirs", "plain", "boss"])
@pytest.mark.parametrize("verb,action,payload", MEMBER_ACTIONS)
def test_a_reseller_cannot_reach_anyone_who_is_not_their_member(client, tier, victim, verb, action, payload):
    target = tier[victim] if victim != "boss" else tier["boss"]
    response = getattr(client, verb)(
        f"{P}/reseller/members/{target}/{action}", headers=auth("boss"), **({"json": payload} if payload else {})
    )
    assert response.status_code == 404, response.text
    env = tier["env"]
    assert env.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 0
    assert env.one("SELECT traffic, is_active FROM admins WHERE id = ?", (target,))["is_active"] == 1
    assert db.list_admin_locks() == []


def test_unknown_member_ids_are_just_not_found(client, tier):
    for verb, action, payload in MEMBER_ACTIONS:
        response = getattr(client, verb)(
            f"{P}/reseller/members/999999/{action}", headers=auth("boss"), **({"json": payload} if payload else {})
        )
        assert response.status_code == 404


def test_members_lists_only_the_callers_members(client, tier):
    names = [m["username"] for m in client.get(f"{P}/reseller/members", headers=auth("boss")).json()["data"]]
    assert names == ["mine"]


# ------------------------------------------------------------------ members


def test_grant_lock_unlock_enable_disable_on_an_own_member(client, tier):
    headers, member = auth("boss"), tier["mine"]
    assert client.post(f"{P}/reseller/members/{member}/grant", json={"gb": 25}, headers=headers).status_code == 200
    assert tier["env"].one("SELECT traffic FROM admins WHERE id = ?", (member,))["traffic"] == 25 * GB
    assert client.post(f"{P}/reseller/members/{member}/lock", headers=headers).status_code == 200
    assert client.post(f"{P}/reseller/members/{member}/lock", headers=headers).status_code == 409
    # A locked member's own login is refused with the reseller's reason (members
    # use their reseller's own address, /r/<slug>/).
    locked = client.get("/r/boss/dashboard/", headers=auth("mine"))
    assert locked.status_code == 401 and "reseller" in locked.json()["detail"].lower()
    assert client.post(f"{P}/reseller/members/{member}/unlock", headers=headers).status_code == 200
    assert client.post(f"{P}/reseller/members/{member}/disable", headers=headers).status_code == 200
    assert tier["env"].one("SELECT is_active FROM admins WHERE id = ?", (member,))["is_active"] == 0
    assert client.post(f"{P}/reseller/members/{member}/enable", headers=headers).status_code == 200


@pytest.mark.parametrize("payload", [{"gb": 0}, {"gb": -5}, {"gb": 10**9}, {"gb": "x"}, {}, {"gb": 5, "extra": 1}])
def test_grant_validation(client, tier, payload):
    response = client.post(f"{P}/reseller/members/{tier['mine']}/grant", json=payload, headers=auth("boss"))
    assert response.status_code == 422
    assert tier["env"].one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 0


def test_a_billing_lock_cannot_be_lifted_by_the_reseller(client, tier):
    import asyncio

    from backend.bot import access_lock

    asyncio.run(access_lock.lock_admin(AsyncMock(), "mine", "unpaid_invoice"))
    response = client.post(f"{P}/reseller/members/{tier['mine']}/unlock", headers=auth("boss"))
    assert response.status_code == 403
    assert db.get_admin_lock("mine")["reason"] == "unpaid_invoice"


def test_create_member_enforces_panels_validation_and_records_the_grant(client, tier, monkeypatch):
    env = tier["env"]
    env.panel("p2")
    made = []

    async def fake_create_admin(*, username, password, panel, traffic_gb, expiry_days, telegram_id):
        made.append((username, panel))
        env.admin(username, panel=panel, traffic=int(traffic_gb * GB))
        return {}

    monkeypatch.setattr("backend.bot.panel_client.create_admin", fake_create_admin)
    url, headers = f"{P}/reseller/members", auth("boss")
    good = {"username": "fresh", "password": "Passw0rd!x", "panel": "p1", "gb": 10}
    assert client.post(url, json={**good, "panel": "p2"}, headers=headers).status_code == 403
    assert made == []
    for bad in ({"gb": -1}, {"gb": 10**9}, {"password": "short"}, {"username": "ab"}, {"unknown": 1}):
        assert client.post(url, json={**good, **bad}, headers=headers).status_code == 422
    assert client.post(url, json={**good, "username": "bad name"}, headers=headers).status_code == 400
    created = client.post(url, json=good, headers=headers)
    assert created.status_code == 201 and created.json()["data"]["username"] == "fresh"
    assert made == [("fresh", "p1")]
    grant = env.one("SELECT * FROM reseller_grants")
    assert (grant["bytes"], grant["source"], grant["reseller_id"]) == (10 * GB, "create", tier["boss"])
    assert client.post(url, json=good, headers=headers).status_code == 409  # username taken


def test_member_users_are_read_through_the_panel_for_an_own_member_only(client, tier, monkeypatch):
    from backend.api.reseller import routers as api

    seen = []

    async def fake_users(admin_username, db):
        seen.append(admin_username)
        return type("R", (), {"success": True, "message": "ok"})(), [{"username": "u1"}]

    monkeypatch.setattr(api, "get_all_users_from_panel", fake_users)
    response = client.get(f"{P}/reseller/members/{tier['mine']}/users", headers=auth("boss"))
    assert response.status_code == 200 and response.json()["data"] == [{"username": "u1"}]
    assert seen == ["mine"]
    assert client.get(f"{P}/reseller/members/{tier['theirs']}/users", headers=auth("boss")).status_code == 404
    assert seen == ["mine"]


def test_resetting_a_members_password_writes_marzban_and_the_panel(client, tier, monkeypatch):
    calls = []

    class FakeSudo:
        def __init__(self, url, username, password):
            pass

        async def update_admin_password(self, username, password):
            calls.append((username, password))
            return 200

    monkeypatch.setattr("backend.services.marzban.api.APIService", FakeSudo)
    response = client.post(
        f"{P}/reseller/members/{tier['mine']}/password", json={"password": "N3wPassword!"}, headers=auth("boss")
    )
    assert response.status_code == 200 and calls == [("mine", "N3wPassword!")]
    assert client.post(
        f"{P}/reseller/members/{tier['mine']}/password", json={"password": "short"}, headers=auth("boss")
    ).status_code == 422


# ------------------------------------------------------------------ settings, codes, invoices


def test_settings_update_and_validation(client, tier):
    headers = auth("boss")
    ok = client.put(f"{P}/reseller/settings", json={"brand_name": "Acme", "theme": "green", "price_per_gb": 2000}, headers=headers)
    assert ok.status_code == 200 and ok.json()["data"]["branding"]["theme"] == "green"
    assert client.get(f"{P}/reseller/me", headers=headers).json()["data"]["branding"]["brand_name"] == "Acme"
    for bad in ({"theme": "red"}, {"brand_name": ""}, {"price_per_gb": -1}, {"min_gb": 0}, {"unknown": 1}, {"card_number": "x" * 100}):
        assert client.put(f"{P}/reseller/settings", json=bad, headers=headers).status_code in (400, 422), bad
    assert client.put(f"{P}/reseller/settings", json={"min_gb": 50, "max_gb": 5}, headers=headers).status_code == 400


def test_codes_crud_is_scoped_to_the_reseller(client, tier):
    headers, rival = auth("boss"), auth("rival")
    assert client.post(f"{P}/reseller/codes", json={"code": "eid20", "percent": 20}, headers=headers).status_code == 201
    assert client.post(f"{P}/reseller/codes", json={"code": "EID20", "percent": 20}, headers=headers).status_code == 409
    for bad in ({"code": "x", "percent": 10}, {"code": "good1", "percent": 0}, {"code": "good1", "percent": 95}):
        assert client.post(f"{P}/reseller/codes", json=bad, headers=headers).status_code in (400, 422)
    assert client.get(f"{P}/reseller/codes", headers=rival).json()["data"] == []
    assert client.put(f"{P}/reseller/codes/EID20", json={"percent": 30}, headers=rival).status_code == 404
    assert client.delete(f"{P}/reseller/codes/EID20", headers=rival).status_code == 404
    assert client.put(f"{P}/reseller/codes/EID20", json={"percent": 30, "enabled": False}, headers=headers).json()["data"]["percent"] == 30
    assert client.delete(f"{P}/reseller/codes/EID20", headers=headers).status_code == 200
    assert client.get(f"{P}/reseller/codes", headers=headers).json()["data"] == []


def test_invoices_are_only_the_callers(client, tier):
    with db._connect() as conn:
        db.insert_invoice(conn, telegram_id=900, amount=111, description="mine", due_at=None, admin_username="boss")
        db.insert_invoice(conn, telegram_id=901, amount=222, description="rival", due_at=None, admin_username="rival")
    amounts = [i["amount"] for i in client.get(f"{P}/reseller/invoices", headers=auth("boss")).json()["data"]]
    assert amounts == [111]


# ------------------------------------------------------------------ logo


def _upload(client, name, content, who="boss"):
    return client.post(f"{P}/reseller/logo", files={"file": (name, content, "image/png")}, headers=auth(who))


def test_logo_upload_rejects_svg_html_and_oversize(client, tier):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    assert _upload(client, "logo.svg", svg).status_code == 400
    assert _upload(client, "logo.png", b"<html><script>alert(1)</script></html>").status_code == 400
    assert _upload(client, "logo.png", b"GIF89a....").status_code == 400
    assert _upload(client, "logo.png", png(extra=[(b"tEXt", b"x" * (600 * 1024))])).status_code == 413
    assert _upload(client, "logo.png", b"").status_code == 400
    assert reseller.get_active(tier["boss"])["logo_file"] is None


@pytest.mark.parametrize("name,content,media", [("a.png", png(), "image/png"), ("a.jpg", jpeg(), "image/jpeg"), ("a.webp", webp(), "image/webp")])
def test_logo_upload_accepts_images_and_serves_them_safely(client, tier, name, content, media):
    uploaded = _upload(client, name, content)
    assert uploaded.status_code == 200, uploaded.text
    branding = uploaded.json()["data"]["branding"]
    assert branding["has_logo"] is True and branding["logo_url"].startswith("/dashboard/reseller-logo/boss")
    served = client.get(f"{PUBLIC}/reseller-logo/boss")  # no token: the login page shows it
    assert served.status_code == 200 and served.headers["content-type"] == media
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "max-age" in served.headers["cache-control"]
    assert "sandbox" in served.headers["content-security-policy"]
    assert b"<script" not in served.content
    stored = reseller.get_active(tier["boss"])["logo_file"]
    assert stored.rsplit(".", 1)[1] in ("png", "jpg", "webp") and "/" not in stored  # a server-made name


def test_the_uploaded_file_name_is_never_used_on_disk(client, tier):
    assert _upload(client, "../../../etc/passwd.png", png()).status_code == 200
    stored = reseller.get_active(tier["boss"])["logo_file"]
    assert reseller_logos.path_for(stored) is not None and ".." not in stored


def test_logo_endpoints_for_unknown_revoked_or_logoless_resellers_are_404(client, tier):
    assert client.get(f"{PUBLIC}/reseller-logo/boss").status_code == 404  # no logo yet
    assert client.get(f"{PUBLIC}/reseller-logo/nobody").status_code == 404
    assert client.get(f"{PUBLIC}/reseller-logo/Not_A_Slug!").status_code == 404
    _upload(client, "a.png", png())
    assert client.get(f"{PUBLIC}/reseller-logo/boss").status_code == 200
    assert client.delete(f"{P}/reseller/logo", headers=auth("boss")).status_code == 200
    assert client.get(f"{PUBLIC}/reseller-logo/boss").status_code == 404
    _upload(client, "a.png", png())
    import asyncio

    asyncio.run(reseller.revoke(tier["boss"]))
    assert client.get(f"{PUBLIC}/reseller-logo/boss").status_code == 404


def test_replacing_a_logo_removes_the_old_file(client, tier):
    _upload(client, "a.png", png())
    first = reseller.get_active(tier["boss"])["logo_file"]
    import time

    time.sleep(1.1)
    _upload(client, "b.png", png(width=3))
    second = reseller.get_active(tier["boss"])["logo_file"]
    assert first != second and reseller_logos.path_for(first) is None and reseller_logos.path_for(second)


# ------------------------------------------------------------------ branding


def test_branding_without_a_slug_or_with_an_unknown_one_is_exactly_the_global_payload(client, tier):
    plain = client.get(f"{PUBLIC}/branding")
    unknown = client.get(f"{PUBLIC}/branding?b=does-not-exist")
    garbage = client.get(f"{PUBLIC}/branding?b=../../x")
    assert plain.status_code == unknown.status_code == garbage.status_code == 200
    assert plain.json() == unknown.json() == garbage.json()
    assert set(plain.json()["data"]) == {"login_title", "has_logo", "black_friday"}


def test_branding_for_a_slug_is_that_resellers_and_a_revoked_one_falls_back(client, tier):
    client.put(f"{P}/reseller/settings", json={"brand_name": "Acme VPN", "theme": "blue"}, headers=auth("boss"))
    branded = client.get(f"{PUBLIC}/branding?b=boss").json()["data"]
    assert branded["login_title"] == "Acme VPN" and branded["theme"] == "blue" and branded["has_logo"] is False
    assert set(branded["black_friday"]) == {"active", "ends_at"}
    import asyncio

    asyncio.run(reseller.revoke(tier["boss"]))
    assert client.get(f"{PUBLIC}/branding?b=boss").json() == client.get(f"{PUBLIC}/branding").json()


# ------------------------------------------------------------------ dashboard


PLAIN_KEYS = {
    "remaining_traffic", "initial_traffic", "expiry_time", "news", "sub_url", "can_revoke_subscription",
    "panel_type", "pinned", "users",
}


@pytest.fixture()
def dashboard(rs, monkeypatch):
    from backend.api.public import routers as public

    async def fake_users(**_kw):
        return None, []

    monkeypatch.setattr(public, "get_all_users_from_panel", fake_users)
    rs.execute("INSERT INTO news (message) VALUES ('hello everyone')")
    return TestClient(app, raise_server_exceptions=False)


def test_with_no_resellers_the_dashboard_payload_has_exactly_the_old_keys(dashboard, rs):
    rs.admin("plain")
    body = dashboard.get(f"{PUBLIC}/", headers=auth("plain")).json()["data"]
    assert set(body) == PLAIN_KEYS
    assert [n["message"] for n in body["news"]] == ["hello everyone"]
    assert dashboard.get(f"{PUBLIC}/branding").json()["data"] == {
        **settings_store.get_public_branding(),
    }


def test_a_plain_admin_stays_untouched_even_while_resellers_exist(dashboard, tier):
    body = dashboard.get(f"{PUBLIC}/", headers=auth("plain")).json()["data"]
    assert set(body) == PLAIN_KEYS and len(body["news"]) == 1


def test_a_member_gets_no_news_and_the_resellers_branding(dashboard, tier):
    dashboard.put(f"{P}/reseller/settings", json={"brand_name": "Acme", "theme": "green"}, headers=auth("boss"))
    body = dashboard.get("/r/boss/dashboard/", headers=auth("mine")).json()["data"]
    assert body["news"] == [] and "reseller" not in body
    assert body["branding"]["brand_name"] == "Acme" and body["branding"]["theme"] == "green"
    # `under_reseller` is how the frontend knows to hide the platform's own
    # branding: a member of any level sits under a reseller.
    assert set(body) - PLAIN_KEYS == {"branding", "under_reseller"}


def test_a_reseller_is_marked_and_keeps_the_news(dashboard, tier):
    body = dashboard.get(f"{PUBLIC}/", headers=auth("boss")).json()["data"]
    assert body["reseller"] is True and body["branding"]["brand_name"] == "boss"
    assert len(body["news"]) == 1


def test_the_superadmin_dashboard_is_unchanged(dashboard, tier):
    body = dashboard.get(f"{PUBLIC}/", headers=auth("root", "superadmin")).json()["data"]
    assert set(body) == {"admins", "panels"}


def test_banners_are_404_for_members_only(dashboard, tier, tmp_path, monkeypatch):
    monkeypatch.setattr(banners, "BANNERS_DIR", str(tmp_path / "banners"))
    banners.save_banner(1, png())
    assert dashboard.get(f"{PUBLIC}/banner/1", headers=auth("plain")).status_code == 200
    assert dashboard.get(f"{PUBLIC}/banner/1", headers=auth("boss")).status_code == 200
    assert dashboard.get("/r/boss/dashboard/banner/1", headers=auth("mine")).status_code == 404
    import asyncio

    asyncio.run(reseller.detach(tier["boss"], tier["mine"]))
    assert dashboard.get(f"{PUBLIC}/banner/1", headers=auth("mine")).status_code == 200


# ------------------------------------------------------------------ superadmin API


def test_superadmin_api_lists_attaches_detaches_and_revokes(client, tier):
    root = auth("root", "superadmin")
    listing = client.get(f"{P}/superadmin/resellers", headers=root).json()["data"]
    assert [r["username"] for r in listing] == ["boss", "rival"]
    assert listing[0]["members"][0]["username"] == "mine" and "bot_token" not in listing[0]
    assert client.get(f"{P}/superadmin/resellers", headers=auth("boss")).status_code == 403
    assert client.get(f"{P}/superadmin/resellers").status_code == 401

    boss, plain = tier["boss"], tier["plain"]
    assert client.post(f"{P}/superadmin/resellers/{boss}/attach", json={"admin_id": plain}, headers=auth("boss")).status_code == 403
    assert client.post(f"{P}/superadmin/resellers/{boss}/attach", json={"admin_id": plain}, headers=root).status_code == 200
    assert reseller.is_member("plain")
    assert client.post(f"{P}/superadmin/resellers/{boss}/attach", json={"admin_id": plain}, headers=root).status_code == 409
    assert client.post(f"{P}/superadmin/resellers/{boss}/attach", json={"admin_id": tier["rival"]}, headers=root).status_code == 409
    assert client.post(f"{P}/superadmin/resellers/{boss}/attach", json={"admin_id": 424242}, headers=root).status_code == 404
    assert client.post(f"{P}/superadmin/resellers/{boss}/detach", json={"admin_id": plain}, headers=root).status_code == 200
    assert not reseller.is_member("plain")
    assert client.post(f"{P}/superadmin/resellers/{boss}/detach", json={"admin_id": plain}, headers=root).status_code == 404
    revoked = client.post(f"{P}/superadmin/resellers/{boss}/revoke", headers=root)
    assert revoked.status_code == 200 and revoked.json()["data"]["detached"] == ["mine"]
    assert client.post(f"{P}/superadmin/resellers/{boss}/revoke", headers=root).status_code == 404
