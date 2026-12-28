"""Weekly note and monthly review. No network and no orders."""
import json
import os
from datetime import date, datetime, timedelta, timezone

import pytest

from sakibdesk.backtest.data import Bar, History
from sakibdesk.backtest.rotating import build_panel
from sakibdesk.config import Config
from sakibdesk.journal import Journal
from sakibdesk.momo import SleeveConfig
from sakibdesk.review_report import rule_vs_selected, run_review, summary_text, write_review
from sakibdesk.weekly import (
    format_clocks,
    latest_completed_us_close,
    lists_versus_holdings,
    load_holdings_symbols,
    midweek_note,
    next_cash_open,
    next_weekly_rebalance_open,
    notify_bars_warning,
    publish_weekly,
    stale_bars_warning,
    weekly_message,
)
from sakibdesk import reports as RP

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HASH = "2df03f83726ac139"


def _weekdays(n, start=date(2025, 1, 6)):
    out = []
    day = start
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def _panel():
    dates = _weekdays(280)
    histories = {
        "SPY": _bars(dates, 100, 1.0002),
        "QQQ": _bars(dates, 80, 1.0003),
        "WIN1": _bars(dates, 20, 1.002),
        "WIN2": _bars(dates, 20, 1.001),
        "WIN3": _bars(dates, 20, 1.0005),
        "LOSE": _bars(dates, 20, 1.0),
    }
    return build_panel(histories, ["WIN1", "WIN2", "WIN3", "LOSE"], end=dates[-1])


def _bars(dates, start, growth):
    price = float(start)
    rows = []
    for day in dates:
        rows.append(Bar(day, price, price * 1.01, price * 0.99, price, 5_000_000))
        price *= growth
    return History(rows)


def test_message_lists_the_top_three_and_the_diff():
    sells, buys = lists_versus_holdings(["AAA", "BBB"], ["BBB", "CCC", "DDD"])
    assert sells == ["AAA"]
    assert buys == ["CCC", "DDD"]
    assert load_holdings_symbols(["aapl", {"symbol": "msft"}, {"symbol": "aapl"}]) == ["AAPL", "MSFT"]
    text = weekly_message(
        "2026-12-04",
        [{"symbol": "WIN1", "trailing_return": 0.25, "last_close": 40, "dollars": 666.67, "shares": 16.6}],
        2000, sells, buys, "2026-12-07 09:30 EST", "2026-12-08 01:30 AEDT")
    assert "As of 2026-12-04" in text
    assert "WIN1" in text and "25.00%" in text and "40.00" in text and "666.67" in text
    assert "SELL (held, no longer in the top 3): AAA" in text
    assert "BUY (in the top 3, not held): CCC, DDD" in text
    assert "Next weekly rebalance open New York: 2026-12-07 09:30 EST" in text
    assert "Next weekly rebalance open Sydney: 2026-12-08 01:30 AEDT" in text
    assert "Research, not advice. No order is sent." in text


def _calendar(start, end, holidays=()):
    out = []
    day = start
    while day <= end:
        if day.weekday() < 5 and day.isoformat() not in holidays:
            out.append({"date": day.isoformat(), "open": "09:30", "close": "16:00"})
        day += timedelta(days=1)
    return out


def test_weekly_rebalance_open_is_the_next_iso_week():
    calendar = _calendar(date(2026, 12, 1), date(2026, 12, 18))
    # Thursday afternoon in New York. The next session is Friday, not the rebalance.
    thursday = datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc)
    weekly = next_weekly_rebalance_open(thursday, calendar)
    session = next_cash_open(thursday, calendar)
    weekly_ny, weekly_syd = format_clocks(weekly)
    session_ny, session_syd = format_clocks(session)
    assert weekly_ny.startswith("2026-12-07 09:30")
    assert weekly_syd.startswith("2026-12-08 01:30")
    assert session_ny.startswith("2026-12-04 09:30")
    assert session_syd.startswith("2026-12-05 01:30")
    assert midweek_note(thursday, weekly) is True
    text = weekly_message(
        "2026-12-03", [], 2000, [], [], weekly_ny, weekly_syd, session_ny, session_syd,
        midweek=True)
    assert "Next weekly rebalance open New York: 2026-12-07 09:30" in text
    assert "Next session New York: 2026-12-04 09:30" in text
    assert "The Saturday note is the one to act on." in text

    # Saturday after Friday's close. The weekly open is still Monday.
    saturday = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
    weekly = next_weekly_rebalance_open(saturday, calendar)
    weekly_ny, weekly_syd = format_clocks(weekly)
    assert weekly_ny.startswith("2026-12-07 09:30")
    assert weekly_syd.startswith("2026-12-08 01:30")
    assert midweek_note(saturday, weekly) is False
    text = weekly_message(
        "2026-12-05", [], 2000, [], [], weekly_ny, weekly_syd, weekly_ny, weekly_syd,
        midweek=False)
    assert "Next weekly rebalance open New York: 2026-12-07 09:30" in text
    assert "Saturday note" not in text

    # Monday is a holiday, so the week's first session is Tuesday.
    holiday = _calendar(date(2026, 12, 1), date(2026, 12, 18), holidays={"2026-12-07"})
    weekly = next_weekly_rebalance_open(saturday, holiday)
    weekly_ny, weekly_syd = format_clocks(weekly)
    assert weekly_ny.startswith("2026-12-08 09:30")
    assert weekly_syd.startswith("2026-12-09 01:30")


def test_weekly_file_uses_the_rebalance_open_not_the_next_session(tmp_path):
    panel = _panel()
    open(tmp_path / "momo.json", "wb").write(open(os.path.join(ROOT, "momo.json"), "rb").read())
    holdings = tmp_path / "hold.json"
    holdings.write_text('{"holdings": []}', encoding="utf-8")
    calendar = _calendar(date(2026, 12, 1), date(2026, 12, 18))
    thursday = datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc)
    result = publish_weekly(
        str(tmp_path), panel, holdings_path=str(holdings), capital=2000,
        now=thursday, calendar=calendar)
    text = open(result["path"], encoding="utf-8").read()
    assert "Next weekly rebalance open New York: 2026-12-07 09:30" in text
    assert "Next session New York: 2026-12-04 09:30" in text
    assert "The Saturday note is the one to act on." in text
    assert result["orders_sent"] == 0


def test_next_open_after_a_saturday_is_monday_new_york():
    now = datetime(2026, 12, 5, 22, 0, tzinfo=timezone.utc)
    opened = next_cash_open(now)
    ny, syd = format_clocks(opened)
    assert ny.startswith("2026-12-07 09:30")
    assert syd.startswith("2026-12-08 01:30")


def test_notify_writes_the_file_and_a_failed_send_is_not_an_order(tmp_path):
    panel = _panel()
    open(tmp_path / "momo.json", "wb").write(open(os.path.join(ROOT, "momo.json"), "rb").read())
    holdings = tmp_path / "momo_holdings.json"
    holdings.write_text(json.dumps({"holdings": ["LOSE", "WIN1"]}), encoding="utf-8")
    journal = Journal(str(tmp_path / "sleeve.sqlite3"), SleeveConfig(str(tmp_path)))

    class Session:
        def post(self, *args, **kwargs):
            class Response:
                status_code = 500
            return Response()

    def deliver(handle):
        return RP.deliver(handle, "https://hook.example/notify", "token", session=Session())

    result = publish_weekly(
        str(tmp_path), panel, holdings_path=str(holdings), capital=2000, journal=journal, deliver=deliver)
    assert result["orders_sent"] == 0
    assert result["submitted"] is False
    assert result["sells"] == ["LOSE"]
    assert "WIN2" in result["buys"] and "WIN3" in result["buys"]
    assert os.path.isfile(result["path"])
    assert "Research, not advice" in open(result["path"], encoding="utf-8").read()
    assert journal.db.execute("SELECT COUNT(*) n FROM intents").fetchone()["n"] == 0
    kinds = [row["kind"] for row in journal.events()]
    assert "MOMO_WEEKLY_NOTE" in kinds
    assert not any(kind.startswith("ORDER_") for kind in kinds)
    assert journal.db.execute("SELECT status FROM outbox").fetchone()["status"] == "PENDING"


def test_cli_notify_never_constructs_a_writer(monkeypatch):
    import desk
    made = []
    monkeypatch.setattr(
        "sakibdesk.alpaca.PaperWriter",
        lambda *_a, **_k: made.append("writer"))
    monkeypatch.setattr("sakibdesk.momo.cache_panel", lambda root, today: (None, [], []))
    monkeypatch.setattr(desk, "_notify_calendar", lambda today: None)
    before = open(os.path.join(ROOT, "momo.json"), "rb").read()
    code = desk.main(["momo", "--notify", "--submit", "--no-refresh"])
    assert code == 2
    assert made == []
    assert open(os.path.join(ROOT, "momo.json"), "rb").read() == before
    assert Config(ROOT).config_hash == HASH


def _freeze_utc(monkeypatch, stamp):
    import datetime as datetime_mod
    real = datetime_mod.datetime

    class Frozen(real):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return stamp.replace(tzinfo=None)
            return stamp.astimezone(tz)

    monkeypatch.setattr(datetime_mod, "datetime", Frozen)


def _panel_through(end):
    start = date.fromisoformat(end) - timedelta(days=400)
    dates = _weekdays(280, start=start)
    dates = [day for day in dates if day <= end]
    if dates[-1] != end:
        dates.append(end)
    histories = {
        "SPY": _bars(dates, 100, 1.0002),
        "QQQ": _bars(dates, 80, 1.0003),
        "WIN1": _bars(dates, 20, 1.002),
        "WIN2": _bars(dates, 20, 1.001),
        "WIN3": _bars(dates, 20, 1.0005),
        "LOSE": _bars(dates, 20, 1.0),
    }
    return build_panel(histories, ["WIN1", "WIN2", "WIN3", "LOSE"], end=end)


def test_latest_completed_close_is_friday_on_saturday():
    saturday = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
    assert latest_completed_us_close(saturday) == "2026-12-25"
    calendar = _calendar(date(2026, 12, 1), date(2026, 12, 31), holidays={"2026-12-25"})
    assert latest_completed_us_close(saturday, calendar) == "2026-12-24"
    during_session = datetime(2026, 12, 24, 16, 0, tzinfo=timezone.utc)
    assert latest_completed_us_close(during_session, calendar) == "2026-12-23"
    after_close = datetime(2026, 12, 24, 21, 5, tzinfo=timezone.utc)
    assert latest_completed_us_close(after_close, calendar) == "2026-12-24"


def test_stale_warning_names_the_cached_as_of_date():
    text = stale_bars_warning(
        "2026-12-04", "2026-12-24",
        "refresh failed, using the cache: timeout")
    assert "2026-12-04" in text
    assert "2026-12-24" in text
    assert "refresh failed" in text
    current = notify_bars_warning(
        "2026-12-24", "2026-12-24",
        "refresh could not run: paper market-data secrets are missing",
        stale=False, refresh_failed=True)
    assert "as of 2026-12-24" in current
    assert notify_bars_warning(
        "2026-12-24", "2026-12-24", "cache refreshed from the market-data host",
        stale=False, refresh_failed=False) is None


def test_publish_weekly_puts_the_stale_warning_in_the_note_and_payload(tmp_path):
    panel = _panel()
    open(tmp_path / "momo.json", "wb").write(open(os.path.join(ROOT, "momo.json"), "rb").read())
    holdings = tmp_path / "hold.json"
    holdings.write_text('{"holdings": []}', encoding="utf-8")
    journal = Journal(str(tmp_path / "sleeve.sqlite3"), SleeveConfig(str(tmp_path)))
    warning = stale_bars_warning(
        panel.dates[-1], "2026-12-24",
        "refresh could not run: paper market-data secrets are missing")
    result = publish_weekly(
        str(tmp_path), panel, holdings_path=str(holdings), capital=2000,
        journal=journal, warning=warning, expected_close="2026-12-24",
        refresh_note="refresh could not run: paper market-data secrets are missing",
        stale=True)
    text = open(result["path"], encoding="utf-8").read()
    assert warning in text
    assert result["stale"] is True
    assert result["orders_sent"] == 0
    payload = json.loads(journal.db.execute("SELECT payload FROM outbox").fetchone()["payload"])
    assert payload["stale"] is True
    assert payload["as_of"] == panel.dates[-1]
    assert payload["expected_close"] == "2026-12-24"
    assert warning in payload["text"]
    assert journal.db.execute("SELECT COUNT(*) n FROM intents").fetchone()["n"] == 0


def test_cli_notify_refreshes_bars_before_ranking(monkeypatch, capsys):
    import desk
    made = []
    order = []
    saturday = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
    panel = _panel_through("2026-12-24")
    _freeze_utc(monkeypatch, saturday)
    monkeypatch.setattr(
        "sakibdesk.alpaca.PaperWriter",
        lambda *_a, **_k: made.append("writer") or (_ for _ in ()).throw(
            AssertionError("writer")))
    monkeypatch.setattr(desk, "_notify_calendar", lambda today: _calendar(
        date(2026, 12, 1), date(2026, 12, 31), holidays={"2026-12-25"}))
    monkeypatch.setattr(desk.SS, "missing_names", lambda root, names: [])

    def refresh(root, end):
        order.append(("refresh", end))
        return {}, []

    def load_panel(root, today):
        order.append(("cache", today))
        return panel, [], []

    published = {}

    def fake_publish(root, panel_arg, **kwargs):
        published["kwargs"] = kwargs
        published["as_of"] = panel_arg.dates[-1]
        return {
            "message": "Momentum sleeve weekly note. As of 2026-12-24.\n",
            "path": "reports/momo/weekly_2026-12-24.md",
            "delivery": {"skipped": "test"},
            "orders_sent": 0,
        }

    monkeypatch.setattr("sakibdesk.momo.refresh_daily_cache", refresh)
    monkeypatch.setattr("sakibdesk.momo.cache_panel", load_panel)
    monkeypatch.setattr("sakibdesk.weekly.publish_weekly", fake_publish)
    before = open(os.path.join(ROOT, "momo.json"), "rb").read()
    code = desk.main(["momo", "--notify"])
    out = capsys.readouterr().out
    assert code == 0
    assert order == [("refresh", "2026-12-24"), ("cache", "2026-12-24")]
    assert published["as_of"] == "2026-12-24"
    assert published["kwargs"]["stale"] is False
    assert published["kwargs"]["warning"] is None
    assert made == []
    assert "WARNING" not in out
    assert open(os.path.join(ROOT, "momo.json"), "rb").read() == before
    assert Config(ROOT).config_hash == HASH


def test_cli_notify_no_refresh_skips_the_fetch(monkeypatch):
    import desk
    called = []
    saturday = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
    panel = _panel_through("2026-12-24")
    _freeze_utc(monkeypatch, saturday)
    monkeypatch.setattr(desk, "_notify_calendar", lambda today: _calendar(
        date(2026, 12, 1), date(2026, 12, 31), holidays={"2026-12-25"}))
    monkeypatch.setattr(
        "sakibdesk.momo.refresh_daily_cache",
        lambda *_a, **_k: called.append("refresh"))
    monkeypatch.setattr(
        "sakibdesk.momo.cache_panel", lambda root, today: (panel, [], []))
    monkeypatch.setattr(
        "sakibdesk.weekly.publish_weekly",
        lambda *a, **k: {
            "message": "ok", "path": "x", "delivery": {"skipped": "test"},
            "orders_sent": 0,
        })
    monkeypatch.setattr(
        "sakibdesk.alpaca.PaperWriter",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("writer")))
    assert desk.main(["momo", "--notify", "--no-refresh"]) == 0
    assert called == []


def test_cli_notify_warns_when_refresh_fails_and_cache_is_stale(monkeypatch, capsys):
    import desk
    saturday = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
    panel = _panel_through("2026-12-04")
    _freeze_utc(monkeypatch, saturday)
    monkeypatch.setattr(desk, "_notify_calendar", lambda today: _calendar(
        date(2026, 12, 1), date(2026, 12, 31), holidays={"2026-12-25"}))
    monkeypatch.setattr(desk.SS, "missing_names", lambda root, names: [])
    monkeypatch.setattr(
        "sakibdesk.momo.refresh_daily_cache",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("market data down")))
    monkeypatch.setattr(
        "sakibdesk.momo.cache_panel", lambda root, today: (panel, [], []))
    published = {}

    def fake_publish(root, panel_arg, **kwargs):
        published.update(kwargs)
        warning = kwargs.get("warning") or ""
        return {
            "message": warning + "\nAs of 2026-12-04.\n",
            "path": "reports/momo/weekly_2026-12-04.md",
            "delivery": {"skipped": "test"},
            "orders_sent": 0,
        }

    monkeypatch.setattr("sakibdesk.weekly.publish_weekly", fake_publish)
    monkeypatch.setattr(
        "sakibdesk.alpaca.PaperWriter",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("writer")))
    code = desk.main(["momo", "--notify"])
    out = capsys.readouterr().out
    assert code == 0
    assert published["stale"] is True
    assert "2026-12-04" in published["warning"]
    assert "2026-12-24" in published["warning"]
    assert "refresh failed" in published["warning"]
    assert "2026-12-04" in out
    assert "WARNING" in out


def test_refresh_daily_cache_fetches_split_bars_and_builds_no_writer(monkeypatch):
    from sakibdesk.momo import refresh_daily_cache
    calls = []

    def fake_fetch(root, symbols, start, end, cache_dir, **kwargs):
        calls.append((root, tuple(symbols[:2]), start, end, cache_dir))
        return {"SPY": 1}, []

    monkeypatch.setattr("sakibdesk.backtest.rotating.fetch_split_daily", fake_fetch)
    monkeypatch.setattr(
        "sakibdesk.alpaca.PaperWriter",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("writer")))
    written, missing = refresh_daily_cache(ROOT, "2026-12-24")
    assert written == {"SPY": 1}
    assert missing == []
    assert calls
    assert calls[0][3] == "2026-12-24"
    assert calls[0][4].endswith(os.path.join("data", "backtest_cache"))
    assert calls[0][2] < "2026-12-24"


def test_cli_notify_warns_when_secrets_are_missing(monkeypatch, capsys):
    import desk
    saturday = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
    panel = _panel_through("2026-12-04")
    _freeze_utc(monkeypatch, saturday)
    monkeypatch.setattr(desk, "_notify_calendar", lambda today: None)
    monkeypatch.setattr(
        desk.SS, "missing_names",
        lambda root, names: ["ALPACA_PAPER_KEY_ID", "ALPACA_PAPER_SECRET"])
    called = []
    monkeypatch.setattr(
        "sakibdesk.momo.refresh_daily_cache",
        lambda *_a, **_k: called.append("refresh"))
    monkeypatch.setattr(
        "sakibdesk.momo.cache_panel", lambda root, today: (panel, [], []))
    published = {}
    monkeypatch.setattr(
        "sakibdesk.weekly.publish_weekly",
        lambda *a, **k: published.update(k) or {
            "message": k.get("warning") or "",
            "path": "x", "delivery": {"skipped": "test"}, "orders_sent": 0,
        })
    monkeypatch.setattr(
        "sakibdesk.alpaca.PaperWriter",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("writer")))
    assert desk.main(["momo", "--notify"]) == 0
    out = capsys.readouterr().out
    assert called == []
    assert published["stale"] is True
    assert "secrets are missing" in published["warning"]
    assert "2026-12-04" in published["warning"]
    assert "2026-12-04" in out


def test_review_compares_the_rule_and_does_not_change_config(tmp_path):
    before = {name: open(os.path.join(ROOT, name), "rb").read()
              for name in ("policy.json", "watchlist.json", "momo.json")}
    calls = {"overlay": []}

    def rotating(*args, **kwargs):
        return {
            "selected_id": "rot_n5_lb20_none",
            "ranked_oos": [
                {"id": "rot_n3_lb12_1_none", "sharpe": 0.4, "total_return": 0.10, "max_drawdown": 0.20},
                {"id": "rot_n5_lb20_none", "sharpe": 0.9, "total_return": 0.50, "max_drawdown": 0.30},
            ],
            "capital_costs": [],
        }

    def family(spec, histories, view, **kwargs):
        calls["overlay"].append(view.policy["costs"]["overlay_per_stock_transaction"])
        return {"status": "ok", "start": "2026-01-02", "end": "2026-06-01",
                "curve": [{"date": "2026-01-02", "equity": 100.0}, {"date": "2026-06-01", "equity": 110.0}],
                "trades": [], "costs": {"total": 0.0}}

    sessions = _weekdays(400)
    body = run_review(
        ROOT, {}, sessions, rotating_runner=rotating, family_runner=family)
    assert body["configured_rule"] == "rot_n3_lb12_1_none"
    full = next(row for row in body["windows"] if row["window"] == "full_out_of_sample")
    assert full["rank"] == 2
    assert full["another_beat_sharpe"] is True
    assert full["another_beat_return"] is True
    assert 0.0 in calls["overlay"]
    assert Config(ROOT).policy["costs"]["overlay_per_stock_transaction"] == 1.0
    after = {name: open(os.path.join(ROOT, name), "rb").read() for name in before}
    assert after == before
    assert Config(ROOT).config_hash == HASH
    json_path, md_path = write_review(str(tmp_path), body)
    assert os.path.basename(json_path).startswith("review_")
    assert "was not changed" in open(md_path, encoding="utf-8").read()


def test_task_scripts_use_the_script_directory():
    folder = os.path.join(ROOT, "scripts")
    for name in ("register_tasks.ps1", "unregister_tasks.ps1"):
        text = open(os.path.join(folder, name), encoding="utf-8").read()
        assert "C:\\Users" not in text
        assert "sakib" not in text.lower()
    register = open(os.path.join(folder, "register_tasks.ps1"), encoding="utf-8").read()
    assert "PSScriptRoot" in register
    assert "momo --notify" in register
    assert "desk.py" in register or "$Desk" in register
    assert "PaperDeskMomoWeeklyNote" in register
    assert "PaperDeskMonthlyReview" in register
    assert "StartWhenAvailable" in register
    assert "RestartCount 3" in register
    assert "RestartInterval" in register
    assert "AllowStartIfOnBatteries" in register
    assert "DontStopIfGoingOnBatteries" in register
    assert "-Force" in register


def test_rank_names_every_variant_above_the_rule():
    # The configured rule won the in-sample pick, so the old check compared
    # it with itself and said nothing beat it, while four names rank higher.
    report = {
        "selected_id": "rot_n3_lb12_1_none",
        "ranked_oos": [
            {"id": "rot_n3_lb12_1_none", "sharpe": 0.5, "total_return": 0.20, "max_drawdown": 0.15},
            {"id": "rot_a", "sharpe": 1.2, "total_return": 0.40, "max_drawdown": 0.25},
            {"id": "rot_b", "sharpe": 1.0, "total_return": 0.10, "max_drawdown": 0.22},
            {"id": "rot_c", "sharpe": 0.8, "total_return": 0.90, "max_drawdown": 0.30},
            {"id": "rot_d", "sharpe": 0.6, "total_return": 0.30, "max_drawdown": 0.18},
        ],
    }
    row = rule_vs_selected(report, "rot_n3_lb12_1_none")
    assert row["rank"] == 5
    assert row["count"] == 5
    assert row["another_beat_sharpe"] is True
    assert row["another_beat_return"] is True
    assert [item["id"] for item in row["ahead"]] == ["rot_a", "rot_b", "rot_c", "rot_d"]
    by_id = {item["id"]: item for item in row["ahead"]}
    assert by_id["rot_b"]["beat_sharpe"] is True
    assert by_id["rot_b"]["beat_return"] is False
    text = summary_text({"month": "2026-12", "configured_rule": "rot_n3_lb12_1_none", "windows": [
        {"window": "full_out_of_sample", **row},
    ]})
    assert "rank 5 of 5" in text
    assert "rot_a Sharpe 1.2 return 0.4" in text
    assert "rot_b Sharpe 1.0 return 0.1" in text
    assert "Beat it on Sharpe: rot_a, rot_b, rot_c, rot_d" in text
    assert "Beat it on return: rot_a, rot_c, rot_d" in text
    assert "No other variant ranked above it" not in text
