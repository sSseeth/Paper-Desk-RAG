"""Monthly research review. It reads the configured rule and does not change it.

The rotating grid, the fixed-watchlist weekly momentum rule, trend and dual
momentum, and the SPY, QQQ, and RSP benchmarks are scored at the shared
capital list. Costs are 1x, 2x, and no overlay. Notification retries stay in
the outbox. This module does not submit an order.
"""

import json
import os
from datetime import date

from sakibdesk.backtest.candidates import BY_ID as RESEARCH_BY_ID
from sakibdesk.backtest.candidates import run_spec
from sakibdesk.backtest.cli import default_capitals
from sakibdesk.backtest.metrics import summarise
from sakibdesk.backtest.rotating import SELECT_CAPITAL, run_rotating_report
from sakibdesk.config import Config
from sakibdesk.momo import RULE_ID, SleeveConfig

FAMILY_IDS = ("trend_200", "dual_momentum")
COST_MODES = (("1x", 1.0, 1.0), ("2x", 2.0, 2.0), ("no_overlay", 1.0, 0.0))
CONFIG_FILES = ("policy.json", "watchlist.json", "momo.json")


def _stamp(root):
    out = {}
    for name in CONFIG_FILES:
        with open(os.path.join(root, name), "rb") as handle:
            out[name] = handle.read()
    return out


def shift_months(day, months):
    """Calendar day `months` before `day`. The day is clamped to the month."""
    month = day.month - months
    year = day.year
    while month <= 0:
        month += 12
        year -= 1
    last = [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
            31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    return date(year, month, min(day.day, last))


def slice_sessions(sessions, end, months):
    """Sessions in the last `months`, or the whole list when months is None."""
    if months is None:
        return [day for day in sessions if day <= end]
    start = shift_months(date.fromisoformat(end), months).isoformat()
    return [day for day in sessions if start <= day <= end]


def _higher(row, rule, key):
    if row is None or rule is None:
        return False
    left = row.get(key)
    right = rule.get(key)
    if left is None or right is None:
        return False
    return left > right


def rule_vs_selected(report, rule_id):
    """Rank of the configured rule, and every variant ranked above it.

    Rank uses out-of-sample Sharpe. A variant above the rule beat it on
    Sharpe, on return, or on both. The walk-forward selection can be the
    rule itself while other variants still rank higher out of sample.
    """
    rows = list(report.get("ranked_oos") or [])
    ordered = sorted(
        rows,
        key=lambda row: (
            -(row.get("sharpe") if row.get("sharpe") is not None else -1e9),
            row.get("id") or "",
        ),
    )
    place = next((index + 1 for index, row in enumerate(ordered) if row.get("id") == rule_id), None)
    rule = next((row for row in rows if row.get("id") == rule_id), None)
    selected_id = report.get("selected_id")
    selected = next((row for row in rows if row.get("id") == selected_id), None)
    ahead = []
    if place is not None:
        for row in ordered[:place - 1]:
            ahead.append({
                "id": row.get("id"),
                "sharpe": row.get("sharpe"),
                "total_return": row.get("total_return"),
                "beat_sharpe": _higher(row, rule, "sharpe"),
                "beat_return": _higher(row, rule, "total_return"),
            })
    return {
        "rule_id": rule_id,
        "rank": place,
        "count": len(rows),
        "rule_sharpe": None if rule is None else rule.get("sharpe"),
        "rule_return": None if rule is None else rule.get("total_return"),
        "rule_max_drawdown": None if rule is None else rule.get("max_drawdown"),
        "selected_id": selected_id,
        "selected_sharpe": None if selected is None else selected.get("sharpe"),
        "selected_return": None if selected is None else selected.get("total_return"),
        "selected_max_drawdown": None if selected is None else selected.get("max_drawdown"),
        "ahead": ahead,
        "another_beat_sharpe": any(item["beat_sharpe"] for item in ahead),
        "another_beat_return": any(item["beat_return"] for item in ahead),
    }


def _overlay_view(cfg, overlay):
    """A read-only cost view. The caller's config object is not edited."""

    class View:
        policy = None

        def __getattr__(self, name):
            return getattr(cfg, name)

    view = View()
    view.policy = json.loads(json.dumps(cfg.policy))
    view.policy["costs"]["overlay_per_stock_transaction"] = float(overlay)
    return view


def family_rows(histories, cfg, start, end, capitals, runner=None):
    """trend_200 and dual momentum at each capital and cost mode."""
    runner = runner or run_spec
    rows = []
    for spec_id in FAMILY_IDS:
        spec = RESEARCH_BY_ID[spec_id]
        for capital in capitals:
            for mode, slip_mult, overlay in COST_MODES:
                view = _overlay_view(cfg, overlay)
                raw = runner(
                    spec, histories, view, start=start, end=end, capital=capital,
                    fractional=True, slippage_bps=2.0 * slip_mult)
                metrics = {}
                if raw and raw.get("curve"):
                    metrics = summarise(capital, raw.get("start") or start, raw["curve"], raw.get("trades") or [])
                rows.append({
                    "id": spec_id,
                    "capital": capital,
                    "cost": mode,
                    "total_return": metrics.get("total_return"),
                    "sharpe": metrics.get("sharpe"),
                    "max_drawdown": metrics.get("max_drawdown"),
                    "total_fees": (raw or {}).get("costs", {}).get("total"),
                    "status": None if raw is None else raw.get("status"),
                })
    return rows


def run_review(root, histories, sessions, *, fractional=True, refresh_note="",
               rotating_runner=None, family_runner=None):
    """Score the windows. Raises if a config file changed."""
    before = _stamp(root)
    desk_hash = Config(root).config_hash
    sleeve = SleeveConfig(root)
    rule_id = sleeve.doc["rule_id"]
    if rule_id != RULE_ID:
        raise RuntimeError("configured rule is not the paper sleeve rule")
    capitals = default_capitals(SELECT_CAPITAL)
    end = sessions[-1]
    windows = (
        ("full_out_of_sample", None),
        ("last_12_months", 12),
        ("last_6_months", 6),
    )
    rotating_runner = rotating_runner or run_rotating_report
    compared = []
    for name, months in windows:
        span = slice_sessions(sessions, end, months)
        if len(span) < 2:
            compared.append({"window": name, "skipped": "fewer than two sessions"})
            continue
        report = rotating_runner(
            histories, Config(root), _universe(root), span, _rank_names(root), [], [],
            fractional=fractional, capitals=capitals)
        row = rule_vs_selected(report, rule_id)
        row["window"] = name
        row["start"] = span[0]
        row["end"] = span[-1]
        row["capital_costs"] = [
            item for item in (report.get("capital_costs") or [])
            if item.get("id") in (rule_id, report.get("selected_id"), "bh_spy", "bh_qqq", "bh_rsp", "wm_5_20d")
        ]
        compared.append(row)
    families = family_rows(
        histories, Config(root), sessions[0], end, capitals, runner=family_runner)
    body = {
        "label": "RESEARCH",
        "orders": "none",
        "month": end[:7],
        "as_of": end,
        "configured_rule": rule_id,
        "config_hash": desk_hash,
        "sleeve_hash": sleeve.config_hash,
        "capitals": capitals,
        "cost_modes": [mode for mode, _slip, _fee in COST_MODES],
        "refresh": refresh_note,
        "windows": compared,
        "families": families,
        "unchanged": True,
        "note": "Research, not advice. No order is sent. The configured rule was not changed.",
    }
    after = _stamp(root)
    if before != after or Config(root).config_hash != desk_hash:
        raise RuntimeError("review changed a config file")
    if SleeveConfig(root).doc["rule_id"] != rule_id:
        raise RuntimeError("review changed the configured rule")
    return body


def _universe(root):
    from sakibdesk.backtest.rotating import load_universe
    return load_universe(root)


def _rank_names(root):
    from sakibdesk.backtest.rotating import rank_symbols_of, research_universe
    symbols, _extras = research_universe(Config(root), _universe(root))
    return rank_symbols_of(symbols)


def summary_text(body):
    """Short note for the notifier."""
    lines = [f"Research review {body.get('month')}. Rule {body.get('configured_rule')}."]
    for row in body.get("windows") or []:
        if row.get("skipped"):
            lines.append(f"{row['window']}: {row['skipped']}.")
            continue
        ahead = row.get("ahead") or []
        if not ahead:
            beaten = "No other variant ranked above it."
        else:
            named = "; ".join(
                f"{item['id']} Sharpe {item.get('sharpe')} return {item.get('total_return')}"
                for item in ahead
            )
            on_sharpe = [item["id"] for item in ahead if item.get("beat_sharpe")]
            on_return = [item["id"] for item in ahead if item.get("beat_return")]
            beaten = (
                "Variants ranked above it: " + named + ". "
                "Beat it on Sharpe: " + (", ".join(on_sharpe) if on_sharpe else "none") + ". "
                "Beat it on return: " + (", ".join(on_return) if on_return else "none") + "."
            )
        lines.append(
            f"{row['window']}: rank {row.get('rank')} of {row.get('count')}. {beaten} "
            f"Drawdown rule {row.get('rule_max_drawdown')} "
            f"selected {row.get('selected_max_drawdown')}.")
    lines.append(body.get("note") or "Research, not advice. No order is sent.")
    return "\n".join(lines) + "\n"


def render_review(body):
    lines = [
        f"# Research review {body.get('month')}",
        "",
        body.get("note") or "",
        "",
        f"Configured rule `{body.get('configured_rule')}` was not changed. "
        f"Desk hash `{body.get('config_hash')}`. Sleeve hash `{body.get('sleeve_hash')}`.",
        "",
        summary_text(body),
        "",
        "Capitals: " + ", ".join(str(int(value)) for value in body.get("capitals") or []) + ".",
        "Costs: " + ", ".join(body.get("cost_modes") or []) + ".",
        "",
    ]
    for row in body.get("windows") or []:
        lines.append(f"## {row.get('window')}")
        lines.append("")
        if row.get("skipped"):
            lines.append(row["skipped"])
            lines.append("")
            continue
        lines.append(
            f"Rule Sharpe {row.get('rule_sharpe')} return {row.get('rule_return')} "
            f"max drawdown {row.get('rule_max_drawdown')}.")
        lines.append(
            f"Selected `{row.get('selected_id')}` Sharpe {row.get('selected_sharpe')} "
            f"return {row.get('selected_return')} max drawdown {row.get('selected_max_drawdown')}.")
        lines.append("")
    if body.get("families"):
        lines.append("## Trend and dual momentum")
        lines.append("")
        lines.append("| Id | Capital | Cost | Return | Sharpe | Max DD |")
        lines.append("| --- | ---: | --- | ---: | ---: | ---: |")
        for row in body["families"]:
            lines.append(
                f"| {row['id']} | {row['capital']} | {row['cost']} | "
                f"{row.get('total_return')} | {row.get('sharpe')} | {row.get('max_drawdown')} |")
        lines.append("")
    return "\n".join(lines)


def write_review(root, body):
    directory = os.path.join(root, "reports", "review")
    os.makedirs(directory, exist_ok=True)
    stem = f"review_{body['month']}"
    json_path = os.path.join(directory, stem + ".json")
    md_path = os.path.join(directory, stem + ".md")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(body, handle, indent=2, default=str)
        handle.write("\n")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_review(body))
    return json_path, md_path
