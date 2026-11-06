# Data Audit: Superstore Snapshot (Phase 1)

Audit of `data/processed/superstore_cleaned.csv`, the existing notebook and the existing SQL.
Performed 2026-11-07 on branch `feature/platform-foundation`. All numbers below were measured on the
snapshot; re-runnable evidence is in [evidence/local/2026-11-07-phase1.md](evidence/local/2026-11-07-phase1.md).
Metric definitions are in [METRIC_DICTIONARY.md](METRIC_DICTIONARY.md).

## 1. Method and safety

- The original notebook was executed unchanged against a **copy** of the CSV in a scratch
  directory, laid out so its relative `../data/processed/` path pointed at the copy. The real
  file was not reachable from that run.
- **As committed on `main` (`53e9eb7`) the notebook does not run end to end.** Cells 0–14
  execute (including cell 9, which overwrites the input), then cell 15 fails with `SyntaxError`:
  the "Business Recommendations" prose is stored in a *code* cell. The owner's local edit
  (`1f9d418`) converted that cell to markdown, and with it the notebook runs end to end (cells
  0–14 execute without errors).
- All new code reads the snapshot without writing. `load_snapshot()` refuses any file whose
  LF-normalised SHA-256 differs from the contract value, and `make notebook` fails if the
  snapshot's raw bytes change during execution.
- After every investigation step the snapshot hash was re-checked and found unchanged
  (raw `92f636ed…`, LF-normalised `5957bb14…`, equal to git `53e9eb7`).

## 2. Provenance

### 2.1 What can be established

| Step | Evidence | Confidence |
|------|----------|-----------|
| Tableau "Global Superstore" sample data (Orders table, includes `Row ID`) | Third-party write-ups state the data comes from Tableau's public resources and list a `Row ID` field ([RPubs](https://rstudio-pubs-static.s3.amazonaws.com/891369_d503025edbf34fc5875781b457f6135e.html)) | Medium: no first-party Tableau page was found |
| A localised export with a Chinese field name | `ji_lu_shu` (pinyin of 记录数, "number of records", Tableau's constant measure) appears in the Kaggle CSV below; our constant column `column` (= 1 on every row) sits in exactly that position | High (structural match) |
| Kaggle [`anandaramg/global-superstore`](https://www.kaggle.com/datasets/anandaramg/global-superstore): one file `Global Superstore.txt` (15.6 MB), labelled Apache 2.0, 2023-11-06 | Kaggle public API metadata | High that the file exists; its description wrongly calls the data Walmart's |
| Kaggle [`fatihilhan/global-superstore-dataset`](https://www.kaggle.com/datasets/fatihilhan/global-superstore-dataset): CSV converted from that txt "using R", labelled MIT, 2023-11-16 | Kaggle public API metadata; its column list is ours, in the same order, plus `row_id`, `year`, `market2`, `weeknum` | High that our file descends from this layout |
| Owner's preprocessing → a 32-column file | The original notebook's saved outputs show a 32-column input that no longer exists | High |
| Original notebook → current 35-column file | Cell 7 adds `year_month`, `discount_band`, `is_loss_order`, recomputes `profit_margin`; cell 9 overwrites the input | High: reproduced (§2.3) |

### 2.2 Licensing

**Unresolved.** The two Kaggle uploads carry different licences (Apache 2.0, MIT), and neither
uploader is the originator. No Tableau licence statement for the sample data was found. The
dataset is already public in this GitHub repository. Redistributing it further (for example
publishing it in S3 or BI) is the owner's decision and should rest on the original Tableau terms.
This does not block the analysis.

### 2.3 What cannot be reconstructed

- **The raw source is not in the repository.** It was not downloaded: Kaggle downloads need an
  account, and switching dataset versions silently is out of bounds. The pipeline therefore treats
  the processed CSV as the immutable baseline (SHA-256 `5957bb14…`).
- **Dropped upstream fields:** `row_id` (the genuine source-line key), `year`, `market2`, `weeknum`.
- **The 32-column intermediate** was overwritten by the notebook. Its saved outputs show that
  `profit_margin` there was a **percentage** with −inf for the zero-sales row
  (median 16.925, max 58.28, min −inf). The current file holds a **fraction** (0.49…) under the
  same name, with NaN for that row. Same column name, different unit.
- **Sales decimals:** `sales` is an integer on all 51,290 lines, while `profit` has up to 5 dp.
  Whether the integers come from the localised Tableau export or from preprocessing, and whether
  they were rounded or truncated, is unknown. No decimals are invented.
- **Re-running the original notebook** on a CRLF copy rewrote the file with LF line endings and
  **identical values** (string-level comparison of every cell: 0 differences). The overwrite is
  idempotent for values but destroys the earlier state each time it runs.

## 3. Profile of the snapshot

### 3.1 Shape, types, completeness

| Property | Value |
|----------|-------|
| Rows × columns | 51,290 × 35 (UTF-8, no BOM, CRLF in this working copy, LF in git) |
| Nulls | 0 empty cells, except 1 empty `profit_margin` (the zero-sales line) |
| Infinities | 0 textual `inf`. `profit_margin` has 51 values in scientific notation (tiny magnitudes) |
| Dates | `order_date`, `ship_date` all ISO `YYYY-MM-DD`; order dates 2011-01-01 → 2014-12-31 (1,430 distinct days) |
| Ship lag | 0–7 days, never negative. Consistent with ship mode (Same Day 0–1 … Standard 4–7) |
| Derived upstream columns | `order_quarter`, `order_day_of_week` (Mon = 0), `is_weekend`, `order_week` (ISO) and `sales_per_unit` (= round(sales/qty, 2)) are all consistent with their inputs |
| Constant column | `column` = 1 on every row (Tableau "number of records") |

### 3.2 Monetary and discount precision

| Column | Decimals | Notes |
|--------|----------|-------|
| `sales` | 0 on every row | 1 row = 0; none negative |
| `profit` | ≤ 5 (1: 6,393; 2: 22,824; 3: 12,951; 4: 8,661; 5: 461) | 668 rows exactly 0; profit never exceeds sales |
| `shipping_cost` | ≤ 5 | 1 row exceeds sales (the zero-sales row: 0.01) |
| `discount` | ≤ 3 | 27 distinct values from 0 to 0.85, including the near-boundary 0.002, 0.202, 0.402, 0.602 |

### 3.3 Record identity and duplicates

- **No genuine source-line key.** `row_id` was dropped upstream.
- **Chosen line key:** `line_key = "<first 12 hex of source SHA-256>:<1-based data row number>"`,
  e.g. `5957bb1427e3:000001`. It is deterministic and tied to this exact file version.
  *Limitations:* it is not a business identifier and cannot be joined to the upstream `row_id`. It
  changes if the file is re-exported, re-sorted or edited, which is intended: a different file is a
  different version.
- **Exact duplicate rows:** 0. `(order_id, product_id)` repeats on 38 lines; 9 of those also match
  on ship date, sales and quantity, but differ in another column. These are **repeated business
  values, not proven duplicates**, and are all kept.
- **Duplicate file vs repeated record:** loading the same file twice produces repeated `line_key`s
  (detected by `duplicate_line_keys`). Identical business rows within one file get distinct keys
  and are kept (`repeated_business_records` counts them).

## 4. Order identity

**Hypothesis tested:** `order_id` identifies an order.

| Test | Result |
|------|--------|
| ID structure | 100% match `PREFIX-YYYY-NUMBER`; the year always equals `order_date`'s year. The prefix is a store code, not a country (`IN` covers 23 countries, `MX` 24) |
| Distinct `order_id` | 25,035 |
| `order_id`s whose lines disagree on order-level attributes | **659**. In every one of them `customer_id`, `order_date` and `ship_date` all differ. 382–633 of them also differ in priority, ship mode, segment, state or city; 37 differ in market |
| Headers per reused id | 2 (605 ids), 3 (51), 4 (4) |
| Does random ID generation explain it? | No. A uniform-random model per prefix-year predicts about 97 surplus orders; 719 are observed. **The mechanism is unknown** |

**Interpretation:** a reused `order_id` groups lines that differ in customer, order date, ship date
and usually geography. These look like distinct transactions sharing an identifier, not one order
with several customers.

**Candidate keys** were judged by whether order-level attributes are *consistent* inside the key,
not by row uniqueness. Lines are not expected to be unique within an order.

| Key | Orders | Groups with inconsistent order-level attributes¹ |
|-----|--------|------------------------------------------------|
| `order_id` | 25,035 | customer 659, order date 659, ship date 659, city 633, state 510, … |
| (`order_id`, `customer_id`) | 25,753 | order date 1, ship date 1, priority 1 |
| (`order_id`, `order_date`) | 25,752 | customer 2, ship date 2, ship mode 2, … |
| **(`order_id`, `customer_id`, `order_date`)** | **25,754** | **0 for all 10 non-key attributes** |

¹ Attributes checked: customer, order date, ship date, ship mode, order priority, segment, market,
region, country, state, city (whichever are not part of the key).

The one exception under (`order_id`, `customer_id`) is `ES-2014-1903302` / `DG-133002`
(Vienna): lines dated 2014-04-28 and 2014-08-13, shipped 2014-05-02 and 2014-08-17, with priorities
Medium and High. An order has one order date, so these are treated as two orders.

**Decision:** (`order_id`, `customer_id`, `order_date`) is the **selected analytical order key**,
supported by observed consistency. The source's own order semantics remain uncertain: it is not
confirmed by source documentation. Third-party descriptions call `Order ID` an
order identifier, which the reuse contradicts. *Residual risk:* two genuinely different orders
sharing all three fields would be merged, and that cannot be detected. The checks run on every
build (`header_inconsistencies`), and every run so far found 0 inconsistencies.

## 5. Customer identity

| Fact | Value |
|------|-------|
| Distinct `customer_id` | 4,873; each has exactly 1 name, 1 market and 1 segment |
| Distinct `customer_name` | **795**, and every name has 5–7 ids (5: 54, 6: 584, 7: 157 names) |
| ID structure | Two initials (match the name's initials 99.2% of the time) + digits. The last digit *mostly* tracks market: Africa all 1; Eu all 2; Latam all 3; Us 4 (1 exception); Apac 1 (1 exception); Canada 1 or 2; Emea 1, 2 or 3. The rule is not deterministic, so the ids are not decoded |
| Same name + same market, >1 id | 1 case: Susan Vittorini, APAC (`SV-109352`, `SV-209351`) |
| Accounts ordering into >1 country | 3,592 of 4,873 (geography belongs to the order, not the customer) |

**Interpretation:** the dataset looks like one roster of 795 names copied into each market with
market-specific ids. That is consistent with a generated sample dataset, but not proof.

**Decision:** customer key = `customer_id`, an **observed customer account**, not a proven
individual person. Market consistency was checked before calling it market-level: each of the
4,873 ids occurs in exactly one market (0 exceptions).
**Unresolved limitation:** whether ids sharing a name are the same person cannot be determined, so
person-level metrics (cross-market customers, true unique customers) are **not computed**. Merging
by name, as the original SQL did, would be an assumption the data cannot support.

## 6. Product identity

- `product_id`: 10,292 values. **457 map to more than one `product_name`** (137 even within one
  market). Category is always consistent; sub-category is inconsistent for 1 id (`OFF-AVE-10002102`:
  Binders/Labels).
- 10,002 lines (19.5%) use a longer ID form (`OFF-SAN-…`, three-letter sub-code) than the
  `XXX-YY-NNNNNNNN` pattern.
- **Decision:** product analysis is reported only at category and sub-category level. `product_id`
  is not used as a product key in Phase 1.

## 7. Geography

| Ambiguity | Count | Consequence |
|-----------|-------|-------------|
| Region names used in more than one market | `Central` (US, EU, LATAM), `North` (EU, LATAM), `South` (US, EU, LATAM) | Region key = (`market`, `region`): 18 regions, not 13 |
| Countries in more than one market | Austria, Mongolia | Country summaries span markets; noted |
| State names in more than one country | 16 (e.g. `Central` in 6 countries, `Punjab`) | State key = (`country`, `state`): 1,119 states |
| (`country`, `city`) in more than one state | 89 | City key = (`country`, `state`, `city`) |
| City names in more than one country | 63 | (covered by the key above) |
| Encoding damage (`Â`/`Ã`) | 182 values in 156 rows: `product_name` 116, `city` 33, `state` 33 (e.g. `Cã³Rdoba`) | Reported, **not repaired** (no verified mapping) |
| Market codes in title case | `Us`, `Eu`, `Apac`, `Emea`, `Latam` | Kept as-is in Phase 1; normalisation planned for dbt staging |

## 8. Investigation leads: verification results

| # | Lead | Verified? | Finding | Resolution |
|---|------|-----------|---------|------------|
| 1 | Loss-making rows counted but labelled orders | **Yes** | "Loss Order Rate 24.46%" = 12,544 loss lines / 51,290 lines | Renamed *loss-making line rate*; new *loss-making order rate* 24.52% on validated orders |
| 2 | 91.26% repeat vs one-time-buyer narrative | **Yes** | 91.26% is reproduced with `customer_id`. The narrative is not supported overall. The lowest observed rate is Canada (2011–2014: 21 of 181 accounts, 11.6%), a small group with no discounts at all; that alone does not establish poor retention | Recommendations rewritten; 365-day repeat rate (64.2%) added for censoring |
| 3 | Historical sales labelled CLV | **Yes** | Cell 11 §10 sets `customer_lifetime_value = total_sales` | Renamed *observed customer revenue* |
| 4 | SQL groups customers by name | **Yes** | Query 3 merges up to 7 market accounts per name (795 names cover 4,873 ids) | Grouped by `customer_id`; name and market shown as labels |
| 5 | Python and SQL use different discount fields | **Yes** | SQL used upstream `discount_bin` (`0-5%`, `5-10%`, `10-20%`, `20-30%`, `30%+`); Python used notebook `discount_band` (`0%`, `1-10%`…`40%+`). Both are upper-inclusive but bucket differently (`0-5%` = 0% + 0.2%). The SQL also sorted the text labels, which put `5-10%` last. The notebook's "30%+" filter used `>=`, against its own bands | One canonical band set in Python and SQL, with explicit ordering |
| 6 | Notebook reads and overwrites the same CSV | **Yes** | Cell 9 `to_csv` onto its input; reproduced on a copy (§2.3) | Notebook is read-only; a test forbids writes; the runner checks the input hash |
| 7 | Integer sales; initially infinite margins | **Yes** | Sales are integers on every row; the lost upstream `profit_margin` had −inf (saved `describe()`) and the notebook later replaced it with NaN | Margins = ratio of sums with safe division; row margin null when sales = 0 |

**Further defects found and corrected**

- Regional analysis grouped by `region` alone, merging US, EU and LATAM `Central`/`South`. State
  analysis used (`region`, `state`), merging e.g. 6 African countries' `Central`.
- The threshold table averaged line margins (`mean(profit_margin)`) instead of using a ratio of sums.
- `monthly_summary` and the category and region tables counted `order_id` with `nunique`, which
  undercounts orders.
- Several cells displayed only the last of multiple expressions (e.g. top *and* bottom
  sub-categories), so earlier tables were silently hidden.
- Prose recommendations were embedded in `print("""…""")` inside code cells, and on `main`
  the final recommendations cell was a code cell that raised `SyntaxError` (fixed by the owner's
  edit; see §1).

## 9. Notebook and SQL changes

| Artifact | Original | Now |
|----------|----------|-----|
| Reusable logic | Inline pandas in notebook cells | `src/ecom_analytics/` (`source`, `metrics`, `baseline`, `offline_sql`), covered by fixture tests |
| Notebook | Writes its input; prose in code; keys as above | Read-only; markdown prose; selected keys; original vs corrected KPI table; runs start to finish via `make notebook` (36 code cells, byte-stable re-runs) |
| Owner's edit (`1f9d418`) | (1) comment on `df.describe()`; (2) cell 15 converted from code to markdown, which fixes the `SyntaxError`; (3) execution counts of cells 3 and 5 cleared | (1) kept verbatim; (2) kept: all prose is in markdown cells, and the recommendation text was rewritten from verified findings (the owner's original wording is in git); (3) superseded by re-execution |
| Charts | 14 charts | All 14 kept, re-keyed (customer id, market/region, country/state, canonical bands) |
| SQL | 6 queries, name-keyed customers, `discount_bin`, region-only | 2 views + 8 named queries; selected keys; safe division; deterministic ordering; parity-tested offline |
| Originals | git `53e9eb7` (notebook, SQL), `1f9d418` (owner's notebook edit) | Recoverable from git and from `backups/` (local, untracked) |

## 10. Remaining uncertainties

1. **Order-ID reuse mechanism** is unexplained. The key is validated by consistency, not by
   documentation.
2. **Person identity** across market accounts is undeterminable.
3. **Profit semantics and currency** are undocumented.
4. **Sales rounding method** is unknown, and line-level margins are approximate.
5. **Licensing** of the Tableau sample data and the Kaggle derivatives is unresolved.
6. **Product identity**: 457 ids carry multiple names; product-level analysis is deferred.
7. **Encoding damage** in 156 rows is unrepaired.
8. **Snowflake behaviour** of the revised SQL is unverified (DuckDB only; METRIC_DICTIONARY "SQL
   portability").
