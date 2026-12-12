"""How APIService reaches Marzban: pooled keep-alive sessions, a token that
survives the hour, one retry on a 401, and a thread pool of its own.

The dashboard used to open a new Session (so a new TCP connection) per call,
log in again every five minutes at ~1s a time, decode multi-MB JSON on the
event loop, and queue every request on asyncio's default executor, where a
long background walk could hold the only free threads.
"""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

from backend.services.marzban import api as marzban_api
from backend.services.marzban.api import APIService, MarzbanAPIError

URL = "http://panel.test"


class Response:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload
        self.json_thread: str | None = None

    def json(self):
        self.json_thread = threading.current_thread().name
        return self._payload


class Session:
    """Replays scripted responses and records who asked, and from where."""

    def __init__(self, script=()):
        self.script = list(script)
        self.calls: list[dict] = []

    def _respond(self, method, url, kwargs):
        self.calls.append(
            {"method": method, "url": url, "thread": threading.current_thread().name, **kwargs}
        )
        step = self.script.pop(0) if self.script else Response(payload={})
        if isinstance(step, Exception):
            raise step
        return step

    def get(self, url, **kwargs):
        return self._respond("GET", url, kwargs)

    def post(self, url, **kwargs):
        return self._respond("POST", url, kwargs)

    def put(self, url, **kwargs):
        return self._respond("PUT", url, kwargs)

    def delete(self, url, **kwargs):
        return self._respond("DELETE", url, kwargs)

    @property
    def logins(self):
        return [c for c in self.calls if c["url"].endswith("api/admin/token")]

    @property
    def requests(self):
        return [c for c in self.calls if not c["url"].endswith("api/admin/token")]


def token(value):
    return Response(payload={"access_token": value})


def bearer(call):
    return call["headers"]["Authorization"]


def service(script=(), username="reseller"):
    svc = APIService(url=URL, username=username, password="pw")
    svc.session = Session(script)
    return svc, svc.session


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    monkeypatch.setattr(APIService, "_token_cache", {})
    monkeypatch.setattr(APIService, "_login_locks", {})
    monkeypatch.setattr(APIService, "_sessions", type(APIService._sessions)())


# ------------------------------------------------------------ session pooling


def test_the_same_panel_and_admin_share_one_pooled_session():
    first = APIService(URL, "reseller", "pw")
    second = APIService(URL + "/", "reseller", "pw")  # the trailing slash is normalised

    assert first.session is second.session


def test_another_admin_or_another_panel_gets_its_own_session():
    base = APIService(URL, "reseller", "pw").session

    assert APIService(URL, "someone-else", "pw").session is not base
    assert APIService("http://other.test", "reseller", "pw").session is not base


def test_the_pooled_session_keeps_enough_connections_for_the_worker_pool():
    session = APIService(URL, "reseller", "pw").session

    for scheme in ("http://", "https://"):
        adapter = session.get_adapter(scheme + "panel.test")
        assert adapter._pool_maxsize == marzban_api.SESSION_POOL_SIZE == 16


def test_sessions_are_created_once_even_when_threads_race():
    seen = []
    barrier = threading.Barrier(12)

    def build():
        barrier.wait()
        seen.append(APIService(URL, "reseller", "pw").session)

    threads = [threading.Thread(target=build) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(seen) == 12 and len({id(s) for s in seen}) == 1


def test_the_session_pool_is_bounded_and_evicts_the_least_recently_used():
    first = APIService(URL, "admin-0", "pw").session
    for number in range(1, 80):
        APIService(URL, f"admin-{number}", "pw")
        APIService(URL, "admin-0", "pw")  # admin-0 stays in use

    assert len(APIService._sessions) == marzban_api._MAX_SESSIONS
    assert APIService(URL, "admin-0", "pw").session is first
    assert f"{URL}/|admin-1" not in APIService._sessions


# ---------------------------------------------------------------- token cache


def test_a_token_is_reused_for_fifty_minutes(monkeypatch):
    clock = {"now": 1_000_000.0}
    monkeypatch.setattr(marzban_api.time, "time", lambda: clock["now"])
    svc, session = service([token("t1"), token("t2")])

    asyncio.run(svc._login())
    clock["now"] += 49 * 60
    asyncio.run(svc._login())
    assert len(session.logins) == 1  # still cached after 49 minutes
    assert svc.token == "t1"

    clock["now"] += 2 * 60  # 51 minutes since the login
    asyncio.run(svc._login())
    assert len(session.logins) == 2
    assert svc.token == "t2"


def test_login_goes_through_the_pooled_session_with_a_timeout():
    svc, session = service([token("t1")])

    asyncio.run(svc._login())

    assert session.logins[0]["timeout"] == marzban_api.REQUEST_TIMEOUT
    assert session.logins[0]["data"] == {"username": "reseller", "password": "pw"}


# ----------------------------------------------------------------- 401 retry


def test_a_401_logs_in_again_and_retries_the_request_once():
    svc, session = service(
        [
            token("old"),
            Response(status_code=401, payload={"detail": "Could not validate credentials"}),
            token("new"),
            Response(payload={"users": [{"username": "alice"}]}),
        ]
    )

    users = asyncio.run(svc.get_users())

    assert users == {"users": [{"username": "alice"}]}
    assert [bearer(c) for c in session.requests] == ["Bearer old", "Bearer new"]
    assert len(session.logins) == 2
    assert APIService._token_cache[svc._cache_key][0] == "new"  # and it is the one cached now
    assert all(c["timeout"] == marzban_api.REQUEST_TIMEOUT for c in session.calls)


def test_a_401_retry_covers_writes_too():
    svc, session = service(
        [token("old"), Response(status_code=401), token("new"), Response(status_code=200)]
    )

    assert asyncio.run(svc.delete_user("alice")) == 200
    assert [(c["method"], bearer(c)) for c in session.requests] == [
        ("DELETE", "Bearer old"),
        ("DELETE", "Bearer new"),
    ]


def test_a_401_is_retried_only_once():
    svc, session = service(
        [
            token("old"),
            Response(status_code=401, payload={}),
            token("new"),
            Response(status_code=401, payload={}),
            Response(status_code=200),  # must never be asked for
        ]
    )

    assert asyncio.run(svc.reset_user_traffic("alice")) == 401
    assert len(session.requests) == 2
    assert len(session.logins) == 2


def test_no_retry_when_the_new_login_hands_back_the_refused_token():
    svc, session = service([token("same"), Response(status_code=401), token("same")])

    assert asyncio.run(svc.delete_user("alice")) == 401
    assert len(session.requests) == 1


def test_no_retry_when_the_login_itself_fails():
    """A changed password: the second login yields no token, so nothing to retry with."""
    svc, session = service(
        [token("old"), Response(status_code=401), Response(payload={"detail": "bad credentials"})]
    )

    assert asyncio.run(svc.delete_user("alice")) == 401
    assert len(session.requests) == 1
    assert svc._cache_key not in APIService._token_cache  # the refused token is gone


def test_a_401_does_not_discard_a_token_another_request_already_renewed():
    svc, session = service([Response(status_code=401), Response(status_code=200)])
    APIService._token_cache[svc._cache_key] = ("renewed", time.time())

    response = asyncio.run(
        svc._call(
            svc.session.delete,
            f"{svc.url}api/user/alice",
            headers={"Authorization": "Bearer refused"},
            timeout=marzban_api.REQUEST_TIMEOUT,
        )
    )

    assert response.status_code == 200
    assert session.logins == []  # the renewed token was picked up, no new login
    assert [bearer(c) for c in session.requests] == ["Bearer refused", "Bearer renewed"]
    assert APIService._token_cache[svc._cache_key][0] == "renewed"


def test_a_401_from_an_unauthenticated_call_is_returned_untouched():
    svc, session = service([Response(status_code=401)])

    response = asyncio.run(
        svc._call(
            svc.session.post,
            f"{svc.url}api/admin/token",
            data={"username": "reseller", "password": "wrong"},
            timeout=marzban_api.REQUEST_TIMEOUT,
        )
    )

    assert response.status_code == 401
    assert len(session.calls) == 1


# -------------------------------------------------------- keep-alive hazards


def test_a_get_is_repeated_once_when_the_panel_closed_the_idle_connection():
    aborted = requests.ConnectionError("('Connection aborted.', RemoteDisconnected('closed'))")
    svc, session = service([token("t"), aborted, Response(payload={"users": []})])

    assert asyncio.run(svc.get_users()) == {"users": []}
    assert len(session.requests) == 2


@pytest.mark.parametrize(
    "error",
    [
        requests.ConnectionError("Max retries exceeded: connection refused"),
        requests.ConnectTimeout("connect timed out"),
        requests.ReadTimeout("read timed out"),
    ],
)
def test_refusals_and_timeouts_are_never_repeated(error):
    svc, session = service([token("t"), error])

    with pytest.raises(requests.RequestException):
        asyncio.run(svc.get_users())
    assert len(session.requests) == 1


def test_a_write_is_never_repeated_after_an_aborted_connection():
    aborted = requests.ConnectionError("('Connection aborted.', RemoteDisconnected('closed'))")
    svc, session = service([token("t"), aborted])

    with pytest.raises(requests.ConnectionError):
        asyncio.run(svc.delete_user("alice"))
    assert len(session.requests) == 1


# ------------------------------------------------------- the dedicated pool


def test_requests_run_on_the_dedicated_marzban_pool():
    svc, session = service([token("t"), Response(payload={"users": []})])

    asyncio.run(svc.get_users())

    assert session.logins[0]["thread"].startswith("marzban-io")
    assert session.requests[0]["thread"].startswith("marzban-io")
    assert APIService._io_pool._max_workers == marzban_api.IO_WORKERS == 16


def test_the_user_list_is_decoded_on_the_worker_thread_not_the_event_loop():
    body = Response(payload={"users": [{"username": "alice"}]})
    svc, _ = service([token("t"), body])

    asyncio.run(svc.get_users())

    assert body.json_thread.startswith("marzban-io")
    assert body.json_thread != threading.current_thread().name


def test_user_pages_are_decoded_on_the_worker_thread_too():
    page = Response(payload={"users": [{"username": "alice"}], "total": 1})
    svc, _ = service([token("t"), page])

    users, total = asyncio.run(svc.get_users_page())

    assert (users, total) == ([{"username": "alice"}], 1)
    assert page.json_thread.startswith("marzban-io")


def test_a_body_that_is_not_json_is_reported_not_swallowed():
    class Html(Response):
        def json(self):
            raise ValueError("not json")

    svc, _ = service([token("t"), Html(status_code=502)])

    with pytest.raises(MarzbanAPIError, match="502"):
        asyncio.run(svc.get_users())


def test_a_saturated_default_executor_does_not_delay_interactive_calls():
    """The scenario this pool exists for: every default-executor thread is held
    by a long background walk, and a dashboard request still goes through."""
    svc, session = service([token("t"), Response(payload={"users": []})])
    release = threading.Event()

    async def scenario():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        walk = loop.run_in_executor(None, release.wait)  # the walk holds the only thread
        try:
            return await asyncio.wait_for(svc.get_users(), timeout=2)
        finally:
            release.set()
            await walk

    assert asyncio.run(scenario()) == {"users": []}
    assert session.requests[0]["thread"].startswith("marzban-io")


def test_a_background_walk_that_runs_its_own_loop_in_a_worker_thread_still_works():
    """usage recorder, consumption and usage sync call `asyncio.run(api...)` from
    inside asyncio.to_thread: a second loop on a default-executor thread."""
    page = Response(payload={"users": [{"username": "alice"}], "total": 1})
    svc, session = service([token("t"), page])

    async def outer():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))  # no spare thread
        return await asyncio.wait_for(
            asyncio.to_thread(lambda: asyncio.run(svc.get_all_users_paginated(page_size=5))),
            timeout=3,
        )

    assert asyncio.run(outer()) == [{"username": "alice"}]
    assert session.requests[0]["thread"].startswith("marzban-io")


def test_interactive_requests_are_not_serialised_behind_each_other():
    """Sixteen slow requests overlap instead of queueing five at a time."""
    started = threading.Barrier(16, timeout=5)
    svc, _ = service()

    def slow_get(url, **kwargs):
        started.wait()  # only passes if all sixteen are running at once
        return Response(payload={})

    async def scenario():
        return await asyncio.gather(
            *(svc._call(slow_get, f"{URL}/api/user/{n}") for n in range(16))
        )

    assert len(asyncio.run(scenario())) == 16
