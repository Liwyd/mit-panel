"""What an agent may send (docs/monitoring.md section 1).

Every field is optional and bounded: a missing one means "unknown" (stored as
NULL, never as zero), an out-of-range number or an over-long list rejects the
beat. Unknown fields are ignored, so a newer agent can talk to an older panel,
and nothing the models don't name is ever stored.
"""

from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

MAX_INT = 2**63 - 1


def _clamp_pct(value):
    """Percentages are clamped into 0-100: a float that rounds to 100.0000001
    is noise, not a reason to drop a beat. NaN/inf are rejected."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("not a number")
    value = float(value)
    if math.isnan(value) or math.isinf(value):
        raise ValueError("not a finite number")
    return min(max(value, 0.0), 100.0)


Pct = Annotated[Optional[float], BeforeValidator(_clamp_pct)]
Count = Annotated[Optional[int], Field(default=None, ge=0, le=MAX_INT)]
Gauge = Annotated[Optional[float], Field(default=None, ge=0, le=1e15, allow_inf_nan=False)]
Short = Annotated[Optional[str], Field(default=None, max_length=256)]


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Cpu(_M):
    pct: Pct = None
    user: Pct = None
    system: Pct = None
    iowait: Pct = None
    steal: Pct = None
    softirq: Pct = None
    idle: Pct = None
    cores: Optional[int] = Field(default=None, ge=0, le=4096)


class PsiLine(_M):
    some10: Pct = None
    some60: Pct = None
    some300: Pct = None
    full10: Pct = None
    full60: Pct = None
    full300: Pct = None


class Psi(_M):
    cpu: Optional[PsiLine] = None
    mem: Optional[PsiLine] = None
    io: Optional[PsiLine] = None


class Procs(_M):
    running: Count = None
    blocked: Count = None
    total: Count = None


class Mem(_M):
    total: Count = None
    available: Count = None
    used: Count = None
    buffers: Count = None
    cached: Count = None
    swap_total: Count = None
    swap_used: Count = None


class Vm(_M):
    pswpin: Count = None
    pswpout: Count = None
    oom_kill: Count = None


class Iface(_M):
    name: str = Field(min_length=1, max_length=64)
    rx_bytes: Count = None
    tx_bytes: Count = None
    rx_packets: Count = None
    tx_packets: Count = None
    rx_errs: Count = None
    tx_errs: Count = None
    rx_drop: Count = None
    tx_drop: Count = None
    up: Optional[bool] = None
    speed_mbps: Optional[int] = Field(default=None, ge=-1, le=10_000_000)
    mtu: Optional[int] = Field(default=None, ge=0, le=100_000)


class Tcp(_M):
    retrans_segs: Count = None
    out_segs: Count = None
    in_segs: Count = None
    attempt_fails: Count = None
    estab_resets: Count = None
    listen_overflows: Count = None
    listen_drops: Count = None
    timeouts: Count = None
    curr_estab: Count = None
    time_wait: Count = None


class Conntrack(_M):
    count: Count = None
    max: Count = None


class Softnet(_M):
    dropped: Count = None
    time_squeeze: Count = None


class Net(_M):
    ifaces: list[Iface] = Field(default_factory=list, max_length=64)
    tcp: Optional[Tcp] = None
    conntrack: Optional[Conntrack] = None
    softnet: Optional[Softnet] = None


class Mount(_M):
    path: str = Field(max_length=512)
    fs: Short = None
    total: Count = None
    used: Count = None
    avail: Count = None
    inodes_total: Count = None
    inodes_used: Count = None


class DiskIO(_M):
    read_bytes: Count = None
    write_bytes: Count = None
    reads: Count = None
    writes: Count = None
    io_ms: Count = None


class Disk(_M):
    mounts: list[Mount] = Field(default_factory=list, max_length=64)
    io: Optional[DiskIO] = None


class Fast(_M):
    cpu: Optional[Cpu] = None
    load: Optional[list[float]] = Field(default=None, max_length=3)
    psi: Optional[Psi] = None
    procs: Optional[Procs] = None
    mem: Optional[Mem] = None
    vm: Optional[Vm] = None
    net: Optional[Net] = None
    disk: Optional[Disk] = None


class Process(_M):
    pid: Optional[int] = Field(default=None, ge=0, le=2**31)
    name: str = Field(min_length=1, max_length=128)
    cpu_pct: Optional[float] = Field(default=None, ge=0, le=100_000, allow_inf_nan=False)
    rss: Count = None
    uptime_s: Count = None
    container: Short = None


class Top(_M):
    processes: list[Process] = Field(default_factory=list, max_length=64)


class Container(_M):
    id: Optional[str] = Field(default=None, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    image: Short = None
    state: Short = None
    status: Short = None
    restart_count: Count = None
    oom_killed: Optional[bool] = None
    health: Short = None
    started_at: Short = None
    cpu_pct: Optional[float] = Field(default=None, ge=0, le=100_000, allow_inf_nan=False)
    mem: Count = None
    log_bytes: Count = None


class Docker(_M):
    available: bool = False
    containers: list[Container] = Field(default_factory=list, max_length=200)
    images: Count = None
    volumes: Count = None


class Service(_M):
    name: str = Field(min_length=1, max_length=256)
    load: Short = None
    active: Short = None
    sub: Short = None
    restarts: Count = None
    since: Short = None


class Check(_M):
    id: str = Field(min_length=1, max_length=128)
    ok: bool
    ms: Count = None
    error: Optional[str] = Field(default=None, max_length=512)


class Static(_M):
    hostname: Short = None
    kernel: Short = None
    os: Short = None
    arch: Short = None
    cpu_model: Short = None
    virt: Short = None
    tcp_cc: Short = None
    qdisc: Short = None
    ipv4: Optional[bool] = None
    ipv6: Optional[bool] = None
    ifaces_default: Short = None


class Cert(_M):
    domain: str = Field(min_length=1, max_length=253)
    sans: list[str] = Field(default_factory=list, max_length=100)
    source: Short = None
    path: str = Field(max_length=1024)
    ecc: Optional[bool] = None
    not_before: Short = None
    not_after: Short = None
    issuer: Short = None
    renewable: bool = False
    auto_renew: bool = False


class Result(_M):
    id: int = Field(ge=0, le=MAX_INT)
    status: Literal["ok", "failed", "rejected"]
    started_at: Short = None
    finished_at: Short = None
    exit_code: Optional[int] = Field(default=None, ge=-1000, le=1000)
    output: Optional[str] = Field(default=None, max_length=64 * 1024)
    error: Optional[str] = Field(default=None, max_length=8 * 1024)


class AgentInfo(_M):
    version: Short = None
    boot_id: Optional[str] = Field(default=None, max_length=128)
    uptime_s: Count = None
    seq: Count = None
    capabilities: list[str] = Field(default_factory=list, max_length=32)


class TopologyHost(_M):
    hostname: Optional[str] = Field(default=None, max_length=128)
    addresses: list[str] = Field(default_factory=list, max_length=16)

    @field_validator("addresses")
    @classmethod
    def safe_addresses(cls, values):
        if any(not value or len(value) > 253 or any(c in value for c in " /@?#") for value in values):
            raise ValueError("topology host addresses must be host names or IPs")
        return list(dict.fromkeys(values))


class TopologyService(_M):
    key: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    kind: str = Field(min_length=1, max_length=64)
    status: Optional[str] = Field(default=None, max_length=64)
    listen_address: Optional[str] = Field(default=None, max_length=253)
    listen_port: Optional[int] = Field(default=None, ge=1, le=65535)
    protocol: Optional[str] = Field(default=None, max_length=64)
    evidence: str = Field(min_length=1, max_length=64)

    @field_validator("listen_address")
    @classmethod
    def safe_listener(cls, value):
        if value is not None and (not value or any(c in value for c in " /@?#") or "://" in value):
            raise ValueError("listen_address must be a host or IP, without a URL or credentials")
        return value


class TopologyEndpoint(_M):
    key: str = Field(min_length=1, max_length=128)
    kind: str = Field(min_length=1, max_length=64)
    source_key: Optional[str] = Field(default=None, max_length=128)
    local_port: Optional[int] = Field(default=None, ge=1, le=65535)
    remote_address: Optional[str] = Field(default=None, max_length=253)
    remote_port: Optional[int] = Field(default=None, ge=1, le=65535)
    protocol: Optional[str] = Field(default=None, max_length=64)
    evidence: str = Field(min_length=1, max_length=64)
    direction: Optional[Literal["egress", "ingress", "dial", "listen", "peer"]] = None
    role: Optional[Literal["iran", "kharej"]] = None
    observed_at: Optional[str] = Field(default=None, max_length=40)
    established_count: Optional[int] = Field(default=None, ge=0, le=2**64 - 1)
    conntrack_flows: Optional[int] = Field(default=None, ge=0, le=2**64 - 1)
    tx_bytes: Optional[int] = Field(default=None, ge=0, le=2**64 - 1)
    rx_bytes: Optional[int] = Field(default=None, ge=0, le=2**64 - 1)
    interface_name: Optional[str] = Field(default=None, max_length=32)
    interface_rx_bytes: Optional[int] = Field(default=None, ge=0, le=2**64 - 1)
    interface_tx_bytes: Optional[int] = Field(default=None, ge=0, le=2**64 - 1)

    @field_validator("remote_address")
    @classmethod
    def safe_remote(cls, value):
        if value is not None and (not value or any(c in value for c in " /@?#") or "://" in value):
            raise ValueError("remote_address must be a host or IP, without a URL or credentials")
        return value

    @field_validator("observed_at")
    @classmethod
    def valid_observed_at(cls, value):
        if value is not None:
            try:
                datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
            except ValueError as exc:
                raise ValueError("observed_at must be an ISO timestamp") from exc
        return value

    @field_validator("interface_name")
    @classmethod
    def safe_interface_name(cls, value):
        if value is not None and not re.fullmatch(r"[A-Za-z0-9._:-]{1,32}", value):
            raise ValueError("interface_name contains invalid characters")
        return value


class TopologyDiagnostics(_M):
    status: Literal["complete", "partial", "empty"] = "empty"
    reasons: list[str] = Field(default_factory=list, max_length=16)

    @field_validator("reasons")
    @classmethod
    def bounded_reason_names(cls, values):
        allowed = {"no_host_addresses", "docker_unavailable", "docker_cache_stale",
                   "service_state_unavailable", "no_backpack_config", "no_xray_config",
                   "no_endpoint_config", "config_read_limited"}
        if any(len(value) > 64 or not (value in allowed or re.fullmatch(r"passive_[a-z0-9_]{1,56}", value))
               for value in values):
            raise ValueError("topology diagnostic reason is not recognized")
        return list(dict.fromkeys(values))


class Topology(_M):
    collected_at: Optional[str] = Field(default=None, max_length=40)
    host: Optional[TopologyHost] = None
    services: list[TopologyService] = Field(default_factory=list, max_length=64)
    endpoints: list[TopologyEndpoint] = Field(default_factory=list, max_length=128)
    diagnostics: Optional[TopologyDiagnostics] = None

    @field_validator("collected_at")
    @classmethod
    def valid_collected_at(cls, value):
        if value is not None:
            try:
                datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
            except ValueError as exc:
                raise ValueError("collected_at must be an ISO timestamp") from exc
        return value


class Beat(_M):
    """A v2 heartbeat."""

    v: int = Field(ge=2, le=1000)
    agent: Optional[AgentInfo] = None
    ts: Short = None
    interval_s: Optional[int] = Field(default=None, ge=1, le=3600)
    fast: Optional[Fast] = None
    top: Optional[Top] = None
    docker: Optional[Docker] = None
    services: Optional[list[Service]] = Field(default=None, max_length=100)
    checks: Optional[list[Check]] = Field(default=None, max_length=100)
    static: Optional[Static] = None
    topology: Optional[Topology] = None
    certs: Optional[list[Cert]] = Field(default=None, max_length=100)
    results: Optional[list[Result]] = Field(default=None, max_length=50)
