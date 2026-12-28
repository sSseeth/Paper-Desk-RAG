"""Industry momentum helpers. No network."""
import os

from sakibdesk.backtest.industries import (
    CURRENT_CADENCE,
    CURRENT_INDUSTRY,
    classify_sic,
    industry_labels,
    industry_panel,
    parse_industry_daily,
    parse_sic_ranges,
    recommend_industry,
    render_percent,
)
from sakibdesk.backtest.rotating import Rules, Variant, simulate, RankBook
from sakibdesk.config import Config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HASH = "2df03f83726ac139"

SIC = """
 37 Chips  Electronic Equipment
          3670-3679 Electronic components
 13 Drugs  Pharmaceutical Products
          2836-2836 Biological products
 35 Hardw  Computers
          3570-3579 Computer and office equipment
"""

DAILY = """
Created for the test.

  Average Value Weighted Returns -- Daily
,Chips,Drugs
20200102, 1.00, -99.99
20200103, -50.00, 2.00

  Average Equal Weighted Returns -- Daily
,Chips,Drugs
20200102, 3.00, 4.00
"""


def test_sic_map_and_hash():
    ranges = parse_sic_ranges(SIC)
    assert classify_sic(3674, ranges) == "Chips"
    assert classify_sic(2836, ranges) == "Drugs"
    assert classify_sic(3572, ranges) == "Hardw"
    assert industry_labels(SIC)["Chips"] == "Electronic Equipment"
    parsed = parse_industry_daily(DAILY)
    assert parsed["vw"][0][1] == {"Chips": 0.01}
    assert "Drugs" not in parsed["vw"][0][1]
    assert parsed["vw"][1][1]["Drugs"] == 0.02
    assert Config(ROOT).config_hash == HASH


def test_missing_industry_day_does_not_move_the_index():
    rows = [
        ("20200102", {"Chips": 0.10}),
        ("20200103", {}),
        ("20200106", {"Chips": -0.50}),
    ]
    panel = industry_panel(rows, [("20200102", 0.0), ("20200103", 0.0), ("20200106", 0.0)])
    assert panel.closes["Chips"][1] is None
    assert abs(panel.closes["Chips"][2] - 55.0) < 1e-9
    rules = Rules(watchlist_size=5, liquidity_window=1, min_price=0.01, min_dollar=0.0, sma_window=2)
    dates = [f"2020-01-{day:02d}" for day in range(2, 32)]
    from sakibdesk.backtest.rotating import Panel
    opens, closes, vols = {}, {}, {}
    for name, ret in (("Chips", 0.02), ("Food", 0.0)):
        level = 100.0
        o, c, v = [], [], []
        for _day in dates:
            o.append(level)
            level *= (1.0 + ret)
            c.append(level)
            v.append(1.0)
        opens[name], closes[name], vols[name] = o, c, v
    level = 100.0
    o, c, v = [], [], []
    for _day in dates:
        o.append(level)
        c.append(level)
        v.append(1.0)
    opens["SPY"], closes["SPY"], vols["SPY"] = o, c, v
    panel = Panel(dates, ["Chips", "Food"], opens, closes, vols)
    book = RankBook(panel, rules)
    spec = Variant("t", 1, 5, 0, "5", "none", "test")
    path = simulate(panel, spec, dates[10:], 100000.0, True, 1.0, 0.0, book, rules, "session")
    assert path["rebalances"][-1]["targets"] == ["Chips"]


def test_recommendation_weights_the_long_span_and_the_report_has_no_dollars():
    def row(variant, cadence, label, stock, ret):
        return {
            "variant": variant, "cadence": cadence, "cadence_label": label,
            "stock_variant": stock, "total_return": ret, "cagr": 0.1, "max_drawdown": 0.2,
        }
    current = row(CURRENT_INDUSTRY, CURRENT_CADENCE, "weekly", "rot_n3_lb12_1_none", 1.0)
    better = row("ind_n3_lb60_none", "monthly", "monthly", "rot_n3_lb60_none", 2.0)
    weak = row("ind_n3_lb60_none", "monthly", "monthly", "rot_n3_lb60_none", 0.5)
    change = recommend_industry([current, better], [current, better], "the 100-year industry span", "50-year")
    assert change["action"] == "change"
    assert change["variant"] == "rot_n3_lb60_none"
    stay = recommend_industry([current, better], [current, weak], "the 100-year industry span", "50-year")
    assert stay["action"] == "stay"
    assert "does not also lead" in stay["sentence"]
    text = render_percent({
        "recommendation_text": stay["sentence"],
        "decision_rule": "rule",
        "method": "method",
        "config_hash": HASH,
        "mapping_note": "SIC map.",
        "mapping": [{"symbol": "MU", "where": "watchlist", "sic": 3674, "industry": "Chips", "label": "Electronic Equipment"}],
        "industry": [],
        "stock": [],
    })
    assert "$" not in text
    assert "200 years" not in text
