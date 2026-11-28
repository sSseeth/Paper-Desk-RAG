"""Alpaca REST clients (official v2 trading API on the paper host, market data v2 / v1beta1 options).
Field names checked against docs.alpaca.markets on 2026-10-30 (see README).

Safety by construction:
- PaperReader has only GET methods. PaperWriter (subclass) adds submit/cancel and is only constructed in
  AUTO_PAPER/flatten. DRY_RUN never builds a PaperWriter, so it cannot submit.
- Host is the module constant PAPER_TRADING_HOST; redirects are refused (allow_redirects=False, 3xx = error).
"""
import time
from urllib.parse import urlparse
import requests
from .config import PAPER_TRADING_HOST, DATA_HOST


# Filter values accepted by GET /v2/account/activities (`activity_types`).
# Source: ActivityTypeFilter at
# https://docs.alpaca.markets/reference/getaccountactivities
# checked 2026-11-18. OPXRC is not in this set. Option exercise is OPEXC.
# TRANS and MISC are filter aliases, not stored activity types. The main
# wheel reconcile calls PaperReader.activities with DEFAULT_ACTIVITY_TYPES,
# so an unknown code fails that run as well as the mechanics suites.
ACTIVITY_TYPE_ALLOWLIST = frozenset({
    "ACATC", "ACATS", "ALLOC", "CFEE", "CGD", "CIL", "CSD", "CSR", "CSW",
    "DIV", "DIVCGL", "DIVCGS", "DIVFEE", "DIVFT", "DIVNRA", "DIVROC", "DIVTW",
    "DIVTXEX", "DIVWH", "DVF", "ECEXP", "EXTRD", "FEE", "FIMAT", "FXCNV",
    "FXTRD", "INT", "INTNRA", "INTTW", "INVPNL", "JNL", "JNLC", "JNLS", "MA",
    "MEM", "NC", "OCT", "OPASN", "OPCA", "OPCSH", "OPEXC", "OPEXP", "OPTRD",
    "PTC", "PTR", "REO", "REORG", "SC", "SPIN", "SPLIT", "SUB", "SWP", "TRD",
    "VOF", "WH", "FOPT", "FILL", "MISC", "TRANS",
})

# Assignment, expiry, exercise, option trades, and fills. Exercise is OPEXC.
DEFAULT_ACTIVITY_TYPES = ("OPASN", "OPEXP", "OPEXC", "OPTRD", "FILL")


class BrokerError(Exception):
    pass


class UncertainResponse(BrokerError):
    """Timeout / connection loss / 5xx after a write: outcome unknown, never treat as failure."""


class FeedNotEntitled(BrokerError):
    pass


class _Http:
    def __init__(self, host, key_id, secret, session=None, sleep=time.sleep, max_retries=5):
        if urlparse(host).scheme != "https":
            raise BrokerError("https only")
        self.host, self.sleep, self.max_retries = host, sleep, max_retries
        self.s = session or requests.Session()
        self.s.headers.update({"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret})
        self.s.max_redirects = 0

    def _req(self, method, path, params=None, json=None, write=False):
        url = self.host + path
        backoff = 1.0
        for attempt in range(self.max_retries):
            try:
                r = self.s.request(method, url, params=params, json=json, timeout=15, allow_redirects=False)
            except (requests.Timeout, requests.ConnectionError) as e:
                if write:
                    raise UncertainResponse(f"{method} {path}: {type(e).__name__}")
                self.sleep(backoff); backoff *= 2; continue
            if 300 <= r.status_code < 400:
                raise BrokerError(f"redirect refused ({r.status_code}) from {path}")
            final = urlparse(getattr(r, "url", url) or url)
            if f"{final.scheme}://{final.netloc}" != self.host:
                raise BrokerError("response host mismatch")
            if r.status_code == 429:
                wait = r.headers.get("Retry-After")
                reset = r.headers.get("X-RateLimit-Reset")
                delay = float(wait) if wait else (max(0.0, float(reset) - time.time()) if reset else backoff)
                self.sleep(min(delay, 60)); backoff *= 2; continue
            if r.status_code >= 500:
                if write:
                    raise UncertainResponse(f"{method} {path}: HTTP {r.status_code}")
                self.sleep(backoff); backoff *= 2; continue
            if r.status_code == 404:
                return None
            if r.status_code in (401, 403) and "subscription" in (r.text or "").lower():
                raise FeedNotEntitled(f"{path}: feed not entitled")
            if r.status_code >= 400:
                raise BrokerError(f"{method} {path}: HTTP {r.status_code} {r.text[:200]}")
            return r.json() if r.content else {}
        raise BrokerError(f"{method} {path}: retries exhausted (rate limit/outage)")


class PaperReader:
    def __init__(self, key_id, secret, session=None, sleep=time.sleep):
        self.http = _Http(PAPER_TRADING_HOST, key_id, secret, session, sleep)

    def account(self):
        return self.http._req("GET", "/v2/account")

    def positions(self):
        return self.http._req("GET", "/v2/positions") or []

    def clock(self):
        return self.http._req("GET", "/v2/clock")

    def calendar(self, start, end):
        return self.http._req("GET", "/v2/calendar", {"start": start, "end": end}) or []

    def asset(self, symbol):
        return self.http._req("GET", f"/v2/assets/{symbol}")

    def order(self, order_id):
        return self.http._req("GET", f"/v2/orders/{order_id}", {"nested": "true"})

    def order_by_client_id(self, cid):
        # nested=true is required. Without it the bracket/OCO `legs` array is null.
        return self.http._req("GET", "/v2/orders:by_client_order_id",
                              {"client_order_id": cid, "nested": "true"})

    def orders(self, status="open"):
        """Paginate backwards by submitted time using `until` (max 500 per page)."""
        out, until = [], None
        while True:
            p = {"status": status, "limit": 500, "nested": "true", "direction": "desc"}
            if until:
                p["until"] = until
            page = self.http._req("GET", "/v2/orders", p) or []
            new = [o for o in page if o["id"] not in {x["id"] for x in out}]
            out += new
            if len(page) < 500 or not new:
                return out
            until = page[-1]["submitted_at"]

    def option_contracts(self, underlying, exp_gte, exp_lte, typ, strike_lte=None, strike_gte=None):
        """Active contracts in the expiry window.

        The route defaults to limit 100 and to expirations before the next
        weekend, and it pages with `next_page_token`. Both dates, `type`, and
        `status=active` are always sent. Optional strike bounds keep a later
        page from being the only place a low or near strike appears.
        """
        out, tok, seen = [], None, set()
        while True:
            p = {"underlying_symbols": underlying, "expiration_date_gte": exp_gte,
                 "expiration_date_lte": exp_lte, "type": typ, "status": "active", "limit": 1000}
            if strike_lte is not None:
                p["strike_price_lte"] = strike_lte
            if strike_gte is not None:
                p["strike_price_gte"] = strike_gte
            if tok:
                p["page_token"] = tok
            r = self.http._req("GET", "/v2/options/contracts", p) or {}
            out += r.get("option_contracts") or []
            nxt = r.get("next_page_token") or r.get("page_token")
            if not nxt or nxt == tok or nxt in seen:
                return out
            seen.add(nxt)
            tok = nxt

    def activities(self, types=DEFAULT_ACTIVITY_TYPES, after=None):
        """Non-trade and fill activity, filtered to documented types.

        An unknown `activity_types` value makes the broker return HTTP 422
        (`invalid activity type`). The check is local so a typo never becomes
        that request. The default set is what wheel reconcile asks for.
        """
        chosen = tuple(types)
        unknown = [name for name in chosen if name not in ACTIVITY_TYPE_ALLOWLIST]
        if unknown:
            raise BrokerError(
                "activity type not in the documented Alpaca allowlist: " + ",".join(unknown))
        out, tok = [], None
        while True:
            p = {"activity_types": ",".join(chosen), "direction": "asc", "page_size": 100}
            if after:
                p["after"] = after
            if tok:
                p["page_token"] = tok
            page = self.http._req("GET", "/v2/account/activities", p) or []
            out += page
            if len(page) < 100:
                return out
            tok = page[-1]["id"]


class PaperWriter(PaperReader):
    def submit(self, body):
        if "client_order_id" not in body:
            raise BrokerError("client_order_id required")
        return self.http._req("POST", "/v2/orders", json=body, write=True)

    def cancel(self, order_id):
        return self.http._req("DELETE", f"/v2/orders/{order_id}", write=True)


class MarketData:
    """Feed is fixed by the explicit profile. A missing entitlement raises; no fallback to another feed."""
    def __init__(self, key_id, secret, stock_feed, option_feed, session=None, sleep=time.sleep):
        self.http = _Http(DATA_HOST, key_id, secret, session, sleep)
        self.stock_feed, self.option_feed = stock_feed, option_feed

    def daily_bars(self, symbols, start, adjustment="split"):
        """Daily bars. `adjustment` defaults to split, which is what the live books use.

        The backtest also asks for `raw` (option strikes) and `all` (dividends).
        Callers that omit `adjustment` still receive split-adjusted bars.
        """
        if adjustment not in ("raw", "split", "dividend", "all"):
            raise ValueError("adjustment must be raw, split, dividend, or all")
        out, tok = {}, None
        while True:
            p = {"symbols": ",".join(symbols), "timeframe": "1Day", "adjustment": adjustment,
                 "feed": self.stock_feed, "start": start, "limit": 10000, "sort": "asc"}
            if tok:
                p["page_token"] = tok
            r = self.http._req("GET", "/v2/stocks/bars", p) or {}
            for s, bars in (r.get("bars") or {}).items():
                out.setdefault(s, []).extend(bars)
            tok = r.get("next_page_token")
            if not tok:
                return out

    def stock_bars(self, symbols, start, end=None, timeframe="5Min", adjustment="split",
                   pace=0.0, sleep=time.sleep):
        """Read-only historical bars for one timeframe.

        `daily_bars` stays split-adjusted daily bars for the live books. This
        method is the backtest fetch for 1Min, 5Min, 15Min, 1Hour, and 1Day.
        `pace` seconds are slept between pages so a long fetch stays under the
        data host's rate limit. 429 responses are still retried by the HTTP
        client. No trading route is called.
        """
        allowed = ("1Min", "5Min", "15Min", "1Hour", "1Day")
        if timeframe not in allowed:
            raise ValueError("timeframe must be " + ", ".join(allowed))
        if adjustment not in ("raw", "split", "dividend", "all"):
            raise ValueError("adjustment must be raw, split, dividend, or all")
        out, tok, seen = {}, None, set()
        while True:
            p = {"symbols": ",".join(symbols), "timeframe": timeframe, "adjustment": adjustment,
                 "feed": self.stock_feed, "start": start, "limit": 10000, "sort": "asc"}
            if end:
                p["end"] = end
            if tok:
                p["page_token"] = tok
                if pace:
                    sleep(pace)
            r = self.http._req("GET", "/v2/stocks/bars", p) or {}
            for s, bars in (r.get("bars") or {}).items():
                out.setdefault(s, []).extend(bars)
            tok = r.get("next_page_token")
            if not tok or tok in seen:
                return out
            seen.add(tok)

    def latest_quotes(self, symbols):
        r = self.http._req("GET", "/v2/stocks/quotes/latest", {"symbols": ",".join(symbols), "feed": self.stock_feed})
        return (r or {}).get("quotes", {})

    def option_snapshots(self, symbols):
        """Latest quote, trade, and greeks. `symbols` is capped at 100 per request.

        The response `limit` counts data points, not symbols, and defaults to
        100, so a full batch asks for the maximum page (1000) and follows
        `next_page_token`. `feed` is the profile feed (`indicative` on the
        free profile); the route would otherwise default toward OPRA.
        """
        out = {}
        for i in range(0, len(symbols), 100):
            batch = list(symbols[i:i + 100])
            tok, seen = None, set()
            while batch:
                p = {"symbols": ",".join(batch), "feed": self.option_feed, "limit": 1000}
                if tok:
                    p["page_token"] = tok
                r = self.http._req("GET", "/v1beta1/options/snapshots", p) or {}
                out.update(r.get("snapshots") or {})
                nxt = r.get("next_page_token")
                if not nxt or nxt == tok or nxt in seen:
                    break
                seen.add(nxt)
                tok = nxt
        return out
