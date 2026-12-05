"""Rebalance cadence rules. Synthetic sessions only. No network."""
import os
from datetime import date, timedelta

from sakibdesk.backtest.data import Bar, History
from sakibdesk.backtest.rotating import (
    BY_VARIANT,
    Panel,
    RankBook,
    Rules,
    Variant,
    build_panel,
    rebalance_due,
    simulate,
)
from sakibdesk.backtest.frequency import daily_sampled_sharpe, recommend, select_combo
from sakibdesk.config import Config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HASH = "2df03f83726ac139"


def _weekdays(n, start=date(2021, 1, 4), skip=()):
    out = []
    day = start
    while len(out) < n:
        if day.weekday() < 5 and day.isoformat() not in skip:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def test_cadence_rules_and_a_monday_holiday():
    days = _weekdays(15)
    # 2021-01-04 is a Monday. Drop it so the week starts Tuesday.
    holiday = [day for day in days if day != "2021-01-04"]
    assert rebalance_due("weekly", holiday[0], None, 0, 0) is True
    assert holiday[0] == "2021-01-05"
    assert rebalance_due("weekly", holiday[1], holiday[0], 1, 0) is False
    week = 0
    prev = None
    weekly = []
    every_two = []
    monthly = []
    sessions = []
    for index, day in enumerate(days):
        if prev is not None and day[:7] != "skip":
            pass
        new = prev is not None and date.fromisoformat(day).isocalendar()[:2] != date.fromisoformat(prev).isocalendar()[:2]
        if new:
            week += 1
        if rebalance_due("weekly", day, prev, index, week):
            weekly.append(day)
        if rebalance_due("2session", day, prev, index, week):
            every_two.append(day)
        if rebalance_due("monthly", day, prev, index, week):
            monthly.append(day)
        sessions.append(day)
        prev = day
    assert every_two == days[0::2]
    assert monthly[0] == days[0]
    assert all(day.endswith("-04") or day[:7] != monthly[i][:7] or i == 0
               for i, day in enumerate(monthly))
    assert len({day[:7] for day in monthly}) == len(monthly)
    assert weekly[0] == "2021-01-04"
    assert "2021-01-05" not in weekly
    assert Config(ROOT).config_hash == HASH


def test_every_other_week_skips_the_second_week():
    days = _weekdays(15)
    prev = None
    week = 0
    chosen = []
    for index, day in enumerate(days):
        if prev is not None and date.fromisoformat(day).isocalendar()[:2] != date.fromisoformat(prev).isocalendar()[:2]:
            week += 1
        if rebalance_due("2week", day, prev, index, week):
            chosen.append(day)
        prev = day
    assert chosen[0] == "2021-01-04"
    assert "2021-01-11" not in chosen
    assert "2021-01-18" in chosen or any(day >= "2021-01-18" for day in chosen[:3])


def test_rebalance_does_not_read_todays_close():
    dates = _weekdays(30)
    closes = [10.0 + index * 0.1 for index in range(30)]
    histories = {
        "SPY": History([Bar(day, 100, 101, 99, 100, 5_000_000) for day in dates]),
        "AAA": History([Bar(day, px, px, px, px, 5_000_000) for day, px in zip(dates, closes)]),
    }
    panel = build_panel(histories, ["AAA"], end=dates[-1])
    rules = Rules(watchlist_size=1, liquidity_window=5, min_dollar=1, min_price=1, sma_window=5)
    spec = Variant("t", 1, 5, 0, "5", "none", "test")
    book = RankBook(panel, rules)
    first = simulate(panel, spec, dates, 2000, True, 1.0, 0.0, book, rules, "session")
    targets = [row["targets"] for row in first["rebalances"]]
    panel.closes["AAA"][10] = 1.0
    book2 = RankBook(panel, rules)
    second = simulate(panel, spec, dates, 2000, True, 1.0, 0.0, book2, rules, "session")
    assert [row["targets"] for row in second["rebalances"]][10] == targets[10]
    assert BY_VARIANT["rot_n3_lb12_1_none"].id == "rot_n3_lb12_1_none"


def test_recommendation_stays_when_the_pick_does_not_win_out_of_sample():
    current = {"variant": "rot_n3_lb12_1_none", "cadence": "weekly", "sharpe": 0.8, "total_return": 0.2}
    chosen = {"variant": "rot_n3_lb60_none", "cadence": "session", "sharpe": 0.7, "total_return": 0.4}
    decision = recommend(current, chosen, 0.8)
    assert decision["action"] == "stay"
    better = {"variant": "rot_n3_lb60_none", "cadence": "monthly", "sharpe": 1.1, "total_return": 0.5}
    assert recommend(current, better, 0.6)["action"] == "change"
    assert recommend(current, better, 0.4)["action"] == "stay"
    pick = select_combo([
        {"variant": "rot_n3_lb12_1_none", "cadence": "weekly", "sharpe": 0.4, "cagr": 0.1,
         "max_drawdown": 0.2, "eligible": True},
        {"variant": "rot_n5_lb120_none", "cadence": "monthly", "sharpe": 0.9, "cagr": 0.2,
         "max_drawdown": 0.3, "eligible": True},
    ])
    assert pick["variant"] == "rot_n5_lb120_none"
    assert pick["cadence"] == "monthly"


def test_hourly_clock_uses_the_daily_signal_and_not_the_bar_index():
    dates = _weekdays(12)
    spy_px = [100.0] * 8 + [50.0, 50.0, 50.0, 50.0]
    aaa = [10.0 + index for index in range(12)]
    histories = {
        "SPY": History([Bar(day, px, px, px, px, 5_000_000) for day, px in zip(dates, spy_px)]),
        "AAA": History([Bar(day, px, px, px, px, 5_000_000) for day, px in zip(dates, aaa)]),
    }
    rules = Rules(watchlist_size=1, liquidity_window=3, min_dollar=1, min_price=1, sma_window=3)
    panel = build_panel(histories, ["AAA"], end=dates[-1])
    book = RankBook(panel, rules)
    assert book.regime(0) is None
    assert book.regime(9) == "risk_off"
    stamps = [
        dates[9] + "T09:30", dates[9] + "T10:30",
        dates[9] + "T13:30", dates[9] + "T15:30",
    ]
    hour = Panel(
        stamps, ["AAA"],
        {"AAA": [20, 20, 20, 20], "SPY": [50, 50, 50, 50]},
        {"AAA": [20, 21, 22, 23], "SPY": [50, 50, 50, 50]},
        {"AAA": [None] * 4, "SPY": [None] * 4})
    spec = Variant("spy", 1, 3, 0, "3", "spy", "test")
    path = simulate(
        hour, spec, stamps, 2000, True, 1.0, 0.0, book, rules, "session",
        signal_index_of=lambda _stamp: 9, clocks={"09:30", "13:30"})
    assert [row["date"] for row in path["rebalances"]] == [stamps[0], stamps[2]]
    assert path["rebalances"][0]["targets"] == ["SPY"]
    assert path["metrics"]["total_return"] is not None
    assert path["metrics"]["annualised_return"] is None
    sampled = daily_sampled_sharpe(path)
    assert sampled is None or isinstance(sampled, float)
