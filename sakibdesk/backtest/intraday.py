"""Intraday bar cache for RESEARCH short-term backtests.

Files live under ``cache_dir/intraday/<timeframe>/<symbol>.csv``. The paper
journal is not opened. Credentials, when a fetch is asked for, are the main
profile's key id and secret from the secrets store. No trading client is
constructed and the account id is not read.

5Min is the default short-term timeframe. One-minute bars over several years
are about five times as many pages.
"""

import csv
import os
import re
from datetime import datetime, timedelta, timezone

from sakibdesk.backtest.data import CredentialsMissing
from sakibdesk.calendar_util import NY
from sakibdesk.stock import parse_rfc3339

_SYMBOL = re.compile(r"^[A-Z][A-Z0-9.]{0,9}$")
TIMEFRAMES = ("1Min", "5Min", "15Min", "1Hour", "1Day")
BAR_MINUTES = {"1Min": 1, "5Min": 5, "15Min": 15, "1Hour": 60, "1Day": 390}
# A short pause between Alpaca pages. The data host also retries HTTP 429.
DEFAULT_PACE_SECONDS = 0.35
COLUMNS = ("timestamp", "open", "high", "low", "close", "volume")
# Regular session, America/New_York, 09:30 inclusive through 16:00 exclusive.
_OPEN = 9 * 60 + 30
_CLOSE = 16 * 60


class IntraBar:
    """One regular-session bar. ``minute`` is minutes after 09:30."""

    __slots__ = ("ts", "session", "minute", "o", "h", "l", "c", "v")

    def __init__(self, ts, session, minute, o, h, l, c, v):
        self.ts = ts
        self.session = session
        self.minute = int(minute)
        self.o = float(o)
        self.h = float(h)
        self.l = float(l)
        self.c = float(c)
        self.v = float(v)


def canonical_timeframe(text):
    """Return the Alpaca timeframe token, or raise ValueError."""
    key = str(text or "").strip()
    folded = {"1min": "1Min", "5min": "5Min", "15min": "15Min", "1hour": "1Hour",
              "1day": "1Day", "1h": "1Hour", "1d": "1Day"}
    found = folded.get(key.lower(), key)
    if found not in TIMEFRAMES:
        raise ValueError("timeframe must be 1Min, 5Min, 15Min, 1Hour, or 1Day")
    return found


def _check_symbol(symbol):
    if not _SYMBOL.match(symbol or ""):
        raise ValueError("symbol must be a ticker, not a path")
    return symbol


def intraday_dir(cache_dir, timeframe):
    return os.path.join(cache_dir, "intraday", canonical_timeframe(timeframe))


def intraday_path(cache_dir, timeframe, symbol):
    return os.path.join(intraday_dir(cache_dir, timeframe), _check_symbol(symbol) + ".csv")


def _stamp(text):
    dt = parse_rfc3339(str(text))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _session_minute(dt):
    local = dt.astimezone(NY)
    minute_of_day = local.hour * 60 + local.minute
    if minute_of_day < _OPEN or minute_of_day >= _CLOSE:
        return None
    return local.date().isoformat(), minute_of_day - _OPEN


def bar_from_alpaca(row, bar_minutes):
    """Return an IntraBar, or None when the row is outside the regular session."""
    if not isinstance(row, dict) or "t" not in row:
        return None
    try:
        dt = _stamp(row["t"])
        placed = _session_minute(dt)
        o = float(row.get("o"))
        h = float(row.get("h"))
        l = float(row.get("l"))
        c = float(row.get("c"))
        v = float(row.get("v") or 0)
    except (TypeError, ValueError):
        return None
    if placed is None or min(o, h, l, c) <= 0:
        return None
    session, minute = placed
    # A bar that would finish after 16:00 is the close auction bucket. Drop it
    # so the last stored bar is still inside the regular session.
    if minute + bar_minutes > (_CLOSE - _OPEN):
        return None
    h = max(h, o, c)
    l = min(l, o, c)
    ts = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return IntraBar(ts, session, minute, o, h, l, c, v)


def load_intraday_csv(path, bar_minutes):
    """Load one cache file. A missing file is an empty list."""
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            bar = bar_from_alpaca({
                "t": row.get("timestamp"),
                "o": row.get("open"),
                "h": row.get("high"),
                "l": row.get("low"),
                "c": row.get("close"),
                "v": row.get("volume") or 0,
            }, bar_minutes)
            if bar is not None:
                out.append(bar)
    return _dedupe(out)


def _dedupe(bars):
    by_ts = {}
    for bar in bars:
        by_ts[bar.ts] = bar
    return [by_ts[key] for key in sorted(by_ts)]


def write_intraday_csv(path, bars):
    """Write a cache file. Creates parent directories. Does not write secrets."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    ordered = _dedupe(bars)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for bar in ordered:
            writer.writerow([bar.ts, bar.o, bar.h, bar.l, bar.c, int(bar.v)])
    return ordered


def load_intraday(cache_dir, timeframe, symbols):
    """Return ({symbol: [IntraBar]}, [symbols with no rows])."""
    timeframe = canonical_timeframe(timeframe)
    minutes = BAR_MINUTES[timeframe]
    found, missing = {}, []
    for symbol in symbols:
        bars = load_intraday_csv(intraday_path(cache_dir, timeframe, symbol), minutes)
        if not bars:
            missing.append(symbol)
            continue
        found[symbol] = bars
    return found, missing


def _rfc3339(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resume_start(bars, bar_minutes, default_start):
    """Timestamp to request next. One bar after the last cached bar."""
    if not bars:
        return default_start if "T" in str(default_start) else str(default_start) + "T00:00:00Z"
    last = _stamp(bars[-1].ts) + timedelta(minutes=bar_minutes)
    return _rfc3339(last)


def end_bound(end_date):
    """Exclusive end just after the US session on ``end_date``."""
    day = datetime.fromisoformat(str(end_date)[:10]) + timedelta(days=1)
    return day.strftime("%Y-%m-%dT00:00:00Z")


def fetch_intraday(client, symbols, start, end, cache_dir, timeframe, pace=DEFAULT_PACE_SECONDS,
                   sleep=None):
    """Fetch and merge one timeframe into the CSV cache.

    ``client.stock_bars`` is the read-only bars call. Existing rows are kept.
    A symbol whose cache already runs through ``end`` is not requested again.
    Returns ({symbol: number of rows now stored}, [symbols that are still empty]).
    """
    timeframe = canonical_timeframe(timeframe)
    if timeframe == "1Day":
        raise ValueError("daily bars use the split/raw/total cache, not the intraday folder")
    minutes = BAR_MINUTES[timeframe]
    bound = end_bound(end)
    written, empty = {}, []
    pause = sleep if sleep is not None else __import__("time").sleep
    for symbol in symbols:
        symbol = _check_symbol(symbol)
        path = intraday_path(cache_dir, timeframe, symbol)
        existing = load_intraday_csv(path, minutes)
        start_at = resume_start(existing, minutes, start)
        if start_at >= bound:
            if existing:
                written[symbol] = len(existing)
            else:
                empty.append(symbol)
            continue
        try:
            payload = client.stock_bars(
                [symbol], start_at, end=bound, timeframe=timeframe, adjustment="split",
                pace=pace, sleep=pause)
        except TypeError:
            payload = client.stock_bars([symbol], start_at, end=bound, timeframe=timeframe)
        rows = (payload or {}).get(symbol) or []
        fresh = []
        for row in rows:
            bar = bar_from_alpaca(row, minutes)
            if bar is not None and bar.session <= str(end)[:10]:
                fresh.append(bar)
        merged = write_intraday_csv(path, existing + fresh) if (existing or fresh) else []
        if not merged:
            empty.append(symbol)
            continue
        written[symbol] = len(merged)
    return written, empty


def fetch_intraday_cached(root, symbols, start, end, cache_dir, timeframe, pace=DEFAULT_PACE_SECONDS):
    """Build the read-only market-data client from the main secrets and fetch.

    The key id and secret are the main profile names from secrets_store. They
    are not printed and they are not written into the cache. A missing key
    raises CredentialsMissing before any request.
    """
    from sakibdesk.alpaca import MarketData
    from sakibdesk.config import Config
    from sakibdesk.secrets_store import alpaca_keys, get, redact

    symbols = [_check_symbol(s) for s in symbols]
    cfg = Config(root)
    key_name, secret_name, _expected = alpaca_keys("main")
    key_id = get(key_name, root)
    secret = get(secret_name, root)
    if not key_id or not secret:
        raise CredentialsMissing(
            f"{key_name} and {secret_name} are required to fetch bars. "
            "They are read from the secrets store only.")
    client = MarketData(key_id, secret, cfg.feeds["stock_feed"], cfg.feeds["option_feed"])
    try:
        return fetch_intraday(client, symbols, start, end, cache_dir, timeframe, pace=pace)
    except Exception as exc:
        raise RuntimeError(redact(str(exc))) from None
    finally:
        del key_id, secret
