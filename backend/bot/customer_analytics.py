"""Calendar-aligned financial and operational reporting for Profit Analytics."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from statistics import mean

from backend.bot import customer_health, db, profit
from backend.bot.sales import TEHRAN, to_jalali
from backend.bot.units import GIB
from backend.services.marzban.customer_activity import MAX_GAP, month_of, timestamp, utc_stamp

DAY = timedelta(days=1)
EVENT_METRICS = {
    "created": "created", "reset": "resets", "renewed": "renewed",
    "quota_extended": "quota_extended", "deleted": "deleted", "disabled": "disabled",
    "reactivated": "reactivated", "expired": "expired",
    "transferred_in": "transferred_in", "transferred_out": "transferred_out",
}
UNIQUE_METRICS = {"created": "unique_created", "reset": "unique_reset", "consuming": "consumers"}
FINANCIAL = (
    "gross_sales", "revenue", "cash_received", "cash_received_recorded",
    "credit", "settlements", "discounts", "realized_price", "cost", "profit",
    "margin", "revenue_share", "profit_share", "purchases", "average_purchase",
    "purchased_gb", "gifted_gb", "supplied_gb", "days_since_purchase",
)
OPERATIONAL = (
    *EVENT_METRICS.values(), *UNIQUE_METRICS.values(), "users_start", "users_end", "net_users", "active",
    "created_per_day", "resets_per_day", "consumption_gb", "balance_start", "balance_end",
    "consumption_per_day", "consumption_per_active", "purchase_to_consumption", "balance_days", "receivables",
)
METRICS = (*OPERATIONAL, *FINANCIAL)
TREND_METRICS = (*customer_health.OPERATIONS, *customer_health.SECONDARY, "balance_end")
COVERAGE_MIN = 0.98


@dataclass(frozen=True)
class Window:
    key: str
    start: date
    end: date

    @property
    def days(self):
        return (self.end - self.start).days

    @property
    def start_time(self):
        return datetime.combine(self.start, datetime.min.time(), TEHRAN).astimezone(timezone.utc)

    @property
    def end_time(self):
        return datetime.combine(self.end, datetime.min.time(), TEHRAN).astimezone(timezone.utc)

    def output(self) -> dict:
        return {
            "key": self.key, "label": profit.month_label(*profit.parse_month_key(self.key)),
            "start": self.start_time.isoformat(), "end_exclusive": self.end_time.isoformat(), "days": self.days,
            "partial": self.end != _full_window(self.key).end,
        }


def _full_window(key: str) -> Window:
    year, month = profit.parse_month_key(key)
    if not 1200 <= year <= 1600:
        raise ValueError("Month is outside the reporting calendar")
    start, end = profit._month_window_utc(year, month)
    return Window(key, start.replace(tzinfo=timezone.utc).astimezone(TEHRAN).date(),
                  end.replace(tzinfo=timezone.utc).astimezone(TEHRAN).date())


def comparison_windows(selected_key: str | None, comparison_key: str | None, now: datetime):
    today = now.astimezone(TEHRAN).date()
    current_key = month_of(today)
    selected_key = selected_key or current_key
    comparison_key = comparison_key or profit.previous_key_of(selected_key)
    selected, previous = _full_window(selected_key), _full_window(comparison_key)
    if selected.start > today or previous.start > today or selected.key == previous.key:
        raise ValueError("Choose two different calendar months through the current month")
    partial = selected_key == current_key or comparison_key == current_key
    if partial:
        current_start = selected.start if selected_key == current_key else previous.start
        elapsed = min((today - current_start).days, selected.days, previous.days)
        selected = Window(selected.key, selected.start, selected.start + elapsed * DAY)
        previous = Window(previous.key, previous.start, previous.start + elapsed * DAY)
    return selected, previous, partial


def _divide(top, bottom):
    return top / bottom if top is not None and bottom is not None and bottom > 0 else None


def _aggregate_inventory(conn, window: Window) -> dict[str, dict]:
    """Grouped indexed scans over only the relevant days, plus two boundary snapshots."""
    if not window.days:
        return {}
    args = (window.start.isoformat(), window.end.isoformat())
    coverage = {}
    for row in conn.execute(
        "SELECT customer_key, sum(covered) AS covered, sum(counter_gap) AS gaps, sum(polling_gap) AS poll_gaps, "
        "sum(bytes) AS bytes, min(sampled_at) AS first_at, max(activity_at) AS last_activity "
        "FROM retention_days WHERE day >= ? AND day < ? GROUP BY customer_key", args,
    ):
        seconds = (window.end_time - window.start_time).total_seconds()
        coverage[row["customer_key"]] = {
            "coverage": min(row["covered"] / seconds, 1),
            "counter_gaps": row["gaps"],
            "polling_gaps": row["poll_gaps"],
            "observed_gb": row["bytes"] / GIB,
            "first_at": row["first_at"],
            "last_activity": row["last_activity"],
        }

    def boundary(end):
        return {
            row["customer_key"]: row for row in conn.execute(
                "SELECT customer_key, users, active, balance, receivables FROM retention_days "
                "WHERE day = ? AND sampled_at >= ?",
                ((end - DAY).isoformat(),
                 utc_stamp(datetime.combine(end, datetime.min.time(), TEHRAN)) - MAX_GAP),
            )
        }

    starts, ends = boundary(window.start), boundary(window.end)

    events = defaultdict(dict)
    for row in conn.execute(
        "SELECT customer_key, kind, sum(count) AS count, max(last_at) AS last_at "
        "FROM retention_event_days WHERE day >= ? AND day < ? GROUP BY customer_key, kind", args,
    ):
        events[row["customer_key"]][row["kind"]] = (row["count"], row["last_at"])

    uniques = defaultdict(dict)
    for row in conn.execute(
        "SELECT customer_key, kind, count(*) AS count FROM retention_unique_users "
        "WHERE month = ? AND first_day < ? GROUP BY customer_key, kind",
        (window.key, window.end.isoformat()),
    ):
        uniques[row["customer_key"]][row["kind"]] = row["count"]

    output = {}
    for key in coverage.keys() | events.keys():
        item = coverage.get(key, {"coverage": 0.0, "counter_gaps": 0, "observed_gb": None,
                                  "first_at": None, "last_activity": None})
        before, end = starts.get(key), ends.get(key)
        complete = item["coverage"] >= COVERAGE_MIN and before is not None and not item.get("polling_gaps", 0)
        last_activity = max(item["last_activity"] or 0, *(last for _, last in events[key].values()), 0)
        values = {
            metric: events[key].get(kind, (0, 0))[0] if complete else None
            for kind, metric in EVENT_METRICS.items()
        }
        values.update({metric: uniques[key].get(kind, 0) if complete else None for kind, metric in UNIQUE_METRICS.items()})
        used = item["observed_gb"] if complete and not item["counter_gaps"] else None
        values["consumers"] = values["consumers"] if used is not None else None
        users_start, users_end = before["users"] if before else None, end["users"] if end else None
        daily = _divide(used, window.days)
        active = end["active"] if end else None
        balance = end["balance"] / GIB if end and end["balance"] is not None else None
        values.update(
            users_start=users_start, users_end=users_end, active=active,
            net_users=users_end - users_start if users_end is not None and users_start is not None else None,
            balance_start=before["balance"] / GIB if before and before["balance"] is not None else None,
            balance_end=balance, consumption_gb=used, consumption_per_day=daily,
            consumption_per_active=_divide(used, active),
            balance_days=_divide(balance, daily) if window.days >= 7 else None,
            created_per_day=_divide(values["created"], window.days),
            resets_per_day=_divide(values["resets"], window.days),
            receivables=end["receivables"] if end else None,
        )
        output[key] = {
            "values": values,
            "coverage": {
                **item, "last_activity": last_activity or None,
                "observed_events": {
                    EVENT_METRICS[kind]: count for kind, (count, _) in events[key].items()
                    if kind in EVENT_METRICS
                },
            },
        }
    return output


class Identities:
    def __init__(self, conn):
        self.rows = {row["customer_key"]: {"id": row["customer_key"], "username": row["username"],
                                         "archived": row["admin_id"] is None, "unresolved": False}
                     for row in conn.execute("SELECT * FROM retention_customers")}
        if db._table_exists(conn, "admins"):
            for row in conn.execute(
                "SELECT a.id, a.username, c.customer_key FROM admins a "
                "LEFT JOIN retention_customers c ON a.id = c.admin_id"
            ):
                key = row["customer_key"] or f"current:{row['id']}"
                self.rows[key] = {"id": key, "username": row["username"], "archived": False, "unresolved": False}
        self.aliases = defaultdict(set)
        for key, row in self.rows.items():
            self.aliases[row["username"].strip().lower()].add(key)
        for row in conn.execute("SELECT * FROM retention_aliases"):
            self.aliases[row["username"]].add(row["customer_key"])

    def for_row(self, name: str | None, stored: str | None):
        if not stored and name:
            aliases = self.aliases.get(name.strip().lower(), set())
            if len(aliases) == 1:
                return next(iter(aliases))
        key = stored or ("legacy:" + name.strip().lower() if name else "unattributed")
        if key not in self.rows:
            self.rows[key] = {"id": key, "username": name or "بدون انتساب", "archived": True, "unresolved": True}
        return key


def _legacy_balance_samples(conn, identities, windows):
    results = defaultdict(dict)
    sample_days = {(window.end - DAY).isoformat() for window in windows if window.days}
    if not sample_days:
        return results
    placeholders = ", ".join("?" for _ in sample_days)
    for row in conn.execute(
        f"SELECT date, username, traffic_bytes FROM traffic_history WHERE date IN ({placeholders})",
        tuple(sample_days),
    ):
        keys = identities.aliases.get(row["username"].strip().lower(), set())
        if len(keys) == 1:
            results[row["date"]][next(iter(keys))] = row["traffic_bytes"] / GIB
    return results


def _sales(conn, identities, start, end):
    rows = defaultdict(list)
    by_time = []
    start_stamp, end_stamp = utc_stamp(start), utc_stamp(end)
    for row in conn.execute(
        "SELECT s.*, i.billing_kind AS invoice_kind, o.customer_key FROM sales s LEFT JOIN invoices i "
        "ON s.source_type = 'invoice' AND i.id = CAST(s.source_id AS INTEGER) "
        "AND s.source_id = CAST(i.id AS TEXT) "
        "LEFT JOIN retention_sale_owners o ON s.id = o.sale_id "
        "WHERE julianday(s.created_at) >= julianday(?) AND julianday(s.created_at) < julianday(?) "
        "ORDER BY julianday(s.created_at), s.id",
        ((start - timedelta(seconds=1)).isoformat(), (end + timedelta(seconds=1)).isoformat()),
    ):
        fields = dict(row)
        invoice_kind = fields.pop("invoice_kind")
        customer_key = fields.pop("customer_key")
        sale = db.Sale(**fields)
        stamp = timestamp(sale.created_at)
        if stamp is None or not start_stamp <= stamp < end_stamp:
            continue
        key = identities.for_row(sale.username, customer_key)
        purchase = (
            sale.method not in db.NOT_SALES and sale.amount > 0 and sale.gb > 0
            and invoice_kind != "usage_traffic"
        )
        item = (stamp, sale, purchase)
        rows[key].append(item)
        by_time.append((stamp, key, sale, purchase))
    by_time.sort(key=lambda row: row[0])
    for history in rows.values():
        history.sort(key=lambda row: row[0])
    return rows, by_time


def _cash(conn, identities, start, end):
    return [
        (timestamp(row["created_at"]), identities.for_row(row["username"], row["customer_key"]), dict(row))
        for row in conn.execute(
            "SELECT r.*, o.customer_key FROM financial_cash_receipts r LEFT JOIN retention_cash_owners o "
            "ON r.source_type = o.source_type AND r.source_id = o.source_id "
            "WHERE julianday(r.created_at) >= julianday(?) AND julianday(r.created_at) < julianday(?)",
            ((start - timedelta(seconds=1)).isoformat(), (end + timedelta(seconds=1)).isoformat()),
        )
    ]


def _aggregate_finance(window, sales, sale_times, cash, cash_times, unit_cost):
    start, end = utc_stamp(window.start_time), utc_stamp(window.end_time)
    total = profit._new_bucket()
    buckets = defaultdict(profit._new_bucket)
    orders = defaultdict(list)
    for _, key, sale, purchase in sales[bisect_left(sale_times, start):bisect_left(sale_times, end)]:
        profit._add(buckets[key], sale)
        profit._add(total, sale)
        if purchase:
            orders[key].append(sale)
    for _, key, receipt in cash[bisect_left(cash_times, start):bisect_left(cash_times, end)]:
        profit._add_cash(buckets[key], receipt)
    figures = profit._figures(total, unit_cost)
    return (
        {key: _finance_values(bucket, orders[key], figures, unit_cost) for key, bucket in buckets.items()},
        {"revenue": figures["revenue"], "profit": figures["profit"]},
    )


def _finance_values(bucket, orders, total, unit_cost):
    figures = profit._figures(bucket, unit_cost)
    paid = sum(sale.gb for sale in orders)
    return {
        "gross_sales": figures["gross_sales"], "revenue": figures["revenue"], "cash_received": None,
        "cash_received_recorded": figures["cash_received_recorded"] or None,
        "credit": figures["receivable_sales"], "settlements": figures["settlement_collections"],
        "discounts": figures["gross_discounts"], "realized_price": figures["avg_price_per_gb"],
        "cost": figures["cost"], "profit": figures["profit"],
        "margin": figures["margin"] * 100 if figures["margin"] is not None else None,
        "revenue_share": _divide(100 * figures["revenue"], total["revenue"]),
        "profit_share": _divide(100 * figures["profit"], total["profit"]),
        "purchases": len(orders), "average_purchase": _divide(sum(sale.amount for sale in orders), len(orders)),
        "purchased_gb": paid, "gifted_gb": bucket["gb_free"], "supplied_gb": paid + bucket["gb_free"],
        "days_since_purchase": None,
    }


def _purchases(rows, stamps, end, days):
    before = utc_stamp(end)
    limit = bisect_left(stamps, before)
    if not limit:
        return None, None, []
    last = stamps[limit - 1]
    recent = [{"at": stamp, "amount": sale.amount, "gb": sale.gb, "method": sale.method}
              for stamp, sale in reversed(rows[max(0, limit - 8):limit])]
    return last, (before - last) / 86400 if days else None, recent


def report(selected_key=None, comparison_key=None, trend_months=12, now=None) -> dict:
    now = now or datetime.now(TEHRAN)
    selected, comparison, partial = comparison_windows(selected_key, comparison_key, now)
    today = now.astimezone(TEHRAN).date()
    keys = [selected.key]
    # Display length is a chart preference. Health and averages always see the same history.
    for _ in range(11):
        keys.append(profit.previous_key_of(keys[-1]))
    trend = [_full_window(key) for key in keys]
    full_history = [window for window in trend if window.end <= today]
    prior_key = profit.previous_key_of(selected.key)
    trend = [Window(window.key, window.start, min(window.end, today)) for window in trend]
    windows = list(dict.fromkeys([selected, comparison, *trend]))
    earliest = min(window.start for window in windows)
    latest = max(window.end_time for window in windows)
    finance_start = datetime.combine(earliest - timedelta(days=370), datetime.min.time(), TEHRAN)
    unit_cost = profit.credit_cost_per_gb()
    threshold = max(1, min(24, profit._amount_setting("retention_change_threshold") or 10))
    with closing(db._connect()) as conn, conn:
        conn.execute("BEGIN")
        identities = Identities(conn)
        first_sale = conn.execute(
            "SELECT created_at FROM sales WHERE julianday(created_at) IS NOT NULL "
            "ORDER BY julianday(created_at) LIMIT 1"
        ).fetchone()
        ledger_start = timestamp(first_sale[0]) if first_sale else None
        sales_by_key, sales = _sales(conn, identities, finance_start, latest)
        cash = sorted((row for row in _cash(conn, identities, finance_start, latest) if row[0] is not None),
                      key=lambda row: row[0])
        activity = {window: _aggregate_inventory(conn, window) for window in windows}
        legacy_balances = _legacy_balance_samples(conn, identities, [selected, comparison])
        started = conn.execute("SELECT min(first_at), max(sampled_at) FROM retention_polls").fetchone()
        recent_events = defaultdict(list)
        for row in conn.execute(
            "SELECT customer_key, kind, observed_at, source FROM retention_events "
            "WHERE observed_at < ? AND observed_at >= ? ORDER BY observed_at DESC",
            (utc_stamp(selected.end_time), utc_stamp(selected.end_time) - 90 * 86400),
        ):
            events = recent_events[row["customer_key"]]
            if len(events) < 8:
                events.append({"kind": row["kind"], "at": row["observed_at"], "source": row["source"]})

    sale_times, cash_times = [row[0] for row in sales], [row[0] for row in cash]
    finance = {window: _aggregate_finance(window, sales, sale_times, cash, cash_times, unit_cost)
               for window in windows}
    have_ledger = {window: bool(window.days and ledger_start is not None and ledger_start <= utc_stamp(window.start_time))
                   for window in windows}
    customers = []
    for key, identity in identities.rows.items():
        has_history = any(key in records for records, _ in finance.values()) or any(key in records for records in activity.values())
        if identity["archived"] and not has_history and not recent_events[key]:
            continue
        purchase_rows = [(stamp, sale) for stamp, sale, purchase in sales_by_key[key] if purchase]
        purchase_times = [stamp for stamp, _ in purchase_rows]
        computed = {}
        def values(window):
            if window in computed:
                return computed[window]
            finances, totals = finance[window]
            ops = activity[window].get(key, {})
            financial = finances.get(key)
            if financial is None and have_ledger[window]:
                financial = _finance_values(profit._new_bucket(), (), totals, unit_cost)
            vals = dict.fromkeys(METRICS)
            vals.update(financial or {})
            vals.update(ops.get("values", {}))
            last_purchase, since, purchases = _purchases(purchase_rows, purchase_times, window.end_time, window.days)
            vals["days_since_purchase"] = since
            vals["purchase_to_consumption"] = _divide(vals["purchased_gb"], vals["consumption_gb"])
            # Positive ledger transactions from partial months remain visible, but are not comparable.
            legacy_balance = (legacy_balances.get((window.end - DAY).isoformat(), {}).get(key)
                              if vals["balance_end"] is None and window.days else None)
            coverage = {**ops.get("coverage", {}), "ledger_complete": have_ledger[window],
                        "legacy_balance_gb": legacy_balance}
            computed[window] = vals, coverage, last_purchase, purchases
            return computed[window]

        current, current_coverage, last_purchase, purchases = values(selected)
        previous, previous_coverage, _, _ = values(comparison)
        changes = {}
        for metric in METRICS:
            same_ledger_coverage = current_coverage["ledger_complete"] and previous_coverage["ledger_complete"]
            comparable = (metric not in FINANCIAL and metric != "purchase_to_consumption") or same_ledger_coverage
            if (metric in ("created", "resets", "consumption_gb", "purchases") and not selected.days) or not comparable:
                changes[metric] = customer_health.change(None, None, threshold)
            else:
                changes[metric] = customer_health.change(current[metric], previous[metric], threshold)
        def trend_values(window):
            record, coverage, _, _ = values(window)
            return {metric: record[metric] if metric not in FINANCIAL or coverage["ledger_complete"] else None
                    for metric in TREND_METRICS}

        completed = {window.key: trend_values(window) for window in full_history}
        earlier = [period for key, period in completed.items() if key < prior_key]
        activity_values = current if current_coverage["ledger_complete"] else {**current, "purchases": None}
        health = customer_health.classify(
            activity_values, changes, list(completed.values()), earlier, completed.get(prior_key, {}), threshold,
        )
        last_activity = max(last_purchase or 0, recent_events[key][0]["at"] if recent_events[key] else 0,
                            *(row.get(key, {}).get("coverage", {}).get("last_activity") or 0 for window, row in activity.items()
                              if window.end <= selected.end), 0)
        averages = {}
        for metric in ("revenue", "profit"):
            totals = [period[metric] for key, period in completed.items()
                      if period[metric] is not None and key != selected.key]
            averages[metric] = mean(totals) if totals else None
        customers.append({
            **identity, "current": current, "comparison": previous, "changes": changes,
            "coverage": {"current": current_coverage, "comparison": previous_coverage},
            "health": health, "last_activity": last_activity or None, "last_purchase": last_purchase,
            "purchases": purchases, "events": recent_events[key], "averages": averages,
            "trend": [{"key": window.key, "values": trend_values(window)} for window in trend[:trend_months]],
        })

    classes = Counter(row["health"]["category"] for row in customers if not row["unresolved"])
    growing = {"growing", "strong_growth"}
    declining = {"declining", "significant_decline", "high_churn_risk", "potentially_inactive"}
    current_total, previous_total = finance[selected][1], finance[comparison][1]
    comparable_totals = have_ledger[selected] and have_ledger[comparison]
    return {
        "selected": selected.output(), "comparison": comparison.output(), "matched_days": partial,
        "threshold": threshold, "months": [window.output() for window in trend[:trend_months]],
        "coverage": {"ledger_since": ledger_start, "inventory_since": started[0], "last_read": started[1]},
        "summary": {
            "total": sum(not row["unresolved"] for row in customers), "classes": dict(classes),
            "growth_revenue": sum(max(0, row["changes"]["revenue"]["absolute"] or 0)
                                  for row in customers if row["health"]["category"] in growing) if comparable_totals else None,
            "decline_revenue": sum(min(0, row["changes"]["revenue"]["absolute"] or 0)
                                   for row in customers if row["health"]["category"] in declining) if comparable_totals else None,
            "revenue_change": current_total["revenue"] - previous_total["revenue"] if comparable_totals else None,
            "profit_change": current_total["profit"] - previous_total["profit"] if comparable_totals else None,
        },
        "customers": customers,
    }
