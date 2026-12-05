"""Point-in-time membership and delisting exits. No network."""
import os

from sakibdesk.backtest.data import Bar, History
from sakibdesk.backtest.pit import (
    _exit_price,
    is_bankrupt,
    members_on,
    membership_events,
    spells_of,
    recommend_pit,
)
from sakibdesk.backtest.rotating import Panel, RankBook, Rules, Variant, build_panel, simulate
from sakibdesk.config import Config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_membership_spells_and_bankruptcy_exit():
    events = membership_events([
        ("2020-01-02", ("AAA", "BBB", "QQQQQ")),
        ("2020-01-06", ("AAA",)),
    ], extensions=())
    assert members_on(events, "2020-01-05") == {"AAA", "BBB", "QQQQQ"}
    assert members_on(events, "2020-01-06") == {"AAA"}
    assert spells_of(events)["BBB"] == [("2020-01-02", "2020-01-06")]
    assert is_bankrupt("QQQQQ") is True
    assert is_bankrupt("Q") is False
    assert _exit_price("last", 10.0, True) == 0.0
    assert _exit_price("last", 10.0, False) == 10.0
    assert abs(_exit_price("shumway", 10.0, False) - 7.0) < 1e-9
    assert _exit_price("wipe", 10.0, False) == 0.0
    assert _exit_price("last", None, False) == 0.0
    assert Config(ROOT).config_hash == "2df03f83726ac139"


def test_forced_delisting_wipes_a_held_name():
    dates = ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08"]
    def hist(px):
        return History([Bar(day, px, px, px, px, 1_000_000) for day in dates])
    panel = build_panel({"SPY": hist(100), "AAA": hist(10)}, ["AAA"], end=dates[-1])
    rules = Rules(watchlist_size=1, liquidity_window=1, min_price=1, min_dollar=1, sma_window=1)
    book = RankBook(panel, rules)
    spec = Variant("t", 1, 1, 0, "1", "none", "test")
    path = simulate(
        panel, spec, dates, 1000.0, True, 1.0, 0.0, book, rules, "session",
        forced_exits={"2020-01-08": (("AAA", 0.0),)},
        blocked=lambda day: {"AAA"} if day >= "2020-01-08" else set())
    exits = [trade for trade in path["trades"] if trade.get("side") == "delist" or trade.get("exit") == 0.0]
    assert exits
    assert path["metrics"]["total_return"] < 0


def test_recommendation_needs_the_ten_year_span():
    def row(variant, cadence, ret):
        return {"variant": variant, "cadence": cadence, "cost": "no_fee", "total_return": ret, "max_drawdown": 0.2}
    current = row("rot_n3_lb12_1_none", "weekly", 1.0)
    better = row("rot_n3_lb60_none", "monthly", 2.0)
    weak = row("rot_n3_lb60_none", "monthly", 0.4)
    assert recommend_pit([current, better], [current, better])["action"] == "change"
    assert recommend_pit([current, better], [current, weak])["action"] == "stay"
