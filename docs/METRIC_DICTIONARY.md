# Metric Dictionary

Calculation version **1.0.0** (`src/ecom_analytics/__init__.py`). Implemented in
`src/ecom_analytics/metrics.py` (Python) and `sql/business_queries.sql` (SQL). The two agree on
the fixture and on the snapshot (`tests/test_sql_parity.py`, run offline on DuckDB). Reference values
are in `baselines/superstore_baseline.v1.json`. The evidence behind the keys is in
[DATA_AUDIT.md](DATA_AUDIT.md).

Any change to a definition below requires bumping the calculation version, regenerating the
baseline (`make baseline`) and recording the change in the change log at the end of this file.

## Common conventions

| Topic | Rule |
|-------|------|
| Observation window | 2011-01-01 to 2014-12-31: the min and max `order_date` in the snapshot. The data is a replayed historical sample, not live data. |
| Date basis | `order_date` for every time-based metric unless stated otherwise. `ship_date` is used only for order-to-ship duration. Dates have no time or time zone. |
| Currency | **Not documented** by any available source. Values are reported in "source currency units". No conversion is applied, and markets are summed as-is. |
| Money precision | `sales` is an integer in the snapshot (rounded upstream; original decimals are unrecoverable). `profit` has ≤ 5 dp. Sums are exact fixed-point (`*_e5` = units of 0.00001) in Python and `DECIMAL(18,5)` in SQL. |
| Ratios | Ratio of sums, never a mean of row-level ratios. A zero denominator gives **null** (Python `None`/`NaN`, SQL `NULLIF`), never 0 and never ±∞. |
| Line | One row of the snapshot. Key `line_key` = `<source version>:<row number>` (see DATA_AUDIT §3.3). |
| Order | Selected analytical order key **(`order_id`, `customer_id`, `order_date`)**, supported by observed consistency; the source's own order semantics remain uncertain. `order_id` alone is not used as an order key. |
| Customer | `customer_id`: an **observed customer account**, not a proven individual person. Each id appears in exactly one market (checked: 0 of 4,873 span markets), so results are per market-level account. Names are never keys. |
| Geography | Market: `market`. Region: (`market`, `region`). State: (`country`, `state`). City: (`country`, `state`, `city`). |
| Filters | None. All 51,290 lines are included, including the zero-sales line and identical repeated lines. |

## Metrics

### Sales
- **Definition:** sum of `sales` over the lines in scope.
- **Grain:** line. **Unit:** source currency units. **Filters:** none.
- **Zero handling:** zero-sales lines are included (1 line in the snapshot).
- **Caveat:** sales are integers in this dataset version. Totals are exact *for this file*, but each line was rounded or truncated upstream by an unknown method.
- **Baseline:** 12,642,905.

### Dataset-reported profit
- **Definition:** sum of the `profit` column as supplied.
- **Grain:** line. **Unit:** source currency units.
- **Not** called gross profit, operating profit or contribution: no available source documents what costs it deducts. It can be negative per line and is never recomputed.
- **Baseline:** 1,467,457.29128.

### Aggregate profit margin
- **Definition:** Σ dataset-reported profit ÷ Σ sales, over the same set of lines.
- **Grain:** any grouping; computed from the group's sums. **Unit:** fraction (shown as %).
- **Denominator:** sales. **Zero handling:** null if Σ sales = 0.
- **Not** the mean of `profit_margin`. The original notebook's threshold table averaged line margins, so each line counted equally regardless of size. The legacy column `profit_margin` was also a **percentage** in the lost upstream file and a **fraction** in the current one (DATA_AUDIT §2.3).
- **Baseline:** 0.116069628877 (11.61%).

### Distinct orders
- **Definition:** count of distinct selected order keys (`order_id`, `customer_id`, `order_date`).
- **Grain:** order. **Filters:** none.
- **Sensitivity:** 25,035 using `order_id` only; 25,753 using (`order_id`, `customer_id`); **25,754** using the selected key.
- **Baseline:** 25,754.

### Average order value (AOV)
- **Definition:** Σ sales ÷ distinct orders.
- **Grain:** order. **Unit:** source currency units per order.
- **Zero handling:** null if there are no orders.
- **Baseline:** 490.910344024229. The original 505.01 used the `order_id` count.

### Loss-making line rate
- **Definition:** lines with dataset-reported profit < 0 ÷ all lines.
- **Grain:** line. **Zero handling:** profit = 0 is **not** a loss (668 such lines). Null if there are no lines.
- **Note:** this is what the original notebook printed as "Loss Order Rate".
- **Baseline:** 12,544 / 51,290 = 0.244570091636.

### Loss-making order rate
- **Definition:** orders whose summed profit (over their lines) is < 0 ÷ distinct orders. It is calculated only after lines are aggregated to the validated order key.
- **Grain:** order. **Zero handling:** order profit = 0 is not a loss.
- **Not** "orders containing at least one loss-making line". That is reported separately as `orders_with_any_loss_line` (7,676).
- **Applicability:** only for order-level attributes (market, region, country, state, city, segment, ship mode, year). Discount and product are line attributes, and one order can mix them, so those views report the line rate instead.
- **Baseline:** 6,314 / 25,754 = 0.245165799487.

### Observed customer revenue
- **Definition:** Σ sales per `customer_id` within the observation window.
- **Grain:** customer account.
- **Not** customer lifetime value. There is no forecast, retention model, discounting or cost model, and accounts are market-scoped.
- **Baseline:** mean 2,594.48 per account. The top 20% of accounts account for 50.5% of observed revenue.

### Repeat-customer rate
- **Definition:** customer accounts with ≥ 2 distinct validated orders in the window ÷ customer accounts with ≥ 1 order.
- **Grain:** customer account. **Date basis:** `order_date`.
- **Censoring:** a customer first seen near the window end had less time to return, so this rate is biased by the window length. Always report it alongside the 365-day rate below.
- **Baseline:** 4,447 / 4,873 = 0.912579519803.

### Repeat within 365 days *(supplementary)*
- **Definition:** among *eligible* accounts, the share with ≥ 2 distinct orders dated ≤ first order date + 365 days. Eligible means first order date + 365 days ≤ window end, i.e. first order on or before **2013-12-31**, so the full follow-up period is observed. Accounts without a full 365-day follow-up (245, first seen in 2014) are **excluded**, not counted as non-repeaters. The first order counts, so a second distinct order on the same day qualifies.
- **Denominator:** eligible accounts (4,628). **Zero handling:** null if no account is eligible.
- **Baseline:** 0.642178046672.

### Discount bands
- **Definition:** canonical bands on the exact discount value (≤ 3 dp; Python compares integer permille, SQL compares `DECIMAL(6,3)`). Upper edges are inclusive:

  | Band | Discount range |
  |------|----------------|
  | `0%` | d = 0 |
  | `(0%, 10%]` | 0 < d ≤ 0.10 |
  | `(10%, 20%]` | 0.10 < d ≤ 0.20 |
  | `(20%, 30%]` | 0.20 < d ≤ 0.30 |
  | `(30%, 40%]` | 0.30 < d ≤ 0.40 |
  | `> 40%` | d > 0.40 |

- **Boundary values present in the data:** 0.002 → `(0%, 10%]`; 0.1 → `(0%, 10%]`; 0.2 → `(10%, 20%]`; 0.202 → `(20%, 30%]`; 0.3 → `(20%, 30%]`; 0.4 → `(30%, 40%]`; 0.402 and 0.602 → `> 40%`.
- **"High discount"** means d > 0.30, matching the bands. The original notebook used d ≥ 0.30, which included 340 lines its own bands placed in "21-30%".
- **Legacy fields** (raw only, not used in metrics): `discount_bin` (upstream; also upper-inclusive, but merges 0% with 0.2% and merges everything above 30%) and `discount_band` (from the original notebook). See DATA_AUDIT §8.
- **Mean line discount:** the unweighted mean of line discounts (0.14290754533). It is not weighted by sales.

### Order-to-ship duration
- **Definition:** `ship_date` − `order_date` in whole calendar days, per validated order. Both dates are constant within an order on the snapshot.
- **Grain:** order. **Unit:** days. **Zero handling:** 0 = shipped the same day (a valid value, not missing).
- **Range in the snapshot:** 0–7 days. By ship mode: Same Day 0–1, First Class 1–3, Second Class 2–5, Standard Class 4–7.
- **Baseline:** mean 3.96652947115 days.

## SQL portability

`sql/business_queries.sql` uses a portable subset intended for Snowflake. **As of Phase 1 it has
only been run on DuckDB 1.5.6, offline.** DuckDB serves solely for SQL and fixture checks; it is not a
substitute for Snowflake, and these runs are not Snowflake evidence. Known dialect points:

| Construct | DuckDB (verified) | Snowflake (expected, **not verified**) | Mitigation in this SQL |
|-----------|-------------------|----------------------------------------|------------------------|
| `DECIMAL / DECIMAL` | returns `DOUBLE` | returns `NUMBER` with derived scale | Compare ratios with a relative tolerance; compare money exactly |
| `DATE - DATE` | `BIGINT` days | integer days | Only used for order-to-ship days |
| Aggregate `FILTER (WHERE …)` | supported | not supported | Not used; `SUM(CASE …)` instead |
| Date → text | ISO by default | depends on `DATE_OUTPUT_FORMAT` | No string-concatenated keys; `GROUP BY` on columns |
| Unquoted identifier case | case-insensitive, preserves case | folds to upper case | No quoted identifiers |
| `CREATE OR REPLACE VIEW` | supported | supported | Views `order_lines`, `orders` |
| `NULLIF(x, 0)` division | null | null | Used for every ratio |
| NULL ordering, collation | DuckDB defaults | Snowflake defaults | Every `ORDER BY` has deterministic tie-breakers; no NULL sort keys |
| CSV ingestion | `read_csv(all_varchar)` in the test harness | `COPY INTO` (later phase) | Every column is CAST explicitly in `order_lines` |

## Change log

| Version | Date | Change |
|---------|------|--------|
| 1.0.0 | 2026-11-07 | First definitions: selected analytical order key, customer-account key, geographic keys, canonical discount bands, exact money, safe division |
