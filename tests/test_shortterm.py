"""RESEARCH short-term rules. Synthetic bars only. No network and no journal."""
import json
import os
import shutil
from datetime import date, timedelta

import pytest

from sakibdesk.backtest.data import Bar, History
from sakibdesk.backtest.intraday import (
    IntraBar,
    fetch_intraday,
    intraday_path,
    load_intraday_csv,
    write_intraday_csv,
)
from sakibdesk.backtest.shortterm import (
    BY_ID,
    SHORT_GRID,
    Trip,
    allocate_day,
    connors_signal,
    day_supported,
    donchian_break,
    grid_counts,
    ibs_signal,
    is_nr7,
    liquid_symbols,
    on_close,
    resolve_short,
    rsi,
    run_short_report,
    select_winner,
    session_trips,
    symbol_day_trips,
    three_down_signal,
    write_short_report,
    Bundle,
)
from sakibdesk.config import Config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HASH = "2df03f83726ac139"

_ARGV = [
    "backtest",
    "--start", "2021-01-04",
    "--end", "2026-01-02",
    "--output-dir", "reports\\short",
    "--strategies", "short",
    "--timeframe", "5Min",
    "--fractional",
    "--fetch",
]


def _bar(session, minute, price, high=None, low=None, volume=1000):
    high = price if high is None else high
    low = price if low is None else low
    return IntraBar(
        f"{session}T{minute:04d}", session, minute, price, max(high, price), min(low, price),
        price, volume)


def _cfg():
    return Config(ROOT)


def test_grid_is_fixed_and_separate_from_the_long_horizon_set():
    variants, families, swing = grid_counts()
    assert variants == 47
    assert families == 22
    assert swing == 24
    assert len(SHORT_GRID) == 47
    assert len(resolve_short("short")) == 47
    assert len(resolve_short("day")) == 23
    assert len(resolve_short("swing")) == 24
    assert [spec.id for spec in resolve_short("orb")] == ["orb_5", "orb_15", "orb_30"]
    assert BY_ID["connors_5"].param("trend") == 200
    assert BY_ID["oc_always"].day_trade is True
    assert BY_ID["on_spy"].day_trade is False
    assert not day_supported("orb", {"window": 5}, 15)
    names = liquid_symbols(_cfg())
    assert "SPY" in names and "MU" in names
    assert "6594" not in names
    assert _cfg().config_hash == HASH


def test_each_day_rule_signals_only_on_completed_bars():
    session = "2024-01-02"
    # Opening range is the 09:30 bar. The 09:35 close breaks it. Fill is 09:40.
    bars = [
        IntraBar("a", session, 0, 100, 101, 99, 100, 1000),
        IntraBar("b", session, 5, 100, 103, 100, 102, 1000),
        IntraBar("c", session, 10, 102, 104, 101, 103, 1000),
    ]
    trips = session_trips("orb", {"window": 5}, bars, 99, 5)
    assert len(trips) == 1
    assert trips[0].signal_minute == 5
    assert trips[0].entry_minute == 10
    assert trips[0].entry_raw == 102
    assert trips[0].exit_minute == 10
    mutated = list(bars)
    mutated[-1] = IntraBar("c", session, 10, 102, 104, 101, 50, 1000)
    again = session_trips("orb", {"window": 5}, mutated, 99, 5)
    assert again[0].signal_minute == 5
    assert again[0].entry_raw == 102
    # A second session does not inherit the position.
    nxt = [IntraBar("d", "2024-01-03", 0, 100, 100.2, 99.8, 100, 1000)]
    held = symbol_day_trips("orb", {"window": 5}, bars + nxt, 5, "SPY")
    assert [trip.session for trip in held] == ["2024-01-02"]

    state = {"bar_minutes": 5, "prior": 100}
    down = [
        IntraBar("g0", session, 0, 95, 96, 94, 95, 1000),
        IntraBar("g1", session, 5, 95, 95.5, 94, 94.5, 1000),
        IntraBar("g2", session, 10, 94.5, 95, 94, 94.2, 1000),
        IntraBar("g3", session, 15, 94, 94.5, 93, 93.5, 1000),
    ]
    action = "hold"
    for index, bar in enumerate(down):
        action, _score = on_close("gap_fade", state, bar, {"gap": 0.005}, down[:index + 1])
    assert action == "enter"
    state = {"bar_minutes": 5, "prior": 100, "closes": [10, 9, 8]}
    action, _score = on_close(
        "rsi2_day", state, IntraBar("r", session, 30, 8, 8, 7, 7, 10), {"level": 10},
        [IntraBar("r", session, 30, 8, 8, 7, 7, 10)])
    assert action == "enter"
    assert rsi([10, 9, 8], 2) == 0.0


def test_vwap_bollinger_and_cross_use_only_the_prefix():
    session = "2024-01-02"
    bars = []
    price = 100.0
    for minute in range(0, 120, 5):
        price = 100.0 if minute < 40 else 90.0
        bars.append(IntraBar(str(minute), session, minute, price, price + 0.2, price - 0.2, price, 100))
    state = {"bar_minutes": 5}
    saw = None
    for index, bar in enumerate(bars):
        action, _score = on_close("vwap_revert", state, bar, {"band": 0.005}, bars[:index + 1])
        if action == "enter":
            saw = index
            break
    assert saw is not None and bars[saw].minute >= 30
    prefix = bars[:saw + 1]
    state_a = {"bar_minutes": 5}
    state_b = {"bar_minutes": 5}
    for index, bar in enumerate(prefix):
        left, _s = on_close("vwap_revert", state_a, bar, {"band": 0.005}, prefix[:index + 1])
        right, _s = on_close("vwap_revert", state_b, bar, {"band": 0.005}, prefix[:index + 1])
        assert left == right
    flat = [IntraBar(str(i), session, i * 5, 50, 50.1, 49.9, 50, 100) for i in range(20)]
    crash = IntraBar("x", session, 100, 40, 40, 39, 39, 100)
    state = {"bar_minutes": 5}
    entered = False
    for index, bar in enumerate(flat + [crash]):
        seq = flat[:index + 1] if index < 20 else flat + [crash]
        action, _s = on_close("bb_revert", state, bar, {"mult": 2.0}, seq)
        entered = entered or action == "enter"
    assert entered
    prices = [100.0 - i * 0.3 for i in range(25)] + [92.0 + i * 1.5 for i in range(30)]
    climb = [
        IntraBar(str(i), session, (i * 5) % 390, price, price + 0.2, price - 0.2, price, 10)
        for i, price in enumerate(prices)
    ]
    state = {"bar_minutes": 5}
    crossed = False
    for index, bar in enumerate(climb):
        action, _s = on_close("ma_cross", state, bar, {"fast": 5, "slow": 20}, climb[:index + 1])
        crossed = crossed or action == "enter"
    assert crossed


def test_swing_signals_do_not_read_a_later_close():
    dip = [float(i) for i in range(20, 50)] + [48.0, 46.0]
    assert connors_signal(dip, 10, trend_n=20)
    # The signal is a function of the closes it is given. A later close is a new call.
    assert connors_signal(dip, 10, trend_n=20) == connors_signal(list(dip), 10, trend_n=20)
    soft = [float(i) for i in range(1, 60)] + [58.8, 58.6, 58.4]
    assert three_down_signal(soft, trend_n=20)
    assert not three_down_signal(soft[:-1], trend_n=20)
    highs = [10.0] * 20 + [11.0]
    closes = [10.0] * 20 + [10.5]
    assert donchian_break(highs, closes, 20)
    assert not donchian_break(highs[:-1], closes[:-1], 20)
    assert is_nr7([8, 8, 8, 8, 8, 8, 8], [1, 2, 3, 4, 5, 6, 7.5])
    closes = [float(i) for i in range(10, 30)]
    assert ibs_signal(10, 9, 9.1, closes + [29.0], 0.2, trend_n=5)


def test_costs_and_the_pattern_day_trader_limit():
    trip = Trip("SPY", "2024-01-02", 5, 10, 100.0, 20, 110.0, 1.0)
    plain = allocate_day([trip], ["2024-01-02"], 100000.0, False, 0.0, True, 1.0)
    costly = allocate_day([trip], ["2024-01-02"], 100000.0, False, 1.0, True, 1.0)
    assert plain["trades"] and costly["trades"]
    assert costly["trades"][0]["pnl"] < plain["trades"][0]["pnl"]
    assert costly["costs"]["total"] > 0
    sessions = [f"2024-01-{day:02d}" for day in range(2, 8)]
    trips = [
        Trip("SPY", day, 5, 10, 100.0, 30, 101.0, 1.0) for day in sessions
    ]
    limited = allocate_day(trips, sessions, 10000.0, True, 1.0, True, 1.0)
    assert len(limited["trades"]) == 4
    assert limited["pdt_skips"] == 2
    opened = [trade["session"] for trade in limited["trades"]]
    assert opened == [sessions[0], sessions[1], sessions[2], sessions[5]]
    rich = allocate_day(trips, sessions, 100000.0, True, 1.0, True, 1.0)
    assert rich["pdt_skips"] == 0
    assert len(rich["trades"]) == 6


def test_flat_by_close_and_walk_forward_selection(tmp_path):
    dates = []
    cursor = date(2024, 1, 2)
    while len(dates) < 40:
        if cursor.weekday() < 5:
            dates.append(cursor.isoformat())
        cursor += timedelta(days=1)
    daily = []
    price = 100.0
    for day in dates:
        daily.append(Bar(day, price, price + 1, price - 1, price + 0.4, 1000))
        price += 0.4
    intra = []
    for day in dates:
        intra.append(IntraBar(day + "A", day, 0, 100, 101, 99, 100, 1000))
        intra.append(IntraBar(day + "B", day, 5, 100, 104, 100, 103, 1000))
        intra.append(IntraBar(day + "C", day, 10, 103, 105, 102, 104, 1000))
    bundle = Bundle({"SPY": History(daily), "QQQ": History(daily)}, {"SPY": intra}, "5Min", ["SPY"])
    report = run_short_report(
        bundle, _cfg(), resolve_short("orb"), dates, [10000.0, 100000.0], fractional=True)
    assert report["label"] == "RESEARCH"
    assert report["config_hash"] == HASH
    family = next(block for block in report["selection"] if block["family"] == "orb")
    assert family["chosen"] == select_winner(family["candidates"])
    assert "oos" not in json.dumps(family["candidates"])
    for row in report["ranked_oos"]:
        assert row["id"] == family["chosen"] or row["family"] != "orb"
    path_json, path_md = write_short_report(str(tmp_path), report)
    assert os.path.basename(path_json) == "short_term_report.json"
    text = open(path_md, encoding="utf-8").read()
    assert "pattern-day-trader" in text
    assert "flat" in text.lower() or "Flat" in text or "session close" in text
    assert "Sakib" not in text


def test_intraday_cache_resumes(tmp_path):
    path = intraday_path(str(tmp_path), "5Min", "SPY")
    first = IntraBar("2024-01-02T14:30:00Z", "2024-01-02", 0, 100, 101, 99, 100.5, 10)
    # write_intraday_csv re-filters through bar_from_alpaca, so the timestamp must be a real one.
    write_intraday_csv(path, [first])
    seen = []

    class _Client:
        def stock_bars(self, symbols, start, end=None, timeframe="5Min", adjustment="split",
                       pace=0.0, sleep=None):
            seen.append(start)
            return {symbols[0]: [{
                "t": "2024-01-02T14:35:00Z", "o": 101, "h": 102, "l": 100.5, "c": 101.5, "v": 12,
            }]}

    written, empty = fetch_intraday(
        _Client(), ["SPY"], "2024-01-02", "2024-01-03", str(tmp_path), "5Min", pace=0,
        sleep=lambda _seconds: None)
    assert not empty
    assert seen and seen[0] > "2024-01-02T14:30:00Z"
    loaded = load_intraday_csv(path, 5)
    assert [bar.ts for bar in loaded] == ["2024-01-02T14:30:00Z", "2024-01-02T14:35:00Z"]
    assert written["SPY"] == 2


class _Bars:
    def __init__(self, key_id, secret, stock_feed, option_feed):
        self.calls = []

    def daily_bars(self, symbols, start, adjustment="split"):
        self.calls.append(("day", adjustment))
        symbol = symbols[0]
        if symbol not in ("SPY", "MU"):
            return {symbol: []}
        return {symbol: [{
            "t": "2024-06-03T05:00:00Z", "o": 100, "h": 101, "l": 99, "c": 100.5, "v": 1000,
        }, {
            "t": "2024-06-04T05:00:00Z", "o": 100.5, "h": 102, "l": 100, "c": 101, "v": 1000,
        }]}

    def stock_bars(self, symbols, start, end=None, timeframe="5Min", adjustment="split",
                   pace=0.0, sleep=None):
        self.calls.append(("intra", timeframe))
        symbol = symbols[0]
        if symbol not in ("SPY", "MU"):
            return {symbol: []}
        return {symbol: [
            {"t": "2024-06-03T13:30:00Z", "o": 100, "h": 101, "l": 99, "c": 100.4, "v": 10},
            {"t": "2024-06-03T13:35:00Z", "o": 100.4, "h": 102, "l": 100, "c": 101, "v": 10},
        ]}


def test_main_short_argv_matches_the_readme(monkeypatch, tmp_path, capsys):
    import desk
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    command = " ".join(_ARGV).replace("backtest ", "py desk.py backtest ", 1)
    assert command in readme
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sakibdesk.secrets_store.get", lambda name, root: {
        "ALPACA_PAPER_KEY_ID": "test-key-id",
        "ALPACA_PAPER_SECRET": "test-secret",
    }.get(name))
    monkeypatch.setattr("sakibdesk.alpaca.MarketData", _Bars)
    monkeypatch.setattr(
        "sakibdesk.alpaca.PaperReader",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no trading client")))
    monkeypatch.setattr(
        "sakibdesk.alpaca.PaperWriter",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no trading client")))
    journal = os.path.join(ROOT, "data", "journal.sqlite3")
    before = os.path.exists(journal)
    cache = os.path.join(ROOT, "data", "backtest_cache")
    try:
        code = desk.main(list(_ARGV))
    finally:
        if os.path.isdir(cache):
            shutil.rmtree(cache)
    out = capsys.readouterr().out
    assert code == 0, out
    body = json.loads((tmp_path / "reports\\short" / "short_term_report.json").read_text(encoding="utf-8"))
    text = (tmp_path / "reports\\short" / "short_term_report.md").read_text(encoding="utf-8")
    assert body["label"] == "RESEARCH"
    assert body["config_hash"] == HASH
    assert body["variants"] == 47
    assert body["families"] == 22
    assert body["timeframe"] == "5Min"
    assert body["fractional"] is True
    assert "Beat SPY" in text
    assert "pattern-day-trader" in text
    assert os.path.exists(journal) == before
    assert not list(tmp_path.rglob("*.sqlite*"))
