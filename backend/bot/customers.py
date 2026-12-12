"""«تحلیل مشتریان»: how each customer panel did in a Jalali month against another.

The engine is deterministic: `analyze(Inputs)` is a pure function of what it is
handed; `report()` only gathers the inputs. Everything is a customer = an MIT
admin (the sales ledger's `username`); the unassigned "—" bucket is left out.

Where the numbers come from
  * money: the sales ledger, folded with profit.py's own helpers, so revenue,
    cost and profit here equal the profit page's. A weekly (credit) sale is
    revenue once and also counted as `credit_purchases`; a settlement is a
    collection and never a sale.
  * consumption: admin_usage_hourly (what the admin's users really used).
  * users: `customer_daily` / `customer_created` (backend/bot/customer_stats.py).

Coverage is explicit. A span the source does not fully cover is "no data" (None,
shown as «—»), never 0: the ledger from its first month, usage from the first
recorded hour's Tehran day, MIT-side counters (resets, deletes, created via the
panel) from the day they started, the census from its first snapshot.

Periods. A month is a Jalali month in Asia/Tehran (29-31 days). When either
month is the running one, both are cut at the same *fraction* of their own
length (elapsed seconds of the running month / its length), so «تا امروز» is
compared with the same share of the other month, not with all of it.

Change of a metric (cur against prev), T = `customer_change_threshold` (10):
  prev or cur missing        insufficient (no pct)
  prev == 0, cur > 0         new          prev == 0, cur == 0   inactive
  prev < 0, or cur < 0 from 0   no pct, only the absolute change
  otherwise pct = (cur-prev)/prev*100; stable |pct| <= T (exactly T is stable),
  up/down beyond T, strong at |pct| >= 25, severe at pct <= -50.

Health, first rule that matches wins (evidence goes in `health_reasons`):
  1 insufficient  neither the month nor the comparison month shows activity
  2 new           active now, no activity in any earlier month on record
  3 returned      active now, inactive in the comparison month, active earlier
  4 inactive      active in the comparison month; now no purchase, usage under
                  1 GB (must be measured) and no users created
  5 churn_risk    >= 2 of {consumption, GB purchased, revenue, created/active
                  users} down 25% or more, or consumption down beyond T for 2+
                  months in a row. "Living off balance" (GB purchased down but
                  consumption stable or up and the remaining balance covers a
                  month at the current pace) takes the purchase signals out.
  6 severe_drop / drop / strong_growth / growth / stable
                  from 0.7 x consumption pct + 0.3 x revenue pct (whichever is
                  known; consumption alone when living off balance).
Payment risk is separate: credit purchases up beyond T, an outstanding debt,
and collections down beyond T (or none in either month).

Priority (sort for attention) = revenue lost + 0.5 x profit lost, in toman.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from backend.bot import db, profit
from backend.bot.sales import TEHRAN, to_jalali
from backend.utils import settings_store

logger = logging.getLogger(__name__)

UTC = timezone.utc
NO_ADMIN = profit.NO_ADMIN
DEFAULT_THRESHOLD = 10.0
MAX_THRESHOLD = 50.0
STRONG = 25.0
SEVERE = 50.0
NEAR_ZERO_GB = 1.0
TREND_MONTHS = 12
PICKER_MONTHS = 36
GIB = profit.GIB
CONSUMPTION_WEIGHT = 0.7
PROFIT_LOSS_WEIGHT = 0.5

_FA = profit._PERSIAN_DIGITS

HEALTH_LABELS = {
    "insufficient": "داده ناکافی",
    "new": "مشتری جدید",
    "returned": "بازگشته",
    "inactive": "احتمالاً غیرفعال",
    "churn_risk": "ریسک ریزش",
    "severe_drop": "افت شدید",
    "drop": "افت",
    "strong_growth": "رشد قوی",
    "growth": "رشد",
    "stable": "پایدار",
}

# key, label, unit
METRICS = (
    ("revenue", "درآمد", "toman"),
    ("profit", "سود", "toman"),
    ("gb_sold", "حجم خریداری‌شده", "gb"),
    ("credit_purchases", "خرید اعتباری", "toman"),
    ("collections", "تسویه‌ها", "toman"),
    ("purchases", "تعداد خرید", "count"),
    ("consumption_gb", "مصرف", "gb"),
    ("users_active", "کاربران فعال", "count"),
    ("created", "کاربران ساخته‌شده (موجود)", "count"),
    ("created_mit", "ساخته‌شده از طریق پنل", "count"),
    ("resets", "ریست مصرف", "count"),
    ("deletes", "حذف کاربر", "count"),
)
LABELS = {key: label for key, label, _ in METRICS}
UNITS = {key: {"toman": " تومان", "gb": " گیگ"}.get(unit, "") for key, _, unit in METRICS}
# Most worrying first: the tie-break between customers with the same priority.
ATTENTION = ("churn_risk", "severe_drop", "inactive", "drop", "returned", "new",
             "stable", "growth", "strong_growth", "insufficient")
MONEY_KEYS = ("revenue", "profit", "gb_sold", "credit_purchases", "collections", "purchases")

_DOWN = ("down", "strong_down", "severe_down")
_UP = ("up", "strong_up")
_NUMBER_WORDS = {2: "دو", 3: "سه", 4: "چهار", 5: "پنج", 6: "شش", 7: "هفت", 8: "هشت", 9: "نه", 10: "ده"}


class ReportRequestError(ValueError):
    """The months asked for make no report (future, or the same twice)."""


def fa(value) -> str:
    """Persian digits, no grouping (the sentences are short)."""
    return str(value).translate(_FA)


def day_label(iso_day: str | None) -> str | None:
    """2026-11-22 -> «۱ آذر ۱۴۰۵»."""
    if not iso_day:
        return None
    year, month, day = (int(part) for part in iso_day.split("-"))
    jy, jm, jd = to_jalali(year, month, day)
    return f"{fa(jd)} {profit.JALALI_MONTHS[jm - 1]} {fa(jy)}"


def fa_int(value: float) -> str:
    return f"{int(round(value)):,}".replace(",", "٬").translate(_FA)


def threshold() -> float:
    try:
        value = float(settings_store.get_settings().get("customer_change_threshold", DEFAULT_THRESHOLD))
    except (TypeError, ValueError):
        return DEFAULT_THRESHOLD
    return value if 1 <= value <= MAX_THRESHOLD else DEFAULT_THRESHOLD


# --------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------

def month_key_of(at: datetime) -> str:
    """Jalali month key of an instant, in Tehran time."""
    day = at.astimezone(TEHRAN)
    return profit.month_key(*to_jalali(day.year, day.month, day.day)[:2])


def previous_keys(key: str, count: int) -> list[str]:
    """`count` keys ending at `key`, oldest first."""
    keys = [key]
    while len(keys) < count:
        keys.insert(0, profit.previous_key_of(keys[0]))
    return keys


@dataclass(frozen=True)
class Span:
    """One month's window in aware UTC: [start, cut) is what is compared; cut
    is `end` for a whole month, earlier for a prorated one."""

    key: str
    start: datetime
    end: datetime
    cut: datetime

    @property
    def first_day(self) -> str:
        return self.start.astimezone(TEHRAN).date().isoformat()

    @property
    def last_day(self) -> str:
        """The last Tehran date that has any of the span in it."""
        return (self.cut - timedelta(microseconds=1)).astimezone(TEHRAN).date().isoformat()


def month_span(key: str, fraction: float = 1.0) -> Span:
    year, month = profit.parse_month_key(key)
    start, end = profit._month_window_utc(year, month)
    start, end = start.replace(tzinfo=UTC), end.replace(tzinfo=UTC)
    cut = end if fraction >= 1 else max(start + (end - start) * fraction, start + timedelta(hours=1))
    return Span(key, start, end, cut)


def elapsed_fraction(key: str, now: datetime) -> float:
    """How much of the month has gone by at `now` (0..1)."""
    span = month_span(key)
    moment = now.astimezone(UTC)
    if moment >= span.end:
        return 1.0
    return max(0.0, (moment - span.start) / (span.end - span.start))


# --------------------------------------------------------------------------
# Change of one metric
# --------------------------------------------------------------------------

def _classify(pct: float, limit: float) -> str:
    if abs(pct) <= limit:
        return "stable"
    if pct > 0:
        return "strong_up" if pct >= STRONG else "up"
    if pct <= -SEVERE:
        return "severe_down"
    return "strong_down" if pct <= -STRONG else "down"


def change(cur, prev, limit: float = DEFAULT_THRESHOLD) -> dict:
    out = {"cur": cur, "prev": prev, "abs": None, "pct": None, "state": "insufficient", "cls": None}
    if cur is None or prev is None:
        return out
    delta = cur - prev
    out["abs"] = round(delta, 2) if isinstance(delta, float) else delta
    if prev == 0:
        if cur > 0:
            out["state"], out["cls"] = "new", "new"
        elif cur == 0:
            out["state"], out["cls"] = "inactive", "inactive"
        else:
            out["state"] = "no_pct"
    elif prev < 0:
        out["state"] = "no_pct"
    else:
        # Rounded before comparing so that 10.000000000000002 is still "10".
        pct = round(delta / prev * 100, 6)
        out["state"], out["pct"], out["cls"] = "ok", round(pct, 2), _classify(pct, limit)
    return out


def _pct(ch: dict) -> float | None:
    """A change as a number for scoring: new counts as +100. Inactive (zero in
    both months) says nothing, so it is no score."""
    if ch["state"] == "ok":
        return ch["pct"]
    return 100.0 if ch["state"] == "new" else None


def _down(ch: dict, at_least: float) -> bool:
    return ch["state"] == "ok" and ch["pct"] <= -at_least


def _cls_down(ch: dict) -> bool:
    return ch["cls"] in _DOWN


# --------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------

@dataclass
class Inputs:
    now: datetime
    month: str
    compare: str
    threshold: float
    unit_cost: float
    sales: list
    # [naive UTC start, naive UTC end) -> {admin: GB used}
    usage: Callable[[datetime, datetime], dict[str, float]]
    usage_from: datetime | None  # first usage hour, naive UTC
    daily: list[dict] = field(default_factory=list)
    created: list[dict] = field(default_factory=list)
    remaining_gb: dict[str, float | None] = field(default_factory=dict)
    debts: dict[str, int] = field(default_factory=dict)


@dataclass
class _Acc:
    bucket: dict = field(default_factory=profit._new_bucket)
    purchases: int = 0


def _sale_time(sale) -> datetime | None:
    try:
        at = datetime.fromisoformat(sale.created_at)
    except (TypeError, ValueError):
        return None
    return (at.replace(tzinfo=UTC) if at.tzinfo is None else at).astimezone(UTC)


def _is_purchase(sale) -> bool:
    return sale.method not in db.NOT_SALES and sale.amount > 0


class _Ledger:
    """The sales ledger folded once into every span that is asked about."""

    def __init__(self, sales: list, spans: dict[str, Span]):
        self.acc: dict[str, dict[str, _Acc]] = {name: {} for name in spans}
        self.last_purchase: dict[str, datetime] = {}
        self.active_months: dict[str, set[str]] = defaultdict(set)
        self.first_row_month: dict[str, str] = {}
        self.first_month: str | None = None
        self.first_day: str | None = None
        for sale in sales:
            at = _sale_time(sale)
            owner = sale.username
            if at is None:
                continue
            month = month_key_of(at)
            if self.first_month is None or month < self.first_month:
                self.first_month = month
                self.first_day = at.astimezone(TEHRAN).date().isoformat()
            if not owner or owner == NO_ADMIN:
                continue
            if month < self.first_row_month.get(owner, "9999-99"):
                self.first_row_month[owner] = month
            purchase = _is_purchase(sale)
            if purchase:
                self.active_months[owner].add(month)
                if owner not in self.last_purchase or at > self.last_purchase[owner]:
                    self.last_purchase[owner] = at
            for name, span in spans.items():
                if span.start <= at < span.cut:
                    acc = self.acc[name].setdefault(owner, _Acc())
                    profit._add(acc.bucket, sale)
                    if purchase:
                        acc.purchases += 1

    def covers(self, span: Span) -> bool:
        return self.first_month is not None and span.key >= self.first_month

    def money(self, owner: str, name: str, span: Span, unit_cost: float) -> dict:
        if not self.covers(span):
            return {key: None for key in (*MONEY_KEYS, "gb_free")}
        acc = self.acc[name].get(owner) or _Acc()
        fig = profit._figures(acc.bucket, unit_cost)
        return {
            "revenue": fig["revenue"],
            "profit": fig["profit"],
            "gb_sold": fig["gb_sold"],
            "gb_free": fig["gb_free"],
            "credit_purchases": fig["receivable_sales"],
            "collections": fig["settlement_collections"],
            "purchases": acc.purchases,
        }


class _Ops:
    """customer_daily / customer_created, indexed by admin."""

    def __init__(self, daily: list[dict], created: list[dict]):
        self.daily: dict[str, list[dict]] = defaultdict(list)
        for row in daily:
            self.daily[row["admin"]].append(row)
        self.created: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for row in created:
            self.created[row["admin"]].append((row["day"], row["count"]))
        self.snapshots_from = min((r["day"] for r in daily if r["users_total"] is not None), default=None)
        self.mutations_from = min((r["day"] for r in daily), default=None)

    def names(self) -> set[str]:
        return set(self.daily) | set(self.created)

    def figures(self, owner: str, span: Span) -> dict:
        lo, hi = span.first_day, span.last_day
        rows = [r for r in self.daily.get(owner, ()) if lo <= r["day"] <= hi]
        snaps = [r for r in rows if r["users_active"] is not None]
        counted = self.mutations_from is not None and lo >= self.mutations_from
        return {
            "users_active": max(snaps, key=lambda r: r["day"])["users_active"] if snaps else None,
            "created": (
                None if self.snapshots_from is None
                else sum(n for day, n in self.created.get(owner, ()) if lo <= day <= hi)
            ),
            "created_mit": sum(r["created"] for r in rows) if counted else None,
            "resets": sum(r["resets"] for r in rows) if counted else None,
            "deletes": sum(r["deletes"] for r in rows) if counted else None,
        }


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------

def _touched(f: dict) -> bool:
    """Any figure at all in a month (a grant or a settlement counts)."""
    return any(f.get(k) or 0 for k in ("revenue", "gb_sold", "gb_free", "collections", "purchases", "consumption_gb"))


def _active(f: dict) -> bool:
    """Whether a period shows money moving or real usage."""
    money = f["revenue"] is not None and (f["purchases"] > 0 or f["revenue"] > 0 or f["gb_sold"] > 0)
    usage = f["consumption_gb"] is not None and f["consumption_gb"] >= NEAR_ZERO_GB
    return bool(money or usage)


def _say(key: str, ch: dict) -> str:
    """One piece of evidence: what a metric did, in words and numbers."""
    label = LABELS[key]
    suffix = UNITS[key]
    state = ch["state"]
    if state == "ok":
        word = "افزایش" if ch["pct"] > 0 else "کاهش"
        if ch["cls"] == "stable":
            return f"{label} پایدار ({fa(round(abs(ch['pct'])))}٪ تغییر)"
        return f"{label} {fa(round(abs(ch['pct'])))}٪ {word} یافته ({fa_int(ch['prev'])} ← {fa_int(ch['cur'])}{suffix})"
    if state == "new":
        return f"{label} از صفر به {fa_int(ch['cur'])}{suffix} رسیده"
    if state == "inactive":
        return f"{label} در هر دو ماه صفر است"
    if state == "no_pct":
        return f"{label} {fa_int(ch['abs'])}{suffix} تغییر کرده (درصد قابل محاسبه نیست)"
    return f"{label}: داده کافی نیست"


def _run(steps: list[tuple[dict, dict]], limit: float) -> tuple[str, int, str]:
    """Consecutive months moving the same way beyond the threshold, ending at
    the last step. Steps are (cur, prev) facts, oldest first. Consumption when
    the last step has it, else revenue."""
    metric = "revenue"
    if steps and steps[-1][0]["consumption_gb"] is not None and steps[-1][1]["consumption_gb"] is not None:
        metric = "consumption_gb"
    direction, months = "flat", 0
    for cur, prev in reversed(steps):
        ch = change(cur[metric], prev[metric], limit)
        step = "down" if ch["cls"] in _DOWN else "up" if ch["cls"] in (*_UP, "new") else "flat"
        if step == "flat" or (months and step != direction):
            break
        direction, months = step, months + 1
    return direction, months, metric


def _assess(c: dict, limit: float) -> tuple[str, list[str], bool, str | None, bool]:
    """Health label, evidence, payment-risk flag, its note, and whether the
    customer is living off balance, for one customer.
    `c` carries: ch (changes), cur, prev, cmp_full, earlier_active,
    consecutive, remaining_gb, debt, fraction."""
    ch, cur, cmp_full = c["ch"], c["cur"], c["cmp_full"]
    cons, rev, gb, created = ch["consumption_gb"], ch["revenue"], ch["gb_sold"], ch["created"]
    reasons: list[str] = []
    living = False
    active_now, active_before = _active(cur), _active(cmp_full)

    # Payment risk, whatever the health.
    credit, coll = ch["credit_purchases"], ch["collections"]
    credit_up = credit["state"] == "new" or (credit["state"] == "ok" and credit["pct"] > limit)
    coll_down = coll["state"] == "inactive" or (coll["state"] == "ok" and coll["pct"] < -limit)
    risk = bool(credit_up and c["debt"] > 0 and coll_down)
    note = None
    if risk:
        note = (
            f"خرید اعتباری بیشتر شده و {fa_int(c['debt'])} تومان بدهی باز دارد، "
            + ("در حالی که تسویه‌ای ثبت نشده است." if coll["state"] == "inactive" else "در حالی که تسویه‌ها کم شده است.")
        )

    def finish(health: str):
        return health, reasons, risk, note, living

    if not active_now and not active_before:
        reasons.append("در ماه انتخاب‌شده و ماه مقایسه خرید یا مصرفی ثبت نشده است.")
        return finish("insufficient")

    if (
        active_now and not c["earlier_active"] and not active_before
        and c["first_row_month"] == c["month"] and c["history_deep"]
    ):
        reasons.append("نخستین ثبت این مشتری در دفتر فروش همین ماه است و پیش از آن خرید یا مصرفی نداشته.")
        return finish("new")

    # "Inactive in the comparison month" must be known for usage too, or a
    # month the usage log only half covers would pass for a quiet one.
    quiet_known = cmp_full["consumption_gb"] is not None or not c["usage_logged"]
    if active_now and not active_before and c["earlier_active"] and quiet_known:
        reasons.append("در ماه مقایسه فعالیتی نداشته، اما پیش‌تر فعال بوده و اکنون دوباره فعال شده است.")
        return finish("returned")

    if active_before and not active_now:
        bought = cur["purchases"] is not None and (cur["purchases"] > 0 or cur["gb_sold"] > 0)
        usage = cur["consumption_gb"]
        if cur["revenue"] is not None and not bought and usage is not None and not (created["cur"] or 0):
            reasons.append("در ماه مقایسه فعال بود، اما اکنون خریدی ندارد.")
            reasons.append(f"مصرف تقریباً صفر است ({fa(round(usage, 2))} گیگ) و کاربر تازه‌ای ساخته نشده است.")
            return finish("inactive")
        if usage is None:
            reasons.append("داده مصرف این ماه موجود نیست؛ غیرفعال بودن قابل تأیید نیست.")

    # Living off balance: buying less while using the same or more, with enough
    # credit left for a month at the current pace.
    remaining = c["remaining_gb"]
    if (
        gb["state"] == "ok" and _cls_down(gb)
        and (cons["cls"] in ("stable", *_UP, "new"))
        and remaining is not None and cons["cur"] is not None
    ):
        pace = max(cons["cur"] / max(c["fraction"], 0.05), NEAR_ZERO_GB)
        living = remaining >= pace
    if living:
        reasons.append(
            f"خرید حجم کمتر شده اما مصرف پایدار یا رو به رشد است و موجودی کافی ({fa_int(remaining)} گیگ) دارد؛ ریزش محسوب نمی‌شود."
        )

    # Churn risk.
    # GB bought and revenue are the same ledger rows, so they are one signal:
    # the one that fell further is the evidence.
    signals = []
    if _down(cons, STRONG):
        signals.append(_say("consumption_gb", cons))
    if not living:
        bought = [(k, ch[k]) for k in ("gb_sold", "revenue") if _down(ch[k], STRONG)]
        if bought:
            signals.append(_say(*min(bought, key=lambda kv: kv[1]["pct"])))
    users = [(k, ch[k]) for k in ("created", "users_active") if _down(ch[k], STRONG)]
    if users:
        signals.append(_say(*users[0]))
    run = c["consecutive"]
    run_down = run["direction"] == "down" and run["months"] >= 2 and run["metric"] == "consumption_gb"
    if len(signals) >= 2 or run_down:
        reasons.extend(signals)
        if run_down:
            reasons.append(f"مصرف {_months(run['months'])} ماه متوالی بیش از {fa(round(limit))}٪ کاهش یافته است.")
        return finish("churn_risk")

    # Trend labels, from consumption (most reliable) blended with revenue.
    c_pct, r_pct = _pct(cons), _pct(rev)
    if living or r_pct is None:
        score = c_pct if c_pct is not None else None
    elif c_pct is None:
        score = r_pct
    else:
        score = CONSUMPTION_WEIGHT * c_pct + (1 - CONSUMPTION_WEIGHT) * r_pct
    if score is None:
        reasons.append("برای مقایسه درآمد در دو ماه خرید یا فروشی ثبت نشده است.")
        reasons.append(c["usage_note"])
        return finish("insufficient")
    for key, ch_ in (("consumption_gb", cons), ("revenue", rev)):
        if ch_["state"] != "insufficient":
            reasons.append(_say(key, ch_))
    if cons["state"] == "insufficient":
        reasons.append(c["usage_note"])
    if score <= -SEVERE:
        health = "severe_drop"
    elif score < -limit:
        health = "drop"
    elif score > limit:
        health = "strong_growth" if score >= STRONG else "growth"
    else:
        health = "stable"
    return finish(health)


def _months(count: int) -> str:
    return _NUMBER_WORDS.get(count, fa(count))


def _insight(health: str, c: dict, limit: float) -> str:
    ch, run = c["ch"], c["consecutive"]
    ref = c["ref"]
    if health == "insufficient":
        return "داده کافی برای مقایسه این مشتری وجود ندارد."
    if health == "new":
        return "مشتری جدید است؛ پیش از این ماه فعالیتی از او ثبت نشده بود."
    if health == "returned":
        return f"پس از بی‌فعالیتی در {c['compare_label']} دوباره خرید یا مصرف داشته است."
    if health == "inactive":
        return f"در {c['compare_label']} فعال بود، اما اکنون خرید و مصرف قابل‌توجهی ندارد."
    clauses = []
    for key in ("consumption_gb", "gb_sold", "revenue", "profit"):
        entry = ch[key]
        if entry["state"] == "ok" and entry["cls"] != "stable":
            word = "افزایش" if entry["pct"] > 0 else "کاهش"
            name = {"consumption_gb": "مصرف", "gb_sold": "خرید حجم", "revenue": "درآمد", "profit": "سود"}[key]
            clauses.append((name, f"{fa(round(abs(entry['pct'])))}٪ {word}"))
    if clauses:
        first, rest = clauses[0], clauses[1:]
        text = f"{first[0]} این مشتری {ref} {first[1]}"
        if rest:
            text += " و " + " و ".join(f"{n} {p}" for n, p in rest)
        text += " یافته"
    else:
        text = f"تغییر معناداری {ref} دیده نمی‌شود"
    if run["months"] >= 2 and run["direction"] in ("down", "up"):
        what = "مصرف" if run["metric"] == "consumption_gb" else "درآمد"
        kind = "افت" if run["direction"] == "down" else "رشد"
        text += f"؛ {_months(run['months'])} ماه متوالی {kind} {what} دیده می‌شود"
    if c["living"]:
        text += "؛ خرید کمتر شده اما با مصرف پایدار و موجودی کافی، ریزش به نظر نمی‌رسد"
    return text + "."


def analyze(inp: Inputs) -> dict:
    now = inp.now.astimezone(TEHRAN)
    limit = inp.threshold
    current = month_key_of(now)
    prev_key = profit.previous_key_of(inp.month)
    fraction = 1.0
    if current in (inp.month, inp.compare):
        fraction = elapsed_fraction(current, now)
    trend_keys = previous_keys(inp.month, TREND_MONTHS + 1)

    spans: dict[str, Span] = {f"m:{k}": month_span(k) for k in {*trend_keys, inp.compare, prev_key}}
    spans["sel"] = month_span(inp.month, fraction)
    spans["cmp"] = month_span(inp.compare, fraction)
    spans["prv"] = month_span(prev_key, fraction)

    ledger = _Ledger(inp.sales, spans)
    ops = _Ops(inp.daily, inp.created)

    usage_cache: dict[str, dict[str, float]] = {}
    usage_day = inp.usage_from.replace(tzinfo=UTC).astimezone(TEHRAN).date().isoformat() if inp.usage_from else None

    def usage_of(name: str) -> dict[str, float] | None:
        span = spans[name]
        if usage_day is None or span.first_day < usage_day:
            return None  # the usage log starts after this span: no data, not zero
        if name not in usage_cache:
            usage_cache[name] = inp.usage(span.start.replace(tzinfo=None), span.cut.replace(tzinfo=None))
        return usage_cache[name]

    def facts(owner: str, name: str) -> dict:
        span = spans[name]
        used = usage_of(name)
        out = ledger.money(owner, name, span, inp.unit_cost)
        out["consumption_gb"] = None if used is None else round(used.get(owner, 0.0), 2)
        out.update(ops.figures(owner, span))
        return out

    usage_note = (
        f"مقایسه مصرف ممکن نیست: آمار مصرف از {day_label(usage_day)} ثبت شده و یکی از دو ماه را کامل پوشش نمی‌دهد."
        if usage_day else "مقایسه مصرف ممکن نیست: آمار مصرف هنوز ثبت نشده است."
    )
    # Usage seen before the month, in spans the log covers only in part: still
    # evidence that a customer was around.
    pre_active: set[str] = set()
    if inp.usage_from is not None and inp.usage_from.replace(tzinfo=UTC) < spans["sel"].start:
        pre = inp.usage(inp.usage_from, spans["sel"].start.replace(tzinfo=None))
        pre_active = {a for a, gb in pre.items() if gb >= NEAR_ZERO_GB}
    # "New" needs three months of ledger behind the month to rule out an old
    # customer who simply had not bought in a while.
    history_deep = ledger.first_month is not None and ledger.first_month <= previous_keys(inp.month, 4)[0]

    # Whom to report on: anyone with any activity in the trend window.
    window = [f"m:{k}" for k in trend_keys]
    names = set(ops.names())
    for name in window:
        names |= set(ledger.acc[name])
        names |= set(usage_of(name) or {})
    names = {n for n in names if n and n != NO_ADMIN}

    month_label = profit.month_label(*profit.parse_month_key(inp.month))
    compare_label = profit.month_label(*profit.parse_month_key(inp.compare))
    ref = (
        "نسبت به همین مقطع از " if fraction < 1 else "نسبت به "
    ) + (
        "ماه قبل" if inp.compare == prev_key else compare_label
    )

    customers = []
    for owner in sorted(names):
        trend_facts = {k: facts(owner, f"m:{k}") for k in trend_keys}
        cur, prev = facts(owner, "sel"), facts(owner, "cmp")
        cmp_full = facts(owner, f"m:{inp.compare}")
        if not any(_touched(f) for f in trend_facts.values()) and not any(
            (cur[k] or 0) or (prev[k] or 0) for k in ("users_active", "created")
        ):
            continue

        ch = {key: change(cur[key], prev[key], limit) for key, _, _ in METRICS}

        steps = []
        for i in range(1, len(trend_keys)):
            last = i == len(trend_keys) - 1
            steps.append((
                cur if last else trend_facts[trend_keys[i]],
                facts(owner, "prv") if last else trend_facts[trend_keys[i - 1]],
            ))
        direction, months, metric = _run(steps, limit)

        active_months = set(ledger.active_months.get(owner, ()))
        for k, f in trend_facts.items():
            if f["consumption_gb"] is not None and f["consumption_gb"] >= NEAR_ZERO_GB:
                active_months.add(k)
        ctx = {
            "ch": ch, "cur": cur, "prev": prev, "cmp_full": cmp_full,
            "earlier_active": any(k < inp.month for k in active_months) or owner in pre_active,
            "first_row_month": ledger.first_row_month.get(owner), "month": inp.month,
            "history_deep": history_deep, "usage_logged": usage_day is not None,
            "usage_note": usage_note,
            "consecutive": {"direction": direction, "months": months, "metric": metric},
            "remaining_gb": inp.remaining_gb.get(owner),
            "debt": inp.debts.get(owner, 0),
            "fraction": fraction, "ref": ref, "compare_label": compare_label,
        }
        health, reasons, risk, note, ctx["living"] = _assess(ctx, limit)

        rev_loss = max(0, -(ch["revenue"]["abs"] or 0))
        profit_loss = max(0, -(ch["profit"]["abs"] or 0))
        last_purchase = ledger.last_purchase.get(owner)
        customers.append({
            "username": owner,
            "health": health,
            "health_label": HEALTH_LABELS[health],
            "health_reasons": reasons,
            "payment_risk": risk,
            "payment_note": note,
            "priority": round(rev_loss + PROFIT_LOSS_WEIGHT * profit_loss),
            "metrics": ch,
            "trend": [
                {
                    "key": k, "label_fa": profit.month_label(*profit.parse_month_key(k)),
                    **{m: trend_facts[k][m] for m in ("revenue", "profit", "gb_sold", "consumption_gb")},
                }
                for k in trend_keys[1:]
            ],
            "consecutive": ctx["consecutive"],
            "last_purchase_at": last_purchase.isoformat() if last_purchase else None,
            "remaining_gb": inp.remaining_gb.get(owner),
            "debt": ctx["debt"],
            "insight": _insight(health, ctx, limit),
        })

    customers.sort(key=lambda c: (-c["priority"], ATTENTION.index(c["health"]), c["username"].lower()))

    counts = {key: 0 for key in HEALTH_LABELS}
    up = down = net_rev = net_profit = 0
    for c in customers:
        counts[c["health"]] += 1
        delta = c["metrics"]["revenue"]["abs"]
        if delta is not None:
            net_rev += delta
            up += max(delta, 0)
            down += min(delta, 0)
        net_profit += c["metrics"]["profit"]["abs"] or 0

    picker_first = min(
        [k for k in (ledger.first_month, inp.month, inp.compare) if k],
        default=current,
    )
    keys = [current]
    while keys[-1] > picker_first and len(keys) < PICKER_MONTHS:
        keys.append(profit.previous_key_of(keys[-1]))

    coverage = {
        "ledger_from": ledger.first_day,
        "consumption_from": usage_day,
        "snapshots_from": ops.snapshots_from,
        "mutations_from": ops.mutations_from,
    }
    return {
        "month": {
            "key": inp.month, "label_fa": month_label,
            "is_current": inp.month == current, "mtd": fraction < 1,
            "fraction": round(fraction, 4),
        },
        "compare": {"key": inp.compare, "label_fa": compare_label},
        "threshold": limit,
        "coverage": coverage,
        "coverage_fa": {k: day_label(v) for k, v in coverage.items()},
        "summary": {
            "total": len(customers),
            "counts": counts,
            "payment_risk": sum(1 for c in customers if c["payment_risk"]),
            "revenue_up_total": up,
            "revenue_down_total": down,
            "net_revenue_change": net_rev,
            "net_profit_change": net_profit,
        },
        "health_labels": HEALTH_LABELS,
        "metric_labels": [{"key": k, "label_fa": label, "unit": unit} for k, label, unit in METRICS],
        "customers": customers,
        "months": [
            {"key": k, "label_fa": profit.month_label(*profit.parse_month_key(k))} for k in keys
        ],
    }


# --------------------------------------------------------------------------
# Gathering
# --------------------------------------------------------------------------

def _balances_and_usage() -> tuple[dict[str, float | None], Callable, datetime | None]:
    from sqlalchemy import func, inspect

    from backend.bot import metering
    from backend.db.engin import sessionLocal
    from backend.db.model import Admins, AdminUsageHourly

    with sessionLocal() as session:
        admins = {a.id: (a.username, a.traffic) for a in session.query(Admins.id, Admins.username, Admins.traffic)}
        has_usage = inspect(session.get_bind()).has_table(AdminUsageHourly.__tablename__)
        usage_from = session.query(func.min(AdminUsageHourly.hour)).scalar() if has_usage else None

    # A usage-billed («ادمین ویژه») or consumption-ledger account does not hold
    # its balance in admins.traffic, so none is shown for it.
    unreliable: set[int] = set()
    try:
        unreliable |= {acct["admin_id"] for acct in metering.enabled_accounts()}
        with closing(db._connect()) as conn:
            unreliable |= {r[0] for r in conn.execute("SELECT admin_id FROM consumption_accounts")}
    except Exception:
        logger.debug("Could not list usage-billed accounts", exc_info=True)
    remaining = {
        name: None if admin_id in unreliable else round(max(traffic or 0, 0) / GIB, 2)
        for admin_id, (name, traffic) in admins.items()
    }

    def usage(start: datetime, end: datetime) -> dict[str, float]:
        if not has_usage:
            return {}
        with sessionLocal() as session:
            rows = (
                session.query(AdminUsageHourly.admin_id, func.sum(AdminUsageHourly.used))
                .filter(AdminUsageHourly.hour >= start, AdminUsageHourly.hour < end)
                .group_by(AdminUsageHourly.admin_id)
                .all()
            )
        return {admins[i][0]: (total or 0) / GIB for i, total in rows if i in admins}

    return remaining, usage, usage_from


def report(month: str | None = None, compare: str | None = None, now: datetime | None = None) -> dict:
    """The page's data. Raises ValueError for a malformed month and
    ReportRequestError for a future one or when both months are the same."""
    from backend.bot import customer_stats

    now = (now or datetime.now(TEHRAN)).astimezone(TEHRAN)
    current = month_key_of(now)
    month = month or current
    profit.parse_month_key(month)
    compare = compare or profit.previous_key_of(month)
    profit.parse_month_key(compare)
    if month > current or compare > current:
        raise ReportRequestError("The months must not be in the future")
    if month == compare:
        raise ReportRequestError("Pick two different months")

    remaining, usage, usage_from = _balances_and_usage()
    since = previous_keys(month, TREND_MONTHS + 1)[0]
    first_day = month_span(since).first_day
    inputs = Inputs(
        now=now, month=month, compare=compare, threshold=threshold(),
        unit_cost=profit.credit_cost_per_gb(), sales=db.list_sales_since(""),
        usage=usage, usage_from=usage_from,
        daily=customer_stats.read_daily(min(first_day, month_span(compare).first_day)),
        created=customer_stats.read_created(min(first_day, month_span(compare).first_day)),
        remaining_gb=remaining,
        debts={d["username"]: d["amount"] for d in db.list_outstanding_debts()},
    )
    return analyze(inputs)
