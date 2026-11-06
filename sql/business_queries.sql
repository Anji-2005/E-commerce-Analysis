-- =====================================================================
-- Superstore business queries - revised (calculation version 1.0.0)
--
-- Definitions: docs/METRIC_DICTIONARY.md. Original version: git 53e9eb7.
-- Changes from the original are listed in docs/DATA_AUDIT.md §8.
--
-- Input relation: superstore_cleaned (the immutable snapshot, any column
-- types; everything is CAST below).
--
-- Dialect: portable subset intended for Snowflake. As of Phase 1 it has
-- been executed ONLY on DuckDB 1.5.6 (offline parity tests,
-- tests/test_sql_parity.py). That is not evidence that it runs on
-- Snowflake; see docs/METRIC_DICTIONARY.md "SQL portability".
--
-- Each statement is preceded by "-- name: <id>" so tests can run it.
-- =====================================================================


-- name: view_order_lines
-- One row per source line, typed. Money as exact DECIMAL; no line is dropped.
CREATE OR REPLACE VIEW order_lines AS
SELECT
    order_id,
    customer_id,
    customer_name,
    segment,
    market,
    region,
    country,
    state,
    city,
    product_id,
    category,
    sub_category,
    ship_mode,
    order_priority,
    CAST(order_date AS DATE)              AS order_date,
    CAST(ship_date AS DATE)               AS ship_date,
    CAST(sales AS DECIMAL(18, 5))         AS sales,
    CAST(profit AS DECIMAL(18, 5))        AS profit,
    CAST(discount AS DECIMAL(6, 3))       AS discount,
    CAST(quantity AS INTEGER)             AS quantity,
    CASE WHEN CAST(profit AS DECIMAL(18, 5)) < 0 THEN 1 ELSE 0 END AS is_loss_line,
    -- Canonical bands: upper edges inclusive; exact DECIMAL comparison.
    CASE
        WHEN CAST(discount AS DECIMAL(6, 3)) = 0     THEN '0%'
        WHEN CAST(discount AS DECIMAL(6, 3)) <= 0.100 THEN '(0%, 10%]'
        WHEN CAST(discount AS DECIMAL(6, 3)) <= 0.200 THEN '(10%, 20%]'
        WHEN CAST(discount AS DECIMAL(6, 3)) <= 0.300 THEN '(20%, 30%]'
        WHEN CAST(discount AS DECIMAL(6, 3)) <= 0.400 THEN '(30%, 40%]'
        ELSE '> 40%'
    END AS discount_band,
    CASE
        WHEN CAST(discount AS DECIMAL(6, 3)) = 0     THEN 1
        WHEN CAST(discount AS DECIMAL(6, 3)) <= 0.100 THEN 2
        WHEN CAST(discount AS DECIMAL(6, 3)) <= 0.200 THEN 3
        WHEN CAST(discount AS DECIMAL(6, 3)) <= 0.300 THEN 4
        WHEN CAST(discount AS DECIMAL(6, 3)) <= 0.400 THEN 5
        ELSE 6
    END AS discount_band_order
FROM superstore_cleaned;


-- name: view_orders
-- One row per selected analytical order key (order_id, customer_id, order_date),
-- supported by observed attribute consistency; source semantics uncertain.
-- order_id alone is NOT an order key: 659 ids are reused across customers.
-- Header attributes are constant within this key on the snapshot
-- (DATA_AUDIT §4); MIN() is a deterministic pick, not a repair.
CREATE OR REPLACE VIEW orders AS
SELECT
    order_id,
    customer_id,
    order_date,
    MIN(customer_name)       AS customer_name,
    MIN(segment)             AS segment,
    MIN(market)              AS market,
    MIN(region)              AS region,
    MIN(country)             AS country,
    MIN(state)               AS state,
    MIN(ship_date)           AS ship_date,
    MIN(ship_mode)           AS ship_mode,
    COUNT(*)                 AS lines,
    SUM(sales)               AS sales,
    SUM(profit)              AS profit,
    SUM(is_loss_line)        AS loss_lines,
    CASE WHEN SUM(profit) < 0 THEN 1 ELSE 0 END AS is_loss_order
FROM order_lines
GROUP BY order_id, customer_id, order_date;


-- name: kpi_overview
-- 1. Overall business KPIs.
WITH line_totals AS (
    SELECT
        COUNT(*)                     AS lines,
        SUM(sales)                   AS sales,
        SUM(profit)                  AS profit,
        SUM(is_loss_line)            AS loss_lines,
        COUNT(DISTINCT order_id)     AS distinct_order_ids,
        COUNT(DISTINCT customer_id)  AS distinct_customers
    FROM order_lines
),
order_totals AS (
    SELECT
        COUNT(*)            AS distinct_orders,
        SUM(is_loss_order)  AS loss_orders,
        SUM(ship_date - order_date) AS total_days_to_ship
    FROM orders
)
SELECT
    l.lines,
    l.sales,
    l.profit,
    l.profit / NULLIF(l.sales, 0)                          AS profit_margin,
    o.distinct_orders,
    l.distinct_order_ids,
    l.distinct_customers,
    l.sales / NULLIF(o.distinct_orders, 0)                 AS aov,
    l.loss_lines,
    CAST(l.loss_lines AS DOUBLE) / NULLIF(l.lines, 0)      AS loss_line_rate,
    o.loss_orders,
    CAST(o.loss_orders AS DOUBLE) / NULLIF(o.distinct_orders, 0) AS loss_order_rate,
    CAST(o.total_days_to_ship AS DOUBLE) / NULLIF(o.distinct_orders, 0) AS mean_order_to_ship_days
FROM line_totals l
CROSS JOIN order_totals o;


-- name: category_performance
-- 2. Category performance (line grain).
SELECT
    category,
    COUNT(*)                         AS lines,
    SUM(sales)                       AS sales,
    SUM(profit)                      AS profit,
    SUM(profit) / NULLIF(SUM(sales), 0) AS profit_margin
FROM order_lines
GROUP BY category
ORDER BY sales DESC, category;


-- name: top_customers_by_sales
-- 3. Top 10 customers by observed revenue. Grouped by customer_id (a
-- observed account, each in exactly one market); customer_name is a label, not a key - the
-- original query grouped by name and merged up to 7 accounts per name.
SELECT
    customer_id,
    MIN(customer_name)          AS customer_name,
    MIN(market)                 AS market,
    COUNT(*)                    AS orders,
    SUM(sales)                  AS observed_revenue,
    SUM(profit)                 AS observed_profit
FROM orders
GROUP BY customer_id
ORDER BY observed_revenue DESC, customer_id
LIMIT 10;


-- name: discount_band_impact
-- 4. Discount impact on the canonical bands (the original used the
-- upstream discount_bin column, whose edges differ from the notebook's).
SELECT
    discount_band,
    COUNT(*)                                       AS lines,
    SUM(sales)                                     AS sales,
    SUM(profit)                                    AS profit,
    SUM(profit) / NULLIF(SUM(sales), 0)            AS profit_margin,
    SUM(is_loss_line)                              AS loss_lines,
    CAST(SUM(is_loss_line) AS DOUBLE) / NULLIF(COUNT(*), 0) AS loss_line_rate
FROM order_lines
GROUP BY discount_band, discount_band_order
ORDER BY discount_band_order;


-- name: regional_performance
-- 5. Regional performance. Region names repeat across markets
-- ('Central', 'North', 'South'), so the key is (market, region).
SELECT
    market,
    region,
    COUNT(*)                                       AS orders,
    COUNT(DISTINCT customer_id)                    AS customers,
    SUM(sales)                                     AS sales,
    SUM(profit)                                    AS profit,
    SUM(profit) / NULLIF(SUM(sales), 0)            AS profit_margin,
    CAST(SUM(is_loss_order) AS DOUBLE) / NULLIF(COUNT(*), 0) AS loss_order_rate
FROM orders
GROUP BY market, region
ORDER BY sales DESC, market, region;


-- name: bottom_states_by_profit
-- 6. Bottom 10 states by profit. 16 state names occur in more than one
-- country, so the key is (country, state).
SELECT
    country,
    state,
    COUNT(*)                            AS orders,
    SUM(sales)                          AS sales,
    SUM(profit)                         AS profit,
    SUM(profit) / NULLIF(SUM(sales), 0) AS profit_margin
FROM orders
GROUP BY country, state
ORDER BY profit ASC, country, state
LIMIT 10;


-- name: repeat_customers
-- 7. Repeat-customer rate: customers with >= 2 distinct orders within the
-- observation window (censored: late first-time customers had less time).
WITH per_customer AS (
    SELECT customer_id, COUNT(*) AS orders
    FROM orders
    GROUP BY customer_id
)
SELECT
    COUNT(*)                                                   AS customers,
    SUM(CASE WHEN orders >= 2 THEN 1 ELSE 0 END)               AS repeat_customers,
    SUM(CASE WHEN orders = 1 THEN 1 ELSE 0 END)                AS one_order_customers,
    CAST(SUM(CASE WHEN orders >= 2 THEN 1 ELSE 0 END) AS DOUBLE) / NULLIF(COUNT(*), 0) AS repeat_customer_rate
FROM per_customer;


-- name: order_id_reuse
-- 8. Data-health: order_ids shared by more than one validated order.
SELECT
    COUNT(*)         AS reused_order_ids,
    SUM(n_orders)    AS orders_involved
FROM (
    SELECT order_id, COUNT(*) AS n_orders
    FROM orders
    GROUP BY order_id
    HAVING COUNT(*) > 1
) reused;
