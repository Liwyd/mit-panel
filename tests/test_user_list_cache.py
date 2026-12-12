"""The sub-admin dashboard's per-admin Marzban user-list cache.

Marzban takes ~1.3s (more for a big admin) to list one admin's users, so the
list is cached: fresh for 15s, served while a background refresh runs until
120s, and always dropped after the admin changes something. What has to hold:
one fetch per admin at a time, no admin ever sees another's users, and a
fetch that began before a mutation can never put its pre-mutation answer back.
"""

import asyncio

import pytest

from backend.bot import suspend
from backend.api.admin import routers as admin_routers
from backend.db import crud
from backend.db.model import Admins
from backend.schema._input import ClientInput, ClientUpdateInput
from backend.services import task_handler, user_list_cache
from backend.services.marzban.api import APIService
from backend.services.user_list_cache import UserListCache, UserListKey

GB = 1024**3


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Source:
    """A loader whose answers and timing the test controls."""

    def __init__(self, *versions):
        self.versions = list(versions) or ["v1"]
        self.calls = 0
        self.gate: asyncio.Event | None = None
        self.fail: Exception | None = None

    def __call__(self):
        return self.load()

    async def load(self):
        self.calls += 1
        number = self.calls
        if self.gate is not None:
            await self.gate.wait()
        if self.fail is not None:
            raise self.fail
        return [self.versions[min(number, len(self.versions)) - 1]]


KEY = UserListKey(1, "http://panel.test/", 10, "reseller")


@pytest.fixture()
def clock():
    return Clock()


@pytest.fixture()
def cache(clock):
    return UserListCache(clock=clock)


async def settle():
    """Let tasks that were already scheduled run to completion."""
    for _ in range(5):
        await asyncio.sleep(0)


def test_a_fresh_entry_is_served_without_asking_marzban_again(cache, clock):
    source = Source("v1", "v2")

    async def scenario():
        first = await cache.get(KEY, source)
        clock.advance(14)
        second = await cache.get(KEY, source)
        return first, second

    first, second = asyncio.run(scenario())

    assert first == second == ["v1"]
    assert source.calls == 1


def test_a_stale_entry_is_served_at_once_and_refreshed_in_the_background(cache, clock):
    source = Source("old", "new")

    async def scenario():
        await cache.get(KEY, source)
        clock.advance(30)  # past fresh, within stale
        source.gate = asyncio.Event()  # the refresh now hangs
        served = await asyncio.wait_for(cache.get(KEY, source), timeout=1)
        await settle()
        during = source.calls
        source.gate.set()
        await settle()
        after = await cache.get(KEY, source)
        return served, during, after

    served, during, after = asyncio.run(scenario())

    assert served == ["old"]  # did not wait for the hung refresh
    assert during == 2  # the refresh had started
    assert after == ["new"]  # and replaced the entry
    assert source.calls == 2


def test_a_background_refresh_is_single_flight(cache, clock):
    source = Source("old", "new")

    async def scenario():
        await cache.get(KEY, source)
        clock.advance(30)
        source.gate = asyncio.Event()
        served = [await cache.get(KEY, source) for _ in range(5)]
        source.gate.set()
        await settle()
        return served

    served = asyncio.run(scenario())

    assert served == [["old"]] * 5
    assert source.calls == 2  # one initial fetch + exactly one refresh


def test_an_entry_past_the_stale_window_is_waited_for(cache, clock):
    source = Source("old", "new")

    async def scenario():
        await cache.get(KEY, source)
        clock.advance(121)
        return await cache.get(KEY, source)

    assert asyncio.run(scenario()) == ["new"]
    assert source.calls == 2


def test_concurrent_cold_callers_share_one_fetch(cache):
    source = Source("only")

    async def scenario():
        source.gate = asyncio.Event()
        waiting = [asyncio.create_task(cache.get(KEY, source)) for _ in range(6)]
        await settle()
        assert source.calls == 1
        source.gate.set()
        return await asyncio.gather(*waiting)

    results = asyncio.run(scenario())

    assert results == [["only"]] * 6
    assert source.calls == 1


def test_a_caller_that_goes_away_does_not_cancel_the_shared_fetch(cache):
    source = Source("kept")

    async def scenario():
        source.gate = asyncio.Event()
        impatient = asyncio.create_task(cache.get(KEY, source))
        patient = asyncio.create_task(cache.get(KEY, source))
        await settle()
        impatient.cancel()
        source.gate.set()
        return await patient

    assert asyncio.run(scenario()) == ["kept"]
    assert source.calls == 1


def test_a_failed_fetch_reaches_every_waiter_and_is_not_cached(cache):
    source = Source("ok")
    source.fail = RuntimeError("marzban is down")

    async def scenario():
        source.gate = asyncio.Event()
        waiting = [asyncio.create_task(cache.get(KEY, source)) for _ in range(3)]
        await settle()
        source.gate.set()
        outcomes = await asyncio.gather(*waiting, return_exceptions=True)
        source.fail = None
        recovered = await cache.get(KEY, source)
        return outcomes, recovered

    outcomes, recovered = asyncio.run(scenario())

    assert all(isinstance(o, RuntimeError) for o in outcomes)
    assert source.calls == 2  # three waiters, one failed fetch, then one good one
    assert recovered == ["ok"]


def test_invalidate_drops_the_admins_entries_on_every_panel(cache, clock):
    other_panel = UserListKey(2, "http://elsewhere.test/", 10, "reseller")
    bystander = UserListKey(1, "http://panel.test/", 11, "someone-else")
    sources = {KEY: Source("a"), other_panel: Source("b"), bystander: Source("c")}

    async def scenario():
        for key, source in sources.items():
            await cache.get(key, source)
        cache.invalidate("reseller")
        for key, source in sources.items():
            await cache.get(key, source)

    asyncio.run(scenario())

    assert sources[KEY].calls == 2
    assert sources[other_panel].calls == 2
    assert sources[bystander].calls == 1  # another admin keeps its entry


def test_a_fetch_started_before_a_mutation_cannot_repopulate_the_cache(cache):
    source = Source("before-mutation", "after-mutation")

    async def scenario():
        source.gate = asyncio.Event()
        racing = asyncio.create_task(cache.get(KEY, source))
        await settle()
        cache.invalidate("reseller")  # the admin changed something meanwhile
        # A caller arriving now must not join the pre-mutation fetch.
        late = asyncio.create_task(cache.get(KEY, source))
        await settle()
        source.gate.set()
        raced, fresh = await asyncio.gather(racing, late)
        return raced, fresh, await cache.get(KEY, source)

    raced, fresh, cached = asyncio.run(scenario())

    assert raced == ["before-mutation"]  # its own caller still gets its answer
    assert fresh == ["after-mutation"]
    assert cached == ["after-mutation"]  # and the stale answer was never stored
    assert source.calls == 2


def test_each_admin_and_panel_has_its_own_list(cache):
    keys = {
        "alice": UserListKey(1, "http://panel.test/", 10, "alice"),
        "bob": UserListKey(1, "http://panel.test/", 11, "bob"),
        "alice-elsewhere": UserListKey(2, "http://other.test/", 12, "alice"),
    }
    sources = {name: Source(f"{name}-users") for name in keys}

    async def scenario():
        return {name: await cache.get(key, sources[name]) for name, key in keys.items()}

    served = asyncio.run(scenario())

    assert served == {name: [f"{name}-users"] for name in keys}
    assert all(source.calls == 1 for source in sources.values())


def test_the_same_username_with_another_admin_id_is_not_shared(cache):
    """A deleted-and-recreated admin must not inherit the old one's users."""
    old = UserListKey(1, "http://panel.test/", 10, "reseller")
    new = UserListKey(1, "http://panel.test/", 99, "reseller")
    old_source, new_source = Source("old-admins-users"), Source("new-admins-users")

    async def scenario():
        await cache.get(old, old_source)
        return await cache.get(new, new_source)

    assert asyncio.run(scenario()) == ["new-admins-users"]


def test_entries_older_than_ten_minutes_are_dropped(cache, clock):
    async def scenario():
        for admin_id in range(5):
            key = UserListKey(1, "http://panel.test/", admin_id, f"admin-{admin_id}")
            await cache.get(key, Source("x"))
        assert len(cache) == 5
        clock.advance(601)
        await cache.get(KEY, Source("y"))  # any call sweeps

    asyncio.run(scenario())

    assert len(cache) == 1


def test_the_number_of_entries_is_bounded(clock):
    small = UserListCache(max_entries=3, clock=clock)

    async def scenario():
        for admin_id in range(10):
            clock.advance(1)
            key = UserListKey(1, "http://panel.test/", admin_id, f"admin-{admin_id}")
            await small.get(key, Source("x"))

    asyncio.run(scenario())

    assert len(small) == 3


# --------------------------------------------------------- the real handlers


@pytest.fixture(autouse=True)
def clean_cache():
    user_list_cache.users_cache.clear()
    yield
    user_list_cache.users_cache.clear()


def _admin(db_session, marzban_panel, username, password):
    db_session.add(
        Admins(
            username=username,
            hashed_password="x",
            is_active=True,
            panel=marzban_panel.name,
            marzban_password=password,
            marzban_all_inbounds=False,
            traffic=500 * GB,
            initial_traffic=500 * GB,
        )
    )
    db_session.commit()
    return crud.get_admin_by_username(db_session, username)


@pytest.fixture()
def reseller(db_session, marzban_panel):
    return _admin(db_session, marzban_panel, "matinsh", "pw-matinsh")


class FakeMarzbanUsers:
    """Stands in for GET /api/users, scoped by whose credentials call it, the
    way Marzban scopes it by the admin token."""

    def __init__(self, monkeypatch):
        self.by_login: dict[str, list[dict]] = {}
        self.calls: list[str] = []

        async def get_users(api):
            self.calls.append(api.username)
            return {"users": list(self.by_login.get(api.username, [])), "total": 0}

        monkeypatch.setattr(APIService, "get_users", get_users)

    def serve(self, login, *names):
        self.by_login[login] = [
            {"username": n, "status": "active", "data_limit": GB, "used_traffic": 0}
            for n in names
        ]


@pytest.fixture()
def marzban(monkeypatch):
    return FakeMarzbanUsers(monkeypatch)


def _names(result):
    _response, users = result
    return [u.username for u in users]


def test_the_dashboard_list_is_cached_per_admin(db_session, reseller, marzban):
    marzban.serve("matinsh", "alice", "bob")

    async def scenario():
        first = await task_handler.get_all_users_from_panel("matinsh", db_session)
        marzban.serve("matinsh", "alice", "bob", "carol")  # changes upstream
        second = await task_handler.get_all_users_from_panel("matinsh", db_session)
        return first, second

    first, second = asyncio.run(scenario())

    assert _names(first) == _names(second) == ["alice", "bob"]
    assert marzban.calls == ["matinsh"]  # one upstream read, with the admin's own login


def test_one_admins_users_are_never_served_to_another(db_session, marzban_panel, reseller, marzban):
    _admin(db_session, marzban_panel, "other", "pw-other")
    marzban.serve("matinsh", "alice")
    marzban.serve("other", "zed")

    async def scenario():
        mine = await task_handler.get_all_users_from_panel("matinsh", db_session)
        theirs = await task_handler.get_all_users_from_panel("other", db_session)
        mine_again = await task_handler.get_all_users_from_panel("matinsh", db_session)
        return mine, theirs, mine_again

    mine, theirs, mine_again = asyncio.run(scenario())

    assert _names(mine) == _names(mine_again) == ["alice"]
    assert _names(theirs) == ["zed"]


def test_an_error_body_is_not_cached_as_an_empty_user_list(db_session, reseller, monkeypatch):
    async def get_users(api):
        return {"detail": "Could not validate credentials"}

    monkeypatch.setattr(APIService, "get_users", get_users)

    with pytest.raises(Exception, match="payload"):
        asyncio.run(task_handler.get_all_users_from_panel("matinsh", db_session))

    assert len(user_list_cache.users_cache) == 0


def _wire_mutations(monkeypatch):
    async def get_user(_api, username):
        return {
            "username": username, "status": "active", "data_limit": GB,
            "used_traffic": 0, "admin": {"username": "matinsh"},
        }

    async def ok(*_args, **_kwargs):
        return 200

    monkeypatch.setattr(APIService, "get_user", get_user)
    monkeypatch.setattr(APIService, "create_user", ok)
    monkeypatch.setattr(APIService, "update_user", ok)
    monkeypatch.setattr(APIService, "reset_user_traffic", ok)
    monkeypatch.setattr(APIService, "delete_user", ok)


def _create(db, **_):
    user = ClientInput(email="carol", id="uuid", sub_id="sub", total=GB, expiry_time=0)
    return task_handler.add_new_user("matinsh", user, db)


def _update(db, **_):
    user = ClientUpdateInput(
        id="uuid", email="alice", enable=False, total=GB, expiry_time=0, sub_id="sub"
    )
    return task_handler.update_a_user("matinsh", "uuid", user, db)


def _reset(db, **_):
    return task_handler.reset_a_user_usage("matinsh", "alice", db)


def _delete(db, **_):
    return task_handler.delete_a_user("matinsh", "alice", db)


@pytest.mark.parametrize("mutate", [_create, _update, _reset, _delete], ids=lambda f: f.__name__[1:])
def test_every_mutation_drops_the_admins_cached_list(db_session, reseller, marzban, monkeypatch, mutate):
    _wire_mutations(monkeypatch)
    marzban.serve("matinsh", "alice")

    async def scenario():
        await task_handler.get_all_users_from_panel("matinsh", db_session)
        result = await mutate(db_session)
        assert getattr(result, "success", False) is True, result
        marzban.serve("matinsh", "alice", "carol")
        return await task_handler.get_all_users_from_panel("matinsh", db_session)

    after = asyncio.run(scenario())

    assert _names(after) == ["alice", "carol"]  # read again, not served from cache
    assert marzban.calls == ["matinsh", "matinsh"]


def test_a_mutation_by_one_admin_leaves_another_admins_cache_alone(
    db_session, marzban_panel, reseller, marzban, monkeypatch
):
    _admin(db_session, marzban_panel, "other", "pw-other")
    _wire_mutations(monkeypatch)
    marzban.serve("matinsh", "alice")
    marzban.serve("other", "zed")

    async def scenario():
        await task_handler.get_all_users_from_panel("other", db_session)
        await _reset(db_session)
        await task_handler.get_all_users_from_panel("other", db_session)

    asyncio.run(scenario())

    assert marzban.calls == ["other"]


def test_a_failed_mutation_still_drops_the_cache_because_it_may_have_landed(
    db_session, reseller, marzban, monkeypatch
):
    _wire_mutations(monkeypatch)

    async def timeout(*_args, **_kwargs):
        raise TimeoutError("response lost")

    monkeypatch.setattr(APIService, "delete_user", timeout)
    marzban.serve("matinsh", "alice")

    async def scenario():
        await task_handler.get_all_users_from_panel("matinsh", db_session)
        failed = await task_handler.delete_a_user("matinsh", "alice", db_session)
        assert failed.status_code == 400  # reported as a failure to the admin
        marzban.serve("matinsh")  # it did land
        return await task_handler.get_all_users_from_panel("matinsh", db_session)

    assert _names(asyncio.run(scenario())) == []


def test_revoking_a_subscription_drops_the_cached_list(db_session, reseller, marzban, monkeypatch):
    class FakeAPI:
        def __init__(self, *args):
            pass

        async def revoke_subscription(self, username):
            return {"username": username, "subscription_url": "/sub/new"}

    monkeypatch.setattr(admin_routers, "APIService", FakeAPI)
    marzban.serve("matinsh", "alice")

    async def scenario():
        await task_handler.get_all_users_from_panel("matinsh", db_session)
        await admin_routers.revoke_subscription(
            "alice", db_session, {"role": "admin", "username": "matinsh"}
        )
        await task_handler.get_all_users_from_panel("matinsh", db_session)

    asyncio.run(scenario())

    assert marzban.calls == ["matinsh", "matinsh"]


def test_suspending_and_restoring_drop_the_cached_list(db_session, marzban_panel, ledger, marzban, monkeypatch):
    statuses = {"u1": "active"}

    class FakePanel:
        def __init__(self, url, username, password, inbounds=None):
            pass

        async def get_all_users_paginated(self, page_size=500, page_delay=0.0, *, owners=None):
            return [
                {"username": u, "status": s, "admin": {"username": "ali"}}
                for u, s in statuses.items()
            ]

        async def set_user_status(self, username, status):
            statuses[username] = status
            return 200

    monkeypatch.setattr(suspend, "MarzbanAPI", FakePanel)
    _admin(db_session, marzban_panel, "ali", "pw")
    marzban.serve("ali", "u1")

    async def scenario():
        await task_handler.get_all_users_from_panel("ali", db_session)
        await suspend.suspend_admin("ali")
        await task_handler.get_all_users_from_panel("ali", db_session)
        await suspend.unsuspend_admin("ali")
        await task_handler.get_all_users_from_panel("ali", db_session)

    asyncio.run(scenario())

    assert statuses == {"u1": "active"}
    assert marzban.calls == ["ali", "ali", "ali"]


# ---------------------------------------------------------- the dashboard route


def test_the_dashboard_reads_the_database_off_the_event_loop_and_only_once(
    db_session, reseller, marzban, ledger, monkeypatch
):
    """The route used to run its SQLite reads on the loop and let the user list
    look the admin and panel up twice more."""
    import threading

    from backend.api.public import routers as public_routers

    lookups = []
    original = crud.get_admin_by_username

    def counting(db, username):
        lookups.append(threading.current_thread() is threading.main_thread())
        return original(db, username)

    monkeypatch.setattr(crud, "get_admin_by_username", counting)
    marzban.serve("matinsh", "alice", "bob")

    response = asyncio.run(
        public_routers.read_dashboard_data(db_session, {"role": "admin", "username": "matinsh"})
    )

    assert [u.username for u in response.data["users"]] == ["alice", "bob"]
    assert response.data["can_revoke_subscription"] is True
    assert response.data["remaining_traffic"] == 500 * GB
    assert lookups == [False]  # one lookup, on a worker thread


def test_a_second_dashboard_open_is_answered_from_the_cache(
    db_session, reseller, marzban, ledger
):
    from backend.api.public import routers as public_routers

    marzban.serve("matinsh", "alice")

    async def scenario():
        for _ in range(3):
            await public_routers.read_dashboard_data(
                db_session, {"role": "admin", "username": "matinsh"}
            )

    asyncio.run(scenario())

    assert marzban.calls == ["matinsh"]
