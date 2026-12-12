"""Derives a server's connection status from its last heartbeat.

Not stored on the row itself - the agent pushes every ~10s, so "connected"
is just "we heard from it recently" computed on read.
"""

from datetime import datetime, timedelta

HEARTBEAT_TIMEOUT = timedelta(seconds=25)
CONNECTING_GRACE = timedelta(minutes=5)


def _heartbeat_timeout() -> timedelta:
    """25 s, or two and a half beats when the agents are told a slower
    interval in the monitoring settings (otherwise a 30 s interval would
    show every server as disconnected half of the time)."""
    try:
        from backend.utils.settings_store import get_monitoring_settings

        interval = int(get_monitoring_settings()["interval_s"])
    except Exception:
        interval = 10
    return max(HEARTBEAT_TIMEOUT, timedelta(seconds=interval * 2.5))


def server_status(server) -> str:
    now = datetime.utcnow()

    if server.last_seen_at is not None:
        return "connected" if now - server.last_seen_at <= _heartbeat_timeout() else "disconnected"

    if server.created_at is not None and now - server.created_at <= CONNECTING_GRACE:
        return "connecting"

    return "disconnected"
