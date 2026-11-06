"""Fixture tests for metric definitions (docs/METRIC_DICTIONARY.md).

Expected values below are computed by hand from tests/fixtures/order_lines_edge_cases.csv,
not from the code under test. Fixture layout (validated order key = id|customer|date):

  O1 US-2014-100001 AA-100014 2014-01-10  +50 / -20      mixed signs, order profit +30
  O2 US-2014-100002 AA-100014 2014-03-01  +10 / -30      mixed signs, order profit -20
  O3 US-2014-100003 AA-100012 2014-02-01  sales 0, -1.11 zero sales; same NAME as AA-100014
  O4 US-2014-100001 BB-200014 2014-06-05  +40            order_id reused by another customer
  O5 US-2014-100005 BB-200014 2014-07-07  +3 +3 -5 -4    two identical lines (kept)
  O6 US-2014-100005 BB-200014 2014-09-09  +2             same id + customer, different date
"""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd
import pytest

from ecom_analytics import metrics as m
from ecom_analytics.source import (
    SourceError,
    duplicate_line_keys,
    load_lines,
    read_source,
    repeated_business_records,
    to_scaled_int,
)

FIXTURE = Path(__file__).parent / "fixtures" / "order_lines_edge_cases.csv"


@pytest.fixture(scope="module")
def lines():
    return load_lines(FIXTURE)


@pytest.fixture(scope="module")
def orders(lines):
    return m.build_orders(lines)


@pytest.fixture(scope="module")
def customers(orders):
    return m.build_customers(orders)


@pytest.fixture(scope="module")
def k(lines, orders, customers):
    return m.kpis(lines, orders, customers)


# ----------------------------------------------------------- exact parsing ---


def test_money_is_parsed_exactly():
    s = pd.Series(["0", "-1.11", "9.3312", "1467457.29128", "-0.5", "12"])
    assert to_scaled_int(s, 5).tolist() == [0, -111000, 933120, 146745729128, -50000, 1200000]


@pytest.mark.parametrize("bad", ["inf", "-inf", "1e-3", "", "NaN", "1,000"])
def test_non_decimal_text_is_rejected_not_coerced(bad):
    with pytest.raises(SourceError):
        to_scaled_int(pd.Series(["1", bad]), 5, "profit")


def test_extra_precision_is_rejected_not_rounded():
    with pytest.raises(SourceError, match="exceed 3 decimals"):
        to_scaled_int(pd.Series(["0.2025"]), 3, "discount")


def test_totals_are_exact(k):
    assert k["lines"] == 11
    assert k["sales_e5"] == 585 * 10**5
    assert k["profit_e5"] == 4789000  # 47.89 exactly: 50-20+10-30-1.11+40+3+3-5-4+2
    assert k["profit_margin"] == pytest.approx(47.89 / 585)


# ------------------------------------------------- multi-line mixed orders ---


def test_mixed_sign_order_is_loss_only_if_order_profit_negative(orders):
    by_date = orders.set_index("order_date")
    o1 = by_date.loc[pd.Timestamp("2014-01-10")]
    o2 = by_date.loc[pd.Timestamp("2014-03-01")]
    assert (o1.lines, o1.loss_lines, o1.profit_e5, bool(o1.is_loss_order)) == (2, 1, 3000000, False)
    assert (o2.lines, o2.loss_lines, o2.profit_e5, bool(o2.is_loss_order)) == (2, 1, -2000000, True)


def test_line_and_order_loss_rates_differ(k):
    # loss lines: -20, -30, -1.11, -5, -4 -> 5 of 11
    assert (k["loss_lines"], k["loss_line_rate"]) == (5, pytest.approx(5 / 11))
    # loss orders: O2 (-20), O3 (-1.11), O5 (-3) -> 3 of 6.
    # O1 has a loss line but is not a loss order (order profit +30).
    assert (k["loss_orders"], k["loss_order_rate"]) == (3, pytest.approx(0.5))
    assert k["orders_with_any_loss_line"] == 4


# --------------------------------------------------------------- order key ---


def test_order_key_separates_reused_ids_and_dates(k, lines):
    assert k["distinct_orders"] == 6
    assert k["distinct_order_ids"] == 4
    sens = m.order_key_sensitivity(lines)
    assert sens["order_id"]["orders"] == 4
    assert sens["order_id+customer_id"]["orders"] == 5  # merges O5 and O6 (two dates)
    assert sens["order_id+customer_id+order_date"]["orders"] == 6
    assert k["aov"] == pytest.approx(585 / 6)


def test_header_attributes_consistent_within_order_key(lines):
    assert m.header_inconsistencies(lines) == dict.fromkeys(m.ORDER_HEADER_ATTRIBUTES, 0)


def test_header_inconsistency_is_detected(lines):
    broken = lines.copy()
    broken.loc[broken.index[1], "ship_mode"] = "First Class"  # O1 now has two ship modes
    assert m.header_inconsistencies(broken)["ship_mode"] == 1


# --------------------------------------------------------------- zero sales ---


def test_zero_sales_line_margin_is_null_not_inf_or_zero(lines):
    zero = lines[lines["sales_e5"] == 0]
    assert len(zero) == 1
    assert math.isnan(zero["line_margin"].iloc[0])
    assert not lines["line_margin"].isin([float("inf"), float("-inf")]).any()


def test_group_with_zero_sales_has_null_margin(orders):
    s = m.summarise_orders(orders, ["customer_id"]).set_index("customer_id")
    assert pd.isna(s.loc["AA-100012", "profit_margin"])
    assert s.loc["AA-100012", "profit_e5"] == -111000


def test_safe_ratio_zero_denominator():
    assert m.safe_ratio(5, 0) is None
    assert m.safe_ratio(0, 5) == 0


# ---------------------------------------------------------- discount bands ---


@pytest.mark.parametrize(
    ("discount", "band"),
    [
        ("0", "0%"),
        ("0.0", "0%"),
        ("0.002", "(0%, 10%]"),
        ("0.1", "(0%, 10%]"),
        ("0.101", "(10%, 20%]"),
        ("0.2", "(10%, 20%]"),
        ("0.202", "(20%, 30%]"),
        ("0.3", "(20%, 30%]"),
        ("0.301", "(30%, 40%]"),
        ("0.4", "(30%, 40%]"),
        ("0.402", "> 40%"),
        ("0.85", "> 40%"),
        ("1", "> 40%"),
    ],
)
def test_discount_band_boundaries(discount, band):
    permille = to_scaled_int(pd.Series([discount]), 3)
    assert str(m.discount_band(permille)[0]) == band


def test_discount_outside_unit_interval_rejected():
    with pytest.raises(ValueError):
        m.discount_band(pd.Series([1001]))


def test_fixture_band_counts(lines):
    counts = lines["discount_band"].value_counts().reindex(m.DISCOUNT_BAND_LABELS).tolist()
    assert counts == [2, 2, 1, 2, 2, 2]


# ------------------------------------------------------ shared customer names ---


def test_shared_names_are_not_merged(customers, k):
    assert k["distinct_customers"] == 3
    assert customers["customer_name"].nunique() == 2
    ann = customers[customers["customer_name"] == "Ann Able"].set_index("customer_id")
    assert ann.loc["AA-100014", "orders"] == 2 and ann.loc["AA-100012", "orders"] == 1
    assert set(ann["market"]) == {"Us", "Eu"}


def test_repeat_rate_by_customer_id(k):
    # AA-100014: 2 orders, AA-100012: 1, BB-200014: 3 (O4, O5, O6)
    assert (k["repeat_customers"], k["one_order_customers"]) == (2, 1)
    assert k["repeat_customer_rate"] == pytest.approx(2 / 3)


def test_365d_repeat_has_no_eligible_customers_in_short_window(k):
    # Window ends 2014-09-09; every first order is in 2014,
    # so no customer has 365 days of follow-up.
    assert k["repeat_365d_eligible_customers"] == 0
    assert k["repeat_within_365d_rate"] is None


def test_region_key_includes_market(orders):
    s = m.summarise_orders(orders, ["market", "region"])
    central = s[s["region"] == "Central"]
    assert sorted(central["market"]) == ["Eu", "Us"]  # 'Central' alone would merge them


# ----------------------------------- duplicate file vs repeated business rows ---


def test_identical_business_rows_are_kept_as_distinct_lines(lines):
    raw, _ = read_source(FIXTURE)
    assert repeated_business_records(raw) == 1  # the two identical Art G lines
    assert duplicate_line_keys(lines) == 0
    o5 = lines[(lines["order_id"] == "US-2014-100005") & (lines["order_date"] == "2014-07-07")]
    assert len(o5) == 4 and o5["line_key"].nunique() == 4


def test_loading_the_same_file_twice_is_detected(lines):
    doubled = pd.concat([lines, lines], ignore_index=True)
    assert duplicate_line_keys(doubled) == len(lines)


def test_line_key_is_deterministic_and_version_bound(lines, tmp_path):
    again = load_lines(FIXTURE)
    assert again["line_key"].tolist() == lines["line_key"].tolist()
    version = lines.attrs["source"].version
    assert lines["line_key"].iloc[0] == f"{version}:000001"
    # A different file version yields different keys even for identical rows.
    other = tmp_path / "other.csv"
    other.write_text(FIXTURE.read_text() + FIXTURE.read_text().splitlines()[1] + "\n")
    assert load_lines(other)["line_key"].iloc[0] != lines["line_key"].iloc[0]


# ----------------------------------------------------------- order-to-ship ---


def test_order_to_ship_days(orders, k):
    assert sorted(orders["days_to_ship"]) == [0, 1, 2, 4, 4, 5]
    assert k["mean_order_to_ship_days"] == pytest.approx(16 / 6)
