"""Branding is a presentation and login-address setting, not membership."""

from fastapi.testclient import TestClient

from backend.app import app
from backend.auth.auth import create_access_token
from backend.bot import reseller
from backend.config import config

P = f"/{config.URLPATH}"


def auth(username: str):
    token = create_access_token({"sub": username, "role": "admin", "panel": "p1"})
    return {"Authorization": f"Bearer {token}"}


def test_branding_can_be_disabled_without_changing_member_access_or_billing(rs, monkeypatch):
    from backend.api.public import routers as public

    async def fake_users(**_kw):
        return None, []

    monkeypatch.setattr(public, "get_all_users_from_panel", fake_users)
    owner = rs.make_reseller("brandboss")
    member = rs.make_member(owner, "brandmember")
    client = TestClient(app, raise_server_exceptions=False)

    assert reseller.requires_branded_login("brandmember") is True
    assert client.get("/r/brandboss/dashboard/", headers=auth("brandmember")).status_code == 200
    assert client.get(f"{P}/dashboard/", headers=auth("brandmember")).status_code == 403

    saved = client.put(
        f"{P}/reseller/settings", json={"branding_enabled": False}, headers=auth("brandboss")
    )
    assert saved.status_code == 200
    assert saved.json()["data"]["settings"]["branding_enabled"] is False

    assert reseller.is_member("brandmember")
    assert reseller.reseller_of_admin(member)["admin_id"] == owner
    assert reseller.requires_branded_login("brandmember") is False
    assert reseller.branding_for_slug("brandboss") is None
    buttons = reseller.login_buttons("brandboss")
    assert buttons and all("/r/brandboss/" not in url for _, url in buttons)

    dashboard = client.get(f"{P}/dashboard/", headers=auth("brandmember"))
    assert dashboard.status_code == 200
    data = dashboard.json()["data"]
    assert data["under_reseller"] is True and data["branding"] is None
    assert data["news"] == []
    assert client.get("/r/brandboss/dashboard/", headers=auth("brandmember")).status_code == 200


def test_branding_off_reseller_keeps_own_reseller_access_and_nested_brand_independence(rs):
    parent = rs.make_reseller("parentbrand")
    nested = rs.make_member(parent, "nestedbrand")
    reseller.grant_reseller(nested, panels=["p1"], parent_id=parent)
    child = rs.make_member(nested, "childbrand")

    reseller.update_settings(parent, {"branding_enabled": False})
    assert reseller.requires_branded_login("nestedbrand") is False
    assert reseller.requires_branded_login("childbrand") is True
    assert reseller.branding_for_admin(nested)["brand_name"] == "nestedbrand"
    assert reseller.branding_for_admin(child)["brand_name"] == "nestedbrand"

    reseller.update_settings(nested, {"branding_enabled": False})
    assert reseller.requires_branded_login("childbrand") is False
    context = reseller.dashboard_context(nested)
    assert context["reseller"] is True and context["member"] is True
    assert context["under_reseller"] is True and context["branding"] is None
