"""Python vs revised SQL agreement, run OFFLINE on DuckDB.

This proves the SQL text and the Python definitions agree on the fixture and on
the snapshot. It is not evidence that the SQL runs on Snowflake (contract §6).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from ecom_analytics import metrics as m
from ecom_analytics.offline_sql import OfflineSql, parse_named_statements
from ecom_analytics.source import SNAPSHOT_PATH, load_lines

FIXTURE = Path(__file__).parent / "fixtures" / "order_lines_edge_cases.csv"
E5 = Decimal(10**5)


def e5(v) -> int:
    """SQL DECIMAL/float -> exact e5 int (DECIMAL sums come back as Decimal or float)."""
    return int((Decimal(str(v)) * E5).to_integral_value())


@pytest.fixture(scope="module", params=["fixture", "snapshot"])
def case(request):
    path = FIXTURE if request.param == "fixture" else SNAPSHOT_PATH
    lines = load_lines(path)
    orders = m.build_orders(lines)
    customers = m.build_customers(orders)
    sql = OfflineSql(path)
    yield {
        "lines": lines,
        "orders": orders,
        "customers": customers,
        "sql": sql,
        "k": m.kpis(lines, orders, customers),
    }
    sql.close()


def test_statement_parser_finds_all_queries():
    from ecom_analytics.offline_sql import QUERIES_PATH

    names = list(parse_named_statements(QUERIES_PATH.read_text()))
    assert names[:2] == ["view_order_lines", "view_orders"]
    assert {
        "kpi_overview",
        "top_customers_by_sales",
        "discount_band_impact",
        "regional_performance",
        "bottom_states_by_profit",
        "repeat_customers",
    } <= set(names)


def test_kpi_overview(case):
    k, row = case["k"], case["sql"].query("kpi_overview").iloc[0]
    assert int(row["lines"]) == k["lines"]
    assert e5(row["sales"]) == k["sales_e5"]
    assert e5(row["profit"]) == k["profit_e5"]
    assert int(row["distinct_orders"]) == k["distinct_orders"]
    assert int(row["distinct_order_ids"]) == k["distinct_order_ids"]
    assert int(row["distinct_customers"]) == k["distinct_customers"]
    assert int(row["loss_lines"]) == k["loss_lines"]
    assert int(row["loss_orders"]) == k["loss_orders"]
    for col, key in [
        ("profit_margin", "profit_margin"),
        ("aov", "aov"),
        ("loss_line_rate", "loss_line_rate"),
        ("loss_order_rate", "loss_order_rate"),
        ("mean_order_to_ship_days", "mean_order_to_ship_days"),
    ]:
        assert float(row[col]) == pytest.approx(k[key], rel=1e-12), col


def test_discount_bands(case):
    py = m.summarise_lines(case["lines"], ["discount_band"])
    sq = case["sql"].query("discount_band_impact")
    assert [str(b) for b in py["discount_band"]] == sq["discount_band"].tolist()
    assert py["lines"].tolist() == sq["lines"].astype(int).tolist()
    assert py["sales_e5"].tolist() == [e5(v) for v in sq["sales"]]
    assert py["profit_e5"].tolist() == [e5(v) for v in sq["profit"]]
    assert py["loss_lines"].tolist() == sq["loss_lines"].astype(int).tolist()


def test_category(case):
    py = m.summarise_lines(case["lines"], ["category"]).set_index("category")
    sq = case["sql"].query("category_performance").set_index("category")
    assert set(py.index) == set(sq.index)
    for cat in py.index:
        assert py.loc[cat, "profit_e5"] == e5(sq.loc[cat, "profit"])
        assert py.loc[cat, "lines"] == int(sq.loc[cat, "lines"])


def test_regional_on_market_region(case):
    py = m.summarise_orders(case["orders"], ["market", "region"]).set_index(["market", "region"])
    sq = case["sql"].query("regional_performance").set_index(["market", "region"])
    assert set(py.index) == set(sq.index)
    for key in py.index:
        assert py.loc[key, "orders"] == int(sq.loc[key, "orders"])
        assert py.loc[key, "customers"] == int(sq.loc[key, "customers"])
        assert py.loc[key, "profit_e5"] == e5(sq.loc[key, "profit"])
        assert py.loc[key, "loss_order_rate"] == pytest.approx(
            float(sq.loc[key, "loss_order_rate"])
        )


def test_top_customers_by_customer_id(case):
    c = case["customers"].sort_values(
        ["observed_revenue_e5", "customer_id"], ascending=[False, True]
    )
    sq = case["sql"].query("top_customers_by_sales")
    n = len(sq)
    assert c["customer_id"].head(n).tolist() == sq["customer_id"].tolist()
    assert c["observed_revenue_e5"].head(n).tolist() == [e5(v) for v in sq["observed_revenue"]]
    assert c["orders"].head(n).tolist() == sq["orders"].astype(int).tolist()


def test_bottom_states_on_country_state(case):
    py = (
        m.summarise_orders(case["orders"], ["country", "state"])
        .sort_values(["profit_e5", "country", "state"])
        .head(10)
    )
    sq = case["sql"].query("bottom_states_by_profit")
    assert list(zip(py["country"], py["state"], strict=True)) == list(
        zip(sq["country"], sq["state"], strict=True)
    )
    assert py["profit_e5"].tolist() == [e5(v) for v in sq["profit"]]


def test_repeat_customers(case):
    k, row = case["k"], case["sql"].query("repeat_customers").iloc[0]
    assert int(row["customers"]) == k["distinct_customers"]
    assert int(row["repeat_customers"]) == k["repeat_customers"]
    assert int(row["one_order_customers"]) == k["one_order_customers"]


def test_order_id_reuse(case):
    orders = case["orders"]
    per_id = orders.groupby("order_id").size()
    row = case["sql"].query("order_id_reuse").iloc[0]
    assert int(row["reused_order_ids"]) == int((per_id > 1).sum())
    assert int(row["orders_involved"]) == int(per_id[per_id > 1].sum())
