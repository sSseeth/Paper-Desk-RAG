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
from sakibdesk.review_report import run_review, write_review
from sakibdesk.weekly import (
    format_clocks,
    lists_versus_holdings,
    load_holdings_symbols,
    midweek_note,
    next_cash_open,
    next_weekly_rebalance_open,
    publish_weekly,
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
    before = open(os.path.join(ROOT, "momo.json"), "rb").read()
    code = desk.main(["momo", "--notify", "--submit"])
    assert code == 2
    assert made == []
    assert open(os.path.join(ROOT, "momo.json"), "rb").read() == before
    assert Config(ROOT).config_hash == HASH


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
