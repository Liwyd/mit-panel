"""Explainable customer signals and metric comparisons."""

from __future__ import annotations

import math

OPERATIONS = ("created", "resets", "active", "consumption_gb")
SECONDARY = ("purchased_gb", "purchases", "revenue", "profit")
RISK_ORDER = {
    "insufficient": 0, "stable": 1, "newly_active": 1, "reactivated": 1,
    "growing": 1, "strong_growth": 1, "declining": 2, "significant_decline": 3,
    "potentially_inactive": 4, "high_churn_risk": 5,
}


def change(current: float | None, previous: float | None, threshold: float = 10) -> dict:
    if current is None or previous is None:
        return {"absolute": None, "percent": None, "severity": "missing"}
    delta = current - previous
    percent = None
    if previous < 0:
        severity = "absolute_only"
    elif previous == 0:
        severity = "new_activity" if current > 0 else "inactive" if current == 0 else "absolute_only"
    else:
        percent = delta * 100 / previous
        if percent <= -50:
            severity = "severe_decrease"
        elif percent <= -25:
            severity = "strong_decrease"
        elif percent >= 25:
            severity = "strong_increase"
        elif math.isclose(abs(percent), threshold, rel_tol=0, abs_tol=1e-9):
            severity = "stable"
        elif percent > threshold:
            severity = "increase"
        elif percent < -threshold:
            severity = "decrease"
        else:
            severity = "stable"
    return {"absolute": delta, "percent": percent, "severity": severity}


def _direction(changes: dict, key: str, threshold: float) -> int:
    percent = changes[key]["percent"]
    if percent is None or math.isclose(abs(percent), threshold, rel_tol=0, abs_tol=1e-9):
        return 0
    return (percent > threshold) - (percent < -threshold)


def _activity(values: dict) -> bool | None:
    metrics = [values.get(key) for key in ("created", "resets", "consumption_gb", "purchases")]
    if any(value is not None and value > 0 for value in metrics):
        return True
    if all(value == 0 for value in metrics):
        return False
    return None


def streak(history: list[dict], threshold: float) -> dict:
    """Count successive completed calendar month transitions across operational signals."""
    def direction(here, there):
        results = [_direction({key: change(here.get(key), there.get(key), threshold)}, key, threshold)
                   for key in OPERATIONS]
        return 1 if results.count(1) >= 2 and -1 not in results else -1 if results.count(-1) >= 2 and 1 not in results else 0

    directions = [direction(here, there) for here, there in zip(history, history[1:])]
    current = directions[0] if directions else 0
    length = next((index for index, value in enumerate(directions) if value != current), len(directions))
    return {"growing": length if current == 1 else 0, "declining": length if current == -1 else 0}


def classify(current: dict, differences: dict, history: list[dict], earlier: list[dict],
             prior_month: dict, threshold: float) -> dict:
    down = [key for key in OPERATIONS if _direction(differences, key, threshold) < 0]
    up = [key for key in OPERATIONS if _direction(differences, key, threshold) > 0]
    covered = sum(differences[key]["absolute"] is not None for key in OPERATIONS)
    finance_down = [key for key in SECONDARY if _direction(differences, key, threshold) < 0]
    finance_up = [key for key in SECONDARY if _direction(differences, key, threshold) > 0]
    trend = streak(history, threshold)
    recent, prior = _activity(current), _activity(prior_month)
    earlier_activity = [_activity(period) for period in earlier]
    flags = []
    evidence = list(dict.fromkeys([*down, *up, *finance_down, *finance_up]))
    # The metric list is sent with the individual changes for explainability.
    def add_flag(code, *keys):
        flags.append(code)
        evidence.extend(key for key in keys if key not in evidence)

    def has_change(key, direction):
        return _direction(differences, key, threshold) == direction

    def covers(key):
        return differences[key]["absolute"] is not None

    consumption_steady = covers("consumption_gb") and "consumption_gb" not in down
    active_steady = covers("active") and "active" not in down
    balance_days = current.get("balance_days")
    if "purchased_gb" in finance_down and consumption_steady and active_steady and balance_days is not None and balance_days >= 14:
        add_flag("existing_balance", "purchased_gb", "consumption_gb", "active", "balance_days")
    if "consumption_gb" in up and (has_change("balance_end", -1) or (balance_days is not None and balance_days <= 14)):
        add_flag("buying_opportunity", "consumption_gb", "balance_end", "balance_days")
    if "profit" in finance_down and covers("revenue") and (
        "revenue" not in finance_down or "purchased_gb" in finance_up
    ):
        add_flag("profitability", "profit", "revenue", "realized_price", "discounts", "cost")
    if "created" in down and "resets" in up and consumption_steady and active_steady:
        add_flag("slower_acquisition", "created", "resets", "consumption_gb", "active")
    if all((key in up if key == "consumption_gb" else has_change(key, 1))
           for key in ("consumption_gb", "credit", "receivables")) and has_change("settlements", -1):
        add_flag("collection_risk", "consumption_gb", "credit", "receivables", "settlements")
    if "consumption_gb" in down and covers("purchased_gb") and "purchased_gb" not in finance_down:
        add_flag("consumption_leading", "consumption_gb", "purchased_gb")
    if "created" in down and consumption_steady:
        add_flag("creation_leading", "created", "consumption_gb")
    severe = sum(differences[key]["severity"] == "severe_decrease" for key in down)
    if severe >= 2:
        add_flag("sudden_drop", *down)

    if recent is False and prior is True and covered == len(OPERATIONS) and any(value is True for value in earlier_activity):
        category = "potentially_inactive"
        add_flag("observed_inactivity", "created", "resets", "consumption_gb", "purchases")
    elif len(down) >= 3 and not up and ((severe >= 1 and len(finance_down) >= 2) or trend["declining"] >= 2):
        category = "high_churn_risk"
    elif recent is True and prior is False and any(value is True for value in earlier_activity):
        category = "reactivated"
        add_flag("resumed_activity", *(key for key in (*OPERATIONS, "purchases") if (current.get(key) or 0) > 0))
    elif recent is True and prior is False and earlier_activity and all(value is False for value in earlier_activity):
        category = "newly_active"
        add_flag("first_observed_activity", *(key for key in (*OPERATIONS, "purchases") if (current.get(key) or 0) > 0))
    elif len(up) >= 3 and not down and len(finance_up) >= 2:
        category = "strong_growth"
    elif len(up) >= 2 and len(up) > len(down):
        category = "growing"
    elif len(down) >= 3 and len(down) > len(up):
        category = "significant_decline"
    elif len(down) >= 2 and len(down) > len(up):
        category = "declining"
    elif covered < 2:
        category = "insufficient"
    else:
        category = "stable"
    if not evidence:
        evidence = [key for key in OPERATIONS if differences[key]["absolute"] is not None]
    confidence = "high" if covered == 4 and trend["declining"] >= 2 else "medium" if covered >= 3 else "low"
    return {
        "category": category, "priority": RISK_ORDER[category],
        "confidence": confidence, "operational_pairs": covered,
        "evidence": evidence, "signals": flags, "streak": trend,
    }
