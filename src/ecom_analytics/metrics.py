"""Metric definitions for the analytical baseline (docs/METRIC_DICTIONARY.md).

Conventions
- Money is aggregated exactly as int64 units of 1e-5 (`*_e5` columns) and only
  converted to float for ratios, display and charts.
- Ratios use `safe_ratio`: a zero denominator gives None/NaN, never 0 or inf.
- Margins are ratios of sums, never averages of line-level margins.
"""

from __future__ import annotations

import pandas as pd

from .source import MONEY_SCALE

E5 = 10**MONEY_SCALE

# Canonical discount bands on exact permille values: (label, low, high), inclusive.
# Upper edges are inclusive, matching the original notebook's `pd.cut` edges
# (right-closed), with labels that state the interval explicitly.
DISCOUNT_BANDS: tuple[tuple[str, int, int], ...] = (
    ("0%", 0, 0),
    ("(0%, 10%]", 1, 100),
    ("(10%, 20%]", 101, 200),
    ("(20%, 30%]", 201, 300),
    ("(30%, 40%]", 301, 400),
    ("> 40%", 401, 1000),
)
DISCOUNT_BAND_LABELS = tuple(b[0] for b in DISCOUNT_BANDS)

# Attributes that describe an order as a whole. Validated as constant within an
# order key on the snapshot (docs/DATA_AUDIT.md §4); checked again at run time.
ORDER_HEADER_ATTRIBUTES = (
    "customer_name",
    "segment",
    "market",
    "region",
    "country",
    "state",
    "city",
    "ship_date",
    "ship_mode",
    "order_priority",
)
ORDER_KEY_COLUMNS = ("order_id", "customer_id", "order_date")
REPEAT_WINDOW_DAYS = 365


# ------------------------------------------------------------------ helpers ---


def safe_ratio(numerator: float, denominator: float) -> float | None:
    """numerator / denominator, or None when the denominator is zero."""
    if denominator == 0:
        return None
    return numerator / denominator


def _ratio_series(num: pd.Series, den: pd.Series) -> pd.Series:
    return (num.astype(float) / den.astype(float)).where(den != 0)


def discount_band(permille: pd.Series) -> pd.Series:
    """Map exact discount permille (0..1000) to the canonical band label."""
    if (permille < 0).any() or (permille > 1000).any():
        raise ValueError("discount outside [0, 1]")
    labels = pd.Series(pd.NA, index=permille.index, dtype="object")
    for label, low, high in DISCOUNT_BANDS:
        labels[(permille >= low) & (permille <= high)] = label
    return pd.Categorical(labels, categories=DISCOUNT_BAND_LABELS, ordered=True)


# ------------------------------------------------------------------- orders ---


def header_inconsistencies(lines: pd.DataFrame) -> dict[str, int]:
    """For each order-header attribute, the number of orders with >1 value."""
    g = lines.groupby("order_key", sort=False)
    return {a: int(g[a].nunique().gt(1).sum()) for a in ORDER_HEADER_ATTRIBUTES}


def build_orders(lines: pd.DataFrame) -> pd.DataFrame:
    """One row per order key (order_id, customer_id, order_date)."""
    g = lines.groupby("order_key", sort=True)
    orders = g.agg(
        order_id=("order_id", "first"),
        customer_id=("customer_id", "first"),
        order_date=("order_date", "first"),
        **{a: (a, "first") for a in ORDER_HEADER_ATTRIBUTES},
        lines=("line_key", "size"),
        loss_lines=("is_loss_line", "sum"),
        sales_e5=("sales_e5", "sum"),
        profit_e5=("profit_e5", "sum"),
    ).reset_index()
    orders["is_loss_order"] = orders["profit_e5"] < 0
    orders["has_loss_line"] = orders["loss_lines"] > 0
    orders["days_to_ship"] = (orders["ship_date"] - orders["order_date"]).dt.days
    orders["order_year"] = orders["order_date"].dt.year
    orders["sales"] = orders["sales_e5"] / E5
    orders["profit"] = orders["profit_e5"] / E5
    return orders


# ---------------------------------------------------------------- customers ---


def build_customers(
    orders: pd.DataFrame, observation_end: pd.Timestamp | None = None
) -> pd.DataFrame:
    """One row per customer_id: an observed account, each in exactly one market (DATA_AUDIT §5)."""
    end = orders["order_date"].max() if observation_end is None else observation_end
    o = orders.sort_values(["customer_id", "order_date", "order_key"])
    g = o.groupby("customer_id", sort=True)
    c = g.agg(
        customer_name=("customer_name", "first"),
        market=("market", "first"),
        segment=("segment", "first"),
        orders=("order_key", "size"),
        first_order_date=("order_date", "min"),
        last_order_date=("order_date", "max"),
        observed_revenue_e5=("sales_e5", "sum"),
        observed_profit_e5=("profit_e5", "sum"),
    ).reset_index()
    c["is_repeat"] = c["orders"] >= 2
    c["observed_span_days"] = (c["last_order_date"] - c["first_order_date"]).dt.days

    # Repeat within 365 days of the first order: only customers whose full
    # 365-day follow-up lies inside the observation window are eligible.
    first = o.merge(c[["customer_id", "first_order_date"]], on="customer_id")
    in_window = first["order_date"] <= first["first_order_date"] + pd.Timedelta(
        days=REPEAT_WINDOW_DAYS
    )
    n_in_window = first[in_window].groupby("customer_id").size()
    c["orders_within_365d"] = c["customer_id"].map(n_in_window).fillna(0).astype(int)
    c["eligible_365d"] = c["first_order_date"] + pd.Timedelta(days=REPEAT_WINDOW_DAYS) <= end
    c["repeat_within_365d"] = c["orders_within_365d"] >= 2
    c["observed_revenue"] = c["observed_revenue_e5"] / E5
    c["observed_profit"] = c["observed_profit_e5"] / E5
    return c


# --------------------------------------------------------------------- KPIs ---


def kpis(lines: pd.DataFrame, orders: pd.DataFrame, customers: pd.DataFrame) -> dict:
    """Headline metrics. Money in exact e5 integers; ratios as floats or None."""
    sales_e5 = int(lines["sales_e5"].sum())
    profit_e5 = int(lines["profit_e5"].sum())
    n_lines = len(lines)
    n_orders = len(orders)
    n_customers = len(customers)
    eligible = customers[customers["eligible_365d"]]
    return {
        "lines": n_lines,
        "sales_e5": sales_e5,
        "profit_e5": profit_e5,
        "profit_margin": safe_ratio(profit_e5, sales_e5),
        "distinct_orders": n_orders,
        "distinct_order_ids": int(lines["order_id"].nunique()),
        "distinct_customers": n_customers,
        "aov": safe_ratio(sales_e5 / E5, n_orders),
        "mean_line_discount": safe_ratio(int(lines["discount_permille"].sum()) / 1000, n_lines),
        "loss_lines": int(lines["is_loss_line"].sum()),
        "loss_line_rate": safe_ratio(int(lines["is_loss_line"].sum()), n_lines),
        "loss_orders": int(orders["is_loss_order"].sum()),
        "loss_order_rate": safe_ratio(int(orders["is_loss_order"].sum()), n_orders),
        "orders_with_any_loss_line": int(orders["has_loss_line"].sum()),
        "repeat_customers": int(customers["is_repeat"].sum()),
        "one_order_customers": int((~customers["is_repeat"]).sum()),
        "repeat_customer_rate": safe_ratio(int(customers["is_repeat"].sum()), n_customers),
        "orders_per_customer": safe_ratio(n_orders, n_customers),
        "repeat_365d_eligible_customers": len(eligible),
        "repeat_within_365d_rate": safe_ratio(
            int(eligible["repeat_within_365d"].sum()), len(eligible)
        ),
        "mean_order_to_ship_days": safe_ratio(float(orders["days_to_ship"].sum()), n_orders),
        "observation_start": lines["order_date"].min().date().isoformat(),
        "observation_end": lines["order_date"].max().date().isoformat(),
    }


# ---------------------------------------------------------------- summaries ---


def summarise_lines(lines: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Line-grain summary for any attribute (product, discount band, geography)."""
    g = lines.groupby(keys, observed=True, sort=True)
    s = g.agg(
        lines=("line_key", "size"),
        orders=("order_key", "nunique"),
        sales_e5=("sales_e5", "sum"),
        profit_e5=("profit_e5", "sum"),
        loss_lines=("is_loss_line", "sum"),
    ).reset_index()
    s["profit_margin"] = _ratio_series(s["profit_e5"], s["sales_e5"])
    s["loss_line_rate"] = _ratio_series(s["loss_lines"], s["lines"])
    s["sales"] = s["sales_e5"] / E5
    s["profit"] = s["profit_e5"] / E5
    return s


def summarise_orders(orders: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Order-grain summary; keys must be order-header attributes."""
    bad = [k for k in keys if k not in orders.columns]
    if bad:
        raise KeyError(f"not order-level attributes: {bad}")
    g = orders.groupby(keys, observed=True, sort=True)
    s = g.agg(
        orders=("order_key", "size"),
        customers=("customer_id", "nunique"),
        sales_e5=("sales_e5", "sum"),
        profit_e5=("profit_e5", "sum"),
        loss_orders=("is_loss_order", "sum"),
    ).reset_index()
    s["profit_margin"] = _ratio_series(s["profit_e5"], s["sales_e5"])
    s["aov"] = _ratio_series(s["sales_e5"] / E5, s["orders"])
    s["loss_order_rate"] = _ratio_series(s["loss_orders"], s["orders"])
    s["sales"] = s["sales_e5"] / E5
    s["profit"] = s["profit_e5"] / E5
    return s


def order_key_sensitivity(lines: pd.DataFrame) -> dict[str, dict]:
    """Order count and AOV under the candidate keys considered in the audit."""
    sales = int(lines["sales_e5"].sum()) / E5
    out = {}
    for name, cols in {
        "order_id": ["order_id"],
        "order_id+customer_id": ["order_id", "customer_id"],
        "order_id+customer_id+order_date": list(ORDER_KEY_COLUMNS),
    }.items():
        n = int(lines.groupby(cols).ngroups)
        out[name] = {"orders": n, "aov": safe_ratio(sales, n)}
    return out
