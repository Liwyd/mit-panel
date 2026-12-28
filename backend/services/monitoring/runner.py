"""The background loops of infrastructure monitoring.

Started from `backend.app` under `_supervised`, like the usage recorder, so a
crash restarts them. Everything blocking runs in a worker thread.

* `run_rollup_loop`  - every 60 s aggregate finished buckets; every 10 min
  apply the retention settings.
* `run_fleet_loop`   - every 30 s the checks that don't depend on a beat
  (agent_offline, certificate age, expiring commands, instant events), the
  Marzban nodes (at most once a minute) and the delivery of queued alerts.
"""

from __future__ import annotations

import asyncio

from backend.db import crud, engin
from backend.services.monitoring import alerts, nodes, notify, rollup, store, overhead
from backend.utils.logger import logger

ROLLUP_EVERY_S = 60
PRUNE_EVERY_S = 600
FLEET_EVERY_S = 30


def rollup_once() -> dict:
    with store.connect() as conn:
        return rollup.roll_up(conn, store.now())


def prune_once() -> dict:
    with store.connect() as conn:
        return rollup.prune(conn, store.now())


def fleet_once() -> None:
    session = engin.sessionLocal()
    try:
        servers = [(s.id, s.name) for s in crud.get_all_servers(session)]
    finally:
        session.close()
    with store.connect() as conn:
        alerts.fleet_pass(conn, servers, store.now())


async def run_rollup_loop() -> None:
    ticks = 0
    while True:
        try:
            await asyncio.to_thread(rollup_once)
            if ticks % (PRUNE_EVERY_S // ROLLUP_EVERY_S) == 0:
                removed = await asyncio.to_thread(prune_once)
                if any(v for k, v in removed.items() if k != "statements"):
                    logger.info("monitoring retention removed %s", removed)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("monitoring rollup pass failed")
        ticks += 1
        await asyncio.sleep(ROLLUP_EVERY_S)


async def run_fleet_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(fleet_once)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("monitoring fleet pass failed")
        try:
            await nodes.poll()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("monitoring node pass failed")
        try:
            await overhead.poll_nodes()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("monitoring overhead node usage pass failed")
        await notify.flush()
        await asyncio.sleep(FLEET_EVERY_S)
