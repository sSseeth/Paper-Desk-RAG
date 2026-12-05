"""RESEARCH rotating-watchlist momentum. Not the live strategy.

The grid is fixed. A variant is not added because a sample looked good.
The winner is the best in-sample Sharpe. The headline numbers are out of
sample. Nothing here writes the paper journal or the paper performance
series, and nothing submits an order.

The universe is today's S&P 500 constituents plus the desk's current US
watchlist. Names that left the index before the constituent file was saved
are absent. That is survivorship bias, and it pushes results upward.
"""

import math
import os
import time
from dataclasses import dataclass
from datetime import date, timedelta

from sakibdesk.backtest.candidates import select_winner
from sakibdesk.backtest.data import (
    CredentialsMissing,
    bars_from_alpaca,
    cache_path,
    load_csv,
    write_csv,
)
from sakibdesk.backtest.engine import IN_SAMPLE_FRACTION, split_sessions
from sakibdesk.backtest.metrics import summarise
from sakibdesk.backtest.report import dump_json, money, num, pct
from sakibdesk.backtest.shortterm import (
    BY_ID,
    calendar_returns,
    extreme_months,
    liquid_symbols,
    run_swing,
    symbol_contributions,
)

JSON_NAME = "rotating_report.json"
MD_NAME = "rotating_report.md"

WATCHLIST_SIZE = 20
HOLD_SIZES = (3, 5, 10)
LOOKBACKS = (
    ("20", 20, 0),
    ("60", 60, 0),
    ("120", 120, 0),
    ("12_1", 252, 21),
)
REGIMES = ("none", "cash", "spy")
MIN_PRICE = 5.0
MIN_DOLLAR_VOLUME = 20_000_000.0
LIQUIDITY_WINDOW = 20
SMA_WINDOW = 200
STOCK_BPS = 5.0
ETF_BPS = 2.0
ETFS = frozenset({"SPY", "QQQ", "RSP", "IWM"})
BENCHMARKS = ("SPY", "QQQ", "RSP")
OVERLAY_DEFAULT = 1.0
SELECT_CAPITAL = 100_000.0
PICKS_CAPITAL = 2_000.0
CAPITALS = (PICKS_CAPITAL, SELECT_CAPITAL)
WARMUP_DAYS = 700
FETCH_PACE = 0.35

SURVIVORSHIP = (
    "Survivorship caveat. The universe is the S&P 500 constituent table as "
    "published on the retrieval date, plus the desk's current US watchlist. "
    "Companies that were removed before that date are absent, including names "
    "that were delisted, acquired, or dropped after failing. A backtest on "
    "today's survivors is biased upward. This is not a historical membership "
    "file."
)
PICKS_NOTE = (
    "RESEARCH. Not a recommendation. No order is sent. "
    "Target holdings are the book the rule would own at the next weekly open, "
    "ranked on closes through the latest bar and sized at that close. "
    "The held book is what the weekly rule still owned at the latest close. "
    "It changes only at a weekly open."
)


@dataclass(frozen=True)
class Variant:
    """One pre-declared rotating variant."""

    id: str
    n: int
    lookback: int
    skip: int
    lookback_id: str
    regime: str
    title: str


@dataclass(frozen=True)
class Rules:
    """Thresholds. Tests pass a smaller window. The report uses the defaults."""

    watchlist_size: int = WATCHLIST_SIZE
    liquidity_window: int = LIQUIDITY_WINDOW
    min_price: float = MIN_PRICE
    min_dollar: float = MIN_DOLLAR_VOLUME
    sma_window: int = SMA_WINDOW


def _grid():
    """Every pre-declared combination. Tests lock the length and the ids."""
    out = []
    for n in HOLD_SIZES:
        for lookback_id, lookback, skip in LOOKBACKS:
            label = "12-1" if lookback_id == "12_1" else f"{lookback} sessions"
            for regime in REGIMES:
                out.append(Variant(
                    id=f"rot_n{n}_lb{lookback_id}_{regime}",
                    n=n,
                    lookback=lookback,
                    skip=skip,
                    lookback_id=lookback_id,
                    regime=regime,
                    title=f"Top {n} of the 20-name watchlist, {label}, regime {regime}",
                ))
    return tuple(out)


ROTATING_GRID = _grid()
BY_VARIANT = {spec.id: spec for spec in ROTATING_GRID}


def is_rotating_request(text):
    """True when the CLI asked for this grid alone.

    Combining it with another strategy name is refused. None is the shipped
    desk report, not this grid.
    """
    if text is None or not str(text).strip():
        return False
    parts = [part.strip().lower() for part in str(text).split(",") if part.strip()]
    if "rotating" not in parts:
        return False
    if parts != ["rotating"]:
        raise ValueError("rotating is a separate research grid and cannot be combined")
    return True


def load_universe(root):
    """Read the committed constituent file. The watchlist file is not modified."""
    import json
    path = os.path.join(root, "data", "sp500_constituents.json")
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    symbols = doc.get("symbols") or []
    if len(symbols) < 400:
        raise ValueError("S&P 500 constituent file is missing names")
    return doc


def research_universe(cfg, doc):
    """S&P 500 names, then desk US names that are not already in that list.

    Non-US watchlist rows are left out. SPY, QQQ, and RSP are appended for
    the regime filter and the benchmarks. They are not momentum candidates.
    """
    symbols = []
    seen = set()
    for symbol in doc.get("symbols") or []:
        if symbol not in seen:
            seen.add(symbol)
            symbols.append(symbol)
    extras = []
    for row in cfg.watchlist["names"]:
        if row.get("market") != "US" or not row.get("stock_eligible"):
            continue
        symbol = row["symbol"]
        if symbol in seen:
            continue
        seen.add(symbol)
        symbols.append(symbol)
        extras.append(symbol)
    for symbol in BENCHMARKS:
        if symbol not in seen:
            seen.add(symbol)
            symbols.append(symbol)
    return symbols, extras


def rank_symbols_of(symbols):
    """Names the weekly rank is allowed to hold. Benchmarks stay out."""
    return [symbol for symbol in symbols if symbol not in BENCHMARKS]


def score_at(closes, index, lookback, skip):
    """Trailing return from closes strictly before ``index``.

    ``index`` is the rebalance session. That session's close is not read.
    A simple lookback of L sessions is close[-1] / close[-(L+1)] - 1 on the
    prefix. The 12-1 variant uses a lookback of 252 and a skip of 21, which
    is the close 21 sessions before the last completed close over the close
    252 sessions before it. A missing endpoint makes the name ineligible
    that week only.
    """
    if closes is None or index <= 0 or lookback <= 0 or skip < 0 or lookback <= skip:
        return None
    if skip == 0:
        end_i = index - 1
        start_i = end_i - lookback
    else:
        end_i = index - skip
        start_i = index - lookback
    if start_i < 0 or end_i < 0 or end_i >= index:
        return None
    start = closes[start_i]
    end = closes[end_i]
    if start is None or end is None or start <= 0 or end <= 0:
        return None
    return end / start - 1.0


def passes_liquidity(closes, dollar_vols, index, rules=None):
    """True when the prior close and the prior dollar-volume window qualify.

    Today's close and today's volume are not read. A short window is
    ineligible for that week only.
    """
    rules = rules or Rules()
    window = rules.liquidity_window
    if closes is None or dollar_vols is None or index < window:
        return False
    price = closes[index - 1]
    if price is None or price < rules.min_price:
        return False
    sample = dollar_vols[index - window:index]
    if len(sample) < window or any(value is None for value in sample):
        return False
    ordered = sorted(sample)
    mid = window // 2
    if window % 2:
        median = ordered[mid]
    else:
        median = (ordered[mid - 1] + ordered[mid]) / 2.0
    return median >= rules.min_dollar


def regime_state(closes, index, window=SMA_WINDOW):
    """``risk_on``, ``risk_off``, or None when the average is not available.

    Uses the last ``window`` closes strictly before ``index``. Risk-off means
    the last of those closes is below the average. Equal to the average stays
    risk-on. None means the filter is inactive.
    """
    if closes is None or index < window or window < 1:
        return None
    sample = closes[index - window:index]
    if any(price is None or price <= 0 for price in sample):
        return None
    average = sum(sample) / float(window)
    return "risk_off" if sample[-1] < average else "risk_on"


def rotation_diff(previous, ranked_symbols, size):
    """New watchlist, the names that fell out, and the newcomers.

    ``ranked_symbols`` is best-first. The watchlist is the first ``size``
    names. Order follows the new rank, not the previous book.
    """
    watch = list(ranked_symbols[:size])
    seen = set(watch)
    dropped = [symbol for symbol in previous if symbol not in seen]
    added = [symbol for symbol in watch if symbol not in previous]
    return watch, dropped, added


def holdings_for(ranked_symbols, n, regime, state):
    """Top N, or the defensive book when the filter is risk-off.

    ``state`` None means the 200-day average is not available yet, so the
    filter stays inactive and the momentum book is kept. ``regime`` ``none``
    never leaves the momentum book.
    """
    top = list(ranked_symbols[:n])
    if regime == "none" or state != "risk_off":
        return top
    if regime == "cash":
        return []
    if regime == "spy":
        return ["SPY"]
    raise ValueError(f"unknown regime {regime}")


class Panel:
    """Prices aligned to the SPY session calendar. Missing bars are None."""

    def __init__(self, dates, symbols, opens, closes, dvols):
        self.dates = list(dates)
        self.index = {day: i for i, day in enumerate(self.dates)}
        self.symbols = list(symbols)
        self.opens = opens
        self.closes = closes
        self.dvols = dvols

    def session_index(self, day):
        return self.index[day]


def build_panel(histories, rank_symbols, end=None):
    """Align every rank name, plus SPY, QQQ, and RSP, to the SPY calendar.

    Sessions after ``end`` are left out so a cache that runs past the
    requested window cannot enter the rank or the current picks.
    """
    spy = histories.get("SPY")
    if spy is None or len(spy.dates) < 2:
        raise ValueError("SPY bars are required")
    dates = [day for day in spy.dates if end is None or day <= end]
    locate = {day: i for i, day in enumerate(dates)}
    width = len(dates)
    opens, closes, dvols = {}, {}, {}

    def take(symbol):
        bars = [None] * width
        closes_ = [None] * width
        volumes = [None] * width
        hist = histories.get(symbol)
        if hist is not None:
            for bar in hist.bars:
                i = locate.get(bar.date)
                if i is None:
                    continue
                bars[i] = bar.o
                closes_[i] = bar.c
                volumes[i] = bar.c * bar.v
        opens[symbol] = bars
        closes[symbol] = closes_
        dvols[symbol] = volumes

    symbols = []
    seen = set()
    for symbol in list(rank_symbols) + list(BENCHMARKS):
        if symbol in seen:
            continue
        seen.add(symbol)
        symbols.append(symbol)
        take(symbol)
    return Panel(dates, [s for s in symbols if s not in BENCHMARKS], opens, closes, dvols)


class RankBook:
    """Cached weekly ranks and regime states for one panel."""

    def __init__(self, panel, rules=None):
        self.panel = panel
        self.rules = rules or Rules()
        self._liquid_cache = {}
        self._rank = {}
        self._regime = {}

    def regime(self, index):
        if index not in self._regime:
            self._regime[index] = regime_state(
                self.panel.closes.get("SPY"), index, self.rules.sma_window)
        return self._regime[index]

    def liquid_names(self, index):
        found = self._liquid_cache.get(index)
        if found is None:
            found = set()
            for symbol in self.panel.symbols:
                if passes_liquidity(
                        self.panel.closes[symbol], self.panel.dvols[symbol],
                        index, self.rules):
                    found.add(symbol)
            self._liquid_cache[index] = found
        return found

    def ranked(self, lookback, skip, index):
        key = (lookback, skip, index)
        found = self._rank.get(key)
        if found is not None:
            return found
        liquid = self.liquid_names(index)
        scored = []
        for symbol in liquid:
            value = score_at(self.panel.closes[symbol], index, lookback, skip)
            if value is None:
                continue
            scored.append((value, symbol))
        scored.sort(key=lambda item: (-item[0], item[1]))
        self._rank[key] = scored
        return scored


def _iso(day):
    return date.fromisoformat(str(day)[:10]).isocalendar()[:2]


# How often the book is rebuilt. Weekly is the live research rule.
CADENCES = ("session", "2session", "3session", "weekly", "2week", "monthly")


def rebalance_due(cadence, day, prev, session_index, week_index):
    """True when this session is a rebalance for `cadence`.

    `session_index` counts sessions in the slice, starting at 0.
    `week_index` counts ISO weeks in the slice, starting at 0. It advances
    on the first session of each new week. Monthly uses the first session
    of each calendar month. A missing Monday is already absent from the
    session list, so the next session is the week's first open.
    """
    if cadence == "session":
        return True
    if cadence == "2session":
        return session_index % 2 == 0
    if cadence == "3session":
        return session_index % 3 == 0
    new_week = prev is None or _iso(day) != _iso(prev)
    if cadence == "weekly":
        return new_week
    if cadence == "2week":
        return new_week and week_index % 2 == 0
    if cadence == "monthly":
        return prev is None or str(day)[:7] != str(prev)[:7]
    raise ValueError("unknown cadence " + str(cadence))


def _bps(symbol, cost_mult):
    base = ETF_BPS if symbol in ETFS else STOCK_BPS
    return base * cost_mult


def _fill(raw, side, bps):
    return raw * (1.0 + side * bps / 10000.0)


def _shares(cash, price, fractional, overlay):
    budget = cash - overlay
    if budget <= 0 or price <= 0:
        return 0
    if fractional:
        qty = math.floor((budget / price) * 1_000_000) / 1_000_000
        if qty * price < 1.0:
            return 0
        return qty
    whole = math.floor(budget / price)
    return whole if whole >= 1 else 0


def _px(panel, symbol, index, field):
    series = panel.opens if field == "o" else panel.closes
    column = series.get(symbol)
    if column is None or index < 0 or index >= len(column):
        return None
    price = column[index]
    if price is None or price <= 0:
        return None
    return price


def _sell_qty(positions, trades, symbol, qty, raw, today, cost_mult, overlay):
    """Sell ``qty`` at ``raw``. Returns the cash credit."""
    pos = positions[symbol]
    qty = min(float(qty), pos["qty"])
    if qty <= 0 or raw <= 0:
        return 0.0
    if pos["qty"] - qty <= 1e-8 or (pos["qty"] - qty) * raw < 1.0:
        qty = pos["qty"]
    bps = _bps(symbol, cost_mult)
    fee = overlay * cost_mult
    exit_px = _fill(raw, -1, bps)
    portion = qty / pos["qty"]
    basis = pos["spent"] * portion
    credit = qty * exit_px - fee
    pnl = credit - basis
    pos["qty"] -= qty
    pos["spent"] -= basis
    if pos["qty"] <= 1e-8:
        positions.pop(symbol, None)
    trades.append({
        "symbol": symbol,
        "session": pos["session"],
        "closed": today,
        "pnl": round(pnl, 4),
        "qty": qty,
        "entry": pos["entry"],
        "exit": exit_px,
        "notional": qty * exit_px,
        "cost": fee + abs(raw - exit_px) * qty,
        "fee": fee,
    })
    return credit


def _buy(positions, trades, symbol, raw, today, budget, fractional, cost_mult, overlay):
    """Buy with at most ``budget`` dollars. Returns the cash spent."""
    if raw <= 0 or budget <= 0:
        return 0.0
    bps = _bps(symbol, cost_mult)
    fee = overlay * cost_mult
    entry = _fill(raw, 1, bps)
    qty = _shares(budget, entry, fractional, fee)
    if qty <= 0:
        return 0.0
    spent = qty * entry + fee
    if symbol in positions:
        pos = positions[symbol]
        total = pos["qty"] + qty
        pos["entry"] = (pos["entry"] * pos["qty"] + entry * qty) / total
        pos["qty"] = total
        pos["spent"] += spent
    else:
        positions[symbol] = {
            "qty": qty, "entry": entry, "spent": spent, "session": today,
        }
    trades.append({
        "symbol": symbol, "session": today, "closed": None, "pnl": None,
        "qty": qty, "entry": entry,         "notional": qty * entry,
        "cost": fee + abs(entry - raw) * qty, "fee": fee, "side": "buy",
    })
    return spent


def _mark(cash, positions, panel, index):
    equity = cash
    for symbol, pos in positions.items():
        price = _px(panel, symbol, index, "c")
        if price is None:
            price = pos["entry"]
        equity += pos["qty"] * price
    return equity


def _snapshot(positions, panel, index, day):
    rows = []
    for symbol in sorted(positions):
        pos = positions[symbol]
        price = _px(panel, symbol, index, "c") if index is not None else None
        if price is None:
            price = pos["entry"]
        rows.append({
            "symbol": symbol,
            "shares": pos["qty"],
            "last_close": price,
            "dollars": round(pos["qty"] * price, 2),
            "entry": pos["entry"],
        })
    rows.sort(key=lambda row: (-row["dollars"], row["symbol"]))
    return {"date": day, "positions": rows}


def simulate(panel, variant, sessions, capital, fractional, cost_mult, overlay,
             book, rules=None, cadence="weekly", signal_index_of=None, clocks=None,
             forced_exits=None, blocked=None):
    """Rebalance on `cadence`. Each slice starts flat.

    The default cadence is the first session of each ISO week. Sells happen
    before buys. A name that leaves the top N is sold at the open. Stayers
    are resized to equal weight. The sample-end flatten marks open P&L; the
    snapshot is the book before that flatten. `signal_index_of(day)` can
    point an intraday bar at the daily rank index. The rank and the regime
    both use that index, so neither reads the rebalance bar's close.
    `clocks` is an optional set of HH:MM strings. When it is set, the book
    marks every session and rebalances only at those times.
    `forced_exits` maps a session date to ``(symbol, price)`` pairs. A held
    name is sold that morning even between scheduled rebalances. A price of
    zero wipes the position. `blocked(day)` returns symbols that cannot be
    bought that day, which keeps a name from being rebought on its exit.
    """
    rules = rules or book.rules
    cash = float(capital)
    positions = {}
    trades = []
    curve = []
    cost_total = 0.0
    traded = 0.0
    held_marks = 0
    min_cash = cash
    prev = None
    last_watch = []
    last_targets = []
    last_rebalance = None
    last_state = None
    rebalances = []

    def _rebalance(day, index):
        nonlocal cash, cost_total, traded, last_watch, last_targets
        nonlocal last_rebalance, last_state
        signal_index = signal_index_of(day) if signal_index_of else index
        scored = book.ranked(variant.lookback, variant.skip, signal_index)
        symbols = [symbol for _value, symbol in scored]
        watch, _dropped, _added = rotation_diff([], symbols, rules.watchlist_size)
        state = book.regime(signal_index)
        targets = holdings_for(watch, variant.n, variant.regime, state)
        if blocked is not None:
            denied = blocked(day)
            if denied:
                targets = [symbol for symbol in targets if symbol not in denied]
        last_watch = watch
        last_targets = list(targets)
        last_rebalance = day
        last_state = state
        start = len(trades)
        opens = {}
        tradable = []
        for symbol in targets:
            price = _px(panel, symbol, index, "o")
            if price is None:
                continue
            opens[symbol] = price
            tradable.append(symbol)
        equity = cash
        for symbol, pos in positions.items():
            price = _px(panel, symbol, index, "o") or pos["entry"]
            equity += pos["qty"] * price
        slot = (equity / len(tradable)) if tradable else 0.0
        for symbol in list(positions):
            price = _px(panel, symbol, index, "o")
            if price is None:
                continue
            if symbol not in tradable:
                credit = _sell_qty(
                    positions, trades, symbol, positions[symbol]["qty"], price,
                    day, cost_mult, overlay)
                cash += credit
            else:
                value = positions[symbol]["qty"] * price
                excess = value - slot
                if excess > overlay * cost_mult:
                    credit = _sell_qty(
                        positions, trades, symbol, excess / price, price, day,
                        cost_mult, overlay)
                    cash += credit
        if cash < 0:
            cash = 0.0
        for symbol in tradable:
            price = opens[symbol]
            held = positions[symbol]["qty"] * price if symbol in positions else 0.0
            gap = slot - held
            if gap <= overlay * cost_mult:
                continue
            spent = _buy(
                positions, trades, symbol, price, day, min(cash, gap),
                fractional, cost_mult, overlay)
            cash -= spent
        if cash < 0:
            cash = 0.0
        for trade in trades[start:]:
            traded += abs(trade.get("notional") or 0.0)
            cost_total += trade.get("cost") or 0.0
        rebalances.append({
            "date": day, "watch": list(watch), "targets": list(tradable), "state": state,
        })

    session_index = 0
    week_index = 0
    for day in sessions:
        index = panel.index.get(day)
        if index is None:
            continue
        if prev is not None and _iso(day) != _iso(prev):
            week_index += 1
        for symbol, price in (forced_exits or {}).get(day) or ():
            if symbol not in positions:
                continue
            if price is None or price <= 0:
                pos = positions.pop(symbol)
                fee = overlay * cost_mult
                cash -= fee
                trades.append({
                    "symbol": symbol, "session": pos["session"], "closed": day,
                    "pnl": round(-pos["spent"] - fee, 4), "qty": pos["qty"],
                    "entry": pos["entry"], "exit": 0.0, "notional": 0.0,
                    "cost": fee, "fee": fee, "side": "delist",
                })
                cost_total += fee
            else:
                credit = _sell_qty(
                    positions, trades, symbol, positions[symbol]["qty"], price,
                    day, cost_mult, overlay)
                cash += credit
                traded += abs(trades[-1].get("notional") or 0.0)
                cost_total += trades[-1].get("cost") or 0.0
        if cash < 0:
            cash = 0.0
        due = rebalance_due(cadence, day, prev, session_index, week_index)
        if clocks is not None:
            due = str(day)[11:16] in clocks
        if due:
            _rebalance(day, index)
        session_index += 1
        if positions:
            held_marks += 1
        curve.append({"date": day, "equity": round(_mark(cash, positions, panel, index), 2)})
        min_cash = min(min_cash, cash)
        prev = day

    snap_index = panel.index.get(sessions[-1]) if sessions else None
    snapshot = _snapshot(positions, panel, snap_index, sessions[-1] if sessions else None)
    snapshot["watch"] = list(last_watch)
    snapshot["targets"] = list(last_targets)
    snapshot["rebalance"] = last_rebalance
    snapshot["regime"] = last_state
    if sessions and positions:
        last = sessions[-1]
        index = panel.index.get(last)
        for symbol in list(positions):
            price = _px(panel, symbol, index, "c") if index is not None else None
            if price is None:
                continue
            credit = _sell_qty(
                positions, trades, symbol, positions[symbol]["qty"], price, last,
                cost_mult, overlay)
            cash += credit
            traded += abs(trades[-1].get("notional") or 0.0)
            cost_total += trades[-1].get("cost") or 0.0
        if curve:
            curve[-1]["equity"] = round(cash, 2)
    closed = [trade for trade in trades if trade.get("pnl") is not None]
    metrics = summarise(capital, sessions[0] if sessions else "1970-01-01", curve, closed)
    years = 0.0
    if len(sessions) >= 2:
        start_day = str(sessions[0])[:10]
        end_day = str(sessions[-1])[:10]
        years = (date.fromisoformat(end_day) - date.fromisoformat(start_day)).days / 365.25
    avg_equity = (sum(point["equity"] for point in curve) / len(curve)) if curve else float(capital)
    turnover = (traded / 2.0) / avg_equity / years if avg_equity and years > 0 else None
    status = "ok" if closed else "no_signal"
    return {
        "status": status,
        "capital": float(capital),
        "start": sessions[0] if sessions else None,
        "end": sessions[-1] if sessions else None,
        "curve": curve,
        "trades": closed,
        "costs": {"total": round(cost_total, 2)},
        "traded_dollars": round(traded, 2),
        "turnover": turnover,
        "avg_exposure": (held_marks / len(sessions)) if sessions else 0.0,
        "metrics": metrics,
        "snapshot": snapshot,
        "rebalances": rebalances,
        "min_cash": min_cash,
        "total_fees": round(sum(float(trade.get("fee") or 0.0) for trade in trades), 2),
    }


def _eligible(run):
    if not run or run.get("status") != "ok":
        return False
    metrics = run.get("metrics") or {}
    invested = bool(run.get("trades")) or (run.get("avg_exposure") or 0.0) > 0.0
    return invested and metrics.get("sharpe") is not None


def _public_metrics(run):
    metrics = (run or {}).get("metrics") or {}
    return {
        "total_return": metrics.get("total_return"),
        "annualised_return": metrics.get("annualised_return"),
        "sharpe": metrics.get("sharpe"),
        "max_drawdown": metrics.get("max_drawdown"),
        "trades": metrics.get("trades"),
        "end_equity": metrics.get("end_equity"),
        "turnover": None if run is None else run.get("turnover"),
        "total_fees": None if run is None else run.get("total_fees"),
        "status": None if run is None else run.get("status"),
    }


def _buy_hold(panel, symbol, sessions, capital, fractional, cost_mult, overlay):
    """Buy the first open and sell the last close. ETF costs."""
    marks = []
    for day in sessions:
        index = panel.index.get(day)
        if index is None:
            continue
        opened = _px(panel, symbol, index, "o")
        closed = _px(panel, symbol, index, "c")
        if opened is None or closed is None:
            continue
        marks.append((day, opened, closed))
    if len(marks) < 2:
        return None
    bps = _bps(symbol, cost_mult)
    fee = overlay * cost_mult
    entry = _fill(marks[0][1], 1, bps)
    qty = _shares(capital, entry, fractional, fee)
    curve = []
    if qty <= 0:
        for day, _opened, _closed in marks:
            curve.append({"date": day, "equity": round(float(capital), 2)})
        trades = []
        traded = 0.0
    else:
        cash = float(capital) - qty * entry - fee
        last = len(marks) - 1
        exit_px = None
        for i, (day, _opened, closed) in enumerate(marks):
            if i == last:
                exit_px = _fill(closed, -1, bps)
                equity = cash + qty * exit_px - fee
            else:
                equity = cash + qty * closed
            curve.append({"date": day, "equity": round(equity, 2)})
        pnl = qty * (exit_px - entry) - 2.0 * fee
        trades = [{
            "symbol": symbol, "session": marks[0][0], "closed": marks[-1][0],
            "pnl": round(pnl, 4), "qty": qty, "entry": entry, "exit": exit_px,
        }]
        traded = qty * entry + qty * exit_px
    metrics = summarise(capital, marks[0][0], curve, trades)
    years = (date.fromisoformat(marks[-1][0]) - date.fromisoformat(marks[0][0])).days / 365.25
    avg = sum(point["equity"] for point in curve) / len(curve)
    turnover = (traded / 2.0) / avg / years if avg and years > 0 else None
    return {
        "status": "ok" if trades else "no_signal",
        "capital": float(capital),
        "curve": curve,
        "trades": trades,
        "turnover": turnover,
        "avg_exposure": 1.0 if trades else 0.0,
        "metrics": metrics,
        "total_fees": round((2.0 * fee) if qty > 0 else 0.0, 2),
        "start": marks[0][0],
        "end": marks[-1][0],
    }


def _detail(run, capital, oos_start):
    if not run or not run.get("curve"):
        return None
    timing = calendar_returns(run["curve"], capital, run["start"], oos_start)
    best, worst = extreme_months(timing["months"], 5)
    contrib = symbol_contributions(run.get("trades"))
    metrics = run.get("metrics") or {}
    return {
        "capital": capital,
        "metrics": _public_metrics(run),
        "max_drawdown": metrics.get("max_drawdown"),
        "turnover": run.get("turnover"),
        "years": timing["years"],
        "best_months": best,
        "worst_months": worst,
        "top3": contrib.get("top3"),
        "top3_share": contrib.get("top3_share"),
        "top3_pnl": contrib.get("top3_pnl"),
        "by_symbol": (contrib.get("by_symbol") or [])[:10],
        "total_pnl": contrib.get("total_pnl"),
    }


def _allocate(capital, rows, fractional, cost_mult, overlay):
    """Equal-weight dollars and shares at each row's last close."""
    if not rows:
        return []
    slot = float(capital) / len(rows)
    out = []
    for row in rows:
        price = row["last_close"]
        bps = _bps(row["symbol"], cost_mult)
        fill = _fill(price, 1, bps)
        qty = _shares(slot, fill, fractional, overlay * cost_mult)
        out.append({
            "symbol": row["symbol"],
            "trailing_return": row.get("trailing_return"),
            "last_close": price,
            "shares": qty,
            "dollars": round(qty * price, 2),
            "slot": round(slot, 2),
        })
    return out


def current_picks(panel, variant, book, rules, capital, fractional, overlay, snapshot):
    """Rank through the latest close and size a $capital book at that close."""
    if not panel.dates:
        return None
    last = len(panel.dates) - 1
    # index last+1 reads every close, including the latest bar.
    scored = book.ranked(variant.lookback, variant.skip, last + 1)
    symbols = [symbol for _value, symbol in scored]
    watch, _dropped, _added = rotation_diff([], symbols, rules.watchlist_size)
    state = book.regime(last + 1)
    targets = holdings_for(watch, variant.n, variant.regime, state)
    scores = {symbol: value for value, symbol in scored}
    watch_rows = []
    for symbol in watch:
        price = _px(panel, symbol, last, "c")
        watch_rows.append({
            "symbol": symbol,
            "trailing_return": scores.get(symbol),
            "last_close": price,
            "held": symbol in targets,
        })
    target_rows = []
    for symbol in targets:
        price = _px(panel, symbol, last, "c")
        if price is None:
            continue
        target_rows.append({
            "symbol": symbol,
            "trailing_return": scores.get(symbol),
            "last_close": price,
        })
    allocated = _allocate(capital, target_rows, fractional, 1.0, overlay)
    return {
        "variant": variant.id,
        "title": variant.title,
        "as_of": panel.dates[last],
        "regime_at_latest_close": state or "unavailable",
        "regime_rule": variant.regime,
        "note": PICKS_NOTE,
        "watchlist": watch_rows,
        "target_holdings": allocated,
        "target_cash": round(capital - sum(row["dollars"] for row in allocated), 2),
        "held_book": snapshot,
        "held_regime_at_last_rebalance": (snapshot or {}).get("regime") or "unavailable",
        "last_rebalance": (snapshot or {}).get("rebalance"),
    }


def _run_cached(store, key, fn):
    if key not in store:
        store[key] = fn()
    return store[key]


def _resolve_capitals(requested):
    """Report capitals. Ranking still uses $100,000 when the list omits it."""
    from sakibdesk.backtest.cli import default_capitals
    source = list(requested) if requested else default_capitals(SELECT_CAPITAL)
    values = []
    for value in source:
        value = float(value)
        if value > 0 and value not in values:
            values.append(value)
    if SELECT_CAPITAL not in values:
        values.append(SELECT_CAPITAL)
    return values


def run_rotating_report(histories, cfg, doc, sessions, rank_symbols, extras, missing,
                        fractional=True, walk_forward=True, overlay=None, rules=None,
                        capitals=None):
    """Walk-forward the grid at the shared capital range and build the report."""
    rules = rules or Rules()
    overlay = OVERLAY_DEFAULT if overlay is None else float(overlay)
    capitals = _resolve_capitals(capitals)
    panel = build_panel(histories, rank_symbols, end=sessions[-1] if sessions else None)
    book = RankBook(panel, rules)
    trade = [day for day in sessions if day in panel.index]
    parts = split_sessions(trade, IN_SAMPLE_FRACTION) if walk_forward and len(trade) >= 2 else None
    oos_start = parts[1][0] if parts else None
    slices = {"full": trade}
    if parts:
        slices["in_sample"] = parts[0]
        slices["out_of_sample"] = parts[1]
    cache = {}
    headline = "out_of_sample" if parts else "full"

    def run(spec, capital, cost_mult, which, charge=None):
        fee = overlay if charge is None else float(charge)
        key = (spec.id, float(capital), float(cost_mult), which, fee)
        return _run_cached(cache, key, lambda: simulate(
            panel, spec, slices[which], capital, fractional, cost_mult, fee, book, rules))

    selection_rows = []
    ranked = []
    for spec in ROTATING_GRID:
        per_capital = []
        for capital in capitals:
            path = run(spec, capital, 1.0, headline)
            metrics = _public_metrics(path)
            per_capital.append({"capital": capital, "cost": "1x", **metrics})
        by_capital = {row["capital"]: row for row in per_capital}
        inn = run(spec, SELECT_CAPITAL, 1.0, "in_sample") if parts else run(
            spec, SELECT_CAPITAL, 1.0, "full")
        oos_m = by_capital[SELECT_CAPITAL]
        if PICKS_CAPITAL in by_capital:
            small_m = by_capital[PICKS_CAPITAL]
        else:
            small_path = run(spec, PICKS_CAPITAL, 1.0, headline)
            small_m = _public_metrics(small_path)
        inn_m = _public_metrics(inn)
        selection_rows.append({
            "id": spec.id,
            "sharpe": inn_m["sharpe"],
            "annualised_return": inn_m["annualised_return"],
            "max_drawdown": inn_m["max_drawdown"],
            "eligible": _eligible(inn),
        })
        ranked.append({
            "id": spec.id,
            "title": spec.title,
            "n": spec.n,
            "lookback": spec.lookback_id,
            "regime": spec.regime,
            "in_sample_sharpe": inn_m["sharpe"],
            "in_sample_return": inn_m["total_return"],
            "sharpe": oos_m["sharpe"],
            "cagr": oos_m["annualised_return"],
            "max_drawdown": oos_m["max_drawdown"],
            "total_return": oos_m["total_return"],
            "total_return_2000": small_m["total_return"],
            "sharpe_2000": small_m["sharpe"],
            "max_drawdown_2000": small_m["max_drawdown"],
            "turnover": oos_m["turnover"],
            "trades": oos_m["trades"],
            "total_fees": oos_m.get("total_fees"),
            "eligible_in_sample": _eligible(inn),
            "by_capital": per_capital,
        })
    selected = select_winner(selection_rows)
    regime_rows = [row for row in selection_rows if BY_VARIANT[row["id"]].regime != "none"]
    regime_selected = select_winner(regime_rows)
    ranked.sort(key=lambda row: (
        -(row["sharpe"] if row["sharpe"] is not None else -1e9),
        row["id"],
    ))
    for row in ranked:
        row["selected"] = row["id"] == selected
        row["selected_regime"] = row["id"] == regime_selected

    def pack(spec):
        if spec is None:
            return None
        out = {"id": spec.id, "title": spec.title, "by_capital": []}
        for capital in (PICKS_CAPITAL, SELECT_CAPITAL):
            path = run(spec, capital, 1.0, "full")
            out["by_capital"].append(_detail(path, capital, oos_start))
        return out

    chosen = BY_VARIANT.get(selected) if selected else None
    regime_spec = BY_VARIANT.get(regime_selected) if regime_selected else None
    detail = {}
    if chosen is not None:
        detail[chosen.id] = pack(chosen)
    if regime_spec is not None and regime_spec.id not in detail:
        detail[regime_spec.id] = pack(regime_spec)

    doubled = []
    capital_costs = []
    seen_specs = set()
    cost_modes = (("1x", 1.0, None), ("2x", 2.0, None), ("no_overlay", 1.0, 0.0))

    def _cost_line(book_id, capital, mode, path):
        metrics = _public_metrics(path)
        return {
            "id": book_id,
            "capital": capital,
            "cost": mode,
            "sample": headline,
            "total_return": metrics.get("total_return"),
            "cagr": metrics.get("annualised_return"),
            "max_drawdown": metrics.get("max_drawdown"),
            "total_fees": metrics.get("total_fees"),
        }

    for spec in (chosen, regime_spec):
        if spec is None or spec.id in seen_specs:
            continue
        seen_specs.add(spec.id)
        for capital in capitals:
            base = run(spec, capital, 1.0, headline)
            twice = run(spec, capital, 2.0, headline)
            plain = run(spec, capital, 1.0, headline, 0.0)
            doubled.append({
                "id": spec.id,
                "capital": capital,
                "sample": headline,
                "cost_1x": _public_metrics(base),
                "cost_2x": _public_metrics(twice),
                "cost_no_overlay": _public_metrics(plain),
            })
            capital_costs.append(_cost_line(spec.id, capital, "1x", base))
            capital_costs.append(_cost_line(spec.id, capital, "2x", twice))
            capital_costs.append(_cost_line(spec.id, capital, "no_overlay", plain))

    benchmarks = []
    fixed_names = liquid_symbols(cfg)
    wm = BY_ID["wm_5_20d"]
    for capital in capitals:
        for symbol in BENCHMARKS:
            hold = _buy_hold(panel, symbol, slices[headline], capital, fractional, 1.0, overlay)
            full = _buy_hold(panel, symbol, trade, capital, fractional, 1.0, overlay)
            book_id = f"bh_{symbol.lower()}"
            benchmarks.append({
                "id": book_id,
                "symbol": symbol,
                "capital": capital,
                "out_of_sample": _public_metrics(hold) if hold else {"status": "missing"},
                "full": _detail(full, capital, oos_start) if full else None,
            })
            for mode, mult, charge in cost_modes:
                fee = overlay if charge is None else charge
                priced = _buy_hold(panel, symbol, slices[headline], capital, fractional, mult, fee)
                capital_costs.append(_cost_line(book_id, capital, mode, priced))
        swing = run_swing(
            wm, histories, fixed_names, slices[headline],
            capital, fractional, 1.0, overlay)
        swing["total_fees"] = round(len(swing.get("trades") or []) * 2.0 * overlay, 2)
        swing_full = run_swing(wm, histories, fixed_names, trade, capital, fractional, 1.0, overlay)
        for mode, mult, charge in cost_modes:
            fee = overlay if charge is None else charge
            priced = run_swing(
                wm, histories, fixed_names, slices[headline], capital, fractional, mult, fee)
            priced["total_fees"] = round(len(priced.get("trades") or []) * 2.0 * fee * mult, 2)
            capital_costs.append(_cost_line("wm_5_20d", capital, mode, priced))
        benchmarks.append({
            "id": "wm_5_20d",
            "symbol": None,
            "capital": capital,
            "note": (
                "Fixed desk liquid list (US stock-eligible names plus SPY, QQQ, "
                "and IWM). Top 5 by the prior 20-session return. No $20M filter."
            ),
            "out_of_sample": _public_metrics(swing),
            "full": _detail(swing_full, capital, oos_start),
        })

    picks = None
    if chosen is not None:
        small_full = run(chosen, PICKS_CAPITAL, 1.0, "full")
        regime_full = run(regime_spec, PICKS_CAPITAL, 1.0, "full") if regime_spec else None
        picks = {
            "as_of": panel.dates[-1],
            "capital": PICKS_CAPITAL,
            "fractional": bool(fractional),
            "note": PICKS_NOTE,
            "chosen": current_picks(
                panel, chosen, book, rules, PICKS_CAPITAL, fractional, overlay,
                small_full["snapshot"]),
            "regime_filtered": None if regime_spec is None else current_picks(
                panel, regime_spec, book, rules, PICKS_CAPITAL, fractional, overlay,
                regime_full["snapshot"]),
            "same_variant": regime_spec is not None and chosen.id == regime_spec.id,
        }

    loaded = [symbol for symbol in rank_symbols if symbol in histories]
    return {
        "label": "RESEARCH",
        "recommendation": False,
        "orders": "none",
        "config_hash": cfg.config_hash,
        "strategy_version": cfg.strategy_version,
        "start": trade[0] if trade else None,
        "end": trade[-1] if trade else None,
        "latest_bar": panel.dates[-1],
        "fractional": bool(fractional),
        "capitals": list(capitals),
        "selection_capital": SELECT_CAPITAL,
        "picks_capital": PICKS_CAPITAL,
        "variants": len(ROTATING_GRID),
        "variants_tried": len(ROTATING_GRID),
        "walk_forward": {
            "in_sample_fraction": IN_SAMPLE_FRACTION,
            "split_date": oos_start,
            "headline": "out_of_sample" if parts else "full",
            "note": (
                f"Chronological {IN_SAMPLE_FRACTION:.0%} / "
                f"{1 - IN_SAMPLE_FRACTION:.0%} split. Each slice starts flat. "
                "Bars before the slice are indicator warmup. The winner is the "
                "best in-sample Sharpe at $100,000. Ties prefer a higher CAGR, "
                "then a smaller max drawdown, then the id. The headline table "
                "is out of sample."
            ),
        },
        "universe": {
            "source": doc.get("source"),
            "source_url": doc.get("source_url"),
            "retrieved": doc.get("retrieved"),
            "newest_date_added_in_table": doc.get("newest_date_added_in_table"),
            "note": doc.get("note"),
            "sp500_count": len(doc.get("symbols") or []),
            "desk_extras": list(extras),
            "rank_symbols": len(rank_symbols),
            "loaded": len(loaded),
            "missing_symbols": list(missing),
        },
        "survivorship": SURVIVORSHIP,
        "costs": {
            "stock_bps": STOCK_BPS,
            "etf_bps": ETF_BPS,
            "overlay": overlay,
            "note": (
                "Single names pay 5 bps per side. SPY, QQQ, and RSP pay 2 bps "
                "per side. 1x also charges the policy overlay on each fill. "
                "2x doubles the basis points and the overlay. The no-overlay "
                "case keeps the 1x basis points and charges 0 per fill. "
                "Total fees are the overlay dollars, not the basis points. "
                "It is not a search for a better cost."
            ),
        },
        "rules": {
            "watchlist": rules.watchlist_size,
            "hold_sizes": list(HOLD_SIZES),
            "lookbacks": [item[0] for item in LOOKBACKS],
            "regimes": list(REGIMES),
            "min_price": rules.min_price,
            "min_median_dollar_volume": rules.min_dollar,
            "liquidity_window": rules.liquidity_window,
            "sma_window": rules.sma_window,
            "rebalance": (
                "first session of each ISO week, at the open. The first "
                "session of a slice also rebalances, so the book starts invested."
            ),
            "signal": "closes strictly before the rebalance session",
            "regime_missing": (
                "Until SPY has 200 closes before the rebalance, the regime "
                "filter stays inactive and the book follows momentum."
            ),
        },
        "ranked_oos": ranked,
        "selected_id": selected,
        "regime_selected_id": regime_selected,
        "detail": detail,
        "benchmarks": benchmarks,
        "costs_2x": doubled,
        "capital_costs": capital_costs,
        "current_picks": picks,
    }


def _month_line(row):
    return (
        f"{row.get('period')} {pct(row.get('return'))} "
        f"({row.get('sample')}, {money(row.get('pnl'))})"
    )


def _holding_table(rows):
    lines = ["| Symbol | Trailing return | Last close | Shares | Dollars |",
             "| --- | ---: | ---: | ---: | ---: |"]
    if not rows:
        lines.append("| Cash |  |  |  |  |")
        return lines
    for row in rows:
        lines.append(
            "| {symbol} | {ret} | {px} | {qty} | {dollars} |".format(
                symbol=row["symbol"],
                ret=pct(row.get("trailing_return")),
                px=money(row.get("last_close")),
                qty=row.get("shares"),
                dollars=money(row.get("dollars")),
            ))
    return lines


def _picks_block(title, block):
    lines = [f"### {title}", ""]
    if not block:
        lines.append("No variant qualified in sample.")
        lines.append("")
        return lines
    lines.append(
        f"{block['variant']}: {block['title']}. As of {block['as_of']}. "
        f"Regime at the latest close: {block['regime_at_latest_close']}. "
        f"Regime rule: {block['regime_rule']}.")
    lines.append("")
    lines.append(block["note"])
    lines.append("")
    lines.append(
        f"Last weekly rebalance: {block.get('last_rebalance') or 'n/a'}. "
        f"Regime in force then: {block.get('held_regime_at_last_rebalance')}.")
    lines.append("")
    lines.append("Target holdings at the last close, equal weight, for the next weekly open:")
    lines.append("")
    lines.extend(_holding_table(block.get("target_holdings")))
    lines.append("")
    if not block.get("target_holdings"):
        lines.append("The target book is cash.")
        lines.append("")
    held = (block.get("held_book") or {}).get("positions") or []
    lines.append("Still held at the latest close, from the last weekly open:")
    lines.append("")
    lines.append("| Symbol | Shares | Last close | Dollars |")
    lines.append("| --- | ---: | ---: | ---: |")
    if not held:
        lines.append("| Cash |  |  |  |")
    for row in held:
        lines.append(
            f"| {row['symbol']} | {row['shares']} | {money(row['last_close'])} | "
            f"{money(row['dollars'])} |")
    lines.append("")
    lines.append("Watchlist of 20, best trailing return first:")
    lines.append("")
    lines.append("| Symbol | Trailing return | Last close | In the top N |")
    lines.append("| --- | ---: | ---: | --- |")
    for row in block.get("watchlist") or []:
        lines.append(
            f"| {row['symbol']} | {pct(row.get('trailing_return'))} | "
            f"{money(row.get('last_close'))} | {'yes' if row.get('held') else 'no'} |")
    lines.append("")
    return lines


def render_rotating(report):
    """Markdown report. RESEARCH only."""
    lines = ["# Rotating watchlist momentum (RESEARCH)", ""]
    lines.append(
        "This is research, not a recommendation. No order is sent. "
        f"Config hash `{report['config_hash']}` was not changed. "
        "policy.json, watchlist.json, and the live runner were not changed.")
    lines.append("")
    lines.append(report["survivorship"])
    lines.append("")
    universe = report["universe"]
    lines.append(
        f"Constituents: {universe.get('source')} ({universe.get('source_url')}), "
        f"retrieved {universe.get('retrieved')}. "
        f"{universe.get('sp500_count')} index names, "
        f"{len(universe.get('desk_extras') or [])} extra desk names, "
        f"{universe.get('loaded')} with cached bars. "
        f"Missing bars, skipped: {len(universe.get('missing_symbols') or [])}. "
        f"Newest date-added in the table: {universe.get('newest_date_added_in_table')}.")
    lines.append("")
    lines.append(
        f"Window {report.get('start')} to {report.get('end')}. "
        f"Latest cached bar {report.get('latest_bar')}. "
        f"Variants: {report['variants_tried']}. "
        f"Fractional shares: {report['fractional']}. "
        f"{report['walk_forward']['note']}")
    lines.append("")
    lines.append(report["costs"]["note"])
    lines.append("")
    lines.append(
        "Each week, at the first open, the liquid universe is ranked by "
        "trailing return using closes from before that open. The watchlist is "
        "the top 20. Names that fall out are dropped and newcomers are added. "
        "The book holds the top N of that watchlist in equal weight and sells "
        "a holding that leaves the top N at the open. Liquidity is a prior "
        "close of at least $5 and a 20-day median dollar volume of at least "
        "$20 million. The regime filter, when it is on, holds cash or SPY "
        "while SPY's prior close is below its 200-day average. "
        + report["rules"]["regime_missing"])
    lines.append("")
    lines.append("## Ranked out-of-sample results")
    lines.append("")
    lines.append(
        "Sorted by out-of-sample Sharpe at $100,000. The selected row is the "
        "in-sample Sharpe winner, which is not always the top of this table. "
        "$2,000 is the same out-of-sample window.")
    lines.append("")
    lines.append(
        "| Id | N | Lookback | Regime | IS Sharpe | OOS Sharpe | OOS CAGR | "
        "OOS Max DD | OOS return $100k | OOS return $2k | Turnover | Trades | Selected |")
    lines.append("| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for row in report["ranked_oos"]:
        mark = "yes" if row.get("selected") else ""
        if row.get("selected_regime") and row["id"] != report.get("selected_id"):
            mark = (mark + " regime").strip()
        elif row.get("selected_regime") and row.get("selected"):
            mark = "yes, regime"
        lines.append(
            f"| {row['id']} | {row['n']} | {row['lookback']} | {row['regime']} | "
            f"{num(row.get('in_sample_sharpe'))} | {num(row.get('sharpe'))} | "
            f"{pct(row.get('cagr'))} | {pct(row.get('max_drawdown'))} | "
            f"{pct(row.get('total_return'))} | {pct(row.get('total_return_2000'))} | "
            f"{num(row.get('turnover'))} | {row.get('trades')} | {mark} |")
    lines.append("")
    lines.append("## Selected variant")
    lines.append("")
    lines.extend(_detail_section(report, report.get("selected_id")))
    lines.append("## Best regime-filtered variant")
    lines.append("")
    if report.get("regime_selected_id") == report.get("selected_id"):
        lines.append("The in-sample winner is already the best regime-filtered variant.")
        lines.append("")
    lines.extend(_detail_section(report, report.get("regime_selected_id")))
    lines.append("## Benchmarks")
    lines.append("")
    lines.append(
        "SPY, QQQ, and RSP are buy-and-hold with the same fractional flag and "
        "the ETF cost. wm_5_20d is the old fixed-watchlist weekly top 5. "
        "Out-of-sample return is the headline column. Calendar years are the full window.")
    lines.append("")
    lines.append("| Id | Capital | OOS return | OOS Sharpe | OOS Max DD | Full Max DD | Turnover |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in report.get("benchmarks") or []:
        oos = row.get("out_of_sample") or {}
        full = row.get("full") or {}
        full_m = (full.get("metrics") or {}) if isinstance(full, dict) else {}
        lines.append(
            f"| {row['id']} | {money(row['capital'])} | {pct(oos.get('total_return'))} | "
            f"{num(oos.get('sharpe'))} | {pct(oos.get('max_drawdown'))} | "
            f"{pct(full_m.get('max_drawdown'))} | {num(oos.get('turnover'))} |")
    lines.append("")
    for row in report.get("benchmarks") or []:
        if row["capital"] != SELECT_CAPITAL or not row.get("full"):
            continue
        lines.append(f"### {row['id']} full window at $100,000")
        lines.append("")
        lines.extend(_year_lines(row["full"]))
    lines.append("## Costs by capital")
    lines.append("")
    lines.append(
        "Out of sample. Ranking stays at $100,000. 1x is the research cost. "
        "2x doubles basis points and the overlay. No overlay keeps the 1x "
        "basis points and charges 0 per fill. Total fees are overlay dollars.")
    lines.append("")
    lines.append(
        "| Book | Capital | Cost | OOS return | CAGR | Max DD | Total fees |")
    lines.append("| --- | ---: | --- | ---: | ---: | ---: | ---: |")
    for row in report.get("capital_costs") or []:
        lines.append(
            f"| {row['id']} | {money(row['capital'])} | {row['cost']} | "
            f"{pct(row.get('total_return'))} | {pct(row.get('cagr'))} | "
            f"{pct(row.get('max_drawdown'))} | {money(row.get('total_fees'))} |")
    lines.append("")
    lines.append("## Current picks")
    lines.append("")
    lines.append(PICKS_NOTE)
    lines.append("")
    picks = report.get("current_picks") or {}
    lines.append(
        f"As of {picks.get('as_of')}. Allocation capital {money(picks.get('capital'))}. "
        f"Fractional shares: {picks.get('fractional')}.")
    lines.append("")
    lines.extend(_picks_block("Chosen variant", picks.get("chosen")))
    if picks.get("same_variant"):
        lines.append("The best regime-filtered variant is the same book.")
        lines.append("")
    else:
        lines.extend(_picks_block("Best regime-filtered variant", picks.get("regime_filtered")))
    lines.append("## Limits")
    lines.append("")
    lines.append(report["survivorship"])
    lines.append("")
    lines.append(
        "Idealised fills at the open. The daily bar does not show the queue. "
        "A name with no cached bars is skipped for the whole run. A name that "
        "fails the liquidity filter, or that lacks the lookback close, is "
        "skipped for that week only. Turnover and symbol P&L include a "
        "sample-end mark that closes the book. That mark is not a weekly "
        "trade and it is not an order. This is not a forecast and it is not "
        "financial advice.")
    lines.append("")
    return "\n".join(lines)


def _year_lines(detail):
    lines = ["| Year | Return | P&L | Sample |", "| --- | ---: | ---: | --- |"]
    for row in detail.get("years") or []:
        lines.append(
            f"| {row.get('period')} | {pct(row.get('return'))} | "
            f"{money(row.get('pnl'))} | {row.get('sample')} |")
    lines.append("")
    best = ", ".join(_month_line(row) for row in detail.get("best_months") or []) or "n/a"
    worst = ", ".join(_month_line(row) for row in detail.get("worst_months") or []) or "n/a"
    lines.append(f"Best months: {best}.")
    lines.append("")
    lines.append(f"Worst months: {worst}.")
    lines.append("")
    lines.append(
        f"Max drawdown {pct((detail.get('metrics') or {}).get('max_drawdown'))}. "
        f"Turnover {num(detail.get('turnover'))}. "
        f"Top 3 symbols {', '.join(detail.get('top3') or []) or 'n/a'} "
        f"share {pct(detail.get('top3_share'))} of closed-trade P&L "
        f"({money(detail.get('top3_pnl'))} of {money(detail.get('total_pnl'))}). "
        "Open positions are marked out at the last close so that share covers "
        "the whole window.")
    lines.append("")
    return lines


def _detail_section(report, spec_id):
    lines = []
    if not spec_id:
        lines.append("No variant qualified in sample.")
        lines.append("")
        return lines
    block = (report.get("detail") or {}).get(spec_id)
    if not block:
        lines.append(f"{spec_id} has no full-window detail.")
        lines.append("")
        return lines
    lines.append(f"{spec_id}: {block.get('title')}.")
    lines.append("")
    for item in block.get("by_capital") or []:
        if not item:
            continue
        lines.append(f"### ${item['capital']:,.0f} full window")
        lines.append("")
        lines.extend(_year_lines(item))
    return lines


def write_rotating_report(directory, report):
    """Write the two rotating report files and nothing else."""
    os.makedirs(directory, exist_ok=True)
    json_path = os.path.join(directory, JSON_NAME)
    md_path = os.path.join(directory, MD_NAME)
    with open(json_path, "w", encoding="utf-8") as handle:
        handle.write(dump_json(report))
        handle.write("\n")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_rotating(report))
    return json_path, md_path


def fetch_split_daily(root, symbols, start, end, cache_dir, pace=FETCH_PACE,
                      sleep=time.sleep, log=print):
    """Fetch split-adjusted daily bars only. Resume a symbol that already covers ``end``.

    One symbol that fails or comes back empty is logged and skipped. The
    other symbols are still fetched. No trading client is constructed.
    Credentials come from the secrets store. They are not printed.
    """
    from sakibdesk.alpaca import MarketData
    from sakibdesk.config import Config
    from sakibdesk.secrets_store import alpaca_keys, get, redact

    cfg = Config(root)
    key_name, secret_name, _expected = alpaca_keys("main")
    key_id = get(key_name, root)
    secret = get(secret_name, root)
    if not key_id or not secret:
        raise CredentialsMissing(
            f"{key_name} and {secret_name} are required to fetch bars. "
            "They are read from the secrets store only.")
    client = MarketData(key_id, secret, cfg.feeds["stock_feed"], cfg.feeds["option_feed"])
    written, missing = {}, []
    try:
        for symbol in symbols:
            try:
                path = cache_path(cache_dir, symbol)
            except ValueError:
                missing.append(symbol)
                log(f"Skip {symbol}: not a ticker")
                continue
            existing = load_csv(path)
            if existing and existing[-1].date >= end:
                written[symbol] = sum(1 for bar in existing if start <= bar.date <= end)
                continue
            fetch_start = start
            if existing and existing[-1].date < end:
                nxt = date.fromisoformat(existing[-1].date) + timedelta(days=1)
                fetch_start = nxt.isoformat()
                if fetch_start > end:
                    written[symbol] = sum(1 for bar in existing if start <= bar.date <= end)
                    continue
            try:
                payload = client.daily_bars([symbol], fetch_start, adjustment="split")
            except Exception as exc:
                missing.append(symbol)
                log(f"Skip {symbol}: {redact(str(exc))}")
                continue
            rows = []
            if isinstance(payload, dict):
                rows = payload.get(symbol) or []
                if not rows and len(payload) == 1:
                    rows = next(iter(payload.values())) or []
            bars = [bar for bar in bars_from_alpaca(rows) if fetch_start <= bar.date <= end]
            if not bars and not existing:
                missing.append(symbol)
                log(f"Skip {symbol}: no split-adjusted bars")
                continue
            merged = {bar.date: bar for bar in existing}
            for bar in bars:
                merged[bar.date] = bar
            write_csv(path, [merged[day] for day in sorted(merged)])
            written[symbol] = sum(1 for day in merged if start <= day <= end)
            if pace:
                sleep(pace)
    finally:
        del key_id, secret
    return written, missing
