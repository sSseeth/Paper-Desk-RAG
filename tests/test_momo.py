"""Paper momentum sleeve. Synthetic bars and a fake broker. No network."""
import os
from datetime import date, datetime, timedelta, timezone

import pytest

from sakibdesk.backtest.data import Bar, History
from sakibdesk.backtest.rotating import build_panel
from sakibdesk.config import Config
from sakibdesk.journal import Journal
from sakibdesk.momo import (
    STRATEGY,
    SleeveConfig,
    attribute,
    is_week_open,
    reserved_buy_notional,
    run_sleeve,
    size_buys,
    sleeve_state,
    target_diff,
    targets_for,
)
from sakibdesk.orders import client_order_id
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


def _history(dates, start, growth, volume=5_000_000):
    price = float(start)
    bars = []
    for day in dates:
        bars.append(Bar(day, price, price * 1.01, price * 0.99, price, volume))
        price *= growth
    return History(bars)


def _panel(dates=None):
    dates = dates or _weekdays(280)
    histories = {
        "SPY": _history(dates, 100, 1.0002),
        "QQQ": _history(dates, 80, 1.0003),
        "WIN1": _history(dates, 20, 1.002),
        "WIN2": _history(dates, 20, 1.001),
        "WIN3": _history(dates, 20, 1.0005),
        "LOSE": _history(dates, 20, 1.0),
    }
    return dates, build_panel(histories, ["WIN1", "WIN2", "WIN3", "LOSE"], end=dates[-1])


class _Writer:
    def __init__(self):
        self.submits = []

    def submit(self, body):
        self.submits.append(body)
        return {
            "id": f"OID-{len(self.submits)}", "client_order_id": body["client_order_id"],
            "status": "accepted", "filled_qty": "0", "filled_avg_price": None,
            "side": body["side"], "symbol": body["symbol"],
        }


def test_desk_hash_and_sleeve_identity_stay_separate():
    desk = Config(ROOT)
    sleeve = SleeveConfig(ROOT)
    assert desk.config_hash == HASH
    assert sleeve.config_hash != HASH
    assert sleeve.strategy_version == "MOMO3-v1-2026-12-04"
    assert sleeve.order_id_prefix == "MOMO-"
    assert client_order_id(desk, "STOCK", "AAA", "k", "ENTRY").startswith("SPD-")
    assert client_order_id(sleeve, STRATEGY, "AAA", "k", "ENTRY").startswith("MOMO-")


def test_target_diff_sells_the_dropout_and_adds_the_newcomer():
    sells, buys, keep = target_diff({"AAA": 1.0, "BBB": 2.0, "CCC": 0.5}, ["BBB", "CCC", "DDD"])
    assert sells == ["AAA"]
    assert buys == ["DDD"]
    assert keep == ["BBB", "CCC"]


def test_sizing_uses_sleeve_cash_not_buying_power():
    orders = size_buys(2000, 2000, ["A", "B", "C"], ["A", "B", "C"],
                       {"A": 100.0, "B": 50.0, "C": 25.0})
    assert [row["symbol"] for row in orders] == ["A", "B", "C"]
    assert sum(row["notional"] for row in orders) <= 2000.0 + 0.01
    # A $100 sleeve cannot spend account buying power.
    small = size_buys(100, 100, ["A", "B", "C"], ["A", "B", "C"],
                      {"A": 40.0, "B": 40.0, "C": 40.0})
    assert sum(row["notional"] for row in small) <= 100.0 + 0.01
    assert size_buys(0, 2000, ["A"], ["A"], {"A": 10.0}) == []


def test_week_open_is_the_first_session_of_the_week():
    assert is_week_open(["2026-12-04", "2026-12-07", "2026-12-08"], "2026-12-07")
    assert not is_week_open(["2026-12-04", "2026-12-07", "2026-12-08"], "2026-12-08")
    # Monday is missing, so Tuesday is the first session of that week.
    assert is_week_open(["2026-12-04", "2026-12-08"], "2026-12-08")


def test_rank_ignores_todays_close():
    dates, panel = _panel()
    mondays = [day for day in dates if date.fromisoformat(day).weekday() == 0]
    today = mondays[-1]
    sleeve = SleeveConfig(ROOT)
    first = targets_for(panel, today, sleeve.variant, sleeve.rules())
    assert first["targets"] == ["WIN1", "WIN2", "WIN3"]
    index = first["index"]
    panel.closes["WIN1"][index] = 1.0
    again = targets_for(panel, today, sleeve.variant, sleeve.rules())
    assert again["targets"] == first["targets"]
    panel.closes["WIN1"][index - 21] = 1.0
    changed = targets_for(panel, today, sleeve.variant, sleeve.rules())
    assert changed["targets"][0] != "WIN1"


def test_fills_are_tagged_and_a_desk_fill_is_not_the_sleeve(tmp_path):
    sleeve = SleeveConfig(ROOT)
    journal = Journal(str(tmp_path / "momo.sqlite3"), sleeve)
    journal.event("BROKER_FILL", {
        "client_order_id": "MOMO-abc", "filled_qty": 1.5, "delta_qty": 1.5,
        "filled_avg_price": 20.0, "side": "buy", "series": "momo-sleeve",
    }, STRATEGY, "AAA")
    journal.event("BROKER_FILL", {
        "client_order_id": "SPD-desk", "filled_qty": 10, "delta_qty": 10,
        "filled_avg_price": 20.0, "side": "buy",
    }, "STOCK", "AAA")
    state = sleeve_state(journal, sleeve.capital)
    assert state["qty"] == {"AAA": 1.5}
    assert state["cash"] == pytest.approx(2000 - 30.0)
    assert attribute(1.5, 11.5) == {"sleeve": 1.5, "broker": 11.5, "other": 10.0}
    kept = RP.performance_events(journal)
    assert [row["strategy"] for row in kept] == ["STOCK"]
    assert all(row["strategy"] != STRATEGY for row in kept)


def test_dry_run_submits_nothing_and_non_paper_is_refused(tmp_path, monkeypatch):
    dates, panel = _panel()
    today = [day for day in dates if date.fromisoformat(day).weekday() == 0][-1]
    sleeve = SleeveConfig(ROOT)
    journal = Journal(str(tmp_path / "momo.sqlite3"), sleeve)
    writer = _Writer()
    summary = run_sleeve(
        sleeve, journal, panel, today=today, sessions=dates, submit=False, writer=writer,
        buying_power=1_000_000)
    assert writer.submits == []
    assert summary["dry_run"] is True
    assert summary["submitted"] is False
    assert summary["orders"]
    assert sum(order["notional"] for order in summary["orders"]) <= 2000.0 + 0.05
    monkeypatch.setattr("sakibdesk.alpaca.PAPER_TRADING_HOST", "https://api.alpaca.markets")
    with pytest.raises(Exception) as caught:
        run_sleeve(sleeve, journal, panel, today=today, sessions=dates, submit=True, writer=writer)
    assert "paper" in str(caught.value).lower()
    assert writer.submits == []


def test_submit_uses_the_momo_prefix_and_a_later_day_only_reconciles(tmp_path):
    dates, panel = _panel()
    monday = [day for day in dates if date.fromisoformat(day).weekday() == 0][-1]
    tuesday = (date.fromisoformat(monday) + timedelta(days=1)).isoformat()
    sleeve = SleeveConfig(ROOT)
    journal = Journal(str(tmp_path / "momo.sqlite3"), sleeve)
    writer = _Writer()
    opened = datetime(2026, 12, 7, 14, 0, tzinfo=timezone.utc)
    summary = run_sleeve(
        sleeve, journal, panel, today=monday, sessions=dates, submit=True, writer=writer,
        now=opened, session_open=opened - timedelta(hours=1))
    assert summary["submitted"] is True
    assert writer.submits
    assert all(body["client_order_id"].startswith("MOMO-") for body in writer.submits)
    assert all(body["type"] == "market" and body["time_in_force"] == "day" for body in writer.submits)
    sent = len(writer.submits)
    later = run_sleeve(
        sleeve, journal, panel, today=tuesday, sessions=dates, submit=True, writer=writer,
        now=opened + timedelta(days=1), session_open=opened + timedelta(days=1, hours=-1))
    assert later["reason"] == "reconcile_only"
    assert len(writer.submits) == sent


def test_notification_retry_does_not_resend_the_order(tmp_path):
    sleeve = SleeveConfig(ROOT)
    journal = Journal(str(tmp_path / "momo.sqlite3"), sleeve)
    eid = journal.event("MOMO_FILL", {"series": "momo-sleeve", "symbol": "AAA"}, STRATEGY, "AAA")
    from sakibdesk.momo import notify_event
    notify_event(journal, eid, {"kind": "MOMO_FILL"})
    sends = []

    class Session:
        def post(self, *args, **kwargs):
            sends.append(kwargs.get("json") or args)
            class Response:
                status_code = 500
            return Response()

    writer = _Writer()
    first = RP.deliver(journal, "https://hook.example/notify", "token", session=Session())
    second = RP.deliver(journal, "https://hook.example/notify", "token", session=Session(),
                        now=journal.clock() + timedelta(hours=2))
    assert first["sent"] == 0
    assert writer.submits == []
    assert second["sent"] == 0
    assert len(sends) == 2


def test_cli_dry_run_and_non_paper_submit_send_nothing(monkeypatch):
    import desk
    made = []
    monkeypatch.setattr(
        "sakibdesk.alpaca.PaperWriter",
        lambda *_a, **_k: made.append("writer") or (_ for _ in ()).throw(AssertionError("writer")))
    journal = os.path.join(ROOT, "data", "journal.sqlite3")
    before = os.path.exists(journal)
    monkeypatch.setattr("sakibdesk.momo.cache_panel", lambda root, today: (None, ["MISSING"], []))
    code = desk.main(["momo"])
    assert code == 2
    assert made == []
    assert os.path.exists(journal) == before
    monkeypatch.setattr("sakibdesk.alpaca.PAPER_TRADING_HOST", "https://api.alpaca.markets")
    assert desk.main(["momo", "--submit"]) == 2
    assert made == []
    assert Config(ROOT).config_hash == HASH


def test_open_buy_reserves_sleeve_cash(tmp_path):
    sleeve = SleeveConfig(ROOT)
    journal = Journal(str(tmp_path / "momo.sqlite3"), sleeve)
    now = "2026-12-07T15:00:00Z"
    journal.db.execute(
        "INSERT INTO intents(client_order_id,created_utc,strategy,symbol,side,qty,purpose,body,status,"
        "filled_qty,strategy_version,config_hash,attempt,updated_utc) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("MOMO-open", now, STRATEGY, "AAA", "buy", 10, "ENTRY", "{}", "accepted",
         0, sleeve.strategy_version, sleeve.config_hash, 0, now))
    assert reserved_buy_notional(journal, {"AAA": 20.0}) == pytest.approx(200.0)
