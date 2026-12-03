"""Offline tests for the historical backtest. No network and no journal writes."""
import json
import os
import shutil
from datetime import date, timedelta

import pytest

from sakibdesk import accounting, stock, wheel
from sakibdesk.backtest.cli import decorate, default_capitals, parse_books, parse_capitals, run_cli
from sakibdesk.backtest.data import Bar, CredentialsMissing, History, cache_path, load_csv, write_csv
from sakibdesk.backtest.engine import RiskBook, run_backtest, split_sessions
from sakibdesk.backtest.metrics import equal_weight, summarise
from sakibdesk.backtest.pricing import bs_price, early_exercise, quoted
from sakibdesk.backtest.report import JSON_NAME, MD_NAME, capital_skips, render_markdown
from sakibdesk.config import Config
from sakibdesk.risk import RiskState

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HASH = "2df03f83726ac139"


def _dates(n, start="2020-01-02"):
    cursor = date.fromisoformat(start)
    out = []
    while len(out) < n:
        if cursor.weekday() < 5:
            out.append(cursor.isoformat())
        cursor += timedelta(days=1)
    return out


def _trend(dates, start=50.0, step=0.15):
    bars, px = [], start
    for day in dates:
        o = px
        c = px + step
        bars.append(Bar(day, o, max(o, c) + 0.05, min(o, c) - 0.05, c, 1000))
        px = c
    return bars


def _wide(bar, prev_close):
    """Entry-day bar: open at the prior close, range through any plausible stop and target."""
    o = prev_close
    return Bar(bar.date, o, o * 3.0, o * 0.2, o, 1000)


def _choppy(dates, lo=100.0, hi=104.0):
    bars, px = [], hi
    for i, day in enumerate(dates):
        o = px
        c = lo if i % 2 == 0 else hi
        bars.append(Bar(day, o, max(o, c) + 0.2, min(o, c) - 0.2, c, 1000))
        px = c
    return bars


def _hist(*pairs):
    return {symbol: History(bars) for symbol, bars in pairs}


def _cfg():
    return Config(ROOT)


def test_config_hash_is_unchanged():
    assert _cfg().config_hash == HASH


def test_default_capitals_include_the_paper_book():
    capitals = default_capitals(100000.0)
    assert capitals == [500.0, 1000.0, 2000.0, 5000.0, 10000.0, 25000.0, 50000.0, 100000.0]
    assert 100000.0 in capitals
    assert parse_capitals("2000, 2000, 5000", 100000.0) == [2000.0, 5000.0]
    assert parse_books("wheel,stock,wheel") == ("wheel", "stock")


def test_low_capital_counts_skips_and_does_not_crash():
    """$100 to $1,000 cannot buy one share of this series. The run still reports."""
    dates, histories = _stock_case()
    day = dates[-1]
    cfg = _cfg()
    runs = []
    for capital in (100.0, 300.0, 500.0, 1000.0):
        result = run_backtest(
            histories, cfg, start=day, end=day, capital=capital, books=("stock", "wheel"),
            slippage_bps=10.0, iv_haircut=0.10)
        decorate(result, histories, cfg)
        skipped = capital_skips(result)
        assert skipped["stock"] > 0
        assert skipped["total"] == skipped["stock"] + skipped["wheel"]
        assert result["skips"]["MU"]["insufficient_capital"] == skipped["stock"]
        for trade in result["trades"]:
            assert isinstance(trade["qty"], int) and trade["qty"] >= 1
            if trade["book"] == "WHEEL":
                assert trade["qty"] == 1
        # The policy overlay is not charged on an order that never opened.
        assert result["costs"]["stock_transactions"] == 0
        assert result["metrics"]["combined"]["win_rate"] is None
        assert result["metrics"]["combined"]["total_return"] is not None
        runs.append(result)
    text = render_markdown({
        "config_hash": HASH, "strategy_version": cfg.strategy_version,
        "start": day, "end": day, "assumptions": [], "limitations": [],
        "coverage": {"missing_symbols": [], "alerts_only": []},
        "runs": runs, "sensitivity": [], "walk_forward": None,
    })
    assert "Capital skips by starting capital" in text
    for label in ("100.00", "300.00", "500.00", "1,000.00"):
        assert label in text


def _quiet(dates, start, step, wick):
    bars, px = [], start
    for day in dates:
        o = px
        c = px + step
        bars.append(Bar(day, o, max(o, c) + wick, min(o, c) - wick, c, 1000))
        px = c
    return bars


def test_small_account_buys_whole_shares_and_slippage_scales():
    dates = _dates(241)
    histories = _hist(("MU", _quiet(dates, 1.5, 0.01, 0.002)), ("SPY", _trend(dates)))
    day = dates[-1]
    cfg = _cfg()
    result = run_backtest(
        histories, cfg, start=day, end=day, capital=100.0, books=("stock", "wheel"),
        slippage_bps=10.0, iv_haircut=0.10)
    stock_trades = [t for t in result["trades"] if t["book"] == "STOCK"]
    assert stock_trades, result["skips"]
    trade = stock_trades[0]
    assert isinstance(trade["qty"], int) and trade["qty"] >= 1
    # 20% sleeve is $20. One whole share plus the $1 overlay has to fit.
    assert trade["qty"] * trade["entry_price"] + cfg.policy["costs"]["overlay_per_stock_transaction"] <= 20.0 + 0.05
    bare = stock.round_px(trade["entry_price"] / 1.001)
    # 10 bps is a fraction of price, not a flat dollar larger than the share.
    assert trade["entry_price"] - bare < 0.05
    assert result["costs"]["total"] == accounting.cost_overlay(
        result["costs"]["option_sides"], result["costs"]["stock_transactions"], cfg.policy["costs"])
    assert result["costs"]["stock_transactions"] >= 1
    for wheel_trade in result["trades"]:
        if wheel_trade["book"] == "WHEEL":
            assert wheel_trade["qty"] == 1


def test_empty_and_zero_equity_metrics_do_not_crash():
    flat = summarise(100.0, "2024-01-02", [], [])
    assert flat["trades"] == 0 and flat["win_rate"] is None
    assert flat["total_return"] == 0.0
    assert flat["annualised_return"] is None
    wiped = summarise(100.0, "2024-01-01", [
        {"date": "2024-01-02", "equity": 0.0},
        {"date": "2024-01-03", "equity": None},
    ], [])
    assert wiped["annualised_return"] is None
    assert wiped["max_drawdown"] == 1.0
    assert wiped["total_return"] == -1.0
    held = equal_weight(100.0, [{"symbol": "X", "entry": 500.0, "exit": 400.0}], 1.0)
    assert held["symbols"][0]["qty"] == 0
    assert held["total_return"] == 0.0


def test_risk_book_matches_risk_state(cfg, journal):
    journal.set("equity_high", 100000.0)
    live = RiskState(journal, cfg.policy)
    book = RiskBook(cfg.policy, 100000.0)
    prior = 100000.0
    path = [
        (100000.0, "2026-10-28"),
        (97000.0, "2026-10-29"),
        (97000.0, "2026-10-30"),
        (90000.0, "2026-11-02"),
        (99000.0, "2026-11-03"),
    ]
    for equity, day in path:
        assert live.update(equity, day, prior) == book.blocks(equity, day)
        book.set_prior(equity)
        prior = equity
    assert book.tripped_on == "2026-11-02"
    assert "EXPERIMENT_DRAWDOWN_10PCT" in book.blocks(99000.0, "2026-11-04")


def test_put_call_parity_and_early_exercise():
    spot, strike, t_years, sigma = 100.0, 100.0, 0.5, 0.2
    call, _cd = bs_price("call", spot, strike, t_years, sigma)
    put, _pd = bs_price("put", spot, strike, t_years, sigma)
    forward = spot - strike * (2.718281828 ** (-0.04 * t_years))
    # math.exp is the exact discount. Recompute with the same rate the pricer uses.
    import math
    forward = spot * math.exp(0.0) - strike * math.exp(-0.04 * t_years)
    assert call - put == pytest.approx(forward, rel=1e-8)
    deep, _delta = bs_price("put", 50.0, 100.0, 0.5, 0.2)
    assert deep < 50.0
    assert early_exercise("put", deep, 50.0, 100.0)
    assert early_exercise("put", deep, 120.0, 100.0) is False
    call_otm, _d = bs_price("call", 100.0, 100.0, 0.5, 0.2)
    assert call_otm > 0.0
    assert early_exercise("call", call_otm, 100.0, 100.0) is False
    bid, ask = quoted(2.0, 0.10)
    assert bid < 2.0 * 0.90
    assert ask > bid
    assert (ask - bid) / ((ask + bid) / 2.0) < 0.10


def test_metrics_drawdown_win_rate_and_worst_month():
    curve = [
        {"date": "2024-01-02", "equity": 110.0},
        {"date": "2024-01-03", "equity": 90.0},
        {"date": "2024-02-03", "equity": 100.0},
    ]
    trades = [{"pnl": 10.0}, {"pnl": -5.0}, {"pnl": None}]
    stats = summarise(100.0, "2024-01-01", curve, trades)
    assert stats["max_drawdown"] == accounting.max_drawdown([100.0, 110.0, 90.0, 100.0])
    assert stats["trades"] == 2
    assert stats["win_rate"] == 0.5
    assert stats["open_trades"] == 1
    assert stats["worst_month"] == "2024-01"
    assert stats["worst_month_return"] == pytest.approx(-0.10)
    assert stats["total_return"] == pytest.approx(0.0)


def test_split_is_chronological_and_cold():
    sessions = [f"2024-01-{d:02d}" for d in range(1, 11)]
    inn, out = split_sessions(sessions, 0.6)
    assert inn == sessions[:6]
    assert out == sessions[6:]
    assert out[0] > inn[-1]
    assert split_sessions(["only-one"]) is None


def test_csv_cache_roundtrip(tmp_path):
    bars = _trend(_dates(3), start=10.0, step=0.1)
    path = cache_path(str(tmp_path), "MU")
    write_csv(path, bars)
    loaded = load_csv(path)
    assert [b.date for b in loaded] == [b.date for b in bars]
    assert loaded[0].c == pytest.approx(bars[0].c)
    assert load_csv(str(tmp_path / "missing.csv")) == []


def test_fetch_refuses_without_secrets(monkeypatch):
    monkeypatch.setattr("sakibdesk.secrets_store.get", lambda name, root: None)
    from sakibdesk.backtest.data import fetch_cache
    with pytest.raises(CredentialsMissing):
        fetch_cache(ROOT, ["SPY"], "2020-01-02", "2020-02-02", os.path.join(ROOT, "data", "backtest_cache"))


def _stock_case():
    dates = _dates(241)
    trend = _trend(dates)
    prev = trend[-2].c
    trend[-1] = _wide(trend[-1], prev)
    spy = _trend(dates)
    return dates, _hist(("MU", trend), ("SPY", spy))


def test_stock_stop_wins_when_the_bar_touches_both_and_uses_live_size():
    dates, histories = _stock_case()
    day = dates[-1]
    cfg = _cfg()
    window_start = (date.fromisoformat(day) - timedelta(days=420)).isoformat()
    prior = [b for b in histories["MU"].slice(window_start, day)]
    sig, why = stock.signal(
        [{"o": b.o, "h": b.h, "l": b.l, "c": b.c, "t": b.date + "T21:00:00Z"} for b in prior],
        cfg.policy["stock"])
    assert sig, why
    result = run_backtest(
        histories, cfg, start=day, end=day, capital=100000.0, books=("stock",),
        slippage_bps=0.0, iv_haircut=0.10)
    assert result["config_hash"] == HASH
    closed = [t for t in result["trades"] if t["pnl"] is not None]
    assert len(closed) == 1
    trade = closed[0]
    assert trade["reason"] == "STOP"
    assert trade["exit_price"] == pytest.approx(trade["stop"])
    assert trade["exit_price"] < trade["target"]
    assert trade["pnl"] < 0
    assert trade["qty"] == stock.size(100000.0, trade["entry_price"], sig["R"], 20000.0, cfg.policy["stock"])
    _body, stop, target = stock.bracket_body("MU", trade["qty"], trade["entry_price"], sig["R"], cfg.policy["stock"])
    assert trade["stop"] == stop
    assert trade["target"] == target
    assert result["costs"]["total"] == accounting.cost_overlay(
        result["costs"]["option_sides"], result["costs"]["stock_transactions"], cfg.policy["costs"])
    assert result["costs"]["stock_transactions"] == 2


def test_strategy_exit_uses_exit_due(monkeypatch):
    dates = _dates(241)
    histories = _hist(("MU", _trend(dates)), ("SPY", _trend(dates)))
    monkeypatch.setattr(stock, "exit_due", lambda *args, **kwargs: "CLOSE_BELOW_SMA50")
    result = run_backtest(
        histories, _cfg(), start=dates[-2], end=dates[-1], capital=100000.0, books=("stock",),
        slippage_bps=0.0)
    closed = [t for t in result["trades"] if t.get("pnl") is not None]
    assert closed
    assert closed[0]["reason"] == "CLOSE_BELOW_SMA50"
    assert closed[0]["symbol"] == "MU"


def test_earnings_block_uses_the_live_helper():
    dates, histories = _stock_case()
    day = dates[-1]
    cfg = _cfg()

    def blocked(symbol, today, calendar):
        assert stock.earnings_blocked(calendar, today, today, today, cfg.policy["stock"])
        return {
            "earnings_earliest": today,
            "earnings_latest": today,
            "latest_release_date": today,
            "dividend": "VERIFIED_NONE",
            "distress_flag": False,
            "wheel_ok": True,
        }

    result = run_backtest(
        histories, cfg, start=day, end=day, capital=100000.0, books=("stock",),
        slippage_bps=0.0, earnings_provider=blocked)
    assert result["trades"] == []
    assert result["skips"]["MU"]["earnings"] == 1


def test_wheel_premium_is_not_profit_until_close_and_uses_tick_rounding():
    dates = _dates(160)
    histories = _hist(("MU", _choppy(dates)))
    cfg = _cfg()
    result = run_backtest(
        histories, cfg, start=dates[70], end=dates[-1], capital=100000.0, books=("wheel",),
        slippage_bps=0.0, iv_haircut=0.10)
    wheel_trades = [t for t in result["trades"] if t["book"] == "WHEEL"]
    assert wheel_trades, result["skips"]
    trade = wheel_trades[0]
    assert trade["estimated"] is True
    assert trade["option_prices"] == "ESTIMATED"
    assert trade["limit"] == wheel.tick_round_down(trade["option_bid"])
    assert trade["limit"] == trade["entry_price"]
    credit = trade["entry_price"] * 100.0
    opened = next(point for point in result["curve"] if point["date"] == trade["opened"])
    # The cash credit is offset by the option liability. Equity does not jump by the credit.
    assert opened["equity"] < result["capital"] + credit - 1.0
    if trade["closed"] == trade["opened"]:
        assert trade["pnl"] < credit
    else:
        assert trade["pnl"] is None or trade["closed"] != trade["opened"]
    assert result["costs"]["total"] == accounting.cost_overlay(
        result["costs"]["option_sides"], result["costs"]["stock_transactions"], cfg.policy["costs"])
    assert "ESTIMATED" == result["label"]


def test_wheel_assignment_is_counted_when_the_put_finishes_in_the_money():
    dates = _dates(140)
    bars = _choppy(dates[:75])
    # 85 is below the ~90 strike the screen sells on this path, and above
    # 80% of that strike, so the live 20% unwind does not buy the put back
    # before expiry. A much deeper crash is bought back by that rule.
    for day in dates[75:]:
        bars.append(Bar(day, 85.0, 86.0, 84.0, 85.0, 1000))
    result = run_backtest(
        _hist(("MU", bars)), _cfg(), start=dates[60], end=dates[-1], capital=100000.0,
        books=("wheel",), slippage_bps=0.0, iv_haircut=0.0)
    assert result["assignments"]["put"] >= 1


def test_small_account_skips_wheel_contracts_for_capital():
    dates = _dates(120)
    result = run_backtest(
        _hist(("MU", _choppy(dates))), _cfg(), start=dates[70], end=dates[-1],
        capital=2000.0, books=("wheel",), slippage_bps=0.0, iv_haircut=0.10)
    stats = result["notionals"]["MU"]
    assert stats["days"] > 0
    assert stats["min"] > 2000.0
    skips = result["skips"]["MU"]
    refused = skips.get("notional_cap", 0) + skips.get("insufficient_cash", 0) + skips.get("combined_cap", 0)
    assert refused > 0
    assert not any(t["book"] == "WHEEL" for t in result["trades"])


def test_stock_holding_blocks_a_new_wheel_put():
    dates, histories = _stock_case()
    day = dates[-1]
    result = run_backtest(
        histories, _cfg(), start=day, end=day, capital=100000.0, books=("stock", "wheel"),
        slippage_bps=0.0, iv_haircut=0.10)
    assert any(t["book"] == "STOCK" for t in result["trades"])
    assert result["skips"]["MU"].get("CROSS_BOOK_OVERLAP:STOCK", 0) >= 1
    assert not any(t["book"] == "WHEEL" for t in result["trades"])


def test_backtest_does_not_write_the_journal(tmp_path):
    dates, histories = _stock_case()
    data_dir = os.path.join(ROOT, "data")
    before = set(os.listdir(data_dir)) if os.path.isdir(data_dir) else set()
    result = run_backtest(
        histories, _cfg(), start=dates[-1], end=dates[-1], capital=10000.0, books=("stock",),
        slippage_bps=0.0)
    after = set(os.listdir(data_dir)) if os.path.isdir(data_dir) else set()
    assert before == after
    assert result["config_hash"] == HASH
    assert not list(tmp_path.rglob("*.sqlite*"))


def test_cli_writes_reports_and_refuses_an_empty_cache(tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    out = tmp_path / "out"
    code = run_cli(ROOT, _args(start="2021-01-04", end="2021-06-01", output_dir=str(out),
                               cache_dir=str(empty), capital="100000", books="stock"))
    assert code == 2
    captured = capsys.readouterr().out
    assert "py desk.py backtest" in captured
    assert "--fetch" in captured
    assert not (out / JSON_NAME).exists()

    dates = _dates(40)
    cache = tmp_path / "cache"
    write_csv(cache_path(str(cache), "SPY"), _trend(dates))
    write_csv(cache_path(str(cache), "MU"), _trend(dates))
    report_dir = tmp_path / "report"
    code = run_cli(ROOT, _args(
        start=dates[0], end=dates[-1], output_dir=str(report_dir), cache_dir=str(cache),
        capital="10000", books="stock", skip_walk_forward=False))
    assert code == 0
    text = (report_dir / MD_NAME).read_text(encoding="utf-8")
    body = (report_dir / JSON_NAME).read_text(encoding="utf-8")
    assert "ESTIMATED" in text
    assert "Survivorship" in text
    assert HASH in text
    assert HASH in body
    assert "journal" not in os.listdir(report_dir)
    # The grid is present, and the paper-capital row is not required when the
    # caller asked for a single capital.
    assert "10,000" in text or "10000" in text


_EXACT_ARGV = [
    "backtest",
    "--start", "2021-01-04",
    "--end", "2026-01-02",
    "--output-dir", "reports\\backtest",
    "--fetch",
]


def _fake_alpaca_bars(symbol):
    """A short weekday series inside the exact command's window."""
    if symbol not in ("SPY", "MU"):
        return []
    rows, cursor, n, px = [], date(2021, 1, 4), 0, 100.0
    while n < 15:
        if cursor.weekday() < 5:
            rows.append({
                "t": cursor.isoformat() + "T05:00:00Z",
                "o": px, "h": px + 1.0, "l": px - 0.5, "c": px + 0.4, "v": 1000,
            })
            n += 1
            px += 0.4
        cursor += timedelta(days=1)
    return rows


class _RecordingMarketData:
    """Stand-in for MarketData. Records the key and serves bars. No trading methods."""

    instances = []

    def __init__(self, key_id, secret, stock_feed, option_feed):
        self.key_id = key_id
        self.secret = secret
        self.stock_feed = stock_feed
        self.option_feed = option_feed
        self.calls = []
        _RecordingMarketData.instances.append(self)

    def daily_bars(self, symbols, start, adjustment="split"):
        self.calls.append((list(symbols), start, adjustment))
        symbol = symbols[0]
        return {symbol: _fake_alpaca_bars(symbol)}


def _refuse_trading_client(*_args, **_kwargs):
    raise AssertionError("backtest fetch must not construct a trading client")


def test_main_exact_windows_fetch_argv(monkeypatch, tmp_path, capsys):
    """The command a Windows user runs. main() must not read --account."""
    import desk
    from sakibdesk.secrets_store import alpaca_keys

    monkeypatch.chdir(tmp_path)
    _RecordingMarketData.instances = []
    seen = []

    def fake_get(name, root):
        seen.append((name, os.path.abspath(root)))
        if name == "ALPACA_PAPER_KEY_ID":
            return "test-key-id"
        if name == "ALPACA_PAPER_SECRET":
            return "test-secret"
        return None

    monkeypatch.setattr("sakibdesk.secrets_store.get", fake_get)
    monkeypatch.setattr("sakibdesk.alpaca.MarketData", _RecordingMarketData)
    monkeypatch.setattr("sakibdesk.alpaca.PaperReader", _refuse_trading_client)
    monkeypatch.setattr("sakibdesk.alpaca.PaperWriter", _refuse_trading_client)
    journal = os.path.join(ROOT, "data", "journal.sqlite3")
    journal_before = os.path.exists(journal)
    cache = os.path.join(ROOT, "data", "backtest_cache")
    try:
        code = desk.main(list(_EXACT_ARGV))
    finally:
        if os.path.isdir(cache):
            shutil.rmtree(cache)
    captured = capsys.readouterr().out
    assert code == 0, captured
    out = tmp_path / "reports\\backtest"
    report_json = out / JSON_NAME
    report_md = out / MD_NAME
    assert report_json.is_file() and report_md.is_file()
    body = json.loads(report_json.read_text(encoding="utf-8"))
    text = report_md.read_text(encoding="utf-8")
    assert body["config_hash"] == HASH
    assert body["label"] == "ESTIMATED"
    assert "ESTIMATED" in text
    assert "500.00" in text and "50,000.00" in text and "100,000.00" in text
    key_name, secret_name, expected_name = alpaca_keys("main")
    assert (key_name, os.path.abspath(ROOT)) in seen
    assert (secret_name, os.path.abspath(ROOT)) in seen
    assert expected_name not in {name for name, _root in seen}
    assert _RecordingMarketData.instances
    client = _RecordingMarketData.instances[0]
    assert client.key_id == "test-key-id" and client.secret == "test-secret"
    assert client.stock_feed == "iex"
    assert client.calls and all(len(symbols) == 1 for symbols, _start, _adj in client.calls)
    assert {"split", "raw", "all"} <= {adj for _symbols, _start, adj in client.calls}
    assert os.path.exists(journal) == journal_before
    assert not list(tmp_path.rglob("*.sqlite*"))


def test_main_exact_argv_without_secrets_does_not_crash(monkeypatch, tmp_path, capsys):
    import desk
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sakibdesk.secrets_store.get", lambda name, root: None)
    monkeypatch.setattr("sakibdesk.alpaca.PaperReader", _refuse_trading_client)
    monkeypatch.setattr("sakibdesk.alpaca.PaperWriter", _refuse_trading_client)

    def no_data(*_args, **_kwargs):
        raise AssertionError("market data must not be called without credentials")

    monkeypatch.setattr("sakibdesk.alpaca.MarketData", no_data)
    code = desk.main(list(_EXACT_ARGV))
    out = capsys.readouterr().out
    assert code == 2
    assert "secrets store" in out
    assert not (tmp_path / "reports\\backtest").exists()


def test_main_backtest_other_paths(monkeypatch, tmp_path, capsys):
    """Report writing, a Windows output path, and the refusals main() can hit."""
    import desk
    monkeypatch.chdir(tmp_path)
    cache = tmp_path / "cache"
    dates = _dates(20, "2021-01-04")
    write_csv(cache_path(str(cache), "SPY"), _trend(dates))
    write_csv(cache_path(str(cache), "MU"), _trend(dates))
    code = desk.main([
        "backtest", "--start", dates[0], "--end", dates[-1],
        "--output-dir", "reports\\backtest", "--cache-dir", str(cache),
        "--capital", "100", "--books", "stock",
        "--skip-sensitivity", "--skip-walk-forward",
    ])
    assert code == 0, capsys.readouterr().out
    written = tmp_path / "reports\\backtest" / MD_NAME
    assert written.is_file()
    assert "ESTIMATED" in written.read_text(encoding="utf-8")
    assert desk.main([
        "backtest", "--start", "2021-06-01", "--end", "2021-01-04",
        "--output-dir", str(tmp_path / "out"),
    ]) == 2
    assert desk.main([
        "backtest", "--start", "not-a-date", "--end", "2021-06-01",
        "--output-dir", str(tmp_path / "out"),
    ]) == 2
    assert desk.main([
        "backtest", "--start", "2021-01-04", "--end", "2021-06-01",
        "--books", "crypto", "--output-dir", str(tmp_path / "out"),
    ]) == 2
    assert desk.main([
        "backtest", "--start", dates[0], "--end", dates[-1],
        "--output-dir", str(tmp_path / "journal.sqlite3"),
        "--cache-dir", str(cache), "--capital", "100", "--books", "stock",
        "--skip-sensitivity", "--skip-walk-forward",
    ]) == 2
    empty = tmp_path / "empty"
    empty.mkdir()
    assert desk.main([
        "backtest", "--start", "2021-01-04", "--end", "2021-06-01",
        "--output-dir", str(tmp_path / "nowhere"), "--cache-dir", str(empty),
        "--skip-sensitivity", "--skip-walk-forward",
    ]) == 2


class _Args:
    def __init__(self, **kwargs):
        self.start = kwargs["start"]
        self.end = kwargs["end"]
        self.capital = kwargs.get("capital")
        self.books = kwargs.get("books", "stock")
        self.output_dir = kwargs["output_dir"]
        self.cache_dir = kwargs["cache_dir"]
        self.fetch = False
        self.slippage_bps = 10.0
        self.iv_haircut = 0.10
        self.skip_sensitivity = kwargs.get("skip_sensitivity", True)
        self.skip_walk_forward = kwargs.get("skip_walk_forward", True)


def _args(**kwargs):
    return _Args(**kwargs)


def test_unadjusted_wheel_collateral_removes_the_cheap_contract():
    """A 40x split makes the adjusted strike look fundable at $5,000.

    The raw contract is 100 shares at the unadjusted strike and is skipped.
    """
    dates = _dates(140)
    adjusted = _choppy(dates, lo=4.0, hi=4.2)
    raw = [Bar(b.date, b.o * 40, b.h * 40, b.l * 40, b.c * 40, b.v) for b in adjusted]
    window = dict(start=dates[70], end=dates[-1], capital=5000.0, books=("wheel",),
                  slippage_bps=0.0, iv_haircut=0.0)
    cheap = run_backtest({"MU": History(adjusted)}, _cfg(), **window)
    real = run_backtest({"MU": History(adjusted, raw_bars=raw)}, _cfg(), **window)
    assert cheap["option_price_space"] == "split_adjusted"
    assert real["option_price_space"] == "unadjusted"
    assert any(t["book"] == "WHEEL" for t in cheap["trades"]), cheap["skips"]
    opened = next(t for t in cheap["trades"] if t["book"] == "WHEEL")
    assert opened["notional"] < 1000
    assert not any(t["book"] == "WHEEL" for t in real["trades"])
    assert real["notionals"]["MU"]["min"] > 5000
    refused = real["skips"]["MU"]
    assert refused.get("notional_cap", 0) + refused.get("insufficient_cash", 0) > 0


def test_split_rescales_an_open_wheel_position():
    dates = _dates(6)
    adjusted = _choppy(dates, lo=50, hi=51)
    raw = []
    for i, bar in enumerate(adjusted):
        scale = 2.0 if i < 3 else 1.0
        raw.append(Bar(bar.date, bar.o * scale, bar.h * scale, bar.l * scale, bar.c * scale, bar.v))
    hist = History(adjusted, raw_bars=raw)
    assert hist.split_factor(dates[0]) == pytest.approx(2.0)
    assert hist.split_factor(dates[4]) == pytest.approx(1.0)
    from sakibdesk.backtest.engine import Simulator, build_calendar
    calendar = build_calendar(dates)
    sim = Simulator(
        {"MU": hist}, calendar, dates, _cfg(), capital=100000.0, books=("wheel",),
        slippage_bps=0.0, iv_haircut=0.0)
    cycle = {
        "symbol": "MU", "state": "SHARES_HELD", "raw_priced": True, "split_factor": 2.0,
        "multiplier": 100.0, "strike": 100.0, "shares": 100.0, "acquisition_price": 100.0,
        "open_premium": 2.0, "last_ask": 1.0, "kind": None,
    }
    sim.cycles.append(cycle)
    sim._rescale_open_wheels(dates[4])
    assert cycle["shares"] == pytest.approx(200.0)
    assert cycle["multiplier"] == pytest.approx(200.0)
    assert cycle["acquisition_price"] == pytest.approx(50.0)
    assert cycle["strike"] == pytest.approx(50.0)


def test_monthly_drawdown_reset_is_research_only():
    policy = _cfg().policy
    shipped = RiskBook(policy, 100.0)
    shipped.blocks(80.0, "2022-04-27")
    assert "EXPERIMENT_DRAWDOWN_10PCT" in shipped.blocks(80.0, "2022-05-02")
    assert shipped.reset_count == 0
    research = RiskBook(policy, 100.0, reset_mode="monthly")
    research.blocks(80.0, "2022-04-27")
    assert "EXPERIMENT_DRAWDOWN_10PCT" in research.blocks(85.0, "2022-04-28")
    cleared = research.blocks(80.0, "2022-05-02")
    assert "EXPERIMENT_DRAWDOWN_10PCT" not in cleared
    assert research.reset_count == 1
    assert research.reset_dates == ["2022-05-02"]
    assert research.first_trip == "2022-04-27"


def test_fractional_shares_are_opt_in():
    dates, histories = _stock_case()
    day = dates[-1]
    cfg = _cfg()
    whole = run_backtest(
        histories, cfg, start=day, end=day, capital=100.0, books=("stock",), slippage_bps=0.0)
    frac = run_backtest(
        histories, cfg, start=day, end=day, capital=100.0, books=("stock",), slippage_bps=0.0,
        fractional=True)
    assert not any(t["book"] == "STOCK" for t in whole["trades"])
    assert whole["share_rounding"] == "whole_share"
    held = [t for t in frac["trades"] if t["book"] == "STOCK"]
    assert held, frac["skips"]
    assert 0 < held[0]["qty"] < 1
    assert held[0]["fractional"] is True
    assert frac["share_rounding"] == "fractional_RESEARCH"
    assert frac["config_hash"] == HASH
