"""Weekly research note for the paper momentum sleeve.

This path never submits an order. A failed notification stays in the outbox
and is not recorded as an order failure.
"""

import json
import os
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sakibdesk.calendar_util import NY, Session
from sakibdesk.momo import SERIES, SleeveConfig, completed_close, size_buys, targets_for

SYD = ZoneInfo("Australia/Sydney")
ADVICE = "Research, not advice. No order is sent."


def load_holdings_symbols(rows):
    """Normalize a holdings list of symbols or {symbol} objects."""
    out = []
    for row in rows or []:
        if isinstance(row, str):
            symbol = row.strip().upper()
        elif isinstance(row, dict):
            symbol = str(row.get("symbol") or "").strip().upper()
        else:
            continue
        if symbol and symbol not in out:
            out.append(symbol)
    return out


def load_holdings(path):
    """Symbols the owner keeps in the holdings file. Missing or empty is none."""
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    return load_holdings_symbols(doc.get("holdings") or [])


def lists_versus_holdings(held, targets):
    """SELL names the file holds that are no longer targets. BUY the rest."""
    held_set = list(held)
    target_set = list(targets)
    sells = [symbol for symbol in held_set if symbol not in target_set]
    buys = [symbol for symbol in target_set if symbol not in held_set]
    return sells, buys


def _aware(now):
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now


def _session_rows(now, calendar):
    """(session date, open as UTC) from the broker calendar, or weekdays at 9:30 New York."""
    if calendar:
        rows = []
        for row in calendar:
            rows.append((date_of(row["date"]), Session(row).open))
        rows.sort()
        return rows
    local = _aware(now).astimezone(NY)
    # Start at this ISO week's Monday so a mid-week run still sees that Monday's open.
    day = local.date() - timedelta(days=local.date().weekday())
    rows = []
    for _ in range(28):
        if day.weekday() < 5:
            opened = datetime(day.year, day.month, day.day, 9, 30, tzinfo=NY).astimezone(timezone.utc)
            rows.append((day, opened))
        day = day + timedelta(days=1)
    return rows


def date_of(value):
    return value if hasattr(value, "year") else date.fromisoformat(str(value)[:10])


def next_cash_open(now, calendar=None):
    """Next regular US cash open at or after `now`, as an aware UTC datetime."""
    now = _aware(now)
    for _day, opened in _session_rows(now, calendar):
        if opened >= now:
            return opened
    return now


def next_weekly_rebalance_open(now, calendar=None):
    """First trading session of the next ISO week, or this week's if it has not opened.

    The sleeve trades on that open only. A holiday Monday is skipped when the
    calendar omits it, so the rebalance is the next listed session in that week.
    """
    now = _aware(now)
    rows = _session_rows(now, calendar)
    if not rows:
        return now
    ny_day = now.astimezone(NY).date()
    this_week = ny_day.isocalendar()[:2]

    def first_in(week):
        for day, opened in rows:
            if day.isocalendar()[:2] == week:
                return opened
        return None

    this_open = first_in(this_week)
    if this_open is not None and this_open >= now:
        return this_open
    later = [day for day, opened in rows if opened >= now and day.isocalendar()[:2] != this_week]
    if not later:
        return next_cash_open(now, calendar)
    return first_in(min(day.isocalendar()[:2] for day in later))


def latest_completed_us_close(now, calendar=None):
    """ISO date of the latest US cash session whose close is at or before ``now``.

    A Saturday run uses Friday, or the prior listed session when Friday is a
    holiday. During a session the incomplete bar for that day is left out.
    Without a broker calendar the fallback is weekdays and a 16:00 New York
    close.
    """
    now = _aware(now)
    if calendar:
        closed = []
        for row in calendar:
            session = Session(row)
            if session.close <= now:
                closed.append(row["date"])
        if closed:
            return max(closed)
    local = now.astimezone(NY)
    day = local.date()
    close = datetime(day.year, day.month, day.day, 16, 0, tzinfo=NY)
    if day.weekday() < 5 and now >= close.astimezone(timezone.utc):
        return day.isoformat()
    day = day - timedelta(days=1)
    while day.weekday() >= 5:
        day = day - timedelta(days=1)
    return day.isoformat()


def stale_bars_warning(as_of, expected, refresh_note):
    """Warning text when cached bars are older than the latest completed close.

    ``as_of`` is the last bar actually used. The note must not present that
    date as a fresh ranking.
    """
    as_of_txt = as_of or "unknown"
    reason = refresh_note or "the bar cache was not refreshed"
    return (
        f"WARNING: these picks use cached bars as of {as_of_txt}, "
        f"not the latest completed US close {expected}. {reason}. "
        "Stale prices are not a fresh ranking."
    )


def notify_bars_warning(as_of, expected, refresh_note, stale, refresh_failed):
    """Stdout and note warning when refresh failed or the cached close is stale."""
    as_of_txt = as_of or "unknown"
    if stale:
        return stale_bars_warning(as_of, expected, refresh_note)
    if refresh_failed:
        reason = refresh_note or "the bar cache was not refreshed"
        return (
            f"WARNING: bar refresh did not complete. Ranking used cached bars "
            f"as of {as_of_txt}. {reason}."
        )
    return None


def midweek_note(now, rebalance_open):
    """True when a later US session can still change the picks before the weekly open.

    Saturday and Sunday are after Friday's close. The Saturday note is the one
    to act on. A run on the rebalance morning is not mid-week.
    """
    now = _aware(now)
    ny_day = now.astimezone(NY).date()
    if ny_day.weekday() >= 5:
        return False
    return ny_day != rebalance_open.astimezone(NY).date()


def format_clocks(opened):
    """New York and Sydney wall times for one instant."""
    ny = opened.astimezone(NY)
    syd = opened.astimezone(SYD)
    return ny.strftime("%Y-%m-%d %H:%M %Z"), syd.strftime("%Y-%m-%d %H:%M %Z")


def target_rows(panel, sleeve, capital):
    """Top 3 from closes through the latest bar, sized at `capital`."""
    if not panel.dates:
        return None, []
    as_of = panel.dates[-1]
    # A date after the last bar makes the rank use every completed close.
    decision_day = (datetime.fromisoformat(as_of) + timedelta(days=1)).date().isoformat()
    decision = targets_for(panel, decision_day, sleeve.variant, sleeve.rules())
    index = decision["index"]
    prices = {}
    for symbol in decision["targets"]:
        price = completed_close(panel, symbol, index)
        if price:
            prices[symbol] = price
    orders = size_buys(capital, capital, decision["targets"], decision["targets"], prices)
    sized = {row["symbol"]: row for row in orders}
    rows = []
    for symbol in decision["targets"]:
        order = sized.get(symbol) or {}
        rows.append({
            "symbol": symbol,
            "trailing_return": decision["scores"].get(symbol),
            "last_close": prices.get(symbol),
            "shares": order.get("qty") or 0.0,
            "dollars": order.get("notional") or 0.0,
        })
    return as_of, rows


def weekly_message(as_of, rows, capital, sells, buys, rebalance_ny, rebalance_syd,
                   session_ny=None, session_syd=None, midweek=False, warning=None):
    """Plain text the notifier sends and the markdown file stores."""
    lines = [
        f"Momentum sleeve weekly note. As of {as_of}.",
    ]
    if warning:
        lines.append(warning)
    lines.append(
        f"Equal weight on ${capital:,.0f}. Top 3 for the next weekly rebalance open:")
    if not rows:
        lines.append("  (no names passed the liquidity and lookback filters)")
    for row in rows:
        ret = row.get("trailing_return")
        ret_txt = "n/a" if ret is None else f"{ret * 100:.2f}%"
        close = row.get("last_close")
        close_txt = "n/a" if close is None else f"{close:.2f}"
        lines.append(
            f"  {row['symbol']} trailing {ret_txt} last {close_txt} "
            f"${row.get('dollars') or 0:.2f} ({row.get('shares') or 0} shares)")
    lines.append("SELL (held, no longer in the top 3): " + (", ".join(sells) if sells else "(none)"))
    lines.append("BUY (in the top 3, not held): " + (", ".join(buys) if buys else "(none)"))
    lines.append(f"Next weekly rebalance open New York: {rebalance_ny}")
    lines.append(f"Next weekly rebalance open Sydney: {rebalance_syd}")
    if session_ny and session_syd:
        lines.append(f"Next session New York: {session_ny}")
        lines.append(f"Next session Sydney: {session_syd}")
    if midweek:
        lines.append(
            "Picks may change before the weekly open. The Saturday note is the one to act on.")
    lines.append(ADVICE)
    return "\n".join(lines) + "\n"


def write_weekly(root, as_of, message):
    directory = os.path.join(root, "reports", "momo")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"weekly_{as_of}.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(message)
    return path


def publish_weekly(root, panel, *, holdings_path, capital=2000.0, now=None, calendar=None,
                   journal=None, deliver=None, warning=None, expected_close=None,
                   refresh_note=None, stale=False):
    """Build the note, write the file, and queue the notifier. Does not trade."""
    sleeve = SleeveConfig(root)
    as_of, rows = target_rows(panel, sleeve, float(capital))
    held = load_holdings(holdings_path)
    sells, buys = lists_versus_holdings(held, [row["symbol"] for row in rows])
    moment = now or datetime.now(timezone.utc)
    rebalance = next_weekly_rebalance_open(moment, calendar)
    session = next_cash_open(moment, calendar)
    rebalance_ny, rebalance_syd = format_clocks(rebalance)
    session_ny, session_syd = format_clocks(session)
    message = weekly_message(
        as_of or "unknown", rows, float(capital), sells, buys,
        rebalance_ny, rebalance_syd, session_ny, session_syd,
        midweek=midweek_note(moment, rebalance), warning=warning)
    path = write_weekly(root, as_of or "unknown", message)
    delivery = {"sent": 0, "skipped": "no journal"}
    payload = {
        "series": SERIES, "kind": "MOMO_WEEKLY_NOTE", "text": message,
        "as_of": as_of, "expected_close": expected_close, "stale": bool(stale),
        "refresh": refresh_note, "orders_sent": 0,
    }
    if journal is not None:
        eid = journal.event("MOMO_WEEKLY_NOTE", {
            "series": SERIES, "text": message, "as_of": as_of, "orders_sent": 0,
            "expected_close": expected_close, "stale": bool(stale),
            "refresh": refresh_note,
        }, "MOMO3", None)
        from sakibdesk import reports as RP
        RP.enqueue(journal, eid, payload)
        if deliver is not None:
            delivery = deliver(journal)
        else:
            delivery = {"sent": 0, "skipped": "deliver not called"}
    return {
        "submitted": False,
        "orders_sent": 0,
        "as_of": as_of,
        "expected_close": expected_close,
        "stale": bool(stale),
        "refresh": refresh_note,
        "message": message,
        "path": path,
        "sells": sells,
        "buys": buys,
        "delivery": delivery,
    }
