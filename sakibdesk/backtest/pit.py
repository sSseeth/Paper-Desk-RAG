"""Point-in-time S&P 500 momentum. Research only.

Membership comes from the public fja05680 history through 2026-08-18, then
from dated S&P Dow Jones announcements and a Paramount Skydance 8-K for the
renames after that. The desk watchlist is today's list, not a historical
membership, so it is not included. Nothing here submits an order or edits
the live config.
"""

import csv
import os
from datetime import date

from sakibdesk.backtest.frequency import FOCUS_IDS
from sakibdesk.backtest.rotating import (
    CADENCES,
    OVERLAY_DEFAULT,
    Panel,
    RankBook,
    Rules,
    simulate,
)
from sakibdesk.backtest.rotating import BY_VARIANT

# Changes after the fja05680 file's last row (2026-08-18). Each date is the
# session the new set is effective, before the open.
EXTENSIONS = (
    {
        "date": "2026-09-21",
        "added": ("BE", "P", "ILMN"),
        "removed": ("TAP", "TTD", "BLDR"),
        "source": "S&P Dow Jones announcements effective 2026-09-21",
    },
    {
        "date": "2026-10-01",
        "added": ("VYLR",),
        "removed": (),
        "source": "S&P Dow Jones: Vylor added 2026-10-01 at the Corteva spin-off",
    },
    {
        "date": "2026-10-06",
        "added": ("TWLO", "SKYD"),
        "removed": ("WBD", "CTVA", "PSKY"),
        "source": (
            "S&P Dow Jones effective 2026-10-06, and Skydance 8-K: PSKY renamed "
            "SKYD on 2026-10-06. That one is a ticker change, not a failure."
        ),
    },
    {
        "date": "2026-11-04",
        "added": ("OKTA",),
        "removed": ("KVUE",),
        "source": "S&P Dow Jones: Okta replaced Kenvue effective 2026-11-04",
    },
    {
        "date": "2026-12-04",
        "added": ("RKT",),
        "removed": ("TECH",),
        "source": "S&P Dow Jones: Rocket Companies replaced Bio-Techne effective 2026-12-04",
    },
)
RENAMES = (("PSKY", "SKYD", "2026-10-06"),)
SOURCE_URL = (
    "https://github.com/fja05680/sp500/blob/master/"
    "S%26P%20500%20Historical%20Components%20%26%20Changes%20(Updated).csv"
)


def is_bankrupt(symbol):
    """Nasdaq fifth-letter Q. A one-letter ticker is not a bankruptcy suffix."""
    return len(symbol) >= 5 and symbol.endswith("Q") and symbol[:-1].isalpha()


def load_snapshots(path):
    """Rows of (date, tuple of tickers), ascending."""
    rows = []
    with open(path, newline="", encoding="utf-8", errors="replace") as handle:
        for row in csv.DictReader(handle):
            tickers = tuple(part.strip() for part in (row.get("tickers") or "").split(",") if part.strip())
            rows.append((row["date"], tickers))
    rows.sort(key=lambda item: item[0])
    return rows


def membership_events(snapshots, extensions=EXTENSIONS):
    """Full constituent sets on each change date, including the post-file extensions."""
    events = [(day, set(tickers)) for day, tickers in snapshots]
    current = set(events[-1][1]) if events else set()
    last = events[-1][0] if events else ""
    for item in extensions:
        if item["date"] <= last:
            continue
        current = (current - set(item["removed"])) | set(item["added"])
        events.append((item["date"], set(current)))
        last = item["date"]
    return events


def members_on(events, day):
    """Constituents on `day`, using the latest change date on or before it."""
    found = None
    for event_day, members in events:
        if event_day > day:
            break
        found = members
    return found or set()


def spells_of(events):
    """symbol -> [(start, end)] with end exclusive. end None means still in."""
    active = {}
    out = {}
    for day, members in events:
        for symbol in list(active):
            if symbol not in members:
                out.setdefault(symbol, []).append((active.pop(symbol), day))
        for symbol in members:
            if symbol not in active:
                active[symbol] = day
    for symbol, start in active.items():
        out.setdefault(symbol, []).append((start, None))
    return out


def _in_spell(spells, day):
    for start, end in spells:
        if start <= day and (end is None or day < end):
            return True
    return False


def _bar_map(history):
    return {bar.date: bar for bar in history.bars} if history is not None else {}


def build_pit_inputs(histories, events, sessions, mode):
    """Panel, forced exits, and a block list. Prices exist only inside a spell.

    `mode` is `last` (headline: last close, or zero if the symbol is a
    bankruptcy Q or there is no close), `shumway` (30 percent below the last
    close), or `wipe` (zero on every removal).
    """
    spells = spells_of(events)
    index = {day: i for i, day in enumerate(sessions)}
    names = [symbol for symbol in sorted(spells) if symbol not in ("SPY", "QQQ", "RSP")]
    opens = {symbol: [None] * len(sessions) for symbol in names}
    closes = {symbol: [None] * len(sessions) for symbol in names}
    volumes = {symbol: [None] * len(sessions) for symbol in names}
    forced = {}
    blocked_ranges = []
    missing = []
    priced = []
    for symbol in names:
        bars = _bar_map(histories.get(symbol))
        # A pure rename keeps the old series on the new symbol for the lookback.
        for old, new, when in RENAMES:
            if symbol == new:
                for day, bar in _bar_map(histories.get(old)).items():
                    if day < when and day not in bars:
                        bars[day] = bar
        any_price = False
        for day, bar in bars.items():
            slot = index.get(day)
            if slot is None or not _in_spell(spells[symbol], day):
                continue
            opens[symbol][slot] = bar.o
            closes[symbol][slot] = bar.c
            volumes[symbol][slot] = bar.c * bar.v
            any_price = True
        if any_price:
            priced.append(symbol)
        elif any(_overlaps(spell, sessions[0], sessions[-1]) for spell in spells[symbol]):
            missing.append(symbol)
        for start, end in spells[symbol]:
            if end is None or end > sessions[-1]:
                continue
            if end < sessions[0]:
                continue
            exit_day = next((day for day in sessions if day >= end), None)
            if exit_day is None:
                continue
            last = None
            for day in reversed(sessions):
                if day >= end:
                    continue
                slot = index[day]
                if closes[symbol][slot] is not None:
                    last = closes[symbol][slot]
                    break
            rename = any(old == symbol and when == end for old, _new, when in RENAMES)
            if rename and last is not None:
                price = last
            else:
                price = _exit_price(mode, last, is_bankrupt(symbol))
            forced.setdefault(exit_day, []).append((symbol, price))
            nxt = next((item[0] for item in spells[symbol] if item[0] >= end), None)
            blocked_ranges.append((symbol, exit_day, nxt or "9999-99-99"))
    for symbol in ("SPY", "QQQ", "RSP"):
        bars = _bar_map(histories.get(symbol))
        opens[symbol] = [None] * len(sessions)
        closes[symbol] = [None] * len(sessions)
        volumes[symbol] = [None] * len(sessions)
        for day, bar in bars.items():
            slot = index.get(day)
            if slot is None:
                continue
            opens[symbol][slot] = bar.o
            closes[symbol][slot] = bar.c
            volumes[symbol][slot] = bar.c * bar.v
    panel = Panel(sessions, names, opens, closes, volumes)

    def blocked(day):
        return {symbol for symbol, start, end in blocked_ranges if start <= day < end}

    exits = {day: tuple(pairs) for day, pairs in forced.items()}
    return panel, exits, blocked, {"missing": sorted(missing), "priced": priced, "spells": spells}


def _overlaps(spell, start, end):
    spell_start, spell_end = spell
    if spell_end is not None and spell_end <= start:
        return False
    if spell_start > end:
        return False
    return True


def _exit_price(mode, last, bankrupt):
    if last is None:
        return 0.0
    if mode == "wipe":
        return 0.0
    if mode == "shumway":
        return last * 0.70
    if bankrupt:
        return 0.0
    return last


def coverage(events, panel, sessions):
    """Share of member-sessions with a close, and the names never priced."""
    member_days = 0
    priced_days = 0
    missing_names = set()
    seen = set()
    for day in sessions:
        members = members_on(events, day)
        slot = panel.index.get(day)
        for symbol in members:
            member_days += 1
            seen.add(symbol)
            column = panel.closes.get(symbol)
            if column is not None and slot is not None and column[slot] is not None:
                priced_days += 1
            else:
                missing_names.add(symbol)
    never = sorted(symbol for symbol in seen if symbol in missing_names and not any(
        price is not None for price in (panel.closes.get(symbol) or [])
    ))
    sometimes = sorted(missing_names - set(never))
    return {
        "member_days": member_days,
        "priced_days": priced_days,
        "coverage": (priced_days / member_days) if member_days else None,
        "names": len(seen),
        "never_priced": never,
        "partially_missing": sometimes,
    }


def _pack(path, variant, cadence, cost, capital):
    metrics = (path or {}).get("metrics") or {}
    return {
        "variant": variant,
        "cadence": cadence,
        "cost": cost,
        "capital": capital,
        "total_return": metrics.get("total_return"),
        "cagr": metrics.get("annualised_return"),
        "max_drawdown": metrics.get("max_drawdown"),
        "trades": metrics.get("trades"),
    }


def run_grid(panel, exits, blocked, sessions, variants, costs):
    """`costs` is a list of (name, capital, overlay)."""
    rules = Rules()
    book = RankBook(panel, rules)
    rows = []
    for spec in variants:
        for cadence in CADENCES:
            for name, capital, overlay in costs:
                path = simulate(
                    panel, spec, sessions, capital, True, 1.0, overlay, book, rules,
                    cadence, forced_exits=exits, blocked=blocked)
                rows.append(_pack(path, spec.id, cadence, name, capital))
    return rows


def focus_variants():
    return [BY_VARIANT[spec_id] for spec_id in FOCUS_IDS]


def recommend_pit(primary, confirm):
    """Stay unless one combo leads the longest span and the 10-year span.

    Both lists are no-fee rows. The score is total return.
    """
    def best(rows):
        pool = [row for row in rows if row.get("total_return") is not None and row.get("cost") in (None, "no_fee")]
        if not pool:
            return None
        pool.sort(key=lambda row: (
            -row["total_return"],
            row["max_drawdown"] if row.get("max_drawdown") is not None else 1e9,
            row["variant"], row["cadence"],
        ))
        return pool[0]

    def find(rows, variant, cadence):
        for row in rows:
            if row.get("variant") == variant and row.get("cadence") == cadence and row.get("cost") in (None, "no_fee"):
                return row
        return None

    chosen = best(primary)
    current = find(primary, "rot_n3_lb12_1_none", "weekly")
    if chosen is None or current is None:
        return {"action": "stay", "sentence": "Stay on weekly rot_n3_lb12_1_none: the point-in-time spans did not produce a pair."}
    same = chosen["variant"] == "rot_n3_lb12_1_none" and chosen["cadence"] == "weekly"
    if same:
        return {
            "action": "stay",
            "sentence": (
                f"Stay on weekly rot_n3_lb12_1_none: it has the highest "
                f"point-in-time total return on the longest span "
                f"({chosen['total_return'] * 100:.1f}%)."
            ),
        }
    other = find(confirm, chosen["variant"], chosen["cadence"]) if confirm else None
    base = find(confirm, "rot_n3_lb12_1_none", "weekly") if confirm else None
    beats = (
        chosen["total_return"] > current["total_return"]
        and other is not None and base is not None
        and other["total_return"] > base["total_return"]
    )
    name = f"{chosen['cadence']} {chosen['variant']}"
    if beats:
        sentence = (
            f"Change to {name}: on the longest point-in-time span its total return is "
            f"{chosen['total_return'] * 100:.1f}% versus {current['total_return'] * 100:.1f}% "
            f"for weekly rot_n3_lb12_1_none, and it also leads the 10-year span "
            f"({other['total_return'] * 100:.1f}% versus {base['total_return'] * 100:.1f}%)."
        )
        action = "change"
    elif chosen["total_return"] > current["total_return"]:
        sentence = (
            f"Stay on weekly rot_n3_lb12_1_none: its longest point-in-time span total return is "
            f"{current['total_return'] * 100:.1f}%, and {name} leads that span "
            f"({chosen['total_return'] * 100:.1f}%) but does not also lead the 10-year span."
        )
        action = "stay"
    else:
        sentence = (
            f"Stay on weekly rot_n3_lb12_1_none: its longest point-in-time span total return is "
            f"{current['total_return'] * 100:.1f}%, and {name} does not beat it there."
        )
        action = "stay"
    return {"action": action, "variant": chosen["variant"], "cadence": chosen["cadence"], "sentence": sentence}


def latest_picks(panel, book, day, lookback=252, skip=21, n=3):
    """Top n on one session. Names without a prior close cannot rank."""
    index = panel.index[day]
    scored = book.ranked(lookback, skip, index)
    return [{"symbol": symbol, "trailing_return": value} for value, symbol in scored[:n]]


def _pct(value):
    if value is None:
        return "n/a"
    return f"{value * 100:,.1f}%"


def render_pit(report):
    lines = [
        "# Survivorship-free momentum (RESEARCH)",
        "",
        report.get("recommendation_text") or "",
        "",
        report.get("decision_rule") or "",
        "",
        report.get("method") or "",
        "",
        f"Desk hash `{report.get('config_hash')}` was not changed.",
        "",
        "## Coverage",
        "",
    ]
    cov = report.get("coverage") or {}
    lines.append(
        f"Member-sessions with a close: {cov.get('priced_days')} of {cov.get('member_days')} "
        f"({_pct(cov.get('coverage'))}). Names in the window: {cov.get('names')}. "
        f"Never priced: {len(cov.get('never_priced') or [])}. "
        f"Priced on only some member-sessions: {len(cov.get('partially_missing') or [])}."
    )
    lines.append("")
    never = cov.get("never_priced") or []
    if never:
        lines.append("Never priced: " + ", ".join(never) + ".")
        lines.append("")
    lines.append(
        "A name with no prices cannot be ranked. It is listed here and is not replaced "
        "without that being visible. A held name that leaves the index is sold on the "
        "removal session. The headline sells at the last close, or at zero when the "
        "ticker is a bankruptcy Q or there is no close. Shumway sells 30 percent below "
        "the last close. Wipe sells at zero on every removal."
    )
    lines.append("")
    lines.append("## This week's picks")
    lines.append("")
    lines.append(report.get("picks_note") or "")
    lines.append("")
    lines.append("| Symbol | Trailing 12-1 return |")
    lines.append("| --- | ---: |")
    for row in report.get("picks") or []:
        lines.append(f"| {row.get('symbol')} | {_pct(row.get('trailing_return'))} |")
    lines.append("")
    header = "| Book | Total return | CAGR | Max drawdown | 1x total return |"
    rule = "| --- | ---: | ---: | ---: | ---: |"
    for block in report.get("spans") or []:
        lines.append(f"## {block['years']} years, {block.get('start')} to {block.get('end')}")
        lines.append("")
        lines.append(header)
        lines.append(rule)
        for row in block.get("table") or []:
            lines.append(
                f"| {row.get('label')} | {_pct(row.get('total_return'))} | {_pct(row.get('cagr'))} | "
                f"{_pct(row.get('max_drawdown'))} | {_pct(row.get('one_x'))} |"
            )
        lines.append("")
    sens = report.get("sensitivity") or []
    if sens:
        lines.append("## Delisting sensitivity, no per-fill fee")
        lines.append("")
        lines.append("| Span | Book | Last price | Shumway -30% | Wipe -100% |")
        lines.append("| --- | --- | ---: | ---: | ---: |")
        for row in sens:
            lines.append(
                f"| {row.get('years')} | {row.get('label')} | {_pct(row.get('last'))} | "
                f"{_pct(row.get('shumway'))} | {_pct(row.get('wipe'))} |"
            )
        lines.append("")
    intra = report.get("intraday") or {}
    lines.append("## Hourly")
    lines.append("")
    lines.append(intra.get("note") or "Hourly bars were not loaded.")
    lines.append("")
    if intra.get("rows"):
        lines.append("| Variant | Cadence | Total return | CAGR | Max drawdown |")
        lines.append("| --- | --- | ---: | ---: | ---: |")
        for row in intra["rows"]:
            lines.append(
                f"| {row.get('variant')} | {row.get('cadence')} | {_pct(row.get('total_return'))} | "
                f"{_pct(row.get('cagr'))} | {_pct(row.get('max_drawdown'))} |"
            )
        lines.append("")
    lines.append("## Ken French industries, 50 and 100 years")
    lines.append("")
    lines.append(
        "These are the value-weight top-3 industry results already computed from CRSP "
        "via Ken French. CRSP includes delisted firms. They are not recomputed here."
    )
    lines.append("")
    lines.append("| Span | Book | Total return | CAGR | Max drawdown |")
    lines.append("| --- | --- | ---: | ---: | ---: |")
    for row in report.get("french") or []:
        lines.append(
            f"| {row.get('years')} | {row.get('label')} | {_pct(row.get('total_return'))} | "
            f"{_pct(row.get('cagr'))} | {_pct(row.get('max_drawdown'))} |"
        )
    lines.append("")
    lines.append("Research, not advice. No order is sent. The configured rule was not changed.")
    lines.append("")
    return "\n".join(lines)


def _match(rows, variant, cadence, cost):
    for row in rows:
        if row.get("variant") == variant and row.get("cadence") == cadence and row.get("cost") == cost:
            return row
    return None


def run_pit_study(histories, events, french_rows, biased_rows):
    """Spans 2, 5, 10, and 25 years on the point-in-time universe.

    `french_rows` and `biased_rows` are already-computed comparison figures.
    The full rotating grid runs at no per-fill fee. The five named variants
    also run at 1x on a $2,000 account. Delisting sensitivities rerun those
    five on the 10- and 25-year spans.
    """
    from datetime import date as date_cls
    from sakibdesk.backtest.longhorizon import years_before
    from sakibdesk.backtest.rotating import ROTATING_GRID
    spy = histories.get("SPY")
    if spy is None or len(spy.dates) < 2:
        raise ValueError("SPY bars are required")
    sessions = [day for day in spy.dates if day >= "2000-01-01"]
    end = date_cls.fromisoformat(sessions[-1])
    print("building headline panel", len(sessions), flush=True)
    panel, exits, blocked, info = build_pit_inputs(histories, events, sessions, "last")
    rules = Rules()
    book = RankBook(panel, rules)
    focus = focus_variants()
    focus_ids = {spec.id for spec in focus}
    rest = [spec for spec in ROTATING_GRID if spec.id not in focus_ids]
    spans = []
    stored = {}
    for years in (25, 10, 5, 2):
        start = years_before(end, years).isoformat()
        window = [day for day in sessions if day >= start]
        print(f"span {years} {window[0]} {window[-1]} {len(window)}", flush=True)
        costs = (("no_fee", 100000.0, 0.0), ("1x", 2000.0, 1.0))
        rows = run_grid(panel, exits, blocked, window, focus, costs)
        if years in (25, 10):
            rows.extend(run_grid(panel, exits, blocked, window, rest, (("no_fee", 100000.0, 0.0),)))
        stored[years] = rows
        spans.append({
            "years": years,
            "start": window[0],
            "end": window[-1],
            "sessions": len(window),
            "rows": rows,
            "spy": _index_return(panel, "SPY", window),
        })
    long_rows = stored[25]
    ten_rows = stored[10]
    decision = recommend_pit(
        [row for row in long_rows if row["cost"] == "no_fee"],
        [row for row in ten_rows if row["cost"] == "no_fee"],
    )
    picks = latest_picks(panel, book, sessions[-1])
    members = members_on(events, sessions[-1])
    unpriced = sorted(symbol for symbol in members if panel.closes.get(symbol, [None])[panel.index[sessions[-1]]] is None)
    print("sensitivity", flush=True)
    sensitivity = []
    leader = decision.get("variant"), decision.get("cadence")
    targets = {("rot_n3_lb12_1_none", "weekly")}
    if leader[0]:
        targets.add(leader)
    for mode in ("shumway", "wipe"):
        print(" mode", mode, flush=True)
        spanel, sexits, sblocked, _sinfo = build_pit_inputs(histories, events, sessions, mode)
        sbook_rules = Rules()
        for years in (25, 10):
            start = years_before(end, years).isoformat()
            window = [day for day in sessions if day >= start]
            specs = [BY_VARIANT[item[0]] for item in targets]
            rows = run_grid(spanel, sexits, sblocked, window, specs, (("no_fee", 100000.0, 0.0),))
            for variant, cadence in targets:
                found = _match(rows, variant, cadence, "no_fee")
                bucket = next((item for item in sensitivity if item["years"] == years and item["variant"] == variant and item["cadence"] == cadence), None)
                if bucket is None:
                    base = _match(stored[years], variant, cadence, "no_fee")
                    bucket = {
                        "years": years,
                        "variant": variant,
                        "cadence": cadence,
                        "label": f"{cadence} {variant}",
                        "last": None if base is None else base.get("total_return"),
                        "shumway": None,
                        "wipe": None,
                    }
                    sensitivity.append(bucket)
                bucket[mode] = None if found is None else found.get("total_return")
    # coverage uses the 25-year window
    start_25 = next(block["start"] for block in spans if block["years"] == 25)
    cov = coverage(events, panel, [day for day in sessions if day >= start_25])
    return {
        "panel_note": info,
        "spans": spans,
        "coverage": cov,
        "decision": decision,
        "picks": picks,
        "unpriced_on_last_day": unpriced,
        "members_on_last_day": len(members),
        "last_day": sessions[-1],
        "sensitivity": sensitivity,
        "file_end": events[-1][0],
    }


def _index_return(panel, symbol, sessions):
    """Gross close-to-close total return. No trading cost."""
    from sakibdesk import accounting
    from sakibdesk.backtest.metrics import annualised
    prices = []
    for day in sessions:
        slot = panel.index.get(day)
        column = panel.closes.get(symbol)
        if slot is None or column is None or column[slot] is None:
            continue
        prices.append((day, column[slot]))
    if len(prices) < 2 or prices[0][1] <= 0:
        return None
    equities = [price / prices[0][1] for _day, price in prices]
    end_equity = equities[-1]
    return {
        "total_return": end_equity - 1.0,
        "cagr": annualised(1.0, end_equity, prices[0][0], prices[-1][0]),
        "max_drawdown": accounting.max_drawdown(equities),
    }


def write_pit(directory, report):
    import json
    os.makedirs(directory, exist_ok=True)
    json_path = os.path.join(directory, "survivorship_free.json")
    md_path = os.path.join(directory, "survivorship_free.md")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, default=str)
        handle.write("\n")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_pit(report))
    return json_path, md_path
