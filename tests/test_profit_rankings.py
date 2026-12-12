"""Largest panels (paid GB) and revenue share are separate, independent rankings."""

import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.bot import profit
from backend.bot.sales import TEHRAN

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=TEHRAN)
AT = datetime(2026, 11, 23, 8, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]
PROFIT_UI = ROOT / "frontend" / "src" / "pages" / "profit"


def add(ledger, username, method, amount, gb=0.0, revenue_class="legacy_unknown"):
    with ledger._connect() as conn:
        conn.execute(
            "INSERT INTO sales (telegram_id, username, gb, amount, method, created_at, revenue_class) "
            "VALUES (1, ?, ?, ?, ?, ?, ?)",
            (username, gb, amount, method, AT.isoformat(), revenue_class),
        )


@pytest.fixture()
def azar(ledger, monkeypatch):
    monkeypatch.setattr(profit.settings_store, "get_settings", lambda: {
        "cost_per_gb": 1000, "traffic_multiplier": 1,
        "fixed_monthly_cost": 0, "monthly_revenue_target": 0,
    })
    # hosein: 7,000 paid GB for 14M (a credit sale plus a paid invoice).
    add(ledger, "hosein", "weekly", 10_000_000, gb=5000)
    add(ledger, "hosein", "invoice", 4_000_000, gb=2000)
    # sorena: 5,000 paid GB for 12M, 1,300 GB of gift on top, and 329k of upkeep.
    for _ in range(5):
        add(ledger, "sorena", "bf_card", 2_400_000, gb=1000)
        add(ledger, "sorena", "grant", 0, gb=260)
    add(ledger, "sorena", "invoice", 329_000, revenue_class="service")
    # vip: little traffic at a high price, so the most revenue; plus a big gift.
    add(ledger, "vip", "card", 14_400_000, gb=4000)
    add(ledger, "vip", "grant", 0, gb=6000)
    # cheap: lots of traffic at a low price, so the second most GB, the least revenue.
    add(ledger, "cheap", "card", 10_800_000, gb=6000)
    return profit.overview(3, now=NOW)["selected"]


def order(rows, metric):
    ranked = [r for r in rows if r["username"] != profit.NO_ADMIN and r[metric] != 0]
    return [r["username"] for r in sorted(ranked, key=lambda r: (-r[metric], r["username"]))]


def test_paid_gb_gift_and_revenue_are_reported_apart(azar):
    rows = {r["username"]: r for r in azar["per_admin"]}
    assert (rows["hosein"]["gb_sold"], rows["hosein"]["revenue"]) == (7000, 14_000_000)
    # The gift is cost, not size: sorena stays at 5,000 paid GB, 1,300 free.
    assert (rows["sorena"]["gb_sold"], rows["sorena"]["gb_free"]) == (5000, 1300)
    assert rows["sorena"]["revenue"] == 12_329_000 and rows["sorena"]["service_revenue"] == 329_000
    assert (rows["vip"]["gb_sold"], rows["vip"]["gb_free"]) == (4000, 6000)


def test_gb_ranking_and_revenue_ranking_differ_and_neither_follows_profit(azar):
    rows = azar["per_admin"]
    assert order(rows, "gb_sold") == ["hosein", "cheap", "sorena", "vip"]
    assert order(rows, "revenue") == ["vip", "hosein", "sorena", "cheap"]
    assert order(rows, "profit") == ["hosein", "sorena", "cheap", "vip"]
    assert order(rows, "gb_sold") != order(rows, "revenue")


def test_revenue_share_is_ranked_by_revenue_not_by_gb(azar):
    # The largest panel by paid GB is hosein; the biggest revenue share is vip's.
    concentration = azar["concentration"]
    assert concentration["top1_username"] == "vip"
    assert concentration["top1_share"] == pytest.approx(14_400_000 / azar["revenue"])
    top4 = 14_400_000 + 14_000_000 + 12_329_000 + 10_800_000
    assert concentration["top5_share"] == pytest.approx(top4 / azar["revenue"])
    assert order(azar["per_admin"], "gb_sold")[0] == "hosein"


def _node_can_run_typescript():
    node = shutil.which("node")
    if not node:
        return None
    probe = subprocess.run(
        [node, "--input-type=module", "-e",
         f"import {{ rankPanels }} from {(PROFIT_UI / 'panelRanking.ts').as_uri()!r}; "
         "console.log(typeof rankPanels)"],
        capture_output=True, text=True, timeout=30,
    )
    return node if probe.returncode == 0 and probe.stdout.strip() == "function" else None


def test_the_page_ranking_logic_ranks_each_metric_on_its_own(azar):
    node = _node_can_run_typescript()
    if node is None:
        pytest.skip("needs a Node that runs TypeScript files directly (22.18 or newer)")
    rows = [
        {k: r[k] for k in ("username", "gb_sold", "revenue", "profit")} for r in azar["per_admin"]
    ]
    script = (
        f"import {{ rankPanels, DEFAULT_PANEL_RANKING_METRIC }} from {(PROFIT_UI / 'panelRanking.ts').as_uri()!r}; "
        f"const rows = {json.dumps(rows)}; "
        "const names = (metric, limit) => rankPanels(rows, metric, limit).map((r) => r.username); "
        "console.log(JSON.stringify({ default: DEFAULT_PANEL_RANKING_METRIC, "
        "gb_sold: names('gb_sold'), revenue: names('revenue'), profit: names('profit'), "
        "top2: names('gb_sold', 2) }))"
    )
    result = subprocess.run(
        [node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    ranked = json.loads(result.stdout)
    assert ranked["default"] == "gb_sold"
    assert ranked["gb_sold"] == ["hosein", "cheap", "sorena", "vip"]
    assert ranked["revenue"] == ["vip", "hosein", "sorena", "cheap"]
    assert ranked["profit"] == ["hosein", "sorena", "cheap", "vip"]
    assert ranked["top2"] == ["hosein", "cheap"]


def test_the_rankings_card_opens_on_paid_gb_and_revenue_share_is_labelled():
    sections = (PROFIT_UI / "Sections.tsx").read_text(encoding="utf-8")
    assert "useState<PanelRankingMetric>(DEFAULT_PANEL_RANKING_METRIC)" in sections
    # The concentration block says "revenue share" and is never a "largest panels" title.
    assert "سهم درآمد" in sections
    concentration = sections[
        sections.index("export function CustomersCard"):sections.index("export function ReceivablesCard")
    ]
    assert "بزرگ‌ترین پنل" not in concentration
    assert "بیشترین حجم" not in concentration
