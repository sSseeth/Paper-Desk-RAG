#!/usr/bin/env python3
"""sSseethPaperDesk - Alpaca PAPER-ONLY runner (guide v2, 22 Oct 2026). No live mode exists."""
import argparse, json, os, subprocess, sys, uuid
from datetime import date

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from sakibdesk import account_profile as AP                    # noqa: E402
from sakibdesk import secrets_store as SS                     # noqa: E402
from sakibdesk.config import Config, ConfigError, PAPER_TRADING_HOST, DATA_HOST  # noqa: E402
from sakibdesk.journal import Journal, iso                    # noqa: E402
from sakibdesk.lock import ProcessLock, AlreadyRunning        # noqa: E402
from sakibdesk import lifecycle_gate as LG                    # noqa: E402
from sakibdesk import research as R, reports as RP, cycle as C  # noqa: E402


def _cfg():
    try:
        return Config(ROOT)
    except ConfigError as e:
        print(f"CONFIG INVALID: {e}"); sys.exit(3)


def _secret(name):
    return SS.get(name, ROOT)


def build_deps(cfg, mode, account="main"):
    """DRY_RUN never constructs a PaperWriter (no object that can POST/DELETE orders).

    `main` still requires every historical secret before a client is built.
    `mechanics` requires only its three broker secrets. Shared research and
    webhook secrets are attached when they are present.
    """
    if account == "main":
        if SS.missing(ROOT):
            return C.Deps()
    elif SS.missing_names(ROOT, SS.alpaca_keys(account)):
        return C.Deps()
    from sakibdesk.alpaca import PaperReader, PaperWriter, MarketData
    key_id, secret_name, expected_name = SS.alpaca_keys(account)
    kid, sec = _secret(key_id), _secret(secret_name)
    reader = PaperReader(kid, sec)
    writer = PaperWriter(kid, sec) if mode == "AUTO_PAPER" else None
    md = MarketData(kid, sec, cfg.feeds["stock_feed"], cfg.feeds["option_feed"])
    repo, token = _secret("GITHUB_RESEARCH_REPO"), _secret("GITHUB_READONLY_TOKEN")
    research = R.ResearchBridge(None, repo, token) if repo and token else None
    return C.Deps(reader, writer, md, _secret(expected_name), research)


def _profiles_share_expected_id():
    """True when the mechanics expected id and the main expected id are the same account."""
    return AP.expected_ids_equal(
        _secret_safe("ALPACA_EXPECTED_ACCOUNT_ID"),
        _secret_safe("MECH_ALPACA_EXPECTED_ACCOUNT_ID"))


def _alpaca_missing(account):
    if account == "main":
        return SS.missing(ROOT)
    return SS.missing_names(ROOT, SS.alpaca_keys(account))


def _account_mismatch(deps):
    """True when the broker answered with a different account than this profile expects.

    A read error returns False so the existing broker-error path still runs.
    The raw id is not included in the refusal text.
    """
    if deps.reader is None:
        return False
    try:
        acct = deps.reader.account()
    except Exception:
        return False
    return not C.account_matches(acct, deps.expected_account_id)


_LIFECYCLE_LINES = {
    "lifecycle_gate", "stock_lifecycle", "wheel_sell_buyback", "wheel_lifecycle", "wheel_mock_tests",
}


def _print_doctor_line(name, ok, detail):
    # Lifecycle lines carry STATE|text. BLOCKED and PROVISIONAL do not fail doctor.
    # A failed mock wheel path does, via the ok flag on wheel_mock_tests.
    if name in _LIFECYCLE_LINES and "|" in str(detail):
        state, text = str(detail).split("|", 1)
        print(f"[{state}] {name}: {text}")
        return
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def doctor(cfg, verbose=True, online=True, account="main"):
    checks = []
    checks.append(("config_valid", True, f"config_hash={cfg.config_hash} strategy={cfg.strategy_version}"))
    checks.append(("paper_host_hardcoded", PAPER_TRADING_HOST == "https://paper-api.alpaca.markets", PAPER_TRADING_HOST))
    checks.append(("data_host", DATA_HOST == "https://data.alpaca.markets", DATA_HOST))
    checks.append(("feed_profile", True, f"{cfg.feed_profile} stock={cfg.feeds['stock_feed']} "
                                          f"options={cfg.feeds['option_feed']} label={cfg.feeds['option_quotes_label']}"))
    ok, why, actual = R.schema_status(ROOT, cfg.policy)
    checks.append(("research_schema_signed", ok, f"{why}; file sha256={actual}; signed="
                                                 f"{cfg.policy['research']['signed_schema_sha256'] or '(empty)'}"))
    miss = _alpaca_missing(account)
    checks.append(("secrets_present", not miss, "missing: " + ", ".join(miss) if miss else "all present"))
    share = _profiles_share_expected_id()
    if share:
        checks.append(("distinct_expected_accounts", False,
                       "mechanics expected account id equals the main expected account id"))
    if account == "main":
        checks.extend(LG.doctor_rows(ROOT))
    if not miss and online and not share:
        try:
            deps = build_deps(cfg, "DRY_RUN", account)
            a = deps.reader.account()
            checks.append(("paper_account_id", C.account_matches(a, deps.expected_account_id),
                           f"account_number {a and a.get('account_number')} id {a and a.get('id')} "
                           f"status {a and a.get('status')}"))
            deps.reader.clock()
            checks.append(("clock", True, "ok"))
            q = deps.md.latest_quotes(["SPY"])
            checks.append(("stock_feed_entitled", bool(q.get("SPY")), cfg.feeds["stock_feed"]))
        except Exception as e:
            checks.append(("broker_read_only", False, SS.redact(str(e))))
    passed = all(c[1] for c in checks)
    if verbose:
        for n, o, d in checks:
            _print_doctor_line(n, o, d)
        print("DOCTOR:", "PASS" if passed else "FAIL (new entries stay blocked; nothing was sent)")
    return passed, checks


def _refuse_same_account(j, mode):
    """Journal and print a same-id refusal. Returns the process exit code."""
    print("Refused: the mechanics expected account id equals the main expected account id. "
          "Lifecycle checks require a separate paper account.")
    kind = "AUTO_PAPER_REFUSED" if mode == "AUTO_PAPER" else "ACCOUNT_PROFILE_REFUSED"
    j.event(kind, {"reason": "SAME_EXPECTED_ACCOUNT_ID"})
    return 2


def cmd_cycle(cfg, mode, account="main"):
    log = SS.setup_logging(ROOT, account)
    try:
        with ProcessLock(AP.lock_path(ROOT, account)):
            j = Journal(AP.journal_path(ROOT, account), cfg)
            # Fail closed before any writer exists. Mechanics is where the checks run, so it is not gated.
            # DRY_RUN never consults the gate.
            entry_policy = None
            if mode == "AUTO_PAPER" and account == "main":
                allowed, why = LG.gate_passed(ROOT)
                if not allowed:
                    print("AUTO_PAPER refused: stock_lifecycle is not recorded. "
                          "Main AUTO_PAPER stays refused until "
                          "lifecycle-record --account mechanics --check stock. "
                          f"reason=LIFECYCLE_GATE_NOT_PASSED ({why})")
                    j.event("AUTO_PAPER_REFUSED", {"reason": "LIFECYCLE_GATE_NOT_PASSED"})
                    return 2
                entry_policy = LG.wheel_entry_decision(ROOT)
            if _profiles_share_expected_id():
                return _refuse_same_account(j, mode)
            start_hash = cfg.config_hash
            # Read-only client first, so a mismatch never constructs a writer.
            read_deps = build_deps(cfg, "DRY_RUN", account)
            if mode == "AUTO_PAPER" and read_deps.reader is None:
                print("AUTO_PAPER refused: secrets missing; no orders possible.")
                j.event("AUTO_PAPER_REFUSED", {"reason": "secrets missing"})
                return 2
            if _account_mismatch(read_deps):
                print("Refused: the broker account does not match the selected profile's expected account id.")
                j.event("ACCOUNT_MISMATCH", {"reason": "SELECTED_PROFILE_MISMATCH"})
                return 2
            j.set("active_run", {"run_id": j.run_id, "config_hash": start_hash})
            deps = read_deps if mode == "DRY_RUN" else build_deps(cfg, "AUTO_PAPER", account)
            if deps.research:
                deps.research.j = j; deps.research.clock = j.clock
            summary = C.run_cycle(cfg, j, mode, deps, ROOT, entry_policy=entry_policy)
            if Config(ROOT).config_hash != start_hash:
                j.event("POLICY_CHANGED_DURING_RUN", {"start": start_hash})
                summary["entry_blocks"].append("POLICY_CHANGED_DURING_RUN")
            summary["stamp"] = RP.stamp(cfg)
            label = date.today().isoformat()
            h, c = RP.write_local(ROOT, cfg, j, summary, label, directory=AP.reports_dir(ROOT, account))
            eid = f"HB-{j.run_id}"
            RP.enqueue(j, eid, {"type": "cycle_summary", "event_id": eid, **summary})
            RP.deliver(j, _secret_safe("GROK_WEBHOOK_URL"), _secret_safe("GROK_WEBHOOK_BEARER"))
            j.set("heartbeat", iso(j.clock()))
            j.set("active_run", None)
            log.info("cycle %s account=%s done blocks=%s", mode, account, summary["entry_blocks"])
            print(json.dumps(summary, indent=2, default=str))
            print(f"Local reports: {h} , {c}")
            return 0
    except AlreadyRunning:
        print("Another cycle holds the lock; exiting without action.")
        return 0


def _secret_safe(n):
    try:
        return _secret(n)
    except Exception:
        return None


def cmd_report(cfg, account="main"):
    j = Journal(AP.journal_path(ROOT, account), cfg)
    summary = {"type": "report", "events": len(j.events()), "stamp": RP.stamp(cfg),
               "outbox_pending": j.db.execute("SELECT COUNT(*) n FROM outbox WHERE status='PENDING'").fetchone()["n"]}
    h, c = RP.write_local(ROOT, cfg, j, summary, "manual-" + date.today().isoformat(),
                          directory=AP.reports_dir(ROOT, account))
    eid = f"RPT-{uuid.uuid4().hex[:12]}"
    RP.enqueue(j, eid, summary)
    print(RP.deliver(j, _secret_safe("GROK_WEBHOOK_URL"), _secret_safe("GROK_WEBHOOK_BEARER")))
    print(f"Local reports: {h} , {c}")
    return 0


def build_snapshot(cfg, j, reader, expected_account_id, now_iso):
    """Read-only account + ledger snapshot for SIZER. Never constructs a writer. Broker margin
    buying power is reported for information only and is never used as available cash."""
    from sakibdesk.ledger import Ledger
    from sakibdesk.orders import OrderManager
    a = reader.account() or {}
    f = lambda k: float(a[k]) if a.get(k) not in (None, "") else None
    equity = f("equity")
    initial = float(cfg.policy["capital"]["initial"])
    led, om = Ledger(j, cfg.policy), OrderManager(j, cfg)
    ledgers = {}
    for name in ("STOCK", "WHEEL"):
        ledgers[name] = {"initial_capital": float(cfg.policy["capital"]["stock" if name == "STOCK" else "wheel"]),
                         "ledger_cash": round(led.cash(name), 2),
                         "reserved_dollars": round(om.reserved(name), 2),
                         "free_cash": round(led.free_cash(name, om), 2),
                         "reserved_call_shares": om.reserved(name, kind="CALL_SHARES")}
    raw_pos = reader.positions() or []
    pos = [{k: p.get(k) for k in ("symbol", "asset_class", "qty", "side", "avg_entry_price", "market_value",
                                  "cost_basis", "current_price", "unrealized_pl")} for p in raw_pos]
    orders = [{k: o.get(k) for k in ("id", "client_order_id", "symbol", "side", "type", "qty", "filled_qty",
                                     "limit_price", "status", "submitted_at")} for o in (reader.orders("open") or [])]
    intents = [dict(r) for r in j.db.execute(
        "SELECT * FROM intents WHERE status NOT IN ('filled','canceled','expired','rejected','replaced','DRY_RUN','NOT_FOUND_RELEASED')"
    ).fetchall()]
    option_positions = _option_positions(j, raw_pos)
    lots, coverage, cov_flags = _assigned_lots_and_coverage(j, raw_pos, option_positions)
    return {"type": "snapshot", "as_of_utc": now_iso, "read_only": True,
            "experiment_id": cfg.policy.get("experiment_id"), "strategy_version": cfg.strategy_version,
            "config_hash": cfg.config_hash, "feed_profile": cfg.feed_profile,
            "account": {"account_number": a.get("account_number"), "id": a.get("id"), "status": a.get("status"),
                        "account_matches_expected": C.account_matches(a, expected_account_id),
                        "trading_blocked": a.get("trading_blocked"), "cash": f("cash"), "equity": equity,
                        "last_equity": f("last_equity"), "long_market_value": f("long_market_value"),
                        "short_market_value": f("short_market_value"),
                        "buying_power_info_only_not_used": f("buying_power"), "multiplier": a.get("multiplier"),
                        "options_trading_level": a.get("options_trading_level")},
            "initial_capital": initial,
            "sizing_base": (min(initial, equity) if equity is not None else None),
            "sizing_base_rule": "lower of initial capital and current net equity",
            "ledgers": ledgers,
            "ledger_sum_vs_broker_cash": (round(ledgers["STOCK"]["ledger_cash"] + ledgers["WHEEL"]["ledger_cash"]
                                                - f("cash"), 2) if f("cash") is not None else None),
            "broker_positions": pos, "broker_open_orders": orders, "runner_open_intents": intents,
            "option_positions": option_positions,
            "assigned_lots": lots,
            "assigned_lot_basis": ("acquisition_value = put strike x 100 x contracts, exactly as the runner books a put "
                                   "assignment in the WHEEL ledger (reason put_assignment_buy_100). The opening put "
                                   "premium and the $1 cost overlays are booked as separate cash flows and are NOT "
                                   "netted into it. allocation_value = max(acquisition_value, market_value); "
                                   "null when market value is unknown."),
            "covered_call_coverage": coverage,
            "coverage_flags": cov_flags,
            "put_reserve_rule": f"strike*100 + ${cfg.policy['wheel']['put_reserve_cost_allowance_per_contract']:.2f} per contract"}


def _num(x):
    try:
        return float(x) if x not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _option_positions(j, raw_pos):
    """Broker option positions (OCC symbols) with parsed contract terms and the runner subledger that owns them."""
    from sakibdesk import wheel as W
    by_occ = {}
    for r in j.db.execute("SELECT cycle_id, symbol, state, data FROM wheel_cycles").fetchall():
        d = json.loads(r["data"] or "{}")
        if d.get("option_symbol"):
            by_occ.setdefault(d["option_symbol"], []).append((r["cycle_id"], r["state"]))
    out = []
    for p in raw_pos:
        sym = p.get("symbol") or ""
        occ = W.parse_occ(sym)
        if p.get("asset_class") != "us_option" and occ is None:
            continue
        row = {"symbol": sym, "underlying": None, "type": None, "strike": None, "expiry": None,
               "contracts": None, "side": p.get("side"), "avg_entry_price": _num(p.get("avg_entry_price")),
               "current_price": _num(p.get("current_price")), "market_value": _num(p.get("market_value")),
               "cost_basis": _num(p.get("cost_basis")), "unrealized_pl": _num(p.get("unrealized_pl"))}
        if occ is None:
            row["parse_error"] = "not a valid OCC symbol (terms UNKNOWN)"
        else:
            row.update(occ)
        q = _num(p.get("qty"))
        if q is not None and p.get("side") == "short" and q > 0:
            q = -q                                  # signed: short positions are negative
        row["contracts"] = int(q) if q is not None and q == int(q) else q
        cyc = by_occ.get(sym, [])
        if len(cyc) == 1:
            row.update(subledger="WHEEL", wheel_cycle_id=cyc[0][0], wheel_state=cyc[0][1])
        elif len(cyc) > 1:
            row.update(subledger="WHEEL", wheel_cycle_id=[c[0] for c in cyc], wheel_state=[c[1] for c in cyc],
                       attribution_note="more than one wheel cycle references this contract")
        else:
            it = j.db.execute("SELECT DISTINCT strategy FROM intents WHERE symbol=?", (sym,)).fetchall()
            strategies = sorted({r["strategy"] for r in it if r["strategy"]})
            row["subledger"] = strategies[0] if len(strategies) == 1 else "UNATTRIBUTED"
            if row["subledger"] == "UNATTRIBUTED":
                row["attribution_note"] = "no wheel cycle or runner order references this contract"
        out.append(row)
    return out


HELD_LOT_STATES = ("SHARES_HELD", "CALL_PENDING", "CALL_OPEN", "CALL_CLOSING", "CALL_ASSIGNMENT_PENDING", "UNWINDING")


def _assigned_lots_and_coverage(j, raw_pos, option_positions):
    """Assigned share lots from the wheel state machine (cycles that reached SHARES_HELD via a confirmed
    OPASN assignment or OPEXC exercise carry acquisition_price), valued at max(cost, market), plus covered-call coverage."""
    eq = {p["symbol"]: p for p in raw_pos if p.get("asset_class") == "us_equity" or
          (p.get("asset_class") is None and len(p.get("symbol") or "") <= 6)}
    stock_qty = {}
    for r in j.db.execute("SELECT symbol, data FROM stock_positions").fetchall():
        stock_qty[r["symbol"]] = _num(json.loads(r["data"] or "{}").get("filled_qty")) or 0.0
    short_calls = {}
    for o in option_positions:
        if o.get("type") == "call" and isinstance(o.get("contracts"), (int, float)) and o["contracts"] < 0:
            short_calls.setdefault(o["underlying"], []).append(o)
    lots, coverage, flags = [], [], []
    lot_shares_by_sym = {}
    for r in j.db.execute("SELECT cycle_id, symbol, state, data FROM wheel_cycles ORDER BY created_utc, cycle_id").fetchall():
        d = json.loads(r["data"] or "{}")
        if r["state"] not in HELD_LOT_STATES or d.get("acquisition_price") is None:
            continue
        sym, contracts = r["symbol"], int(d.get("contracts", 1))
        shares = 100 * contracts
        acq = round(float(d["acquisition_price"]) * 100 * contracts, 2)
        bp = eq.get(sym) or {}
        px = _num(bp.get("current_price"))
        broker_qty = _num(bp.get("qty")) or 0.0
        mkt = round(px * shares, 2) if px is not None else None
        lot = {"cycle_id": r["cycle_id"], "underlying": sym, "wheel_state": r["state"], "shares": shares,
               "assignment_contracts": contracts, "acquisition_price_per_share": float(d["acquisition_price"]),
               "acquisition_value": acq, "current_price": px, "market_value": mkt,
               "market_value_source": "broker position current_price x lot shares" if px is not None
               else "UNKNOWN (no broker price for the underlying)",
               "allocation_value": max(acq, mkt) if mkt is not None else None,
               "broker_shares_total": broker_qty, "stock_subledger_shares": stock_qty.get(sym, 0.0)}
        lot_shares_by_sym[sym] = lot_shares_by_sym.get(sym, 0) + shares
        lots.append(lot)
        if mkt is None:
            flags.append(f"{sym}: market value UNKNOWN; allocation value not computed")
    # coverage per underlying: wheel lot shares actually visible at the broker (after STOCK subledger shares)
    for sym in sorted(set(lot_shares_by_sym) | set(short_calls)):
        lot_sh = lot_shares_by_sym.get(sym, 0)
        visible = max(0.0, (_num((eq.get(sym) or {}).get("qty")) or 0.0) - stock_qty.get(sym, 0.0))
        capacity = min(lot_sh, visible)
        if visible < lot_sh:
            flags.append(f"{sym}: broker shows {visible:g} wheel-available shares < {lot_sh} booked lot shares")
        committed, remaining = 0, capacity
        for o in short_calls.get(sym, []):
            need = 100 * abs(int(o["contracts"]))
            covered = remaining >= need
            remaining -= min(remaining, need)
            committed += need
            coverage.append({"option_symbol": o["symbol"], "underlying": sym, "contracts": o["contracts"],
                             "shares_required": need, "covered": covered})
            if not covered:
                flags.append(f"UNCOVERED CALL {o['symbol']}: needs {need} free shares, "
                             f"wheel lot shares available {capacity:g}")
        for lot in lots:
            if lot["underlying"] == sym:
                lot["open_short_call_contracts"] = sum(abs(int(o["contracts"])) for o in short_calls.get(sym, []))
                lot["shares_committed_to_open_calls"] = committed
                lot["free_shares"] = lot_sh - committed
    return lots, coverage, flags


def cmd_snapshot(cfg, account="main"):
    miss = _alpaca_missing(account)
    if miss:
        print("SNAPSHOT refused: secrets missing: " + ", ".join(miss)); return 2
    if _profiles_share_expected_id():
        print("SNAPSHOT refused: the mechanics expected account id equals the main expected account id.")
        return 2
    from sakibdesk.alpaca import PaperReader
    key_id, secret_name, expected_name = SS.alpaca_keys(account)
    reader = PaperReader(_secret(key_id), _secret(secret_name))
    expected = _secret(expected_name)
    try:
        acct = reader.account()
    except Exception as e:
        print("SNAPSHOT refused: " + SS.redact(str(e)))
        return 2
    if not C.account_matches(acct, expected):
        print("SNAPSHOT refused: the broker account does not match the selected profile's expected account id.")
        return 2
    j = Journal(AP.journal_path(ROOT, account), cfg)
    snap = build_snapshot(cfg, j, reader, expected, iso(j.clock()))
    out_dir = AP.reports_dir(ROOT, account)
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"snapshot_{date.today().isoformat()}.json")
    with open(out, "w") as fh:
        json.dump(snap, fh, indent=2, default=str)
    print(SS.redact(json.dumps(snap, indent=2, default=str)))
    print(f"Saved: {out}")
    return 0


def run_research_check(cfg, repo, token, now, session=None):
    """Read-only bridge check: GET research/*.json from the repo (pinned to the latest research/ commit), validate
    each file against the pinned v1.7 rules and return per-file / per-record results with reason codes.
    Never trades, never writes to GitHub, never touches the journal (so the card-immutability check, which needs
    the journal's memory of earlier cards, is not applied here)."""
    ok, why, actual = R.schema_status(cfg.root, cfg.policy)
    res = {"type": "research_check", "as_of_utc": iso(now), "read_only": True, "repo": repo,
           "schema": {"status": why, "pinned_version": R.PINNED_SCHEMA_VERSION, "file_sha256": actual,
                      "signed_sha256": cfg.policy["research"]["signed_schema_sha256"] or None},
           "commit": None, "files": [], "error": None}
    try:
        got = R.fetch_research_readonly(repo, token, session)
    except Exception as e:
        res["error"] = SS.redact(f"{type(e).__name__}: {e}")
        return res
    res["commit"], res["error"] = got["commit"], got["error"]
    for f in got["files"]:
        row = {"path": f["path"], "http": f["http"], "blob_sha": f["blob_sha"], "etag": f["etag"]}
        if f["text"] is None:
            row.update(file_status="NOT_READ", file_codes=[f"HTTP_{f['http']}"], records=[])
        else:
            rep = R.check_text(f["text"], cfg, now)
            for r in rep["records"]:
                r.pop("_parsed", None)
            row.update(rep)
        res["files"].append(row)
    return res


def print_research_check(res):
    print(f"Research check (read-only) repo={res['repo']} commit={res['commit'] or 'UNKNOWN'}")
    sc = res["schema"]
    print(f"Pinned schema: {sc['pinned_version']} status={sc['status']} sha256={sc['file_sha256']}")
    if res["error"]:
        print(f"ERROR: {res['error']}")
    if not res["files"] and not res["error"]:
        print("No research/*.json files found.")
    for f in res["files"]:
        print(f"- {f['path']}  blob={f['blob_sha']}  etag={f['etag']}  file={f['file_status']}"
              + (f" {f['file_codes']}" if f["file_codes"] else "") + ("  [TEST FILE]" if f.get("test_file") else ""))
        for r in f["records"]:
            print(f"    record {r['index']} {r['symbol']}: stock={r['stock_use']} wheel={r['wheel_use']}")
            for c in r["codes"]:
                print(f"        {c}")
            for c in r["wheel_codes"]:
                print(f"        wheel: {c}")
            for n in r.get("notes", []):
                print(f"        note: {n}")
    print("Nothing was traded and nothing was written to GitHub.")


def cmd_research_check(cfg, account="main"):
    from sakibdesk.journal import utcnow
    miss = [k for k in ("GITHUB_RESEARCH_REPO", "GITHUB_READONLY_TOKEN") if not _secret_safe(k)]
    if miss:
        print("RESEARCH-CHECK refused: secrets missing: " + ", ".join(miss)); return 2
    res = run_research_check(cfg, _secret("GITHUB_RESEARCH_REPO"), _secret("GITHUB_READONLY_TOKEN"), utcnow())
    out_dir = AP.reports_dir(ROOT, account)
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"research_check_{date.today().isoformat()}.json")
    with open(out, "w") as fh:
        fh.write(SS.redact(json.dumps(res, indent=2, default=str)))
    print(SS.redact(_capture(print_research_check, res)))
    print(f"Saved: {out}")
    if res["error"]:
        return 2
    return 0


def _capture(fn, *a):
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*a)
    return buf.getvalue().rstrip("\n")


def cmd_pause(cfg, account="main"):
    if _profiles_share_expected_id():
        print("PAUSE refused: the mechanics expected account id equals the main expected account id.")
        return 2
    read_deps = build_deps(cfg, "DRY_RUN", account)
    if _account_mismatch(read_deps):
        print("PAUSE refused: the broker account does not match the selected profile's expected account id.")
        return 2
    deps = build_deps(cfg, "AUTO_PAPER", account)
    j = Journal(AP.journal_path(ROOT, account), cfg)
    j.set("paused", True)
    j.event("PAUSED", {"note": "no new entries; exits and reconciliation continue"})
    summary = {"actions": []}
    if deps.writer:
        from sakibdesk.orders import OrderManager
        C.cancel_stale_entries(cfg, j, OrderManager(j, cfg, deps.writer), deps.reader, j.clock(), summary, force=True)
    else:
        summary["actions"].append("no broker connection: pending entries (if any) NOT cancelled")
    print("PAUSED.", json.dumps(summary))
    return 0


def _doctor_ok(cfg, account="main"):
    return doctor(cfg, account=account)[0]


def resume_allowed(j, cfg, account="main"):
    if not _doctor_ok(cfg, account):
        return False, "RESUME REFUSED: doctor failed."
    if j.get("experiment_block"):
        return False, "RESUME REFUSED: experiment drawdown block (10%) cannot be bypassed."
    if (j.get("healthy_streak", 0) or 0) < cfg.policy["orders"]["healthy_reconciliations_to_resume"]:
        return False, "RESUME REFUSED: needs 3 consecutive healthy reconciliations (run DRY_RUN/AUTO_PAPER cycles first)."
    return True, "ok"


def cmd_resume(cfg, account="main"):
    if _profiles_share_expected_id():
        print("RESUME refused: the mechanics expected account id equals the main expected account id.")
        return 2
    j = Journal(AP.journal_path(ROOT, account), cfg)
    ok, why = resume_allowed(j, cfg, account)
    if not ok:
        print(why); return 2
    j.set("paused", False); j.event("RESUMED", {})
    print("RESUMED (daily loss block, if any, still applies today)."); return 0


def cmd_flatten(cfg, account="main"):
    """Cancel/reconcile pending orders; buy back short calls BEFORE selling covering shares; close puts; then
    sell long shares at fresh quotes. Reports unresolved orders; never claims completion without fills."""
    if _profiles_share_expected_id():
        print("FLATTEN refused: the mechanics expected account id equals the main expected account id. Nothing sent.")
        return 2
    read_deps = build_deps(cfg, "DRY_RUN", account)
    if read_deps.reader is None:
        print("FLATTEN NOT POSSIBLE: no broker credentials. Nothing sent."); return 2
    if _account_mismatch(read_deps):
        print("FLATTEN refused: the broker account does not match the selected profile's expected account id. "
              "Nothing sent.")
        return 2
    deps = build_deps(cfg, "AUTO_PAPER", account)
    if not deps.writer:
        print("FLATTEN NOT POSSIBLE: no broker credentials. Nothing sent."); return 2
    from sakibdesk.orders import OrderManager
    from sakibdesk import wheel as W, stock as S
    from sakibdesk.ledger import Ledger
    with ProcessLock(AP.lock_path(ROOT, account)):
        j = Journal(AP.journal_path(ROOT, account), cfg)
        j.set("paused", True)
        om = OrderManager(j, cfg, deps.writer, ledger=Ledger(j, cfg.policy))
        unresolved = []
        for o in deps.reader.orders("open"):
            if om.cancel_and_confirm(deps.reader, o["id"]) is None:
                unresolved.append(o["id"])
        if unresolved:
            print("Unconfirmed cancels; not proceeding to sells:", unresolved); return 2
        om.reconcile(deps.reader)
        pos = deps.reader.positions()
        opts = [p for p in pos if p.get("asset_class") == "us_option" and float(p["qty"]) < 0]
        calls = [p for p in opts if p["symbol"][-9] == "C"]
        puts = [p for p in opts if p["symbol"][-9] == "P"]
        sent = []
        for grp in (calls, puts):
            for p in grp:
                sn = deps.md.option_snapshots([p["symbol"]]).get(p["symbol"]) or {}
                ask = (sn.get("latestQuote") or {}).get("ap")
                if not ask:
                    unresolved.append(p["symbol"]); continue
                sent.append(om.place(strategy="WHEEL", symbol=p["symbol"], purpose="FLATTEN", signal_key=iso(j.clock()),
                                     body={"symbol": p["symbol"], "qty": str(int(abs(float(p["qty"])))), "side": "buy",
                                           "type": "limit", "time_in_force": "day",
                                           "limit_price": f"{W.tick_round_up(float(ask)):.2f}",
                                           "position_intent": "buy_to_close"}, reservations=[]))
        if calls:
            print("Short calls buyback submitted; shares are sold on the next flatten run after fills confirm.")
        else:
            for p in pos:
                if p.get("asset_class") == "us_equity" and float(p["qty"]) > 0:
                    q = deps.md.latest_quotes([p["symbol"]]).get(p["symbol"]) or {}
                    if not q.get("bp"):
                        unresolved.append(p["symbol"]); continue
                    sent.append(om.place(strategy="STOCK", symbol=p["symbol"], purpose="FLATTEN", signal_key=iso(j.clock()),
                                         body={"symbol": p["symbol"], "qty": str(int(float(p["qty"]))), "side": "sell",
                                               "type": "limit", "time_in_force": "day",
                                               "limit_price": str(S.round_px(float(q["bp"]))),
                                               "position_intent": "sell_to_close"}, reservations=[]))
        print(json.dumps({"submitted": sent, "unresolved": unresolved}, default=str, indent=2))
        print("Not complete until fills are confirmed by reconciliation.")
    return 0


def cmd_mechanics_test(cfg, account, suite, record, start, reconcile):
    """Run one mechanics lifecycle suite. Refuses `--account main` before any client exists."""
    from sakibdesk import mechanics_test as MT
    if account != "mechanics":
        print("mechanics-test refused: this command only runs with --account mechanics. "
              "It does not read or trade the main account.")
        return 2
    if suite == "wheel-expiry":
        if start == reconcile:
            print("mechanics-test refused: --suite wheel-expiry needs exactly one of --start or --reconcile.")
            return 2
    elif start or reconcile:
        print("mechanics-test refused: --start and --reconcile belong to --suite wheel-expiry only.")
        return 2
    if _profiles_share_expected_id():
        print("mechanics-test refused: the mechanics expected account id equals the main expected account id. "
              "Nothing was sent.")
        return 2
    passed, _checks = doctor(cfg, verbose=True, online=True, account="mechanics")
    if not passed:
        print("mechanics-test refused: mechanics doctor checks did not pass. Nothing was sent.")
        return 2
    deps = build_deps(cfg, "AUTO_PAPER", "mechanics")
    if deps.reader is None or deps.writer is None:
        print("mechanics-test refused: the mechanics paper client was not built. Nothing was sent.")
        return 2
    if _account_mismatch(deps):
        print("mechanics-test refused: the broker account does not match the mechanics expected account id. "
              "Nothing was sent.")
        return 2
    expected = _secret("MECH_ALPACA_EXPECTED_ACCOUNT_ID")
    j = Journal(AP.journal_path(ROOT, "mechanics"), cfg)
    try:
        with ProcessLock(AP.lock_path(ROOT, "mechanics")):
            if suite == "stock":
                return MT.run_stock_suite(
                    cfg, j, deps.reader, deps.writer, deps.md, root=ROOT,
                    expected_account_id=expected, record=record)
            if suite == "wheel-sell-buyback":
                return MT.run_wheel_sell_buyback(
                    cfg, j, deps.reader, deps.writer, deps.md, root=ROOT,
                    expected_account_id=expected, record=True)
            action = "start" if start else "reconcile"
            return MT.run_wheel_expiry(
                cfg, j, deps.reader, deps.writer, deps.md, root=ROOT,
                expected_account_id=expected, action=action, record=True)
    except AlreadyRunning:
        print("Another mechanics command holds the lock; nothing was sent.")
        return 2


def cmd_lifecycle_record(cfg, account, check, evidence):
    """Record one mechanics lifecycle check after read-only broker checks pass.

    Refuses `--account main`. Does not submit or cancel orders. The gate file
    receives a sha256 prefix of the expected account id, never the raw id.
    """
    if account != "mechanics":
        print("lifecycle-record refused: this command only runs with --account mechanics. "
              "The main account cannot record its own lifecycle gate.")
        return 2
    if _profiles_share_expected_id():
        print("lifecycle-record refused: the mechanics expected account id equals the main expected account id.")
        return 2
    passed, _checks = doctor(cfg, verbose=True, online=True, account="mechanics")
    if not passed:
        print("lifecycle-record refused: mechanics read-only checks did not pass. Nothing was recorded.")
        return 2
    expected = _secret("MECH_ALPACA_EXPECTED_ACCOUNT_ID")
    ok, msg = LG.record_check(ROOT, check, expected, cfg.config_hash, evidence)
    if not ok:
        print(f"lifecycle-record refused: {msg}")
        return 2
    print(f"Recorded {msg}. Gate file: {LG.gate_path(ROOT)}. The raw account id was not written.")
    return 0


def _notify_calendar(today):
    """Paper sessions around today, so a holiday Monday is not treated as an open.

    A missing secret or a failed read leaves the calendar empty. The note then
    uses weekdays. This does not construct an order writer.
    """
    from datetime import datetime, timedelta
    if SS.missing_names(ROOT, ("ALPACA_PAPER_KEY_ID", "ALPACA_PAPER_SECRET")):
        return None
    try:
        from sakibdesk.alpaca import PaperReader
        reader = PaperReader(_secret("ALPACA_PAPER_KEY_ID"), _secret("ALPACA_PAPER_SECRET"))
        start = (datetime.fromisoformat(today) - timedelta(days=14)).date().isoformat()
        end = (datetime.fromisoformat(today) + timedelta(days=21)).date().isoformat()
        return reader.calendar(start, end) or None
    except Exception as exc:
        print("Calendar read failed, using weekdays. " + SS.redact(str(exc)))
        return None


def _refresh_notify_bars(end, no_refresh):
    """Refresh daily bars for the weekly note. Never constructs an order writer.

    Returns a short status note. A missing secret or a failed fetch leaves the
    cache unchanged so the note can still rank, with a stale-data warning.
    """
    from sakibdesk.momo import refresh_daily_cache
    if no_refresh:
        return "refresh skipped (--no-refresh)", False
    if SS.missing_names(ROOT, ("ALPACA_PAPER_KEY_ID", "ALPACA_PAPER_SECRET")):
        return "refresh could not run: paper market-data secrets are missing", True
    try:
        refresh_daily_cache(ROOT, end)
        return "cache refreshed from the market-data host", False
    except Exception as exc:
        note = "refresh failed, using the cache: " + SS.redact(str(exc))
        print(note)
        return note, True


def _momo_notify(args):
    """Dry-run weekly note. Never constructs an order writer."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    from sakibdesk.journal import Journal
    from sakibdesk.momo import (
        PaperEndpointError, assert_paper_endpoint, cache_panel, journal_path,
        notify_event,
    )
    from sakibdesk.momo import SleeveConfig
    from sakibdesk.weekly import (
        latest_completed_us_close, notify_bars_warning, publish_weekly,
    )
    try:
        assert_paper_endpoint()
    except PaperEndpointError as exc:
        print(str(exc))
        return 2
    if getattr(args, "submit", False):
        print("Notify does not submit orders.")
    ny = ZoneInfo("America/New_York")
    now = datetime.now(timezone.utc)
    today = now.astimezone(ny).date().isoformat()
    calendar = _notify_calendar(today)
    expected = latest_completed_us_close(now, calendar)
    refresh_note, refresh_failed = _refresh_notify_bars(
        expected, bool(getattr(args, "no_refresh", False)))
    panel, missing, _names = cache_panel(ROOT, expected)
    if panel is None:
        print("No cached SPY bars. Nothing was sent.")
        if refresh_failed or refresh_note.startswith("refresh skipped"):
            print(refresh_note)
        print(f"Latest completed US close is {expected}.")
        return 2
    as_of = panel.dates[-1] if panel.dates else None
    stale = as_of is None or as_of < expected
    warning = notify_bars_warning(
        as_of, expected, refresh_note, stale, refresh_failed)
    sleeve = SleeveConfig(ROOT)
    journal = Journal(journal_path(ROOT), sleeve)
    holdings = os.path.join(ROOT, "config", "momo_holdings.json")

    def _deliver(handle):
        return RP.deliver(handle, _secret_safe("GROK_WEBHOOK_URL"), _secret_safe("GROK_WEBHOOK_BEARER"))

    try:
        result = publish_weekly(
            ROOT, panel, holdings_path=holdings, capital=float(getattr(args, "capital", None) or 2000),
            journal=journal, deliver=_deliver, calendar=calendar, warning=warning,
            expected_close=expected, refresh_note=refresh_note, stale=stale)
    except Exception as exc:
        eid = journal.event(
            "MOMO_EXCEPTION",
            {"series": "momo-sleeve", "error": SS.redact(str(exc)), "orders_sent": 0},
            "MOMO3")
        notify_event(journal, eid, {"kind": "MOMO_EXCEPTION", "error": SS.redact(str(exc))})
        RP.deliver(journal, _secret_safe("GROK_WEBHOOK_URL"), _secret_safe("GROK_WEBHOOK_BEARER"))
        print("Notify failed. No order was sent. " + SS.redact(str(exc)))
        return 2
    print(result["message"])
    print(f"Wrote {result['path']}")
    delivery = result.get("delivery") or {}
    if delivery.get("skipped"):
        print("Notifier skipped: " + str(delivery.get("skipped")))
    else:
        print(f"Notifier sent {delivery.get('sent', 0)}.")
    if missing:
        print(f"Missing bars, skipped: {len(missing)}")
    print("No order was sent.")
    return 0


def cmd_frequency(focus):
    """Research cadence study from the local bar cache. Does not trade."""
    from sakibdesk.backtest.data import load_cache
    from sakibdesk.backtest.frequency import run_frequency_study, write_frequency_report
    from sakibdesk.backtest.rotating import load_universe, rank_symbols_of, research_universe
    start_hash = Config(ROOT).config_hash
    doc = load_universe(ROOT)
    symbols, _extras = research_universe(Config(ROOT), doc)
    histories, missing = load_cache(os.path.join(ROOT, "data", "backtest_cache"), symbols)
    spy = histories.get("SPY")
    if spy is None or len(spy.dates) < 2:
        print("No cached daily bars. Nothing was sent.")
        return 2
    sessions = [day for day in spy.dates if "2021-01-04" <= day <= spy.dates[-1]]
    names = rank_symbols_of(symbols)
    hourly_dir = os.path.join(ROOT, "data", "backtest_cache", "hourly")
    intraday = None
    if os.path.exists(os.path.join(hourly_dir, "SPY.csv")):
        from sakibdesk.backtest.frequency import run_hourly_comparison
        intraday = run_hourly_comparison(hourly_dir, histories, names)
    report = run_frequency_study(
        histories, Config(ROOT), doc, sessions, names, full_grid=not focus, intraday=intraday)
    directory = os.path.join(ROOT, "reports", "frequency")
    json_path, md_path = write_frequency_report(directory, report)
    print(report["recommendation_text"])
    print(f"Wrote {md_path}")
    print(f"Wrote {json_path}")
    if missing:
        print(f"Missing bars, skipped: {len(missing)}")
    if Config(ROOT).config_hash != start_hash:
        print("Refused: the desk config hash changed.")
        return 2
    print("Research only. No order was sent.")
    return 0


def cmd_pit():
    """Point-in-time study from the local cache and membership file. Does not trade."""
    from sakibdesk.backtest.pit import load_snapshots, membership_events, run_pit_study, write_pit
    start_hash = Config(ROOT).config_hash
    membership = os.path.join(ROOT, "data", "sp500_pit.csv")
    if not os.path.exists(membership):
        print("No data/sp500_pit.csv. Nothing was sent.")
        return 2
    from sakibdesk.backtest.data import load_cache
    snapshots = load_snapshots(membership)
    events = membership_events(snapshots)
    symbols = sorted({symbol for _day, members in events for symbol in members})
    symbols.extend(["SPY", "QQQ", "RSP"])
    histories, missing = load_cache(os.path.join(ROOT, "data", "backtest_cache"), symbols)
    if histories.get("SPY") is None:
        print("No cached SPY bars. Nothing was sent.")
        return 2
    result = run_pit_study(histories, events, [], [])
    report = {
        "label": "RESEARCH",
        "orders": "none",
        "config_hash": start_hash,
        "recommendation_text": result["decision"]["sentence"],
        "decision_rule": (
            "Take the highest no-fee total return on the longest point-in-time span. "
            "Recommend that variant and cadence only if it also beats weekly "
            "rot_n3_lb12_1_none on the 10-year span. Otherwise stay."
        ),
        "method": (
            "Universe is the fja05680 S&P 500 history, extended by dated S&P announcements "
            "after 2026-08-18. The desk watchlist is not point-in-time, so it is omitted. "
            "Headline delisting exit is the last close, or zero for a bankruptcy Q ticker "
            "or a missing close. No per-fill dollar fee on the headline. 1x is a $2,000 account "
            "with a $1 overlay."
        ),
        "coverage": result["coverage"],
        "picks": result["picks"],
        "picks_note": (
            f"Top 3 on {result['last_day']} from names in the index that day with a prior close. "
            f"Members that day: {result['members_on_last_day']}. "
            f"Without a close: {', '.join(result['unpriced_on_last_day']) or 'none'}."
        ),
        "spans": result["spans"],
        "sensitivity": result["sensitivity"],
        "intraday": {"note": "Hourly cache was not attached to this run."},
        "french": [],
        "missing_files": missing,
    }
    directory = os.path.join(ROOT, "reports", "pit")
    json_path, md_path = write_pit(directory, report)
    print(report["recommendation_text"])
    print(f"Wrote {md_path}")
    print(f"Wrote {json_path}")
    if Config(ROOT).config_hash != start_hash:
        print("Refused: the desk config hash changed.")
        return 2
    print("Research only. No order was sent.")
    return 0


def cmd_horizon():
    """Research long-horizon study. Industries from Ken French. Does not trade."""
    from sakibdesk.backtest.industries import (
        assemble_report,
        attach_stock_market,
        load_industry_bundle,
        prior_stock_blocks,
        run_industry_spans,
        write_percent_report,
    )
    start_hash = Config(ROOT).config_hash
    french_dir = os.path.join(ROOT, "data", "french")
    bundle = load_industry_bundle(french_dir)
    if bundle is None:
        print("Ken French 49-industry daily file was not in data/french. Nothing was sent.")
        return 2
    directory = os.path.join(ROOT, "reports", "longhorizon")
    prior_path = os.path.join(directory, "long_horizon.json")
    stock = None
    mapping = []
    mapping_note = "No symbol map was supplied."
    if os.path.exists(prior_path):
        with open(prior_path, encoding="utf-8") as handle:
            prior = json.load(handle)
        stock = prior_stock_blocks(prior)
        mapping = prior.get("mapping") or []
        mapping_note = prior.get("mapping_note") or mapping_note
    if stock and bundle.get("market"):
        stock = attach_stock_market(stock, bundle["market"])
    spans, latest = run_industry_spans(bundle["vw"], bundle["ew"], bundle["market"])
    report = assemble_report(spans, latest, stock, mapping, mapping_note, start_hash)
    json_path, md_path = write_percent_report(directory, report)
    print(report["recommendation_text"])
    print(f"Wrote {md_path}")
    print(f"Wrote {json_path}")
    if Config(ROOT).config_hash != start_hash:
        print("Refused: the desk config hash changed.")
        return 2
    print("Research only. No order was sent.")
    return 0


def cmd_review(no_refresh):
    """Research review. Refreshes bars when it can. Never submits and never edits config."""
    from datetime import datetime, timedelta
    from sakibdesk.backtest.data import load_cache
    from sakibdesk.backtest.rotating import WARMUP_DAYS, fetch_split_daily, load_universe, research_universe
    from sakibdesk.journal import Journal
    from sakibdesk.momo import PaperEndpointError, assert_paper_endpoint, journal_path
    from sakibdesk.momo import SleeveConfig
    from sakibdesk.review_report import run_review, summary_text, write_review
    try:
        assert_paper_endpoint()
    except PaperEndpointError as exc:
        print(str(exc))
        return 2
    start_hash = Config(ROOT).config_hash
    momo_before = open(os.path.join(ROOT, "momo.json"), "rb").read()
    note = "cache only"
    if not no_refresh and not SS.missing_names(ROOT, ("ALPACA_PAPER_KEY_ID", "ALPACA_PAPER_SECRET")):
        try:
            doc = load_universe(ROOT)
            symbols, _extras = research_universe(Config(ROOT), doc)
            end = datetime.now().date().isoformat()
            start = (datetime.now().date() - timedelta(days=WARMUP_DAYS + 365 * 6)).isoformat()
            fetch_split_daily(ROOT, symbols, start, end, os.path.join(ROOT, "data", "backtest_cache"))
            note = "cache refreshed from the market-data host"
        except Exception as exc:
            note = "refresh failed, using the cache: " + SS.redact(str(exc))
            print(note)
    doc = load_universe(ROOT)
    symbols, _extras = research_universe(Config(ROOT), doc)
    histories, _missing = load_cache(os.path.join(ROOT, "data", "backtest_cache"), symbols)
    spy = histories.get("SPY")
    if spy is None or len(spy.dates) < 2:
        print("No cached SPY bars. Nothing was sent.")
        return 2
    try:
        body = run_review(ROOT, histories, list(spy.dates), refresh_note=note)
    except Exception as exc:
        print("Review failed. No order was sent. " + SS.redact(str(exc)))
        return 2
    json_path, md_path = write_review(ROOT, body)
    text = summary_text(body)
    journal = Journal(journal_path(ROOT), SleeveConfig(ROOT))
    eid = journal.event("MOMO_REVIEW_NOTE", {"series": "momo-sleeve", "text": text, "orders_sent": 0}, "MOMO3")
    from sakibdesk.momo import notify_event
    notify_event(journal, eid, {"kind": "MOMO_REVIEW_NOTE", "text": text})
    delivery = RP.deliver(journal, _secret_safe("GROK_WEBHOOK_URL"), _secret_safe("GROK_WEBHOOK_BEARER"))
    print(text)
    print(f"Wrote {md_path}")
    print(f"Wrote {json_path}")
    if delivery.get("skipped"):
        print("Notifier skipped: " + str(delivery.get("skipped")))
    if open(os.path.join(ROOT, "momo.json"), "rb").read() != momo_before or Config(ROOT).config_hash != start_hash:
        print("Refused: a config file changed during the review.")
        return 2
    print("Configured rule unchanged. No order was sent.")
    return 0


def cmd_momo(args):
    """Paper momentum sleeve. Dry run unless submit is true. --notify never submits."""
    if getattr(args, "notify", False):
        return _momo_notify(args)
    submit = bool(getattr(args, "submit", False))
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from sakibdesk.momo import (
        PaperEndpointError, SleeveConfig, _comparison, _performance_marks,
        assert_paper_endpoint, broker_quantities, cache_panel, journal_path,
        lock_path, notify_event, parse_clock, run_sleeve, session_open_utc,
        write_series,
    )
    try:
        assert_paper_endpoint()
    except PaperEndpointError as exc:
        print(str(exc))
        return 2
    desk_cfg = _cfg()
    start_hash = desk_cfg.config_hash
    try:
        sleeve = SleeveConfig(ROOT)
    except (OSError, ValueError, PaperEndpointError) as exc:
        print(f"Sleeve config refused: {exc}")
        return 2
    ny = ZoneInfo("America/New_York")
    today = datetime.now(ny).date().isoformat()
    panel, missing, _names = cache_panel(ROOT, today)
    if panel is None:
        print("No cached SPY bars. Run the rotating research fetch first. Nothing was sent.")
        return 2
    journal = Journal(journal_path(ROOT), sleeve)
    reader = writer = None
    sessions = list(panel.dates)
    if today not in sessions:
        sessions.append(today)
        sessions.sort()
    now = None
    opened = None
    broker_qty = None
    if not SS.missing(ROOT):
        from sakibdesk.alpaca import PaperReader, PaperWriter
        from sakibdesk.cycle import account_matches
        kid, sec = _secret("ALPACA_PAPER_KEY_ID"), _secret("ALPACA_PAPER_SECRET")
        try:
            reader = PaperReader(kid, sec)
            assert_paper_endpoint(clients=(reader,))
            if not account_matches(reader.account(), _secret("ALPACA_EXPECTED_ACCOUNT_ID")):
                print("Refused: the broker account does not match the selected profile's expected account id.")
                journal.event("MOMO_REFUSED", {"series": "momo-sleeve", "reason": "ACCOUNT_MISMATCH"}, "MOMO3")
                return 2
            clock = reader.clock()
            now = parse_clock(clock)
            if now is not None:
                today = now.astimezone(ny).date().isoformat()
            start = (datetime.fromisoformat(today) - timedelta(days=14)).date().isoformat()
            end = (datetime.fromisoformat(today) + timedelta(days=7)).date().isoformat()
            calendar = reader.calendar(start, end)
            if calendar:
                sessions = [row["date"] for row in calendar]
            opened = session_open_utc(calendar, today)
            broker_qty = broker_quantities(reader.positions())
            if submit:
                writer = PaperWriter(kid, sec)
                assert_paper_endpoint(clients=(writer,))
        except PaperEndpointError as exc:
            print(str(exc))
            return 2
        except Exception as exc:
            print("Sleeve broker read failed: " + SS.redact(str(exc)))
            if submit:
                print("Nothing was sent.")
                return 2
            reader = None
    elif submit:
        print("Submit refused: paper secrets are missing. Nothing was sent.")
        return 2
    if submit and opened is None and reader is not None:
        print("Submit refused: the paper calendar has no session for this date. Nothing was sent.")
        return 2
    try:
        with ProcessLock(lock_path(ROOT)):
            summary = run_sleeve(
                sleeve, journal, panel, today=today, sessions=sessions, submit=bool(submit),
                writer=writer, reader=reader, now=now, session_open=opened, broker_qty=broker_qty)
    except AlreadyRunning:
        print("Sleeve lock is held. Nothing was sent.")
        return 0
    except PaperEndpointError as exc:
        print(str(exc))
        return 2
    except Exception as exc:
        eid = journal.event("MOMO_EXCEPTION", {"series": "momo-sleeve", "error": SS.redact(str(exc))}, "MOMO3")
        notify_event(journal, eid, {"kind": "MOMO_EXCEPTION", "error": SS.redact(str(exc))})
        RP.deliver(journal, _secret_safe("GROK_WEBHOOK_URL"), _secret_safe("GROK_WEBHOOK_BEARER"))
        print("Sleeve run failed. Nothing further was sent. " + SS.redact(str(exc)))
        return 2
    for fill in summary["fills"]:
        notify_event(journal, fill["event_id"], {"kind": "MOMO_FILL", "fill": fill})
    RP.deliver(journal, _secret_safe("GROK_WEBHOOK_URL"), _secret_safe("GROK_WEBHOOK_BEARER"))
    marks = _performance_marks(journal)
    write_series(ROOT, marks, _comparison(marks))
    mode = "SUBMIT" if summary["submitted"] else "DRY_RUN"
    print(f"MOMO sleeve {sleeve.strategy_version} hash={sleeve.config_hash} mode={mode} {summary['reason']}")
    print(f"Targets: {', '.join(summary['targets']) or '(none)'}")
    for order in summary["orders"]:
        print(f"  {order['side']} {order['qty']} {order['symbol']} notional={order['notional']}")
    if not summary["orders"]:
        print("  no orders")
    if missing:
        print(f"Missing bars, skipped: {len(missing)}")
    if Config(ROOT).config_hash != start_hash:
        print("Refused: the desk config hash changed during the run.")
        return 2
    print("Desk config hash unchanged. No live endpoint was used.")
    return 0


def cmd_self_test():
    cfg = _cfg()
    print(f"Config OK: {cfg.strategy_version} hash={cfg.config_hash} profile={cfg.feed_profile}")
    ok, why, actual = R.schema_status(ROOT, cfg.policy)
    print(f"Research schema: {why} (file sha256 {actual})")
    print("Running offline test suite (mocked broker/data; no network)...")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", os.path.join(ROOT, "tests")],
                       cwd=ROOT)
    print("SELF-TEST:", "PASS" if r.returncode == 0 else f"FAIL (pytest exit {r.returncode})")
    return r.returncode


def main(argv=None):
    ap = argparse.ArgumentParser(prog="desk.py", description="sSseethPaperDesk (Alpaca PAPER only)")
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--account", choices=AP.PROFILES, default="main",
                        help="Paper account profile (default: main). mechanics is the separate lifecycle account.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("setup-secrets", "doctor", "self-test", "report", "snapshot", "research-check", "pause", "resume", "flatten"):
        sub.add_parser(c, parents=[parent])
    cy = sub.add_parser("cycle", parents=[parent])
    cy.add_argument("--mode", required=True, choices=["DRY_RUN", "AUTO_PAPER"])
    lr = sub.add_parser("lifecycle-record", parents=[parent])
    lr.add_argument("--check", required=True, choices=sorted(LG.CLI_CHECKS),
                    help="stock, wheel-sell-buyback, or wheel. "
                         "wheel requires OBSERVED_PAPER_ASSIGNMENT and rejects MOCK.")
    lr.add_argument("--evidence", required=True,
                    help="Short note of what was observed. Do not include the account id.")
    mt = sub.add_parser("mechanics-test", parents=[parent])
    mt.add_argument("--suite", required=True, choices=["stock", "wheel-sell-buyback", "wheel-expiry"])
    mt.add_argument("--record", action="store_true",
                    help="After a passing stock suite, record stock_lifecycle. "
                         "wheel-sell-buyback records on PASS either way. "
                         "wheel-expiry records wheel_lifecycle only after full observed completion.")
    mt.add_argument("--start", action="store_true",
                    help="wheel-expiry: sell the near-expiry put and record the intent.")
    mt.add_argument("--reconcile", action="store_true",
                    help="wheel-expiry: reconcile assignment, the covered call, and delivery or expiry.")
    mo = sub.add_parser(
        "momo",
        help="Paper-only 12-1 momentum sleeve. Dry run unless --submit. Does not change the desk.")
    mo.add_argument("--submit", action="store_true",
                    help="Submit fractional day-market orders on the Alpaca paper host. "
                         "Without this flag the command only prints the plan. "
                         "--notify never submits, even with this flag.")
    mo.add_argument("--notify", action="store_true",
                    help="Dry run. Send the next-open top-3 note. Does not submit an order.")
    mo.add_argument("--no-refresh", action="store_true",
                    help="With --notify, use the bar cache as it is. The default refreshes "
                         "split-adjusted daily bars through the latest completed US close.")
    mo.add_argument("--capital", type=float, default=2000.0,
                    help="Dollars for the --notify equal-weight sizes. Default: 2000.")
    rv = sub.add_parser(
        "review",
        help="Research review of the rotating grid and the other families. Does not trade or edit config.")
    rv.add_argument("--no-refresh", action="store_true",
                    help="Use the bar cache as it is. The default tries a read-only refresh first.")
    fq = sub.add_parser(
        "frequency",
        help="RESEARCH rebalance-frequency study. Does not trade or edit the live rule.")
    fq.add_argument("--focus", action="store_true",
                    help="Run the five named variants only. The default runs the full rotating grid.")
    sub.add_parser(
        "horizon",
        help="RESEARCH long-horizon momentum study. Does not trade or edit the live rule.")
    sub.add_parser(
        "pit",
        help="RESEARCH point-in-time S&P 500 momentum. Does not trade or edit the live rule.")
    bt = sub.add_parser(
        "backtest",
        help="Historical backtest of the stock and wheel books. Does not touch the journal.")
    bt.add_argument("--start", required=True, help="First session date (YYYY-MM-DD).")
    bt.add_argument("--end", required=True, help="Last session date (YYYY-MM-DD).")
    bt.add_argument("--capital", "--capitals", dest="capital", default=None,
                    help="Comma-separated starting capitals. --capitals is the same flag. "
                         "Default: 500,1000,2000,5000,10000,25000,50000,100000.")
    bt.add_argument("--books", default="stock,wheel",
                    help="stock, wheel, or stock,wheel. Default: both.")
    bt.add_argument("--output-dir", default=None,
                    help="Directory for the JSON and Markdown reports. Default: reports/backtest. "
                         "Never the journal.")
    bt.add_argument("--cache-dir", default=None,
                    help="CSV cache of split-adjusted daily bars. Default: data/backtest_cache.")
    bt.add_argument("--fetch", action="store_true",
                    help="Fill the cache from Alpaca market data (read-only bars). "
                         "Credentials come from the secrets store.")
    bt.add_argument("--slippage-bps", type=float, default=10.0,
                    help="Adverse stock slippage in basis points. Default: 10.")
    bt.add_argument("--iv-haircut", type=float, default=0.10,
                    help="Fraction removed from the Black-Scholes premium before the spread. Default: 0.10.")
    bt.add_argument("--skip-sensitivity", action="store_true",
                    help="Skip the slippage and IV-haircut grid.")
    bt.add_argument("--skip-walk-forward", action="store_true",
                    help="Skip the chronological out-of-sample split.")
    bt.add_argument("--timeframe", default=None,
                    help="Bar size for --fetch and for short-term research: "
                         "1Min, 5Min, 15Min, 1Hour, or 1Day. "
                         "The default is 1Day. --strategies short defaults to 5Min when this "
                         "is omitted. 1Min over several years is about five times the pages.")
    bt.add_argument("--strategies", default=None,
                    help="RESEARCH candidates: all, shipped, momentum, trend, dual, "
                         "wheel, stock_timeframe, benchmark, short, day, swing, "
                         "rotating, or a comma-separated list of ids. "
                         "Omit this flag for the shipped desk report. "
                         "Candidates do not change the live strategy. "
                         "short, day, swing, and rotating are not part of all. "
                         "rotating writes reports/rotating when --output-dir is omitted.")
    bt.add_argument("--fractional", action="store_true",
                    help="RESEARCH. Allow fractional equity shares (Alpaca equities). "
                         "The default is the live whole-share floor. Options stay one contract.")
    bt.add_argument("--dd-reset", action="store_true",
                    help="RESEARCH. Clear the 10% experiment block on the first session "
                         "of the next month. The shipped block never clears. "
                         "On --strategies all the grid already contains shipped_dd_reset.")
    a = ap.parse_args(argv)
    # Backtest has no --account. It must be dispatched before that lookup.
    if a.cmd == "backtest":
        from sakibdesk.backtest.cli import run_cli
        return run_cli(ROOT, a)
    if a.cmd == "momo":
        return cmd_momo(a)
    if a.cmd == "review":
        return cmd_review(bool(a.no_refresh))
    if a.cmd == "frequency":
        return cmd_frequency(bool(a.focus))
    if a.cmd == "horizon":
        return cmd_horizon()
    if a.cmd == "pit":
        return cmd_pit()
    if a.cmd == "self-test":
        return cmd_self_test()
    account = a.account
    if a.cmd == "setup-secrets":
        SS.setup_interactive(ROOT, account); return 0
    cfg = _cfg()
    if a.cmd == "doctor":
        return 0 if doctor(cfg, account=account)[0] else 2
    if a.cmd == "cycle":
        return cmd_cycle(cfg, a.mode, account)
    if a.cmd == "lifecycle-record":
        return cmd_lifecycle_record(cfg, account, a.check, a.evidence)
    if a.cmd == "mechanics-test":
        return cmd_mechanics_test(cfg, account, a.suite, a.record, a.start, a.reconcile)
    return {"report": cmd_report, "snapshot": cmd_snapshot, "research-check": cmd_research_check,
            "pause": cmd_pause, "resume": cmd_resume, "flatten": cmd_flatten}[a.cmd](cfg, account)


if __name__ == "__main__":
    sys.exit(main())
