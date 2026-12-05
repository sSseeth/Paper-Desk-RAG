"""Long-horizon helpers. Synthetic series only. No network."""
import os

from sakibdesk.backtest.longhorizon import (
    CITATION,
    CURRENT_CADENCE,
    CURRENT_ID,
    clip_points,
    compound_series,
    evidence_note,
    parse_column_text,
    parse_portfolio_text,
    recommend_horizon,
    years_before,
)
from sakibdesk.config import Config
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HASH = "2df03f83726ac139"

PORTFOLIO = """
This file was created using the 202609 CRSP database.

  Value Weight Returns -- Monthly
,Lo PRIOR,Hi PRIOR
192701, 1.00, 2.00
192702, -99.99, 3.00

  Average Equal Weighted Returns -- Monthly
,Lo PRIOR,Hi PRIOR
192701, 4.00, 5.00

  Average Value Weighted Returns -- Annual
,Lo PRIOR,Hi PRIOR
1927, 10.00, 40.00

  Value-Weighted Average of Prior Returns
192701, 9.00, 9.00
"""

FACTORS = """
,Mkt-RF,SMB,HML,RF
192701, 1.00, 0.10, 0.10, 0.25
192702, -2.00, 0.10, 0.10, 0.25

  Annual
,Mkt-RF,SMB,HML,RF
1927, 12.00, 1.00, 1.00, 3.00
"""


def test_parser_keeps_the_top_decile_and_drops_annual_rows():
    books = parse_portfolio_text(PORTFOLIO)
    assert books["vw_monthly"] == [("192701", 0.02), ("192702", 0.03)]
    assert books["ew_monthly"] == [("192701", 0.05)]
    assert "vw_daily" not in books
    joined = [token for token, _value in books["vw_monthly"]]
    assert "1927" not in joined
    market = parse_column_text(FACTORS, "Mkt-RF")
    rf = parse_column_text(FACTORS, "RF")
    assert market == [("192701", 0.01), ("192702", -0.02)]
    assert rf[0] == ("192701", 0.0025)
    assert Config(ROOT).config_hash == HASH


def test_hundred_year_window_is_truncated_to_the_file():
    points = [("192701", 0.01), ("197609", 0.01), ("202609", 0.01)]
    end = date(2026, 9, 30)
    kept, window = clip_points(points, end, 100)
    assert kept[0][0] == "192701"
    assert window["truncated"] is True
    assert window["requested_start"] == "1926-09-30"
    kept_50, window_50 = clip_points(points, end, 50)
    assert kept_50[0][0] == "197609"
    assert window_50["requested_start"] == "1976-09-30"
    assert window_50["truncated"] is False
    assert years_before(date(2024, 2, 29), 2) == date(2022, 2, 28)


def test_monthly_fee_is_not_charged_on_every_daily_point():
    points = [("19760102", 0.0), ("19760105", 0.0), ("19760202", 0.0)]
    stats = compound_series(points, 100.0, 0.0, 1.0, "monthly", 252)
    assert stats["trades"] == 2
    assert stats["total_fees"] == 2.0
    assert stats["end_value"] == 98.0


def test_recommendation_stays_unless_both_spans_agree():
    def row(variant, cadence, sharpe, ret, years_label="x"):
        return {
            "variant": variant, "cadence": cadence,
            "cadence_label": cadence, "capital": 2000.0, "cost": "no_fee",
            "sharpe": sharpe, "total_return": ret, "max_drawdown": 0.2,
        }
    current = row(CURRENT_ID, CURRENT_CADENCE, 0.8, 1.0)
    better = row("rot_n3_lb60_none", "monthly", 1.2, 1.5)
    weak = row("rot_n3_lb60_none", "monthly", 0.7, 2.0)
    primary = [current, better]
    confirm = [row(CURRENT_ID, CURRENT_CADENCE, 0.9, 0.4), better]
    decision = recommend_horizon(25, primary, 10, confirm)
    assert decision["action"] == "change"
    assert decision["variant"] == "rot_n3_lb60_none"
    refused = recommend_horizon(25, primary, 10, [row(CURRENT_ID, CURRENT_CADENCE, 0.9, 0.4), weak])
    assert refused["action"] == "stay"
    assert "does not also lead the 10-year span" in refused["sentence"]
    stay = recommend_horizon(25, [current, weak], 10, [current, weak])
    assert stay["action"] == "stay"
    assert CITATION["computed"] is False
    assert "0.40%" in evidence_note(None, None, None, None, False)
    note = evidence_note(
        {"total_return": 2.0}, {"total_return": 1.0},
        {"total_return": 3.0}, {"total_return": 1.5}, True)
    assert "beat the CRSP market" in note
    assert "0.40%" in note
