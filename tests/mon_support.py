"""A fake agent and small readers for the monitoring tests."""

from __future__ import annotations

import json
from datetime import timedelta

from backend.services.monitoring import ingest, store

GB = 1024 ** 3
MB = 1024 ** 2


class Agent:
    """Builds v2 heartbeats the way the Go agent does: cumulative counters that
    keep growing, a `seq` that keeps counting, a clock that is the test's
    clock. `tick()` advances time by the interval and sends one beat."""

    def __init__(self, clock, server, *, boot="boot-1", caps=("psi", "reboot", "cert_renew", "docker"),
                 interval=10, version="2.0.0"):
        self.clock, self.server = clock, server
        self.boot, self.caps, self.interval, self.version = boot, list(caps), interval, version
        self.seq = 0
        self.rx = self.tx = 10_000_000
        self.rx_errs = self.tx_errs = self.rx_drop = self.tx_drop = 0
        self.pswpin = self.pswpout = 100
        self.oom = 0
        self.retrans, self.out_segs = 100, 10_000
        self.read_bytes = self.write_bytes = 1_000_000
        self.last = None

    # one beat's content ---------------------------------------------------

    def payload(self, *, cpu=10.0, mem_total=2 * GB, mem_avail=1 * GB, swap_total=1 * GB, swap_used=0,
                disk_pct=40.0, disk_total=100 * GB, inodes_pct=10.0, psi_cpu60=0.0, psi_mem60=0.0,
                psi_memfull60=0.0, rx_rate=1000, tx_rate=500, err_rate=0, drop_rate=0, swap_rate=0,
                oom_inc=0, retrans_pct=0.1, io_rate=2000, conntrack=(100, 1000), ts=None, extra=None,
                ifaces=None, bump=True, **sections):
        if bump:
            self.seq += 1
            s = self.interval
            self.rx += int(rx_rate * s)
            self.tx += int(tx_rate * s)
            self.rx_errs += int(err_rate * s)
            self.rx_drop += int(drop_rate * s)
            self.pswpin += int(swap_rate * s / 2)
            self.pswpout += int(swap_rate * s / 2)
            self.oom += oom_inc
            self.out_segs += 1000
            self.retrans += int(1000 * retrans_pct / 100)
            self.read_bytes += int(io_rate * s)
            self.write_bytes += int(io_rate * s)
        iface_list = ifaces if ifaces is not None else [
            {"name": "eth0", "rx_bytes": self.rx, "tx_bytes": self.tx, "rx_errs": self.rx_errs,
             "tx_errs": self.tx_errs, "rx_drop": self.rx_drop, "tx_drop": self.tx_drop, "up": True},
            {"name": "lo", "rx_bytes": 999, "tx_bytes": 999},
            {"name": "wg0", "rx_bytes": self.rx * 2, "tx_bytes": self.tx * 2},
        ]
        used = int(disk_total * disk_pct / 100)
        body = {
            "v": 2,
            "agent": {"version": self.version, "boot_id": self.boot, "uptime_s": 1000 + self.seq * 10,
                      "seq": self.seq, "capabilities": self.caps},
            "ts": store.iso(ts or self.clock()),
            "interval_s": self.interval,
            "fast": {
                "cpu": {"pct": cpu, "user": cpu * 0.7, "system": cpu * 0.3, "iowait": 1.0, "steal": 0.0,
                        "cores": 2},
                "load": [0.5, 0.4, 0.3],
                "psi": {"cpu": {"some10": psi_cpu60, "some60": psi_cpu60},
                        "mem": {"some10": psi_mem60, "some60": psi_mem60, "full10": psi_memfull60,
                                "full60": psi_memfull60},
                        "io": {"some10": 0, "some60": 0}},
                "procs": {"running": 2, "blocked": 0, "total": 100},
                "mem": {"total": mem_total, "available": mem_avail, "used": mem_total - mem_avail,
                        "swap_total": swap_total, "swap_used": swap_used},
                "vm": {"pswpin": self.pswpin, "pswpout": self.pswpout, "oom_kill": self.oom},
                "net": {"ifaces": iface_list,
                        "tcp": {"retrans_segs": self.retrans, "out_segs": self.out_segs, "curr_estab": 50,
                                "time_wait": 5},
                        "conntrack": {"count": conntrack[0], "max": conntrack[1]}},
                "disk": {"mounts": [{"path": "/", "fs": "ext4", "total": disk_total, "used": used,
                                     "avail": disk_total - used, "inodes_total": 1000,
                                     "inodes_used": int(inodes_pct * 10)}],
                         "io": {"read_bytes": self.read_bytes, "write_bytes": self.write_bytes}},
            },
        }
        body.update(sections)
        if extra:
            body.update(extra)
        return body

    # sending ---------------------------------------------------------------

    def send_raw(self, payload: dict) -> dict:
        self.last = ingest.handle_heartbeat(self.server.id, self.server.name, json.dumps(payload).encode())
        return self.last

    def send(self, **kw) -> dict:
        return self.send_raw(self.payload(**kw))

    def tick(self, **kw) -> dict:
        self.clock.advance(seconds=self.interval)
        return self.send(**kw)

    def run(self, seconds: int, **kw) -> dict:
        resp = None
        for _ in range(int(seconds / self.interval)):
            resp = self.tick(**kw)
        return resp


# ----------------------------------------------------------------- readers


def rows(table: str, where: str = "1=1", params: tuple = ()) -> list[dict]:
    with store.connect() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY 1, 2, 3", params)]


def samples(server_id: int) -> list[dict]:
    with store.connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM mon_samples WHERE server_id = ? ORDER BY ts", (server_id,))]


def events(server_id: int | None = None, kind: str | None = None, open_only: bool = False) -> list[dict]:
    sql, params = "SELECT * FROM mon_events WHERE 1=1", []
    if server_id is not None:
        sql += " AND server_id = ?"
        params.append(server_id)
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    if open_only:
        sql += " AND resolved_at IS NULL"
    with store.connect() as conn:
        return [dict(r) for r in conn.execute(sql + " ORDER BY id", params)]


def state(server_id: int) -> dict | None:
    with store.connect() as conn:
        row = conn.execute("SELECT * FROM mon_state WHERE server_id = ?", (server_id,)).fetchone()
        return dict(row) if row else None


def insert_samples(server_id: int, start, count: int, step: int = 10, **values):
    """Raw sample rows written straight to the table (for rollup/retention tests)."""
    with store.connect() as conn:
        for i in range(count):
            vals = {k: (v(i) if callable(v) else v) for k, v in values.items()}
            cols = ", ".join(vals)
            conn.execute(
                f"INSERT OR REPLACE INTO mon_samples (server_id, ts{', ' + cols if cols else ''})"
                f" VALUES (?, ?{', ?' * len(vals)})",
                (server_id, store.iso(start + timedelta(seconds=step * i)), *vals.values()),
            )
        conn.commit()
