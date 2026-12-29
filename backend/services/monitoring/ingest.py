"""Heartbeat ingestion: one agent beat in, one sample row and the state out.

Blocking by design (SQLite and SQLAlchemy): the router calls `handle_heartbeat`
in a worker thread so the event loop never waits on the database.

What a beat becomes:

* v1 (the old agent): a sample holding only the fields it knows; everything
  else stays NULL ("unknown", never zero). Response `{"reboot": bool}`.
* v2: a sample with the rates computed here from counter deltas against the
  previous beat, the latest-snapshot state (docker, services, checks, top,
  static), certificates, the command results, and a response carrying the
  config and the commands.

Rates are only computed when they can be trusted: same `boot_id` as the
previous beat, no counter went backwards, and the gap is at most 5 intervals.
Otherwise they are NULL, so a reboot, a counter reset or an outage never shows
up as a spike.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from backend.db import crud, engin
from backend.schema._input import ServerHeartbeatInput
from backend.services.monitoring import alerts, commands, store, topology
from backend.services.monitoring.models import Beat
from backend.utils.logger import logger

MAX_BODY_BYTES = 256 * 1024
# Beats from one server closer together than this are ignored (nothing is
# written); the agent's own interval is 10 s, so this only catches a loop.
MIN_BEAT_GAP_S = 2.0
# Agent clock further than this from ours: use ours and remember the skew.
SKEW_LIMIT_S = 120
GAP_FACTOR = 5
DEFAULT_INTERVAL_S = 10

# Interfaces that are not the host's own uplink: counting them in the totals
# would count the same bytes twice (container bridges) or count tunnels.
EXCLUDED_IFACE_PREFIXES = (
    "lo", "tun", "tap", "wg", "tailscale", "veth", "docker", "br-", "virbr", "cni", "flannel", "cali",
)

_last_accept: dict[int, float] = {}


class IngestError(Exception):
    def __init__(self, status_code: int, detail):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


# -------------------------------------------------------------------- entry


def handle_heartbeat(server_id: int, server_name: str, body: bytes) -> dict:
    """Process one heartbeat body for an authenticated server and return the
    response to send back."""
    if len(body) > MAX_BODY_BYTES:
        raise IngestError(413, "heartbeat body too large")
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise IngestError(422, "body is not valid JSON")
    if not isinstance(payload, dict):
        raise IngestError(422, "body must be a JSON object")

    version = payload.get("v", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise IngestError(422, "unsupported protocol version")

    mono = store.monotonic()
    last = _last_accept.get(server_id)
    if last is not None and 0 <= mono - last < MIN_BEAT_GAP_S:
        return _unchanged_response(server_id, version)
    _last_accept[server_id] = mono

    if version == 1:
        try:
            metrics = ServerHeartbeatInput.model_validate(payload)
        except ValidationError as exc:
            raise IngestError(422, _errors(exc))
        return _ingest_v1(server_id, server_name, metrics)
    try:
        beat = Beat.model_validate(payload)
    except ValidationError as exc:
        raise IngestError(422, _errors(exc))
    return _ingest_v2(server_id, server_name, beat)


def _errors(exc: ValidationError) -> list[dict]:
    return [
        {"loc": [str(p) for p in e["loc"]], "msg": e["msg"]} for e in exc.errors()[:10]
    ]


def forget(server_id: int) -> None:
    _last_accept.pop(server_id, None)


def _unchanged_response(server_id: int, version: int) -> dict:
    """The answer for a beat that is ignored: the same config, no write."""
    if version == 1:
        return {"reboot": False}
    with store.connect() as conn:
        state = conn.execute("SELECT capabilities FROM mon_state WHERE server_id = ?", (server_id,)).fetchone()
        caps = store.loads(state["capabilities"], []) if state else []
        return _v2_response(conn, server_id, caps, store.now(), mark=False, reboot=False)


def _v2_response(conn, server_id: int, caps: list[str], at: datetime, mark: bool, reboot: bool) -> dict:
    return {
        "reboot": reboot,
        "config": store.agent_config(conn, server_id),
        "commands": commands.for_agent(conn, server_id, caps, at, mark=mark),
    }


# ----------------------------------------------------------------------- v1


def _ingest_v1(server_id: int, server_name: str, m: ServerHeartbeatInput) -> dict:
    at = store.now()
    sample = {
        "cpu": m.cpu_percent,
        "mem_total": m.ram_total,
        "mem_avail": max(m.ram_total - m.ram_used, 0),
        "swap_total": m.swap_total,
        "swap_used": m.swap_used,
        "disk_total": m.disk_total,
        "disk_used": m.disk_used,
        "disk_avail": max(m.disk_total - m.disk_used, 0),
    }
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        prev = _state_row(conn, server_id)
        ts = _next_ts(at, at, prev)
        _insert_sample(conn, server_id, ts, sample)
        conn.execute(
            "INSERT INTO mon_state (server_id, last_ts, updated_at, cpu_cores, interval_s)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(server_id) DO UPDATE SET last_ts = excluded.last_ts,"
            " updated_at = excluded.updated_at, cpu_cores = excluded.cpu_cores",
            (server_id, store.iso(ts), store.iso(at), m.cpu_cores, DEFAULT_INTERVAL_S),
        )
        conn.commit()
    reboot = _update_legacy(server_id, m.model_dump())
    _after(server_id, server_name, alerts.Ctx(
        server_id=server_id, server_name=server_name, ts=ts, interval_s=DEFAULT_INTERVAL_S,
        sample=sample, prev_state=prev, is_v2=False,
    ))
    if reboot:
        with store.connect() as conn:
            commands.mark_legacy_reboot_delivered(conn, server_id, at)
            conn.commit()
    return {"reboot": reboot}


# ----------------------------------------------------------------------- v2


def _ingest_v2(server_id: int, server_name: str, beat: Beat) -> dict:
    at = store.now()
    agent = beat.agent
    boot_id = agent.boot_id if agent else None
    seq = agent.seq if agent else None
    interval = beat.interval_s or DEFAULT_INTERVAL_S

    agent_ts = store.parse_iso(beat.ts)
    skew = (agent_ts - at).total_seconds() if agent_ts else None
    clamped = agent_ts is None or abs(skew) > SKEW_LIMIT_S

    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        prev = _state_row(conn, server_id)
        prev_caps = store.loads(prev["capabilities"], []) if prev else []
        caps = list(agent.capabilities) if agent and agent.capabilities else prev_caps

        if (prev is not None and boot_id and seq is not None
                and prev["boot_id"] == boot_id and prev["seq"] == seq):
            # The agent resent a beat we already stored (its retry after a lost
            # response): nothing to write, and it gets the same answer.
            conn.rollback()
            return _v2_response(conn, server_id, caps, at, mark=False, reboot=False)

        ts = _next_ts(at, None if clamped else agent_ts, prev)
        prev_counters = store.loads(prev["prev_counters_json"], {}) if prev else {}
        stored_cfg = store.get_config(conn, server_id)

        fast = beat.fast
        sample, counters, oom_delta = _build_sample(
            fast, prev_counters, boot_id, ts, interval, stored_cfg["ifaces"]
        )
        sample["oom_kills"] = oom_delta
        _insert_sample(conn, server_id, ts, sample)

        restarts = alerts.update_restart_history(
            prev_counters.get("rc") or {}, beat.docker, ts, store.settings()
        ) if beat.docker is not None else (prev_counters.get("rc") or {})
        streaks = alerts.update_check_streaks(prev_counters.get("chk") or {}, beat.checks) \
            if beat.checks is not None else (prev_counters.get("chk") or {})
        new_counters = {
            "ts": store.iso(ts), "boot_id": boot_id, "c": counters,
            "rc": restarts, "chk": streaks,
        }

        docker_snap = _snapshot(ts, beat.docker) if beat.docker is not None else None
        services_snap = _snapshot(ts, {"services": [s.model_dump() for s in beat.services]}) \
            if beat.services is not None else None
        checks_snap = _snapshot(ts, {"checks": [c.model_dump() for c in beat.checks]}) \
            if beat.checks is not None else None
        top_snap = _snapshot(ts, beat.top) if beat.top is not None else None
        static_snap = _snapshot(ts, beat.static) if beat.static is not None else None

        cores = fast.cpu.cores if fast and fast.cpu else None
        conn.execute(
            "INSERT INTO mon_state (server_id, boot_id, seq, last_ts, agent_version, capabilities,"
            " static_json, docker_json, services_json, checks_json, top_json, prev_counters_json,"
            " updated_at, interval_s, cpu_cores, clock_skew_s)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(server_id) DO UPDATE SET boot_id = excluded.boot_id, seq = excluded.seq,"
            " last_ts = excluded.last_ts,"
            " agent_version = COALESCE(excluded.agent_version, mon_state.agent_version),"
            " capabilities = excluded.capabilities,"
            " static_json = COALESCE(excluded.static_json, mon_state.static_json),"
            " docker_json = COALESCE(excluded.docker_json, mon_state.docker_json),"
            " services_json = COALESCE(excluded.services_json, mon_state.services_json),"
            " checks_json = COALESCE(excluded.checks_json, mon_state.checks_json),"
            " top_json = COALESCE(excluded.top_json, mon_state.top_json),"
            " prev_counters_json = excluded.prev_counters_json, updated_at = excluded.updated_at,"
            " interval_s = excluded.interval_s,"
            " cpu_cores = COALESCE(excluded.cpu_cores, mon_state.cpu_cores),"
            " clock_skew_s = excluded.clock_skew_s",
            (
                server_id, boot_id, seq, store.iso(ts), agent.version if agent else None,
                store.dumps(caps), static_snap, docker_snap, services_snap, checks_snap, top_snap,
                store.dumps(new_counters), store.iso(at), interval, cores,
                round(skew, 1) if skew is not None else None,
            ),
        )

        if beat.top is not None:
            _store_processes(conn, server_id, ts, beat.top)
        if beat.certs is not None:
            _sync_certs(conn, server_id, beat.certs, at)
        if beat.topology is not None:
            topology.record_agent_topology(conn, server_id, beat.topology, at)
        if beat.results:
            commands.record_results(conn, server_id, beat.results, at)

        reboot_as_command = "reboot" in caps
        response = _v2_response(conn, server_id, caps, at, mark=True, reboot=False)
        conn.commit()

    # The legacy columns the current dashboard card reads, and the legacy
    # reboot flag: a v2 agent that can take a reboot as a command never gets
    # `reboot: true` (the flag is cleared so it can't fire later).
    flag = _update_legacy(server_id, _legacy_metrics(fast, sample, cores))
    if flag and not reboot_as_command:
        response["reboot"] = True
        with store.connect() as conn:
            commands.mark_legacy_reboot_delivered(conn, server_id, at)
            conn.commit()

    _after(server_id, server_name, alerts.Ctx(
        server_id=server_id, server_name=server_name, ts=ts, interval_s=interval, sample=sample,
        prev_state=prev, is_v2=True, boot_id=boot_id,
        agent_version=agent.version if agent else None,
        docker=beat.docker.model_dump() if beat.docker is not None else None,
        services=[s.model_dump() for s in beat.services] if beat.services is not None else None,
        checks=[c.model_dump() for c in beat.checks] if beat.checks is not None else None,
        certs_present=beat.certs is not None,
        restarts=restarts, streaks=streaks,
    ))
    return response


def _after(server_id: int, server_name: str, ctx: alerts.Ctx) -> None:
    """Alert evaluation never fails a heartbeat: the sample is already stored."""
    try:
        with store.connect() as conn:
            alerts.after_ingest(conn, ctx)
    except Exception:
        logger.exception("monitoring: alert evaluation failed for server #%s", server_id)


# ------------------------------------------------------------------ helpers


def _state_row(conn: sqlite3.Connection, server_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM mon_state WHERE server_id = ?", (server_id,)).fetchone()
    return dict(row) if row else None


def _next_ts(at: datetime, agent_ts: datetime | None, prev: dict | None) -> datetime:
    """The timestamp a sample is stored under: the agent's own clock when it
    agrees with ours, ours otherwise - and always later than the previous
    sample, so (server_id, ts) can't collide."""
    ts = agent_ts or at
    last = store.parse_iso(prev["last_ts"]) if prev and prev.get("last_ts") else None
    if last is not None and ts <= last:
        ts = max(at, last + timedelta(seconds=1))
    return ts


def _snapshot(ts: datetime, payload) -> str:
    body = payload if isinstance(payload, dict) else payload.model_dump()
    return store.dumps({"ts": store.iso(ts), **body})


def _insert_sample(conn: sqlite3.Connection, server_id: int, ts: datetime, sample: dict) -> None:
    cols = [c for c in store.SAMPLE_COLUMNS if sample.get(c) is not None]
    conn.execute(
        f"INSERT OR REPLACE INTO mon_samples (server_id, ts{''.join(', ' + c for c in cols)})"
        f" VALUES (?, ?{', ?' * len(cols)})",
        (server_id, store.iso(ts), *[sample[c] for c in cols]),
    )


def select_ifaces(ifaces, configured: list[str]):
    """The interfaces the main totals are made of: the configured names, or
    else every reported interface that isn't loopback, a tunnel or a bridge."""
    if configured:
        wanted = set(configured)
        return [i for i in ifaces if i.name in wanted]
    return [i for i in ifaces if not i.name.startswith(EXCLUDED_IFACE_PREFIXES)]


def _delta(cur, prev):
    if cur is None or prev is None or cur < prev:
        return None
    return cur - prev


def _rate(value, gap: float):
    return None if value is None else round(value / gap, 3)


def _build_sample(fast, prev_counters: dict, boot_id, ts: datetime, interval: int, ifaces_cfg: list[str]):
    """The sample row, the counters to remember, and the OOM kills since the
    previous beat."""
    sample: dict = {}
    counters: dict = {}
    oom_delta = None
    if fast is None:
        return sample, counters, oom_delta

    if fast.cpu:
        c = fast.cpu
        sample.update(cpu=c.pct, cpu_user=c.user, cpu_sys=c.system, cpu_iowait=c.iowait, cpu_steal=c.steal)
    if fast.load:
        for name, value in zip(("load1", "load5", "load15"), fast.load):
            sample[name] = value
    if fast.psi:
        p = fast.psi
        if p.cpu:
            sample.update(psi_cpu10=p.cpu.some10, psi_cpu60=p.cpu.some60)
        if p.mem:
            sample.update(psi_mem10=p.mem.some10, psi_mem60=p.mem.some60,
                          psi_memfull10=p.mem.full10, psi_memfull60=p.mem.full60)
        if p.io:
            sample.update(psi_io10=p.io.some10, psi_io60=p.io.some60)
    if fast.procs:
        sample.update(procs_running=fast.procs.running, procs_blocked=fast.procs.blocked)
    if fast.mem:
        m = fast.mem
        sample.update(mem_total=m.total, mem_avail=m.available, swap_total=m.swap_total, swap_used=m.swap_used)

    root = _root_mount(fast.disk.mounts) if fast.disk else None
    if root is not None:
        sample.update(disk_total=root.total, disk_used=root.used, disk_avail=root.avail)
    if fast.disk:
        pcts = [m.inodes_used * 100.0 / m.inodes_total for m in fast.disk.mounts
                if m.inodes_total and m.inodes_used is not None]
        if pcts:
            sample["inode_pct"] = round(min(max(pcts), 100.0), 2)

    tcp = fast.net.tcp if fast.net else None
    if tcp:
        sample.update(tcp_estab=tcp.curr_estab, tcp_timewait=tcp.time_wait)
    ct = fast.net.conntrack if fast.net else None
    if ct and ct.max:
        if ct.count is not None:
            sample["conntrack_pct"] = round(min(ct.count * 100.0 / ct.max, 100.0), 2)

    # ---- counters -> rates
    if fast.vm:
        counters.update(pswpin=fast.vm.pswpin, pswpout=fast.vm.pswpout, oom=fast.vm.oom_kill)
    if tcp:
        counters.update(retrans=tcp.retrans_segs, out_segs=tcp.out_segs)
    if fast.disk and fast.disk.io:
        counters.update(rd=fast.disk.io.read_bytes, wr=fast.disk.io.write_bytes)
    if fast.net:
        counters["if"] = {
            i.name: [i.rx_bytes, i.tx_bytes, i.rx_errs, i.tx_errs, i.rx_drop, i.tx_drop]
            for i in fast.net.ifaces
        }
    counters = {k: v for k, v in counters.items() if v is not None}

    prev = prev_counters.get("c") or {}
    same_boot = bool(boot_id) and prev_counters.get("boot_id") == boot_id
    prev_ts = store.parse_iso(prev_counters.get("ts"))
    gap = (ts - prev_ts).total_seconds() if prev_ts else None

    if same_boot:
        # A kill count only ever grows, so a delta is meaningful however long
        # the gap was - an OOM during an outage still has to be reported.
        oom_delta = _delta(counters.get("oom"), prev.get("oom"))

    if not (same_boot and gap and 0 < gap <= GAP_FACTOR * interval):
        return sample, counters, oom_delta

    sample["swapin_ps"] = _rate(_delta(counters.get("pswpin"), prev.get("pswpin")), gap)
    sample["swapout_ps"] = _rate(_delta(counters.get("pswpout"), prev.get("pswpout")), gap)
    sample["disk_read_bps"] = _rate(_delta(counters.get("rd"), prev.get("rd")), gap)
    sample["disk_write_bps"] = _rate(_delta(counters.get("wr"), prev.get("wr")), gap)
    d_out = _delta(counters.get("out_segs"), prev.get("out_segs"))
    d_ret = _delta(counters.get("retrans"), prev.get("retrans"))
    if d_out and d_ret is not None:
        sample["tcp_retrans_pct"] = round(min(d_ret * 100.0 / d_out, 100.0), 3)

    if fast.net:
        prev_if = prev.get("if") or {}
        sums = [0, 0, 0, 0]  # rx, tx bytes; errors; drops
        usable = False
        broken = False
        for iface in select_ifaces(fast.net.ifaces, ifaces_cfg):
            before = prev_if.get(iface.name)
            if before is None:
                continue  # new interface: no delta yet
            now_ = [iface.rx_bytes, iface.tx_bytes, iface.rx_errs, iface.tx_errs, iface.rx_drop, iface.tx_drop]
            deltas = [_delta(a, b) for a, b in zip(now_, before)]
            if any(d is None for d in deltas[:2]):
                broken = True  # a byte counter went backwards or is missing
                break
            usable = True
            sums[0] += deltas[0]
            sums[1] += deltas[1]
            sums[2] += sum(d for d in deltas[2:4] if d is not None)
            sums[3] += sum(d for d in deltas[4:6] if d is not None)
        if usable and not broken:
            sample["net_rx_bytes"], sample["net_tx_bytes"] = sums[0], sums[1]
            sample["net_rx_bps"], sample["net_tx_bps"] = _rate(sums[0], gap), _rate(sums[1], gap)
            sample["net_errs"], sample["net_drops"] = _rate(sums[2], gap), _rate(sums[3], gap)
    return sample, counters, oom_delta


def _root_mount(mounts):
    if not mounts:
        return None
    for m in mounts:
        if m.path == "/":
            return m
    return max(mounts, key=lambda m: m.total or 0)


def _store_processes(conn: sqlite3.Connection, server_id: int, ts: datetime, top) -> None:
    """One row per process name: several processes of one name (workers) are
    summed, which is also what keeps the (server, ts, name) key unique."""
    merged: dict[str, list] = {}
    for p in top.processes:
        slot = merged.setdefault(p.name, [0.0, 0])
        slot[0] += p.cpu_pct or 0.0
        slot[1] += p.rss or 0
    conn.executemany(
        "INSERT OR REPLACE INTO mon_proc_samples (server_id, ts, name, cpu_pct, rss) VALUES (?, ?, ?, ?, ?)",
        [(server_id, store.iso(ts), name, round(cpu, 2), rss) for name, (cpu, rss) in merged.items()],
    )


def _sync_certs(conn: sqlite3.Connection, server_id: int, certs, at: datetime) -> None:
    """The agent's scan is the whole truth: upsert what it lists, drop the rest."""
    seen = store.iso(at)
    keep = set()
    for c in certs:
        keep.add((c.domain, c.path))
        conn.execute(
            "INSERT INTO mon_certs (server_id, domain, source, path, not_after, not_before, issuer,"
            " sans_json, renewable, auto_renew, seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(server_id, domain, path) DO UPDATE SET source = excluded.source,"
            " not_after = excluded.not_after, not_before = excluded.not_before,"
            " issuer = excluded.issuer, sans_json = excluded.sans_json,"
            " renewable = excluded.renewable, auto_renew = excluded.auto_renew, seen_at = excluded.seen_at",
            (
                server_id, c.domain, c.source, c.path,
                store.iso(store.parse_iso(c.not_after)) if store.parse_iso(c.not_after) else None,
                store.iso(store.parse_iso(c.not_before)) if store.parse_iso(c.not_before) else None,
                c.issuer, store.dumps(c.sans), int(c.renewable), int(c.auto_renew), seen,
            ),
        )
    for row in conn.execute("SELECT domain, path FROM mon_certs WHERE server_id = ?", (server_id,)).fetchall():
        if (row["domain"], row["path"]) not in keep:
            conn.execute(
                "DELETE FROM mon_certs WHERE server_id = ? AND domain = ? AND path = ?",
                (server_id, row["domain"], row["path"]),
            )


def _legacy_metrics(fast, sample: dict, cores) -> dict:
    """The v1-shaped numbers for the columns on the `servers` row."""
    total, avail = sample.get("mem_total"), sample.get("mem_avail")
    used = fast.mem.used if fast and fast.mem and fast.mem.used else (
        max(total - avail, 0) if total is not None and avail is not None else None
    )
    return {
        "cpu_percent": sample.get("cpu"),
        "cpu_cores": cores,
        "ram_used": used,
        "ram_total": total,
        "swap_used": sample.get("swap_used"),
        "swap_total": sample.get("swap_total"),
        "disk_used": sample.get("disk_used"),
        "disk_total": sample.get("disk_total"),
    }


def _update_legacy(server_id: int, metrics: dict) -> bool:
    """Keep the `servers` row current (the existing dashboard card reads it)
    and consume the legacy reboot flag; returns whether it was set."""
    session = engin.sessionLocal()
    try:
        server = crud.get_server_by_id(session, server_id)
        if server is None:
            return False
        return crud.record_server_heartbeat(session, server, metrics)
    except Exception:
        session.rollback()
        logger.exception("monitoring: could not update the legacy server row #%s", server_id)
        return False
    finally:
        session.close()
