"""What a superadmin can change: per-server config, global settings, silences.

Every value an agent will later act on (service names, check targets, file
paths) is validated here against a strict pattern: the agent passes them as
argv elements, never through a shell, but nothing odd should ever reach it
anyway.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta
from typing import Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.bot import texts
from backend.services.monitoring import alerts, store
from backend.utils import settings_store

UNIT_RE = re.compile(r"^[A-Za-z0-9@:._\\-]{1,128}$")
CHECK_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
IFACE_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,64}$")
PATH_RE = re.compile(r"^/[A-Za-z0-9._/@+=,~-]{1,500}$")
NODE_ID_RE = re.compile(r"^[0-9]{1,9}(:[0-9]{1,9})?$")
HOSTPORT_RE = re.compile(r"^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]{1,253}):([0-9]{1,5})$")
KINDS = tuple(texts.MON_TITLES)


class CheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    type: Literal["tcp", "http"]
    target: str = Field(max_length=512)
    timeout_ms: int = Field(default=2000, ge=100, le=30000)

    @field_validator("id")
    @classmethod
    def _id(cls, v):
        if not CHECK_ID_RE.match(v):
            raise ValueError("invalid check id")
        return v

    @model_validator(mode="after")
    def _target(self):
        if self.type == "tcp":
            m = HOSTPORT_RE.match(self.target)
            if not m or not 1 <= int(m.group(2)) <= 65535:
                raise ValueError("a tcp target must be host:port")
        else:
            u = urlparse(self.target)
            if u.scheme not in ("http", "https") or not u.hostname or re.search(r"\s", self.target):
                raise ValueError("an http target must be an http(s) URL")
        return self


def _validate_rule_values(values: dict, *, where: str) -> dict:
    """{kind: {param: number|bool|notify level}} limited to the rules and parameters that exist."""
    known = settings_store.MONITORING_DEFAULTS["rules"]
    clean: dict = {}
    for kind, params in values.items():
        if kind not in known or not isinstance(params, dict):
            raise ValueError(f"{where}: unknown rule {kind!r}")
        out = {}
        for key, value in params.items():
            if key not in known[kind]:
                raise ValueError(f"{where}: unknown parameter {kind}.{key}")
            if key == "notify":
                if not isinstance(value, str) or value not in settings_store.NOTIFY_LEVELS:
                    raise ValueError(f"{where}: {kind}.notify must be one of {', '.join(settings_store.NOTIFY_LEVELS)}")
            elif isinstance(known[kind][key], bool):
                if not isinstance(value, bool):
                    raise ValueError(f"{where}: {kind}.{key} must be true or false")
            elif isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1_000_000:
                raise ValueError(f"{where}: {kind}.{key} must be a number between 0 and 1000000")
            out[key] = value
        clean[kind] = out
    return clean


class ConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Optional[str] = Field(default=None, max_length=64)
    location: Optional[str] = Field(default=None, max_length=64)
    services: Optional[list[str]] = Field(default=None, max_length=50)
    checks: Optional[list[CheckIn]] = Field(default=None, max_length=30)
    cert_paths: Optional[list[str]] = Field(default=None, max_length=20)
    ifaces: Optional[list[str]] = Field(default=None, max_length=32)
    overrides: Optional[dict] = None
    marzban_node_ids: Optional[list[str]] = Field(default=None, max_length=50)

    @field_validator("services")
    @classmethod
    def _services(cls, v):
        for unit in v or []:
            if not UNIT_RE.match(unit):
                raise ValueError(f"invalid service name {unit!r}")
        return list(dict.fromkeys(v or []))

    @field_validator("cert_paths")
    @classmethod
    def _paths(cls, v):
        for path in v or []:
            if not PATH_RE.match(path) or ".." in path.split("/"):
                raise ValueError(f"invalid certificate path {path!r}")
        return list(dict.fromkeys(v or []))

    @field_validator("ifaces")
    @classmethod
    def _ifaces(cls, v):
        for name in v or []:
            if not IFACE_RE.match(name):
                raise ValueError(f"invalid interface name {name!r}")
        return list(dict.fromkeys(v or []))

    @field_validator("marzban_node_ids")
    @classmethod
    def _nodes(cls, v):
        for node in v or []:
            if not NODE_ID_RE.match(node):
                raise ValueError(f"invalid node id {node!r} (use <panel id>:<node id> or <node id>)")
        return list(dict.fromkeys(v or []))

    @field_validator("overrides")
    @classmethod
    def _overrides(cls, v):
        return None if v is None else _validate_rule_values(v, where="overrides")


def put_config(conn: sqlite3.Connection, server_id: int, data: ConfigIn) -> dict:
    """Apply the fields that were sent; the agent-visible ones (services,
    checks, cert paths) bump the version when they actually changed."""
    current = store.get_config(conn, server_id)
    sent = data.model_fields_set
    new = dict(current)
    for field in ("role", "location", "services", "cert_paths", "ifaces", "overrides", "marzban_node_ids"):
        if field in sent and getattr(data, field) is not None:
            new[field] = getattr(data, field)
    if "checks" in sent and data.checks is not None:
        new["checks"] = [c.model_dump() for c in data.checks]
    agent_visible = ("services", "checks", "cert_paths")
    bumped = any(new[f] != current[f] for f in agent_visible)
    version = current["version"] + (1 if bumped else 0)
    conn.execute(
        "INSERT INTO mon_config (server_id, role, location, services_json, checks_json, cert_paths_json,"
        " ifaces_json, overrides_json, version, marzban_node_ids_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(server_id) DO UPDATE SET role = excluded.role, location = excluded.location,"
        " services_json = excluded.services_json, checks_json = excluded.checks_json,"
        " cert_paths_json = excluded.cert_paths_json, ifaces_json = excluded.ifaces_json,"
        " overrides_json = excluded.overrides_json, version = excluded.version,"
        " marzban_node_ids_json = excluded.marzban_node_ids_json",
        (server_id, new["role"], new["location"], store.dumps(new["services"]), store.dumps(new["checks"]),
         store.dumps(new["cert_paths"]), store.dumps(new["ifaces"]), store.dumps(new["overrides"]),
         version,
         store.dumps(new["marzban_node_ids"])),
    )
    conn.commit()
    return store.get_config(conn, server_id)


# ----------------------------------------------------------------- settings


class NotifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: Optional[bool] = None
    channel_id: Optional[int] = None
    severities: Optional[list[Literal["info", "warning", "critical"]]] = Field(default=None, max_length=3)
    cooldown_min: Optional[int] = Field(default=None, ge=1, le=1440)
    recovery: Optional[bool] = None

    @field_validator("channel_id")
    @classmethod
    def _channel_id(cls, v):
        if v is not None and v >= 0:
            raise ValueError("monitoring notification channel_id must be negative")
        return v


class RetentionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verify_rollups_before_pruning: Optional[bool] = None
    raw_hours: Optional[int] = Field(default=None, ge=6, le=720)
    m1_days: Optional[int] = Field(default=None, ge=1, le=90)
    m5_days: Optional[int] = Field(default=None, ge=1, le=365)
    h1_days: Optional[int] = Field(default=None, ge=7, le=730)
    procs_days: Optional[int] = Field(default=None, ge=1, le=90)
    events_days: Optional[int] = Field(default=None, ge=7, le=730)
    commands_days: Optional[int] = Field(default=None, ge=7, le=730)


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interval_s: Optional[int] = Field(default=None, ge=2, le=300)
    top_interval_s: Optional[int] = Field(default=None, ge=10, le=3600)
    docker_interval_s: Optional[int] = Field(default=None, ge=10, le=3600)
    notify: Optional[NotifyIn] = None
    retention: Optional[RetentionIn] = None
    rules: Optional[dict] = None

    @field_validator("rules")
    @classmethod
    def _rules(cls, v):
        return None if v is None else _validate_rule_values(v, where="rules")


def put_settings(data: SettingsIn) -> dict:
    patch = data.model_dump(exclude_none=True)
    for section in ("notify", "retention"):
        if section in patch:
            patch[section] = {k: v for k, v in patch[section].items() if v is not None}
    return settings_store.update_monitoring_settings(patch)


# ----------------------------------------------------------------- silences


class SilenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_id: Optional[int] = Field(default=None, ge=1)
    kind: Optional[str] = None
    minutes: int = Field(default=60, ge=1, le=60 * 24 * 90)
    reason: str = Field(default="", max_length=200)

    @field_validator("kind")
    @classmethod
    def _kind(cls, v):
        if v is not None and v not in KINDS:
            raise ValueError("unknown alert kind")
        return v


def list_silences(conn: sqlite3.Connection, at: datetime) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM mon_silences WHERE ends_at > ? ORDER BY ends_at", (store.iso(at),)
    )]


def create_silence(conn: sqlite3.Connection, data: SilenceIn, by: str, at: datetime) -> dict:
    cur = conn.execute(
        "INSERT INTO mon_silences (server_id, kind, starts_at, ends_at, reason, created_by)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (data.server_id, data.kind, store.iso(at), store.iso(at + timedelta(minutes=data.minutes)),
         data.reason, by),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM mon_silences WHERE id = ?", (cur.lastrowid,)).fetchone())


def delete_silence(conn: sqlite3.Connection, silence_id: int) -> bool:
    n = conn.execute("DELETE FROM mon_silences WHERE id = ?", (silence_id,)).rowcount
    conn.commit()
    return n > 0


# ------------------------------------------------------------ ignored certs


def ignore_cert(conn: sqlite3.Connection, server_id: int, server_name: str, domain: str,
                reason: str | None, by: str, at: datetime) -> dict:
    """Stop watching a certificate. Panel-side only and instant: the open
    expiry incident (if any) closes right away, without a recovery message."""
    row = store.ignore_cert(conn, server_id, domain, by, (reason or "").strip() or None, at)
    alerts.resolve_event(conn, server_id, server_name, "cert_expiry", at, key=domain, announce=False)
    conn.commit()
    return row


def unignore_cert(conn: sqlite3.Connection, server_id: int, domain: str) -> bool:
    """Watch it again; the expiry rule applies from its next evaluation."""
    removed = store.unignore_cert(conn, server_id, domain)
    conn.commit()
    return removed
