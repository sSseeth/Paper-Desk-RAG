"""Paper-only momentum sleeve. Not the desk strategy.

The rule is the rotating research winner rot_n3_lb12_1_none: top 3 of a
20-name watchlist, 12-1 momentum, no regime filter, equal weight, with the
same liquidity filter. It trades only on the Alpaca paper host, through the
existing order writer. Dry run is the default and submits nothing.

Sleeve cash starts at the configured virtual capital. Sizing uses that cash
plus the sleeve's own confirmed positions. It does not use account buying
power. Positions change only when the broker confirms a fill.
"""

import hashlib
import json
import math
import os
from datetime import date, datetime, timezone

from sakibdesk.backtest.data import load_cache
from sakibdesk.backtest.rotating import (
    BY_VARIANT,
    Rules,
    RankBook,
    build_panel,
    holdings_for,
    load_universe,
    rank_symbols_of,
    research_universe,
    rotation_diff,
)
from sakibdesk.config import Config
from sakibdesk.journal import Journal
from sakibdesk.orders import FINAL_STATES, OrderManager

PAPER_HOST = "https://paper-api.alpaca.markets"
STRATEGY = "MOMO3"
SERIES = "momo-sleeve"
RULE_ID = "rot_n3_lb12_1_none"


class PaperEndpointError(RuntimeError):
    """Raised when the trading host is not the Alpaca paper endpoint."""


class SleeveConfig:
    """Sleeve settings and hash. This is not the desk config hash."""

    def __init__(self, root):
        self.root = root
        self.path = os.path.join(root, "momo.json")
        with open(self.path, "rb") as handle:
            raw = handle.read()
        self.doc = json.loads(raw)
        if self.doc.get("rule_id") != RULE_ID:
            raise ValueError("momo.json rule_id must be " + RULE_ID)
        if self.doc.get("paper_host") != PAPER_HOST:
            raise PaperEndpointError(
                "Refused: momo.json does not name the Alpaca paper host. Nothing was sent.")
        self.config_hash = hashlib.sha256(raw).hexdigest()[:16]
        self.strategy_version = self.doc["strategy_version"]
        self.order_id_prefix = self.doc["order_id_prefix"]
        self.feed_profile = "MOMO_PAPER"
        self.capital = float(self.doc["capital"])
        self.policy = {
            "experiment_id": self.doc["experiment_id"],
            "capital": {"initial": self.capital, "stock": self.capital, "wheel": 0.0},
        }

    @property
    def variant(self):
        spec = BY_VARIANT.get(self.doc["rule_id"])
        if spec is None:
            raise ValueError("rotating grid has no " + self.doc["rule_id"])
        return spec

    def rules(self):
        return Rules(
            watchlist_size=int(self.doc["watchlist"]),
            liquidity_window=int(self.doc["liquidity_window"]),
            min_price=float(self.doc["min_price"]),
            min_dollar=float(self.doc["min_median_dollar_volume"]),
        )


def assert_paper_endpoint(host=None, clients=()):
    """Refuse to start unless every trading client is the paper host.

    `host` defaults to the Alpaca module constant, so a test can point that
    constant at another host and this check still fails closed.
    """
    from sakibdesk import alpaca
    live = alpaca.PAPER_TRADING_HOST if host is None else host
    if live != PAPER_HOST:
        raise PaperEndpointError(
            "Refused: the trading endpoint is not the Alpaca paper host. Nothing was sent.")
    for client in clients:
        http = getattr(client, "http", None)
        seen = getattr(http, "host", None)
        if seen is not None and seen != PAPER_HOST:
            raise PaperEndpointError(
                "Refused: a trading client is not on the Alpaca paper host. Nothing was sent.")
    return live


def journal_path(root):
    return os.path.join(root, "data", "momo", "journal.sqlite3")


def lock_path(root):
    return os.path.join(root, "data", "momo", "sleeve.lock")


def is_week_open(sessions, today):
    """True when `today` is the first listed session of its ISO week."""
    dates = []
    for item in sessions or []:
        dates.append(item["date"] if isinstance(item, dict) else str(item))
    if today not in dates:
        return False
    index = dates.index(today)
    if index == 0:
        return True
    prev = date.fromisoformat(dates[index - 1]).isocalendar()[:2]
    return date.fromisoformat(today).isocalendar()[:2] != prev


def decision_index(panel, today):
    """Index whose closes are strictly before `today`.

    When today's bar is already in the panel, that close is not read. When
    it is not, every completed close is used.
    """
    if today in panel.index:
        return panel.index[today]
    return len(panel.dates)


def targets_for(panel, today, variant, rules=None):
    """Top N of the liquid watchlist. Regime is not applied for this rule."""
    rules = rules or Rules()
    index = decision_index(panel, today)
    scored = RankBook(panel, rules).ranked(variant.lookback, variant.skip, index)
    ranked = [symbol for _value, symbol in scored]
    watch, _dropped, _added = rotation_diff([], ranked, rules.watchlist_size)
    targets = holdings_for(watch, variant.n, "none", None)
    return {
        "index": index,
        "watch": watch,
        "targets": targets,
        "scores": {symbol: value for value, symbol in scored},
    }


def completed_close(panel, symbol, index):
    """Last close strictly before the decision index."""
    column = panel.closes.get(symbol)
    if not column or index <= 0:
        return None
    price = column[index - 1]
    if price is None or price <= 0:
        return None
    return price


def fractional_shares(budget, price):
    """Six-decimal shares. A slice under $1 is not an order."""
    if budget <= 0 or price <= 0:
        return 0.0
    qty = math.floor((budget / price) * 1_000_000) / 1_000_000
    if qty * price < 1.0:
        return 0.0
    return qty


def target_diff(held_qty, targets):
    """Names to sell, names to buy, and names that stay.

    A holding leaves when it is no longer in the target list. A newcomer is
    a target the sleeve does not already hold. Stayers are not resized.
    """
    target_set = list(targets)
    sells = [symbol for symbol, qty in sorted(held_qty.items()) if qty > 1e-8 and symbol not in target_set]
    buys = [symbol for symbol in target_set if held_qty.get(symbol, 0.0) <= 1e-8]
    keep = [symbol for symbol in target_set if held_qty.get(symbol, 0.0) > 1e-8]
    return sells, buys, keep


def size_buys(cash, equity, targets, buy_symbols, prices):
    """Equal-weight newcomers, capped by sleeve cash. Buying power is not an input."""
    if not targets or not buy_symbols or cash <= 0 or equity <= 0:
        return []
    slot = float(equity) / len(targets)
    each = min(slot, float(cash) / len(buy_symbols))
    orders = []
    spent = 0.0
    for symbol in buy_symbols:
        price = prices.get(symbol)
        if not price or price <= 0:
            continue
        qty = fractional_shares(each, price)
        notional = qty * price
        if qty <= 0 or spent + notional > float(cash) + 1e-6:
            continue
        orders.append({
            "symbol": symbol, "side": "buy", "qty": qty, "price": price,
            "notional": round(notional, 2), "slot": round(slot, 2),
        })
        spent += notional
    return orders


def _payload(event):
    try:
        return json.loads(event["payload"] or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}


def sleeve_state(journal, capital):
    """Cash and shares from broker-confirmed fills only.

    A dry-run plan, an intent, and a desk order do not move this book.
    Partial fills use the cumulative average the broker reported.
    """
    cash = float(capital)
    qty = {}
    seen = {}
    for event in journal.events("BROKER_FILL"):
        if event["strategy"] != STRATEGY:
            continue
        body = _payload(event)
        cid = body.get("client_order_id") or ""
        if not str(cid).startswith("MOMO-"):
            continue
        side = body.get("side")
        filled = float(body.get("filled_qty") or 0.0)
        avg = float(body.get("filled_avg_price") or 0.0)
        prev_q, prev_avg = seen.get(cid, (0.0, 0.0))
        delta = float(body["delta_qty"]) if body.get("delta_qty") is not None else filled - prev_q
        gross = filled * avg - prev_q * prev_avg
        seen[cid] = (filled, avg)
        symbol = event["symbol"]
        if side == "buy":
            cash -= gross
            qty[symbol] = qty.get(symbol, 0.0) + delta
        elif side == "sell":
            cash += gross
            qty[symbol] = qty.get(symbol, 0.0) - delta
    held = {symbol: shares for symbol, shares in qty.items() if shares > 1e-8}
    return {"cash": cash, "qty": held}


def reserved_buy_notional(journal, prices):
    """Dollars already committed to open sleeve buys. Dry-run rows are not reserved."""
    total = 0.0
    rows = journal.db.execute(
        "SELECT symbol, qty, filled_qty, status, client_order_id FROM intents WHERE strategy=? AND side='buy'",
        (STRATEGY,)).fetchall()
    for row in rows:
        if row["status"] in FINAL_STATES:
            continue
        if not str(row["client_order_id"]).startswith("MOMO-"):
            continue
        remaining = float(row["qty"] or 0.0) - float(row["filled_qty"] or 0.0)
        price = prices.get(row["symbol"]) or 0.0
        if remaining > 0 and price > 0:
            total += remaining * price
    return total


def attribute(sleeve_qty, broker_qty):
    """Split a broker position by the sleeve's tagged shares.

    The sleeve quantity comes from MOMO- fills. The rest is not the sleeve,
    even when the symbol matches a desk holding.
    """
    sleeve = float(sleeve_qty or 0.0)
    broker = None if broker_qty is None else float(broker_qty)
    other = None if broker is None else broker - sleeve
    return {"sleeve": sleeve, "broker": broker, "other": other}


def _qty_text(qty):
    text = f"{qty:.6f}".rstrip("0").rstrip(".")
    return text or "0"


def market_order(symbol, side, qty):
    """Fractional equity order. Alpaca accepts a fractional qty as a day market order."""
    return {
        "symbol": symbol,
        "qty": _qty_text(qty),
        "side": side,
        "type": "market",
        "time_in_force": "day",
    }


def _mark_equity(cash, qty, prices):
    equity = float(cash)
    for symbol, shares in qty.items():
        price = prices.get(symbol)
        if price:
            equity += shares * price
    return equity


def _performance_marks(journal):
    rows = []
    for event in journal.events("MOMO_MARK"):
        body = _payload(event)
        if body:
            rows.append(body)
    return rows


def _comparison(marks):
    if not marks:
        return None
    first, last = marks[0], marks[-1]

    def ratio(key):
        base = first.get(key)
        now = last.get(key)
        if not base or not now or base <= 0 or now <= 0:
            return None
        return now / base - 1.0

    return {
        "start": first.get("date"),
        "sleeve_return": ratio("equity"),
        "spy_return": ratio("spy"),
        "qqq_return": ratio("qqq"),
    }


def plan_orders(state, targets, prices, broker_qty=None):
    """Sell dropouts and size newcomers. Does not submit."""
    sells, buys, keep = target_diff(state["qty"], targets)
    sell_orders = []
    for symbol in sells:
        shares = state["qty"].get(symbol, 0.0)
        broker = None if broker_qty is None else broker_qty.get(symbol)
        qty = shares if broker is None else min(shares, max(0.0, broker))
        if qty <= 1e-8:
            continue
        price = prices.get(symbol)
        sell_orders.append({
            "symbol": symbol, "side": "sell", "qty": qty, "price": price,
            "notional": None if not price else round(qty * price, 2),
            "attribution": attribute(shares, broker),
        })
    return {"sells": sell_orders, "buy_symbols": buys, "keep": keep}


def run_sleeve(sleeve, journal, panel, *, today, sessions, submit, writer=None, reader=None,
               now=None, session_open=None, prices=None, broker_qty=None, buying_power=None,
               max_polls=4, sleep=lambda _seconds: None):
    """Reconcile, and on the week's first session diff the book.

    `buying_power` is accepted so a caller cannot accidentally wire it into
    sizing: it is ignored. `submit` False never calls the writer.
    """
    del buying_power
    assert_paper_endpoint(clients=(writer, reader) if submit else (reader,) if reader else ())
    if not submit:
        writer = None
    om = OrderManager(journal, sleeve, writer=writer, reader=reader)
    fills_before = len(journal.events("BROKER_FILL"))
    if reader is not None and submit:
        om.reconcile(reader)
    elif reader is not None and not submit:
        # A dry run may look up orders. It does not resend them, because there
        # is no writer. Reconcile records a confirmed fill if the broker has one.
        om.reconcile(reader)
    state = sleeve_state(journal, sleeve.capital)
    week = is_week_open(sessions, today)
    before_open = session_open is not None and now is not None and now < session_open
    decision = targets_for(panel, today, sleeve.variant, sleeve.rules())
    index = decision["index"]
    if prices is None:
        prices = {}
        for symbol in list(decision["targets"]) + list(state["qty"]) + ["SPY", "QQQ"]:
            price = completed_close(panel, symbol, index)
            if price:
                prices[symbol] = price
    planned = plan_orders(state, decision["targets"], prices, broker_qty)
    reserved = reserved_buy_notional(journal, prices)
    free_cash = state["cash"] - reserved
    equity = _mark_equity(state["cash"], state["qty"], prices)
    buy_orders = size_buys(free_cash, equity, decision["targets"], planned["buy_symbols"], prices)
    orders = planned["sells"] + buy_orders
    placed = []
    trade = bool(week) and not before_open
    reason = "week_open"
    if not week:
        reason = "reconcile_only"
    elif before_open:
        reason = "before_the_open"
    if trade and submit and writer is not None:
        for order in planned["sells"]:
            placed.append(_place(om, sleeve, order, today))
        if reader is not None and planned["sells"]:
            for _ in range(max_polls):
                om.reconcile(reader)
                sleep(0)
        state = sleeve_state(journal, sleeve.capital)
        reserved = reserved_buy_notional(journal, prices)
        free_cash = state["cash"] - reserved
        equity = _mark_equity(state["cash"], state["qty"], prices)
        buy_orders = size_buys(free_cash, equity, decision["targets"], planned["buy_symbols"], prices)
        for order in buy_orders:
            placed.append(_place(om, sleeve, order, today))
        if reader is not None and buy_orders:
            om.reconcile(reader)
        state = sleeve_state(journal, sleeve.capital)
        orders = planned["sells"] + buy_orders
    new_fills = journal.events("BROKER_FILL")[fills_before:]
    spy = prices.get("SPY") or completed_close(panel, "SPY", index)
    qqq = prices.get("QQQ") or completed_close(panel, "QQQ", index)
    equity = _mark_equity(state["cash"], state["qty"], prices)
    mark = {
        "series": SERIES, "date": today, "equity": round(equity, 2),
        "cash": round(state["cash"], 2), "spy": spy, "qqq": qqq,
        "reason": reason,
    }
    journal.event("MOMO_MARK", mark, STRATEGY, None)
    marks = _performance_marks(journal)
    comparison = _comparison(marks)
    if comparison:
        mark["sleeve_return"] = comparison["sleeve_return"]
        mark["spy_return"] = comparison["spy_return"]
        mark["qqq_return"] = comparison["qqq_return"]
    plan_event = journal.event("MOMO_PLAN", {
        "series": SERIES, "date": today, "submit": bool(submit), "reason": reason,
        "targets": decision["targets"], "orders": _public_orders(orders),
        "cash": round(state["cash"], 2), "equity": round(equity, 2),
        "week_open": week, "before_open": before_open,
    }, STRATEGY, None)
    return {
        "submitted": bool(submit and trade and writer is not None),
        "dry_run": not submit,
        "reason": reason,
        "targets": decision["targets"],
        "watch": decision["watch"],
        "orders": _public_orders(orders),
        "placed": placed,
        "state": {"cash": state["cash"], "qty": state["qty"]},
        "equity": equity,
        "fills": [_payload(event) | {"symbol": event["symbol"], "event_id": event["event_id"]}
                  for event in new_fills if event["strategy"] == STRATEGY],
        "comparison": comparison,
        "plan_event": plan_event,
        "config_hash": sleeve.config_hash,
        "strategy_version": sleeve.strategy_version,
    }


def _public_orders(orders):
    out = []
    for order in orders:
        out.append({
            "symbol": order["symbol"], "side": order["side"], "qty": order["qty"],
            "notional": order.get("notional"), "price": order.get("price"),
        })
    return out


def _place(om, sleeve, order, today):
    body = market_order(order["symbol"], order["side"], order["qty"])
    purpose = "EXIT" if order["side"] == "sell" else "ENTRY"
    result = om.place(
        strategy=STRATEGY, symbol=order["symbol"], purpose=purpose,
        signal_key=f"{today}:{purpose}", body=body, reservations=[])
    return {"symbol": order["symbol"], "side": order["side"], "status": result.get("status"),
            "client_order_id": result.get("client_order_id")}


def notify_event(journal, event_id, payload):
    """Queue one sleeve notification. Delivery retries live in the outbox, not in the order path."""
    from sakibdesk import reports as RP
    RP.enqueue(journal, event_id, {"series": SERIES, **payload})


def load_histories(root, cfg):
    """Read the split-adjusted cache. Does not open a network connection."""
    doc = load_universe(root)
    symbols, extras = research_universe(cfg, doc)
    cache = os.path.join(root, "data", "backtest_cache")
    histories, missing = load_cache(cache, symbols)
    return histories, missing, rank_symbols_of(symbols), extras


def cache_panel(root, today):
    """Build the rank panel from the on-disk cache. None when SPY is missing."""
    cfg = Config(root)
    histories, missing, names, _extras = load_histories(root, cfg)
    if "SPY" not in histories:
        return None, missing, names
    panel = build_panel(histories, names, end=today)
    return panel, missing, names


def refresh_daily_cache(root, end, start=None):
    """Refresh split-adjusted daily bars through ``end``. Read-only. No order writer.

    The weekly note ranks from ``data/backtest_cache``. This is the same
    market-data fetch the monthly review uses. Credentials come from the
    secrets store. They are not printed.
    """
    from datetime import timedelta

    from sakibdesk.backtest.rotating import (
        WARMUP_DAYS,
        fetch_split_daily,
        load_universe,
        research_universe,
    )

    cfg = Config(root)
    doc = load_universe(root)
    symbols, _extras = research_universe(cfg, doc)
    if start is None:
        start_day = date.fromisoformat(end) - timedelta(days=WARMUP_DAYS + 365 * 6)
        start = start_day.isoformat()
    cache_dir = os.path.join(root, "data", "backtest_cache")
    return fetch_split_daily(root, symbols, start, end, cache_dir)


def write_series(root, marks, comparison):
    """Write a readable copy of the sleeve series. The journal remains the source."""
    directory = os.path.join(root, "reports", "momo")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "performance.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"series": SERIES, "marks": marks, "comparison": comparison}, handle, indent=2)
        handle.write("\n")
    return path


def broker_quantities(positions):
    """Long equity quantities from a broker position list. Options are ignored."""
    out = {}
    for row in positions or []:
        symbol = row.get("symbol")
        if not symbol or row.get("asset_class") not in (None, "us_equity"):
            continue
        if len(symbol) > 10:
            continue
        try:
            qty = float(row.get("qty") or 0.0)
        except (TypeError, ValueError):
            continue
        if qty > 0:
            out[symbol] = qty
    return out


def parse_clock(payload):
    """Return a timezone-aware timestamp from a broker clock, or None."""
    if not payload:
        return None
    text = payload.get("timestamp")
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp


def session_open_utc(calendar, today):
    from sakibdesk.calendar_util import Session
    for row in calendar or []:
        if row.get("date") == today:
            return Session(row).open
    return None
