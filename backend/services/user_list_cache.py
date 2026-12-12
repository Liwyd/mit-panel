"""Per-admin cache of the Marzban user list behind the sub-admin dashboard.

Marzban answers one admin's user list in ~1.3s (seconds more for a big admin),
and every dashboard open, refetch after a row action and reload paid that in
full. This keeps the converted list in memory and answers from it:

  * younger than FRESH_SECONDS   -> returned as is;
  * younger than STALE_SECONDS   -> returned as is, and refreshed in the
                                    background for the next caller;
  * older, or nothing cached     -> the caller waits for a fetch.

At most one fetch per admin is ever in flight; callers that arrive meanwhile
await that same task. A mutation by the admin calls `invalidate`, which drops
that admin's entries and makes any fetch that began earlier unable to
repopulate the cache with its pre-mutation answer.

Keys carry panel and admin identity, so one admin's list is never answered to
another. Only admins that actually opened the dashboard have entries, and
anything older than EVICT_SECONDS is dropped, so memory stays bounded.
"""

import asyncio
import time
from typing import Awaitable, Callable, NamedTuple

from backend.utils.logger import logger

FRESH_SECONDS = 15.0
STALE_SECONDS = 120.0
EVICT_SECONDS = 600.0
MAX_ENTRIES = 128
_SWEEP_EVERY = 30.0


class UserListKey(NamedTuple):
    panel_id: int
    panel_url: str
    admin_id: int
    admin_username: str


class _Entry(NamedTuple):
    value: list
    stored_at: float


class _Flight(NamedTuple):
    task: "asyncio.Task"
    epoch: int
    loop: asyncio.AbstractEventLoop


class UserListCache:
    def __init__(
        self,
        *,
        fresh: float = FRESH_SECONDS,
        stale: float = STALE_SECONDS,
        evict: float = EVICT_SECONDS,
        max_entries: int = MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._fresh = fresh
        self._stale = stale
        self._evict = evict
        self._max_entries = max_entries
        self._clock = clock
        self._entries: dict[UserListKey, _Entry] = {}
        self._flights: dict[UserListKey, _Flight] = {}
        # Bumped by invalidate(); a fetch only stores its answer if the
        # admin's epoch is still the one it started under.
        self._epochs: dict[str, int] = {}
        self._swept_at = clock()
        # Strong references: the loop only keeps weak ones to running tasks.
        self._tasks: set[asyncio.Task] = set()

    async def get(
        self, key: UserListKey, loader: Callable[[], Awaitable[list]]
    ) -> list:
        """The admin's user list, from cache when allowed. The returned list
        is shared between callers: copy it before changing it."""
        now = self._clock()
        self._sweep(now)

        entry = self._entries.get(key)
        if entry is not None:
            age = now - entry.stored_at
            if age < self._fresh:
                return entry.value
            if age < self._stale:
                self._flight(key, loader)
                return entry.value

        flight = self._flight(key, loader)
        # shield: one caller going away (client disconnect) must not cancel
        # the fetch everyone else is waiting on.
        return await asyncio.shield(flight.task)

    def invalidate(self, admin_username: str) -> None:
        """Forget everything cached for this admin, whatever the panel."""
        self._epochs[admin_username] = self._epochs.get(admin_username, 0) + 1
        for key in [k for k in self._entries if k.admin_username == admin_username]:
            del self._entries[key]

    def clear(self) -> None:
        self._entries.clear()
        self._flights.clear()
        self._epochs.clear()

    def __len__(self) -> int:
        return len(self._entries)

    def _flight(self, key: UserListKey, loader) -> _Flight:
        loop = asyncio.get_running_loop()
        epoch = self._epochs.get(key.admin_username, 0)
        flight = self._flights.get(key)
        if (
            flight is not None
            and flight.epoch == epoch
            and flight.loop is loop
            and not flight.task.done()
        ):
            return flight

        task = loop.create_task(self._fetch(key, loader, epoch))
        flight = _Flight(task, epoch, loop)
        self._flights[key] = flight
        self._tasks.add(task)
        task.add_done_callback(lambda t: self._finished(key, flight, t))
        return flight

    async def _fetch(self, key: UserListKey, loader, epoch: int) -> list:
        value = await loader()
        if self._epochs.get(key.admin_username, 0) == epoch:
            self._entries[key] = _Entry(value, self._clock())
            self._trim()
        return value

    def _finished(self, key: UserListKey, flight: _Flight, task: "asyncio.Task") -> None:
        self._tasks.discard(task)
        if self._flights.get(key) is flight:
            del self._flights[key]
        if task.cancelled():
            return
        error = task.exception()  # also marks it retrieved
        if error is not None:
            logger.warning(
                f"User list fetch for admin {key.admin_username} failed: {error}"
            )

    def _sweep(self, now: float) -> None:
        if now - self._swept_at < _SWEEP_EVERY:
            return
        self._swept_at = now
        for key in [
            k for k, e in self._entries.items() if now - e.stored_at >= self._evict
        ]:
            del self._entries[key]

    def _trim(self) -> None:
        while len(self._entries) > self._max_entries:
            oldest = min(self._entries, key=lambda k: self._entries[k].stored_at)
            del self._entries[oldest]


# Shared by the dashboard read and every mutation that must invalidate it.
users_cache = UserListCache()


def invalidate_admin_users(admin_username: str | None) -> None:
    if admin_username:
        users_cache.invalidate(admin_username)
