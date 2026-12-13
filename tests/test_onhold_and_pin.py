"""«Validity from first connection» (Marzban on-hold users) and pinned users.

On hold: a user created that way is sent to Marzban as `on_hold` with a
duration and no expiry, is shown as enabled-but-waiting, survives edits and
toggles without turning into an unlimited active user, and is deleted (volume
returned) by a daily cleanup once it has waited 60 days without connecting -
and only then, only when the panel itself was read successfully.

Pins: per-admin, idempotent, capped at 200, handed to the dashboard.
"""

import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.api.public import routers as public_routers
from backend.bot import onhold_cleanup, texts
from backend.config import config
from backend.db import crud
from backend.db.model import Admins, Panels
from backend.schema._input import ClientInput, ClientUpdateInput
from backend.services import task_handler
from backend.services.marzban.api import APIService, MarzbanAPIError

GB = 1024**3
DAY = 86400


# ------------------------------------------------------------------ helpers


@pytest.fixture()
def reseller(db_session, marzban_panel, ledger):
    """A non-tracked Marzban reseller with quota to spare, on a bot database
    that lives in a temp directory."""
    db_session.add(
        Admins(
            username="matinsh",
            hashed_password="x",
            is_active=True,
            panel=marzban_panel.name,
            marzban_password="mp",
            marzban_all_inbounds=False,
            traffic=500 * GB,
            initial_traffic=500 * GB,
            telegram_id=4242,
            delete_return_traffic=False,
        )
    )
    db_session.commit()
    return crud.get_admin_by_username(db_session, "matinsh")


def _new_user(name="alice", **extra):
    fields = dict(email=name, id="uuid", sub_id="sub", total=10 * GB, expiry_time=0)
    fields.update(extra)
    return ClientInput(**fields)


def _update(name="alice", **extra):
    fields = dict(email=name, enable=True, expiry_time=0, total=10 * GB, sub_id="sub")
    fields.update(extra)
    return ClientUpdateInput(**fields)


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self):
        self.calls = []

    def _record(self, method, url, kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        return FakeResponse(200, {})

    def post(self, url, **kwargs):
        return self._record("POST", url, kwargs)

    def put(self, url, **kwargs):
        return self._record("PUT", url, kwargs)


@pytest.fixture()
def wire(monkeypatch):
    """An APIService whose HTTP session records the request instead of sending it."""

    async def login(self):
        self.token = "t"
        self.headers = {"Authorization": "Bearer t"}

    monkeypatch.setattr(APIService, "_login", login)

    def make(inbounds=None):
        svc = APIService("http://panel.test", "admin", "pw", inbounds=inbounds or {"vless": ["in1"]})
        svc.session = FakeSession()
        return svc

    return make


# ------------------------------------------------------- the create request


def test_on_hold_seconds_table():
    in_ten_days = int((time.time() + 10 * DAY) * 1000)
    assert _new_user(on_hold=True, on_hold_days=10).on_hold_seconds() == 10 * DAY
    # Not asked for: an expiry alone never means on hold.
    assert _new_user(on_hold=False, on_hold_days=10).on_hold_seconds() == 0
    assert _new_user(expiry_time=in_ten_days).on_hold_seconds() == 0
    # Asked for, but nothing to count: an ordinary create.
    assert _new_user(on_hold=True).on_hold_seconds() == 0
    # Days derived from the expiry the form would have sent.
    assert _new_user(on_hold=True, expiry_time=in_ten_days).on_hold_seconds() == 10 * DAY
    # An expiry in the past is not "days > 0".
    past = int((time.time() - 3 * DAY) * 1000)
    assert _new_user(on_hold=True, expiry_time=past).on_hold_seconds() == 0


def test_on_hold_days_are_bounded():
    with pytest.raises(ValueError):
        _new_user(on_hold=True, on_hold_days=0)
    with pytest.raises(ValueError):
        _new_user(on_hold=True, on_hold_days=100000)


def test_on_hold_create_sends_status_on_hold_without_expiry(wire):
    svc = wire()
    asyncio.run(svc.create_user(_new_user(on_hold=True, on_hold_days=30)))
    body = svc.session.calls[0]["json"]
    assert body["status"] == "on_hold"
    assert body["expire"] == 0
    assert body["on_hold_expire_duration"] == 30 * DAY
    # on_hold_timeout would activate the user on a date: it must stay unset.
    assert body["on_hold_timeout"] is None


def test_ordinary_create_payload_is_unchanged(wire):
    svc = wire()
    expiry_ms = int((time.time() + 5 * DAY) * 1000)
    asyncio.run(svc.create_user(_new_user(expiry_time=expiry_ms)))
    body = svc.session.calls[0]["json"]
    assert body["status"] == "active"
    assert body["expire"] == expiry_ms // 1000
    assert body["on_hold_expire_duration"] == 0
    assert body["on_hold_timeout"] is None


def test_on_hold_without_days_creates_an_ordinary_user(wire):
    svc = wire()
    asyncio.run(svc.create_user(_new_user(on_hold=True)))
    body = svc.session.calls[0]["json"]
    assert (body["status"], body["expire"], body["on_hold_expire_duration"]) == ("active", 0, 0)


def test_update_payload_default_and_on_hold(wire):
    svc = wire()
    asyncio.run(svc.update_user("alice", _update()))
    plain = svc.session.calls[0]["json"]
    assert plain["status"] == "active" and "expire" in plain
    assert "on_hold_expire_duration" not in plain

    asyncio.run(svc.update_user("alice", _update(), on_hold_seconds=7 * DAY))
    held = svc.session.calls[1]["json"]
    assert held["status"] == "on_hold"
    assert held["on_hold_expire_duration"] == 7 * DAY
    assert "expire" not in held  # Marzban sets it on the first connection

    # Turning a user off is never turned back into on hold.
    asyncio.run(svc.update_user("alice", _update(enable=False), on_hold_seconds=7 * DAY))
    assert svc.session.calls[2]["json"]["status"] == "disabled"


# ------------------------------------------------- creating through the panel


def _marzban_create(monkeypatch, created):
    async def get_user(_self, username):
        return {"detail": "User not found"}

    async def create(_self, payload):
        created.append(payload)
        return 200

    monkeypatch.setattr(APIService, "get_user", get_user)
    monkeypatch.setattr(APIService, "create_user", create)


def test_on_hold_create_is_tracked_for_the_cleanup(db_session, reseller, ledger, monkeypatch):
    created = []
    _marzban_create(monkeypatch, created)

    result = asyncio.run(
        task_handler.add_new_user("matinsh", _new_user("alice", on_hold=True, on_hold_days=30), db_session)
    )

    assert getattr(result, "success", False) is True
    assert created[0].on_hold is True
    rows = ledger.list_onhold_users()
    assert [(r["panel"], r["username"], r["owner"], r["data_limit"], r["warned_at"]) for r in rows] == [
        ("panel-one", "alice", "matinsh", 10 * GB, None)
    ]
    # Charged like any other create.
    db_session.refresh(reseller)
    assert reseller.traffic == 490 * GB


def test_ordinary_create_is_not_tracked(db_session, reseller, ledger, monkeypatch):
    created = []
    _marzban_create(monkeypatch, created)

    asyncio.run(task_handler.add_new_user("matinsh", _new_user("alice"), db_session))
    # Asked for, but without days it is an ordinary create too.
    asyncio.run(task_handler.add_new_user("matinsh", _new_user("bob", on_hold=True), db_session))

    assert len(created) == 2
    assert ledger.list_onhold_users() == []


def test_other_panel_types_ignore_the_option(db_session, ledger, monkeypatch):
    db_session.add(Panels(panel_type="3x-ui", name="xui", url="http://x.test", username="u", password="p", token="t"))
    db_session.add(
        Admins(username="xuser", hashed_password="x", is_active=True, panel="xui",
               traffic=500 * GB, initial_traffic=500 * GB)
    )
    db_session.commit()
    sent = []

    class FakeSanaei:
        def __init__(self, admin_username, db):
            pass

        async def get_client_by_email(self, email):
            return None

        async def add_client_to_panel(self, user_input):
            sent.append(user_input)
            return True

    monkeypatch.setattr(task_handler, "SanaeiAdminTaskService", FakeSanaei)

    result = asyncio.run(
        task_handler.add_new_user("xuser", _new_user("alice", on_hold=True, on_hold_days=30), db_session)
    )

    assert getattr(result, "success", False) is True
    assert len(sent) == 1
    assert ledger.list_onhold_users() == []


# --------------------------------------------------------- the user list


def test_user_list_shows_on_hold_as_enabled_and_waiting(monkeypatch):
    async def get_users(_self):
        return {"users": [
            {"username": "waiting", "status": "on_hold", "on_hold_expire_duration": 10 * DAY + 5,
             "data_limit": GB, "used_traffic": 0},
            {"username": "live", "status": "active", "data_limit": GB, "used_traffic": 5,
             "expire": 2_000_000_000, "online_at": "2026-12-01T10:00:00"},
            {"username": "off", "status": "disabled", "data_limit": GB, "used_traffic": 0,
             "on_hold_expire_duration": 5 * DAY},
        ]}

    monkeypatch.setattr(APIService, "get_users", get_users)
    users = {u.username: u for u in asyncio.run(task_handler._read_marzban_users("http://p.test", "a", "b"))}

    assert (users["waiting"].status, users["waiting"].on_hold, users["waiting"].on_hold_days) == (True, True, 11)
    assert users["waiting"].expiry_date_unix is None
    assert (users["live"].status, users["live"].on_hold, users["live"].on_hold_days) == (True, False, None)
    # A disabled user is not "waiting", whatever duration Marzban remembers.
    assert (users["off"].status, users["off"].on_hold, users["off"].on_hold_days) == (False, False, None)


# ------------------------------------------- editing and toggling on-hold users


@pytest.fixture()
def marzban_user(monkeypatch):
    """The user Marzban reports to the update, and the update calls it receives."""
    state = {"user": {}, "calls": []}

    async def get_user(_self, username):
        return {"username": username, "data_limit": 10 * GB, "used_traffic": 0,
                "admin": {"username": "matinsh"}, **state["user"]}

    async def update_user(_self, username, payload, **kwargs):
        state["calls"].append((username, payload, kwargs))
        return 200

    monkeypatch.setattr(APIService, "get_user", get_user)
    monkeypatch.setattr(APIService, "update_user", update_user)
    return state


def _edit(db_session, update):
    return asyncio.run(task_handler.update_a_user("matinsh", "alice", update, db_session))


def test_editing_an_on_hold_user_keeps_it_on_hold(db_session, reseller, marzban_user):
    marzban_user["user"] = {"status": "on_hold", "on_hold_expire_duration": 30 * DAY}

    result = _edit(db_session, _update())

    assert getattr(result, "success", False) is True
    assert marzban_user["calls"][0][2] == {"on_hold_seconds": 30 * DAY}


def test_a_new_length_replaces_the_stored_one(db_session, reseller, marzban_user):
    marzban_user["user"] = {"status": "on_hold", "on_hold_expire_duration": 30 * DAY}

    _edit(db_session, _update(on_hold_days=45))

    assert marzban_user["calls"][0][2] == {"on_hold_seconds": 45 * DAY}


def test_turning_an_on_hold_user_off_disables_it(db_session, reseller, marzban_user):
    marzban_user["user"] = {"status": "on_hold", "on_hold_expire_duration": 30 * DAY}

    result = _edit(db_session, _update(enable=False))

    assert getattr(result, "success", False) is True
    assert marzban_user["calls"][0][2] == {}  # no hold: it really is disabled


def test_turning_a_never_connected_disabled_user_back_on_restores_on_hold(db_session, reseller, marzban_user):
    marzban_user["user"] = {"status": "disabled", "on_hold_expire_duration": 30 * DAY,
                            "expire": None, "online_at": None}

    _edit(db_session, _update(enable=True))

    assert marzban_user["calls"][0][2] == {"on_hold_seconds": 30 * DAY}


@pytest.mark.parametrize(
    "user, update",
    [
        # It connected once: it has an expiry and is an ordinary user now.
        ({"status": "disabled", "on_hold_expire_duration": 30 * DAY, "expire": 2_000_000_000}, {}),
        ({"status": "disabled", "on_hold_expire_duration": 30 * DAY, "online_at": "2026-12-01T00:00:00"}, {}),
        ({"status": "disabled", "on_hold_expire_duration": 30 * DAY, "used_traffic": 5}, {}),
        # The admin typed an explicit expiry: they want an active user with it.
        ({"status": "disabled", "on_hold_expire_duration": 30 * DAY},
         {"expiry_time": int((time.time() + 9 * DAY) * 1000)}),
        # Never on hold at all.
        ({"status": "disabled", "on_hold_expire_duration": 0}, {}),
        ({"status": "active", "on_hold_expire_duration": 0, "expire": 2_000_000_000}, {}),
        ({"status": "active", "on_hold_expire_duration": 30 * DAY, "expire": 2_000_000_000}, {}),
    ],
)
def test_ordinary_users_are_updated_as_before(db_session, reseller, marzban_user, user, update):
    marzban_user["user"] = user

    result = _edit(db_session, _update(**update))

    assert getattr(result, "success", False) is True
    assert marzban_user["calls"][0][2] == {}


# ------------------------------------------------------------- the cleanup

NOW = datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc)


def _row(days_old, warned=False, owner="matinsh", username="alice", panel="panel-one"):
    return {
        "panel": panel, "username": username, "owner": owner,
        "created_at": (NOW - timedelta(days=days_old)).isoformat(),
        "data_limit": 10 * GB,
        "warned_at": NOW.isoformat() if warned else None,
    }


def _panel_user(**fields):
    user = {"username": "alice", "status": "on_hold", "used_traffic": 0, "online_at": None,
            "data_limit": 10 * GB, "on_hold_expire_duration": 30 * DAY, "admin": {"username": "matinsh"}}
    user.update(fields)
    return user


@pytest.mark.parametrize(
    "days_old, warned, user, action",
    [
        (10, False, _panel_user(), "keep"),
        (52, False, _panel_user(), "keep"),
        (53, False, _panel_user(), "warn"),
        (59, False, _panel_user(), "warn"),
        (59, True, _panel_user(), "keep"),
        (60, True, _panel_user(), "delete"),
        (75, False, _panel_user(), "delete"),
        (70, False, None, "drop"),
        (70, False, _panel_user(online_at="2026-12-01T10:00:00"), "drop"),
        (70, False, _panel_user(used_traffic=1), "drop"),
        (70, False, _panel_user(status="active"), "drop"),
        (70, False, _panel_user(status="disabled"), "drop"),
        (70, False, _panel_user(admin={"username": "someone_else"}), "drop"),
        (70, False, _panel_user(admin={"username": "MatinSh"}), "delete"),
    ],
)
def test_decision_table(days_old, warned, user, action):
    decision = onhold_cleanup.decide(_row(days_old, warned), user, NOW, 60, 7)
    assert decision.action == action


def test_warning_counts_the_days_left():
    assert onhold_cleanup.decide(_row(53), _panel_user(), NOW, 60, 7).days_left == 7
    assert onhold_cleanup.decide(_row(58.5), _panel_user(), NOW, 60, 7).days_left == 2
    assert onhold_cleanup.decide(_row(59.9), _panel_user(), NOW, 60, 7).days_left == 1


def test_the_limits_are_settings_with_sane_fallbacks(monkeypatch):
    from backend.utils import settings_store

    assert settings_store.DEFAULTS["onhold_cleanup_days"] == 60
    assert settings_store.DEFAULTS["onhold_warn_days"] == 7
    assert onhold_cleanup.limits() == (60, 7)
    monkeypatch.setattr(settings_store, "get_settings", lambda: {"onhold_cleanup_days": 30, "onhold_warn_days": 3})
    assert onhold_cleanup.limits() == (30, 3)
    monkeypatch.setattr(settings_store, "get_settings", lambda: {"onhold_cleanup_days": "x", "onhold_warn_days": 99})
    assert onhold_cleanup.limits() == (60, 7)


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))


class FakePanel:
    """Marzban as the cleanup sees it: users by name, and what was deleted."""

    def __init__(self, monkeypatch, users):
        self.users = dict(users)
        self.deleted = []
        self.read_error = None

        async def get_billing_user(_self, username):
            if self.read_error:
                raise self.read_error
            return self.users.get(username)

        async def get_user(_self, username):
            return self.users.get(username) or {"detail": "User not found"}

        async def delete_user(_self, username):
            self.deleted.append(username)
            self.users.pop(username, None)
            return 200

        monkeypatch.setattr(APIService, "get_billing_user", get_billing_user)
        monkeypatch.setattr(APIService, "get_user", get_user)
        monkeypatch.setattr(APIService, "delete_user", delete_user)


@pytest.fixture()
def fast(monkeypatch):
    monkeypatch.setattr(onhold_cleanup, "BETWEEN_USERS", 0)


def _track(ledger, days_old, username="alice", warned=False, owner="matinsh"):
    row = _row(days_old, warned, owner, username)
    ledger.record_onhold_user(row["panel"], username, owner, row["data_limit"], row["created_at"])
    if warned:
        ledger.mark_onhold_warned(row["panel"], username)


def _run(bot, **kwargs):
    return asyncio.run(onhold_cleanup.run_once(bot, NOW, **kwargs))


def test_sixty_days_deletes_and_returns_the_volume(db_session, reseller, ledger, monkeypatch, fast):
    panel = FakePanel(monkeypatch, {"alice": _panel_user()})
    _track(ledger, 60)
    crud.record_marzban_user(db_session, "alice", "matinsh", 10 * GB)
    bot = FakeBot()

    summary = _run(bot)

    assert summary["deleted"] == 1
    assert panel.deleted == ["alice"]
    assert ledger.list_onhold_users() == []
    assert crud.get_marzban_user(db_session, "matinsh", "alice") is None
    db_session.refresh(reseller)
    # delete_return_traffic is off for this reseller, yet this deletion was not
    # theirs to make: the unused volume still goes back, once.
    assert reseller.traffic == 510 * GB
    assert len(bot.sent) == 1
    chat_id, text = bot.sent[0]
    assert chat_id == 4242
    assert "alice" in text and "10.00" in text and "60" in text


def test_the_volume_is_returned_once_when_the_account_returns_it_anyway(db_session, reseller, ledger, monkeypatch, fast):
    reseller.delete_return_traffic = True
    db_session.commit()
    FakePanel(monkeypatch, {"alice": _panel_user()})
    _track(ledger, 61)

    _run(FakeBot())

    db_session.refresh(reseller)
    assert reseller.traffic == 510 * GB


def test_a_metered_reseller_gets_no_balance_change_and_a_plain_notice(db_session, reseller, ledger, monkeypatch, fast):
    from backend.bot import metering

    monkeypatch.setattr(metering, "is_metered", lambda admin_id: True)
    FakePanel(monkeypatch, {"alice": _panel_user()})
    _track(ledger, 60)
    bot = FakeBot()

    _run(bot)

    db_session.refresh(reseller)
    assert reseller.traffic == 500 * GB
    assert bot.sent[0][1] == texts.ONHOLD_DELETED_NO_RETURN.format(username="alice", days=60)


def test_fifty_nine_days_deletes_nothing(db_session, reseller, ledger, monkeypatch, fast):
    panel = FakePanel(monkeypatch, {"alice": _panel_user()})
    _track(ledger, 59, warned=True)

    summary = _run(FakeBot())

    assert summary["kept"] == 1
    assert panel.deleted == []
    assert len(ledger.list_onhold_users()) == 1
    db_session.refresh(reseller)
    assert reseller.traffic == 500 * GB


def test_the_warning_goes_out_once(db_session, reseller, ledger, monkeypatch, fast):
    panel = FakePanel(monkeypatch, {"alice": _panel_user()})
    _track(ledger, 55)
    bot = FakeBot()

    first = _run(bot)
    second = _run(bot)

    assert (first["warned"], second["warned"], second["kept"]) == (1, 0, 1)
    assert len(bot.sent) == 1
    chat_id, text = bot.sent[0]
    assert chat_id == 4242
    assert text == texts.ONHOLD_WARNING.format(username="alice", days_left=5)
    assert ledger.list_onhold_users()[0]["warned_at"] is not None
    assert panel.deleted == []


def test_a_failed_warning_is_retried_on_the_next_pass(db_session, reseller, ledger, monkeypatch, fast):
    FakePanel(monkeypatch, {"alice": _panel_user()})
    _track(ledger, 55)

    class Down(FakeBot):
        async def send_message(self, *args, **kwargs):
            raise RuntimeError("telegram is down")

    assert _run(Down())["failed"] == 1
    assert ledger.list_onhold_users()[0]["warned_at"] is None
    assert _run(FakeBot())["warned"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"online_at": "2026-12-12T10:00:00"},
        {"used_traffic": 123},
        {"status": "active"},
        {"status": "disabled"},
    ],
    ids=["connected", "used_traffic", "active", "disabled"],
)
def test_a_user_that_is_no_longer_waiting_is_never_deleted(db_session, reseller, ledger, monkeypatch, fast, change):
    panel = FakePanel(monkeypatch, {"alice": _panel_user(**change)})
    _track(ledger, 90)
    bot = FakeBot()

    summary = _run(bot)

    assert summary["dropped"] == 1
    assert panel.deleted == [] and bot.sent == []
    assert ledger.list_onhold_users() == []
    db_session.refresh(reseller)
    assert reseller.traffic == 500 * GB


def test_a_user_gone_from_the_panel_just_loses_its_row(db_session, reseller, ledger, monkeypatch, fast):
    panel = FakePanel(monkeypatch, {})
    _track(ledger, 90)
    bot = FakeBot()

    summary = _run(bot)

    assert summary["dropped"] == 1
    assert panel.deleted == [] and bot.sent == []
    assert ledger.list_onhold_users() == []


def test_an_unreadable_panel_deletes_nothing(db_session, reseller, ledger, monkeypatch, fast):
    panel = FakePanel(monkeypatch, {"alice": _panel_user(), "bob": _panel_user(username="bob")})
    panel.read_error = MarzbanAPIError("panel timed out")
    _track(ledger, 90)
    _track(ledger, 90, username="bob")
    bot = FakeBot()

    summary = _run(bot)

    assert summary["unreadable"] == {"panel-one"}
    assert summary["deleted"] == summary["dropped"] == 0
    assert panel.deleted == [] and bot.sent == []
    assert len(ledger.list_onhold_users()) == 2
    db_session.refresh(reseller)
    assert reseller.traffic == 500 * GB


def test_one_failing_user_does_not_stop_the_others(db_session, reseller, ledger, monkeypatch, fast):
    panel = FakePanel(monkeypatch, {"alice": _panel_user(), "bob": _panel_user(username="bob")})
    _track(ledger, 90)
    _track(ledger, 90, username="bob")
    real_delete = task_handler.delete_a_user

    async def flaky(admin_username, uuid, db, **kwargs):
        if uuid == "alice":
            raise RuntimeError("boom")
        return await real_delete(admin_username, uuid, db, **kwargs)

    monkeypatch.setattr(task_handler, "delete_a_user", flaky)

    summary = _run(FakeBot())

    assert (summary["failed"], summary["deleted"]) == (1, 1)
    assert panel.deleted == ["bob"]
    assert [r["username"] for r in ledger.list_onhold_users()] == ["alice"]


def test_an_owner_that_no_longer_exists_loses_the_row_without_a_delete(db_session, reseller, ledger, monkeypatch, fast):
    panel = FakePanel(monkeypatch, {"alice": _panel_user(admin={"username": "ghost"})})
    _track(ledger, 90, owner="ghost")

    _run(FakeBot())

    assert panel.deleted == []
    assert ledger.list_onhold_users() == []


def test_a_user_the_owner_cannot_delete_is_kept_for_tomorrow(db_session, reseller, ledger, monkeypatch, fast):
    reseller.is_active = False
    db_session.commit()
    panel = FakePanel(monkeypatch, {"alice": _panel_user()})
    _track(ledger, 90)
    bot = FakeBot()

    summary = _run(bot)

    assert summary["failed"] == 1
    assert panel.deleted == [] and bot.sent == []
    assert len(ledger.list_onhold_users()) == 1


def test_another_panels_users_are_not_touched_when_one_is_down(db_session, reseller, marzban_panel, ledger, monkeypatch, fast):
    db_session.add(Panels(panel_type="marzban", name="panel-two", url="http://two.test", username="s", password="p"))
    db_session.add(
        Admins(username="other", hashed_password="x", is_active=True, panel="panel-two",
               marzban_password="mp", traffic=0, initial_traffic=0)
    )
    db_session.commit()
    seen = {}

    async def get_billing_user(self, username):
        if "two.test" in self.url:
            raise MarzbanAPIError("down")
        seen[username] = True
        return _panel_user()

    async def get_user(_self, username):
        return _panel_user()

    async def delete_user(_self, username):
        return 200

    monkeypatch.setattr(APIService, "get_billing_user", get_billing_user)
    monkeypatch.setattr(APIService, "get_user", get_user)
    monkeypatch.setattr(APIService, "delete_user", delete_user)
    _track(ledger, 90)
    row = _row(90, owner="other", username="zed", panel="panel-two")
    ledger.record_onhold_user("panel-two", "zed", "other", GB, row["created_at"])

    summary = _run(FakeBot())

    assert summary["unreadable"] == {"panel-two"}
    assert summary["deleted"] == 1
    assert [r["username"] for r in ledger.list_onhold_users()] == ["zed"]


def test_the_daily_tick_runs_once_per_panel_and_day(db_session, reseller, ledger, monkeypatch, fast):
    panel = FakePanel(monkeypatch, {"alice": _panel_user()})
    _track(ledger, 20)
    reads = []
    real = onhold_cleanup.run_once

    async def counting(bot, now=None, panels=None):
        reads.append(panels)
        return await real(bot, now, panels)

    monkeypatch.setattr(onhold_cleanup, "run_once", counting)
    monkeypatch.setattr(onhold_cleanup, "RUN_HOUR", 0)

    asyncio.run(onhold_cleanup.tick(FakeBot()))
    asyncio.run(onhold_cleanup.tick(FakeBot()))

    assert reads == [{"panel-one"}]  # the second tick of the day did nothing
    assert panel.deleted == []


def test_a_panel_that_could_not_be_read_is_tried_again(db_session, reseller, ledger, monkeypatch, fast):
    panel = FakePanel(monkeypatch, {"alice": _panel_user()})
    panel.read_error = MarzbanAPIError("down")
    _track(ledger, 20)
    monkeypatch.setattr(onhold_cleanup, "RUN_HOUR", 0)

    asyncio.run(onhold_cleanup.tick(FakeBot()))
    panel.read_error = None
    called = []
    real = onhold_cleanup.run_once

    async def counting(bot, now=None, panels=None):
        called.append(panels)
        return await real(bot, now, panels)

    monkeypatch.setattr(onhold_cleanup, "run_once", counting)
    asyncio.run(onhold_cleanup.tick(FakeBot()))
    asyncio.run(onhold_cleanup.tick(FakeBot()))

    assert called == [{"panel-one"}]


def test_nothing_runs_before_the_daily_hour(ledger, monkeypatch):
    monkeypatch.setattr(onhold_cleanup, "RUN_HOUR", 24)
    _track(ledger, 90)

    async def boom(*args, **kwargs):
        raise AssertionError("the pass must not run yet")

    monkeypatch.setattr(onhold_cleanup, "run_once", boom)
    asyncio.run(onhold_cleanup.tick(FakeBot()))


def test_the_loop_never_raises(monkeypatch):
    attempts = []

    async def failing(bot):
        attempts.append(1)
        raise RuntimeError("boom")

    async def stop(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(onhold_cleanup, "tick", failing)
    monkeypatch.setattr(onhold_cleanup.asyncio, "sleep", stop)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(onhold_cleanup.run_onhold_cleanup(FakeBot()))
    assert attempts == [1]  # the failure was logged and swallowed, then it slept


def test_the_cleanup_is_registered_with_the_bot_supervisor():
    import inspect

    from backend.bot import service

    source = inspect.getsource(service._run_bot)
    assert 'run_onhold_cleanup' in source and '_supervised("onhold_cleanup"' in source


# ----------------------------------------------------------------- pinning


def test_pins_list_newest_first_and_are_idempotent(ledger):
    assert ledger.add_pin("matinsh", "alice") is True
    assert ledger.add_pin("matinsh", "bob") is True
    assert ledger.add_pin("matinsh", "alice") is True  # again: still one pin

    pins = ledger.list_pins("matinsh")
    # Pinning alice again did not move her: the first pin stands.
    assert [p["user_key"] for p in pins] == ["bob", "alice"]
    assert all(p["pinned_at"] for p in pins)

    ledger.remove_pin("matinsh", "alice")
    ledger.remove_pin("matinsh", "alice")  # again: nothing to do
    assert [p["user_key"] for p in ledger.list_pins("matinsh")] == ["bob"]


def test_pins_are_per_admin(ledger):
    ledger.add_pin("matinsh", "alice")
    ledger.add_pin("other", "alice")
    ledger.add_pin("other", "zed")

    ledger.remove_pin("other", "alice")

    assert [p["user_key"] for p in ledger.list_pins("matinsh")] == ["alice"]
    assert [p["user_key"] for p in ledger.list_pins("other")] == ["zed"]


def test_an_admin_can_pin_at_most_two_hundred_users(ledger):
    assert ledger.MAX_PINS_PER_ADMIN == 200
    for number in range(200):
        assert ledger.add_pin("matinsh", f"user{number}") is True

    assert ledger.add_pin("matinsh", "one-too-many") is False
    assert len(ledger.list_pins("matinsh")) == 200
    # Already pinned stays fine at the limit, and another admin is unaffected.
    assert ledger.add_pin("matinsh", "user7") is True
    assert ledger.add_pin("other", "one-too-many") is True
    # Room again after an unpin.
    ledger.remove_pin("matinsh", "user0")
    assert ledger.add_pin("matinsh", "one-too-many") is True


@pytest.fixture()
def http(ledger):
    from backend.app import app
    from backend.auth.auth import get_current_admin

    identity = {"role": "admin", "username": "matinsh"}
    app.dependency_overrides[get_current_admin] = lambda: identity
    client = TestClient(app, raise_server_exceptions=False)
    client.identity = identity
    client.url = f"/{config.URLPATH}/admin/pin"
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_current_admin, None)


def test_pin_endpoints_pin_and_unpin(http, ledger):
    first = http.post(http.url, json={"user_key": "alice"})
    again = http.post(http.url, json={"user_key": "alice"})
    assert first.status_code == again.status_code == 200
    assert [p["user_key"] for p in ledger.list_pins("matinsh")] == ["alice"]

    removed = http.delete(http.url, params={"user_key": "alice"})
    removed_again = http.delete(http.url, params={"user_key": "alice"})
    assert removed.status_code == removed_again.status_code == 200
    assert ledger.list_pins("matinsh") == []


def test_pin_endpoint_enforces_the_limit(http, ledger):
    for number in range(200):
        ledger.add_pin("matinsh", f"user{number}")

    refused = http.post(http.url, json={"user_key": "extra"})

    assert refused.status_code == 400
    assert refused.json()["success"] is False
    assert http.post(http.url, json={"user_key": "user3"}).status_code == 200


def test_pin_endpoint_rejects_bad_input_and_other_roles(http, ledger):
    assert http.post(http.url, json={"user_key": ""}).status_code == 422
    assert http.post(http.url, json={"user_key": "   "}).status_code == 400
    assert http.post(http.url, json={"user_key": "x" * 201}).status_code == 422

    http.identity["role"] = "observer"
    assert http.post(http.url, json={"user_key": "alice"}).status_code == 403
    assert http.delete(http.url, params={"user_key": "alice"}).status_code == 403
    assert ledger.list_pins("matinsh") == []


def test_a_superadmin_may_pin_for_themselves(http, ledger):
    http.identity.update(role="superadmin", username="root")

    assert http.post(http.url, json={"user_key": "alice"}).status_code == 200
    assert [p["user_key"] for p in ledger.list_pins("root")] == ["alice"]
    assert ledger.list_pins("matinsh") == []


def test_the_dashboard_carries_the_panel_type_and_only_the_callers_pins(db_session, reseller, ledger, monkeypatch):
    ledger.add_pin("matinsh", "alice")
    ledger.add_pin("other", "zed")

    async def users(admin_username, db, admin=None, panel=None):
        return None, []

    monkeypatch.setattr(public_routers, "get_all_users_from_panel", users)

    payload = asyncio.run(
        public_routers.read_dashboard_data(db_session, {"role": "admin", "username": "matinsh"})
    )

    assert payload.data["panel_type"] == "marzban"
    assert [p["user_key"] for p in payload.data["pinned"]] == ["alice"]


def test_the_dashboard_survives_an_unreadable_pin_table(db_session, reseller, ledger, monkeypatch):
    from backend.bot import db as bot_db

    def broken(_username):
        raise RuntimeError("no such table: pinned_users")

    async def users(admin_username, db, admin=None, panel=None):
        return None, []

    monkeypatch.setattr(public_routers, "get_all_users_from_panel", users)
    monkeypatch.setattr(bot_db, "list_pins", broken)

    payload = asyncio.run(
        public_routers.read_dashboard_data(db_session, {"role": "admin", "username": "matinsh"})
    )

    assert payload.data["pinned"] == []


def test_deleting_a_user_drops_their_pin(db_session, reseller, ledger, monkeypatch):
    ledger.add_pin("matinsh", "alice")
    ledger.add_pin("matinsh", "bob")
    FakePanel(monkeypatch, {"alice": _panel_user()})

    result = asyncio.run(task_handler.delete_a_user("matinsh", "alice", db_session))

    assert getattr(result, "success", False) is True
    assert [p["user_key"] for p in ledger.list_pins("matinsh")] == ["bob"]


def test_the_new_tables_are_created_idempotently(ledger):
    ledger.init_db()
    ledger.init_db()
    ledger.add_pin("matinsh", "alice")
    ledger.record_onhold_user("panel-one", "alice", "matinsh", GB)
    ledger.init_db()
    assert len(ledger.list_pins("matinsh")) == 1
    assert len(ledger.list_onhold_users()) == 1
