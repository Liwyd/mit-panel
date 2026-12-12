"""The alert engine: rules over recent samples and snapshots -> incidents.

Observational only: the engine records incidents and tells the superadmins;
it never restarts, reboots or fixes anything (docs/monitoring.md, section 3).

How a rule decides:

* A rule is *sustained*: its condition must hold for the window the rule
  names. Over the samples of that window, at least `MIN_COVERAGE` of the
  expected samples must be present (a gap is neither "busy" nor "idle", it just
  isn't evidence) and at least `MIN_SHARE` of the present ones must satisfy the
  condition. A single spike therefore never fires, and neither does a window
  that is mostly missing.
* Hysteresis: an open incident is only resolved when the *recovery* condition
  is sustained; between the trigger and the recovery thresholds it stays open
  and is left alone.
* One open incident per (server, kind, key): a condition that stays active
  updates `updated_at`/`detail` of the same row, never a new one.

Telegram: warning/critical only (a setting), silences and acknowledgements
suppress it (the incident is still recorded), at most one message per
(server, kind) per cooldown, plus a recovery message for incidents that were
announced.
"""

from __future__ import annotations

import html
import math
import sqlite3
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from backend.bot import texts
from backend.services.monitoring import commands, notify, store
from backend.utils.logger import logger

MIN_COVERAGE = 0.8
MIN_SHARE = 0.8
# How much of the window's start may be without evidence (10 %).
MAX_START_GAP = 0.1
MB = 1024 * 1024
GB = 1024 * MB
LOOKBACK_MIN = 16  # the floor: the longest default window plus a minute
MAX_LOOKBACK_MIN = 180  # the most samples a rule evaluation will read

# The panel was down too, so beats missing right after a start say nothing
# about the agents; the fleet loop doesn't raise `agent_offline` until then.
STARTUP_GRACE_S = 90
_started_at = store.monotonic()


@dataclass
class Ctx:
    """What one ingested beat tells the engine."""

    server_id: int
    server_name: str
    ts: datetime
    interval_s: int
    sample: dict
    prev_state: dict | None
    is_v2: bool
    boot_id: str | None = None
    agent_version: str | None = None
    docker: dict | None = None
    services: list | None = None
    checks: list | None = None
    certs_present: bool = False
    restarts: dict = field(default_factory=dict)
    streaks: dict = field(default_factory=dict)


# ------------------------------------------------------------------ events


def _event(row) -> dict | None:
    if row is None:
        return None
    ev = dict(row)
    ev["detail"] = store.loads(ev.pop("detail_json", None), {}) or {}
    return ev


def open_event(conn: sqlite3.Connection, server_id: int, kind: str, key: str = "") -> dict | None:
    return _event(conn.execute(
        "SELECT * FROM mon_events WHERE server_id = ? AND kind = ? AND key = ? AND resolved_at IS NULL",
        (server_id, kind, key),
    ).fetchone())


def _title(kind: str, key: str) -> str:
    base = texts.MON_TITLES.get(kind, kind)
    return f"{base}: {key}" if key else base


def raise_event(conn: sqlite3.Connection, server_id: int, server_name: str, kind: str, severity: str,
                detail: dict, at: datetime, key: str = "") -> dict:
    """Open the incident, or refresh the open one (severity, detail,
    updated_at). Announces it when the notification rules allow."""
    stamp = store.iso(at)
    existing = open_event(conn, server_id, kind, key)
    if existing is None and is_dismissed(conn, server_id, kind, key, at):
        return None  # closed by hand: stays closed until the condition clears
    if existing is None:
        try:
            conn.execute(
                "INSERT INTO mon_events (server_id, kind, key, severity, title, detail_json,"
                " started_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (server_id, kind, key, severity, _title(kind, key), store.dumps(detail), stamp, stamp),
            )
        except sqlite3.IntegrityError:  # another writer opened it a moment ago
            existing = open_event(conn, server_id, kind, key)
    if existing is not None:
        conn.execute(
            "UPDATE mon_events SET severity = ?, title = ?, detail_json = ?, updated_at = ? WHERE id = ?",
            (severity, _title(kind, key), store.dumps(detail), stamp, existing["id"]),
        )
    ev = open_event(conn, server_id, kind, key)
    _announce(conn, server_name, ev, at)
    return ev


def is_dismissed(conn: sqlite3.Connection, server_id: int, kind: str, key: str, at: datetime) -> bool:
    row = conn.execute(
        "SELECT expires_at FROM mon_dismissals WHERE server_id = ? AND kind = ? AND key = ?",
        (server_id, kind, key),
    ).fetchone()
    if row is None:
        return False
    expires = store.parse_iso(row["expires_at"])
    if expires is not None and expires <= at:
        conn.execute("DELETE FROM mon_dismissals WHERE server_id = ? AND kind = ? AND key = ?",
                     (server_id, kind, key))
        return False
    return True


DISMISS_HOURS = 24


def dismiss_event(conn: sqlite3.Connection, event_id: int, by: str, at: datetime) -> dict | None:
    """Close an open incident by hand, quietly (no recovery message), and keep it
    closed until its rule sees the condition clear or DISMISS_HOURS pass."""
    ev = _event(conn.execute("SELECT * FROM mon_events WHERE id = ?", (event_id,)).fetchone())
    if ev is None:
        return None
    stamp = store.iso(at)
    if ev["resolved_at"] is None:
        conn.execute(
            "UPDATE mon_events SET resolved_at = ?, updated_at = ?, acked_at = COALESCE(acked_at, ?),"
            " acked_by = COALESCE(acked_by, ?) WHERE id = ?",
            (stamp, stamp, stamp, by, event_id),
        )
        conn.execute(
            "INSERT INTO mon_dismissals (server_id, kind, key, event_id, dismissed_by, dismissed_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(server_id, kind, key) DO UPDATE SET"
            " event_id = excluded.event_id, dismissed_by = excluded.dismissed_by,"
            " dismissed_at = excluded.dismissed_at, expires_at = excluded.expires_at",
            (ev["server_id"], ev["kind"], ev["key"] or "", event_id, by, stamp,
             store.iso(at + timedelta(hours=DISMISS_HOURS))),
        )
    return _event(conn.execute("SELECT * FROM mon_events WHERE id = ?", (event_id,)).fetchone())


def resolve_event(conn: sqlite3.Connection, server_id: int, server_name: str, kind: str, at: datetime,
                  key: str = "", announce: bool = True) -> bool:
    # The rule saw the condition clear: a hand-closed alert may fire again next time.
    conn.execute("DELETE FROM mon_dismissals WHERE server_id = ? AND kind = ? AND key = ?",
                 (server_id, kind, key))
    ev = open_event(conn, server_id, kind, key)
    if ev is None:
        return False
    stamp = store.iso(at)
    conn.execute(
        "UPDATE mon_events SET resolved_at = ?, updated_at = ? WHERE id = ?", (stamp, stamp, ev["id"])
    )
    if announce:
        _announce_recovery(conn, server_name, ev, at)
    return True


def resolve_kind_silently(conn: sqlite3.Connection, server_id: int, kind: str, at: datetime) -> None:
    """A rule that was switched off: its open incidents close without a word."""
    stamp = store.iso(at)
    conn.execute(
        "UPDATE mon_events SET resolved_at = ?, updated_at = ? WHERE server_id = ? AND kind = ?"
        " AND resolved_at IS NULL",
        (stamp, stamp, server_id, kind),
    )


def record_one_off(conn: sqlite3.Connection, server_id: int, kind: str, severity: str, detail: dict,
                   at: datetime, key: str = "") -> None:
    """An event that is not a condition (a reboot, a version change): stored
    as an incident that is already over, so it shows in the log but never as
    an active alert."""
    stamp = store.iso(at)
    conn.execute(
        "INSERT INTO mon_events (server_id, kind, key, severity, title, detail_json, started_at,"
        " updated_at, resolved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (server_id, kind, key, severity, _title(kind, key), store.dumps(detail), stamp, stamp, stamp),
    )


# ----------------------------------------------------------- notifications


def _level(conn: sqlite3.Connection, ev: dict) -> str:
    """The rule's Telegram level on this event's server: all | critical | none."""
    overrides = store.get_config(conn, ev["server_id"])["overrides"] if ev["server_id"] else {}
    return store.notify_level(store.settings(), overrides, ev["kind"])


def _announce(conn: sqlite3.Connection, server_name: str, ev: dict, at: datetime) -> None:
    cfg = store.settings()["notify"]
    if not cfg["enabled"] or ev["severity"] not in cfg["severities"] or ev["acked_at"]:
        return
    level = _level(conn, ev)
    if level == "none" or (level == "critical" and ev["severity"] != "critical"):
        return  # recorded and shown on the page, just not sent
    rank = store.SEVERITY_RANK
    if ev["notified_at"] and rank.get(ev["notified_severity"] or "info", 1) >= rank[ev["severity"]]:
        return  # already told, and it hasn't got worse
    if store.is_silenced(conn, ev["server_id"], ev["kind"], at):
        return
    last = conn.execute(
        "SELECT MAX(notified_at) FROM mon_events WHERE server_id = ? AND kind = ?",
        (ev["server_id"], ev["kind"]),
    ).fetchone()[0]
    last_at = store.parse_iso(last)
    if last_at is not None and at - last_at < timedelta(minutes=cfg["cooldown_min"]):
        return  # try again on a later evaluation, once the cooldown is over
    notify.enqueue(texts.MON_ALERT.format(
        icon=texts.MON_SEVERITY_ICON.get(ev["severity"], ""),
        title=html.escape(ev["title"]),
        server=html.escape(server_name),
        severity=texts.MON_SEVERITY_FA.get(ev["severity"], ev["severity"]),
        detail=html.escape(str(ev["detail"].get("text", ""))),
    ))
    conn.execute(
        "UPDATE mon_events SET notified_at = ?, notified_severity = ? WHERE id = ?",
        (store.iso(at), ev["severity"], ev["id"]),
    )


def _announce_recovery(conn: sqlite3.Connection, server_name: str, ev: dict, at: datetime) -> None:
    cfg = store.settings()["notify"]
    if not (cfg["enabled"] and cfg["recovery"]) or not ev["notified_at"]:
        return
    level = _level(conn, ev)
    if level == "none" or (level == "critical" and ev.get("notified_severity") != "critical"):
        return  # a recovery is only worth a message if the problem itself was
    if store.is_silenced(conn, ev["server_id"], ev["kind"], at):
        return
    notify.enqueue(texts.MON_RECOVERED.format(
        title=html.escape(ev["title"]), server=html.escape(server_name)
    ))


# ------------------------------------------------------ sustained conditions


def _rows(conn: sqlite3.Connection, server_id: int, at: datetime, minutes: int = LOOKBACK_MIN) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM mon_samples WHERE server_id = ? AND ts > ? AND ts <= ? ORDER BY ts",
        (server_id, store.iso(at - timedelta(minutes=minutes)), store.iso(at)),
    ).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d["_t"] = store.epoch(d["ts"])
        out.append(d)
    return out


def sustained(rows: list[dict], pred: Callable[[dict], bool | None], minutes: float, interval_s: int,
              at: datetime) -> bool:
    """Whether `pred` held for the last `minutes` (see the module docstring).

    Three things must be true: the window is mostly populated, the evidence
    reaches back to (nearly) the start of it - so a few minutes of data can't
    pass for "15 minutes" - and most of the present samples satisfy `pred`."""
    cutoff = at.timestamp() - minutes * 60
    present = [(r["_t"], v) for r in rows if r["_t"] > cutoff for v in (pred(r),) if v is not None]
    expected = max(minutes * 60 / max(interval_s, 1), 1)
    if len(present) < MIN_COVERAGE * expected:
        return False
    if present[0][0] > cutoff + MAX_START_GAP * minutes * 60:
        return False
    return sum(1 for _, v in present if v) / len(present) >= MIN_SHARE


def _ge(v, t):
    return None if v is None else v >= t


def _lt(v, t):
    return None if v is None else v < t


def _avail_pct(r: dict):
    total, avail = r.get("mem_total"), r.get("mem_avail")
    if not total or avail is None:
        return None
    return avail * 100.0 / total


def _disk_pct(r: dict):
    total, used = r.get("disk_total"), r.get("disk_used")
    if not total or used is None:
        return None
    return used * 100.0 / total


def _window_stats(rows: list[dict], fn, minutes: float, at: datetime):
    cutoff = at.timestamp() - minutes * 60
    vals = [v for v in (fn(r) for r in rows if r["_t"] > cutoff) if v is not None]
    if not vals:
        return None, None
    return sum(vals) / len(vals), max(vals)


@dataclass
class Spec:
    warn: Callable | None
    warn_min: float
    crit: Callable | None
    crit_min: float
    ok: Callable
    ok_min: float
    # (rows, severity) -> detail dict with a Persian `text`
    detail: Callable[[list[dict], str], dict]
    confirm: Callable[[], bool] | None = None  # extra evidence the warning needs


def _specs(conn: sqlite3.Connection, ctx: Ctx, P: Callable[[str], dict]) -> dict[str, Spec]:
    """One Spec per level rule. Each builder takes its own parameter dict, so
    the closures inside can't see another rule's thresholds."""
    at = ctx.ts

    def windows(p, crit_key="crit_min"):
        return {"warning": p["warn_min"], "critical": p.get(crit_key, p["warn_min"])}

    def cpu_high(p):
        return Spec(
            warn=lambda r: _ge(r.get("cpu"), p["warn_pct"]), warn_min=p["warn_min"],
            crit=lambda r: _ge(r.get("cpu"), p["crit_pct"]), crit_min=p["crit_min"],
            ok=lambda r: _lt(r.get("cpu"), p["recover_pct"]), ok_min=p["recover_min"],
            detail=_stat_detail("مصرف CPU", lambda r: r.get("cpu"), windows(p), at),
        )

    def cpu_pressure(p):
        return Spec(
            warn=lambda r: _ge(r.get("psi_cpu60"), p["warn_pct"]), warn_min=p["warn_min"],
            crit=lambda r: _ge(r.get("psi_cpu60"), p["crit_pct"]), crit_min=p["crit_min"],
            ok=lambda r: _lt(r.get("psi_cpu60"), p["recover_pct"]), ok_min=p["recover_min"],
            detail=_stat_detail("فشار CPU (PSI)", lambda r: r.get("psi_cpu60"), windows(p), at),
        )

    def mem_low(p):
        def low(pct_key, mb_key):
            def pred(r):
                a, m = _avail_pct(r), r.get("mem_avail")
                if a is None:
                    return None
                return a < p[pct_key] or m < p[mb_key] * MB
            return pred

        return Spec(
            warn=low("warn_pct", "warn_mb"), warn_min=p["warn_min"],
            crit=low("crit_pct", "crit_mb"), crit_min=p["crit_min"],
            ok=lambda r: None if _avail_pct(r) is None
            else (_avail_pct(r) > p["recover_pct"] and r["mem_avail"] >= p["warn_mb"] * MB),
            ok_min=p["recover_min"],
            detail=_stat_detail("حافظه‌ی آزاد (درصد)", _avail_pct, windows(p), at, low=True),
        )

    def mem_pressure(p):
        return Spec(
            warn=lambda r: _ge(r.get("psi_mem60"), p["warn_some60"]), warn_min=p["warn_min"],
            crit=lambda r: _ge(r.get("psi_memfull60"), p["crit_full60"]), crit_min=p["crit_min"],
            ok=lambda r: None if r.get("psi_mem60") is None else (
                r["psi_mem60"] < p["warn_some60"]
                and (r.get("psi_memfull60") is None or r["psi_memfull60"] < p["crit_full60"])),
            ok_min=p["recover_min"],
            detail=_stat_detail("فشار حافظه (PSI)", lambda r: r.get("psi_mem60"), windows(p), at),
        )

    def swap_thrash(p):
        # Heavy paging only counts together with memory pressure.
        mp, ml = P("mem_pressure"), P("mem_low")

        def swapping(r):
            a, b = r.get("swapin_ps"), r.get("swapout_ps")
            return None if a is None and b is None else (a or 0) + (b or 0)

        def thrash(r):
            rate = swapping(r)
            if rate is None:
                return None
            psi = r.get("psi_mem60")
            pressure = psi >= mp["warn_some60"] if psi is not None else ((_avail_pct(r) or 100) < ml["warn_pct"])
            return rate >= p["warn_pps"] and pressure

        return Spec(
            warn=thrash, warn_min=p["warn_min"], crit=None, crit_min=0,
            ok=lambda r: None if swapping(r) is None else swapping(r) < p["warn_pps"],
            ok_min=p["recover_min"],
            detail=_stat_detail("نرخ Swap (صفحه در ثانیه)", swapping, windows(p), at),
        )

    def net_errors(p):
        def errs(r):
            a, b = r.get("net_errs"), r.get("net_drops")
            return None if a is None and b is None else (a or 0) + (b or 0)

        return Spec(
            warn=lambda r: None if errs(r) is None else errs(r) > p["warn_per_s"], warn_min=p["warn_min"],
            crit=None, crit_min=0,
            ok=lambda r: None if errs(r) is None else errs(r) <= p["warn_per_s"], ok_min=p["recover_min"],
            detail=_stat_detail("خطا و دراپ بسته در ثانیه", errs, windows(p), at),
        )

    def tcp_retrans(p):
        def confirm() -> bool:
            # Also well above this server's own norm: a link that always
            # retransmits a lot is not a new problem.
            history = [r[0] for r in conn.execute(
                "SELECT tcp_retrans_pct FROM mon_samples WHERE server_id = ? AND ts > ?"
                " AND tcp_retrans_pct IS NOT NULL",
                (ctx.server_id, store.iso(at - timedelta(hours=24))),
            )]
            if len(history) < 30:
                return False  # no baseline yet: not enough evidence to call it abnormal
            recent, _ = _window_stats(_rows(conn, ctx.server_id, at), lambda r: r.get("tcp_retrans_pct"),
                                      p["warn_min"], at)
            return recent is not None and recent >= p["median_x"] * statistics.median(history)

        return Spec(
            warn=lambda r: _ge(r.get("tcp_retrans_pct"), p["warn_pct"]), warn_min=p["warn_min"],
            crit=None, crit_min=0,
            ok=lambda r: _lt(r.get("tcp_retrans_pct"), p["warn_pct"]), ok_min=p["recover_min"],
            detail=_stat_detail("ارسال مجدد TCP (درصد)", lambda r: r.get("tcp_retrans_pct"), windows(p), at),
            confirm=confirm,
        )

    def conntrack(p):
        return Spec(
            warn=lambda r: _ge(r.get("conntrack_pct"), p["warn_pct"]), warn_min=p["warn_min"],
            crit=lambda r: _ge(r.get("conntrack_pct"), p["crit_pct"]), crit_min=p["warn_min"],
            ok=lambda r: _lt(r.get("conntrack_pct"), p["recover_pct"]), ok_min=p["recover_min"],
            detail=_stat_detail("پر بودن جدول Conntrack", lambda r: r.get("conntrack_pct"), windows(p), at),
        )

    def disk_full(p):
        # The root filesystem, and the fullest inode table.
        def warn(r):
            d, i = _disk_pct(r), r.get("inode_pct")
            if d is None and i is None:
                return None
            return (d is not None and d >= p["warn_pct"]) or (i is not None and i >= p["inode_pct"])

        def crit(r):
            d, avail = _disk_pct(r), r.get("disk_avail")
            if d is None:
                return None
            return d >= p["crit_pct"] or (avail is not None and avail < p["crit_avail_gb"] * GB)

        def ok(r):
            d, i = _disk_pct(r), r.get("inode_pct")
            if d is None:
                return None
            return d < p["recover_pct"] and (i is None or i < p["inode_pct"])

        def detail(rows, severity):
            last = rows[-1] if rows else {}
            d, i, avail = _disk_pct(last), last.get("inode_pct"), last.get("disk_avail")
            parts = []
            if d is not None:
                parts.append(f"دیسک {d:.1f}% پر است")
            if avail is not None:
                parts.append(f"{avail / GB:.1f} گیگابایت آزاد")
            if i is not None and i >= p["inode_pct"]:
                parts.append(f"inode {i:.0f}% پر است")
            return {"text": "، ".join(parts), "disk_pct": d, "inode_pct": i, "avail": avail}

        return Spec(warn=warn, warn_min=p["warn_min"], crit=crit, crit_min=p["warn_min"],
                    ok=ok, ok_min=p["recover_min"], detail=detail)

    builders = {
        "cpu_high": cpu_high, "cpu_pressure": cpu_pressure, "mem_low": mem_low, "mem_pressure": mem_pressure,
        "swap_thrash": swap_thrash, "net_errors": net_errors, "tcp_retrans": tcp_retrans,
        "conntrack": conntrack, "disk_full": disk_full,
    }
    return {kind: build(P(kind)) for kind, build in builders.items()}


def _stat_detail(label: str, fn, windows: dict, at: datetime, low: bool = False):
    def build(rows, severity):
        minutes = windows["critical" if severity == "critical" else "warning"]
        avg, peak = _window_stats(rows, fn, minutes, at)
        if avg is None:
            return {"text": label}
        extreme = min((v for v in (fn(r) for r in rows) if v is not None), default=avg) if low else peak
        word = "کمینه" if low else "بیشینه"
        return {
            "text": f"{label}: میانگین {avg:.1f} و {word} {extreme:.1f} در {minutes:g} دقیقه‌ی اخیر",
            "avg": round(avg, 2), "peak": round(extreme, 2), "window_min": minutes,
        }
    return build


def _run_level_rules(conn, ctx: Ctx, P, cfg_rules: dict[str, dict]) -> None:
    specs = _specs(conn, ctx, P)
    # Read as far back as the longest window any rule is set to (cpu_pressure
    # asks for 30 minutes by default), not a fixed span: a window longer than
    # the data read could never be satisfied and the rule would never fire.
    longest = max((max(sp.warn_min, sp.crit_min, sp.ok_min) for sp in specs.values()), default=0)
    rows = _rows(conn, ctx.server_id, ctx.ts, min(max(LOOKBACK_MIN, math.ceil(longest) + 1), MAX_LOOKBACK_MIN))
    if not rows:
        return
    for kind, spec in specs.items():
        if not cfg_rules[kind].get("enabled", True):
            resolve_kind_silently(conn, ctx.server_id, kind, ctx.ts)
            continue
        severity = None
        if spec.crit is not None and sustained(rows, spec.crit, spec.crit_min, ctx.interval_s, ctx.ts):
            severity = "critical"
        elif spec.warn is not None and sustained(rows, spec.warn, spec.warn_min, ctx.interval_s, ctx.ts):
            if spec.confirm is None or spec.confirm():
                severity = "warning"
        if severity:
            raise_event(conn, ctx.server_id, ctx.server_name, kind, severity,
                        spec.detail(rows, severity), ctx.ts)
        elif open_event(conn, ctx.server_id, kind) is not None:
            if sustained(rows, spec.ok, spec.ok_min, ctx.interval_s, ctx.ts):
                resolve_event(conn, ctx.server_id, ctx.server_name, kind, ctx.ts)
            # otherwise: inside the hysteresis band, leave it exactly as it is


# -------------------------------------------------------------------- hooks


def after_ingest(conn: sqlite3.Connection, ctx: Ctx) -> None:
    """Evaluate everything one stored beat can change."""
    cfg = store.settings()
    overrides = store.get_config(conn, ctx.server_id)["overrides"]

    def P(kind: str) -> dict:
        return store.rule_params(cfg, overrides, kind)

    at = ctx.ts
    sid, name = ctx.server_id, ctx.server_name

    # The agent is talking again.
    resolve_event(conn, sid, name, "agent_offline", at)

    prev = ctx.prev_state
    if ctx.is_v2 and prev:
        if P("reboot_detected").get("enabled", True) and prev.get("boot_id") and ctx.boot_id \
                and prev["boot_id"] != ctx.boot_id:
            record_one_off(conn, sid, "reboot_detected", "info",
                           {"text": "سرور دوباره راه‌اندازی شد", "from": prev["boot_id"], "to": ctx.boot_id}, at)
        if P("agent_version").get("enabled", True) and prev.get("agent_version") and ctx.agent_version \
                and prev["agent_version"] != ctx.agent_version:
            record_one_off(conn, sid, "agent_version", "info",
                           {"text": f"نسخه‌ی عامل از {prev['agent_version']} به {ctx.agent_version} تغییر کرد"
                            f"", "from": prev["agent_version"], "to": ctx.agent_version}, at)

    rules = cfg["rules"]
    effective = {k: P(k) for k in rules}
    _run_level_rules(conn, ctx, P, effective)
    _oom(conn, ctx, effective["oom_kill"])
    _no_swap(conn, ctx, effective["no_swap"])
    if ctx.docker is not None:
        _docker(conn, ctx, effective)
    if ctx.services is not None:
        _services(conn, ctx, effective["service_failed"])
    if ctx.checks is not None:
        _checks(conn, ctx, effective["check_failed"])
    if ctx.certs_present:
        eval_certs(conn, sid, name, at, effective["cert_expiry"])
    resolve_stale_oom(conn, at, cfg, name_of={sid: name})
    conn.commit()


def _oom(conn, ctx: Ctx, p: dict) -> None:
    if not p.get("enabled", True):
        resolve_kind_silently(conn, ctx.server_id, "oom_kill", ctx.ts)
        return
    kills = ctx.sample.get("oom_kills")
    if not kills:
        return
    existing = open_event(conn, ctx.server_id, "oom_kill")
    total = int(kills) + (existing["detail"].get("count", 0) if existing else 0)
    raise_event(conn, ctx.server_id, ctx.server_name, "oom_kill", "critical", {
        "text": f"هسته‌ی لینوکس {total} پردازه را به‌دلیل کمبود حافظه کشته است", "count": total,
    }, ctx.ts)


def resolve_stale_oom(conn, at: datetime, cfg: dict, name_of: dict[int, str] | None = None) -> int:
    """An OOM kill is an instant event: it closes by itself when no new kill
    has been seen for `resolve_min` minutes."""
    minutes = cfg["rules"]["oom_kill"]["resolve_min"]
    rows = conn.execute(
        "SELECT server_id FROM mon_events WHERE kind = 'oom_kill' AND resolved_at IS NULL AND updated_at <= ?",
        (store.iso(at - timedelta(minutes=minutes)),),
    ).fetchall()
    for row in rows:
        resolve_event(conn, row["server_id"], (name_of or {}).get(row["server_id"], str(row["server_id"])),
                      "oom_kill", at)
    return len(rows)


def _no_swap(conn, ctx: Ctx, p: dict) -> None:
    if not p.get("enabled", True):
        resolve_kind_silently(conn, ctx.server_id, "no_swap", ctx.ts)
        return
    total, swap = ctx.sample.get("mem_total"), ctx.sample.get("swap_total")
    if total is None or swap is None:
        return
    if swap == 0 and total < p["mem_gb"] * GB:
        raise_event(conn, ctx.server_id, ctx.server_name, "no_swap", "info", {
            "text": f"سرور {total / GB:.1f} گیگابایت رم دارد و Swap ندارد", "mem_total": total,
        }, ctx.ts)
    elif swap > 0:
        resolve_event(conn, ctx.server_id, ctx.server_name, "no_swap", ctx.ts)


# ------------------------------------------------- docker / services / checks


def update_restart_history(rc: dict, docker, ts: datetime, cfg: dict) -> dict:
    """Per container, the recent (time, restart_count) readings and when the
    count last went up. Pure: ingest stores the result with the other
    counters, the alert rule reads it back from the context."""
    p = cfg["rules"]["container_restart"]
    keep = max(p["window_min"], p["stable_min"]) * 60
    now_s = ts.timestamp()
    out = {}
    for c in docker.containers:
        if c.restart_count is None:
            continue
        entry = rc.get(c.name) or {"h": [], "inc": None}
        history = entry["h"]
        if history and c.restart_count < history[-1][1]:  # recreated: counter restarted
            history, entry["inc"] = [], None
        elif history and c.restart_count > history[-1][1]:
            entry["inc"] = now_s
        history.append([now_s, c.restart_count])
        entry["h"] = [h for h in history if now_s - h[0] <= keep]
        out[c.name] = entry
    return out


def update_check_streaks(prev: dict, checks) -> dict:
    out = {}
    for c in checks:
        old = prev.get(c.id) or {"f": 0, "o": 0}
        out[c.id] = {"f": 0, "o": old["o"] + 1} if c.ok else {"f": old["f"] + 1, "o": 0}
    return out


def _snapshot(state: dict | None, column: str) -> dict:
    return store.loads(state.get(column), {}) if state else {}


def _docker(conn, ctx: Ctx, rules: dict[str, dict]) -> None:
    sid, name, at = ctx.server_id, ctx.server_name, ctx.ts
    d = ctx.docker
    for kind in ("container_down", "container_restart", "container_oom"):
        if not rules[kind].get("enabled", True):
            resolve_kind_silently(conn, sid, kind, at)
    if not d.get("available"):
        return
    prev = _snapshot(ctx.prev_state, "docker_json")
    was_running = {c["name"] for c in prev.get("containers", []) if (c.get("state") or "") == "running"}
    present = {c["name"] for c in d["containers"]}
    pr = rules["container_restart"]

    for c in d["containers"]:
        cname = c["name"]
        state = (c.get("state") or "").lower()

        if rules["container_down"].get("enabled", True):
            if state == "running":
                resolve_event(conn, sid, name, "container_down", at, key=cname)
            elif state in ("exited", "dead") and not (c.get("status") or "").startswith("Exited (0)"):
                if cname in was_running or open_event(conn, sid, "container_down", cname):
                    raise_event(conn, sid, name, "container_down", "warning", {
                        "text": f"کانتینر {cname} متوقف شده است ({c.get('status') or state})",
                        "state": state, "status": c.get("status"),
                    }, at, key=cname)

        if rules["container_oom"].get("enabled", True):
            if c.get("oom_killed"):
                _container_oom(conn, ctx, c, rules["container_oom"])
            else:
                resolve_event(conn, sid, name, "container_oom", at, key=cname)

        if pr.get("enabled", True):
            entry = ctx.restarts.get(cname)
            if entry:
                window_start = at.timestamp() - pr["window_min"] * 60
                counts = [n for t, n in entry["h"] if t >= window_start]
                burst = (counts[-1] - min(counts)) if counts else 0
                if burst >= pr["count"]:
                    raise_event(conn, sid, name, "container_restart", "warning", {
                        "text": f"کانتینر {cname} در {pr['window_min']:g} دقیقه‌ی اخیر {burst} بار راه‌اندازی مجدد شده است",
                        "restarts": burst, "window_min": pr["window_min"],
                    }, at, key=cname)
                elif open_event(conn, sid, "container_restart", cname) is not None:
                    quiet_since = entry.get("inc")
                    if quiet_since is None or at.timestamp() - quiet_since >= pr["stable_min"] * 60:
                        resolve_event(conn, sid, name, "container_restart", at, key=cname)

    # A container that no longer exists is not "down" or restarting any more.
    for kind in ("container_down", "container_restart", "container_oom"):
        for row in conn.execute(
            "SELECT key FROM mon_events WHERE server_id = ? AND kind = ? AND resolved_at IS NULL",
            (sid, kind),
        ).fetchall():
            if row["key"] not in present:
                resolve_event(conn, sid, name, kind, at, key=row["key"])


def _container_oom(conn, ctx: Ctx, c: dict, p: dict) -> None:
    """Docker keeps State.OOMKilled true until the container restarts, even when
    only a child process was killed and the container kept running. So this is
    an event, not a condition: one alert per container start, closed quietly
    after resolve_min; the same start never alerts again."""
    sid, name, at = ctx.server_id, ctx.server_name, ctx.ts
    cname, started = c["name"], c.get("started_at") or ""
    ev = open_event(conn, sid, "container_oom", cname)
    if ev is not None:
        if not ev["detail"].get("started_at"):
            ev["detail"]["started_at"] = started
            conn.execute("UPDATE mon_events SET detail_json = ? WHERE id = ?",
                         (store.dumps(ev["detail"]), ev["id"]))
        opened = store.parse_iso(ev["started_at"])
        if opened is not None and (at - opened).total_seconds() >= float(p.get("resolve_min", 60)) * 60:
            conn.execute("UPDATE mon_events SET resolved_at = ?, updated_at = ? WHERE id = ?",
                         (store.iso(at), store.iso(at), ev["id"]))
        return
    seen = conn.execute(
        "SELECT 1 FROM mon_events WHERE server_id = ? AND kind = 'container_oom' AND key = ?"
        " AND json_extract(detail_json, '$.started_at') = ? LIMIT 1",
        (sid, cname, started),
    ).fetchone()
    if seen is None:
        raise_event(conn, sid, name, "container_oom", "critical", {
            "text": f"کانتینر {cname} به‌دلیل کمبود حافظه کشته شده است",
            "started_at": started,
        }, at, key=cname)


def _services(conn, ctx: Ctx, p: dict) -> None:
    sid, name, at = ctx.server_id, ctx.server_name, ctx.ts
    if not p.get("enabled", True):
        resolve_kind_silently(conn, sid, "service_failed", at)
        return
    prev = _snapshot(ctx.prev_state, "services_json")
    was_active = {s["name"] for s in prev.get("services", []) if s.get("active") == "active"}
    listed = set()
    for s in ctx.services:
        sname = s["name"]
        listed.add(sname)
        active = (s.get("active") or "").lower()
        if active == "active":
            resolve_event(conn, sid, name, "service_failed", at, key=sname)
        elif active == "failed" or (
            active == "inactive" and (sname in was_active or open_event(conn, sid, "service_failed", sname))
        ):
            raise_event(conn, sid, name, "service_failed", "critical", {
                "text": f"سرویس {sname} در وضعیت {active} است ({s.get('sub') or '-'})",
                "active": active, "sub": s.get("sub"),
            }, at, key=sname)
    for row in conn.execute(
        "SELECT key FROM mon_events WHERE server_id = ? AND kind = 'service_failed' AND resolved_at IS NULL",
        (sid,),
    ).fetchall():
        if row["key"] not in listed:  # dropped from the watchlist
            resolve_event(conn, sid, name, "service_failed", at, key=row["key"])


def _checks(conn, ctx: Ctx, p: dict) -> None:
    sid, name, at = ctx.server_id, ctx.server_name, ctx.ts
    if not p.get("enabled", True):
        resolve_kind_silently(conn, sid, "check_failed", at)
        return
    by_id = {c["id"]: c for c in ctx.checks}
    for cid, streak in ctx.streaks.items():
        if cid not in by_id:
            continue
        if streak["f"] >= p["fails"]:
            err = by_id[cid].get("error")
            raise_event(conn, sid, name, "check_failed", "warning", {
                "text": f"بررسی «{cid}» {streak['f']} بار پشت‌سرهم ناموفق بود" + (f" ({err})" if err else ""),
                "fails": streak["f"],
            }, at, key=cid)
        elif streak["o"] >= p["recover_oks"]:
            resolve_event(conn, sid, name, "check_failed", at, key=cid)
    for row in conn.execute(
        "SELECT key FROM mon_events WHERE server_id = ? AND kind = 'check_failed' AND resolved_at IS NULL",
        (sid,),
    ).fetchall():
        if row["key"] not in by_id:
            resolve_event(conn, sid, name, "check_failed", at, key=row["key"])


# ------------------------------------------------------------- certificates


def eval_certs(conn, server_id: int, server_name: str, at: datetime, p: dict) -> None:
    if not p.get("enabled", True):
        resolve_kind_silently(conn, server_id, "cert_expiry", at)
        return
    # Certificates the superadmin stopped watching (by hand, or because they
    # were taken out of acme.sh renewal): no incident, and one that is already
    # open closes without a recovery message. Un-ignoring just removes the row,
    # so the normal rule applies again from the next evaluation.
    ignored = {domain for (_sid, domain) in store.ignored_certs(conn, server_id)}
    soonest: dict[str, tuple[float, str]] = {}
    for row in conn.execute(
        "SELECT domain, not_after FROM mon_certs WHERE server_id = ?", (server_id,)
    ).fetchall():
        if row["domain"] in ignored:
            continue
        expires = store.parse_iso(row["not_after"])
        if expires is None:
            continue
        days = store.days_between(expires, at)
        if row["domain"] not in soonest or days < soonest[row["domain"]][0]:
            soonest[row["domain"]] = (days, row["not_after"])
    for domain, (days, not_after) in soonest.items():
        if days < p["crit_days"]:
            severity = "critical"
        elif days < p["warn_days"]:
            severity = "warning"
        else:
            resolve_event(conn, server_id, server_name, "cert_expiry", at, key=domain)
            continue
        text = (f"گواهی {domain} منقضی شده است" if days < 0
                else f"گواهی {domain} تا {days:.0f} روز دیگر منقضی می‌شود")
        raise_event(conn, server_id, server_name, "cert_expiry", severity,
                    {"text": text, "domain": domain, "days": round(days, 1), "not_after": not_after},
                    at, key=domain)
    for row in conn.execute(
        "SELECT key FROM mon_events WHERE server_id = ? AND kind = 'cert_expiry' AND resolved_at IS NULL",
        (server_id,),
    ).fetchall():
        if row["key"] in ignored:
            resolve_event(conn, server_id, server_name, "cert_expiry", at, key=row["key"], announce=False)
        elif row["key"] not in soonest:  # the certificate is gone from the scan
            resolve_event(conn, server_id, server_name, "cert_expiry", at, key=row["key"])


# --------------------------------------------------------------- fleet pass


_last_growth: dict[int, float] = {}
GROWTH_EVERY_S = 600


# A reception gap on the panel's side (a restart, a stalled worker, a network
# blip) silences many agents at once. Judging each of them "offline" would
# page the superadmin once per server, and again for every recovery, about a
# problem that is not in the servers. So when at least GAP_MIN_SERVERS servers
# and GAP_MIN_SHARE of the reporting fleet fell silent together (their last
# beats within GAP_WINDOW_S of each other), the pass raises one incident
# instead of one per server.
GAP_MIN_SERVERS = 3
GAP_MIN_SHARE = 0.6
GAP_WINDOW_S = 120


def _largest_cluster(silent: dict[int, datetime]) -> list[int]:
    """The biggest set of servers whose last beats lie within GAP_WINDOW_S."""
    order = sorted(silent, key=lambda sid: silent[sid])
    best: list[int] = []
    for i, first in enumerate(order):
        group = [sid for sid in order[i:] if (silent[sid] - silent[first]).total_seconds() <= GAP_WINDOW_S]
        if len(group) > len(best):
            best = group
    return best


def _panel_gap(conn: sqlite3.Connection, plan: dict, names: dict[int, str], cfg: dict, at: datetime,
               in_grace: bool) -> set[int]:
    """Raise or close the panel_gap incident; returns the servers it covers
    (their own agent_offline incidents are then not raised)."""
    silent: dict[int, datetime] = {}
    reporting = 0
    for sid, (overrides, state) in plan.items():
        last = store.parse_iso(state["updated_at"]) if state is not None else None
        if last is None:
            continue
        reporting += 1
        p = store.rule_params(cfg, overrides, "agent_offline")
        if not p.get("enabled", True):
            continue
        interval = store.effective_interval(state["interval_s"], cfg, overrides)
        if (at - last).total_seconds() >= p["warn_beats"] * interval:
            silent[sid] = last
    members = _largest_cluster(silent)
    if len(members) < GAP_MIN_SERVERS or len(members) < GAP_MIN_SHARE * reporting:
        # Never announced: closing it is not news (and "at most one message" is kept).
        resolve_event(conn, 0, "", "panel_gap", at, announce=False)
        return set()
    if not in_grace or open_event(conn, 0, "panel_gap") is not None:
        raise_event(conn, 0, "همه‌ی سرورها", "panel_gap", "warning", {
            "text": f"ارتباط {len(members)} سرور از {reporting} سرور تقریباً هم‌زمان قطع شد؛ "
                    "به احتمال زیاد مشکل از دریافت اطلاعات در خود پنل است، نه سرورها",
            "servers": [names.get(sid, str(sid)) for sid in members], "count": len(members),
            "reporting": reporting,
            "last_seen": store.iso(max(silent[sid] for sid in members)),
        }, at)
    # The agents will come back on their own; nothing was ever wrong with them.
    for sid in members:
        resolve_event(conn, sid, names.get(sid, ""), "agent_offline", at, announce=False)
    return set(members)


def fleet_pass(conn: sqlite3.Connection, servers: list[tuple[int, str]], at: datetime) -> None:
    """The checks that don't depend on a beat arriving: silence, certificate
    age, instant events that age out, command expiry, disk growth."""
    cfg = store.settings()
    in_grace = store.monotonic() - _started_at < STARTUP_GRACE_S
    names = dict(servers)
    plan = {}
    for sid, _name in servers:
        plan[sid] = (
            store.get_config(conn, sid)["overrides"],
            conn.execute("SELECT updated_at, interval_s FROM mon_state WHERE server_id = ?", (sid,)).fetchone(),
        )
    gap = _panel_gap(conn, plan, names, cfg, at, in_grace)
    for sid, name in servers:
        overrides, state = plan[sid]

        def P(kind: str, _o=overrides) -> dict:
            return store.rule_params(cfg, _o, kind)

        if state is not None and state["updated_at"]:
            if sid not in gap:
                _agent_offline(conn, sid, name, at, store.parse_iso(state["updated_at"]),
                               store.effective_interval(state["interval_s"], cfg, overrides),
                               P("agent_offline"), in_grace)
        eval_certs(conn, sid, name, at, P("cert_expiry"))
        if state is not None:
            mono = store.monotonic()
            if mono - _last_growth.get(sid, -GROWTH_EVERY_S) >= GROWTH_EVERY_S:
                _last_growth[sid] = mono
                eval_disk_growth(conn, sid, name, at, P("disk_growth"))
        commands.expire_stale(conn, at, sid)
    resolve_stale_oom(conn, at, cfg, name_of=names)
    conn.commit()


def _agent_offline(conn, sid, name, at, last_seen, interval: int, p: dict, in_grace: bool) -> None:
    if not p.get("enabled", True):
        resolve_kind_silently(conn, sid, "agent_offline", at)
        return
    if last_seen is None:
        return
    age = (at - last_seen).total_seconds()
    minutes = max(age / 60.0, 0)
    if age >= p["crit_min"] * 60:
        severity = "critical"
    elif age >= p["warn_beats"] * interval:
        severity = "warning"
    else:
        resolve_event(conn, sid, name, "agent_offline", at)
        return
    if in_grace and open_event(conn, sid, "agent_offline") is None:
        return
    raise_event(conn, sid, name, "agent_offline", severity, {
        "text": f"آخرین ارتباط عامل {minutes:.0f} دقیقه پیش بوده است"
        if minutes >= 1 else f"آخرین ارتباط عامل {age:.0f} ثانیه پیش بوده است",
        "age_s": round(age), "last_seen": store.iso(last_seen),
    }, at)


def disk_growth_estimate(conn, server_id: int, at: datetime, min_hours: float = 24):
    """(percent per day, current percent, days until full, hours of data) from
    the per-minute rollups of the last 48 hours; None without enough data."""
    pts = conn.execute(
        "SELECT ts, avg FROM mon_rollup WHERE server_id = ? AND res = 60 AND metric = 'disk_used_pct'"
        " AND ts > ? AND avg IS NOT NULL ORDER BY ts",
        (server_id, store.iso(at - timedelta(hours=48))),
    ).fetchall()
    if len(pts) < 30:
        return None
    xs = [(store.epoch(r["ts"]) - store.epoch(pts[0]["ts"])) / 86400.0 for r in pts]
    ys = [r["avg"] for r in pts]
    span_h = xs[-1] * 24
    if span_h < min_hours:
        return None
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    var = sum((x - mean_x) ** 2 for x in xs)
    if var == 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / var
    current = ys[-1]
    days = (100.0 - current) / slope if slope > 0.01 else None
    return slope, current, days, span_h


def eval_disk_growth(conn, server_id: int, server_name: str, at: datetime, p: dict) -> None:
    if not p.get("enabled", True):
        resolve_kind_silently(conn, server_id, "disk_growth", at)
        return
    est = disk_growth_estimate(conn, server_id, at, p["min_hours"])
    if est is None:
        return
    slope, current, days, span_h = est
    if days is not None and days < p["warn_days"]:
        raise_event(conn, server_id, server_name, "disk_growth", "warning", {
            "text": f"با روند ۲۴ ساعت اخیر ({slope:.2f}% در روز) دیسک حدود {days:.1f} روز دیگر پر می‌شود",
            "pct_per_day": round(slope, 3), "current_pct": round(current, 1), "eta_days": round(days, 1),
        }, at)
    elif open_event(conn, server_id, "disk_growth") is not None and (days is None or days > p["recover_days"]):
        resolve_event(conn, server_id, server_name, "disk_growth", at)
