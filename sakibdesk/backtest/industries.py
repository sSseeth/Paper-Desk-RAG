"""RESEARCH industry momentum. Not the live rule.

Ken French 49 industry portfolios stand in for single stocks before a free
single-name history exists. The rule shape is the desk's: top 3 by trailing
return, daily lookbacks, and the same rebalance cadences. It does not submit
orders and it does not edit policy.json, watchlist.json, or momo.json.
"""

import json
import os
import zipfile
from datetime import date

from sakibdesk import accounting
from sakibdesk.backtest.longhorizon import years_before
from sakibdesk.backtest.metrics import annualised
from sakibdesk.backtest.rotating import (
    CADENCES,
    ETF_BPS,
    STOCK_BPS,
    Panel,
    RankBook,
    Rules,
    Variant,
    simulate,
)

CURRENT_INDUSTRY = "ind_n3_lb12_1_none"
CURRENT_CADENCE = "weekly"
STOCK_RULE = "rot_n3_lb12_1_none"
INDUSTRY_YEARS = (2, 5, 10, 25, 50, 100)
STOCK_YEARS = (2, 5, 10, 25)
CAPITAL = 100_000.0
JSON_NAME = "long_horizon.json"
MD_NAME = "long_horizon.md"
CADENCE_LABEL = {
    "session": "daily",
    "2session": "2-session",
    "3session": "3-session",
    "weekly": "weekly",
    "2week": "2-week",
    "monthly": "monthly",
}

# Top 3 industries. Lookbacks match the stock grid. Regime none and spy
# on each lookback. The spy filter uses the CRSP market, not the SPY ETF.
INDUSTRY_VARIANTS = (
    Variant("ind_n3_lb12_1_none", 3, 252, 21, "12_1", "none", "12-1, no regime"),
    Variant("ind_n3_lb12_1_spy", 3, 252, 21, "12_1", "spy", "12-1, market regime"),
    Variant("ind_n3_lb120_none", 3, 120, 0, "120", "none", "120 sessions, no regime"),
    Variant("ind_n3_lb120_spy", 3, 120, 0, "120", "spy", "120 sessions, market regime"),
    Variant("ind_n3_lb60_none", 3, 60, 0, "60", "none", "60 sessions, no regime"),
    Variant("ind_n3_lb60_spy", 3, 60, 0, "60", "spy", "60 sessions, market regime"),
)
STOCK_OF = {
    "ind_n3_lb12_1_none": "rot_n3_lb12_1_none",
    "ind_n3_lb12_1_spy": "rot_n3_lb12_1_spy",
    "ind_n3_lb120_none": "rot_n3_lb120_none",
    "ind_n3_lb120_spy": "rot_n3_lb120_spy",
    "ind_n3_lb60_none": "rot_n3_lb60_none",
    "ind_n3_lb60_spy": "rot_n3_lb60_spy",
}


def parse_sic_ranges(text):
    """French 49 SIC ranges. Each row is (low, high, code, label)."""
    import re
    current = None
    ranges = []
    for line in text.splitlines():
        head = re.match(r"\s*\d+\s+([A-Za-z]+)\s+\S", line)
        if head and "-" not in line[:18]:
            parts = line.split()
            # "1 Agric Agriculture..." -> code is the second token
            if len(parts) >= 2 and parts[0].isdigit():
                current = parts[1]
            continue
        span = re.match(r"\s*(\d{4})-(\d{4})\s+(.*)$", line)
        if span and current:
            ranges.append((int(span.group(1)), int(span.group(2)), current, span.group(3).strip()))
    return ranges


def industry_labels(text):
    """Code to the short description on the French header line."""
    import re
    labels = {}
    for line in text.splitlines():
        match = re.match(r"\s*\d+\s+([A-Za-z]+)\s+(.*)$", line)
        if match and "-" not in line[:18]:
            labels[match.group(1)] = " ".join(match.group(2).split())
    return labels


def classify_sic(sic, ranges):
    """French industry code for one SIC, or None when no range covers it."""
    try:
        number = int(sic)
    except (TypeError, ValueError):
        return None
    for low, high, code, _desc in ranges:
        if low <= number <= high:
            return code
    return None


def parse_industry_daily(text):
    """Value-weight and equal-weight daily simple returns, as decimals.

    Missing French codes (-99.99 and -999) are omitted for that industry-day.
    Annual blocks are not in this file. Returns
    ``{"vw": [(date, {industry: return})], "ew": [...], "vintage": str}``.
    """
    sections = {}
    current = None
    headers = None
    for line in text.splitlines():
        low = " ".join(line.lower().split())
        if "weighted" in low and "daily" in low:
            current = "ew" if "equal" in low else "vw"
            headers = None
            sections.setdefault(current, [])
            continue
        if current is None:
            continue
        raw = line.strip()
        if not raw:
            if sections[current]:
                current = None
            continue
        if raw.startswith(","):
            headers = [part.strip() for part in raw.split(",")[1:]]
            continue
        if headers is None:
            continue
        token = raw.split(",")[0].strip()
        if len(token) != 8 or not token.isdigit():
            continue
        parts = [part.strip() for part in raw.split(",")]
        values = {}
        for name, part in zip(headers, parts[1:]):
            if not name:
                continue
            try:
                number = float(part)
            except ValueError:
                continue
            if number <= -99.0:
                continue
            values[name] = number / 100.0
        sections[current].append((token, values))
    vintage = ""
    for line in text.splitlines():
        if line.strip():
            vintage = line.strip()
            break
    return {"vw": sections.get("vw") or [], "ew": sections.get("ew") or [], "vintage": vintage}


def _iso(token):
    return f"{token[0:4]}-{token[4:6]}-{token[6:8]}"


def _levels(dates, returns_by_date):
    """Prior-close open and close index. Missing days stay None and do not move the level."""
    level = 100.0
    opens, closes, volumes = [], [], []
    for day in dates:
        ret = returns_by_date.get(day)
        if ret is None:
            opens.append(None)
            closes.append(None)
            volumes.append(None)
            continue
        opens.append(level)
        level *= (1.0 + ret)
        closes.append(level)
        volumes.append(1.0)
    return opens, closes, volumes


def industry_panel(rows, market_points):
    """Price panel whose names are industries. SPY is the CRSP market index.

    `rows` is the parsed daily list for one weighting. `market_points` is
    ``[(YYYYMMDD, decimal total return)]``. A missing market day earns zero
    so the 200-day average stays defined.
    """
    dates = [_iso(token) for token, _values in rows]
    names = []
    seen = set()
    for _token, values in rows:
        for name in values:
            if name not in seen:
                seen.add(name)
                names.append(name)
    by_name = {name: {} for name in names}
    for token, values in rows:
        day = _iso(token)
        for name, ret in values.items():
            by_name[name][day] = ret
    market = {_iso(token): ret for token, ret in market_points}
    opens, closes, volumes = {}, {}, {}
    for name in names:
        opens[name], closes[name], volumes[name] = _levels(dates, by_name[name])
    # A missing market day earns zero so the 200-day average has no holes.
    level = 100.0
    m_open, m_close, m_vol = [], [], []
    for day in dates:
        ret = market.get(day, 0.0)
        m_open.append(level)
        level *= (1.0 + ret)
        m_close.append(level)
        m_vol.append(1.0)
    opens["SPY"], closes["SPY"], volumes["SPY"] = m_open, m_close, m_vol
    return Panel(dates, names, opens, closes, volumes)


def _metrics(path, capital):
    metrics = (path or {}).get("metrics") or {}
    return {
        "total_return": metrics.get("total_return"),
        "cagr": metrics.get("annualised_return"),
        "max_drawdown": metrics.get("max_drawdown"),
        "end_equity": metrics.get("end_equity"),
        "trades": metrics.get("trades"),
    }


def compound_gross(points, start, end):
    """Gross total return of decimal period returns inside the date window.

    `points` are ``(YYYY-MM-DD, return)``. No trading cost is charged.
    """
    kept = [(day, ret) for day, ret in points if start <= day <= end]
    if len(kept) < 2:
        return None
    equity = 1.0
    equities = [1.0]
    for _day, ret in kept:
        equity *= (1.0 + ret)
        equities.append(equity)
    start_day, end_day = kept[0][0], kept[-1][0]
    # The first return is the move from the open of the window.
    end_equity = equities[-1]
    return {
        "total_return": end_equity - 1.0,
        "cagr": annualised(1.0, end_equity, start_day, end_day),
        "max_drawdown": accounting.max_drawdown(equities),
        "start": start_day,
        "end": end_day,
        "observations": len(kept),
    }


def _row(variant, cadence, path):
    metrics = _metrics(path, CAPITAL)
    return {
        "variant": variant.id,
        "stock_variant": STOCK_OF.get(variant.id, variant.id),
        "cadence": cadence,
        "cadence_label": CADENCE_LABEL.get(cadence, cadence),
        "regime": variant.regime,
        "lookback": variant.lookback_id,
        "total_return": metrics["total_return"],
        "cagr": metrics["cagr"],
        "max_drawdown": metrics["max_drawdown"],
        "trades": metrics["trades"],
    }


def run_weight(panel, sessions, rules, book):
    """Every industry variant and cadence. One capital, basis points, no dollar fee."""
    rows = []
    snapshot = None
    for variant in INDUSTRY_VARIANTS:
        for cadence in CADENCES:
            path = simulate(
                panel, variant, sessions, CAPITAL, True, 1.0, 0.0, book, rules, cadence)
            row = _row(variant, cadence, path)
            rows.append(row)
            if variant.id == CURRENT_INDUSTRY and cadence == CURRENT_CADENCE:
                snap = path.get("snapshot") or {}
                snapshot = {
                    "date": snap.get("rebalance"),
                    "targets": list(snap.get("targets") or []),
                }
    return rows, snapshot


def _leader(rows):
    pool = [row for row in rows if row.get("total_return") is not None]
    if not pool:
        return None
    pool.sort(key=lambda row: (
        -row["total_return"],
        -(row["cagr"] if row.get("cagr") is not None else -1e9),
        row["max_drawdown"] if row.get("max_drawdown") is not None else 1e9,
        row["variant"],
        row["cadence"],
    ))
    return pool[0]


def _find(rows, variant, cadence):
    for row in rows:
        if row.get("variant") == variant and row.get("cadence") == cadence:
            return row
    return None


def recommend_industry(primary_rows, confirm_rows, primary_label, confirm_label):
    """Stay unless one combo leads the longest industry span and the 50-year span.

    The score is value-weight total return. Equal-weight results are not
    read. A change also has to beat weekly 12-1 on the 50-year industry span.
    """
    chosen = _leader(primary_rows)
    current = _find(primary_rows, CURRENT_INDUSTRY, CURRENT_CADENCE)
    if chosen is None or current is None:
        return {
            "action": "stay",
            "sentence": (
                f"Stay on weekly {STOCK_RULE}: the industry spans did not "
                "produce a comparable pair."
            ),
        }
    same = chosen["variant"] == CURRENT_INDUSTRY and chosen["cadence"] == CURRENT_CADENCE
    stock_name = f"{chosen['cadence_label']} {chosen['stock_variant']}"
    current_txt = _pct(current.get("total_return"))
    if same:
        return {
            "action": "stay",
            "variant": STOCK_RULE,
            "cadence": CURRENT_CADENCE,
            "sentence": (
                f"Stay on weekly {STOCK_RULE}: it has the highest value-weight "
                f"industry total return on {primary_label} "
                f"({current_txt}, CAGR {_pct(current.get('cagr'))})."
            ),
        }
    beats_primary = (
        chosen.get("total_return") is not None
        and current.get("total_return") is not None
        and chosen["total_return"] > current["total_return"]
    )
    confirm_chosen = _find(confirm_rows, chosen["variant"], chosen["cadence"]) if confirm_rows else None
    confirm_current = _find(confirm_rows, CURRENT_INDUSTRY, CURRENT_CADENCE) if confirm_rows else None
    beats_confirm = (
        confirm_chosen is not None and confirm_current is not None
        and confirm_chosen.get("total_return") is not None
        and confirm_current.get("total_return") is not None
        and confirm_chosen["total_return"] > confirm_current["total_return"]
    )
    if beats_primary and beats_confirm:
        sentence = (
            f"Change to {stock_name}: on {primary_label} its value-weight "
            f"industry total return is {_pct(chosen.get('total_return'))} versus "
            f"{current_txt} for weekly {STOCK_RULE}, and it also leads the "
            f"{confirm_label} industry span "
            f"({_pct(confirm_chosen.get('total_return'))} versus "
            f"{_pct(confirm_current.get('total_return'))})."
        )
        action = "change"
    elif beats_primary:
        sentence = (
            f"Stay on weekly {STOCK_RULE}: its value-weight industry total return "
            f"on {primary_label} is {current_txt}, and {stock_name} leads that span "
            f"({_pct(chosen.get('total_return'))}) but does not also lead the "
            f"{confirm_label} industry span."
        )
        action = "stay"
    else:
        sentence = (
            f"Stay on weekly {STOCK_RULE}: its value-weight industry total return "
            f"on {primary_label} is {current_txt}, and {stock_name} does not beat it there."
        )
        action = "stay"
    return {
        "action": action,
        "variant": chosen["stock_variant"],
        "cadence": chosen["cadence"],
        "industry_variant": chosen["variant"],
        "sentence": sentence,
    }


def run_industry_spans(vw_rows, ew_rows, market_points):
    """Value-weight and equal-weight industry grids for every span."""
    market_iso = [(_iso(token), ret) for token, ret in market_points]
    vw_panel = industry_panel(vw_rows, market_points)
    ew_panel = industry_panel(ew_rows, market_points)
    rules = Rules(watchlist_size=49, liquidity_window=1, min_price=0.01, min_dollar=0.0, sma_window=200)
    books = {"vw": RankBook(vw_panel, rules), "ew": RankBook(ew_panel, rules)}
    panels = {"vw": vw_panel, "ew": ew_panel}
    end = date.fromisoformat(vw_panel.dates[-1])
    file_start = vw_panel.dates[0]
    spans = []
    latest = None
    for years in INDUSTRY_YEARS:
        requested = years_before(end, years).isoformat()
        sessions = [day for day in vw_panel.dates if requested <= day <= vw_panel.dates[-1]]
        if len(sessions) < 2:
            continue
        print(f"industry {years}y {sessions[0]} {sessions[-1]} n {len(sessions)}", flush=True)
        block = {
            "years": years,
            "requested_start": requested,
            "actual_start": sessions[0],
            "end": sessions[-1],
            "sessions": len(sessions),
            "file_start": file_start,
            "short_of_request": file_start > requested,
            "uses_full_file": sessions[0] == file_start,
            "weights": {},
        }
        for weight in ("vw", "ew"):
            rows, snapshot = run_weight(panels[weight], sessions, rules, books[weight])
            market = compound_gross(market_iso, sessions[0], sessions[-1])
            block["weights"][weight] = {
                "rows": rows,
                "leader": _leader(rows),
                "market": market,
            }
            if weight == "vw" and snapshot:
                latest = snapshot
        spans.append(block)
    return spans, latest


def load_industry_bundle(directory):
    """Daily 49-industry returns and the daily market. None if a zip is missing."""
    industry_path = os.path.join(directory, "49_Industry_Portfolios_daily_CSV.zip")
    factor_path = os.path.join(directory, "F-F_Research_Data_Factors_daily_CSV.zip")
    if not os.path.exists(industry_path) or not os.path.exists(factor_path):
        return None
    with zipfile.ZipFile(industry_path) as archive:
        text = archive.read(archive.namelist()[0]).decode("latin1")
    parsed = parse_industry_daily(text)
    from sakibdesk.backtest.longhorizon import parse_column_text
    with zipfile.ZipFile(factor_path) as archive:
        factor_text = archive.read(archive.namelist()[0]).decode("latin1")
    mkt = parse_column_text(factor_text, "Mkt-RF")
    rf = dict(parse_column_text(factor_text, "RF"))
    market = [(token, value + rf[token]) for token, value in mkt if token in rf]
    return {
        "vw": parsed["vw"],
        "ew": parsed["ew"],
        "market": market,
        "vintage": parsed.get("vintage"),
    }


def attach_stock_market(blocks, market_points):
    """Gross Mkt-RF+RF over each stock span. The series can end before the stocks."""
    iso = [(_iso(token), ret) for token, ret in market_points]
    for block in blocks:
        block["market"] = compound_gross(iso, block.get("actual_start") or "", block.get("end") or "")
    return blocks


def prior_stock_blocks(report):
    """Percent rows from the previous stock-level study, no dollar fee.

    Accepts this module's own report or the earlier capital-based report.
    The $100,000 no-fee row is preferred because a round-lot minimum does
    not move it. Returns None when the file has no stock spans.
    """
    if not report:
        return None
    if report.get("stock"):
        return report["stock"]
    spans = []
    for block in report.get("spans") or []:
        if block.get("years") not in STOCK_YEARS:
            continue
        rows = []
        for row in block.get("rows") or []:
            if row.get("cost") != "no_fee":
                continue
            if row.get("capital") not in (100000, 100000.0):
                continue
            rows.append({
                "variant": row.get("variant"),
                "cadence": row.get("cadence"),
                "cadence_label": row.get("cadence_label") or CADENCE_LABEL.get(row.get("cadence"), row.get("cadence")),
                "total_return": row.get("total_return"),
                "cagr": row.get("cagr"),
                "max_drawdown": row.get("max_drawdown"),
                "trades": row.get("trades"),
            })
        if not rows:
            continue
        spans.append({
            "years": block.get("years"),
            "actual_start": block.get("actual_start"),
            "end": block.get("end"),
            "sessions": block.get("sessions"),
            "names_priced_at_start": block.get("names_priced_at_start"),
            "rank_symbols": block.get("rank_symbols"),
            "rows": rows,
        })
    return spans or None


def _pct(value):
    if value is None:
        return "n/a"
    return f"{value * 100:,.1f}%"


def _line(row):
    return (
        f"| {row.get('variant')} | {row.get('cadence_label') or row.get('cadence')} | "
        f"{_pct(row.get('total_return'))} | {_pct(row.get('cagr'))} | "
        f"{_pct(row.get('max_drawdown'))} |"
    )


def _top_and_current(rows, limit=8):
    ordered = [row for row in rows if row.get("total_return") is not None]
    ordered.sort(key=lambda row: -row["total_return"])
    chosen = ordered[:limit]
    current = _find(rows, CURRENT_INDUSTRY, CURRENT_CADENCE)
    keys = {(row["variant"], row["cadence"]) for row in chosen}
    if current and (current["variant"], current["cadence"]) not in keys:
        chosen.append(current)
    return chosen


def render_percent(report):
    lines = [
        "# Long horizon (RESEARCH)",
        "",
        report.get("recommendation_text") or "",
        "",
        report.get("decision_rule") or "",
        "",
        report.get("method") or "",
        "",
        f"Desk hash `{report.get('config_hash')}` was not changed.",
        "",
        "## Names and industries",
        "",
        report.get("mapping_note") or "",
        "",
        "| Symbol | Where | SIC | French industry | French label |",
        "| --- | --- | ---: | --- | --- |",
    ]
    for row in report.get("mapping") or []:
        lines.append(
            f"| {row.get('symbol')} | {row.get('where')} | {row.get('sic')} | "
            f"{row.get('industry')} | {row.get('label')} |"
        )
    lines.append("")
    book = report.get("latest_industry_book") or {}
    if book.get("targets"):
        lines.append(
            f"Weekly 12-1 value-weight industry book at the last rebalance "
            f"({book.get('date')}): {', '.join(book.get('targets') or [])}."
        )
        lines.append("")
    header = "| Variant | Cadence | Total return | CAGR | Max drawdown |"
    rule = "| --- | --- | ---: | ---: | ---: |"
    for block in report.get("industry") or []:
        years = block["years"]
        vw = (block.get("weights") or {}).get("vw") or {}
        ew = (block.get("weights") or {}).get("ew") or {}
        lines.append(f"## {years} years, industries, value-weight")
        lines.append("")
        extra = ""
        if block.get("short_of_request"):
            extra = " The file starts later than the requested date, so this is the full available history."
        elif years == 100 and not block.get("uses_full_file"):
            extra = (
                f" The file starts {block.get('file_start')}, which is before this window, "
                "so the span is 100 years and not every session in the file."
            )
        lines.append(
            f"{block.get('actual_start')} to {block.get('end')}. "
            f"Sessions {block.get('sessions')}.{extra}"
        )
        lines.append("")
        lines.append(header)
        lines.append(rule)
        for row in _top_and_current(vw.get("rows") or []):
            lines.append(_line(row))
        market = vw.get("market") or {}
        lines.append(
            f"| market Mkt-RF+RF | buy and hold | {_pct(market.get('total_return'))} | "
            f"{_pct(market.get('cagr'))} | {_pct(market.get('max_drawdown'))} |"
        )
        lines.append("")
        lines.append(f"### {years} years, equal-weight, same two books")
        lines.append("")
        lines.append(header)
        lines.append(rule)
        leader = (vw.get("leader") or {})
        wanted = {(CURRENT_INDUSTRY, CURRENT_CADENCE)}
        if leader:
            wanted.add((leader.get("variant"), leader.get("cadence")))
        for row in ew.get("rows") or []:
            if (row.get("variant"), row.get("cadence")) in wanted:
                lines.append(_line(row))
        lines.append("")
    for block in report.get("stock") or []:
        lines.append(f"## {block['years']} years, single names")
        lines.append("")
        lines.append(
            f"{block.get('actual_start')} to {block.get('end')}. "
            f"Sessions {block.get('sessions')}. "
            f"Names with a price on the first session: {block.get('names_priced_at_start')} "
            f"of {block.get('rank_symbols')}. "
            "Today's S&P 500 plus the desk US watchlist. Dividends are not in these returns."
        )
        lines.append("")
        lines.append(header)
        lines.append(rule)
        ordered = [row for row in block.get("rows") or [] if row.get("total_return") is not None]
        ordered.sort(key=lambda row: -row["total_return"])
        shown = ordered[:8]
        keys = {(row["variant"], row["cadence"]) for row in shown}
        current = None
        for row in ordered:
            if row.get("variant") == STOCK_RULE and row.get("cadence") == CURRENT_CADENCE:
                current = row
        if current and (current["variant"], current["cadence"]) not in keys:
            shown.append(current)
        for row in shown:
            lines.append(_line(row))
        market = block.get("market") or {}
        if market:
            lines.append(
                f"| market Mkt-RF+RF | buy and hold | {_pct(market.get('total_return'))} | "
                f"{_pct(market.get('cagr'))} | {_pct(market.get('max_drawdown'))} |"
            )
            lines.append("")
            lines.append(
                f"Market window {market.get('start')} to {market.get('end')}. "
                "The stock window ends on the last Yahoo session, which can be later."
            )
        lines.append("")
    lines.append("Research, not advice. No order is sent. The configured rule was not changed.")
    lines.append("")
    return "\n".join(lines)


def write_percent_report(directory, report):
    os.makedirs(directory, exist_ok=True)
    json_path = os.path.join(directory, JSON_NAME)
    md_path = os.path.join(directory, MD_NAME)
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, default=str)
        handle.write("\n")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_percent(report))
    return json_path, md_path


def assemble_report(industry_spans, latest, stock_blocks, mapping, mapping_note, config_hash):
    """Pick from the longest value-weight industry span and write the fields."""
    by_year = {block["years"]: block for block in industry_spans}
    primary = by_year.get(100) or by_year.get(50)
    confirm = by_year.get(50) if primary and primary.get("years") == 100 else None
    if primary is None:
        decision = {
            "action": "stay",
            "sentence": f"Stay on weekly {STOCK_RULE}: no industry span was available.",
        }
    else:
        primary_rows = primary["weights"]["vw"]["rows"]
        confirm_rows = confirm["weights"]["vw"]["rows"] if confirm else None
        if primary.get("short_of_request") or primary.get("uses_full_file"):
            primary_label = (
                f"the full industry history {primary['actual_start']} to {primary['end']}"
            )
        else:
            primary_label = f"the {primary['years']}-year industry span"
        confirm_label = f"{confirm['years']}-year" if confirm else "next"
        decision = recommend_industry(primary_rows, confirm_rows, primary_label, confirm_label)
    method = (
        "Industries are the Ken French 49 daily portfolios, value-weight in the "
        "headline and equal-weight beside it. Membership is set each June. "
        "The book holds the top 3 industries by trailing daily return: 12-1 "
        "(252 sessions, skip 21), 120 sessions, or 60 sessions, with no regime "
        "filter or a 200-session market filter. The filter uses the CRSP market "
        "(Mkt-RF+RF), because SPY does not exist in 1926. Rebalance cadences are "
        "daily, every 2 sessions, every 3 sessions, weekly, every 2 weeks, and "
        "monthly. Industry switches are charged 5 basis points. There is no "
        "per-fill dollar fee, so the percentage does not depend on account size. "
        "The market benchmark is gross Mkt-RF+RF and has no trading cost. "
        "French industry returns include dividends. The single-name results do not. "
        "Equal-weight industries and the single-name spans do not choose the rule."
    )
    return {
        "label": "RESEARCH",
        "orders": "none",
        "config_hash": config_hash,
        "recommendation_text": decision["sentence"],
        "recommendation_action": decision["action"],
        "recommendation": decision,
        "decision_rule": (
            "On the value-weight industry grid, take the highest total return "
            "on the longest span (the 100-year window, or the full file when "
            "that window starts before the data). Recommend that lookback, "
            "regime, and cadence for the stock rule only when it also beats "
            "weekly rot_n3_lb12_1_none on total return over the 50-year "
            "industry span. Otherwise stay. Single-name results are shown "
            "beside the 2- to 25-year industry spans and do not outvote them."
        ),
        "method": method,
        "mapping_note": mapping_note,
        "mapping": mapping,
        "latest_industry_book": latest,
        "industry": industry_spans,
        "stock": stock_blocks or [],
        "costs": {
            "industry_bps": STOCK_BPS,
            "per_fill_dollars": 0,
            "market_bps": 0,
            "stock_bps": STOCK_BPS,
            "stock_etf_bps": ETF_BPS,
        },
    }
