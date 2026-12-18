import asyncio
from datetime import datetime

import pytest
from fastapi import HTTPException

from backend.api.superadmin import routers
from backend.bot import profit
from backend.bot.sales import TEHRAN
from backend.schema._input import SettingsInput


@pytest.fixture
def settings(monkeypatch):
    values = {
        "cost_per_gb": 1000,
        "cost_per_gb_history": [
            {"start_date": "2020-01-01", "cost_per_gb": 2000},
            {"start_date": "2099-01-01", "cost_per_gb": 9000},
        ],
    }

    def update(patch):
        values.update(patch)
        return dict(values)

    monkeypatch.setattr(profit.settings_store, "get_settings", lambda: dict(values))
    monkeypatch.setattr(routers, "get_settings", lambda: dict(values))
    monkeypatch.setattr(routers, "update_settings", update)
    return values


def test_legacy_settings_show_current_price_and_record_changes(settings):
    response = asyncio.run(routers.get_panel_settings({}))
    assert response.data["cost_per_gb"] == 2000
    response = asyncio.run(routers.update_panel_settings(SettingsInput(cost_per_gb=3000), {}))
    assert response.data["cost_per_gb"] == 3000
    assert settings["cost_per_gb"] == 1000
    today = datetime.now(TEHRAN).date().isoformat()
    assert settings["cost_per_gb_history"] == [
        {"start_date": "2020-01-01", "cost_per_gb": 2000},
        {"start_date": today, "cost_per_gb": 3000},
        {"start_date": "2099-01-01", "cost_per_gb": 9000},
    ]
    asyncio.run(routers.update_panel_settings(SettingsInput(cost_per_gb=4000), {}))
    assert len(settings["cost_per_gb_history"]) == 3
    assert profit.cost_per_gb() == 4000


def test_history_routes_sort_validate_and_preserve_baseline(settings):
    payload = routers.ProfitCostHistory(history=[
        {"start_date": "2027-01-01", "cost_per_gb": 3500},
        {"start_date": "2026-01-01", "cost_per_gb": 2500},
    ])
    response = asyncio.run(routers.put_profit_cost_history(payload, {}))
    assert response.data["baseline_cost_per_gb"] == 1000
    assert [entry["start_date"] for entry in response.data["history"]] == [
        "2026-01-01", "2027-01-01",
    ]
    assert asyncio.run(routers.get_profit_cost_history({})).data == response.data
    duplicate = routers.ProfitCostHistory(history=[
        {"start_date": "2026-01-01", "cost_per_gb": 1},
        {"start_date": "2026-01-01", "cost_per_gb": 2},
    ])
    with pytest.raises(HTTPException) as exc:
        asyncio.run(routers.put_profit_cost_history(duplicate, {}))
    assert exc.value.status_code == 422
    assert len(profit.cost_history()) == 2


def test_legacy_manual_cost_changes_preserve_prior_months(settings):
    settings["fixed_monthly_cost"] = 100
    current = profit.current_month_key()
    previous = profit.previous_key_of(current)
    response = asyncio.run(routers.update_panel_settings(SettingsInput(fixed_monthly_cost=250), {}))
    assert response.data["fixed_monthly_cost"] == 250
    assert settings["fixed_monthly_cost"] == 100
    assert profit.fixed_monthly_cost(previous) == 100
    assert profit.fixed_monthly_cost(current) == 250
    asyncio.run(routers.update_panel_settings(SettingsInput(fixed_monthly_cost=300), {}))
    assert profit.fixed_cost_history() == [{"start_month": current, "amount": 300}]
