"""RESEARCH rotating-watchlist rules. Synthetic bars only. No network and no journal."""
import json
import os
from datetime import date, timedelta

import pytest

from sakibdesk.backtest.candidates import GRID, formation_return, resolve_strategies
from sakibdesk.backtest.data import Bar, History, cache_path, write_csv
from sakibdesk.backtest.rotating import (
    ROTATING_GRID,
    Panel,
    RankBook,
    Rules,
    Variant,
    build_panel,
    fetch_split_daily,
    holdings_for,
    is_rotating_request,
    load_universe,
    passes_liquidity,
    regime_state,
    research_universe,
    rotation_diff,
    score_at,
    simulate,
)
from sakibdesk.backtest.shortterm import SHORT_GRID, trailing_return
from sakibdesk.config import Config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HASH = "2df03f83726ac139"
COMMAND = (
    "py desk.py backtest --start 2021-01-04 --end 2026-12-03 "
    "--output-dir reports\\rotating --strategies rotating --fractional --fetch"
)


def _weekdays(n, start=date(2021, 1, 4)):
    out = []
    day = start
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def test_grid_is_fixed_and_separate():
    assert len(ROTATING_GRID) == 36
    ids = [spec.id for spec in ROTATING_GRID]
    assert len(set(ids)) == 36
    assert "rot_n5_lb20_none" in ids
    assert "rot_n3_lb120_cash" in ids
    assert "rot_n10_lb12_1_spy" in ids
    assert all(not spec.id.startswith("rot_") for spec in GRID)
    assert all(not spec.id.startswith("rot_") for spec in SHORT_GRID)
    with pytest.raises(ValueError):
        resolve_strategies("rotating")
    assert is_rotating_request("rotating") is True
    assert is_rotating_request(None) is False
    assert is_rotating_request("all") is False
    with pytest.raises(ValueError):
        is_rotating_request("rotating,short")


def test_universe_file_adds_desk_names_and_skips_non_us():
    doc = load_universe(ROOT)
    assert doc["retrieved"] == "2026-12-03"
    assert doc["source_url"].startswith("https://en.wikipedia.org/")
    assert len(doc["symbols"]) == 503
    assert "BRK.B" in doc["symbols"]
    assert "BF.B" in doc["symbols"]
    cfg = Config(ROOT)
    symbols, extras = research_universe(cfg, doc)
    us = [row["symbol"] for row in cfg.watchlist["names"]
          if row.get("market") == "US" and row.get("stock_eligible")]
    non_us = [row["symbol"] for row in cfg.watchlist["names"] if row["symbol"] not in us]
    assert set(extras) == {symbol for symbol in us if symbol not in doc["symbols"]}
    assert all(symbol in symbols for symbol in us)
    assert all(symbol not in symbols for symbol in non_us)
    assert "6594" not in symbols
    assert "SPY" in symbols and "QQQ" in symbols and "RSP" in symbols
    assert cfg.config_hash == HASH


def test_rotation_drops_the_weakest_and_adds_the_newcomer():
    watch, dropped, added = rotation_diff(
        ["AAA", "WEAK"], ["NEW", "AAA", "WEAK"], 2)
    assert watch == ["NEW", "AAA"]
    assert dropped == ["WEAK"]
    assert added == ["NEW"]
    same, dropped, added = rotation_diff(["NEW", "AAA"], ["NEW", "AAA", "WEAK"], 2)
    assert same == ["NEW", "AAA"]
    assert dropped == []
    assert added == []


def test_score_ignores_the_rebalance_close_and_the_future():
    closes = [10.0, 11.0, 12.0, 13.0, 14.0, 100.0]
    original = score_at(closes, 5, 3, 0)
    crashed = list(closes)
    crashed[5] = 1.0
    assert score_at(crashed, 5, 3, 0) == original
    assert original == trailing_return(closes[:5], 3)
    changed = list(closes)
    changed[4] = 20.0
    assert score_at(changed, 5, 3, 0) != original
    series = [float(value) for value in range(1, 300)]
    assert score_at(series, 280, 252, 21) == formation_return(series[:280], 252, 21)
    missing = list(series)
    missing[280 - 21] = None
    assert score_at(missing, 280, 252, 21) is None


def test_liquidity_uses_only_prior_price_and_volume():
    rules = Rules(liquidity_window=20, min_price=5, min_dollar=20_000_000)
    high = [20_000_000.0] * 20
    assert passes_liquidity([10.0] * 20 + [1.0], high + [0.0], 20, rules) is True
    assert passes_liquidity([4.99] * 20 + [100.0], high + [10.0 ** 12], 20, rules) is False
    assert passes_liquidity([10.0] * 20 + [100.0], [1_000_000.0] * 20 + [10.0 ** 12], 20, rules) is False
    assert passes_liquidity([10.0] * 19, [20_000_000.0] * 19, 19, rules) is False
    assert passes_liquidity([5.0] * 20, [20_000_000.0] * 20, 20, rules) is True


def test_regime_filter_holds_cash_or_spy_only_below_the_average():
    closes = [100.0] * 200
    assert regime_state(closes, 200) == "risk_on"
    below = list(closes)
    below[-1] = 99.0
    assert regime_state(below, 200) == "risk_off"
    # The rebalance session's close is not part of the decision.
    longer = below + [1.0]
    assert regime_state(longer, 200) == "risk_off"
    recovered = list(longer)
    recovered[199] = 100.0
    assert regime_state(recovered, 200) == "risk_on"
    assert regime_state(closes[:100], 100) is None
    ranked = ["A", "B", "C"]
    assert holdings_for(ranked, 2, "none", "risk_off") == ["A", "B"]
    assert holdings_for(ranked, 2, "cash", "risk_off") == []
    assert holdings_for(ranked, 2, "spy", "risk_off") == ["SPY"]
    assert holdings_for(ranked, 2, "cash", "risk_on") == ["A", "B"]
    assert holdings_for(ranked, 2, "spy", None) == ["A", "B"]
    assert holdings_for(ranked, 2, "cash", None) == ["A", "B"]


def _book_panel():
    dates = _weekdays(25)
    weak = [10.0] * 25
    keep = [10.0] * 25
    new = [10.0] * 25
    weak[14] = 12.0
    keep[14] = 11.0
    new[14] = 10.5
    new[19] = 20.0
    keep[19] = 11.0
    weak[19] = 10.0
    new[20] = 1.0
    opens = {
        "WEAK": list(weak), "KEEP": list(keep), "NEW": list(new), "SPY": [100.0] * 25,
    }
    opens["NEW"][20] = 20.0
    closes = {
        "WEAK": weak, "KEEP": keep, "NEW": new, "SPY": [100.0] * 25,
    }
    dvols = {symbol: [30_000_000.0] * 25 for symbol in ("WEAK", "KEEP", "NEW", "SPY")}
    panel = Panel(dates, ["WEAK", "KEEP", "NEW"], opens, closes, dvols)
    rules = Rules(watchlist_size=2, liquidity_window=5, min_dollar=1, min_price=5, sma_window=200)
    return dates, panel, rules


def test_rebalance_swaps_the_book_without_reading_today():
    dates, panel, rules = _book_panel()
    book = RankBook(panel, rules)
    first = [symbol for _value, symbol in book.ranked(1, 0, 15)]
    second = [symbol for _value, symbol in book.ranked(1, 0, 20)]
    _watch, dropped, added = rotation_diff(first[:2], second, 2)
    assert first[:2] == ["WEAK", "KEEP"]
    assert second[:2] == ["NEW", "KEEP"]
    assert dropped == ["WEAK"]
    assert added == ["NEW"]
    # A crash on the rebalance close does not change the rank.
    panel.closes["NEW"][20] = 999.0
    again = [symbol for _value, symbol in RankBook(panel, rules).ranked(1, 0, 20)]
    assert again == second
    panel.closes["NEW"][20] = 1.0
    panel.closes["NEW"][19] = 10.0
    faded = [symbol for _value, symbol in RankBook(panel, rules).ranked(1, 0, 20)]
    assert faded[0] != "NEW"
    panel.closes["NEW"][19] = 20.0
    spec = Variant("rot_test", 1, 1, 0, "1", "none", "test")
    result = simulate(
        panel, spec, dates[15:], 2000.0, True, 1.0, 1.0, RankBook(panel, rules), rules)
    held = [row["symbol"] for row in result["snapshot"]["positions"]]
    assert held == ["NEW"]
    assert any(trade["symbol"] == "WEAK" and trade["closed"] == dates[20] for trade in result["trades"])
    assert result["min_cash"] >= -0.05
    assert result["snapshot"]["positions"][0]["shares"] > 0
    assert result["total_fees"] > 0
    free = simulate(
        panel, spec, dates[15:], 2000.0, True, 1.0, 0.0, RankBook(panel, rules), rules)
    assert free["total_fees"] == 0


def test_regime_cash_sells_the_book_when_spy_is_below():
    dates = _weekdays(10)
    spy = [10.0, 12.0, 12.0, 10.0, 8.0, 8.0, 8.0, 8.0, 8.0, 8.0]
    aaa = [10.0, 12.0, 12.0, 12.0, 12.0, 12.0, 12.0, 12.0, 12.0, 12.0]
    opens = {"AAA": list(aaa), "SPY": list(spy)}
    closes = {"AAA": list(aaa), "SPY": list(spy)}
    dvols = {"AAA": [30_000_000.0] * 10, "SPY": [30_000_000.0] * 10}
    panel = Panel(dates, ["AAA"], opens, closes, dvols)
    rules = Rules(watchlist_size=1, liquidity_window=2, min_dollar=1, min_price=5, sma_window=2)
    spec = Variant("rot_cash", 1, 1, 0, "1", "cash", "cash test")
    result = simulate(
        panel, spec, dates[2:], 2000.0, True, 1.0, 1.0, RankBook(panel, rules), rules)
    assert result["rebalances"][0]["targets"] == ["AAA"]
    assert result["rebalances"][0]["state"] == "risk_on"
    assert any(row["state"] == "risk_off" and row["targets"] == [] for row in result["rebalances"])
    assert result["snapshot"]["positions"] == []
    spy_spec = Variant("rot_spy", 1, 1, 0, "1", "spy", "spy test")
    guarded = simulate(
        panel, spy_spec, dates[2:], 2000.0, True, 1.0, 1.0, RankBook(panel, rules), rules)
    assert guarded["snapshot"]["positions"][0]["symbol"] == "SPY"


def test_panel_ignores_bars_after_the_requested_end():
    days = _weekdays(5)
    bars = [Bar(day, 10, 11, 9, 10, 1_000_000) for day in days]
    later = Bar("2021-03-01", 999, 999, 999, 999, 1_000_000)
    hist = History(bars + [later])
    panel = build_panel({"SPY": hist, "AAA": History(bars + [later])}, ["AAA"], end=days[-1])
    assert panel.dates[-1] == days[-1]
    assert 999 not in panel.closes["AAA"]
    assert 999 not in panel.closes["SPY"]


def test_fetch_skips_failures_and_resumes_without_a_second_request(tmp_path, monkeypatch):
    calls = []

    class FakeData:
        def __init__(self, *args, **kwargs):
            pass

        def daily_bars(self, symbols, start, adjustment="split"):
            calls.append((tuple(symbols), start, adjustment))
            symbol = symbols[0]
            if symbol == "BAD":
                raise RuntimeError("venue down")
            if symbol == "EMPTY":
                return {symbol: []}
            return {symbol: [{
                "t": "2021-01-04T15:00:00Z", "o": 10, "h": 11, "l": 9, "c": 10.5, "v": 1000,
            }, {
                "t": "2021-01-05T15:00:00Z", "o": 10, "h": 11, "l": 9, "c": 11, "v": 1000,
            }]}

    monkeypatch.setattr("sakibdesk.alpaca.MarketData", FakeData)
    monkeypatch.setattr("sakibdesk.alpaca.PaperWriter", lambda *_a, **_k: (_ for _ in ()).throw(
        AssertionError("no trading client")))
    monkeypatch.setattr("sakibdesk.secrets_store.get", lambda name, root: "test-secret")
    cache = str(tmp_path / "cache")
    write_csv(cache_path(cache, "DONE"), [
        Bar("2021-01-04", 10, 11, 9, 10, 100),
        Bar("2021-01-06", 10, 11, 9, 10, 100),
    ])
    logs = []
    written, missing = fetch_split_daily(
        ROOT, ["AAPL", "BAD", "EMPTY", "DONE"], "2021-01-04", "2021-01-05", cache,
        pace=0, sleep=lambda _seconds: None, log=logs.append)
    assert "AAPL" in written
    assert missing == ["BAD", "EMPTY"]
    assert all(call[2] == "split" for call in calls)
    assert all(call[0] != ("DONE",) for call in calls)
    assert any("Skip BAD" in line for line in logs)
    assert any("Skip EMPTY" in line for line in logs)
    # A second pass uses the cache and does not ask again.
    before = len(calls)
    fetch_split_daily(
        ROOT, ["AAPL"], "2021-01-04", "2021-01-05", cache,
        pace=0, sleep=lambda _seconds: None, log=logs.append)
    assert len(calls) == before


def test_config_hash_and_report_do_not_touch_the_journal(monkeypatch, tmp_path, capsys):
    import desk
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    assert COMMAND in readme
    assert "C:\\" not in readme
    assert "/Users/" not in readme
    assert Config(ROOT).config_hash == HASH
    dates = _weekdays(100)
    cache = tmp_path / "cache"
    cache.mkdir()

    def prices(start, growth):
        value = start
        out = []
        for _day in dates:
            value *= growth
            out.append(value)
        return out

    series = {
        "SPY": prices(100, 1.0005),
        "QQQ": prices(80, 1.0008),
        "RSP": prices(40, 1.0002),
        "AAPL": prices(20, 1.001),
        "MSFT": prices(20, 1.0004),
        "NVDA": prices(20, 1.004),
    }
    for symbol, values in series.items():
        bars = []
        for day, price in zip(dates, values):
            bars.append(Bar(day, price, price * 1.01, price * 0.99, price, 5_000_000))
        write_csv(cache_path(str(cache), symbol), bars)
    journal = os.path.join(ROOT, "data", "journal.sqlite3")
    before = os.path.exists(journal)
    out = tmp_path / "rotating"
    code = desk.main([
        "backtest",
        "--start", dates[0],
        "--end", dates[-1],
        "--output-dir", str(out),
        "--cache-dir", str(cache),
        "--strategies", "rotating",
        "--fractional",
    ])
    printed = capsys.readouterr().out
    assert code == 0, printed
    body = json.loads((out / "rotating_report.json").read_text(encoding="utf-8"))
    text = (out / "rotating_report.md").read_text(encoding="utf-8")
    assert body["label"] == "RESEARCH"
    assert body["recommendation"] is False
    assert body["orders"] == "none"
    assert body["config_hash"] == HASH
    assert body["variants"] == 36
    assert body["variants_tried"] == 36
    assert body["selected_id"]
    assert body["current_picks"]["capital"] == 2000
    assert body["selection_capital"] == 100000
    assert body["capitals"] == [500.0, 1000.0, 2000.0, 5000.0, 10000.0, 25000.0, 50000.0, 100000.0]
    modes = {row["cost"] for row in body["capital_costs"]}
    assert modes == {"1x", "2x", "no_overlay"}
    assert all(row["total_fees"] == 0 for row in body["capital_costs"] if row["cost"] == "no_overlay")
    assert "Costs by capital" in text
    assert body["current_picks"]["chosen"]["target_holdings"]
    assert "Survivorship" in text
    assert "biased upward" in text
    assert "delisted" in text
    assert "Not a recommendation" in text
    assert "No order is sent" in text
    assert "Current picks" in text
    assert "AAPL" not in body["universe"]["missing_symbols"]
    assert len(body["universe"]["missing_symbols"]) > 400
    assert os.path.exists(journal) == before
    assert not list(tmp_path.rglob("*.sqlite*"))
    assert Config(ROOT).config_hash == HASH
