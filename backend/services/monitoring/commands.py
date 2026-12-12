"""The command channel to the agents: a whitelist of three commands, an audit log.

Only `reboot`, `cert_renew` and `cert_remove` exist (docs/monitoring.md section 1.4); the
panel never builds a shell string, and nothing here runs automatically - a
row is created only by a superadmin's request.

Lifecycle of a row in mon_commands:

    pending    created, not yet handed to the agent
    delivered  sent in a heartbeat response; resent until the agent reports
    ok / failed / rejected   the agent's result (final)
    expired    never picked up for 15 min, or handed over but never answered
               for an hour (final)
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta

from backend.services.monitoring import store

COMMAND_TYPES = ("reboot", "cert_renew", "cert_remove")
CERT_COMMAND_TYPES = ("cert_renew", "cert_remove")
PENDING_TTL = timedelta(minutes=15)
DELIVERED_TTL = timedelta(hours=1)
DOMAIN_RE = re.compile(r"^[A-Za-z0-9*.-]{1,253}$")
FINAL = ("ok", "failed", "rejected", "expired")
OUTPUT_LIMIT = 8 * 1024
# What the ignore list records for a certificate taken out of acme.sh renewal.
REMOVED_BY = "auto: removed from acme.sh"
REMOVED_REASON = "removed from auto-renewal"

# Anything that looks like a key or a token is blanked before it is stored;
# the agent already redacts, this is the second line.
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
    re.compile(r"(?i)\b([A-Za-z0-9_.-]*(?:token|secret|passw(?:or)?d|api[_-]?key|private[_-]?key|eab[_-]?hmac[_-]?key)[A-Za-z0-9_.-]*)(\s*[=:]\s*)(\S+)"),
)


class CommandError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def redact(text: str | None) -> str | None:
    if text is None:
        return None
    text = str(text)[-OUTPUT_LIMIT:]
    text = _SECRET_PATTERNS[0].sub("[redacted]", text)
    return _SECRET_PATTERNS[1].sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", text)


def create(conn: sqlite3.Connection, server_id: int, type_: str, args: dict | None,
           requested_by: str | None, at: datetime) -> int:
    if type_ not in COMMAND_TYPES:
        raise CommandError(400, "unknown command type")
    cur = conn.execute(
        "INSERT INTO mon_commands (server_id, type, args_json, requested_by, requested_at, status)"
        " VALUES (?, ?, ?, ?, ?, 'pending')",
        (server_id, type_, store.dumps(args or {}), requested_by, store.iso(at)),
    )
    conn.commit()
    return int(cur.lastrowid)


def expire_stale(conn: sqlite3.Connection, at: datetime, server_id: int | None = None) -> int:
    """Close the commands nobody answered; returns how many."""
    scope, params = ("", ()) if server_id is None else (" AND server_id = ?", (server_id,))
    n = conn.execute(
        "UPDATE mon_commands SET status = 'expired', finished_at = ?,"
        " error = 'not picked up by the agent in time'"
        " WHERE status = 'pending' AND requested_at <= ?" + scope,
        (store.iso(at), store.iso(at - PENDING_TTL), *params),
    ).rowcount
    n += conn.execute(
        "UPDATE mon_commands SET status = 'expired', finished_at = ?,"
        " error = 'the agent never reported a result'"
        " WHERE status = 'delivered' AND finished_at IS NULL AND delivered_at <= ?" + scope,
        (store.iso(at), store.iso(at - DELIVERED_TTL), *params),
    ).rowcount
    return n


def for_agent(conn: sqlite3.Connection, server_id: int, capabilities: list[str],
              at: datetime, mark: bool = True) -> list[dict]:
    """The commands to put in a heartbeat response.

    Pending ones are handed over and marked delivered (when `mark`); delivered
    ones without a result ride along again (at-least-once). A reboot is only
    included for an agent that says it can take it as a command - the others
    get the legacy flag instead."""
    if mark:
        expire_stale(conn, at, server_id)
    # The age filter repeats what expire_stale does, so a read-only call
    # (a duplicate or rate-limited beat) never hands out a dead command.
    rows = conn.execute(
        "SELECT id, type, args_json, status FROM mon_commands"
        " WHERE server_id = ? AND status IN ('pending', 'delivered') AND finished_at IS NULL"
        " AND ((status = 'pending' AND requested_at > ?) OR (status = 'delivered' AND delivered_at > ?))"
        " ORDER BY id LIMIT 20",
        (server_id, store.iso(at - PENDING_TTL), store.iso(at - DELIVERED_TTL)),
    ).fetchall()
    out = []
    for row in rows:
        if row["type"] == "reboot" and "reboot" not in capabilities:
            continue
        out.append({"id": row["id"], "type": row["type"], "args": store.loads(row["args_json"], {}) or {}})
        if mark and row["status"] == "pending":
            conn.execute(
                "UPDATE mon_commands SET status = 'delivered', delivered_at = ? WHERE id = ?",
                (store.iso(at), row["id"]),
            )
    return out


def mark_legacy_reboot_delivered(conn: sqlite3.Connection, server_id: int, at: datetime) -> int:
    """A v1 agent got `reboot: true`. It can't report back, so the audit row
    is closed here, honestly: delivered, with no result."""
    return conn.execute(
        "UPDATE mon_commands SET status = 'delivered', delivered_at = COALESCE(delivered_at, ?),"
        " finished_at = ?, output = 'sent to the agent through the legacy reboot flag'"
        " WHERE server_id = ? AND type = 'reboot' AND status = 'pending'",
        (store.iso(at), store.iso(at), server_id),
    ).rowcount


def record_results(conn: sqlite3.Connection, server_id: int, results, at: datetime) -> int:
    """Store what the agent reports. Only this server's own commands, and only
    ones that have no final result yet (a repeated report changes nothing)."""
    applied = 0
    for res in results or []:
        row = conn.execute(
            "SELECT type, args_json, status, finished_at FROM mon_commands WHERE id = ? AND server_id = ?",
            (res.id, server_id),
        ).fetchone()
        if row is None or row["status"] in ("ok", "failed", "rejected"):
            continue
        conn.execute(
            "UPDATE mon_commands SET status = ?, finished_at = ?, exit_code = ?, output = ?, error = ?,"
            " delivered_at = COALESCE(delivered_at, ?) WHERE id = ?",
            (
                res.status,
                store.iso(store.parse_iso(res.finished_at) or at),
                res.exit_code,
                redact(res.output),
                redact(res.error),
                store.iso(at),
                res.id,
            ),
        )
        applied += 1
        if row["type"] == "cert_remove" and res.status == "ok":
            # acme.sh no longer renews it, so the expiry alerts would only be
            # noise: stop watching the domain (a person's own entry is kept).
            domain = (store.loads(row["args_json"], {}) or {}).get("domain")
            if domain:
                store.ignore_cert(conn, server_id, domain, REMOVED_BY, REMOVED_REASON, at, replace=False)
    return applied


def in_flight(conn: sqlite3.Connection, server_id: int, type_: str | tuple[str, ...]) -> sqlite3.Row | None:
    types = (type_,) if isinstance(type_, str) else tuple(type_)
    return conn.execute(
        f"SELECT * FROM mon_commands WHERE server_id = ? AND type IN ({', '.join('?' * len(types))})"
        " AND status IN ('pending', 'delivered') AND finished_at IS NULL LIMIT 1",
        (server_id, *types),
    ).fetchone()


def _capabilities(conn: sqlite3.Connection, server_id: int) -> list[str]:
    state = conn.execute("SELECT capabilities FROM mon_state WHERE server_id = ?", (server_id,)).fetchone()
    return store.loads(state["capabilities"], []) if state else []


def _check_domain(domain: str | None) -> str:
    domain = (domain or "").strip()
    if not DOMAIN_RE.match(domain):
        raise CommandError(400, "invalid domain")
    return domain


def _no_cert_command_in_flight(conn: sqlite3.Connection, server_id: int) -> None:
    """The agent runs one acme.sh/certbot job at a time, so a renewal and a
    removal block each other."""
    if in_flight(conn, server_id, CERT_COMMAND_TYPES) is not None:
        raise CommandError(409, "a certificate renewal or removal is already pending for this server")


def request_cert_renew(conn: sqlite3.Connection, server_id: int, domain: str, force: bool,
                       requested_by: str | None, at: datetime) -> int:
    """Validate and queue a certificate renewal (docs section 1.4 / 4)."""
    domain = _check_domain(domain)
    expire_stale(conn, at, server_id)
    caps = _capabilities(conn, server_id)
    if caps and "cert_renew" not in caps:
        raise CommandError(400, "this agent can't renew certificates")
    cert = conn.execute(
        "SELECT renewable FROM mon_certs WHERE server_id = ? AND domain = ?"
        " ORDER BY renewable DESC LIMIT 1",
        (server_id, domain),
    ).fetchone()
    if cert is None:
        raise CommandError(400, "the domain is not in the agent's latest certificate scan")
    if not cert["renewable"]:
        raise CommandError(400, "this certificate is not renewable by the agent")
    _no_cert_command_in_flight(conn, server_id)
    return create(conn, server_id, "cert_renew", {"domain": domain, "force": bool(force)}, requested_by, at)


def request_cert_remove(conn: sqlite3.Connection, server_id: int, domain: str,
                        requested_by: str | None, at: datetime) -> int:
    """Validate and queue «stop acme.sh renewing this domain». acme.sh only:
    the agent never deletes certbot lineages (nginx may be using the files)."""
    domain = _check_domain(domain)
    expire_stale(conn, at, server_id)
    sources = {row["source"] for row in conn.execute(
        "SELECT source FROM mon_certs WHERE server_id = ? AND domain = ?", (server_id, domain))}
    if not sources:
        raise CommandError(400, "the domain is not in the agent's latest certificate scan")
    if "acme.sh" not in sources:
        raise CommandError(400, "only certificates issued by acme.sh can be removed from auto-renewal "
                                f"(this one comes from {', '.join(sorted(s or 'an unknown source' for s in sources))})")
    if "cert_remove" not in _capabilities(conn, server_id):
        raise CommandError(400, "the agent on this server must be upgraded first (install.sh --upgrade)")
    _no_cert_command_in_flight(conn, server_id)
    return create(conn, server_id, "cert_remove", {"domain": domain}, requested_by, at)


def request_reboot(conn: sqlite3.Connection, server_id: int, requested_by: str | None, at: datetime) -> int:
    """Audit row for a reboot request. A second request while one is still
    in flight reuses it rather than queueing two reboots."""
    expire_stale(conn, at, server_id)
    existing = in_flight(conn, server_id, "reboot")
    if existing is not None:
        return int(existing["id"])
    return create(conn, server_id, "reboot", {}, requested_by, at)
