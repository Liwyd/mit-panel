import time
import json
import asyncio
import contextvars
import functools
import requests
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from requests.adapters import HTTPAdapter
from urllib.parse import quote
from datetime import datetime, timedelta, timezone
from threading import Lock

from backend.schema._input import ClientInput, ClientUpdateInput

# Every upstream call runs to completion on a worker thread (APIService._call)
# so the event loop keeps answering while the Marzban host is slow; this bound
# keeps any single wait short. A raw call here used to freeze the loop (bot
# logins and dashboards alike) for the whole read.
REQUEST_TIMEOUT = 10

# A dedicated pool for Marzban HTTP, separate from asyncio's default executor.
# That one has ~5 threads on a 1-vCPU host and is also where the long
# background walks (usage recorder, consumption sync, usage sync, online scan)
# park a thread for many seconds each, so a dashboard request queued behind
# them used to wait for a walk to finish before its own request even started.
# The walks still reach Marzban through APIService._call, but they make one
# request at a time, so they hold at most one slot of this pool each.
IO_WORKERS = 16
IO_THREAD_PREFIX = "marzban-io"
_io_pool = ThreadPoolExecutor(max_workers=IO_WORKERS, thread_name_prefix=IO_THREAD_PREFIX)

# One keep-alive Session per (url, username), kept at class level. A new
# Session per APIService threw away its connection pool on every request, so
# each call paid a fresh TCP (+TLS) handshake to a Marzban that is already slow.
# Bounded and LRU-evicted: a few hundred sub-admins must not each pin sockets.
SESSION_POOL_SIZE = 16
_MAX_SESSIONS = 64

# Marzban closes idle keep-alive connections after a few seconds; a request
# that lands on one in the instant it is closed fails with a connection error
# even though nothing was processed. These verbs are safe to send twice.
_REPEATABLE = frozenset({"get", "head", "options"})


def _build_session() -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(
        pool_connections=4, pool_maxsize=SESSION_POOL_SIZE, max_retries=0
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


class MarzbanAPIError(Exception):
    """A panel call failed in a way the caller must not silently absorb."""


class MarzbanUserUnavailable(MarzbanAPIError):
    """The user is missing or inaccessible to this Marzban admin."""


class APIService:
    # Per-(url, username) token cache.  Keys are "(url, username)" strings so
    # that different panels or different admin accounts never overwrite each
    # other's cached token.
    _token_cache: dict[str, tuple[str, float]] = {}
    # Marzban tokens live for hours (JWT_ACCESS_TOKEN_EXPIRE_MINUTES, default a
    # day), and every login costs ~1s on the production panel. A token the
    # panel stops accepting early is caught by the 401 retry in _call.
    _token_ttl = 50 * 60
    _cache_lock = Lock()
    # Lock serialises concurrent logins for the *same* (url, username) to
    # avoid flooding the panel with parallel token requests.
    _login_locks: dict[str, Lock] = {}
    # Pooled keep-alive sessions, least recently used first.
    _sessions: "OrderedDict[str, requests.Session]" = OrderedDict()
    _sessions_lock = Lock()
    _io_pool = _io_pool

    @classmethod
    def _shared_session(cls, key: str) -> requests.Session:
        with cls._sessions_lock:
            session = cls._sessions.get(key)
            if session is not None:
                cls._sessions.move_to_end(key)
                return session
            session = cls._sessions[key] = _build_session()
            while len(cls._sessions) > _MAX_SESSIONS:
                _, evicted = cls._sessions.popitem(last=False)
                # Requests already on its connections finish; the pool only
                # refuses to keep them afterwards.
                evicted.close()
            return session

    def __init__(
        self, url: str, username: str, password: str, inbounds: dict | str | None = None
    ):
        self.url = url if url.endswith("/") else url + "/"
        self.username = username
        self.password = password
        self.token: str | None = None
        self.headers: dict[str, str] | None = None
        self._cache_key = f"{self.url}|{self.username}"
        self.session = APIService._shared_session(self._cache_key)

        if isinstance(inbounds, str):
            try:
                self.inbounds = json.loads(inbounds)
            except (json.JSONDecodeError, TypeError):
                self.inbounds = {}
        else:
            self.inbounds = inbounds or {}

    async def _login(self):
        now = time.time()
        cached = APIService._token_cache.get(self._cache_key)

        if cached and now - cached[1] < APIService._token_ttl:
            self.token = cached[0]
            self.headers = {"Authorization": f"Bearer {self.token}"}
            return

        await self._in_pool(self._login_uncached)

    def _login_uncached(self):
        # Dashboard calls and reconciliation workers use different event loops.
        lock = APIService._login_locks.setdefault(self._cache_key, Lock())
        with lock:
            # Double-check after acquiring the lock
            cached = APIService._token_cache.get(self._cache_key)
            if cached and time.time() - cached[1] < APIService._token_ttl:
                self.token = cached[0]
                self.headers = {"Authorization": f"Bearer {self.token}"}
                return

            token = (
                self.session.post(
                    f"{self.url}api/admin/token",
                    data={
                        "username": self.username,
                        "password": self.password,
                    },
                    timeout=REQUEST_TIMEOUT,
                )
                .json()
                .get("access_token")
            )

            # Only a usable token is worth caching: caching a failed login
            # would pin every later attempt to that failure for the TTL.
            if token:
                with APIService._cache_lock:
                    APIService._token_cache[self._cache_key] = (token, time.time())
            self.token = token
            self.headers = {"Authorization": f"Bearer {token}"}

    @staticmethod
    async def _in_pool(fn, /, *args, **kwargs):
        """Run `fn` on the dedicated Marzban pool and wait for it.

        Uses the running loop's run_in_executor rather than asyncio.to_thread
        (which always means the default executor), and keeps to_thread's
        context copy. The background walks call this from their own loop
        (`asyncio.run` inside a worker thread); the pool is shared by every
        loop, so that works unchanged.
        """
        loop = asyncio.get_running_loop()
        context = contextvars.copy_context()
        return await loop.run_in_executor(
            _io_pool, functools.partial(context.run, fn, *args, **kwargs)
        )

    @staticmethod
    def _send(fn, args, kwargs, parse_json: bool):
        """The blocking half of a request, run on a pool thread.

        With `parse_json` the body is decoded here as well: a user list can be
        several MB, and decoding it on the event loop froze every other
        request for as long as that took. A body that is not JSON comes back
        as None; the caller decides whether that matters (status first).
        """
        try:
            response = fn(*args, **kwargs)
        except requests.exceptions.ConnectionError as exc:
            # "Connection aborted" is what urllib3 reports when a pooled
            # keep-alive connection was closed by the panel at that very
            # moment. Refused connections and timeouts are not retried, so no
            # wait is ever doubled.
            if (
                "Connection aborted" not in str(exc)
                or getattr(fn, "__name__", "") not in _REPEATABLE
            ):
                raise
            response = fn(*args, **kwargs)
        payload = None
        if parse_json:
            try:
                payload = response.json()
            except ValueError:
                payload = None
        return response, payload

    async def _request(self, fn, args, kwargs, parse_json: bool):
        response, payload = await self._in_pool(self._send, fn, args, kwargs, parse_json)
        if response.status_code == 401:
            retry = await self._reauthenticate(kwargs)
            if retry is not None:
                response, payload = await self._in_pool(
                    self._send, fn, args, retry, parse_json
                )
        return response, payload

    async def _reauthenticate(self, kwargs: dict) -> dict | None:
        """Fresh kwargs for one retry after a 401, or None when none can help.

        The 401 means the cached token is no longer accepted (expired early,
        revoked, or the admin's password changed). Only that token is dropped,
        so a concurrent request that has already logged in again keeps its new
        one. The retry is safe for any verb: Marzban rejects an unauthenticated
        request before it does anything.
        """
        headers = kwargs.get("headers") or {}
        sent = str(headers.get("Authorization") or "")
        if not sent.startswith("Bearer "):
            return None
        refused = sent[len("Bearer "):]
        with APIService._cache_lock:
            cached = APIService._token_cache.get(self._cache_key)
            if cached and cached[0] == refused:
                del APIService._token_cache[self._cache_key]
        self.token = None
        await self._login()
        if not self.token or self.token == refused:
            return None
        self.headers = {"Authorization": f"Bearer {self.token}"}
        return {**kwargs, "headers": {**headers, **self.headers}}

    async def _call(self, fn, /, *args, **kwargs):
        """Run one blocking requests call on a worker thread.

        Sync requests called straight from an async handler hold the whole
        event loop for as long as the read takes, so one slow upstream read
        stalled bot logins, dashboards and reconciliation together. `fn` runs
        on the dedicated Marzban pool, bounded by the same REQUEST_TIMEOUT; the
        loop only waits until a pool thread takes over. A 401 on an
        authenticated call logs in again and sends it once more.
        """
        response, _ = await self._request(fn, args, kwargs, parse_json=False)
        return response

    async def _call_json(self, fn, /, *args, **kwargs):
        """_call, with the body decoded on the worker thread.

        Returns (response, payload); payload is None when the body is not JSON.
        """
        return await self._request(fn, args, kwargs, parse_json=True)

    async def test_connection(self) -> bool:
        try:
            await self._login()
            return bool(self.token)
        except Exception:
            return False

    async def verify_credentials(self) -> bool:
        """Whether Marzban accepts these credentials.

        Returns False only when Marzban actually rejects them, and raises when
        it couldn't be asked. test_connection() swallows both into False, which
        makes an unreachable Marzban indistinguishable from a wrong password —
        and tells the customer their own password was wrong. Callers that show
        a password-specific message must use this one and let the raise
        through, so their "could not reach the panel" branch can fire.
        """
        response = await self._call(
            requests.post,
            f"{self.url}api/admin/token",
            data={"username": self.username, "password": self.password},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code in (401, 403, 422):
            return False
        response.raise_for_status()
        return bool(response.json().get("access_token"))

    async def get_users(self):
        await self._login()
        url = f"{self.url}api/users"
        response, payload = await self._call_json(
            self.session.get, url, headers=self.headers, timeout=REQUEST_TIMEOUT
        )
        if payload is None:
            raise MarzbanAPIError(
                f"Marzban returned no JSON for /api/users (status {response.status_code})"
            )
        return payload

    async def get_users_page(
        self, offset: int = 0, limit: int = 500, owners: list[str] | None = None,
        *, timeout: float = REQUEST_TIMEOUT,
    ) -> tuple[list[dict], int | None]:
        """One page of /api/users, returning (users, total).

        `total` is Marzban's own count for the query and is what makes an
        incomplete read detectable: callers must not act on a partial list,
        or a short page would look like every user having been deleted.

        `timeout` bounds this read only. Interactive requests keep the short
        REQUEST_TIMEOUT; a background full-inventory walk may pass a larger
        bound so a slow page does not abort the whole pass.
        """
        await self._login()
        params = {"offset": offset, "limit": limit}
        if owners and len(owners) <= 50:
            params["admin"] = owners
        response, payload = await self._call_json(
            self.session.get,
            f"{self.url}api/users",
            headers=self.headers,
            params=params,
            timeout=timeout,
        )
        if response.status_code != 200:
            raise MarzbanAPIError(
                f"Marzban returned status {response.status_code} for /api/users"
            )
        if not isinstance(payload, dict):
            raise MarzbanAPIError("Unexpected /api/users payload")
        users = payload.get("users")
        if not isinstance(users, list):
            raise MarzbanAPIError("/api/users payload has no user list")
        total = payload.get("total")
        return users, int(total) if isinstance(total, int) else None

    async def get_all_users_paginated(
        self, page_size: int = 500, page_delay: float = 0.0,
        *, owners: list[str] | None = None, page_timeout: float = REQUEST_TIMEOUT,
    ) -> list[dict]:
        """Every user on the panel. Aborts rather than returning a partial read.

        `page_delay` paces the requests so a very large panel is read over a
        few seconds instead of being hit with back-to-back calls. `page_timeout`
        is the read bound for each page of this walk; it does not change the
        timeout of any other panel call.
        """
        collected: list[dict] = []
        offset = 0
        total: int | None = None
        seen_first: str | None = None
        seen_users: set[str] = set()

        while True:
            if owners is None:
                page, page_total = await self.get_users_page(offset, page_size, timeout=page_timeout)
            else:
                page, page_total = await self.get_users_page(
                    offset, page_size, owners=owners, timeout=page_timeout
                )
                if page_total is None or (total is not None and page_total != total):
                    raise MarzbanAPIError("Could not verify the billing user count")
                for user in page:
                    username = user.get("username") if isinstance(user, dict) else None
                    if not username or username in seen_users or "admin" not in user:
                        raise MarzbanAPIError("Incomplete or shifting billing user listing")
                    seen_users.add(username)
            if page_total is not None:
                total = page_total
            if not page:
                break

            first = str(page[0].get("username"))
            # A server that ignores `offset` hands back the same first page
            # forever; without this the loop would never end.
            if offset > 0 and first == seen_first:
                raise MarzbanAPIError("Marzban ignored the pagination offset")
            seen_first = first

            collected.extend(page)
            if total is not None:
                if len(collected) >= total:
                    break
            elif len(page) < page_size:
                break
            offset += len(page)
            if page_delay > 0:
                await asyncio.sleep(page_delay)
            if len(collected) > 500_000:
                raise MarzbanAPIError("Refusing to page past 500k users")

        if total is not None and len(collected) < total:
            raise MarzbanAPIError(
                f"Incomplete user read: got {len(collected)} of {total}"
            )
        if owners is not None and len(collected) != total:
            raise MarzbanAPIError("Unexpected billing user count")
        return collected

    async def get_billing_user(self, username: str) -> dict | None:
        await self._login()
        response = await self._call(
            self.session.get,
            f"{self.url}api/user/{quote(username, safe='')}",
            headers=self.headers, timeout=REQUEST_TIMEOUT,
        )
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise MarzbanAPIError(f"Could not verify user (HTTP {response.status_code})")
        user = response.json()
        if not isinstance(user, dict) or user.get("username") != username or "admin" not in user:
            raise MarzbanAPIError("Invalid billing user response")
        return user

    async def get_user(self, username: str) -> dict | bool:
        await self._login()

        response = await self._call(
            self.session.get,
            f"{self.url}api/user/{username}",
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=REQUEST_TIMEOUT,
        )
        return response.json()

    async def get_inbounds(self, retries: int = 3) -> dict:
        """Protocol -> tags, exactly what Marzban accepts as a user's inbounds.

        Retried because an empty result here is not "no inbounds exist", it is
        a failed read: callers persist this as the panel's inbound set, and a
        silently empty set produces configs that connect to nothing.
        """
        await self._login()
        url = f"{self.url}api/inbounds"
        last_error: Exception | None = None

        for attempt in range(max(1, retries)):
            try:
                response = await self._call(
                    self.session.get,
                    url,
                    headers={"Authorization": f"Bearer {self.token}"},
                    timeout=REQUEST_TIMEOUT,
                )
                if response.status_code != 200:
                    raise MarzbanAPIError(
                        f"Marzban returned status {response.status_code} for /api/inbounds"
                    )
                payload = response.json()
                if not isinstance(payload, dict):
                    raise MarzbanAPIError("Unexpected /api/inbounds payload")

                # Transform to list of tags for each protocol
                inbounds: dict = {}
                for protocol, items in payload.items():
                    if not isinstance(items, list):
                        raise MarzbanAPIError(
                            f"Unexpected inbound list for protocol {protocol}"
                        )
                    inbounds[protocol] = [item["tag"] for item in items]

                if not inbounds or not any(inbounds.values()):
                    raise MarzbanAPIError("Panel reported no inbounds at all")
                return inbounds
            except Exception as exc:
                last_error = exc
                if attempt + 1 < retries:
                    await asyncio.sleep(0.5 * (attempt + 1))

        raise MarzbanAPIError(f"Could not read inbounds from panel: {last_error}")

    async def create_user(self, user: ClientInput) -> int:
        await self._login()
        proxies = {k: {} for k in self.inbounds}
        expire_ts = user.expiry_time // 1000 if user.expiry_time else 0
        data_limit = int(user.total) if user.total is not None else 0

        # «From first connection»: Marzban takes `on_hold` only with a positive
        # duration and no fixed expiry, and starts the clock itself when the
        # user first connects. `on_hold_timeout` would activate the user on a
        # date instead, which is exactly what this must not do, so it stays
        # None either way.
        hold = user.on_hold_seconds()

        data = {
            "username": user.email,
            "status": "on_hold" if hold else "active",
            "expire": 0 if hold else expire_ts,
            "data_limit": data_limit,
            "data_limit_reset_strategy": "no_reset",
            "inbounds": self.inbounds,
            "proxies": proxies,
            "note": "",
            "on_hold_expire_duration": hold,
            "on_hold_timeout": None,
        }

        response = await self._call(
            self.session.post,
            f"{self.url}api/user",
            headers=self.headers,
            json=data,
            timeout=REQUEST_TIMEOUT,
        )
        return response.status_code

    async def update_user(
        self, username: str, user_data: ClientUpdateInput, *, on_hold_seconds: int = 0
    ) -> int:
        """`on_hold_seconds` > 0 keeps (or puts back) a user that has not
        connected yet in Marzban's «on hold» state with that validity, instead
        of turning it active: an active user with no expiry would be unlimited.
        The expiry is then not sent at all; Marzban sets it on first connection.
        """
        await self._login()
        expire_ts = user_data.expiry_time // 1000 if user_data.expiry_time else 0
        data_limit = int(user_data.total) if user_data.total is not None else 0

        update_data = {
            "status": "active" if user_data.enable else "disabled",
            "data_limit": data_limit,
            "expire": expire_ts,
            "data_limit_reset_strategy": "no_reset",
            "proxies": {},
            "inbounds": {},
            "note": "",
        }
        if on_hold_seconds > 0 and user_data.enable:
            update_data["status"] = "on_hold"
            update_data["on_hold_expire_duration"] = int(on_hold_seconds)
            del update_data["expire"]

        response = await self._call(
            self.session.put,
            f"{self.url}api/user/{username}",
            headers=self.headers,
            json=update_data,
            timeout=REQUEST_TIMEOUT,
        )
        return response.status_code

    async def reset_user_traffic(self, username: str) -> int:
        await self._login()
        response = await self._call(
            self.session.post,
            f"{self.url}api/user/{username}/reset",
            headers=self.headers,
            timeout=REQUEST_TIMEOUT,
        )
        return response.status_code

    async def revoke_subscription(self, username: str) -> dict:
        await self._login()
        response = await self._call(
            self.session.post,
            f"{self.url}api/user/{quote(username, safe='')}/revoke_sub",
            headers=self.headers, timeout=REQUEST_TIMEOUT,
        )
        if response.status_code in (403, 404):
            raise MarzbanUserUnavailable("User unavailable")
        if response.status_code != 200:
            raise MarzbanAPIError(f"Marzban revoke returned status {response.status_code}")
        try:
            user = response.json()
        except ValueError as exc:
            raise MarzbanAPIError("Invalid revoke response") from exc
        if (
            not isinstance(user, dict)
            or user.get("username") != username
            or not isinstance(user.get("subscription_url"), str)
            or not user["subscription_url"]
        ):
            raise MarzbanAPIError("Invalid revoke response")
        return user

    async def set_user_status(self, username: str, status: str) -> int:
        """Change only a user's status ("active" / "disabled").

        Marzban applies a partial modify, so the limit, expiry and proxies stay
        exactly as they are — unlike update_user, which rewrites all of them.
        """
        await self._login()
        response = await self._call(
            self.session.put,
            f"{self.url}api/user/{quote(username, safe='')}",
            headers=self.headers,
            json={"status": status},
            timeout=REQUEST_TIMEOUT,
        )
        return response.status_code

    async def delete_user(self, username: str) -> int:
        await self._login()
        response = await self._call(
            self.session.delete,
            f"{self.url}api/user/{username}",
            headers=self.headers,
            timeout=REQUEST_TIMEOUT,
        )
        return response.status_code

    async def get_admin(self, username: str) -> dict | None:
        """One admin's record as Marzban has it.

        Asks Marzban to filter first, then falls back to the whole list: the
        filter matches loosely on some builds and is missing on older ones, so
        the exact username is re-checked either way. A request that cannot be
        made raises rather than returning None — an unreachable panel must not
        read back as "no such admin".
        """
        await self._login()
        for params in ({"username": username}, None):
            response = await self._call(
                self.session.get,
                f"{self.url}api/admins",
                headers=self.headers,
                params=params,
                timeout=REQUEST_TIMEOUT,
            )
            if response.status_code != 200:
                continue
            payload = response.json()
            if not isinstance(payload, list):
                continue
            match = next((a for a in payload if a.get("username") == username), None)
            if match:
                return match
        return None

    async def update_admin_password(self, admin_username: str, new_password: str) -> int:
        """Change another Marzban admin's password. Requires this APIService to be
        logged in as a sudo admin (self.username/self.password) — Marzban rejects
        this call from a non-sudo admin, even one modifying its own account.

        Marzban's AdminModify body requires `is_sudo`, so a password-only payload
        is rejected with 422. The admin's current record is read first and its
        flags echoed back unchanged: guessing `is_sudo` here would silently
        promote or demote the account being edited.
        """
        await self._login()

        current = await self.get_admin(admin_username)
        if current is None:
            return 404

        payload = {"password": new_password, "is_sudo": bool(current.get("is_sudo"))}
        for field in ("telegram_id", "discord_webhook"):
            if current.get(field) is not None:
                payload[field] = current[field]

        response = await self._call(
            self.session.put,
            f"{self.url}api/admin/{admin_username}",
            headers=self.headers,
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )
        # The old password's token is now worthless; keeping it cached would
        # have this admin's next call authenticate as someone who can no longer
        # log in.
        if response.status_code == 200:
            APIService._token_cache.pop(f"{self.url}|{admin_username}", None)
        return response.status_code

    async def get_system_stats(self) -> dict:
        """Marzban's own /api/system snapshot: user counts, lifetime bandwidth
        and the CPU/RAM of the host Marzban itself runs on."""
        await self._login()
        response = await self._call(
            self.session.get,
            f"{self.url}api/system", headers=self.headers, timeout=REQUEST_TIMEOUT
        )
        if response.status_code != 200:
            return {}
        return response.json()

    async def get_nodes_usage(self, start: str, end: str) -> list[dict]:
        """Per-node traffic for a window. Marzban wants naive ISO timestamps."""
        await self._login()
        response = await self._call(
            self.session.get,
            f"{self.url}api/nodes/usage",
            headers=self.headers,
            params={"start": start, "end": end},
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code != 200:
            return []
        return response.json().get("usages", [])

    async def get_users_usage(self, start: str, end: str, admins: list[str]) -> list[dict]:
        """Per-node traffic of these admins' users for a window, as Marzban
        keeps it (GET /api/users/usage; the admin filter needs sudo). Raises
        on failure so an outage isn't shown as no usage — the analytics node
        ranking degrades at its own caller, this answer is never faked."""
        await self._login()
        response = await self._call(
            self.session.get,
            f"{self.url}api/users/usage",
            headers=self.headers,
            params={"start": start, "end": end, "admin": admins},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        return response.json().get("usages", [])

    async def get_nodes_status(self) -> list[dict]:
        """Connection status for every configured remote node.

        Does not include the master itself, which api/nodes/usage reports
        separately with a null node_id. Read-only GET /api/nodes, so a panel
        too old to expose it answers 404 and the caller degrades to "unknown"
        rather than failing the whole dashboard payload.
        """
        await self._login()
        response = await self._call(
            self.session.get,
            f"{self.url}api/nodes",
            headers=self.headers,
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code != 200:
            return []

        nodes = response.json()
        if not isinstance(nodes, list):
            return []

        # The dashboard maps these straight onto its Connected/Connecting/
        # Error/Disabled badges, so a value outside Marzban's enum must not
        # reach the UI verbatim.
        known = {"connected", "connecting", "error", "disabled"}

        out = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            status = str(node.get("status") or "").strip().lower()
            out.append(
                {
                    "id": node.get("id"),
                    "name": node.get("name"),
                    "status": status if status in known else "unknown",
                    "message": node.get("message"),
                    # Preserve only public topology metadata. Never return or
                    # persist node certificates, auth tokens, or credentials.
                    "address": node.get("address"),
                    "port": node.get("port"),
                    "api_port": node.get("api_port"),
                    "usage_coefficient": node.get("usage_coefficient"),
                    "xray_version": node.get("xray_version"),
                    # NodeResponse has no protocol field; do not infer one.
                    "protocol": node.get("protocol"),
                }
            )
        return out

    async def count_online_users(
        self, window_seconds: int = 180, page_size: int = 200, max_pages: int = 40
    ) -> int:
        """Count users seen within the window.

        Marzban exposes no online counter, so the user list is scanned for an
        online_at inside the window. Callers should cache this.

        The list is read a page at a time rather than in one shot: pulling
        every user is expensive, because each record carries its proxies,
        inbounds and subscription links — many megabytes on a large panel.
        Asking for the most recently seen users first and stopping at the first
        one outside the window normally reads a page or two.

        The earlier unpaginated version sent no `limit`, so Marzban answered
        with its default page size and every user past that page was silently
        counted as offline.

        Marzban rejects the `sort` field on some builds; that falls back to
        paging in natural order and scanning everything, still bounded by
        `max_pages` so a huge panel cannot stall the request forever.
        """
        await self._login()

        cutoff = datetime.now(timezone.utc) - timedelta(seconds=window_seconds)
        online = 0
        sorted_by_seen = True
        page = 0
        pages_read = 0

        while pages_read < max_pages:
            params: dict = {"offset": page * page_size, "limit": page_size}
            if sorted_by_seen:
                params["sort"] = "-online_at"

            response, payload = await self._call_json(
                self.session.get,
                f"{self.url}api/users",
                headers=self.headers,
                params=params,
                timeout=REQUEST_TIMEOUT,
            )

            if response.status_code != 200:
                if sorted_by_seen and page == 0:
                    # Most likely the sort field is unsupported here. Retry the
                    # very same page unsorted; nothing is counted yet, so the
                    # fallback cannot double count. A later failure just returns
                    # what has been counted so far.
                    sorted_by_seen = False
                    continue
                return online

            pages_read += 1

            users = payload.get("users", []) if isinstance(payload, dict) else None
            if not isinstance(users, list) or not users:
                break

            for user in users:
                if not isinstance(user, dict):
                    continue
                stamp = self._parse_online_at(user.get("online_at"))
                if stamp is None:
                    continue
                if stamp >= cutoff:
                    online += 1
                elif sorted_by_seen:
                    # Newest first, so everything after this is older too.
                    return online

            if len(users) < page_size:
                break

            page += 1

        return online

    @staticmethod
    def _parse_online_at(seen) -> datetime | None:
        if not seen:
            return None
        try:
            stamp = datetime.fromisoformat(str(seen).replace("Z", "+00:00"))
        except ValueError:
            return None
        # Marzban reports naive UTC; attach the timezone before comparing.
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp

    async def get_admin_usages(self) -> dict[str, int]:
        """Every admin's lifetime `users_usage` counter, by username.

        Billing-grade, unlike get_admins: anything other than a complete,
        well-formed answer raises, so an unreachable panel can never read as
        "nobody used anything". Requires sudo credentials.
        """
        await self._login()
        response = await self._call(
            self.session.get,
            f"{self.url}api/admins", headers=self.headers, timeout=REQUEST_TIMEOUT
        )
        if response.status_code != 200:
            raise MarzbanAPIError(f"Marzban returned status {response.status_code} for /api/admins")
        payload = response.json()
        if not isinstance(payload, list):
            raise MarzbanAPIError("Unexpected /api/admins payload")
        usages: dict[str, int] = {}
        for admin in payload:
            if not isinstance(admin, dict) or not admin.get("username"):
                raise MarzbanAPIError("Malformed admin in /api/admins")
            raw = admin.get("users_usage")
            if raw is None:
                raise MarzbanAPIError("This Marzban does not report users_usage")
            try:
                usages[str(admin["username"])] = max(int(raw), 0)
            except (TypeError, ValueError) as exc:
                raise MarzbanAPIError("Unreadable users_usage") from exc
        return usages

    async def get_admins(self) -> list[dict]:
        """List every admin as Marzban itself has them recorded (username,
        telegram_id, is_sudo, ...). Requires sudo credentials."""
        await self._login()
        response = await self._call(
            self.session.get,
            f"{self.url}api/admins", headers=self.headers, timeout=REQUEST_TIMEOUT
        )
        if response.status_code != 200:
            return []
        return response.json()

    async def create_admin(
        self, username: str, password: str, telegram_id: int | None = None
    ) -> tuple[int, str]:
        """Create a non-sudo admin in Marzban. Requires sudo credentials.

        Returns (status_code, detail) so the caller can report Marzban's own
        reason -- most often a duplicate username -- instead of a bare number.
        """
        await self._login()
        payload = {"username": username, "password": password, "is_sudo": False}
        if telegram_id:
            payload["telegram_id"] = telegram_id

        response = await self._call(
            self.session.post,
            f"{self.url}api/admin",
            headers=self.headers,
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )
        detail = ""
        if response.status_code != 200:
            try:
                detail = str(response.json().get("detail", response.text))
            except Exception:
                detail = response.text
        return response.status_code, detail
