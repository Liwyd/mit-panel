"""Evidence-based observations about one server over 24 hours or 7 days.

Everything here is deterministic arithmetic over the stored rollups and
incidents - no guessing and no advice without proof. Each insight names the
numbers it rests on (`evidence`), and a "may benefit from more CPU/RAM" is only
produced when several independent signals agree. With less than half of the
window covered by data, the only insight is that there is not enough data.

Shape of one insight: {kind, severity (info|warning), title_fa, detail_fa,
evidence: [{label, value}], window}.
"""

from __future__ import annotations

import sqlite3
import statistics
from datetime import datetime, timedelta

from backend.services.monitoring import store

WINDOWS = {"24h": (86400, 60), "7d": (7 * 86400, 300)}
MIN_COVERAGE = 0.5
GB = 1024 ** 3


class Series:
    """The buckets of one metric over the window."""

    def __init__(self, rows):
        self.rows = [(r["ts"], r["avg"], r["min"], r["max"], r["n"]) for r in rows if r["avg"] is not None]

    def __bool__(self):
        return bool(self.rows)

    def __len__(self):
        return len(self.rows)

    def mean(self) -> float | None:
        weight = sum(r[4] for r in self.rows)
        return sum(r[1] * r[4] for r in self.rows) / weight if weight else None

    def peak(self) -> float | None:
        return max((r[3] for r in self.rows if r[3] is not None), default=None)

    def low(self) -> float | None:
        return min((r[2] for r in self.rows if r[2] is not None), default=None)

    def share(self, pred, field: int = 1) -> float:
        return sum(1 for r in self.rows if pred(r[field])) / len(self.rows) if self.rows else 0.0

    def third_means(self) -> tuple[float | None, float | None]:
        k = len(self.rows) // 3
        if k < 3:
            return None, None
        head = sum(r[1] for r in self.rows[:k]) / k
        tail = sum(r[1] for r in self.rows[-k:]) / k
        return head, tail


def _load(conn: sqlite3.Connection, server_id: int, metric: str, res: int, start: datetime, end: datetime) -> Series:
    return Series(conn.execute(
        "SELECT ts, avg, min, max, n FROM mon_rollup WHERE server_id = ? AND res = ? AND metric = ?"
        " AND ts >= ? AND ts <= ? ORDER BY ts",
        (server_id, res, metric, store.iso(start), store.iso(end)),
    ).fetchall())


def _ev(label: str, value) -> dict:
    return {"label": label, "value": value if isinstance(value, str) else f"{value:g}"}


def _item(kind: str, severity: str, title: str, detail: str, evidence: list[dict], window: str) -> dict:
    return {"kind": kind, "severity": severity, "title_fa": title, "detail_fa": detail,
            "evidence": evidence, "window": window}


def _events(conn, server_id: int, kind: str, start: datetime, end: datetime) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM mon_events WHERE server_id = ? AND kind = ? AND started_at >= ? AND started_at <= ?"
        " ORDER BY started_at",
        (server_id, kind, store.iso(start), store.iso(end)),
    ).fetchall()]


def compute(conn: sqlite3.Connection, server_id: int, window: str, at: datetime) -> dict:
    seconds, res = WINDOWS[window]
    start = at - timedelta(seconds=seconds)
    base = {"window": window, "from": store.iso(start), "to": store.iso(at)}

    cpu = _load(conn, server_id, "cpu", res, start, at)
    # Coverage is judged by whichever basic gauge has the most data, since an
    # agent may not report every one of them.
    probe = max(
        [cpu] + [_load(conn, server_id, m, res, start, at) for m in ("mem_avail", "mem_used_pct", "load1", "disk_used_pct")],
        key=len,
    )
    coverage = min(len(probe) / (seconds / res), 1.0)
    base["coverage"] = round(coverage, 3)
    if coverage < MIN_COVERAGE:
        return {**base, "insufficient": True, "insights": [_item(
            "insufficient_data", "info", "داده‌ی کافی وجود ندارد",
            "کمتر از نیمی از بازه‌ی انتخاب‌شده داده ثبت شده است؛ برای نتیجه‌گیری قابل اتکا باید عامل مدت بیشتری فعال بماند.",
            [_ev("پوشش داده", f"{coverage * 100:.0f}%")], window)]}

    state = conn.execute("SELECT cpu_cores FROM mon_state WHERE server_id = ?", (server_id,)).fetchone()
    cores = state["cpu_cores"] if state and state["cpu_cores"] else None
    out: list[dict] = []

    def load(metric: str) -> Series:
        return _load(conn, server_id, metric, res, start, at)

    psi_cpu, psi_mem = load("psi_cpu10"), load("psi_mem10")
    load1, steal = load("load1"), load("cpu_steal")
    swap_used, swapin, swapout = load("swap_used"), load("swapin_ps"), load("swapout_ps")
    mem_used = load("mem_used_pct")
    swap_active = any(
        (a or 0) + (b or 0) > 1
        for a, b in zip([r[1] for r in swapin.rows], [r[1] for r in swapout.rows])
    )

    # ---- CPU
    if cpu:
        mean, peak = cpu.mean(), cpu.peak()
        hot = cpu.share(lambda v: v >= 80)
        evidence = [_ev("میانگین CPU", f"{mean:.1f}%"), _ev("اوج CPU", f"{peak:.1f}%"),
                    _ev("سهم زمانی با CPU ≥ 80%", f"{hot * 100:.0f}%")]
        if peak >= 90 and hot < 0.10:
            out.append(_item(
                "cpu_spike_not_sustained", "info", "CPU لحظه‌ای به حدود ۹۰٪ رسیده اما پایدار نبوده است",
                "اوج‌های کوتاه دیده شده ولی در بیشتر زمان CPU زیر آستانه بوده؛ نیاز به اقدام دیده نمی‌شود.",
                evidence, window))
        if hot >= 0.25:
            per_core = (load1.mean() / cores) if load1 and cores else None
            psi_avg = psi_cpu.mean() if psi_cpu else None
            more = (psi_avg is not None and psi_avg >= 5) or (per_core is not None and per_core >= 1.0)
            ev = list(evidence)
            if psi_avg is not None:
                ev.append(_ev("میانگین فشار CPU (PSI)", f"{psi_avg:.1f}"))
            if per_core is not None:
                ev.append(_ev("بار به‌ازای هر هسته", f"{per_core:.2f}"))
            out.append(_item(
                "cpu_sustained_high", "warning", "مصرف CPU در بخش قابل‌توجهی از زمان بالا بوده است",
                "CPU برای مدت طولانی بالای ۸۰٪ مانده است.", ev, window))
            if more:
                out.append(_item(
                    "needs_more_cpu", "warning", "این سرور احتمالاً از CPU بیشتر سود می‌برد",
                    "هم مصرف CPU پایدار بالاست و هم صف اجرا/فشار CPU نشان‌دهنده‌ی کمبود است.", ev, window))

    # ---- pressure although the CPU has idle time
    if psi_cpu and cpu:
        pairs = [(p[1], c[1]) for p, c in zip(psi_cpu.rows, cpu.rows) if p[0] == c[0]]
        flagged = [p for p, c in pairs if p >= 10 and c < 60]
        if pairs and len(flagged) / len(pairs) >= 0.10:
            ev = [_ev("بازه‌های با فشار CPU ≥ 10 و CPU زیر ۶۰٪", f"{len(flagged) / len(pairs) * 100:.0f}%"),
                  _ev("میانگین فشار CPU (PSI)", f"{psi_cpu.mean():.1f}")]
            steal_avg = steal.mean() if steal else None
            if steal_avg is not None:
                ev.append(_ev("میانگین steal", f"{steal_avg:.1f}%"))
            out.append(_item(
                "pressure_with_idle_cpu", "warning", "فشار CPU بالاست در حالی که CPU آزاد دارد",
                "پردازه‌ها برای CPU منتظر مانده‌اند با اینکه CPU بیکار بوده؛ معمولاً نشانه‌ی محدودیت cgroup "
                "یا همسایه‌ی پرمصرف در سرور مجازی است."
                + (" مقدار steal هم بالاتر از صفر است." if steal_avg and steal_avg >= 1 else ""),
                ev, window))

    # ---- memory
    if psi_mem:
        head, tail = psi_mem.third_means()
        if head is not None and tail >= 2 and tail >= 2 * max(head, 0.1):
            out.append(_item(
                "memory_pressure_rising", "warning" if tail >= 10 else "info",
                "فشار روی حافظه در حال افزایش است",
                "میانگین فشار حافظه در یک‌سوم پایانی بازه بیش از دو برابر یک‌سوم ابتدایی است.",
                [_ev("میانگین فشار حافظه در ابتدای بازه", f"{head:.1f}"),
                 _ev("میانگین فشار حافظه در انتهای بازه", f"{tail:.1f}")], window))
    if swap_used and swapin and swapout and not swap_active:
        used = swap_used.rows[-1][1]
        if used >= 64 * 1024 * 1024:
            out.append(_item(
                "swap_used_idle", "info", "Swap اشغال شده اما فعالیتی ندارد",
                "صفحه‌های بی‌استفاده در Swap مانده‌اند و در این بازه نوشتن/خواندنی انجام نشده؛ مشکلی نیست.",
                [_ev("Swap اشغال‌شده", f"{used / (1024 * 1024):.0f} MB"),
                 _ev("بیشینه‌ی نرخ swap in+out", "0 صفحه/ثانیه")], window))

    oom = _events(conn, server_id, "oom_kill", start, at)
    if oom:
        total = sum(int((store.loads(e["detail_json"], {}) or {}).get("count", 1)) for e in oom)
        out.append(_item(
            "oom_recent", "warning", "کشته‌شدن پردازه توسط OOM در این بازه",
            "هسته‌ی لینوکس به‌دلیل کمبود حافظه پردازه کشته است.",
            [_ev("تعداد رخدادها", str(len(oom))), _ev("تعداد پردازه‌های کشته‌شده", str(total)),
             _ev("آخرین بار", oom[-1]["started_at"])], window))
    if mem_used:
        low_share = mem_used.share(lambda v: v >= 90)
        pressured = (psi_mem and psi_mem.mean() is not None and psi_mem.mean() >= 5) or swap_active or bool(oom)
        if low_share >= 0.10 and pressured:
            ev = [_ev("سهم زمانی با حافظه‌ی آزاد کمتر از ۱۰٪", f"{low_share * 100:.0f}%")]
            if psi_mem:
                ev.append(_ev("میانگین فشار حافظه (PSI)", f"{psi_mem.mean():.1f}"))
            if swap_active:
                ev.append(_ev("فعالیت Swap", "دارد"))
            if oom:
                ev.append(_ev("رخداد OOM", str(len(oom))))
            out.append(_item(
                "needs_more_ram", "warning", "این سرور احتمالاً از RAM بیشتر سود می‌برد",
                "حافظه‌ی آزاد مدت قابل‌توجهی بسیار کم بوده و هم‌زمان نشانه‌های فشار (PSI، Swap یا OOM) دیده شده است.",
                ev, window))

    # ---- disk
    disk = load("disk_used_pct")
    if len(disk) >= 30:
        t0 = store.epoch(disk.rows[0][0])
        xs = [(store.epoch(r[0]) - t0) / 86400 for r in disk.rows]
        ys = [r[1] for r in disk.rows]
        if xs[-1] >= 0.5:
            mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
            var = sum((x - mx) ** 2 for x in xs)
            slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var if var else 0
            if slope > 0.05:
                eta = (100 - ys[-1]) / slope
                if eta <= 30:
                    out.append(_item(
                        "disk_growth_eta", "warning" if eta <= 14 else "info",
                        "با روند فعلی دیسک در چند هفته‌ی آینده پر می‌شود",
                        "برآورد خطی بر پایه‌ی رشد مصرف دیسک در همین بازه است.",
                        [_ev("مصرف فعلی دیسک", f"{ys[-1]:.1f}%"), _ev("رشد", f"{slope:.2f}% در روز"),
                         _ev("زمان تا پر شدن", f"{eta:.0f} روز")], window))

    # ---- network
    retrans = load("tcp_retrans_pct")
    if len(retrans) >= 10:
        peak = retrans.peak()
        median = statistics.median(r[1] for r in retrans.rows)
        if peak >= 5 and median < 1:
            out.append(_item(
                "retrans_spike", "info", "جهش کوتاه در ارسال مجدد TCP",
                "ارسال مجدد بسته‌ها فقط لحظه‌ای بالا رفته و معمولاً وضعیت عادی است.",
                [_ev("اوج", f"{peak:.1f}%"), _ev("میانه", f"{median:.2f}%")], window))
    net_events = _events(conn, server_id, "net_errors", start, at)
    errs = load("net_errs")
    if len(net_events) >= 2 or (errs and errs.share(lambda v: v > 0, 1) >= 0.2 and (errs.mean() or 0) >= 1):
        out.append(_item(
            "recurring_net_errors", "warning" if len(net_events) >= 3 else "info",
            "خطای شبکه به‌طور تکراری دیده شده است",
            "خطا یا دراپ بسته در چند بازه‌ی جدا از هم تکرار شده؛ کابل/کارت شبکه یا مسیر شبکه را بررسی کنید.",
            [_ev("تعداد رخدادهای خطای شبکه", str(len(net_events))),
             _ev("میانگین خطا در ثانیه", f"{(errs.mean() or 0):.2f}")], window))

    # ---- containers and services
    restarts = _events(conn, server_id, "container_restart", start, at)
    if restarts:
        out.append(_item(
            "container_restart_loop", "warning", "کانتینر چند بار پشت‌سرهم راه‌اندازی مجدد شده است",
            "یک یا چند کانتینر در این بازه دچار چرخه‌ی راه‌اندازی مجدد شده‌اند.",
            [_ev("کانتینر", ", ".join(sorted({e["key"] for e in restarts}))),
             _ev("تعداد رخدادها", str(len(restarts)))], window))
    for e in _events(conn, server_id, "service_failed", start, at):
        if e["resolved_at"]:
            minutes = (store.epoch(e["resolved_at"]) - store.epoch(e["started_at"])) / 60
            out.append(_item(
                "service_recovered", "info", f"سرویس {e['key']} از کار افتاد و دوباره برگشت",
                "سرویس در این بازه خراب شده و بعد به حالت فعال برگشته است.",
                [_ev("سرویس", e["key"]), _ev("زمان خرابی", e["started_at"]),
                 _ev("مدت", f"{minutes:.0f} دقیقه")], window))

    return {**base, "insufficient": False, "insights": out}
