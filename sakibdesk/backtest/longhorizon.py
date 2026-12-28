"""RESEARCH long-horizon check of the rotating momentum rule. Not the live rule.

Spans of 2, 5, 10, and 25 years rerun the desk rules on Yahoo daily bars.
Spans of 50 and 100 years use Ken French momentum portfolios as a proxy,
because a free single-name history does not reach that far. The 200-year
span is a citation of Geczy and Samonov. Nothing here is computed for that
span. This module does not submit orders and it does not edit policy.json,
watchlist.json, or momo.json.
"""

import json
import math
import os
import zipfile
from datetime import date, timedelta

from sakibdesk import accounting
from sakibdesk.backtest.cli import default_capitals
from sakibdesk.backtest.frequency import (
    FOCUS_IDS,
    daily_sampled_sharpe,
    focus_variants,
)
from sakibdesk.backtest.metrics import annualised
from sakibdesk.backtest.rotating import (
    CADENCES,
    OVERLAY_DEFAULT,
    PICKS_CAPITAL,
    SELECT_CAPITAL,
    STOCK_BPS,
    ETF_BPS,
    Panel,
    RankBook,
    Rules,
    build_panel,
    simulate,
)
from sakibdesk.backtest.shortterm import calendar_returns
CURRENT_ID = "rot_n3_lb12_1_none"
CURRENT_CADENCE = "weekly"
RULE_YEARS = (2, 5, 10, 25)
PROXY_YEARS = (50, 100)
CITED_YEARS = 200
JSON_NAME = "long_horizon.json"
MD_NAME = "long_horizon.md"
CADENCE_LABEL = {
    "session": "daily",
    "2session": "2-session",
    "3session": "3-session",
    "weekly": "weekly",
    "2week": "2-week",
    "monthly": "monthly",
    "hourly": "hourly",
    "4hour": "4-hour",
}
# French top-decile cost. One portfolio fill per month, not one fill per name.
# The file does not report constituent turnover, so this is not the desk's
# per-name cost. The long-short factor is charged on both legs.
DECILE_BPS = STOCK_BPS
FACTOR_BPS = STOCK_BPS * 2.0
MARKET_BPS = ETF_BPS

SURVIVORSHIP = (
    "Survivorship caveat. The 2- to 25-year runs use today's S&P 500 "
    "constituents plus the desk's current US watchlist. Names that left the "
    "index or were delisted before the constituent file was saved are absent, "
    "so those results are biased upward. A name enters the rank once its own "
    "history covers the lookback and the liquidity filter. Prices are Yahoo "
    "split-adjusted closes (Close, not Adj Close), so dividends are not in "
    "the return. These bars are not from Alpaca."
)

CITATION = {
    "label": "cited, not computed",
    "computed": False,
    "authors": "Christopher C. Geczy and Mikhail Samonov",
    "title": "Two Centuries of Price-Return Momentum",
    "journal": "Financial Analysts Journal",
    "year": 2016,
    "volume": "72",
    "issue": "5",
    "pages": "32-56",
    "sample": "1801-2012",
    "journal_url": "https://doi.org/10.2469/faj.v72.n5.1",
    "summary_url": (
        "https://rpc.cfainstitute.org/research/financial-analysts-journal/2016/"
        "two-centuries-of-price-return-momentum"
    ),
    "working_paper_url": (
        "https://www.cmgwealth.com/wp-content/uploads/2013/07/"
        "212-Yrs-of-Price-Momentum-Geczy.pdf"
    ),
    "what_was_read": (
        "The figures below were read from the working-paper PDF at "
        "working_paper_url. The journal PDF is paywalled and was not read, "
        "so these numbers are not taken from the Financial Analysts Journal "
        "typeset article."
    ),
    "definition": (
        "Equal-weight top third minus bottom third, sorted on the price "
        "change from month t-12 to t-2, rebalanced monthly. Excess return "
        "is that spread minus the equal-weight market of the same stocks. "
        "This is not the desk's long-only top-3 rule."
    ),
    "figures": [
        {
            "period": "1801-1926",
            "measure": "winner-minus-loser average monthly excess",
            "value": 0.0028,
            "display": "0.28% per month",
            "t_stat": 2.7,
            "where": "working-paper body, citing Table II",
        },
        {
            "period": "1927-2012",
            "measure": "winner-minus-loser average monthly excess",
            "value": 0.0058,
            "display": "0.58% per month",
            "t_stat": 3.6,
            "where": "working-paper body, citing Table II",
        },
        {
            "period": "1801-2012",
            "measure": "winner-minus-loser average monthly excess",
            "value": 0.0040,
            "display": "0.40% per month",
            "t_stat": None,
            "where": "working-paper body, citing Table II",
        },
        {
            "period": "1801-1926",
            "measure": "winner portfolio average monthly excess",
            "value": 0.0018,
            "display": "0.18% per month",
            "t_stat": 3.5,
            "where": "working-paper body, citing Table II",
        },
        {
            "period": "1801-2012",
            "measure": "winner portfolio average monthly excess",
            "value": 0.0025,
            "display": "0.25% per month",
            "t_stat": 5.7,
            "where": "working-paper body, citing Table II",
        },
    ],
    "not_in_the_text_that_was_read": [
        "No full-sample CAGR, Sharpe, or single maximum drawdown for 1801-2012 was stated in the text that was read. Those statistics are not invented here.",
        "The working-paper abstract says the 1801-2012 winner-minus-loser average is 0.4% per month with t-stat 5.7. The body, citing Table II, says 0.40% per month with t-stat 4.5. The average matches. The t-stat does not, so no t-stat is reported for that full-sample spread.",
        "A table caption in the extracted text says 1801-2009 while the body says the returns run through December 2012.",
    ],
    "decade_notes": (
        "The same body text says the pre-CRSP 10-year annualized winner-minus-loser "
        "return was negative in 1890 (-0.6%), 1900 (-2.1%), and 1920 (-1.2%), and "
        "that January 2002 to December 2012 was -2.1% annualized."
    ),
}


def years_before(end, years):
    """Calendar date `years` before `end`. 29 February steps back to the 28th."""
    try:
        return end.replace(year=end.year - years)
    except ValueError:
        return date(end.year - years, end.month, 28)


def _iso(token, month_end=False):
    if len(token) == 8:
        return date(int(token[0:4]), int(token[4:6]), int(token[6:8]))
    year, month = int(token[0:4]), int(token[4:6])
    if not month_end:
        return date(year, month, 1)
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def clip_points(points, end, years):
    """Keep observations in (`end` minus `years`, `end`].

    `points` are `(YYYYMM or YYYYMMDD, decimal return)` sorted ascending.
    A month is kept when its YYYYMM sits inside the window. The span is
    truncated when the file starts later than the requested start.
    """
    if not points:
        return [], {
            "requested_start": years_before(end, years).isoformat(),
            "actual_start": None,
            "end": end.isoformat(),
            "truncated": True,
            "years_requested": years,
        }
    start = years_before(end, years)
    start_key = f"{start.year:04d}{start.month:02d}"
    end_key = f"{end.year:04d}{end.month:02d}"
    kept = [row for row in points if start_key <= row[0][:6] <= end_key]
    actual = _iso(kept[0][0]).isoformat() if kept else None
    return kept, {
        "requested_start": start.isoformat(),
        "actual_start": actual,
        "end": end.isoformat(),
        "truncated": actual is None or actual > start.isoformat(),
        "years_requested": years,
    }


def sharpe_of(returns, periods_per_year):
    """Annualised Sharpe versus zero. Sample standard deviation."""
    if len(returns) < 2:
        return None
    mean = sum(returns) / len(returns)
    var = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
    if var <= 0:
        return None
    return mean / math.sqrt(var) * math.sqrt(periods_per_year)


def compound_series(points, capital, bps, overlay, charge, periods_per_year):
    """Compound decimal returns. `charge` is `monthly` or `bookends`.

    `monthly` deducts `bps` of equity plus `overlay` dollars on the first
    observation of each calendar month. `bookends` deducts that pair only
    on the first observation and again on the last. Returns are then applied.
    """
    equity = float(capital)
    equities = []
    stamps = []
    trades = 0
    fees = 0.0
    seen = None
    last_index = len(points) - 1
    for index, (token, ret) in enumerate(points):
        month = token[:6]
        take = False
        if charge == "monthly" and month != seen:
            take = True
            seen = month
        elif charge == "bookends" and index in (0, last_index):
            take = True
        if take and equity > 0:
            fee = equity * (bps / 10000.0) + overlay
            fee = min(fee, equity)
            equity -= fee
            fees += fee
            trades += 1
        equity *= (1.0 + ret)
        if equity < 0:
            equity = 0.0
        equities.append(equity)
        stamps.append(token)
        if equity <= 0:
            break
    if not equities:
        return None
    start_day = _iso(stamps[0]).isoformat()
    end_day = _iso(stamps[-1], month_end=(len(stamps[-1]) == 6)).isoformat()
    curve = [{"date": _iso(token, month_end=(len(token) == 6)).isoformat(), "equity": equity}
             for token, equity in zip(stamps, equities)]
    rets = []
    prev = float(capital)
    for equity in equities:
        if prev:
            rets.append(equity / prev - 1.0)
        prev = equity
    years = calendar_returns(curve, capital, start_day).get("years") or []
    worst = min(years, key=lambda row: row["return"]) if years else None
    end_value = equities[-1]
    return {
        "end_value": end_value,
        "total_return": (end_value / capital - 1.0) if capital else None,
        "cagr": annualised(capital, end_value, start_day, end_day),
        "max_drawdown": accounting.max_drawdown([float(capital)] + equities),
        "sharpe": sharpe_of(rets, periods_per_year),
        "worst_year": None if worst is None else worst["period"],
        "worst_year_return": None if worst is None else worst["return"],
        "trades": trades,
        "total_fees": round(fees, 2),
        "start": start_day,
        "end": end_day,
        "observations": len(equities),
    }


def worst_calendar_year(curve, start_equity, start_date):
    years = calendar_returns(curve, start_equity, start_date).get("years") or []
    years = [row for row in years if row.get("return") is not None]
    if not years:
        return None, None
    worst = min(years, key=lambda row: row["return"])
    return worst["period"], worst["return"]


def pack_path(path, variant, cadence, capital, cost, sharpe=None, replace_sharpe=False):
    metrics = (path or {}).get("metrics") or {}
    year, yret = worst_calendar_year(path.get("curve"), capital, path.get("start"))
    return {
        "variant": variant,
        "cadence": cadence,
        "cadence_label": CADENCE_LABEL.get(cadence, cadence),
        "capital": capital,
        "cost": cost,
        "end_value": metrics.get("end_equity"),
        "total_return": metrics.get("total_return"),
        "cagr": metrics.get("annualised_return"),
        "max_drawdown": metrics.get("max_drawdown"),
        "sharpe": sharpe if replace_sharpe else metrics.get("sharpe"),
        "worst_year": year,
        "worst_year_return": yret,
        "trades": metrics.get("trades"),
        "total_fees": None if path is None else path.get("total_fees"),
        "rebalances": len((path or {}).get("rebalances") or []),
    }


def _hold(closes_by_day, sessions, capital, bps, overlay):
    """Buy the first available close and sell the last. `closes_by_day` is date to price."""
    marks = [(day, closes_by_day[day]) for day in sessions if closes_by_day.get(day)]
    if len(marks) < 2:
        return None
    entry = marks[0][1]
    cash = float(capital) - overlay - float(capital) * bps / 10000.0
    if cash <= 0 or entry <= 0:
        return {
            "end_value": 0.0, "total_return": -1.0, "cagr": None, "max_drawdown": 1.0,
            "sharpe": None, "worst_year": None, "worst_year_return": None,
            "trades": 0, "total_fees": round(float(capital), 2), "start": marks[0][0],
            "end": marks[-1][0],
        }
    shares = cash / entry
    curve = [{"date": day, "equity": shares * price} for day, price in marks]
    last = curve[-1]["equity"]
    exit_fee = last * bps / 10000.0 + overlay
    curve[-1]["equity"] = max(0.0, last - exit_fee)
    equities = [float(capital)] + [point["equity"] for point in curve]
    rets = []
    for prev, cur in zip(equities, equities[1:]):
        if prev:
            rets.append(cur / prev - 1.0)
    year, yret = worst_calendar_year(curve, capital, marks[0][0])
    end_value = curve[-1]["equity"]
    return {
        "end_value": end_value,
        "total_return": end_value / capital - 1.0,
        "cagr": annualised(capital, end_value, marks[0][0], marks[-1][0]),
        "max_drawdown": accounting.max_drawdown(equities),
        "sharpe": sharpe_of(rets, 252.0),
        "worst_year": year,
        "worst_year_return": yret,
        "trades": 2,
        "total_fees": round(overlay * 2.0, 2),
        "start": marks[0][0],
        "end": marks[-1][0],
    }


def rule_rows(panel, book, sessions, capitals):
    """Every focus variant and cadence, at every capital, no_fee and 1x."""
    rules = Rules()
    rows = []
    for spec in focus_variants():
        for cadence in CADENCES:
            for capital in capitals:
                for overlay, cost in ((0.0, "no_fee"), (OVERLAY_DEFAULT, "1x")):
                    path = simulate(
                        panel, spec, sessions, capital, True, 1.0, overlay, book, rules, cadence)
                    rows.append(pack_path(path, spec.id, cadence, capital, cost))
    return rows


def leader_row(rows):
    """Best no-fee $2,000 Sharpe among daily cadences. Hourly rows are not eligible."""
    pool = [
        row for row in rows
        if row.get("cost") == "no_fee" and row.get("capital") == PICKS_CAPITAL
        and row.get("cadence") in CADENCES and row.get("sharpe") is not None
    ]
    if not pool:
        return None
    pool.sort(key=lambda row: (
        -row["sharpe"],
        -(row["total_return"] if row.get("total_return") is not None else -1e9),
        row["max_drawdown"] if row.get("max_drawdown") is not None else 1e9,
        row["variant"],
        row["cadence"],
    ))
    return pool[0]


def _match(rows, variant, cadence):
    for row in rows:
        if (row.get("cost") == "no_fee" and row.get("capital") == PICKS_CAPITAL
                and row.get("variant") == variant and row.get("cadence") == cadence):
            return row
    return None


def _beats(challenger, incumbent):
    if not challenger or not incumbent:
        return False
    return (
        challenger.get("sharpe") is not None and incumbent.get("sharpe") is not None
        and challenger["sharpe"] > incumbent["sharpe"]
        and challenger.get("total_return") is not None
        and incumbent.get("total_return") is not None
        and challenger["total_return"] > incumbent["total_return"]
    )


def recommend_horizon(primary_years, primary_rows, confirm_years, confirm_rows):
    """Stay unless one combo leads the longest Yahoo span and the next span.

    The score is no-fee Sharpe at $2,000. Hourly and 4-hour rows are not
    candidates. A change also needs a higher no-fee return on that span, and
    the same pair of leads on the next shorter span that was run.
    """
    chosen = leader_row(primary_rows)
    current = _match(primary_rows, CURRENT_ID, CURRENT_CADENCE)
    if chosen is None or current is None:
        return {
            "action": "stay",
            "sentence": (
                f"Stay on {CADENCE_LABEL[CURRENT_CADENCE]} {CURRENT_ID}: "
                "the long-horizon Yahoo spans did not produce a comparable pair."
            ),
        }
    same = chosen["variant"] == CURRENT_ID and chosen["cadence"] == CURRENT_CADENCE
    confirm = None
    if confirm_rows:
        confirm = _beats(
            _match(confirm_rows, chosen["variant"], chosen["cadence"]),
            _match(confirm_rows, CURRENT_ID, CURRENT_CADENCE),
        )
    lead = (not same) and _beats(chosen, current) and (not confirm_rows or confirm is True)
    if same:
        return {
            "action": "stay",
            "variant": CURRENT_ID,
            "cadence": CURRENT_CADENCE,
            "sentence": (
                f"Stay on {CADENCE_LABEL[CURRENT_CADENCE]} {CURRENT_ID}: "
                f"it has the highest $2,000 no-fee Sharpe on the {primary_years}-year "
                f"Yahoo span ({_pct(current.get('total_return'))}, "
                f"Sharpe {_num(current.get('sharpe'))})."
            ),
            "primary_years": primary_years,
            "confirm_years": confirm_years,
        }
    if not lead:
        name = f"{chosen['cadence_label']} {chosen['variant']}"
        current_txt = (
            f"{_pct(current.get('total_return'))} (Sharpe {_num(current.get('sharpe'))})"
        )
        if _beats(chosen, current) and confirm_rows and confirm is not True:
            sentence = (
                f"Stay on {CADENCE_LABEL[CURRENT_CADENCE]} {CURRENT_ID}: "
                f"its $2,000 no-fee result on the {primary_years}-year Yahoo span is {current_txt}, "
                f"and {name} leads that span "
                f"({_pct(chosen.get('total_return'))}, Sharpe {_num(chosen.get('sharpe'))}) "
                f"but does not also lead the {confirm_years}-year span on both no-fee Sharpe and return."
            )
        else:
            sentence = (
                f"Stay on {CADENCE_LABEL[CURRENT_CADENCE]} {CURRENT_ID}: "
                f"its $2,000 no-fee result on the {primary_years}-year Yahoo span is {current_txt}, "
                f"and {name} does not lead that span on both no-fee Sharpe and return."
            )
        action = "stay"
    else:
        other = _match(confirm_rows, chosen["variant"], chosen["cadence"]) if confirm_rows else None
        sentence = (
            f"Change to {chosen['cadence_label']} {chosen['variant']}: "
            f"on the {primary_years}-year Yahoo span its $2,000 no-fee result is "
            f"{_pct(chosen.get('total_return'))} (Sharpe {_num(chosen.get('sharpe'))}) "
            f"versus {_pct(current.get('total_return'))} "
            f"(Sharpe {_num(current.get('sharpe'))}) for weekly {CURRENT_ID}"
        )
        if other is not None and confirm_years:
            sentence += (
                f", and it also leads the {confirm_years}-year span "
                f"({_pct(other.get('total_return'))}, Sharpe {_num(other.get('sharpe'))})"
            )
        sentence += "."
        action = "change"
    return {
        "action": action,
        "variant": chosen["variant"],
        "cadence": chosen["cadence"],
        "sentence": sentence,
        "primary_years": primary_years,
        "confirm_years": confirm_years,
    }


def evidence_note(vw_50, mkt_50, vw_100, mkt_100, french_loaded):
    """One sentence on the 50-, 100-, and 200-year evidence. Not a rule change."""
    cited = (
        "Geczy and Samonov, cited and not computed here, report a 0.40% average "
        "monthly winner-minus-loser excess from 1801 to 2012."
    )
    if not french_loaded:
        return "Ken French files were not loaded, so the 50- and 100-year proxy was not computed. " + cited

    def ahead(left, right):
        if not left or not right:
            return None
        if left.get("total_return") is None or right.get("total_return") is None:
            return None
        return left["total_return"] > right["total_return"]

    first, second = ahead(vw_50, mkt_50), ahead(vw_100, mkt_100)
    if first and second:
        french = (
            "The Ken French value-weight top momentum decile beat the CRSP market "
            "on total return over both the 50-year window and the full history from 1927."
        )
    elif first is False and second is False:
        french = (
            "The Ken French value-weight top momentum decile trailed the CRSP market "
            "on total return over both the 50-year window and the full history from 1927."
        )
    else:
        french = (
            "The Ken French value-weight top momentum decile beat the CRSP market "
            "on total return in one of the 50-year window and the full history from 1927, and trailed in the other."
        )
    return french + " " + cited


def _section_kind(line):
    low = " ".join(line.lower().split())
    if "copyright" in low:
        return "stop"
    if "average of prior" in low or "prior returns" in low:
        return "stop"
    if "annual" in low and "weight" in low:
        return "stop"
    if "weight" in low and ("monthly" in low or "daily" in low):
        weight = "ew" if "equal" in low else "vw"
        freq = "daily" if "daily" in low else "monthly"
        return weight + "_" + freq
    return None


def parse_portfolio_text(text):
    """Value-weight and equal-weight Hi PRIOR returns, decimal, by section.

    Annual blocks and the average-prior-return block are ignored. Missing
    French codes (-99.99 and -999) are dropped.
    """
    sections = {}
    current = None
    expect_header = False
    for line in text.splitlines():
        kind = _section_kind(line)
        if kind == "stop":
            current = None
            expect_header = False
            continue
        if kind:
            current = kind
            sections.setdefault(current, [])
            expect_header = True
            continue
        if not current:
            continue
        raw = line.strip()
        if not raw:
            if sections.get(current):
                current = None
            continue
        if raw.startswith(","):
            expect_header = False
            continue
        if expect_header:
            continue
        token = raw.split(",")[0].strip()
        if not token.isdigit():
            current = None
            continue
        try:
            number = float(raw.split(",")[-1])
        except ValueError:
            continue
        if number <= -99.0:
            continue
        sections[current].append((token, number / 100.0))
    return sections


def parse_column_text(text, column):
    """One named column from a French factor file. Values are decimals."""
    rows = []
    index = None
    for line in text.splitlines():
        if "copyright" in line.lower():
            break
        raw = line.strip()
        if not raw:
            if rows:
                break
            continue
        if index is None:
            if raw.startswith(",") and column in raw.split(","):
                headers = [part.strip() for part in raw.split(",")]
                index = headers.index(column)
            continue
        token = raw.split(",")[0].strip()
        if not token.isdigit():
            break
        parts = [part.strip() for part in raw.split(",")]
        try:
            number = float(parts[index])
        except (ValueError, IndexError):
            continue
        if number <= -99.0:
            continue
        rows.append((token, number / 100.0))
    return rows


def _zip_text(directory, name):
    path = os.path.join(directory, name)
    if not os.path.exists(path):
        return None
    with zipfile.ZipFile(path) as archive:
        member = archive.namelist()[0]
        return archive.read(member).decode("latin1"), archive.read(member)[:240].decode("latin1", "replace")


def load_french(directory):
    """Portfolios, the Mom factor, and Mkt-RF+RF. None when the zips are absent."""
    monthly = _zip_text(directory, "10_Portfolios_Prior_12_2_CSV.zip")
    factors = _zip_text(directory, "F-F_Research_Data_Factors_CSV.zip")
    mom = _zip_text(directory, "F-F_Momentum_Factor_CSV.zip")
    if monthly is None or factors is None or mom is None:
        return None
    books = parse_portfolio_text(monthly[0])
    daily_zip = _zip_text(directory, "10_Portfolios_Prior_12_2_Daily_CSV.zip")
    daily_books = parse_portfolio_text(daily_zip[0]) if daily_zip else {}
    daily_factors = _zip_text(directory, "F-F_Research_Data_Factors_daily_CSV.zip")
    mom_daily = _zip_text(directory, "F-F_Momentum_Factor_daily_CSV.zip")
    mkt = parse_column_text(factors[0], "Mkt-RF")
    rf = parse_column_text(factors[0], "RF")
    rf_map = {token: value for token, value in rf}
    market = [(token, value + rf_map[token]) for token, value in mkt if token in rf_map]
    payload = {
        "vintage": monthly[0].splitlines()[0].strip() if monthly[0] else "",
        "vw_monthly": books.get("vw_monthly") or [],
        "ew_monthly": books.get("ew_monthly") or [],
        "mom_monthly": parse_column_text(mom[0], "Mom"),
        "market_monthly": market,
        "vw_daily": daily_books.get("vw_daily") or [],
        "ew_daily": daily_books.get("ew_daily") or [],
        "constructed_daily": True,
        "daily_note": (
            "The daily file says the portfolios are constructed daily and that "
            "PRIOR_RET runs from -250 to -21 trading days. Compounding that "
            "file is a daily-reconstituted decile, not a monthly rebalance and "
            "not the desk's top-3 rule. The 5 bps charge is still applied once "
            "per calendar month."
        ),
    }
    if daily_factors:
        dm = parse_column_text(daily_factors[0], "Mkt-RF")
        dr = parse_column_text(daily_factors[0], "RF")
        dr_map = {token: value for token, value in dr}
        payload["market_daily"] = [(token, value + dr_map[token]) for token, value in dm if token in dr_map]
    else:
        payload["market_daily"] = []
    if mom_daily:
        payload["mom_daily"] = parse_column_text(mom_daily[0], "Mom")
    else:
        payload["mom_daily"] = []
    return payload


def _proxy_rows(french, end, years, capitals):
    """Top decile, Mom, and the market, monthly and daily, at every capital."""
    specs = (
        ("vw_monthly", "french_vw_decile", "monthly", DECILE_BPS, "monthly", 12),
        ("ew_monthly", "french_ew_decile", "monthly", DECILE_BPS, "monthly", 12),
        ("mom_monthly", "french_mom_factor", "monthly", FACTOR_BPS, "monthly", 12),
        ("market_monthly", "french_market", "monthly", MARKET_BPS, "bookends", 12),
        ("vw_daily", "french_vw_decile", "daily", DECILE_BPS, "monthly", 252),
        ("ew_daily", "french_ew_decile", "daily", DECILE_BPS, "monthly", 252),
        ("mom_daily", "french_mom_factor", "daily", FACTOR_BPS, "monthly", 252),
        ("market_daily", "french_market", "daily", MARKET_BPS, "bookends", 252),
    )
    rows = []
    windows = {}
    for key, name, freq, bps, charge, periods in specs:
        clipped, window = clip_points(french.get(key) or [], end, years)
        windows[key] = window
        if not clipped:
            continue
        for capital in capitals:
            for overlay, cost in ((0.0, "no_fee"), (OVERLAY_DEFAULT, "1x")):
                # Bookend market costs use ETF bps. A no_fee column still charges bps.
                stats = compound_series(clipped, capital, bps, overlay, charge, periods)
                if stats is None:
                    continue
                rows.append({
                    "variant": name,
                    "cadence": freq,
                    "cadence_label": "monthly" if freq == "monthly" else "daily file",
                    "capital": capital,
                    "cost": cost,
                    "bps": bps,
                    **stats,
                })
    return rows, windows


def _latest_french_end(french):
    tokens = [row[0] for row in french.get("vw_monthly") or []]
    if not tokens:
        return None
    return _iso(max(tokens), month_end=True)


def _names_priced(panel, day):
    index = panel.index.get(day)
    if index is None:
        return 0
    return sum(1 for symbol in panel.symbols if panel.closes.get(symbol, [None] * (index + 1))[index] is not None)


def _benchmarks(panel, sessions, gspc, capitals):
    spy = {}
    for day in sessions:
        index = panel.index.get(day)
        if index is None:
            continue
        price = panel.closes.get("SPY", [None])[index]
        if price:
            spy[day] = price
    gspc_map = {}
    for bar in gspc or []:
        gspc_map[bar.date] = bar.c
    rows = []
    for capital in capitals:
        for overlay, cost in ((0.0, "no_fee"), (OVERLAY_DEFAULT, "1x")):
            held = _hold(spy, sessions, capital, MARKET_BPS, overlay)
            if held:
                rows.append({
                    "variant": "SPY", "cadence": "buy_hold", "cadence_label": "buy and hold",
                    "capital": capital, "cost": cost, "bps": MARKET_BPS, **held,
                })
            gross = _hold(gspc_map, sessions, capital, 0.0, 0.0)
            if gross and cost == "no_fee":
                gross["trades"] = 0
                gross["total_fees"] = 0.0
                rows.append({
                    "variant": "GSPC", "cadence": "price_index", "cadence_label": "price index",
                    "capital": capital, "cost": "index", "bps": 0.0,
                    "note": "S&P 500 price index from Yahoo ^GSPC. No dividend and no fee. Not a traded fund.",
                    **gross,
                })
    return rows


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


def intraday_rows(hourly_dir, histories, rank_symbols, panel, book, start, end, capitals):
    """Hourly and 4-hour versus daily and weekly inside one span.

    The signal is the daily rank. Missing files are listed. This does not
    invent a Yahoo error string; the caller can attach one.
    """
    spy = _read_hourly(os.path.join(hourly_dir, "SPY.csv"))
    stamps = sorted(
        stamp for stamp in spy
        if start <= stamp[:10] <= end and stamp[:10] in panel.index
    )
    if len(stamps) < 100:
        return {
            "available": False,
            "reason": (
                f"Yahoo 1h history inside {start} to {end} has {len(stamps)} "
                "SPY stamps on the daily calendar. A 2-year hourly comparison "
                "needs the hourly cache."
            ),
            "rows": [],
            "missing_hourly": [],
        }
    names = [symbol for symbol in rank_symbols if symbol not in ("SPY", "QQQ", "RSP")]
    expected = list(names) + ["SPY", "QQQ", "RSP"]
    series = {}
    missing = []
    for symbol in expected:
        bars = spy if symbol == "SPY" else _read_hourly(os.path.join(hourly_dir, symbol + ".csv"))
        if not bars:
            missing.append(symbol)
        series[symbol] = bars
    daily_sessions = [day for day in panel.dates if start <= day <= end]

    def signal_index_of(stamp):
        return panel.index[stamp[:10]]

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
    clocks = {"09:30", "13:30"}
    rows = []

    def add(spec, cadence, sessions, path_panel, signal, engine, trade_clocks):
        for capital in capitals:
            for overlay, cost in ((0.0, "no_fee"), (OVERLAY_DEFAULT, "1x")):
                path = simulate(
                    path_panel, spec, sessions, capital, True, 1.0, overlay, book, rules,
                    engine, signal_index_of=signal, clocks=trade_clocks)
                sampled = cadence in ("hourly", "4hour")
                sharpe = daily_sampled_sharpe(path) if sampled else None
                rows.append(pack_path(
                    path, spec.id, cadence, capital, cost, sharpe=sharpe, replace_sharpe=sampled))

    for spec in focus_variants():
        add(spec, "hourly", stamps, hour_panel, signal_index_of, "session", None)
        add(spec, "4hour", stamps, hour_panel, signal_index_of, "session", clocks)
        add(spec, "daily", daily_sessions, panel, None, "session", None)
        add(spec, "weekly", daily_sessions, panel, None, "weekly", None)
    return {
        "available": True,
        "rows": rows,
        "missing_hourly": missing,
        "start": stamps[0],
        "end": stamps[-1],
        "stamps": len(stamps),
        "daily_sessions": len(daily_sessions),
        "note": (
            f"Yahoo 1h bars from {stamps[0]} through {stamps[-1]} "
            f"({len(stamps)} SPY hours, {len(daily_sessions)} daily sessions), "
            "clipped to this span. The signal is the daily rank using closes "
            "before that session. Every 4 hours rebalances at 09:30 and 13:30 "
            "New York and is still marked through the later hours. Sharpe for "
            "hourly and 4-hour uses the last mark of each calendar day, "
            "annualised with 252. no_fee keeps 5 bps on single names and 2 bps "
            "on ETFs and charges $0 per fill."
        ),
    }


def run_long_horizon(histories, rank_symbols, gspc_bars, french, hourly_dir=None,
                     hourly_missing_reason=""):
    """Build the report. `french` may be None. Hourly is optional."""
    capitals = default_capitals(SELECT_CAPITAL)
    spy = histories.get("SPY")
    if spy is None or len(spy.dates) < 2:
        raise ValueError("SPY daily bars are required")
    end_day = spy.dates[-1]
    end = date.fromisoformat(end_day)
    panel = build_panel(histories, rank_symbols, end=end_day)
    book = RankBook(panel, Rules())
    spans = []
    for years in RULE_YEARS:
        start = years_before(end, years).isoformat()
        sessions = [day for day in panel.dates if start <= day <= end_day]
        actual = sessions[0] if sessions else None
        print(f"span {years}y sessions {len(sessions)} {actual} {end_day}", flush=True)
        rows = rule_rows(panel, book, sessions, capitals) if len(sessions) >= 2 else []
        block = {
            "years": years,
            "kind": "rules",
            "requested_start": start,
            "actual_start": actual,
            "end": sessions[-1] if sessions else None,
            "truncated": bool(panel.dates) and panel.dates[0] > start,
            "sessions": len(sessions),
            "names_priced_at_start": _names_priced(panel, actual) if actual else 0,
            "rank_symbols": len(rank_symbols),
            "rows": rows,
            "benchmarks": _benchmarks(panel, sessions, gspc_bars, capitals) if sessions else [],
            "leader": leader_row(rows),
        }
        if years == 2 and hourly_dir and os.path.exists(os.path.join(hourly_dir, "SPY.csv")):
            print("intraday 2y", flush=True)
            block["intraday"] = intraday_rows(
                hourly_dir, histories, rank_symbols, panel, book, start, end_day, capitals)
            if hourly_missing_reason and block["intraday"].get("missing_hourly"):
                block["intraday"]["missing_reason"] = hourly_missing_reason
        elif years == 2:
            block["intraday"] = {
                "available": False,
                "reason": "No Yahoo hourly cache at data/backtest_cache/hourly/SPY.csv.",
                "rows": [],
                "missing_hourly": [],
            }
        spans.append(block)

    proxy = []
    french_end = _latest_french_end(french) if french else None
    if french and french_end is not None:
        for years in PROXY_YEARS:
            print(f"french {years}y", flush=True)
            rows, windows = _proxy_rows(french, french_end, years, capitals)
            proxy.append({
                "years": years,
                "kind": "french_proxy",
                "end": french_end.isoformat(),
                "windows": windows,
                "rows": rows,
                "note": (
                    "Proxy. Ken French 10 portfolios formed on prior return "
                    "(t-12 to t-2), NYSE breakpoints, NYSE/AMEX/NASDAQ stocks. "
                    "Hi PRIOR is the top decile. The market is Mkt-RF + RF. "
                    "Mom is the long-short factor. This is not "
                    f"{CURRENT_ID}. Monthly rows are the published monthly "
                    "rebalance. " + french.get("daily_note", "")
                ),
                "vintage": french.get("vintage"),
            })

    by_year = {block["years"]: block for block in spans}
    primary = next((year for year in (25, 10, 5, 2) if by_year.get(year) and by_year[year]["rows"]), None)
    confirm = None
    if primary is not None:
        confirm = next((year for year in (25, 10, 5, 2) if year < primary and by_year.get(year) and by_year[year]["rows"]), None)
    if primary is None:
        decision = {
            "action": "stay",
            "sentence": f"Stay on weekly {CURRENT_ID}: no Yahoo span was available.",
        }
    else:
        decision = recommend_horizon(
            primary,
            by_year[primary]["rows"],
            confirm,
            by_year[confirm]["rows"] if confirm else None,
        )
    vw50 = mkt50 = vw100 = mkt100 = None
    if proxy:
        def pick(year, variant, cadence):
            block = next(item for item in proxy if item["years"] == year)
            for row in block["rows"]:
                if (row["variant"] == variant and row["cadence"] == cadence
                        and row["capital"] == PICKS_CAPITAL and row["cost"] == "no_fee"):
                    return row
            return None
        vw50, mkt50 = pick(50, "french_vw_decile", "monthly"), pick(50, "french_market", "monthly")
        vw100, mkt100 = pick(100, "french_vw_decile", "monthly"), pick(100, "french_market", "monthly")
    return {
        "label": "RESEARCH",
        "orders": "none",
        "config_hash": None,
        "recommendation_text": decision["sentence"],
        "recommendation_action": decision["action"],
        "recommendation": decision,
        "evidence_note": evidence_note(vw50, mkt50, vw100, mkt100, bool(french)),
        "decision_rule": (
            "Among the five named variants and the six daily cadences, take "
            "the highest no-fee Sharpe at $2,000 on the longest Yahoo span "
            "that ran (25 years, else 10, else 5, else 2). Recommend a change "
            "only when that combo also has a higher no-fee return than weekly "
            "rot_n3_lb12_1_none on that span and leads on both no-fee Sharpe "
            "and return on the next shorter span. Hourly, 4-hour, and the "
            "French proxy do not enter the choice. Headline figures use "
            "no_fee (basis points, no $1-per-fill overlay). 1x adds $1 per fill."
        ),
        "survivorship": SURVIVORSHIP,
        "yahoo_end": end_day,
        "spans": spans,
        "proxy": proxy,
        "citation": CITATION,
        "variants": list(FOCUS_IDS),
        "capitals": capitals,
    }


def _pct(value):
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def _num(value):
    if value is None:
        return "n/a"
    return f"{value:.2f}"


def _money(value):
    if value is None:
        return "n/a"
    return f"{value:,.0f}"


def _cell_row(row):
    worst = row.get("worst_year") or "n/a"
    if row.get("worst_year_return") is not None:
        worst = f"{row['worst_year']} {_pct(row['worst_year_return'])}"
    return (
        f"| {row.get('variant')} | {row.get('cadence_label') or row.get('cadence')} | "
        f"{_money(row.get('end_value'))} | {_pct(row.get('total_return'))} | "
        f"{_pct(row.get('cagr'))} | {_pct(row.get('max_drawdown'))} | "
        f"{_num(row.get('sharpe'))} | {worst} | {row.get('trades')} |"
    )


def _one_x(rows, variant, cadence, capital):
    for row in rows:
        if (row.get("variant") == variant and row.get("cadence") == cadence
                and row.get("capital") == capital and row.get("cost") == "1x"):
            return row
    return None


def render_long_horizon(report):
    lines = [
        "# Long horizon (RESEARCH)",
        "",
        report.get("recommendation_text") or "",
        "",
        report.get("evidence_note") or "",
        "",
        report.get("decision_rule") or "",
        "",
        report.get("survivorship") or "",
        "",
        f"Yahoo window ends {report.get('yahoo_end')}. "
        f"Desk hash `{report.get('config_hash')}` was not changed.",
        "",
    ]
    header = (
        "| Variant | Cadence | End $ | Return | CAGR | Max DD | Sharpe | Worst year | Trades | 1x return | 1x end $ |"
    )
    rule = "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: |"
    for block in report.get("spans") or []:
        lines.append(f"## {block['years']} years, rules, $2,000 no-fee")
        lines.append("")
        lines.append(
            f"Requested start {block.get('requested_start')}. "
            f"Actual {block.get('actual_start')} to {block.get('end')}. "
            f"Sessions {block.get('sessions')}. "
            f"Names with a price on the first session: {block.get('names_priced_at_start')} "
            f"of {block.get('rank_symbols')}. "
            + ("The cache starts after the requested date. " if block.get("truncated") else "")
        )
        lines.append("")
        lines.append(header)
        lines.append(rule)
        subset = [
            row for row in block.get("rows") or []
            if row.get("capital") == PICKS_CAPITAL and row.get("cost") == "no_fee"
        ]
        subset.sort(key=lambda row: (-(row["sharpe"] if row.get("sharpe") is not None else -1e9), row["variant"]))
        for row in subset:
            other = _one_x(block["rows"], row["variant"], row["cadence"], PICKS_CAPITAL)
            lines.append(
                _cell_row(row)[:-1] + f" {_pct((other or {}).get('total_return'))} | "
                f"{_money((other or {}).get('end_value'))} |"
            )
        lines.append("")
        lines.append("Benchmarks on the same dates.")
        lines.append("")
        lines.append(header)
        lines.append(rule)
        for row in block.get("benchmarks") or []:
            if row.get("capital") != PICKS_CAPITAL:
                continue
            if row.get("cost") not in ("no_fee", "index"):
                continue
            other = _one_x(block.get("benchmarks") or [], row["variant"], row["cadence"], PICKS_CAPITAL)
            lines.append(
                _cell_row(row)[:-1] + f" {_pct((other or {}).get('total_return'))} | "
                f"{_money((other or {}).get('end_value'))} |"
            )
        lines.append("")
        lines.append(f"### {block['years']} years, every capital, current rule and span leader")
        lines.append("")
        lines.append("| Book | Capital | Cost | End $ | Return | CAGR | Max DD | Sharpe | Worst year | Trades |")
        lines.append("| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |")
        books = {(CURRENT_ID, CURRENT_CADENCE)}
        leader = block.get("leader") or {}
        if leader:
            books.add((leader.get("variant"), leader.get("cadence")))
        for row in block.get("rows") or []:
            if (row.get("variant"), row.get("cadence")) not in books:
                continue
            worst = row.get("worst_year") or "n/a"
            if row.get("worst_year_return") is not None:
                worst = f"{row['worst_year']} {_pct(row['worst_year_return'])}"
            lines.append(
                f"| {row.get('cadence_label')} {row.get('variant')} | {int(row['capital'])} | {row['cost']} | "
                f"{_money(row.get('end_value'))} | {_pct(row.get('total_return'))} | {_pct(row.get('cagr'))} | "
                f"{_pct(row.get('max_drawdown'))} | {_num(row.get('sharpe'))} | {worst} | {row.get('trades')} |"
            )
        lines.append("")
        intra = block.get("intraday")
        if intra is not None:
            lines.append("### 2-year intraday")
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
                        + (intra.get("missing_reason") or "")
                    )
                lines.append("")
                lines.append(header)
                lines.append(rule)
                intra_rows = [
                    row for row in intra.get("rows") or []
                    if row.get("capital") == PICKS_CAPITAL and row.get("cost") == "no_fee"
                ]
                for row in intra_rows:
                    other = _one_x(intra.get("rows") or [], row["variant"], row["cadence"], PICKS_CAPITAL)
                    lines.append(
                        _cell_row(row)[:-1] + f" {_pct((other or {}).get('total_return'))} | "
                        f"{_money((other or {}).get('end_value'))} |"
                    )
            lines.append("")
    for block in report.get("proxy") or []:
        lines.append(f"## {block['years']} years, Ken French proxy, $2,000 no-fee")
        lines.append("")
        lines.append(block.get("note") or "")
        lines.append("")
        lines.append(f"File vintage: {block.get('vintage')}. Series end {block.get('end')}.")
        window = (block.get("windows") or {}).get("vw_monthly") or {}
        if window:
            lines.append(
                f"Value-weight monthly requested {window.get('requested_start')}, "
                f"actual {window.get('actual_start')}"
                + (" (shorter than asked; the file does not go back that far)." if window.get("truncated") else ".")
            )
        lines.append("")
        lines.append(header)
        lines.append(rule)
        subset = [
            row for row in block.get("rows") or []
            if row.get("capital") == PICKS_CAPITAL and row.get("cost") in ("no_fee",)
        ]
        for row in subset:
            other = _one_x(block["rows"], row["variant"], row["cadence"], PICKS_CAPITAL)
            lines.append(
                _cell_row(row)[:-1] + f" {_pct((other or {}).get('total_return'))} | "
                f"{_money((other or {}).get('end_value'))} |"
            )
        lines.append("")
        lines.append(f"### {block['years']} years, every capital, value-weight decile and market")
        lines.append("")
        lines.append("| Book | Capital | Cost | End $ | Return | CAGR | Max DD | Sharpe | Worst year | Trades |")
        lines.append("| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |")
        for row in block.get("rows") or []:
            if row.get("variant") not in ("french_vw_decile", "french_market"):
                continue
            if row.get("cadence") != "monthly":
                continue
            worst = row.get("worst_year") or "n/a"
            if row.get("worst_year_return") is not None:
                worst = f"{row['worst_year']} {_pct(row['worst_year_return'])}"
            lines.append(
                f"| {row.get('cadence_label')} {row.get('variant')} | {int(row['capital'])} | {row['cost']} | "
                f"{_money(row.get('end_value'))} | {_pct(row.get('total_return'))} | {_pct(row.get('cagr'))} | "
                f"{_pct(row.get('max_drawdown'))} | {_num(row.get('sharpe'))} | {worst} | {row.get('trades')} |"
            )
        lines.append("")
    cite = report.get("citation") or {}
    lines.append("## 200 years, cited, not computed")
    lines.append("")
    lines.append(
        f"{cite.get('authors')}, \"{cite.get('title')},\" {cite.get('journal')} "
        f"{cite.get('volume')}({cite.get('issue')}) ({cite.get('year')}): {cite.get('pages')}. "
        f"{cite.get('journal_url')}"
    )
    lines.append("")
    lines.append(cite.get("what_was_read") or "")
    lines.append("")
    lines.append(f"Working paper PDF: {cite.get('working_paper_url')}")
    lines.append("")
    lines.append(cite.get("definition") or "")
    lines.append("")
    lines.append("| Period | Measure | Figure | t-stat | Where |")
    lines.append("| --- | --- | --- | --- | --- |")
    for figure in cite.get("figures") or []:
        tstat = "not used" if figure.get("t_stat") is None else figure.get("t_stat")
        lines.append(
            f"| {figure.get('period')} | {figure.get('measure')} | {figure.get('display')} | "
            f"{tstat} | {figure.get('where')} |"
        )
    lines.append("")
    lines.append(cite.get("decade_notes") or "")
    lines.append("")
    for item in cite.get("not_in_the_text_that_was_read") or []:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("Research, not advice. No order is sent. The configured rule was not changed.")
    lines.append("")
    return "\n".join(lines)


def write_long_horizon(directory, report):
    os.makedirs(directory, exist_ok=True)
    json_path = os.path.join(directory, JSON_NAME)
    md_path = os.path.join(directory, MD_NAME)
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, default=str)
        handle.write("\n")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_long_horizon(report))
    return json_path, md_path


def attach_hash(report, config_hash):
    report["config_hash"] = config_hash
    return report
