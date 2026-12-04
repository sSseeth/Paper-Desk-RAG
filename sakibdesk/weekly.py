"""Weekly research note for the paper momentum sleeve.

This path never submits an order. A failed notification stays in the outbox
and is not recorded as an order failure.
"""

import json
import os
from datetime import datetime, timedelta, timezone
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


def next_cash_open(now, calendar=None):
    """Next regular US cash open at or after `now`, as an aware UTC datetime."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    for row in calendar or []:
        opened = Session(row).open
        if opened >= now:
            return opened
    local = now.astimezone(NY)
    day = local.date()
    for _ in range(10):
        if day.weekday() < 5:
            opened = datetime(day.year, day.month, day.day, 9, 30, tzinfo=NY)
            if opened >= local:
                return opened.astimezone(timezone.utc)
        day = day + timedelta(days=1)
    return now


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


def weekly_message(as_of, rows, capital, sells, buys, next_ny, next_syd):
    """Plain text the notifier sends and the markdown file stores."""
    lines = [
        f"Momentum sleeve weekly note. As of {as_of}.",
        f"Equal weight on ${capital:,.0f}. Top 3 for the next open:",
    ]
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
    lines.append(f"Next open New York: {next_ny}")
    lines.append(f"Next open Sydney: {next_syd}")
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
                   journal=None, deliver=None):
    """Build the note, write the file, and queue the notifier. Does not trade."""
    sleeve = SleeveConfig(root)
    as_of, rows = target_rows(panel, sleeve, float(capital))
    held = load_holdings(holdings_path)
    sells, buys = lists_versus_holdings(held, [row["symbol"] for row in rows])
    opened = next_cash_open(now or datetime.now(timezone.utc), calendar)
    next_ny, next_syd = format_clocks(opened)
    message = weekly_message(as_of or "unknown", rows, float(capital), sells, buys, next_ny, next_syd)
    path = write_weekly(root, as_of or "unknown", message)
    delivery = {"sent": 0, "skipped": "no journal"}
    if journal is not None:
        eid = journal.event("MOMO_WEEKLY_NOTE", {
            "series": SERIES, "text": message, "as_of": as_of, "orders_sent": 0,
        }, "MOMO3", None)
        from sakibdesk import reports as RP
        RP.enqueue(journal, eid, {"series": SERIES, "kind": "MOMO_WEEKLY_NOTE", "text": message})
        if deliver is not None:
            delivery = deliver(journal)
        else:
            delivery = {"sent": 0, "skipped": "deliver not called"}
    return {
        "submitted": False,
        "orders_sent": 0,
        "as_of": as_of,
        "message": message,
        "path": path,
        "sells": sells,
        "buys": buys,
        "delivery": delivery,
    }
