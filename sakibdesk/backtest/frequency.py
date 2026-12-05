"""RESEARCH rebalance-frequency and start-date study. Not the live rule.

The configured sleeve stays weekly top-3, 12-1, no regime filter. This
module only reads bars and writes a report. It does not submit orders and
it does not edit policy.json, watchlist.json, or momo.json.
"""

import json
import os
from datetime import date

from sakibdesk.backtest.engine import IN_SAMPLE_FRACTION, split_sessions
from sakibdesk.backtest.rotating import (
    BY_VARIANT,
    CADENCES,
    OVERLAY_DEFAULT,
    PICKS_CAPITAL,
    ROTATING_GRID,
    SELECT_CAPITAL,
    RankBook,
    Rules,
    build_panel,
    load_universe,
    rank_symbols_of,
    research_universe,
    simulate,
)
from sakibdesk.backtest.cli import default_capitals
from sakibdesk.config import Config

CURRENT_ID = "rot_n3_lb12_1_none"
CURRENT_CADENCE = "weekly"
FOCUS_IDS = (
    "rot_n3_lb12_1_none",
    "rot_n3_lb120_none",
    "rot_n3_lb60_none",
    "rot_n3_lb120_spy",
    "rot_n5_lb120_none",
)
JSON_NAME = "frequency_report.json"
MD_NAME = "frequency_report.md"
SURVIVORSHIP = (
    "Survivorship caveat. The universe is today's S&P 500 constituents plus "
    "the desk's current US watchlist. Names that left the index or were "
    "delisted before the constituent file was saved are absent. Results are "
    "biased upward. Prices are Yahoo split-adjusted daily closes (Close, not "
    "Adj Close), so dividends are not in the return."
)


def focus_variants():
    missing = [spec_id for spec_id in FOCUS_IDS if spec_id not in BY_VARIANT]
    if missing:
        raise ValueError("missing variants " + ", ".join(missing))
    return tuple(BY_VARIANT[spec_id] for spec_id in FOCUS_IDS)


def study_variants(full_grid):
    if full_grid:
        return ROTATING_GRID
    return focus_variants()


def _metrics_of(run):
    metrics = (run or {}).get("metrics") or {}
    return {
        "total_return": metrics.get("total_return"),
        "cagr": metrics.get("annualised_return"),
        "sharpe": metrics.get("sharpe"),
        "max_drawdown": metrics.get("max_drawdown"),
        "trades": metrics.get("trades"),
        "total_fees": None if run is None else run.get("total_fees"),
        "status": None if run is None else run.get("status"),
    }


def _eligible(row):
    return row.get("sharpe") is not None and (row.get("trades") or 0) > 0


def select_combo(rows):
    """Highest in-sample Sharpe at the selection capital. Does not read OOS fields."""
    pool = [row for row in rows if row.get("eligible") and row.get("sharpe") is not None]
    if not pool:
        return None
    pool.sort(key=lambda row: (
        -row["sharpe"],
        -(row["cagr"] if row.get("cagr") is not None else -1e9),
        row["max_drawdown"] if row.get("max_drawdown") is not None else 1e9,
        row["variant"],
        row["cadence"],
    ))
    return pool[0]


def recommend(current, chosen, beat_fraction):
    """Stay put unless the in-sample pick also wins out of sample and on starts.

    `current` and `chosen` are the $2,000 out-of-sample rows. `beat_fraction`
    is the share of out-of-sample month-start paths where the pick's return
    beat the current rule. The pick must lead on both Sharpe and return, and
    on at least half of those start dates.
    """
    same = (
        chosen.get("variant") == current.get("variant")
        and chosen.get("cadence") == current.get("cadence")
    )
    cur_r = current.get("total_return")
    ch_r = chosen.get("total_return")
    cur_s = current.get("sharpe")
    ch_s = chosen.get("sharpe")
    better = (
        ch_s is not None and cur_s is not None and ch_s > cur_s
        and ch_r is not None and cur_r is not None and ch_r > cur_r
    )
    robust = beat_fraction is not None and beat_fraction >= 0.5
    if same or not better or not robust:
        why = (
            f"Stay on {CURRENT_CADENCE} {CURRENT_ID}: the in-sample pick "
            f"{chosen.get('cadence')} {chosen.get('variant')} does not lead "
            f"the current rule on both $2,000 out-of-sample Sharpe and return "
            f"and on at least half of the month-start paths."
        )
        if same:
            why = (
                f"Stay on {CURRENT_CADENCE} {CURRENT_ID}. It is the in-sample "
                f"Sharpe pick, with a $2,000 out-of-sample return of {cur_r}."
            )
        return {"action": "stay", "sentence": why}
    sentence = (
        f"Change to {chosen.get('cadence')} {chosen.get('variant')}: "
        f"$2,000 out-of-sample return {ch_r} versus {cur_r} for weekly "
        f"{CURRENT_ID}, with a higher Sharpe and a win on at least half of "
        f"the out-of-sample month-start paths."
    )
    return {"action": "change", "sentence": sentence}


def month_starts(sessions):
    """First session of each calendar month in `sessions`."""
    seen = set()
    out = []
    for day in sessions:
        key = str(day)[:7]
        if key in seen:
            continue
        seen.add(key)
        out.append(day)
    return out


def window_end(sessions, start, months):
    """Last session on or before `months` after `start`. None if the window is short."""
    limit = _add_months(date.fromisoformat(str(start)[:10]), months).isoformat()
    last = None
    for day in sessions:
        if str(day) < str(start):
            continue
        if str(day)[:10] <= limit:
            last = day
        else:
            break
    if last is None or str(last)[:7] < limit[:7]:
        return None
    return last


def _add_months(day, months):
    month = day.month - 1 + months
    year = day.year + month // 12
    month = month % 12 + 1
    last = [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
            31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    return date(year, month, min(day.day, last))


def _slice(sessions, start, end):
    return [day for day in sessions if str(start) <= str(day) <= str(end)]


def _stat(values):
    clean = [value for value in values if value is not None]
    if not clean:
        return {"median": None, "worst": None, "best": None, "count": 0}
    ordered = sorted(clean)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        median = ordered[mid]
    else:
        median = (ordered[mid - 1] + ordered[mid]) / 2.0
    return {"median": median, "worst": ordered[0], "best": ordered[-1], "count": len(ordered)}


def start_date_report(panel, book, sessions, combos, capitals, overlay, rules):
    """Month-start hold-to-end and 12-month windows inside `sessions`."""
    starts = month_starts(sessions)
    current_key = (CURRENT_ID, CURRENT_CADENCE)
    out = []
    cache = {}

    def once(spec, cadence, capital, start, end):
        key = (spec.id, cadence, capital, start, end, overlay)
        if key not in cache:
            span = _slice(sessions, start, end)
            if len(span) < 2:
                cache[key] = None
            else:
                cache[key] = simulate(
                    panel, spec, span, capital, True, 1.0, overlay, book, rules, cadence)
        return cache[key]

    for spec, cadence in combos:
        for capital in capitals:
            hold_returns = []
            hold_dd = []
            roll_returns = []
            roll_dd = []
            beat_hold = 0
            beat_roll = 0
            hold_n = 0
            roll_n = 0
            for start in starts:
                held = once(spec, cadence, capital, start, sessions[-1])
                base = once(BY_VARIANT[CURRENT_ID], CURRENT_CADENCE, capital, start, sessions[-1])
                if held and base and held["metrics"].get("total_return") is not None:
                    hold_n += 1
                    ret = held["metrics"]["total_return"]
                    hold_returns.append(ret)
                    hold_dd.append(held["metrics"].get("max_drawdown"))
                    if base["metrics"].get("total_return") is not None and ret > base["metrics"]["total_return"]:
                        beat_hold += 1
                end = window_end(sessions, start, 12)
                if end is None:
                    continue
                rolled = once(spec, cadence, capital, start, end)
                base_r = once(BY_VARIANT[CURRENT_ID], CURRENT_CADENCE, capital, start, end)
                if rolled and base_r and rolled["metrics"].get("total_return") is not None:
                    roll_n += 1
                    ret = rolled["metrics"]["total_return"]
                    roll_returns.append(ret)
                    roll_dd.append(rolled["metrics"].get("max_drawdown"))
                    if base_r["metrics"].get("total_return") is not None and ret > base_r["metrics"]["total_return"]:
                        beat_roll += 1
            hold_stat = _stat(hold_returns)
            roll_stat = _stat(roll_returns)
            out.append({
                "variant": spec.id,
                "cadence": cadence,
                "capital": capital,
                "hold_to_end": {
                    **hold_stat,
                    "worst_max_drawdown": max([v for v in hold_dd if v is not None], default=None),
                    "beat_current_fraction": (beat_hold / hold_n) if hold_n else None,
                },
                "rolling_12m": {
                    **roll_stat,
                    "worst_max_drawdown": max([v for v in roll_dd if v is not None], default=None),
                    "beat_current_fraction": (beat_roll / roll_n) if roll_n else None,
                },
                "is_current": (spec.id, cadence) == current_key,
            })
    return out


def run_frequency_study(histories, cfg, doc, sessions, rank_symbols, *, full_grid=True,
                        intraday=None):
    """Walk-forward every cadence and variant. `intraday` is an optional note or table."""
    rules = Rules()
    panel = build_panel(histories, rank_symbols, end=sessions[-1] if sessions else None)
    trade = [day for day in sessions if day in panel.index]
    parts = split_sessions(trade, IN_SAMPLE_FRACTION) if len(trade) >= 2 else None
    oos = parts[1] if parts else trade
    inn = parts[0] if parts else trade
    book = RankBook(panel, rules)
    capitals = default_capitals(SELECT_CAPITAL)
    variants = study_variants(full_grid)
    rows = []
    selection = []
    for spec in variants:
        for cadence in CADENCES:
            inn_run = simulate(
                panel, spec, inn, SELECT_CAPITAL, True, 1.0, OVERLAY_DEFAULT, book, rules, cadence)
            inn_m = _metrics_of(inn_run)
            selection.append({
                "variant": spec.id,
                "cadence": cadence,
                "sharpe": inn_m["sharpe"],
                "cagr": inn_m["cagr"],
                "max_drawdown": inn_m["max_drawdown"],
                "eligible": _eligible(inn_m),
            })
            for capital in capitals:
                for overlay, cost_name in ((OVERLAY_DEFAULT, "1x"), (0.0, "no_fee")):
                    path = simulate(
                        panel, spec, oos, capital, True, 1.0, overlay, book, rules, cadence)
                    metrics = _metrics_of(path)
                    rows.append({
                        "variant": spec.id,
                        "cadence": cadence,
                        "capital": capital,
                        "cost": cost_name,
                        **metrics,
                        "rebalances": len(path.get("rebalances") or []),
                    })
    pick = select_combo(selection)
    by_key = {(row["variant"], row["cadence"], row["capital"], row["cost"]): row for row in rows}
    current_2k = by_key.get((CURRENT_ID, CURRENT_CADENCE, PICKS_CAPITAL, "1x")) or {}
    chosen_2k = {}
    if pick:
        chosen_2k = by_key.get((pick["variant"], pick["cadence"], PICKS_CAPITAL, "1x")) or {}
    combos = [(BY_VARIANT[CURRENT_ID], CURRENT_CADENCE)]
    if pick and (pick["variant"], pick["cadence"]) != (CURRENT_ID, CURRENT_CADENCE):
        combos.append((BY_VARIANT[pick["variant"]], pick["cadence"]))
    # Two more high in-sample Sharpe names, for the start-date table.
    ranked_sel = sorted(
        [row for row in selection if row.get("eligible")],
        key=lambda row: (-row["sharpe"], row["variant"], row["cadence"]))
    for row in ranked_sel:
        pair = (BY_VARIANT[row["variant"]], row["cadence"])
        if pair not in combos:
            combos.append(pair)
        if len(combos) >= 4:
            break
    starts = start_date_report(panel, book, oos, combos, capitals, OVERLAY_DEFAULT, rules)
    beat_fraction = None
    if pick:
        match = next((
            row for row in starts
            if row["variant"] == pick["variant"] and row["cadence"] == pick["cadence"]
            and row["capital"] == PICKS_CAPITAL
        ), None)
        if match:
            beat_fraction = match["hold_to_end"].get("beat_current_fraction")
    decision = recommend(current_2k, chosen_2k or pick or {}, beat_fraction)
    loaded = [symbol for symbol in rank_symbols if symbol in histories]
    return {
        "label": "RESEARCH",
        "orders": "none",
        "recommendation_text": decision["sentence"],
        "recommendation_action": decision["action"],
        "config_hash": cfg.config_hash,
        "configured_rule": {"variant": CURRENT_ID, "cadence": CURRENT_CADENCE},
        "selection_capital": SELECT_CAPITAL,
        "picks_capital": PICKS_CAPITAL,
        "in_sample_fraction": IN_SAMPLE_FRACTION,
        "split_date": oos[0] if parts else None,
        "start": trade[0] if trade else None,
        "end": trade[-1] if trade else None,
        "capitals": capitals,
        "cadences": list(CADENCES),
        "variants": [spec.id for spec in variants],
        "variant_count": len(variants),
        "survivorship": SURVIVORSHIP,
        "universe": {
            "source": doc.get("source"),
            "retrieved": doc.get("retrieved"),
            "sp500_count": len(doc.get("symbols") or []),
            "rank_symbols": len(rank_symbols),
            "loaded": len(loaded),
        },
        "costs": {
            "stock_bps": 5.0,
            "etf_bps": 2.0,
            "overlay_1x": OVERLAY_DEFAULT,
            "no_fee": 0.0,
            "note": "1x charges $1 per fill. no_fee charges $0 per fill. Basis points stay 5 and 2.",
        },
        "selection": pick,
        "in_sample": selection,
        "rows": rows,
        "current_2000": current_2k,
        "chosen_2000": chosen_2k,
        "start_dates": starts,
        "intraday": intraday or {
            "available": False,
            "reason": "Hourly bars were not loaded for this run.",
        },
        "decision_rule": (
            "The combo with the best in-sample Sharpe at $100,000 and 1x costs "
            "is the pick. Recommend a change only when that pick also has a "
            "higher $2,000 out-of-sample Sharpe and return than weekly "
            "rot_n3_lb12_1_none, and beats that rule on at least half of the "
            "out-of-sample month-start hold-to-end paths."
        ),
    }


def render_frequency(report):
    lines = [
        "# Rebalance frequency (RESEARCH)",
        "",
        report["recommendation_text"],
        "",
        report["decision_rule"],
        "",
        report["survivorship"],
        "",
        f"Window {report.get('start')} to {report.get('end')}. "
        f"Out of sample starts {report.get('split_date')}. "
        f"Variants {report.get('variant_count')}. "
        f"Desk hash `{report.get('config_hash')}` was not changed.",
        "",
        "## $2,000 out of sample, 1x costs",
        "",
        "| Variant | Cadence | Return | CAGR | Max DD | Sharpe | Trades | Fees | Rebalances |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    focus = set(FOCUS_IDS)
    subset = [
        row for row in report["rows"]
        if row["capital"] == PICKS_CAPITAL and row["cost"] == "1x" and row["variant"] in focus
    ]
    subset.sort(key=lambda row: (-(row["sharpe"] if row["sharpe"] is not None else -1e9), row["variant"], row["cadence"]))
    for row in subset:
        lines.append(
            f"| {row['variant']} | {row['cadence']} | {_pct(row.get('total_return'))} | "
            f"{_pct(row.get('cagr'))} | {_pct(row.get('max_drawdown'))} | {_num(row.get('sharpe'))} | "
            f"{row.get('trades')} | {_num(row.get('total_fees'))} | {row.get('rebalances')} |")
    lines.append("")
    lines.append(
        "These five variants are the named set. The other variants in the "
        "36-name grid are in the JSON `rows` list. Fees are the $1-per-fill "
        "overlay. Basis points are separate and stay on in the no-fee column "
        "of the next table. A faster cadence places more trades, so the "
        "overlay is a larger share of a small account.")
    lines.append("")
    lines.append("## Chosen and current at every capital")
    lines.append("")
    lines.append("| Book | Capital | Cost | Return | CAGR | Max DD | Sharpe | Trades | Fees |")
    lines.append("| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    books = {(CURRENT_ID, CURRENT_CADENCE)}
    if report.get("selection"):
        books.add((report["selection"]["variant"], report["selection"]["cadence"]))
    for row in report["rows"]:
        if (row["variant"], row["cadence"]) not in books:
            continue
        lines.append(
            f"| {row['cadence']} {row['variant']} | {int(row['capital'])} | {row['cost']} | "
            f"{_pct(row.get('total_return'))} | {_pct(row.get('cagr'))} | {_pct(row.get('max_drawdown'))} | "
            f"{_num(row.get('sharpe'))} | {row.get('trades')} | {_num(row.get('total_fees'))} |")
    lines.append("")
    lines.append("## Start dates")
    lines.append("")
    lines.append(
        "Each figure is across month-start paths in the out-of-sample window. "
        "Hold-to-end runs from that month to the sample end. Rolling 12-month "
        "windows stop a year later. Beat % is the share of paths with a higher "
        "return than weekly rot_n3_lb12_1_none on the same dates.")
    lines.append("")
    lines.append("| Variant | Cadence | Capital | Hold median | Hold worst | Hold best | Hold worst DD | Hold beat % | 12m median | 12m worst | 12m best | 12m beat % |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in report.get("start_dates") or []:
        hold = row["hold_to_end"]
        roll = row["rolling_12m"]
        lines.append(
            f"| {row['variant']} | {row['cadence']} | {int(row['capital'])} | "
            f"{_pct(hold.get('median'))} | {_pct(hold.get('worst'))} | {_pct(hold.get('best'))} | "
            f"{_pct(hold.get('worst_max_drawdown'))} | {_pct(hold.get('beat_current_fraction'))} | "
            f"{_pct(roll.get('median'))} | {_pct(roll.get('worst'))} | {_pct(roll.get('best'))} | "
            f"{_pct(roll.get('beat_current_fraction'))} |")
    lines.append("")
    intra = report.get("intraday") or {}
    lines.append("## Intraday")
    lines.append("")
    if not intra.get("available"):
        lines.append(intra.get("reason") or "Hourly bars were not available.")
    else:
        lines.append(intra.get("note") or "")
        missing = intra.get("missing_hourly") or []
        if missing:
            lines.append("")
            lines.append(
                "No hourly file for: " + ", ".join(missing) + ". "
                + (intra.get("missing_reason") or ""))
        lines.append("")
        lines.append(
            "Returns below are 1x costs ($1 per fill). Sharpe for the hourly "
            "and 4-hour books uses the last mark of each calendar day, "
            "annualised with 252 sessions, so it sits next to the daily and "
            "weekly Sharpe. no-fee is $0 per fill with the same basis points.")
        lines.append("")
        one_x = [row for row in (intra.get("rows") or []) if row.get("cost") == "1x"]
        capitals = []
        for row in one_x:
            if row["capital"] not in capitals:
                capitals.append(row["capital"])
        header = " | ".join(f"${int(capital):,}" for capital in capitals)
        lines.append(f"| Variant | Cadence | {header} | $2k no-fee | Trades @ $2k | Fees @ $2k |")
        lines.append("| --- | --- | " + " | ".join(["---:"] * len(capitals)) + " | ---: | ---: | ---: |")
        no_fee = {
            (row["variant"], row["cadence"]): row
            for row in (intra.get("rows") or [])
            if row.get("cost") == "no_fee" and row.get("capital") == PICKS_CAPITAL
        }
        groups = {}
        order = []
        for row in one_x:
            key = (row["variant"], row["cadence"])
            if key not in groups:
                groups[key] = {}
                order.append(key)
            groups[key][row["capital"]] = row
        for key in order:
            by_capital = groups[key]
            at_2k = by_capital.get(PICKS_CAPITAL) or {}
            fee_row = no_fee.get(key) or {}
            cells = " | ".join(_pct((by_capital.get(capital) or {}).get("total_return")) for capital in capitals)
            lines.append(
                f"| {key[0]} | {key[1]} | {cells} | {_pct(fee_row.get('total_return'))} | "
                f"{at_2k.get('trades')} | {_num(at_2k.get('total_fees'))} |")
    lines.append("")
    lines.append("Research, not advice. No order is sent. The configured rule was not changed.")
    lines.append("")
    return "\n".join(lines)


def _pct(value):
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def _num(value):
    if value is None:
        return "n/a"
    return f"{value:.2f}"


def write_frequency_report(directory, report):
    os.makedirs(directory, exist_ok=True)
    json_path = os.path.join(directory, JSON_NAME)
    md_path = os.path.join(directory, MD_NAME)
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, default=str)
        handle.write("\n")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_frequency(report))
    return json_path, md_path


def yahoo_symbol(symbol):
    return symbol.replace(".", "-")


def fetch_yahoo_daily(symbols, start, end, cache_dir):
    """Split-adjusted Yahoo daily bars. Close is used, not the dividend-adjusted series."""
    import yfinance as yf
    from sakibdesk.backtest.data import Bar, cache_path, write_csv
    ymap = {yahoo_symbol(symbol): symbol for symbol in symbols}
    missing = []
    written = 0
    tickers = list(ymap)
    for offset in range(0, len(tickers), 40):
        batch = tickers[offset:offset + 40]
        frame = yf.download(
            batch, start=start, end=end, auto_adjust=False, group_by="ticker",
            threads=True, progress=False)
        for ticker in batch:
            symbol = ymap[ticker]
            try:
                sub = frame if len(batch) == 1 else frame[ticker]
                sub = sub.dropna(subset=["Close"])
            except Exception:
                missing.append(symbol)
                continue
            bars = []
            for stamp, row in sub.iterrows():
                try:
                    bars.append(Bar(
                        str(stamp)[:10], float(row["Open"]), float(row["High"]),
                        float(row["Low"]), float(row["Close"]), float(row["Volume"])))
                except (TypeError, ValueError):
                    continue
            if not bars:
                missing.append(symbol)
                continue
            write_csv(cache_path(cache_dir, symbol), bars)
            written += 1
    return written, missing


def daily_sampled_sharpe(path):
    """Sharpe of the last mark on each calendar day, annualised with 252.

    Hourly bars would otherwise be treated as sessions. Sampling the day
    keeps the hourly book comparable to the daily book.
    """
    from sakibdesk.backtest.metrics import sharpe as sharpe_of
    last = {}
    for point in (path or {}).get("curve") or []:
        day = str(point.get("date") or "")[:10]
        equity = point.get("equity")
        if day and equity is not None:
            last[day] = float(equity)
    equities = [float((path or {}).get("capital") or 0.0)]
    equities.extend(last[day] for day in sorted(last))
    rets = []
    for prev, cur in zip(equities, equities[1:]):
        if prev:
            rets.append(cur / prev - 1.0)
    if len(rets) < 2:
        return None
    return sharpe_of(rets)


def _read_hourly(path):
    import csv
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            try:
                out[row["datetime"]] = (float(row["open"]), float(row["close"]))
            except (KeyError, TypeError, ValueError):
                continue
    return out


def run_hourly_comparison(hourly_dir, histories, rank_symbols, variants=None):
    """Hourly and 4-hour rebalance versus daily and weekly on the Yahoo window.

    The signal stays the daily rank (closes before that session). Hourly
    bars change when the book trades, not how the score is defined. Every
    4 hours is the 09:30 and 13:30 New York bar. The path is still marked
    on the later hours of that session, including 15:30 when Yahoo has it.
    """
    from sakibdesk.backtest.rotating import Panel
    spy_hours = _read_hourly(os.path.join(hourly_dir, "SPY.csv"))
    daily_dates = set(histories["SPY"].dates) if histories.get("SPY") is not None else set()
    stamps = sorted(stamp for stamp in spy_hours if stamp[:10] in daily_dates)
    if len(stamps) < 100:
        return {
            "available": False,
            "reason": (
                "Yahoo 1h bars were not usable. SPY hourly history in the cache "
                f"has {len(stamps)} stamps that also exist on the daily calendar."
            ),
        }
    names = [symbol for symbol in rank_symbols if symbol not in ("SPY", "QQQ", "RSP")]
    expected = list(names) + ["SPY", "QQQ", "RSP"]
    missing = []
    series = {}
    for symbol in expected:
        bars = spy_hours if symbol == "SPY" else _read_hourly(os.path.join(hourly_dir, symbol + ".csv"))
        if not bars:
            missing.append(symbol)
        series[symbol] = bars
    first_day, last_day = stamps[0][:10], stamps[-1][:10]
    daily_panel = build_panel(histories, names, end=last_day)
    daily_book = RankBook(daily_panel, Rules())
    daily_index = daily_panel.index
    daily_sessions = [day for day in daily_panel.dates if first_day <= day <= last_day]

    def signal_index_of(stamp):
        return daily_index[stamp[:10]]

    opens, closes, dvols = {}, {}, {}
    for symbol in expected:
        bars = series[symbol]
        opens[symbol] = []
        closes[symbol] = []
        dvols[symbol] = []
        for stamp in stamps:
            bar = bars.get(stamp)
            if bar is None:
                opens[symbol].append(None)
                closes[symbol].append(None)
                dvols[symbol].append(None)
            else:
                opens[symbol].append(bar[0])
                closes[symbol].append(bar[1])
                dvols[symbol].append(None)
    hour_panel = Panel(stamps, names, opens, closes, dvols)
    rules = Rules()
    specs = list(variants) if variants is not None else [BY_VARIANT[spec_id] for spec_id in FOCUS_IDS]
    capitals = default_capitals(SELECT_CAPITAL)
    clocks = {"09:30", "13:30"}
    rows = []

    def add(spec, cadence, sessions, panel, book, signal, engine_cadence, trade_clocks):
        for capital in capitals:
            for overlay, cost_name in ((OVERLAY_DEFAULT, "1x"), (0.0, "no_fee")):
                path = simulate(
                    panel, spec, sessions, capital, True, 1.0, overlay, book, rules,
                    engine_cadence, signal_index_of=signal, clocks=trade_clocks)
                metrics = _metrics_of(path)
                if cadence in ("hourly", "4hour"):
                    metrics["sharpe"] = daily_sampled_sharpe(path)
                rows.append({
                    "variant": spec.id,
                    "cadence": cadence,
                    "capital": capital,
                    "cost": cost_name,
                    "rebalances": len(path.get("rebalances") or []),
                    **metrics,
                })

    for spec in specs:
        add(spec, "hourly", stamps, hour_panel, daily_book, signal_index_of, "session", None)
        add(spec, "4hour", stamps, hour_panel, daily_book, signal_index_of, "session", clocks)
        add(spec, "daily", daily_sessions, daily_panel, daily_book, None, "session", None)
        add(spec, "weekly", daily_sessions, daily_panel, daily_book, None, "weekly", None)
    note = (
        f"Yahoo 1h bars, regular session, {stamps[0]} through {stamps[-1]} "
        f"({len(stamps)} SPY hours, {len(daily_sessions)} daily sessions). "
        "This is the free Yahoo window of about 730 days, not the 2021 study "
        "and not the walk-forward split. The signal is the daily rank using "
        "closes before that session, so hourly and 4-hour runs trade the same "
        "momentum score more often. Every 4 hours rebalances on the 09:30 and "
        "13:30 New York bars and is still marked through the later hours. "
        "Daily and weekly rows use the daily cache on these same dates. "
        "no_fee keeps 5 bps on single names and 2 bps on ETFs and charges "
        "$0 per fill. Prices are Yahoo Close, not Adj Close, so dividends "
        "are not in the return. These bars are not from Alpaca."
    )
    return {
        "available": True,
        "note": note,
        "rows": rows,
        "missing_hourly": missing,
        "missing_reason": (
            "Yahoo's 1h download returned no bars for each of these symbols. "
            "The error was: 1h data not available for the requested start and "
            "end. The requested range must be within the last 730 days."
        ),
        "stamps": len(stamps),
        "daily_sessions": len(daily_sessions),
        "start": stamps[0],
        "end": stamps[-1],
    }
