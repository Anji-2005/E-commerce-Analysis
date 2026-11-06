"""Build / verify the machine-readable analytical baseline.

    PYTHONPATH=src python -m ecom_analytics.baseline            # write
    PYTHONPATH=src python -m ecom_analytics.baseline --check    # verify committed file

The artifact is deterministic (no timestamps): re-running on the same source
and calculation version reproduces it byte for byte. Later phases reconcile
Snowflake/dbt outputs against it.
"""

from __future__ import annotations

import argparse
import json
import numbers
import sys
from pathlib import Path

import pandas as pd

from . import CALCULATION_VERSION
from . import metrics as m
from .source import MONEY_SCALE, REPO_ROOT, SNAPSHOT_RELPATH, load_snapshot

BASELINE_PATH = REPO_ROOT / "baselines" / "superstore_baseline.v1.json"
RATIO_DIGITS = 12

# Values printed by the original notebook (saved outputs of cells 10-12 at commit
# 1f9d418, identical to origin/main 53e9eb7). Preserved verbatim; never recomputed.
ORIGINAL_REPORTED = {
    "source": "notebooks/ecommerce_analysis.ipynb saved outputs, cells 10-12, commit 1f9d418",
    "status": "provisional - preserved unchanged for comparison; see reconciliation",
    "values": {
        "Total Sales": "$12,642,905.00",
        "Total Profit": "$1,467,457.29",
        "Profit Margin": "11.61%",
        "Total Orders": "25,035",
        "Total Customers": "4,873",
        "Average Order Value": "$505.01",
        "Average Discount": "14.29%",
        "Loss-Making Rows": "12,544",
        "Loss Order Rate": "24.46%",
        "Repeat Customers": "4,447",
        "One-Time Customers": "426",
        "Repeat Customer Rate": "91.26%",
        "Average Orders per Customer": "5.28",
        "Average Customer Sales": "$2,594.48",
        "Average Customer Profit": "$301.14",
        "High Discount Summary (30%+) rows": "10701",
        "High Discount Summary (30%+) sales": "1736615",
        "High Discount Summary (30%+) profit": "-813212.3229799999",
        "High Discount Summary (30%+) profit_margin_%": "-46.82743860786645",
        "Correlation between Discount and Profit": "-0.3165",
    },
}


def money(e5: int) -> str:
    """Exact decimal string from e5 units, e.g. 146745729128 -> '1467457.29128'."""
    sign = "-" if e5 < 0 else ""
    whole, frac = divmod(abs(int(e5)), 10**MONEY_SCALE)
    return f"{sign}{whole}.{frac:0{MONEY_SCALE}d}"


def ratio(x: float | None) -> float | None:
    if x is None or pd.isna(x):
        return None
    return round(float(x), RATIO_DIGITS)


def _records(df: pd.DataFrame, keys: list[str], extra: list[str]) -> list[dict]:
    out = []
    for row in df.to_dict("records"):
        rec = {
            k: (int(row[k]) if isinstance(row[k], numbers.Integral) else str(row[k])) for k in keys
        }
        for col in extra:
            v = row[col]
            if col.endswith("_e5"):
                rec[col[:-3]] = money(v)
            elif isinstance(v, float) or v is None:
                rec[col] = ratio(v)
            else:
                rec[col] = int(v)
        out.append(rec)
    return out


LINE_COLS = [
    "lines",
    "orders",
    "sales_e5",
    "profit_e5",
    "profit_margin",
    "loss_lines",
    "loss_line_rate",
]
ORDER_COLS = [
    "orders",
    "customers",
    "sales_e5",
    "profit_e5",
    "profit_margin",
    "aov",
    "loss_orders",
    "loss_order_rate",
]


def build_baseline(lines: pd.DataFrame | None = None) -> dict:
    lines = load_snapshot() if lines is None else lines
    info = lines.attrs["source"]
    orders = m.build_orders(lines)
    customers = m.build_customers(orders)
    k = m.kpis(lines, orders, customers)

    totals = {
        "lines": k["lines"],
        "sales": money(k["sales_e5"]),
        "dataset_reported_profit": money(k["profit_e5"]),
        "aggregate_profit_margin": ratio(k["profit_margin"]),
        "distinct_orders": k["distinct_orders"],
        "distinct_order_ids": k["distinct_order_ids"],
        "aov": ratio(k["aov"]),
        "mean_line_discount": ratio(k["mean_line_discount"]),
        "loss_making_lines": k["loss_lines"],
        "loss_making_line_rate": ratio(k["loss_line_rate"]),
        "loss_making_orders": k["loss_orders"],
        "loss_making_order_rate": ratio(k["loss_order_rate"]),
        "orders_with_any_loss_line": k["orders_with_any_loss_line"],
        "distinct_customers": k["distinct_customers"],
        "repeat_customers": k["repeat_customers"],
        "one_order_customers": k["one_order_customers"],
        "repeat_customer_rate": ratio(k["repeat_customer_rate"]),
        "orders_per_customer": ratio(k["orders_per_customer"]),
        "mean_observed_revenue_per_customer": ratio(
            k["sales_e5"] / 10**MONEY_SCALE / k["distinct_customers"]
        ),
        "repeat_365d_eligible_customers": k["repeat_365d_eligible_customers"],
        "repeat_within_365d_rate": ratio(k["repeat_within_365d_rate"]),
        "mean_order_to_ship_days": ratio(k["mean_order_to_ship_days"]),
        "observation_start": k["observation_start"],
        "observation_end": k["observation_end"],
    }

    above_30 = lines[lines["discount_permille"] > 300]
    segments = {
        "by_category": _records(m.summarise_lines(lines, ["category"]), ["category"], LINE_COLS),
        "by_discount_band": _records(
            m.summarise_lines(lines, ["discount_band"]), ["discount_band"], LINE_COLS
        ),
        "by_category_discount_band": _records(
            m.summarise_lines(lines, ["category", "discount_band"]),
            ["category", "discount_band"],
            LINE_COLS,
        ),
        "by_market": _records(m.summarise_orders(orders, ["market"]), ["market"], ORDER_COLS),
        "by_market_region": _records(
            m.summarise_orders(orders, ["market", "region"]), ["market", "region"], ORDER_COLS
        ),
        "by_segment": _records(m.summarise_orders(orders, ["segment"]), ["segment"], ORDER_COLS),
        "by_order_year": _records(
            m.summarise_orders(orders, ["order_year"]), ["order_year"], ORDER_COLS
        ),
        "by_ship_mode_days_to_ship": [
            {
                "ship_mode": str(r.ship_mode),
                "orders": int(r.orders),
                "min": int(r.min),
                "mean": ratio(r.mean),
                "max": int(r.max),
            }
            for r in orders.groupby("ship_mode")["days_to_ship"]
            .agg(orders="size", min="min", mean="mean", max="max")
            .reset_index()
            .itertuples()
        ],
        "discount_above_30pct": {
            "definition": "discount > 0.30 (bands '(30%, 40%]' and '> 40%')",
            "lines": len(above_30),
            "sales": money(int(above_30["sales_e5"].sum())),
            "profit": money(int(above_30["profit_e5"].sum())),
            "profit_margin": ratio(
                m.safe_ratio(int(above_30["profit_e5"].sum()), int(above_30["sales_e5"].sum()))
            ),
        },
    }

    state = m.summarise_orders(orders, ["country", "state"])
    segments["bottom_10_country_state_by_profit"] = _records(
        state.sort_values(["profit_e5", "country", "state"]).head(10),
        ["country", "state"],
        ORDER_COLS,
    )
    segments["top_10_country_state_by_profit"] = _records(
        state.sort_values(["profit_e5", "country", "state"], ascending=[False, True, True]).head(
            10
        ),
        ["country", "state"],
        ORDER_COLS,
    )

    retention_by_market = (
        customers.groupby("market")
        .agg(
            customers=("customer_id", "size"),
            repeat_customers=("is_repeat", "sum"),
            eligible_365d=("eligible_365d", "sum"),
        )
        .reset_index()
    )
    rep365 = customers[customers["eligible_365d"]].groupby("market")["repeat_within_365d"].sum()
    segments["retention_by_market"] = [
        {
            "market": r.market,
            "customers": int(r.customers),
            "repeat_customer_rate": ratio(r.repeat_customers / r.customers),
            "repeat_365d_eligible_customers": int(r.eligible_365d),
            "repeat_within_365d_rate": ratio(
                m.safe_ratio(int(rep365.get(r.market, 0)), int(r.eligible_365d))
            ),
        }
        for r in retention_by_market.itertuples()
    ]

    corr = float(lines["discount"].corr(lines["profit"]))
    original_30 = lines[lines["discount_permille"] >= 300]
    reconciliation = [
        {
            "metric": "Total Orders",
            "original": "25,035",
            "corrected": k["distinct_orders"],
            "status": "changed",
            "reason": "Original counted distinct order_id. 659 order_ids are reused by different "
            "customers on different dates (distinct transactions); the validated order key "
            "is (order_id, customer_id, order_date). See DATA_AUDIT §4.",
        },
        {
            "metric": "Average Order Value",
            "original": "$505.01",
            "corrected": ratio(k["aov"]),
            "status": "changed",
            "reason": "Same sales divided by the corrected order count.",
        },
        {
            "metric": "Loss Order Rate",
            "original": "24.46%",
            "corrected": {
                "loss_making_line_rate": ratio(k["loss_line_rate"]),
                "loss_making_order_rate": ratio(k["loss_order_rate"]),
            },
            "status": "relabelled",
            "reason": "Original value is loss-making LINES / lines (12,544 / 51,290), not orders. "
            "Order-level rate is computed after summing profit per validated order key.",
        },
        {
            "metric": "Repeat Customer Rate",
            "original": "91.26%",
            "corrected": ratio(k["repeat_customer_rate"]),
            "status": "unchanged value, qualified",
            "reason": "Same value with customer_id as key. It is censored by a 4-year window; the "
            "365-day repeat rate for eligible customers is reported alongside.",
        },
        {
            "metric": "Average Orders per Customer",
            "original": "5.28",
            "corrected": ratio(k["orders_per_customer"]),
            "status": "changed (rounding-level)",
            "reason": "Uses the validated order key (one same-customer order_id spans two dates).",
        },
        {
            "metric": "Average Customer Sales",
            "original": "$2,594.48",
            "corrected": totals["mean_observed_revenue_per_customer"],
            "status": "relabelled",
            "reason": "Historical sales per market-scoped customer account in the window; not CLV.",
        },
        {
            "metric": "High Discount Summary (30%+)",
            "original": "rows 10701 (discount >= 0.30)",
            "corrected": {
                "lines_discount_gt_30pct": len(above_30),
                "lines_discount_ge_30pct_reproduced": len(original_30),
            },
            "status": "boundary aligned",
            "reason": "Original used >= 0.30 while its own bands put 0.30 in '21-30%'. Canonical "
            "bands are upper-inclusive, so the high-discount group is discount > 0.30.",
        },
        {
            "metric": "Correlation between Discount and Profit",
            "original": "-0.3165",
            "corrected": ratio(corr),
            "status": "unchanged value, qualified",
            "reason": "Line-level Pearson correlation; sensitive to outliers and not causal.",
        },
    ]

    return {
        "artifact": "superstore_analytical_baseline",
        "schema_version": 1,
        "calculation_version": CALCULATION_VERSION,
        "source": {
            "path": SNAPSHOT_RELPATH,
            "sha256_lf_normalised": info.sha256,
            "version": info.version,
            "rows": info.rows,
        },
        "conventions": {
            "money": "exact decimal strings (5 dp) from fixed-point sums; currency undocumented",
            "ratios": f"floats rounded to {RATIO_DIGITS} dp; null when the denominator is zero",
            "line_key": "'<source version>:<1-based data row number>'",
            "order_key": "(order_id, customer_id, order_date)",
            "customer_key": "customer_id (market-scoped account; not a verified person)",
            "region_key": "(market, region)",
            "state_key": "(country, state)",
            "discount_bands": [
                {"label": lbl, "min_discount": lo / 1000, "max_discount_inclusive": hi / 1000}
                for lbl, lo, hi in m.DISCOUNT_BANDS
            ],
        },
        "order_header_inconsistencies": m.header_inconsistencies(lines),
        "order_key_sensitivity": {
            k2: {"orders": v["orders"], "aov": ratio(v["aov"])}
            for k2, v in m.order_key_sensitivity(lines).items()
        },
        "totals": totals,
        "segments": segments,
        "original_reported": ORIGINAL_REPORTED,
        "reconciliation_to_original": reconciliation,
    }


def render(baseline: dict) -> str:
    return json.dumps(baseline, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Write or verify the analytical baseline artifact.")
    p.add_argument("--check", action="store_true", help="fail if the committed file differs")
    p.add_argument("--output", type=Path, default=BASELINE_PATH)
    args = p.parse_args(argv)
    text = render(build_baseline())
    if args.check:
        current = args.output.read_text(encoding="utf-8") if args.output.exists() else ""
        if current != text:
            print(
                f"baseline differs from {args.output} - run `make baseline` and review",
                file=sys.stderr,
            )
            return 1
        print(f"baseline OK: {args.output.relative_to(REPO_ROOT)} reproduces exactly")
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    print(f"wrote {args.output.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
