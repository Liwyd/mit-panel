"""A reseller's own address, /r/<slug>/: the middleware that maps it onto the
panel's routes, the index.html the page is given there (no trace of the panel's
URL path or of MIT's look), who may sign in on it, and the same rules for every
later request. With no reseller granted nothing on the main address changes."""

import asyncio
import importlib
import json
import re

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.auth import hash as auth_hash
from backend.auth.auth import RESELLER_LINK_MESSAGE, create_access_token
from backend.bot import reseller
from backend.config import config

app_module = importlib.import_module("backend.app")

P = f"/{config.URLPATH}"
PASSWORD = "Passw0rd!x"
_HASH = auth_hash.hash_password(PASSWORD)  # bcrypt is slow on purpose: hashed once


def token(username, role="admin"):
    return {"Authorization": "Bearer " + create_access_token({"sub": username, "role": role, "panel": "p1"})}


@pytest.fixture()
def client(rs):
    yield TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def tier(rs):
    """Two resellers (slugs boss and rival), a member of each, and a plain admin,
    all with the same password."""
    boss = rs.make_reseller("boss", telegram_id=900)
    rival = rs.make_reseller("rival", telegram_id=901)
    ids = {
        "boss": boss, "rival": rival,
        "mine": rs.make_member(boss, "mine"),
        "theirs": rs.make_member(rival, "theirs"),
        "plain": rs.admin("plain"),
    }
    rs.execute("UPDATE admins SET hashed_password = ?", (_HASH,))
    return {"env": rs, **ids}


# ------------------------------------------------------------------ the middleware


class Recorder:
    """An ASGI app that remembers the scope it was given."""

    def __init__(self):
        self.scope = None

    async def __call__(self, scope, receive, send):
        self.scope = scope
        await send({"type": "http.response.start", "status": 200, "headers": [(b"location", scope.get("redirect", b"/x"))]})
        await send({"type": "http.response.body", "body": b"ok"})


def drive(path, *, kind="http", raw=None, location=None):
    inner = Recorder()
    middleware = app_module._ResellerPathMiddleware(inner)
    sent = []
    scope = {"type": kind, "path": path, "raw_path": raw if raw is not None else path.encode(), "headers": []}
    if location is not None:
        scope["redirect"] = location

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        sent.append(message)

    asyncio.run(middleware(scope, receive, send))
    return inner, sent


def test_a_known_slug_is_rewritten_onto_the_panels_routes_and_marked(tier):
    inner, sent = drive("/r/boss/dashboard/branding")
    assert inner.scope["path"] == f"{P}/dashboard/branding"
    assert inner.scope["raw_path"] == f"{P}/dashboard/branding".encode()
    assert inner.scope["state"]["reseller_slug"] == "boss"
    assert sent[0]["status"] == 200


def test_a_bare_slug_address_is_the_root(tier):
    for path in ("/r/boss", "/r/boss/"):
        inner, _ = drive(path)
        assert inner.scope["path"].rstrip("/") == P and inner.scope["path"].endswith("/"), path


def test_an_unknown_slug_is_a_plain_404_that_reveals_nothing(tier):
    inner, sent = drive("/r/nobody/login")
    assert inner.scope is None  # never reached the app
    assert sent[0]["status"] == 404
    assert json.loads(sent[1]["body"]) == {"detail": "Not Found"}
    # exactly what any other unknown path answers
    other = TestClient(app, raise_server_exceptions=False).get("/definitely/not/here")
    assert other.status_code == 404 and other.json() == {"detail": "Not Found"}


def test_a_revoked_resellers_slug_is_404(tier):
    assert drive("/r/boss/login")[0].scope is not None
    asyncio.run(reseller.revoke(tier["boss"]))
    inner, sent = drive("/r/boss/login")
    assert inner.scope is None and sent[0]["status"] == 404


def test_the_slug_answer_is_cached_until_something_forgets_it(tier):
    assert drive("/r/boss/login")[0].scope is not None
    tier["env"].execute("UPDATE resellers SET status = 'revoked' WHERE admin_id = ?", (tier["boss"],))
    assert drive("/r/boss/login")[0].scope is not None  # still the cached answer
    reseller.forget_slug_cache()
    assert drive("/r/boss/login")[0].scope is None


def test_any_other_path_passes_through_untouched(tier):
    for path in (f"{P}/login", "/", "/r", "/r/", "/r/ab/login", "/r/BOSS/login", "/rr/boss/login", "/x/r/boss/login",
                 "/r/boss\n"):
        inner, sent = drive(path)
        assert inner.scope["path"] == path and "state" not in inner.scope, path


def test_websocket_scopes_are_left_alone(tier):
    inner, _ = drive("/r/boss/ws", kind="websocket")
    assert inner.scope["path"] == "/r/boss/ws"


def test_a_redirect_never_sends_the_browser_to_the_panels_own_path(tier):
    _, sent = drive("/r/boss/dashboard", location=f"http://host:4000{P}/dashboard/?a=1".encode())
    assert dict(sent[0]["headers"])[b"location"] == b"http://host:4000/r/boss/dashboard/?a=1"
    _, sent = drive("/r/boss/dashboard", location=b"https://elsewhere.example/other")
    assert dict(sent[0]["headers"])[b"location"] == b"https://elsewhere.example/other"


def test_the_branding_endpoint_needs_no_query_on_a_reseller_address(client, tier):
    client.put(f"{P}/reseller/settings", json={"brand_name": "Acme VPN", "theme": "blue"}, headers=token("boss"))
    data = client.get("/r/boss/dashboard/branding").json()["data"]
    assert data["login_title"] == "Acme VPN" and data["theme"] == "blue"
    # the older ?b= keeps working on the panel's own address; the path wins on /r/
    assert client.get(f"{P}/dashboard/branding?b=boss").json()["data"] == data
    assert client.get("/r/boss/dashboard/branding?b=rival").json()["data"] == data
    # and nothing about a plain request changed
    assert "login_title" in client.get(f"{P}/dashboard/branding").json()["data"]
    assert client.get(f"{P}/dashboard/branding").json()["data"].get("theme") is None


# ------------------------------------------------------------------ index.html


def _index(tmp_path):
    base = f"/{config.URLPATH}"
    (tmp_path / "index.html").write_text(
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="UTF-8" />\n'
        f'<link rel="icon" type="image/png" href="{base}/favicon.png" />\n'
        f'<link rel="apple-touch-icon" href="{base}/icon-192.png" />\n'
        f'<link rel="manifest" href="{base}/manifest.webmanifest" />\n'
        '<meta name="apple-mobile-web-app-title" content="mit panel" />\n'
        '<title>MIT Panel</title>\n'
        f'<script type="module" crossorigin src="{base}/assets/index-abc.js"></script>\n'
        f'<link rel="stylesheet" crossorigin href="{base}/assets/index-abc.css">\n'
        '</head>\n<body><div id="root"></div></body>\n</html>\n',
        encoding="utf-8",
    )
    (tmp_path / "favicon.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (tmp_path / "manifest.webmanifest").write_text(
        '{"name":"mit panel","short_name":"mit panel","start_url":"login","scope":"./"}', encoding="utf-8"
    )
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index-abc.js").write_text("console.log(1)")
    return tmp_path


@pytest.fixture()
def built(tmp_path, monkeypatch, rs):
    build = _index(tmp_path)
    monkeypatch.setattr(app_module, "_public_files", app_module._public_root_files(build))
    monkeypatch.setattr(app_module, "index_html_path", build / "index.html")
    monkeypatch.setattr(app_module, "_rendered_stamp", None)
    static = next(r for r in app.routes if getattr(r, "name", None) == "static").app
    monkeypatch.setattr(static, "all_directories", [build / "assets"])
    return TestClient(app, raise_server_exceptions=False)


def _brand_of(page):
    match = re.search(r"<script>window\.__BRAND__=(.*?)</script>", page, re.S)
    assert match, "no __BRAND__ in the page"
    return json.loads(match.group(1))


def test_a_reseller_page_carries_no_trace_of_the_panels_path_or_of_mit(built, tier):
    tier["env"].execute("UPDATE resellers SET theme = 'green', brand_name = 'Acme VPN' WHERE admin_id = ?", (tier["boss"],))
    response = built.get("/r/boss/login")
    page = response.text
    assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"
    assert f"/{config.URLPATH}/" not in page and f"/{config.URLPATH}\"" not in page
    assert 'window.__APP_BASE__="/r/boss"' in page
    assert '/r/boss/assets/index-abc.js' in page and '/r/boss/manifest.webmanifest' in page
    assert "<title>Acme VPN</title>" in page and "MIT Panel" not in page and "mit panel" not in page
    assert '<html lang="en" class="theme-green">' in page
    assert page.index("__APP_BASE__") < page.index("<meta charset")  # first thing in <head>
    assert page.index("__BRAND__") < page.index("<meta charset")
    brand = _brand_of(page)
    assert brand == {
        "brand_name": "Acme VPN", "has_logo": False, "logo_url": None, "theme": "green",
        "bf": {"enabled": False, "ends_at": None},
    }
    # no logo: the default icons stay, but under the reseller's own address
    assert 'href="/r/boss/favicon.png"' in page


def test_a_logo_becomes_the_pages_icon(built, tier, tmp_path, monkeypatch):
    from backend.utils import reseller_logos
    from tests.reseller_support import png

    reseller.set_logo(tier["boss"], png())
    page = built.get("/r/boss/").text
    brand = _brand_of(page)
    assert brand["has_logo"] is True and brand["logo_url"].startswith("/dashboard/reseller-logo/boss?v=")
    icon = f'href="/r/boss{brand["logo_url"]}"'
    assert f'<link rel="icon" {icon}>' in page and f'<link rel="apple-touch-icon" {icon}>' in page
    assert "favicon.png" not in page
    # the page follows a change at once (the cache is keyed by what is rendered)
    reseller.clear_logo(tier["boss"])
    assert _brand_of(built.get("/r/boss/").text)["has_logo"] is False


def test_a_hostile_brand_name_cannot_break_out_of_the_page(built, tier):
    evil = 'x</script><script>alert(1)</script>&"<!--'
    tier["env"].execute("UPDATE resellers SET brand_name = ? WHERE admin_id = ?", (evil, tier["boss"]))
    page = built.get("/r/boss/login").text
    assert "alert(1)</script>" not in page and "<script>alert" not in page
    assert _brand_of(page)["brand_name"] == evil  # the JSON still round-trips exactly
    assert "<title>x&lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt;&amp;&quot;&lt;!--</title>" in page
    # every <script> that was opened is closed by its own, nothing else sneaks in
    assert page.count("<script") == page.count("</script>")


def test_an_unknown_theme_in_the_row_falls_back_to_a_known_class(built, tier):
    tier["env"].execute("UPDATE resellers SET theme = 'x\" onload=\"1' WHERE admin_id = ?", (tier["boss"],))
    assert '<html lang="en" class="theme-purple">' in built.get("/r/boss/").text


def test_the_main_address_keeps_its_page_and_only_learns_where_it_lives(built, tier):
    page = built.get(f"{P}/login").text
    assert f'window.__APP_BASE__="{P}"' in page and "__BRAND__" not in page
    assert f'{P}/assets/index-abc.js' in page and "<title>MIT Panel</title>" in page
    assert 'class="theme-' not in page
    original = (app_module.index_html_path).read_text(encoding="utf-8")
    assert page.replace(f'<script>window.__APP_BASE__="{P}"</script>', "", 1) == original


def test_assets_and_public_files_work_on_both_addresses(built, tier):
    for base in (P, "/r/boss"):
        js = built.get(f"{base}/assets/index-abc.js")
        assert js.status_code == 200 and js.text == "console.log(1)", base
        assert "immutable" in js.headers["cache-control"]
        icon = built.get(f"{base}/favicon.png")
        assert icon.status_code == 200 and icon.content.startswith(b"\x89PNG"), base
    manifest = built.get("/r/boss/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    body = manifest.json()
    assert body["name"] == body["short_name"] == "boss" and body["start_url"] == "login"
    assert config.URLPATH not in manifest.text
    # the main address keeps serving the file exactly as built
    assert built.get(f"{P}/manifest.webmanifest").json()["name"] == "mit panel"


def test_a_revoked_slug_serves_nothing(built, tier):
    asyncio.run(reseller.revoke(tier["boss"]))
    for path in ("/r/boss/", "/r/boss/assets/index-abc.js", "/r/boss/manifest.webmanifest"):
        assert built.get(path).status_code == 404, path


def test_a_slug_revoked_after_the_middleware_looked_is_still_a_404(built, tier, monkeypatch):
    monkeypatch.setattr(reseller, "branding_for_slug", lambda slug: None)
    assert built.get("/r/boss/login").status_code == 404
    assert built.get("/r/boss/manifest.webmanifest").status_code == 404


# ------------------------------------------------------------------ signing in


def login(client, base, username, password=PASSWORD):
    return client.post(f"{base}/login", data={"username": username, "password": password})


def test_a_member_is_sent_to_their_resellers_address(client, tier):
    refused = login(client, P, "mine")
    assert refused.status_code == 403
    body = refused.json()
    assert body["detail"] == "reseller_link" and body["message"] == RESELLER_LINK_MESSAGE == "لطفاً از لینک پنل نماینده‌ی خود وارد شوید"
    assert body["success"] is False and "access_token" not in refused.text
    # the password is checked first: a wrong one learns nothing about membership
    assert login(client, P, "mine", "wrong-password").status_code == 401


def test_login_on_the_matching_address(client, tier):
    ok = login(client, "/r/boss", "mine")
    assert ok.status_code == 200 and ok.json()["data"]["access_token"]
    assert "branding" not in ok.json()["data"]
    own = login(client, "/r/boss", "boss")
    assert own.status_code == 200 and own.json()["data"]["branding"]["brand_name"] == "boss"
    on_main = login(client, P, "boss")  # the reseller themself may use either address
    assert on_main.status_code == 200 and on_main.json()["data"]["branding"]["theme"] == "purple"


def test_login_with_a_non_member_is_unchanged_on_the_main_address(client, tier):
    ok = login(client, P, "plain")
    assert ok.status_code == 200
    assert set(ok.json()["data"]) == {"access_token", "token_type"}
    assert login(client, P, config.ADMIN_USERNAME, config.ADMIN_PASSWORD).status_code == 200


def test_everyone_else_gets_the_plain_wrong_password_answer_on_a_slug(client, tier):
    answers = [
        login(client, "/r/boss", "theirs"),                                   # another reseller's member
        login(client, "/r/boss", "rival"),                                    # another reseller
        login(client, "/r/boss", "plain"),                                    # not part of any reseller
        login(client, "/r/boss", config.ADMIN_USERNAME, config.ADMIN_PASSWORD),  # the superadmin
        login(client, "/r/boss", "ghost"),                                    # nobody
        login(client, "/r/boss", "mine", "wrong-password"),                   # a member, wrong password
    ]
    for answer in answers[:5]:
        assert answer.status_code == 401
    assert answers[5].status_code == 401
    assert len({a.text for a in answers}) == 1
    assert login(client, "/r/rival", "mine").status_code == 401


def test_a_detached_member_signs_in_on_the_main_address_again(client, tier):
    asyncio.run(reseller.detach(tier["boss"], tier["mine"]))
    assert login(client, P, "mine").status_code == 200
    assert login(client, "/r/boss", "mine").status_code == 401


# ------------------------------------------------------------------ every later request


def banner(client, base, who, role="admin"):
    """An endpoint that asks for nothing but a signed-in admin."""
    return client.get(f"{base}/dashboard/banner/1", headers=token(who, role))


def test_a_members_token_is_refused_on_the_main_address_with_reseller_link(client, tier):
    response = banner(client, P, "mine")
    assert response.status_code == 403 and response.json() == {"detail": "reseller_link"}
    for path in (f"{P}/dashboard/", f"{P}/reseller/me", f"{P}/superadmin/admins"):
        assert client.get(path, headers=token("mine")).status_code == 403, path


def test_the_tokens_that_may_use_each_address(client, tier):
    allowed = {  # (address, who) -> the request got past authentication (the banner is simply not there: 404)
        (P, "plain"): True, (P, "boss"): True, (P, "root"): True,
        ("/r/boss", "mine"): True, ("/r/boss", "boss"): True,
        ("/r/boss", "theirs"): False, ("/r/boss", "rival"): False, ("/r/boss", "plain"): False,
        ("/r/boss", "root"): False, ("/r/rival", "mine"): False, ("/r/rival", "theirs"): True,
    }
    for (base, who), may in allowed.items():
        role = "superadmin" if who == "root" else "admin"
        response = banner(client, base, who, role)
        assert (response.status_code == 404) is may, (base, who, response.status_code)
        if not may:
            assert response.status_code == 401 and response.json()["detail"] == "Could not validate credentials", (base, who)


def test_the_superadmin_dependency_follows_the_same_rule(client, tier):
    assert client.get(f"{P}/superadmin/resellers", headers=token("root", "superadmin")).status_code == 200
    assert client.get("/r/boss/superadmin/resellers", headers=token("root", "superadmin")).status_code == 401
    assert client.get("/r/boss/superadmin/resellers", headers=token("mine")).status_code == 403  # a member is no superadmin
    assert client.get("/r/boss/superadmin/resellers", headers=token("plain")).status_code == 401


def test_the_reseller_api_works_on_the_resellers_own_address(client, tier):
    assert client.get("/r/boss/reseller/me", headers=token("boss")).status_code == 200
    assert client.get("/r/rival/reseller/me", headers=token("boss")).status_code == 401
    assert client.get(f"{P}/reseller/me", headers=token("boss")).status_code == 200


def test_a_revoked_resellers_old_member_is_just_an_admin_again(client, tier):
    asyncio.run(reseller.revoke(tier["boss"]))
    assert banner(client, P, "mine").json()["message"] == "No banner set"  # signed in, simply no banner
    gone = banner(client, "/r/boss", "mine")  # no such address any more
    assert gone.status_code == 404 and gone.json() == {"detail": "Not Found"}


def test_service_credentials_are_not_accepted_through_a_reseller_address(client, tier):
    headers = {"X-Bot-Api-Key": config.BOT_API_KEY}
    assert client.get(f"{P}/bot/panels", headers=headers).status_code == 200
    assert client.get("/r/boss/bot/panels", headers=headers).status_code == 403
    assert client.post("/r/boss/agent/heartbeat", headers={"X-Agent-Token": "x"}, content=b"{}").status_code == 401


def test_with_no_resellers_every_login_and_token_works_on_the_main_address(client, rs):
    rs.admin("solo")
    rs.execute("UPDATE admins SET hashed_password = ?", (_HASH,))
    assert login(client, P, "solo").status_code == 200
    assert banner(client, P, "solo").status_code == 404
    assert banner(client, P, "root", "superadmin").status_code == 404


def test_main_brand_preserves_old_bookmarks_and_member_passwords(built, tier):
    reseller.update_settings(tier["boss"], {"branding_enabled": False})
    page = built.get("/r/boss/login")
    assert page.status_code == 200 and "window.__BRAND__" not in page.text
    assert built.get("/r/boss/manifest.webmanifest").json()["name"] == "mit panel"
    for base in (P, "/r/boss"):
        assert login(built, base, "mine").status_code == 200
    assert login(built, "/r/boss", "theirs").status_code == 401
    reseller.update_settings(tier["boss"], {"branding_enabled": True})
    assert login(built, P, "mine").status_code == 403
