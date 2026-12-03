"""RESEARCH day-trading and swing candidates. Not the live strategy.

The grid below is fixed. A variant is not added because a sample looked
good. Families with more than one variant are reduced with in-sample
Sharpe. The headline numbers are out of sample. Nothing here writes the
paper journal or the paper performance series, and nothing submits an order.

The book is long-only. Gap-fade buys a down gap. It does not sell short.
Day-trading rules are flat by the session close. A margin account under
$25,000 is modelled with the US pattern-day-trader limit of 3 day trades
in 5 sessions. Cash-account settlement is not modelled. Alpaca paper fills
are more optimistic than the bps costs used here.
"""

import math
from dataclasses import dataclass
from datetime import date

from sakibdesk.backtest.candidates import SECTOR_ETFS, select_winner
from sakibdesk.backtest.engine import IN_SAMPLE_FRACTION, split_sessions
from sakibdesk.backtest.metrics import summarise
from sakibdesk.backtest.report import dump_json, money, num, pct
from sakibdesk.indicators import sma

JSON_NAME = "short_term_report.json"
MD_NAME = "short_term_report.md"

# Spread plus slippage, per side. Multiplied by the cost factor (0, 1, or 2).
ETF_BPS = 2.0
STOCK_BPS = 5.0
ETFS = frozenset({
    "SPY", "QQQ", "IWM", "SPLG", "QQQM",
    "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB",
})
PDT_CAPITAL = 25000.0
PDT_LIMIT = 3
PDT_WINDOW = 5
EOD_MINUTE = 360  # 15:30 America/New_York, 30 minutes before the 16:00 close.
COST_FACTORS = (0.0, 1.0, 2.0)
OVERLAY_DEFAULT = 1.0

PDT_NOTE = (
    "US margin accounts under $25,000 are limited to 3 day trades in 5 "
    "business days (pattern-day-trader rule). This research book applies that "
    "limit whenever starting capital is under $25,000 and the rule is a day "
    "trade (flat by the close, including open-to-close). Overnight and swing "
    "holds are not counted. Cash-account settlement is not modelled. The "
    "skip count is on each row."
)
FILL_NOTE = (
    "Alpaca paper fills are optimistic. These results use a fixed per-side "
    "cost instead: 2 bps for ETFs and 5 bps for single names, plus the "
    "policy overlay of one currency unit per fill. The 0x / 1x / 2x table "
    "scales both. It is not a search for a better cost."
)


@dataclass(frozen=True)
class ShortSpec:
    """One pre-declared short-term variant."""

    id: str
    family: str
    kind: str
    title: str
    rules: str
    style: str
    params: tuple
    universe: str
    symbols: tuple = ()
    day_trade: bool = False
    max_hold: int = 10
    slots: int = 1

    def param(self, key, default=None):
        for name, value in self.params:
            if name == key:
                return value
        return default


def _p(**kwargs):
    return tuple(sorted(kwargs.items()))


def _specs():
    """The whole short-term grid. Tests lock the ids."""
    day = "day"
    swing = "swing"
    out = [
        ShortSpec("orb_5", "orb", day, "Opening-range breakout, 5 minutes",
                  "RESEARCH. After the first 5 minutes, buy the next bar open if a completed bar closes above that range. Flat at the session close. One entry per name per day.",
                  "orb", _p(window=5), "liquid", day_trade=True, slots=1),
        ShortSpec("orb_15", "orb", day, "Opening-range breakout, 15 minutes",
                  "RESEARCH. Same as the 5-minute breakout with a 15-minute range.",
                  "orb", _p(window=15), "liquid", day_trade=True),
        ShortSpec("orb_30", "orb", day, "Opening-range breakout, 30 minutes",
                  "RESEARCH. Same breakout with a 30-minute range.",
                  "orb", _p(window=30), "liquid", day_trade=True),
        ShortSpec("vwap_revert_50bp", "vwap_revert", day, "VWAP reversion, 0.50%",
                  "RESEARCH. After 30 minutes, buy the next bar if the close is at least 0.50% under the session VWAP. Exit on a close back at VWAP, or at the session close.",
                  "vwap_revert", _p(band=0.005), "liquid", day_trade=True),
        ShortSpec("vwap_revert_100bp", "vwap_revert", day, "VWAP reversion, 1.00%",
                  "RESEARCH. Same VWAP reversion with a 1.00% band.",
                  "vwap_revert", _p(band=0.010), "liquid", day_trade=True),
        ShortSpec("vwap_trend_3", "vwap_trend", day, "VWAP trend, 3 higher lows",
                  "RESEARCH. After 15 minutes, buy the next bar if the close is above VWAP and the last 3 bar lows are rising. Exit on a close under VWAP, or at the session close.",
                  "vwap_trend", _p(confirm=3), "liquid", day_trade=True),
        ShortSpec("vwap_trend_5", "vwap_trend", day, "VWAP trend, 5 higher lows",
                  "RESEARCH. Same VWAP trend with 5 rising lows.",
                  "vwap_trend", _p(confirm=5), "liquid", day_trade=True),
        ShortSpec("gap_go_50bp", "gap_go", day, "Gap-and-go, 0.50% up",
                  "RESEARCH. Long only. If the open gaps up at least 0.50% and the first 15 minutes close above the open, buy the next bar. Flat at the close.",
                  "gap_go", _p(gap=0.005), "liquid", day_trade=True),
        ShortSpec("gap_go_100bp", "gap_go", day, "Gap-and-go, 1.00% up",
                  "RESEARCH. Same gap-and-go with a 1.00% gap.",
                  "gap_go", _p(gap=0.010), "liquid", day_trade=True),
        ShortSpec("gap_fade_50bp", "gap_fade", day, "Gap-fade, 0.50% down",
                  "RESEARCH. Long only. A down gap of at least 0.50% that is still offered after 15 minutes is bought (fade). This book does not sell short. Exit when the prior close is retouched, or at the session close.",
                  "gap_fade", _p(gap=0.005), "liquid", day_trade=True),
        ShortSpec("gap_fade_100bp", "gap_fade", day, "Gap-fade, 1.00% down",
                  "RESEARCH. Same long fade with a 1.00% down gap.",
                  "gap_fade", _p(gap=0.010), "liquid", day_trade=True),
        ShortSpec("first_hour_30bp", "first_hour", day, "First-hour momentum, 0.30%",
                  "RESEARCH. If the first 60 minutes are up at least 0.30% versus the open, buy the next bar. Flat at the close.",
                  "first_hour", _p(thresh=0.003), "liquid", day_trade=True),
        ShortSpec("first_hour_60bp", "first_hour", day, "First-hour momentum, 0.60%",
                  "RESEARCH. Same first-hour rule with a 0.60% threshold.",
                  "first_hour", _p(thresh=0.006), "liquid", day_trade=True),
        ShortSpec("rsi2_day_10", "rsi2_day", day, "Intraday RSI(2) under 10",
                  "RESEARCH. After 30 minutes, buy the next bar when RSI(2) of intraday closes is under 10. Exit when RSI(2) is over 70, or at the close.",
                  "rsi2_day", _p(level=10), "liquid", day_trade=True),
        ShortSpec("rsi2_day_5", "rsi2_day", day, "Intraday RSI(2) under 5",
                  "RESEARCH. Same intraday RSI(2) rule with a level of 5.",
                  "rsi2_day", _p(level=5), "liquid", day_trade=True),
        ShortSpec("bb_2", "bb_revert", day, "Bollinger reversion, 2 standard deviations",
                  "RESEARCH. After 20 intraday closes, buy the next bar when the close is under the lower 20-bar band (2 standard deviations). Exit at the midline, or at the session close.",
                  "bb_revert", _p(mult=2.0), "liquid", day_trade=True),
        ShortSpec("bb_25", "bb_revert", day, "Bollinger reversion, 2.5 standard deviations",
                  "RESEARCH. Same band with 2.5 standard deviations.",
                  "bb_revert", _p(mult=2.5), "liquid", day_trade=True),
        ShortSpec("eod_up", "eod_momo", day, "Last-30-minute momentum, any gain",
                  "RESEARCH. At 15:30, if the session is up versus the open, buy the next bar and flatten at the close.",
                  "eod_momo", _p(thresh=0.0), "liquid", day_trade=True),
        ShortSpec("eod_30bp", "eod_momo", day, "Last-30-minute momentum, 0.30%",
                  "RESEARCH. Same 15:30 rule with a 0.30% session gain.",
                  "eod_momo", _p(thresh=0.003), "liquid", day_trade=True),
        ShortSpec("ma_5_20", "ma_cross", day, "Intraday MA cross, 5/20",
                  "RESEARCH. Buy the next bar when the 5-bar average crosses above the 20-bar average. Exit on the cross down, or at the session close.",
                  "ma_cross", _p(fast=5, slow=20), "liquid", day_trade=True),
        ShortSpec("ma_10_30", "ma_cross", day, "Intraday MA cross, 10/30",
                  "RESEARCH. Same cross with 10 and 30 bars.",
                  "ma_cross", _p(fast=10, slow=30), "liquid", day_trade=True),
        ShortSpec("connors_5", "connors", swing, "Connors RSI(2) under 5",
                  "RESEARCH. Daily. Close above the 200-day average and RSI(2) under 5. Buy the next open. Exit the next open after a close above the 5-day average, and never hold more than 10 sessions.",
                  "connors", _p(level=5, trend=200), "liquid", max_hold=10, slots=3),
        ShortSpec("connors_10", "connors", swing, "Connors RSI(2) under 10",
                  "RESEARCH. Same Connors rule with RSI(2) under 10.",
                  "connors", _p(level=10, trend=200), "liquid", max_hold=10, slots=3),
        ShortSpec("ibs_20", "ibs", swing, "IBS under 0.20",
                  "RESEARCH. Daily. Internal bar strength (close-low)/(high-low) under 0.20 and close above the 200-day average. Buy the next open. Exit at the close two sessions later.",
                  "ibs", _p(level=0.20, trend=200, hold=2), "liquid", max_hold=2, slots=3),
        ShortSpec("ibs_15", "ibs", swing, "IBS under 0.15",
                  "RESEARCH. Same IBS rule with a 0.15 threshold and a two-session hold.",
                  "ibs", _p(level=0.15, trend=200, hold=2), "liquid", max_hold=2, slots=3),
        ShortSpec("three_down_3", "three_down", swing, "Three down days, hold 3",
                  "RESEARCH. Three consecutive lower closes while the close is above the 200-day average. Buy the next open. Exit at the close of the third session after entry.",
                  "three_down", _p(trend=200, hold=3), "liquid", max_hold=3, slots=3),
        ShortSpec("three_down_5", "three_down", swing, "Three down days, hold 5",
                  "RESEARCH. Same three-down entry. Exit at the close of the fifth session after entry.",
                  "three_down", _p(trend=200, hold=5), "liquid", max_hold=5, slots=3),
        ShortSpec("donchian_20_10", "donchian", swing, "20-day breakout, 10-day exit",
                  "RESEARCH. Buy the next open after a close above the prior 20-day high. Exit the next open after a close under the prior 10-day low. Cap the hold at 10 sessions.",
                  "donchian", _p(entry=20, exit=10), "liquid", max_hold=10, slots=3),
        ShortSpec("donchian_20_hold5", "donchian", swing, "20-day breakout, 5-session hold",
                  "RESEARCH. Same 20-day breakout. Exit at the close of the fifth session. No channel exit.",
                  "donchian", _p(entry=20, exit=0, hold=5), "liquid", max_hold=5, slots=3),
        ShortSpec("wm_3_5d", "week_momo", swing, "Weekly momentum, top 3, 1 week",
                  "RESEARCH. First session of the week, hold the top 3 names by the prior 5-session return, equal weight. Rebalance weekly. A name can stay if it remains in the top 3.",
                  "week_momo", _p(n=3, lookback=5), "liquid", slots=3),
        ShortSpec("wm_5_5d", "week_momo", swing, "Weekly momentum, top 5, 1 week",
                  "RESEARCH. Same weekly rotation with the top 5 and a 5-session return.",
                  "week_momo", _p(n=5, lookback=5), "liquid", slots=5),
        ShortSpec("wm_3_20d", "week_momo", swing, "Weekly momentum, top 3, 4 weeks",
                  "RESEARCH. Same weekly rotation with the top 3 and a 20-session return.",
                  "week_momo", _p(n=3, lookback=20), "liquid", slots=3),
        ShortSpec("wm_5_20d", "week_momo", swing, "Weekly momentum, top 5, 4 weeks",
                  "RESEARCH. Same weekly rotation with the top 5 and a 20-session return.",
                  "week_momo", _p(n=5, lookback=20), "liquid", slots=5),
        ShortSpec("nr7", "nr7", swing, "NR7 breakout",
                  "RESEARCH. Yesterday's range is the narrowest of 7 sessions. Buy today if the bar trades through yesterday's high (open if it gaps through, otherwise the high). Exit at the close three sessions later, or the next open after a close under yesterday's low.",
                  "nr7", _p(hold=3), "liquid", max_hold=5, slots=3),
        ShortSpec("inside_day", "nr7", swing, "Inside-day breakout",
                  "RESEARCH. Yesterday's range sat inside the prior day. Buy through yesterday's high the same way as NR7. Same three-session exit.",
                  "inside", _p(hold=3), "liquid", max_hold=5, slots=3),
        ShortSpec("macd_12_26_9", "macd", swing, "MACD swing, 12/26/9",
                  "RESEARCH. Buy the next open when the MACD histogram crosses above zero (12, 26, 9). Exit the next open on a cross under zero. Cap the hold at 10 sessions.",
                  "macd", _p(fast=12, slow=26, signal=9), "liquid", max_hold=10, slots=3),
        ShortSpec("macd_8_17_9", "macd", swing, "MACD swing, 8/17/9",
                  "RESEARCH. Same MACD cross with 8, 17, and 9.",
                  "macd", _p(fast=8, slow=17, signal=9), "liquid", max_hold=10, slots=3),
        ShortSpec("ma10_2pct", "ma10", swing, "Reversion to the 10-day average, 2%",
                  "RESEARCH. Close at least 2% under the 10-day average and still above the 200-day average. Buy the next open. Exit the next open after a close back at the 10-day average, or after 5 sessions.",
                  "ma10", _p(gap=0.02, trend=200, hold=5), "liquid", max_hold=5, slots=3),
        ShortSpec("ma10_3pct", "ma10", swing, "Reversion to the 10-day average, 3%",
                  "RESEARCH. Same 10-day reversion with a 3% gap.",
                  "ma10", _p(gap=0.03, trend=200, hold=5), "liquid", max_hold=5, slots=3),
        ShortSpec("on_spy", "overnight", swing, "Overnight SPY",
                  "RESEARCH. Buy SPY at the close and sell at the next open, every session. Not a day trade.",
                  "overnight", _p(), "index", ("SPY",), day_trade=False, slots=1),
        ShortSpec("on_spy_qqq", "overnight", swing, "Overnight SPY and QQQ",
                  "RESEARCH. Same close-to-open hold, equal weight in SPY and QQQ.",
                  "overnight", _p(), "index", ("SPY", "QQQ"), slots=2),
        ShortSpec("oc_always", "open_close", day, "Open-to-close SPY",
                  "RESEARCH. Buy SPY at the open and sell at the close, every session. This is a day trade.",
                  "open_close", _p(trend=0), "index", ("SPY",), day_trade=True, slots=1),
        ShortSpec("oc_trend", "open_close", day, "Open-to-close SPY above its 200-day average",
                  "RESEARCH. Buy SPY at the open and sell at the close only when yesterday's close is above the 200-day average.",
                  "open_close", _p(trend=200), "index", ("SPY",), day_trade=True, slots=1),
        ShortSpec("tom_1_3", "tom", swing, "Turn of the month, last day to day 3",
                  "RESEARCH. Buy SPY at the close of the last session of the month. Sell at the close of the third session of the next month.",
                  "tom", _p(buy_from_end=1, sell_from_start=3), "index", ("SPY",), slots=1),
        ShortSpec("tom_2_2", "tom", swing, "Turn of the month, two days each side",
                  "RESEARCH. Buy SPY at the close of the second-to-last session. Sell at the close of the second session of the next month.",
                  "tom", _p(buy_from_end=2, sell_from_start=2), "index", ("SPY",), slots=1),
        ShortSpec("rev_3", "reversal", swing, "Short-term reversal, 3 losers",
                  "RESEARCH. First session of the week, buy the 3 names with the worst prior 5-session return, equal weight. Hold until the next week. This is long the losers, not a short sale.",
                  "reversal", _p(n=3, lookback=5), "liquid", slots=3),
        ShortSpec("rev_5", "reversal", swing, "Short-term reversal, 5 losers",
                  "RESEARCH. Same weekly reversal with the 5 worst names.",
                  "reversal", _p(n=5, lookback=5), "liquid", slots=5),
    ]
    return tuple(out)


SHORT_GRID = _specs()
BY_ID = {spec.id: spec for spec in SHORT_GRID}
_FAMILIES = {}
for _spec in SHORT_GRID:
    _FAMILIES.setdefault(_spec.family, []).append(_spec.id)


def grid_counts():
    """(variants, families, swing variants used as the sector check)."""
    families = len({spec.family for spec in SHORT_GRID})
    swing = sum(1 for spec in SHORT_GRID if spec.kind == "swing")
    return len(SHORT_GRID), families, swing


def resolve_short(text):
    """Expand short, day, swing, a family name, or a variant id."""
    parts = [p.strip().lower() for p in str(text).split(",") if p.strip()]
    if not parts:
        raise ValueError("strategies list is empty")
    if "all" in parts:
        raise ValueError("short-term rules are not part of strategies all")
    ids = []
    for part in parts:
        if part == "short":
            ids.extend(spec.id for spec in SHORT_GRID)
        elif part == "day":
            ids.extend(spec.id for spec in SHORT_GRID if spec.kind == "day")
        elif part == "swing":
            ids.extend(spec.id for spec in SHORT_GRID if spec.kind == "swing")
        elif part in _FAMILIES:
            ids.extend(_FAMILIES[part])
        elif part in BY_ID:
            ids.append(part)
        else:
            raise ValueError(f"unknown short-term strategy {part!r}")
    chosen, seen = [], set()
    for spec_id in ids:
        if spec_id in seen:
            continue
        seen.add(spec_id)
        chosen.append(BY_ID[spec_id])
    return chosen


def is_short_request(text):
    """True when every token is a short-term name. False when text is empty."""
    if text is None or not str(text).strip():
        return False
    parts = [p.strip().lower() for p in str(text).split(",") if p.strip()]
    if not parts or "all" in parts:
        return False
    known = set(BY_ID) | set(_FAMILIES) | {"short", "day", "swing"}
    return all(part in known for part in parts)


def liquid_symbols(cfg):
    """US stock-eligible names plus SPY, QQQ, and IWM.

    Non-US watchlist rows are not included. watchlist.json is not modified.
    """
    names = []
    for row in cfg.watchlist["names"]:
        if row.get("market") == "US" and row.get("stock_eligible") and not row.get("alerts_only"):
            symbol = row["symbol"]
            if symbol not in names:
                names.append(symbol)
    for extra in ("SPY", "QQQ", "IWM"):
        if extra not in names:
            names.append(extra)
    return names


def rsi(closes, n):
    """Simple RSI on the last ``n`` changes. None when the window is short."""
    if closes is None or len(closes) < n + 1 or n < 1:
        return None
    window = closes[-(n + 1):]
    gains = losses = 0.0
    for left, right in zip(window, window[1:]):
        change = right - left
        if change >= 0:
            gains += change
        else:
            losses -= change
    if gains + losses == 0:
        return 50.0
    if losses == 0:
        return 100.0
    rs = gains / losses
    return 100.0 - 100.0 / (1.0 + rs)


def ibs(high, low, close):
    """Internal bar strength. 1 when the bar has no range."""
    if high <= low:
        return 1.0
    return (close - low) / (high - low)


def macd_histogram(closes, fast, slow, signal):
    """Return (previous histogram, last histogram), or None.

    The last close is included. A later close is not read because it is not
    in ``closes``.
    """
    if closes is None or len(closes) < slow + signal:
        return None
    fast_e = slow_e = None
    fast_a = 2.0 / (fast + 1.0)
    slow_a = 2.0 / (slow + 1.0)
    macd = []
    for price in closes:
        fast_e = price if fast_e is None else fast_a * price + (1.0 - fast_a) * fast_e
        slow_e = price if slow_e is None else slow_a * price + (1.0 - slow_a) * slow_e
        macd.append(fast_e - slow_e)
    sig = None
    sig_a = 2.0 / (signal + 1.0)
    prev = last = None
    for value in macd:
        sig = value if sig is None else sig_a * value + (1.0 - sig_a) * sig
        prev = last
        last = value - sig
    if prev is None:
        return None
    return prev, last


def trailing_return(closes, lookback):
    """Close over the close ``lookback`` sessions earlier, minus one."""
    if closes is None or len(closes) < lookback + 1:
        return None
    start = closes[-(lookback + 1)]
    end = closes[-1]
    if start <= 0 or end <= 0:
        return None
    return end / start - 1.0


def connors_signal(closes, level, trend_n=200):
    """True when the last close is a Connors entry. Uses only ``closes``."""
    if len(closes) < trend_n + 3:
        return False
    trend = sma(closes, trend_n)
    value = rsi(closes, 2)
    if trend is None or value is None:
        return False
    return closes[-1] > trend and value < level


def three_down_signal(closes, trend_n=200):
    """True on the third lower close while the trend filter passes."""
    if len(closes) < max(trend_n, 4):
        return False
    trend = sma(closes, trend_n)
    if trend is None or closes[-1] <= trend:
        return False
    return closes[-1] < closes[-2] < closes[-3] < closes[-4]


def ibs_signal(high, low, close, closes, level, trend_n=200):
    """True when IBS is under ``level`` and the trend filter passes."""
    if len(closes) < trend_n:
        return False
    trend = sma(closes, trend_n)
    if trend is None or closes[-1] <= trend:
        return False
    return ibs(high, low, close) < level


def donchian_break(highs, closes, n):
    """True when the last close is above the prior ``n`` highs."""
    if len(highs) < n + 1 or len(closes) < n + 1:
        return False
    return closes[-1] > max(highs[-(n + 1):-1])


def is_nr7(highs, lows):
    """True when the last range is strictly the narrowest of 7."""
    if len(highs) < 7 or len(lows) < 7:
        return False
    ranges = [high - low for high, low in zip(highs[-7:], lows[-7:])]
    return ranges[-1] < min(ranges[:-1])


def is_inside(highs, lows):
    """True when the last bar sits inside the prior bar."""
    if len(highs) < 2 or len(lows) < 2:
        return False
    return highs[-1] < highs[-2] and lows[-1] > lows[-2]


# ----------------------------------------------------------------- day rules
def _vwap_update(state, bar):
    typical = (bar.h + bar.l + bar.c) / 3.0
    volume = bar.v if bar.v > 0 else 1.0
    state["pv"] = state.get("pv", 0.0) + typical * volume
    state["vv"] = state.get("vv", 0.0) + volume
    state["vwap"] = state["pv"] / state["vv"]
    return state["vwap"]


def on_close(style, state, bar, params, session_bars):
    """Decision at the close of ``bar``.

    ``session_bars`` includes ``bar`` and no later bar of the session.
    Returns ``enter``, ``exit``, or ``hold``, plus a score.
    """
    if "open" not in state and session_bars:
        state["open"] = session_bars[0].o
    if style == "orb":
        window = int(params["window"])
        width = int(state["bar_minutes"])
        if bar.minute + width <= window:
            state["rh"] = bar.h if "rh" not in state else max(state["rh"], bar.h)
            state["rl"] = bar.l if "rl" not in state else min(state["rl"], bar.l)
            return "hold", 0.0
        if "rh" not in state or state.get("took"):
            return "hold", 0.0
        if bar.c > state["rh"]:
            state["took"] = True
            return "enter", bar.c - state["rh"]
        return "hold", 0.0
    if style in ("vwap_revert", "vwap_trend"):
        vwap = _vwap_update(state, bar)
        if style == "vwap_revert":
            if state.get("took") and bar.c >= vwap:
                return "exit", 0.0
            if (not state.get("took") and bar.minute >= 30
                    and bar.c < vwap * (1.0 - float(params["band"]))):
                state["took"] = True
                return "enter", (vwap - bar.c) / vwap
            return "hold", 0.0
        lows = state.setdefault("lows", [])
        lows.append(bar.l)
        confirm = int(params["confirm"])
        if state.get("took") and bar.c < vwap:
            return "exit", 0.0
        if bar.minute >= 15 and not state.get("took") and bar.c > vwap and len(lows) >= confirm:
            window = lows[-confirm:]
            rising = all(window[i] > window[i - 1] for i in range(1, len(window)))
            if rising:
                state["took"] = True
                return "enter", (bar.c - vwap) / vwap
        return "hold", 0.0
    if style in ("gap_go", "gap_fade"):
        prior = state.get("prior")
        if "gap" not in state:
            opened = session_bars[0].o
            state["gap"] = (opened / prior - 1.0) if prior else 0.0
            state["session_open"] = opened
        width = int(state["bar_minutes"])
        if bar.minute + width <= 15:
            state["range_close"] = bar.c
            return "hold", 0.0
        if state.get("took"):
            if style == "gap_fade" and prior and bar.c >= prior:
                return "exit", 0.0
            return "hold", 0.0
        if "range_close" not in state:
            return "hold", 0.0
        gap = state["gap"]
        thresh = float(params["gap"])
        if style == "gap_go" and gap >= thresh and state["range_close"] > state["session_open"]:
            state["took"] = True
            return "enter", gap
        if style == "gap_fade" and gap <= -thresh and state["range_close"] < state["session_open"]:
            state["took"] = True
            return "enter", -gap
        state["took"] = True
        return "hold", 0.0
    if style == "first_hour":
        width = int(state["bar_minutes"])
        if bar.minute + width < 60:
            return "hold", 0.0
        if state.get("checked"):
            return "hold", 0.0
        state["checked"] = True
        opened = state.get("open") or bar.o
        ret = bar.c / opened - 1.0 if opened else 0.0
        if ret >= float(params["thresh"]):
            state["took"] = True
            return "enter", ret
        return "hold", 0.0
    if style == "rsi2_day":
        closes = state.setdefault("closes", [])
        closes.append(bar.c)
        value = rsi(closes, 2)
        if state.get("took"):
            if value is not None and value > 70:
                return "exit", 0.0
            return "hold", 0.0
        if bar.minute < 30 or value is None or value >= float(params["level"]):
            return "hold", 0.0
        state["took"] = True
        return "enter", 100.0 - value
    if style == "bb_revert":
        closes = state.setdefault("closes", [])
        closes.append(bar.c)
        if len(closes) < 20:
            return "hold", 0.0
        window = closes[-20:]
        mid = sum(window) / 20.0
        var = sum((item - mid) ** 2 for item in window) / 20.0
        std = math.sqrt(var)
        lower = mid - float(params["mult"]) * std
        if state.get("took"):
            if bar.c >= mid:
                return "exit", 0.0
            return "hold", 0.0
        if bar.c < lower:
            state["took"] = True
            return "enter", mid - bar.c
        return "hold", 0.0
    if style == "eod_momo":
        if bar.minute < EOD_MINUTE or state.get("checked"):
            return "hold", 0.0
        state["checked"] = True
        opened = state.get("open") or bar.o
        ret = bar.c / opened - 1.0 if opened else 0.0
        if ret >= float(params["thresh"]):
            state["took"] = True
            return "enter", ret
        return "hold", 0.0
    if style == "ma_cross":
        closes = state.setdefault("closes", [])
        closes.append(bar.c)
        fast_n = int(params["fast"])
        slow_n = int(params["slow"])
        if len(closes) < slow_n:
            return "hold", 0.0
        fast = sum(closes[-fast_n:]) / fast_n
        slow = sum(closes[-slow_n:]) / slow_n
        prev_fast = state.get("prev_fast")
        prev_slow = state.get("prev_slow")
        state["prev_fast"] = fast
        state["prev_slow"] = slow
        if prev_fast is None:
            return "hold", 0.0
        if state.get("took") and prev_fast >= prev_slow and fast < slow:
            return "exit", 0.0
        if not state.get("took") and prev_fast <= prev_slow and fast > slow:
            state["took"] = True
            return "enter", fast - slow
        return "hold", 0.0
    return "hold", 0.0


class Trip:
    """One round trip at raw bar prices, before costs."""

    __slots__ = ("symbol", "session", "signal_minute", "entry_minute", "entry_raw",
                 "exit_minute", "exit_raw", "score")

    def __init__(self, symbol, session, signal_minute, entry_minute, entry_raw,
                 exit_minute, exit_raw, score):
        self.symbol = symbol
        self.session = session
        self.signal_minute = signal_minute
        self.entry_minute = entry_minute
        self.entry_raw = entry_raw
        self.exit_minute = exit_minute
        self.exit_raw = exit_raw
        self.score = score


def day_supported(style, params, bar_minutes):
    """False when the bar size cannot express the rule."""
    if bar_minutes <= 0:
        return False
    if style == "orb" and int(params["window"]) < bar_minutes:
        return False
    if style == "first_hour" and bar_minutes > 60:
        return False
    if style in ("gap_go", "gap_fade") and bar_minutes > 15:
        return False
    if style == "eod_momo" and bar_minutes > 30:
        return False
    return True


def session_trips(style, params, bars, prior_close, bar_minutes):
    """Round trips for one session. Decisions use bars up to the current close.

    An entry fills on a later bar's open. The session's last bar flattens at
    its close, so the position does not go overnight.
    """
    if not bars:
        return []
    state = {"prior": prior_close, "bar_minutes": bar_minutes}
    trips = []
    desired = 0
    pending = None
    entry = None
    last_index = len(bars) - 1
    for index, bar in enumerate(bars):
        if isinstance(pending, tuple) and desired == 0:
            entry = (bar.minute, bar.o, pending[0], pending[1])
            desired = 1
            pending = None
        elif pending == "sell" and desired == 1 and entry is not None:
            trips.append(Trip(
                "", bars[0].session, entry[3], entry[0], entry[1], bar.minute, bar.o, entry[2]))
            desired = 0
            entry = None
            pending = None
        if index == last_index:
            if desired == 1 and entry is not None:
                trips.append(Trip(
                    "", bars[0].session, entry[3], entry[0], entry[1], bar.minute, bar.c, entry[2]))
            break
        action, score = on_close(style, state, bar, params, bars[:index + 1])
        if action == "enter" and desired == 0 and pending is None:
            pending = (score, bar.minute)
        elif action == "exit" and desired == 1 and pending is None:
            pending = "sell"
    for trip in trips:
        trip.symbol = ""
    return trips


def symbol_day_trips(style, params, bars, bar_minutes, symbol):
    """Walk every session. The prior close is the previous session's close."""
    trips = []
    prior = None
    start = 0
    for index, bar in enumerate(bars):
        if index + 1 < len(bars) and bars[index + 1].session == bar.session:
            continue
        chunk = bars[start:index + 1]
        for trip in session_trips(style, params, chunk, prior, bar_minutes):
            trip.symbol = symbol
            trips.append(trip)
        prior = chunk[-1].c
        start = index + 1
    return trips


def pdt_blocked(taken, today_index, limit=PDT_LIMIT, window=PDT_WINDOW):
    """True when ``limit`` day trades already sit in the trailing window."""
    return sum(1 for item in taken if today_index - window < item <= today_index) >= limit


def _bps(symbol, etf_bps, stock_bps, cost_mult):
    base = etf_bps if symbol in ETFS else stock_bps
    return base * cost_mult


def _fill(raw, side, bps):
    """``side`` is +1 for a buy and -1 for a sell."""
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
    return math.floor(budget / price)


def allocate_day(trips, sessions, capital, fractional, cost_mult, day_trade, overlay,
                 etf_bps=ETF_BPS, stock_bps=STOCK_BPS):
    """Take non-overlapping trips. One position at a time. Highest score wins."""
    order = {day: index for index, day in enumerate(sessions)}
    chosen = [trip for trip in trips if trip.session in order]
    chosen.sort(key=lambda trip: (trip.session, trip.entry_minute, -trip.score, trip.symbol))
    cash = float(capital)
    taken = []
    trades = []
    pdt_skips = 0
    cash_skips = 0
    cost_total = 0.0
    traded = 0.0
    hold_minutes = 0.0
    busy_until = None
    by_session = {day: [] for day in sessions}
    for trip in chosen:
        stamp = (trip.session, trip.entry_minute)
        if busy_until is not None and stamp < busy_until:
            continue
        today_i = order[trip.session]
        if day_trade and capital < PDT_CAPITAL and pdt_blocked(taken, today_i):
            pdt_skips += 1
            continue
        bps = _bps(trip.symbol, etf_bps, stock_bps, cost_mult)
        fee = overlay * cost_mult
        entry = _fill(trip.entry_raw, 1, bps)
        qty = _shares(cash, entry, fractional, fee)
        if qty <= 0:
            cash_skips += 1
            continue
        exit_px = _fill(trip.exit_raw, -1, bps)
        entry_cost = qty * entry + fee
        exit_credit = qty * exit_px - fee
        cash = cash - entry_cost + exit_credit
        pnl = exit_credit - entry_cost + fee  # fee was subtracted twice; pnl is the cash change
        pnl = cash_change(qty, entry, exit_px, fee)
        cost_total += fee * 2.0 + abs(entry - trip.entry_raw) * qty + abs(trip.exit_raw - exit_px) * qty
        traded += qty * entry + qty * exit_px
        hold_minutes += max(0, trip.exit_minute - trip.entry_minute)
        if day_trade:
            taken.append(today_i)
        busy_until = (trip.session, trip.exit_minute)
        trade = {
            "symbol": trip.symbol, "session": trip.session, "closed": trip.session,
            "pnl": round(pnl, 4), "qty": qty, "entry": entry, "exit": exit_px, "side": "day",
        }
        trades.append(trade)
        by_session[trip.session].append(pnl)
    curve = []
    equity = float(capital)
    for day in sessions:
        for pnl in by_session[day]:
            equity += pnl
        curve.append({"date": day, "equity": round(equity, 2)})
    return _finish(capital, sessions, curve, trades, cost_total, traded, hold_minutes,
                   pdt_skips, cash_skips, 390.0)


def cash_change(qty, entry, exit_px, fee):
    """Cash after a round trip minus cash before it."""
    return qty * (exit_px - entry) - 2.0 * fee


# ------------------------------------------------------------------- swing
def _rows_through(hist, today, inclusive):
    if hist is None:
        return []
    if inclusive:
        return [bar for bar in hist.bars if bar.date <= today]
    return [bar for bar in hist.bars if bar.date < today]


def _swing_entry(style, params, hist, today):
    """True when today's completed daily bar is an entry. No later bar is read."""
    rows = _rows_through(hist, today, True)
    if not rows or rows[-1].date != today:
        return False, 0.0
    closes = [bar.c for bar in rows]
    highs = [bar.h for bar in rows]
    lows = [bar.l for bar in rows]
    trend_n = int(params.get("trend", 200) or 200)
    if style == "connors":
        if not connors_signal(closes, float(params["level"]), trend_n):
            return False, 0.0
        value = rsi(closes, 2) or 0.0
        return True, 100.0 - value
    if style == "ibs":
        bar = rows[-1]
        if not ibs_signal(bar.h, bar.l, bar.c, closes, float(params["level"]), trend_n):
            return False, 0.0
        return True, float(params["level"]) - ibs(bar.h, bar.l, bar.c)
    if style == "three_down":
        if not three_down_signal(closes, trend_n):
            return False, 0.0
        return True, closes[-4] - closes[-1]
    if style == "donchian":
        if not donchian_break(highs, closes, int(params["entry"])):
            return False, 0.0
        return True, closes[-1] - max(highs[-(int(params["entry"]) + 1):-1])
    if style == "macd":
        pair = macd_histogram(closes, int(params["fast"]), int(params["slow"]), int(params["signal"]))
        if pair is None:
            return False, 0.0
        prev, last = pair
        if prev <= 0.0 < last:
            return True, last - prev
        return False, 0.0
    if style == "ma10":
        if len(closes) < trend_n or len(closes) < 10:
            return False, 0.0
        slow = sma(closes, trend_n)
        fast = sma(closes, 10)
        if slow is None or fast is None or closes[-1] <= slow:
            return False, 0.0
        if closes[-1] < fast * (1.0 - float(params["gap"])):
            return True, (fast - closes[-1]) / fast
        return False, 0.0
    return False, 0.0


def _swing_exit_now(style, params, hist, today, held_sessions):
    """'now' sells at today's close. 'next' sells at the next open. None holds."""
    if held_sessions >= int(params.get("hold") or params.get("max_hold") or 10):
        if style in ("ibs", "three_down", "donchian") or "hold" in params:
            return "now"
    rows = _rows_through(hist, today, True)
    closes = [bar.c for bar in rows]
    if style == "connors":
        fast = sma(closes, 5)
        if fast is not None and closes and closes[-1] > fast:
            return "next"
        if held_sessions >= 10:
            return "now"
    if style == "donchian" and int(params.get("exit") or 0) > 0:
        lows = [bar.l for bar in rows]
        n = int(params["exit"])
        if len(lows) > n and closes[-1] < min(lows[-(n + 1):-1]):
            return "next"
        if held_sessions >= 10:
            return "now"
    if style == "macd":
        pair = macd_histogram(
            closes, int(params["fast"]), int(params["slow"]), int(params["signal"]))
        if pair is not None and pair[0] >= 0.0 > pair[1]:
            return "next"
        if held_sessions >= 10:
            return "now"
    if style == "ma10":
        fast = sma(closes, 10)
        if fast is not None and closes and closes[-1] >= fast:
            return "next"
        if held_sessions >= int(params.get("hold") or 5):
            return "now"
    if style == "nr7" or style == "inside":
        if held_sessions >= int(params.get("hold") or 3):
            return "now"
    return None


def _nr7_fill(style, params, hist, today):
    """Execution-day fill for a break of yesterday's high. None if it does not trade."""
    rows = _rows_through(hist, today, True)
    if len(rows) < 8 or rows[-1].date != today:
        return None
    prior = rows[:-1]
    highs = [bar.h for bar in prior]
    lows = [bar.l for bar in prior]
    if style == "nr7" and not is_nr7(highs, lows):
        return None
    if style == "inside" and not is_inside(highs, lows):
        return None
    trigger = prior[-1].h
    today_bar = rows[-1]
    if today_bar.o >= trigger:
        return today_bar.o, prior[-1].l
    if today_bar.h >= trigger:
        return trigger, prior[-1].l
    return None


def _week_start(today, prev):
    if prev is None:
        return True
    left = date.fromisoformat(today).isocalendar()[:2]
    right = date.fromisoformat(prev).isocalendar()[:2]
    return left != right


def _rank(histories, names, today, lookback, reverse):
    scored = []
    for symbol in names:
        closes = [bar.c for bar in _rows_through(histories.get(symbol), today, False)]
        value = trailing_return(closes, lookback)
        if value is None:
            continue
        scored.append((value, symbol))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=reverse)
    return scored


def run_swing(spec, histories, names, sessions, capital, fractional, cost_mult, overlay,
              etf_bps=ETF_BPS, stock_bps=STOCK_BPS):
    """Daily swing book. Signals on a close use bars dated on or before that close."""
    params = dict(spec.params)
    params["max_hold"] = spec.max_hold
    positions = {}
    pending_buys = []
    pending_sells = []
    trades = []
    curve = []
    cost_total = 0.0
    traded = 0.0
    held_marks = 0
    order = {day: index for index, day in enumerate(sessions)}
    if spec.style in ("tom",):
        return _run_tom(spec, histories, names, sessions, capital, fractional, cost_mult, overlay,
                        etf_bps, stock_bps)
    if spec.style == "overnight":
        return _run_overnight(spec, histories, names, sessions, capital, fractional, cost_mult,
                              overlay, etf_bps, stock_bps)
    if spec.style == "open_close":
        return _run_open_close(spec, histories, names, sessions, capital, fractional, cost_mult,
                               overlay, etf_bps, stock_bps)
    for index, today in enumerate(sessions):
        prev = sessions[index - 1] if index else None
        # Sells scheduled yesterday free a slot before today's buys.
        for symbol in list(pending_sells):
            if symbol not in positions:
                continue
            hist = histories.get(symbol)
            bar = hist.on(today) if hist is not None else None
            if bar is None:
                continue
            _sell(positions, trades, symbol, bar.o, today, 0.0, cost_mult, overlay,
                  etf_bps, stock_bps)
        pending_sells = []
        for symbol, score in pending_buys:
            hist = histories.get(symbol)
            bar = hist.on(today) if hist is not None else None
            if bar is None or symbol in positions or len(positions) >= spec.slots:
                continue
            _buy_open(positions, trades, symbol, bar.o, today, score, capital, fractional,
                      cost_mult, overlay, etf_bps, stock_bps, spec.slots, histories)
        pending_buys = []
        # NR7 / inside-day execute on this session's bar, using yesterday's range.
        if spec.style in ("nr7", "inside"):
            for symbol in names:
                if len(positions) >= spec.slots:
                    break
                if symbol in positions:
                    continue
                filled = _nr7_fill(spec.style, params, histories.get(symbol), today)
                if filled is None:
                    continue
                raw, stop = filled
                _buy_open(positions, trades, symbol, raw, today, stop, capital, fractional,
                          cost_mult, overlay, etf_bps, stock_bps, spec.slots, histories)
                if symbol in positions:
                    positions[symbol]["stop"] = stop
        # Rotation at the week's first open, using closes from before today.
        if spec.style in ("week_momo", "reversal") and _week_start(today, prev):
            lookback = int(params["lookback"])
            ranked = _rank(histories, names, today, lookback, spec.style == "week_momo")
            target = [symbol for _value, symbol in ranked[:int(params["n"])]]
            for symbol in list(positions):
                if symbol not in target:
                    hist = histories.get(symbol)
                    bar = hist.on(today) if hist is not None else None
                    if bar is not None:
                        _sell(positions, trades, symbol, bar.o, today, 0.0, cost_mult,
                              overlay, etf_bps, stock_bps)
            slots = max(1, int(params["n"]))
            for symbol in target:
                if symbol in positions or len(positions) >= slots:
                    continue
                hist = histories.get(symbol)
                bar = hist.on(today) if hist is not None else None
                if bar is None:
                    continue
                _buy_open(positions, trades, symbol, bar.o, today, 0.0, capital, fractional,
                          cost_mult, overlay, etf_bps, stock_bps, slots, histories)
        # Exits and new entries at today's close.
        for symbol in list(positions):
            held = order[today] - order[positions[symbol]["session"]] + 1
            if spec.style in ("nr7", "inside"):
                stop = positions[symbol].get("stop")
                hist = histories.get(symbol)
                bar = hist.on(today) if hist is not None else None
                if bar is not None and stop is not None and bar.c < stop and held > 1:
                    _sell(positions, trades, symbol, bar.c, today, 0.0, cost_mult, overlay,
                          etf_bps, stock_bps)
                    continue
            if spec.style in ("week_momo", "reversal", "nr7", "inside"):
                if spec.style in ("nr7", "inside") and held >= int(params.get("hold") or 3):
                    hist = histories.get(symbol)
                    bar = hist.on(today) if hist is not None else None
                    if bar is not None:
                        _sell(positions, trades, symbol, bar.c, today, 0.0, cost_mult,
                              overlay, etf_bps, stock_bps)
                continue
            decision = _swing_exit_now(spec.style, params, histories.get(symbol), today, held)
            if decision == "now":
                hist = histories.get(symbol)
                bar = hist.on(today) if hist is not None else None
                if bar is not None:
                    _sell(positions, trades, symbol, bar.c, today, 0.0, cost_mult, overlay,
                          etf_bps, stock_bps)
            elif decision == "next":
                pending_sells.append(symbol)
        if spec.style not in ("week_momo", "reversal", "nr7", "inside"):
            ranked = []
            for symbol in names:
                if symbol in positions:
                    continue
                ok, score = _swing_entry(spec.style, params, histories.get(symbol), today)
                if ok:
                    ranked.append((score, symbol))
            ranked.sort(key=lambda item: (-item[0], item[1]))
            for score, symbol in ranked:
                if len(positions) + len(pending_buys) >= spec.slots:
                    break
                pending_buys.append((symbol, score))
        equity = _mark(capital, positions, trades, histories, today)
        if positions:
            held_marks += 1
        curve.append({"date": today, "equity": round(equity, 2)})
        traded = sum(abs(trade.get("notional") or 0.0) for trade in trades)
        cost_total = sum(trade.get("cost") or 0.0 for trade in trades)
    if sessions and positions:
        last = sessions[-1]
        for symbol in list(positions):
            hist = histories.get(symbol)
            bar = hist.on(last) if hist is not None else None
            if bar is not None:
                _sell(positions, trades, symbol, bar.c, last, 0.0, cost_mult, overlay,
                      etf_bps, stock_bps)
        if curve:
            curve[-1]["equity"] = round(_mark(capital, positions, trades, histories, last), 2)
        traded = sum(abs(trade.get("notional") or 0.0) for trade in trades)
        cost_total = sum(trade.get("cost") or 0.0 for trade in trades)
    return _finish(capital, sessions, curve, [t for t in trades if t.get("pnl") is not None],
                   cost_total, traded, held_marks, 0, 0, 1.0, exposure_count=held_marks)


def _cash_of(capital, positions, trades):
    """Free cash. Closed-trade pnl is included. Open buys are still reserved."""
    cash = float(capital)
    for trade in trades:
        if trade.get("pnl") is not None:
            cash += trade["pnl"]
    for pos in positions.values():
        cash -= pos["spent"]
    return cash


def _buy_open(positions, trades, symbol, raw, today, score, capital, fractional, cost_mult,
              overlay, etf_bps, stock_bps, slots, histories):
    """Buy at ``raw`` (today's open or a stop). Size is one slot of equity."""
    free = _cash_of(capital, positions, trades)
    equity = free
    for held, pos in positions.items():
        hist = histories.get(held)
        bar = hist.on(today) if hist is not None else None
        equity += pos["qty"] * (bar.o if bar is not None else pos["entry"])
    budget = min(free, equity / max(1, slots))
    bps = _bps(symbol, etf_bps, stock_bps, cost_mult)
    fee = overlay * cost_mult
    entry = _fill(raw, 1, bps)
    qty = _shares(budget, entry, fractional, fee)
    if qty <= 0:
        return
    spent = qty * entry + fee
    positions[symbol] = {
        "qty": qty, "entry": entry, "raw": raw, "session": today, "spent": spent,
        "fee": fee, "bps": bps, "score": score,
    }


def _sell(positions, trades, symbol, raw, today, cash, cost_mult, overlay, etf_bps, stock_bps):
    """Sell at ``raw``. ``cash`` is unused; the ledger is the trade list."""
    del cash
    pos = positions.pop(symbol)
    bps = _bps(symbol, etf_bps, stock_bps, cost_mult)
    fee = overlay * cost_mult
    exit_px = _fill(raw, -1, bps)
    credit = pos["qty"] * exit_px - fee
    pnl = credit - pos["spent"]
    cost = pos["fee"] + fee + abs(pos["entry"] - pos["raw"]) * pos["qty"] + abs(raw - exit_px) * pos["qty"]
    notional = pos["qty"] * pos["entry"] + pos["qty"] * exit_px
    trades.append({
        "symbol": symbol, "session": pos["session"], "closed": today, "pnl": round(pnl, 4),
        "qty": pos["qty"], "entry": pos["entry"], "exit": exit_px, "cash_delta": pnl,
        "notional": notional, "cost": cost, "skipped": False,
    })
    return pnl


def _mark(capital, positions, trades, histories, today):
    """Session-close equity: free cash plus shares at the close."""
    value = _cash_of(capital, positions, trades)
    for symbol, pos in positions.items():
        hist = histories.get(symbol)
        bar = hist.on(today) if hist is not None else None
        price = bar.c if bar is not None else pos["entry"]
        value += pos["qty"] * price
    return value


def _run_tom(spec, histories, names, sessions, capital, fractional, cost_mult, overlay,
             etf_bps, stock_bps):
    symbols = [symbol for symbol in names if symbol in histories]
    if not symbols:
        return _not_run(spec, capital, sessions, "missing daily bars for the turn-of-month names")
    by_month = {}
    for day in sessions:
        by_month.setdefault(day[:7], []).append(day)
    last_n, first_n = {}, {}
    for days in by_month.values():
        for index, day in enumerate(days):
            first_n[day] = index + 1
            last_n[day] = len(days) - index
    buy_n = int(spec.param("buy_from_end"))
    sell_n = int(spec.param("sell_from_start"))
    cash = float(capital)
    positions = {}
    trades = []
    curve = []
    held = 0
    for today in sessions:
        for symbol in list(positions):
            hist = histories[symbol]
            bar = hist.on(today)
            pos = positions[symbol]
            if bar is None or first_n[today] != sell_n or today[:7] == pos["month"]:
                continue
            exit_px = _fill(bar.c, -1, _bps(symbol, etf_bps, stock_bps, cost_mult))
            fee = overlay * cost_mult
            credit = pos["qty"] * exit_px - fee
            pnl = credit - (pos["qty"] * pos["entry"] + pos["fee"])
            cash += credit
            trades.append({
                "symbol": symbol, "session": today, "pnl": round(pnl, 4), "qty": pos["qty"],
                "notional": pos["qty"] * pos["entry"] + pos["qty"] * exit_px,
                "cost": pos["fee"] + fee + abs(pos["entry"] - pos["raw"]) * pos["qty"]
                        + abs(bar.c - exit_px) * pos["qty"],
                "cash_delta": pnl, "skipped": False,
            })
            del positions[symbol]
        if not positions and last_n[today] == buy_n:
            slot = cash / float(len(symbols))
            for symbol in symbols:
                hist = histories[symbol]
                bar = hist.on(today)
                if bar is None:
                    continue
                bps = _bps(symbol, etf_bps, stock_bps, cost_mult)
                fee = overlay * cost_mult
                entry = _fill(bar.c, 1, bps)
                qty = _shares(slot, entry, fractional, fee)
                if qty <= 0:
                    continue
                positions[symbol] = {
                    "qty": qty, "entry": entry, "raw": bar.c, "fee": fee, "month": today[:7],
                }
                cash -= qty * entry + fee
        equity = cash
        for symbol, pos in positions.items():
            bar = histories[symbol].on(today)
            equity += pos["qty"] * (bar.c if bar is not None else pos["entry"])
        if positions:
            held += 1
        curve.append({"date": today, "equity": round(equity, 2)})
    if sessions and positions:
        last = sessions[-1]
        for symbol in list(positions):
            bar = histories[symbol].on(last)
            if bar is None:
                continue
            exit_px = _fill(bar.c, -1, _bps(symbol, etf_bps, stock_bps, cost_mult))
            fee = overlay * cost_mult
            pos = positions.pop(symbol)
            credit = pos["qty"] * exit_px - fee
            pnl = credit - (pos["qty"] * pos["entry"] + pos["fee"])
            cash += credit
            trades.append({
                "symbol": symbol, "session": last, "pnl": round(pnl, 4), "qty": pos["qty"],
                "notional": pos["qty"] * pos["entry"] + pos["qty"] * exit_px,
                "cost": pos["fee"] + fee, "cash_delta": pnl, "skipped": False,
            })
        if curve:
            curve[-1]["equity"] = round(cash, 2)
    closed = [trade for trade in trades if trade.get("pnl") is not None]
    return _finish(capital, sessions, curve, closed,
                   sum(t.get("cost") or 0.0 for t in closed),
                   sum(t.get("notional") or 0.0 for t in closed),
                   held, 0, 0, 1.0, exposure_count=held)


def _run_overnight(spec, histories, names, sessions, capital, fractional, cost_mult, overlay,
                   etf_bps, stock_bps):
    symbols = [symbol for symbol in names if symbol in histories]
    if not symbols:
        return _not_run(spec, capital, sessions, "missing daily bars for the overnight names")
    cash = float(capital)
    trades = []
    curve = []
    held = 0
    for index, today in enumerate(sessions[:-1]):
        nxt = sessions[index + 1]
        slot = cash / float(len(symbols))
        day_pnl = 0.0
        used = False
        for symbol in symbols:
            hist = histories[symbol]
            today_bar = hist.on(today)
            next_bar = hist.on(nxt)
            if today_bar is None or next_bar is None:
                continue
            bps = _bps(symbol, etf_bps, stock_bps, cost_mult)
            fee = overlay * cost_mult
            entry = _fill(today_bar.c, 1, bps)
            qty = _shares(slot, entry, fractional, fee)
            if qty <= 0:
                continue
            exit_px = _fill(next_bar.o, -1, bps)
            pnl = cash_change(qty, entry, exit_px, fee)
            day_pnl += pnl
            used = True
            trades.append({
                "symbol": symbol, "session": today, "closed": nxt, "pnl": round(pnl, 4),
                "qty": qty, "notional": qty * (entry + exit_px),
                "cost": fee * 2.0 + abs(entry - today_bar.c) * qty + abs(next_bar.o - exit_px) * qty,
                "cash_delta": pnl, "skipped": False,
            })
        cash += day_pnl
        if used:
            held += 1
        curve.append({"date": today, "equity": round(cash, 2)})
    if sessions:
        curve.append({"date": sessions[-1], "equity": round(cash, 2)})
    return _finish(capital, sessions, curve, trades,
                   sum(t["cost"] for t in trades), sum(t["notional"] for t in trades),
                   held, 0, 0, 1.0, exposure_count=held)


def _run_open_close(spec, histories, names, sessions, capital, fractional, cost_mult, overlay,
                    etf_bps, stock_bps):
    symbol = spec.symbols[0] if spec.symbols else "SPY"
    hist = histories.get(symbol)
    if hist is None:
        return _not_run(spec, capital, sessions, "missing daily bars for SPY")
    trend_n = int(spec.param("trend") or 0)
    cash = float(capital)
    trades = []
    curve = []
    taken = []
    pdt_skips = 0
    held = 0
    order = {day: index for index, day in enumerate(sessions)}
    for today in sessions:
        rows = _rows_through(hist, today, False)
        closes = [bar.c for bar in rows]
        if trend_n and (len(closes) < trend_n or closes[-1] <= (sma(closes, trend_n) or 10**9)):
            curve.append({"date": today, "equity": round(cash, 2)})
            continue
        bar = hist.on(today)
        if bar is None:
            curve.append({"date": today, "equity": round(cash, 2)})
            continue
        if capital < PDT_CAPITAL and pdt_blocked(taken, order[today]):
            pdt_skips += 1
            curve.append({"date": today, "equity": round(cash, 2)})
            continue
        bps = _bps(symbol, etf_bps, stock_bps, cost_mult)
        fee = overlay * cost_mult
        entry = _fill(bar.o, 1, bps)
        qty = _shares(cash, entry, fractional, fee)
        if qty <= 0:
            curve.append({"date": today, "equity": round(cash, 2)})
            continue
        exit_px = _fill(bar.c, -1, bps)
        pnl = cash_change(qty, entry, exit_px, fee)
        cash += pnl
        taken.append(order[today])
        held += 1
        trades.append({
            "symbol": symbol, "session": today, "pnl": round(pnl, 4), "qty": qty,
            "notional": qty * (entry + exit_px),
            "cost": fee * 2.0 + abs(entry - bar.o) * qty + abs(bar.c - exit_px) * qty,
            "cash_delta": pnl, "skipped": False,
        })
        curve.append({"date": today, "equity": round(cash, 2)})
    return _finish(capital, sessions, curve, trades,
                   sum(t["cost"] for t in trades), sum(t["notional"] for t in trades),
                   held, pdt_skips, 0, 390.0, exposure_count=held)


def _finish(capital, sessions, curve, trades, cost_total, traded, hold_units, pdt_skips,
            cash_skips, unit, exposure_count=None):
    closed = [trade for trade in trades if trade.get("pnl") is not None and not trade.get("skipped")]
    metrics = summarise(capital, sessions[0] if sessions else "1970-01-01", curve, closed)
    years = 0.0
    if len(sessions) >= 2:
        years = (date.fromisoformat(sessions[-1]) - date.fromisoformat(sessions[0])).days / 365.25
    avg_equity = (sum(point["equity"] for point in curve) / len(curve)) if curve else float(capital)
    turnover = None
    if avg_equity and years > 0:
        turnover = (traded / 2.0) / avg_equity / years
    sessions_n = max(1, len(sessions))
    if exposure_count is None:
        exposure = hold_units / (sessions_n * unit) if unit else 0.0
    else:
        exposure = exposure_count / sessions_n
    status = "ok" if closed else "no_signal"
    return {
        "status": status,
        "reason": "" if closed else "no trade met the rule in this window",
        "capital": float(capital),
        "start": sessions[0] if sessions else None,
        "end": sessions[-1] if sessions else None,
        "sessions": len(sessions),
        "curve": curve,
        "trades": closed,
        "costs": {"total": round(cost_total, 2)},
        "traded_dollars": round(traded, 2),
        "turnover": turnover,
        "avg_exposure": exposure,
        "pdt_skips": pdt_skips,
        "cash_skips": cash_skips,
        "metrics": metrics,
        "label": "RESEARCH",
    }


def _not_run(spec, capital, sessions, reason):
    return {
        "status": "not_run", "reason": reason, "capital": float(capital),
        "start": sessions[0] if sessions else None, "end": sessions[-1] if sessions else None,
        "sessions": len(sessions), "curve": [], "trades": [], "costs": {"total": 0.0},
        "traded_dollars": 0.0, "turnover": None, "avg_exposure": 0.0, "pdt_skips": 0,
        "cash_skips": 0, "metrics": {
            "total_return": None, "annualised_return": None, "max_drawdown": None,
            "sharpe": None, "worst_month": None, "worst_month_return": None,
            "win_rate": None, "avg_trade_pnl": None, "trades": 0,
        },
        "label": "RESEARCH", "spec_id": spec.id,
    }


def _names_for(spec, bundle, sector):
    if sector:
        return [symbol for symbol in SECTOR_ETFS if symbol in bundle.daily]
    if spec.universe == "index":
        return [symbol for symbol in spec.symbols if symbol in bundle.daily or symbol in bundle.intra]
    return [symbol for symbol in bundle.liquid if symbol in bundle.daily or symbol in bundle.intra]


class Bundle:
    """Daily histories plus optional intraday bars. Both are research caches."""

    def __init__(self, daily, intra, timeframe, liquid):
        self.daily = daily
        self.intra = intra or {}
        self.timeframe = timeframe
        self.liquid = list(liquid)
        from sakibdesk.backtest.intraday import BAR_MINUTES
        self.bar_minutes = BAR_MINUTES.get(timeframe)


def execute(spec, bundle, sessions, capital, fractional=False, cost_mult=1.0,
            overlay=OVERLAY_DEFAULT, sector=False, etf_bps=ETF_BPS, stock_bps=STOCK_BPS):
    """Run one variant on one capital. Cold start. No journal."""
    if not sessions:
        return _not_run(spec, capital, sessions, "no sessions")
    names = _names_for(spec, bundle, sector)
    if spec.kind == "day" and spec.style != "open_close":
        if bundle.timeframe in (None, "1Day") or not bundle.intra:
            return _not_run(spec, capital, sessions, "day trades need intraday bars (default 5Min)")
        if not day_supported(spec.style, dict(spec.params), bundle.bar_minutes):
            return _not_run(spec, capital, sessions, "bar size is coarser than this rule")
        have = [symbol for symbol in names if symbol in bundle.intra]
        if not have:
            return _not_run(spec, capital, sessions, "none of the names have intraday bars")
        params = dict(spec.params)
        trips = []
        window = set(sessions)
        for symbol in have:
            symbol_trips = symbol_day_trips(
                spec.style, params, bundle.intra[symbol], bundle.bar_minutes, symbol)
            for trip in symbol_trips:
                if trip.session in window:
                    trips.append(trip)
        result = allocate_day(
            trips, sessions, capital, fractional, cost_mult, spec.day_trade, overlay,
            etf_bps, stock_bps)
        result["spec_id"] = spec.id
        return result
    if not names:
        return _not_run(spec, capital, sessions, "no daily bars for this universe")
    result = run_swing(
        spec, bundle.daily, names, sessions, capital, fractional, cost_mult, overlay,
        etf_bps, stock_bps)
    result["spec_id"] = spec.id
    return result


def _eligible(run):
    """A flat cash path cannot win. An open book that was invested can."""
    if run.get("status") != "ok":
        return False
    metrics = run.get("metrics") or {}
    invested = bool(run.get("trades")) or (run.get("avg_exposure") or 0.0) > 0.0
    return invested and metrics.get("sharpe") is not None


def _public(spec, run, spy_return):
    metrics = run.get("metrics") or {}
    total = metrics.get("total_return")
    if spec.id == "bh_spy" or run.get("status") != "ok" or total is None or spy_return is None:
        beat = None
    else:
        beat = bool(total > spy_return + 1e-12)
    return {
        "id": spec.id, "family": spec.family, "kind": spec.kind, "title": spec.title,
        "status": run.get("status"), "reason": run.get("reason") or "",
        "capital": run.get("capital"), "sharpe": metrics.get("sharpe"),
        "cagr": metrics.get("annualised_return"), "total_return": total,
        "max_drawdown": metrics.get("max_drawdown"),
        "worst_month": metrics.get("worst_month"),
        "worst_month_return": metrics.get("worst_month_return"),
        "trades": metrics.get("trades"), "win_rate": metrics.get("win_rate"),
        "avg_trade": metrics.get("avg_trade_pnl"), "turnover": run.get("turnover"),
        "costs": (run.get("costs") or {}).get("total"),
        "avg_exposure": run.get("avg_exposure"), "beat_spy": beat,
        "spy_return": spy_return, "pdt_skips": run.get("pdt_skips") or 0,
        "label": "RESEARCH",
    }


def _spy_return(bundle, sessions, capital, fractional, cost_mult, overlay):
    """Buy-and-hold SPY over the same sessions, with the same cost factor."""
    hist = bundle.daily.get("SPY")
    if hist is None or not sessions:
        return None
    first = None
    last = None
    for day in sessions:
        bar = hist.on(day)
        if bar is None:
            continue
        if first is None:
            first = bar
        last = bar
    if first is None or last is None:
        return None
    bps = _bps("SPY", ETF_BPS, STOCK_BPS, cost_mult)
    fee = overlay * cost_mult
    entry = _fill(first.o, 1, bps)
    qty = _shares(capital, entry, fractional, fee)
    if qty <= 0:
        return 0.0
    exit_px = _fill(last.c, -1, bps)
    end = capital + cash_change(qty, entry, exit_px, fee)
    return end / capital - 1.0


DETAIL_CAPITAL = 2000.0


def _sample(first, last, oos_start):
    """Mark a calendar period against the walk-forward split."""
    if not oos_start:
        return "full"
    if last < oos_start:
        return "in_sample"
    if first >= oos_start:
        return "out_of_sample"
    return "spans"


def calendar_returns(curve, start_equity, start_date, oos_start=None):
    """Month and year returns from a session equity curve.

    The baseline is ``start_equity`` before the first session. Each period's
    return is that period's ending equity divided by the previous period's
    ending equity, minus one. ``oos_start`` is the first out-of-sample
    session. A period that ends before it is in-sample, one that starts on
    or after it is out-of-sample, and one that contains it spans the split.
    """
    by_day = {}
    for point in curve or []:
        day = point.get("date")
        equity = point.get("equity")
        if not day or equity is None:
            continue
        by_day[day] = float(equity)
    days = sorted(by_day)

    def periods(key_fn):
        groups = {}
        for day in days:
            groups.setdefault(key_fn(day), []).append(day)
        prev = float(start_equity or 0.0)
        rows = []
        for key in sorted(groups):
            span = groups[key]
            first, last = span[0], span[-1]
            end = by_day[last]
            ret = (end / prev - 1.0) if prev else None
            rows.append({
                "period": key,
                "return": ret,
                "pnl": round(end - prev, 2),
                "start_equity": round(prev, 2),
                "end_equity": round(end, 2),
                "end_date": last,
                "sample": _sample(first, last, oos_start),
            })
            prev = end
        return rows

    months = periods(lambda day: day[:7])
    years = periods(lambda day: day[:4])
    monthly_equity = [
        {"date": row["end_date"], "equity": row["end_equity"], "sample": row["sample"]}
        for row in months
    ]
    return {"months": months, "years": years, "monthly_equity": monthly_equity,
            "start_date": start_date, "start_equity": round(float(start_equity or 0.0), 2)}


def trade_facts(trades):
    """Closed trades with an entry date, an exit date, a return, and P&L.

    The return is P&L divided by the entry cost of the shares, when that
    cost is known. A skipped order is omitted.
    """
    rows = []
    for trade in trades or []:
        if trade.get("skipped") or trade.get("pnl") is None:
            continue
        entry_date = trade.get("session")
        exit_date = trade.get("closed") or entry_date
        qty = trade.get("qty") or 0.0
        entry = trade.get("entry") or 0.0
        basis = qty * entry
        ret = (trade["pnl"] / basis) if basis else None
        rows.append({
            "symbol": trade.get("symbol") or "UNKNOWN",
            "entry_date": entry_date,
            "exit_date": exit_date,
            "return": ret,
            "pnl": round(float(trade["pnl"]), 2),
        })
    return rows


def symbol_contributions(trades):
    """Total closed-trade P&L by symbol, largest first, and the top-3 share.

    The share is that symbol's P&L divided by the sum of closed-trade P&L.
    The ratio is omitted when the sum is zero.
    """
    totals = {}
    for row in trade_facts(trades):
        totals[row["symbol"]] = totals.get(row["symbol"], 0.0) + row["pnl"]
    total = sum(totals.values())
    ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    rows = []
    for symbol, pnl in ordered:
        rows.append({
            "symbol": symbol,
            "pnl": round(pnl, 2),
            "share": (pnl / total) if total else None,
        })
    top3_pnl = sum(pnl for _symbol, pnl in ordered[:3])
    return {
        "by_symbol": rows,
        "total_pnl": round(total, 2),
        "top3": [symbol for symbol, _pnl in ordered[:3]],
        "top3_pnl": round(top3_pnl, 2),
        "top3_share": (top3_pnl / total) if total else None,
    }


def year_symbol_contributions(trades):
    """Closed-trade P&L by exit year and symbol."""
    totals = {}
    for row in trade_facts(trades):
        year = (row.get("exit_date") or "")[:4]
        key = (year, row["symbol"])
        totals[key] = totals.get(key, 0.0) + row["pnl"]
    rows = [
        {"year": year, "symbol": symbol, "pnl": round(pnl, 2)}
        for (year, symbol), pnl in totals.items()
    ]
    rows.sort(key=lambda item: (item["year"], -item["pnl"], item["symbol"]))
    return rows


def extreme_trades(trades, count=10):
    """The largest and smallest closed trades by P&L."""
    rows = trade_facts(trades)
    ordered = sorted(rows, key=lambda row: (row["pnl"], row["symbol"], row.get("entry_date") or ""))
    worst = ordered[:count]
    best = list(reversed(ordered[-count:]))
    return best, worst


def extreme_months(months, count=5):
    """Best and worst calendar months by the change in marked equity."""
    rows = [row for row in months or [] if row.get("pnl") is not None]
    ordered = sorted(rows, key=lambda row: (row["pnl"], row.get("period") or ""))
    worst = ordered[:count]
    best = list(reversed(ordered[-count:]))
    return best, worst


def spy_curve(bundle, sessions, capital, fractional, cost_mult, overlay):
    """Session equity of buy-and-hold SPY, with the same costs as the benchmark.

    The last point subtracts the exit fee so it matches ``_spy_return``.
    None when SPY has no bar in the window.
    """
    hist = bundle.daily.get("SPY")
    if hist is None or not sessions:
        return None
    marks = []
    for day in sessions:
        bar = hist.on(day)
        if bar is None:
            continue
        marks.append(bar)
    if not marks:
        return None
    bps = _bps("SPY", ETF_BPS, STOCK_BPS, cost_mult)
    fee = overlay * cost_mult
    entry = _fill(marks[0].o, 1, bps)
    qty = _shares(capital, entry, fractional, fee)
    if qty <= 0:
        return [{"date": bar.date, "equity": round(float(capital), 2)} for bar in marks]
    cash = float(capital) - qty * entry - fee
    curve = []
    last = len(marks) - 1
    for index, bar in enumerate(marks):
        if index == last:
            exit_px = _fill(bar.c, -1, bps)
            equity = cash + qty * exit_px - fee
        else:
            equity = cash + qty * bar.c
        curve.append({"date": bar.date, "equity": round(equity, 2)})
    return curve


def _timing_path(curve, capital, start_date, oos_start, status, total_return):
    packed = calendar_returns(curve, capital, start_date, oos_start)
    packed["capital"] = float(capital)
    packed["status"] = status
    packed["total_return"] = total_return
    return packed


def _contribution_path(run, capital, oos_start):
    trades = run.get("trades") or []
    symbols = symbol_contributions(trades)
    best, worst = extreme_trades(trades)
    timing = calendar_returns(run.get("curve"), capital, run.get("start"), oos_start)
    good, bad = extreme_months(timing["months"])
    return {
        "capital": float(capital),
        "status": run.get("status"),
        "by_symbol": symbols["by_symbol"],
        "total_pnl": symbols["total_pnl"],
        "top3": symbols["top3"],
        "top3_pnl": symbols["top3_pnl"],
        "top3_share": symbols["top3_share"],
        "by_year": year_symbol_contributions(trades),
        "best_trades": best,
        "worst_trades": worst,
        "best_months": good,
        "worst_months": bad,
    }


def _detail_capitals(anchor):
    capitals = [float(anchor)]
    if abs(float(anchor) - DETAIL_CAPITAL) > 1e-6:
        capitals.append(DETAIL_CAPITAL)
    return capitals


def run_short_report(bundle, cfg, specs, sessions, capitals, fractional=False,
                     overlay=None, walk_forward=True):
    """Walk-forward the requested short-term specs.

    Daily equity curves are not stored. The timing block keeps a month-end
    sample for each headline row and for SPY, on the full window, at the
    anchor capital and at 2,000.
    """
    if overlay is None:
        overlay = float(cfg.policy["costs"]["overlay_per_stock_transaction"])
    anchor = float(cfg.policy["capital"]["initial"])
    if anchor not in list(capitals):
        anchor = max(capitals)
    parts = split_sessions(sessions, IN_SAMPLE_FRACTION) if walk_forward and len(sessions) >= 2 else None
    memo = {}

    def once(spec, slice_sessions, capital, cost_mult=1.0, sector=False):
        key = (spec.id, slice_sessions[0], slice_sessions[-1], float(capital), cost_mult, sector,
               bool(fractional))
        if key not in memo:
            memo[key] = execute(
                spec, bundle, slice_sessions, capital, fractional, cost_mult, overlay, sector)
        return memo[key]

    in_sample = {}
    if parts:
        for spec in specs:
            in_sample[spec.id] = once(spec, parts[0], anchor)
    families = {}
    for spec in specs:
        families.setdefault(spec.family, []).append(spec)
    winners = {}
    selection = []
    for family, group in families.items():
        if not parts or len(group) == 1:
            winners[family] = group[0].id
            rows = []
            if parts:
                run = in_sample.get(group[0].id)
                metrics = (run or {}).get("metrics") or {}
                rows.append({
                    "id": group[0].id, "sharpe": metrics.get("sharpe"),
                    "annualised_return": metrics.get("annualised_return"),
                    "max_drawdown": metrics.get("max_drawdown"),
                    "eligible": _eligible(run) if run else False,
                })
            selection.append({"family": family, "chosen": group[0].id, "candidates": rows})
            continue
        rows = []
        for spec in group:
            run = in_sample.get(spec.id)
            metrics = (run or {}).get("metrics") or {}
            rows.append({
                "id": spec.id, "sharpe": metrics.get("sharpe"),
                "annualised_return": metrics.get("annualised_return"),
                "max_drawdown": metrics.get("max_drawdown"),
                "eligible": _eligible(run) if run else False,
            })
        chosen = select_winner(rows)
        winners[family] = chosen
        selection.append({"family": family, "chosen": chosen, "candidates": rows})

    def table(spec, slice_sessions):
        rows = []
        for capital in capitals:
            run = once(spec, slice_sessions, capital)
            spy = _spy_return(bundle, slice_sessions, capital, fractional, 1.0, overlay)
            rows.append(_public(spec, run, spy))
        return rows

    oos_sessions = parts[1] if parts else sessions
    headline = []
    appendix = []
    for spec in specs:
        chosen = winners.get(spec.family)
        block = table(spec, oos_sessions) if chosen == spec.id else [
            _public(spec, once(spec, oos_sessions, anchor),
                    _spy_return(bundle, oos_sessions, anchor, fractional, 1.0, overlay))]
        anchor_row = next((row for row in block if row["capital"] == anchor), block[-1])
        anchor_row = dict(anchor_row)
        anchor_row["by_capital"] = block
        if parts and spec.id in in_sample:
            anchor_row["in_sample_sharpe"] = (in_sample[spec.id].get("metrics") or {}).get("sharpe")
        anchor_row["verdict"] = _verdict(spec, anchor_row)
        if chosen == spec.id:
            headline.append(anchor_row)
        else:
            appendix.append(anchor_row)
    headline.sort(key=lambda row: (row.get("sharpe") is None, -(row.get("sharpe") or 0.0), row["id"]))

    sector_rows = []
    if parts:
        for spec in specs:
            if spec.kind != "swing":
                continue
            run = once(spec, parts[1], anchor, sector=True)
            spy = _spy_return(bundle, parts[1], anchor, fractional, 1.0, overlay)
            sector_rows.append(_public(spec, run, spy))
    else:
        for spec in specs:
            if spec.kind != "swing":
                continue
            run = once(spec, sessions, anchor, sector=True)
            spy = _spy_return(bundle, sessions, anchor, fractional, 1.0, overlay)
            sector_rows.append(_public(spec, run, spy))

    sensitivity = []
    for spec in specs:
        if winners.get(spec.family) != spec.id:
            continue
        for factor in COST_FACTORS:
            run = once(spec, oos_sessions, anchor, cost_mult=factor)
            row = _public(spec, run, _spy_return(bundle, oos_sessions, anchor, fractional, factor, overlay))
            row["cost_mult"] = factor
            sensitivity.append(row)

    counts = grid_counts()
    oos_start = parts[1][0] if parts else None
    detail_caps = _detail_capitals(anchor)
    timing = []
    for row in headline:
        spec = BY_ID.get(row["id"])
        if spec is None:
            continue
        paths = []
        for capital in detail_caps:
            run = once(spec, sessions, capital)
            paths.append(_timing_path(
                run.get("curve"), capital, sessions[0] if sessions else None, oos_start,
                run.get("status"), (run.get("metrics") or {}).get("total_return")))
        timing.append({"id": row["id"], "title": row.get("title"), "paths": paths})
    spy_paths = []
    for capital in detail_caps:
        curve = spy_curve(bundle, sessions, capital, fractional, 1.0, overlay)
        spy_paths.append(_timing_path(
            curve, capital, sessions[0] if sessions else None, oos_start,
            "ok" if curve else "not_run",
            _spy_return(bundle, sessions, capital, fractional, 1.0, overlay)))
    timing.append({"id": "spy", "title": "Buy and hold SPY", "paths": spy_paths})
    contributions = []
    for row in headline[:5]:
        spec = BY_ID.get(row["id"])
        if spec is None:
            continue
        paths = []
        for capital in detail_caps:
            run = once(spec, sessions, capital)
            paths.append(_contribution_path(run, capital, oos_start))
        contributions.append({"id": row["id"], "title": row.get("title"), "paths": paths})
    return {
        "label": "RESEARCH",
        "config_hash": cfg.config_hash,
        "strategy_version": cfg.strategy_version,
        "timeframe": bundle.timeframe,
        "start": sessions[0],
        "end": sessions[-1],
        "anchor_capital": anchor,
        "fractional": bool(fractional),
        "variants": counts[0],
        "families": counts[1],
        "swing_variants": counts[2],
        "variants_tried": len(specs),
        "selection_rule": (
            f"Chronological {IN_SAMPLE_FRACTION:.0%} / {1 - IN_SAMPLE_FRACTION:.0%} split. "
            "Each slice starts flat. A family is reduced to one headline row by the "
            "highest in-sample Sharpe at the anchor capital. Ties break to higher CAGR, "
            "then lower max drawdown, then the id. A variant with no closed trade or no "
            "Sharpe is not eligible. Out-of-sample numbers are the headline. The sector-ETF "
            "rows are not used for selection."
        ),
        "selection": selection,
        "walk_forward": None if not parts else {
            "in_sample_start": parts[0][0], "in_sample_end": parts[0][-1],
            "out_of_sample_start": parts[1][0], "out_of_sample_end": parts[1][-1],
        },
        "ranked_oos": headline,
        "timing": timing,
        "contributions": contributions,
        "appendix": appendix,
        "sector": sector_rows,
        "cost_sensitivity": sensitivity,
        "rules": [{"id": spec.id, "family": spec.family, "title": spec.title, "rules": spec.rules}
                  for spec in specs],
        "pdt_note": PDT_NOTE,
        "fill_note": FILL_NOTE,
        "etf_bps": ETF_BPS,
        "stock_bps": STOCK_BPS,
        "no_selection": [family for family, chosen in winners.items() if chosen is None],
    }


def _verdict(spec, row):
    if row.get("status") == "not_run":
        return f"{spec.title}: not run ({row.get('reason') or 'no bars'})."
    if row.get("status") == "no_signal":
        return f"{spec.title}: the rule produced no closed trade in this window."
    beat = row.get("beat_spy")
    if beat is None:
        beat_txt = "Beat SPY: n/a."
    elif beat:
        beat_txt = "Beat SPY out of sample: yes."
    else:
        beat_txt = "Beat SPY out of sample: no."
    return (
        f"{spec.title} (`{spec.id}`), RESEARCH. {beat_txt} "
        f"CAGR {pct(row.get('cagr'))}, total return {pct(row.get('total_return'))}, "
        f"max drawdown {pct(row.get('max_drawdown'))}, Sharpe {num(row.get('sharpe'))}, "
        f"worst month {row.get('worst_month') or 'n/a'} {pct(row.get('worst_month_return'))}. "
        f"Trades {row.get('trades')}, win rate {pct(row.get('win_rate'))}, "
        f"average trade {money(row.get('avg_trade'))}, turnover {pct(row.get('turnover'))}, "
        f"costs {money(row.get('costs'))}, exposure {pct(row.get('avg_exposure'))}, "
        f"PDT skips {row.get('pdt_skips')}. {spec.rules}"
    )


def _fmt_month(row):
    sample = row.get("sample") or "full"
    return (
        f"{row.get('period')} {money(row.get('pnl'))} ({pct(row.get('return'))}, {sample})"
    )


def _fmt_trade(row):
    return (
        f"| {row.get('symbol')} | {row.get('entry_date')} | {row.get('exit_date')} | "
        f"{pct(row.get('return'))} | {money(row.get('pnl'))} |"
    )


def _where_section(report):
    """Full-window calendar returns and the names that produced the P&L."""
    lines = ["## Where the money came from", ""]
    lines.append(
        "Calendar returns use the full requested window and one cold start, "
        "at the anchor capital and at 2,000. A period is in-sample when it "
        "ends before the out-of-sample start, out-of-sample when it starts on "
        "or after that date, and spans when the split falls inside it. The "
        "ranked table above stays out of sample. Month P&L is the change in "
        "marked equity. Symbol P&L is closed trades, so the two totals can "
        "differ by a fee or an open mark.")
    lines.append("")
    lines.append("### Calendar years")
    lines.append("")
    for block in report.get("timing") or []:
        lines.append(f"#### {block.get('title')} (`{block.get('id')}`)")
        lines.append("")
        for path in block.get("paths") or []:
            lines.append(f"Capital {money(path.get('capital'))}.")
            lines.append("")
            lines.append("| Year | Return | P&L | Sample |")
            lines.append("| --- | --- | --- | --- |")
            years = path.get("years") or []
            if not years:
                lines.append("| n/a | n/a | n/a | n/a |")
            for row in years:
                lines.append(
                    f"| {row.get('period')} | {pct(row.get('return'))} | "
                    f"{money(row.get('pnl'))} | {row.get('sample')} |")
            lines.append("")
    lines.append("### Top rows")
    lines.append("")
    if not report.get("contributions"):
        lines.append("No headline row produced a contribution table.")
        lines.append("")
        return lines
    for block in report["contributions"]:
        lines.append(f"#### {block.get('title')} (`{block.get('id')}`)")
        lines.append("")
        for path in block.get("paths") or []:
            lines.append(f"Capital {money(path.get('capital'))}.")
            lines.append("")
            best = ", ".join(_fmt_month(row) for row in path.get("best_months") or []) or "n/a"
            worst = ", ".join(_fmt_month(row) for row in path.get("worst_months") or []) or "n/a"
            names = ", ".join(path.get("top3") or []) or "n/a"
            lines.append(f"Best months: {best}.")
            lines.append("")
            lines.append(f"Worst months: {worst}.")
            lines.append("")
            lines.append(
                f"Top 3 symbols ({names}) are {pct(path.get('top3_share'))} of "
                f"closed-trade P&L ({money(path.get('top3_pnl'))} of "
                f"{money(path.get('total_pnl'))}).")
            lines.append("")
            lines.append("| Symbol | P&L | Share |")
            lines.append("| --- | --- | --- |")
            symbols = path.get("by_symbol") or []
            if not symbols:
                lines.append("| n/a | n/a | n/a |")
            for row in symbols:
                lines.append(
                    f"| {row.get('symbol')} | {money(row.get('pnl'))} | {pct(row.get('share'))} |")
            lines.append("")
            lines.append("| Year | Symbol | P&L |")
            lines.append("| --- | --- | --- |")
            by_year = path.get("by_year") or []
            if not by_year:
                lines.append("| n/a | n/a | n/a |")
            for row in by_year:
                lines.append(
                    f"| {row.get('year')} | {row.get('symbol')} | {money(row.get('pnl'))} |")
            lines.append("")
            lines.append("Top trades:")
            lines.append("")
            lines.append("| Symbol | Entry | Exit | Return | P&L |")
            lines.append("| --- | --- | --- | --- | --- |")
            best_trades = path.get("best_trades") or []
            if not best_trades:
                lines.append("| n/a | n/a | n/a | n/a | n/a |")
            for row in best_trades:
                lines.append(_fmt_trade(row))
            lines.append("")
            lines.append("Bottom trades:")
            lines.append("")
            lines.append("| Symbol | Entry | Exit | Return | P&L |")
            lines.append("| --- | --- | --- | --- | --- |")
            worst_trades = path.get("worst_trades") or []
            if not worst_trades:
                lines.append("| n/a | n/a | n/a | n/a | n/a |")
            for row in worst_trades:
                lines.append(_fmt_trade(row))
            lines.append("")
    return lines


def render_short(report):
    """Markdown report. The ranked table is out of sample when a split exists."""
    lines = ["# RESEARCH short-term comparison", ""]
    lines.append(
        "These rules are RESEARCH. They are not the live strategy. "
        f"Config hash `{report['config_hash']}` was not changed. policy.json and "
        "watchlist.json were not modified. This file is not the paper journal and "
        "it is not the paper performance series. The book is long-only and does not "
        "submit orders.")
    lines.append("")
    when = "out of sample" if report.get("walk_forward") else "full sample"
    lines.append(
        f"Timeframe `{report.get('timeframe')}`. Window {report['start']} to {report['end']}. "
        f"The ranked table is {when} at the anchor capital {money(report['anchor_capital'])}. "
        f"Fractional shares: {report['fractional']}.")
    lines.append("")
    lines.append(
        f"Pre-declared variants: {report['variants']}. Families: {report['families']}. "
        f"Tried in this run: {report['variants_tried']}. "
        f"Swing variants also run on the sector ETFs ({report['swing_variants']} of the full grid).")
    lines.append("")
    lines.append(report["selection_rule"])
    lines.append("")
    if report.get("walk_forward"):
        walk = report["walk_forward"]
        lines.append(
            f"In sample {walk['in_sample_start']} to {walk['in_sample_end']}. "
            f"Out of sample {walk['out_of_sample_start']} to {walk['out_of_sample_end']}.")
        lines.append("")
    lines.append("## Ranked table")
    lines.append("")
    lines.extend(_table(report["ranked_oos"]))
    lines.append("### Total return by starting capital")
    lines.append("")
    lines.extend(_capital_grid(report["ranked_oos"]))
    lines.extend(_where_section(report))
    lines.append("## Verdicts")
    lines.append("")
    for row in report["ranked_oos"]:
        lines.append(row.get("verdict") or "")
        lines.append("")
    lines.append("## Costs")
    lines.append("")
    lines.append(report["fill_note"])
    lines.append("")
    lines.append("| Id | 0x | 1x | 2x |")
    lines.append("| --- | --- | --- | --- |")
    by_id = {}
    for row in report.get("cost_sensitivity") or []:
        by_id.setdefault(row["id"], {})[row.get("cost_mult")] = row.get("total_return")
    for spec_id, factors in by_id.items():
        lines.append(
            f"| {spec_id} | {pct(factors.get(0.0))} | {pct(factors.get(1.0))} | "
            f"{pct(factors.get(2.0))} |")
    lines.append("")
    lines.append("## Pattern-day-trader limit")
    lines.append("")
    lines.append(report["pdt_note"])
    lines.append("")
    lines.append("## Sector-ETF check")
    lines.append("")
    lines.append(
        "The same swing rules on XLK, XLF, XLE, XLV, XLI, XLY, XLP, XLU, and XLB. "
        "Not used to choose the headline. A watchlist winner that beats SPY while "
        "the sector row does not is flattered by the names on today's list.")
    lines.append("")
    if not report.get("sector"):
        lines.append("No swing variant was in this run.")
        lines.append("")
    else:
        lines.extend(_table(report["sector"]))
    lines.append("## Appendix")
    lines.append("")
    lines.append("Tried, and not the in-sample winner.")
    lines.append("")
    if report.get("appendix"):
        lines.extend(_table(report["appendix"]))
    else:
        lines.append("Every variant in this run is a headline row.")
        lines.append("")
    lines.append("## Rules")
    lines.append("")
    for rule in report.get("rules") or []:
        lines.append(f"### {rule['title']} (`{rule['id']}`)")
        lines.append("")
        lines.append(rule["rules"])
        lines.append("")
    lines.append(
        "This is not a forecast and it is not financial advice. "
        "A research result is not a live result.")
    lines.append("")
    return "\n".join(lines)


def _table(rows):
    lines = [
        "| Id | Sharpe | CAGR | Max DD | Worst month | Trades | Win rate | Avg trade | "
        "Turnover | Costs | Exposure | Beat SPY | PDT skips |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        worst = row.get("worst_month") or "n/a"
        if row.get("worst_month_return") is not None:
            worst = f"{worst} {pct(row['worst_month_return'])}"
        beat = row.get("beat_spy")
        beat_txt = "n/a" if beat is None else ("yes" if beat else "no")
        lines.append(
            f"| {row.get('id')} | {num(row.get('sharpe'))} | {pct(row.get('cagr'))} | "
            f"{pct(row.get('max_drawdown'))} | {worst} | {row.get('trades')} | "
            f"{pct(row.get('win_rate'))} | {money(row.get('avg_trade'))} | "
            f"{pct(row.get('turnover'))} | {money(row.get('costs'))} | "
            f"{pct(row.get('avg_exposure'))} | {beat_txt} | {row.get('pdt_skips')} |")
    lines.append("")
    return lines


def _capital_grid(rows):
    capitals = []
    for row in rows:
        for item in row.get("by_capital") or []:
            if item.get("capital") not in capitals:
                capitals.append(item.get("capital"))
    if not capitals:
        return ["No capital grid.", ""]
    lines = [
        "| Id | " + " | ".join(money(item) for item in capitals) + " |",
        "| --- | " + " | ".join("---" for _ in capitals) + " |",
    ]
    for row in rows:
        by = {item.get("capital"): item for item in row.get("by_capital") or []}
        cells = [str(row.get("id"))]
        for capital in capitals:
            item = by.get(capital)
            cells.append(pct(None if item is None else item.get("total_return")))
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    return lines


def write_short_report(directory, report):
    """Write the two short-term report files and nothing else."""
    import os
    os.makedirs(directory, exist_ok=True)
    json_path = os.path.join(directory, JSON_NAME)
    md_path = os.path.join(directory, MD_NAME)
    with open(json_path, "w", encoding="utf-8") as handle:
        handle.write(dump_json(report))
        handle.write("\n")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_short(report))
    return json_path, md_path
