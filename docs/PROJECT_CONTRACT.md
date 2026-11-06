# Project Contract

The binding decisions and constraints for extending the Superstore analysis into a reproducible
e-commerce analytics platform. Changes to this contract are made deliberately, in a commit that
explains why, and are reflected in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

- Contract version: 1.0 (Phase 0), 2026-11-07
- Baseline: `origin/main` @ `53e9eb7` ("Completed E-commerce Business Health Analysis project")
- Working branch: `feature/platform-foundation`

---

## 1. Objective and business scope

Turn the existing notebook + SQL + Power BI analysis into a reproducible pipeline whose numbers
can be regenerated from source by documented commands.

| # | Business area | Status vs original project |
|---|---------------|----------------------------|
| 1 | Customer behaviour and retention | Retain and deepen (cohorts, repeat intervals, customer value) |
| 2 | Discount profitability | Retain and deepen (one canonical discount band, category × band) |
| 3 | Regional business performance | Retain and deepen (market → region → country → state) |
| 4 | Data-health reporting | New: results of every data check, visible next to the KPIs they affect |
| 5 | Event-funnel analysis | New and **explicitly synthetic**; kept apart from transactional KPIs |

## 2. Technology stack (fixed)

| Layer | Technology |
|-------|-----------|
| Language | Python 3.12, SQL |
| Object storage / landing zone | Amazon S3 |
| Analytical warehouse (sole) | Snowflake |
| Transformation | dbt Core (`dbt-snowflake`) |
| Orchestration | Apache Airflow 3 (Docker Compose; PostgreSQL as Airflow metadata DB only) |
| BI | Power BI Desktop (Windows) |
| Event processing extension | PySpark, Parquet, synthetic customer events |
| Engineering | GitHub Actions, pytest, Docker Compose, Make |

**Excluded** (do not add): LLMs, RAG, agents, Kafka, Kubernetes, any additional analytical
warehouse. PostgreSQL is permitted **only** as Airflow's metadata database.

**Local-only tooling.** DuckDB (through `dbt-duckdb`) and `moto` exist **only** to run local-mode
checks (§6). They are not part of the platform, never serve analytical results, and never count as
evidence that Snowflake or S3 integration works.

## 3. Data contract

### 3.1 Source snapshot

| Item | Value |
|------|-------|
| File | `data/processed/superstore_cleaned.csv` |
| Provenance | Kaggle "Global Superstore" dataset, cleaned by the original notebook. The raw file is **not** in the repository. |
| Rows × columns | 51,290 × 35 |
| Fingerprint | SHA-256 `5957bb1427e3d9ba5ba044668091b2ddf61ff1aac4d0f5b4317b9efbfd8e8751` after CRLF→LF normalisation (equal to the git blob at `53e9eb7`) |
| Order dates | 2011-01-01 → 2014-12-31 (1,430 distinct days) |

Rules:
- The snapshot is **immutable input**. Pipelines read it and never write it.
- The original notebook (cell 9) rewrites this file in place. The notebook stays as an original
  artifact, but its output is not a pipeline input. `make doctor` fails if the fingerprint drifts.
- Original artifacts (`notebooks/`, `sql/business_queries.sql`, `dashboard/PowerBI_file.pbix`,
  `images/`) are preserved unchanged. New work goes beside them, never over them.

### 3.2 Grain and keys (decided from profiling, 2026-11-07)

| Entity | Key | Evidence |
|--------|-----|----------|
| Order line | Surrogate `order_line_key` = hash of all source columns + an ordinal among identical rows | No natural key: `(order_id, product_id)` has 38 duplicates; 9 also match on ship date, sales and quantity |
| Order | `(order_id, customer_id)` → 25,753 orders | `order_id` alone is reused: 659 IDs span more than one customer and order date (37 span markets). One `(order_id, customer_id)` pair has 2 order dates → data-health check DH-06 |
| Customer | `customer_id` (market-scoped) → 4,873 customers | 795 `customer_name`s map to more than one `customer_id` (e.g. one name in the US, EU and EMEA markets). Names are attributes, never keys |
| Product | `product_id` | Profiling to be completed in Phase 1 |

Consequences, which models implement and docs explain:
- Order counts and AOV use the `(order_id, customer_id)` key. The original notebook's 25,035
  orders (from distinct `order_id`) undercounts orders by 718 and overstates AOV by about 2.9%.
- Customer rankings group by `customer_id`. `sql/business_queries.sql` query 3 groups by
  `customer_name` and merges distinct customers; it stays as an original artifact and is
  superseded by a dbt mart.

### 3.3 Data-health register (initial)

Each item becomes an automated check whose result lands in the data-health mart (§1, area 4).

| ID | Finding (measured on snapshot) | Planned treatment |
|----|-------------------------------|-------------------|
| DH-01 | `order_id` reused across customers and dates (659 IDs) | Order key `(order_id, customer_id)`; check counts collisions |
| DH-02 | 38 duplicate `(order_id, product_id)` lines; 0 exact duplicate rows | Keep all rows (not proven duplicates); report count |
| DH-03 | Two inconsistent discount bucketings: `discount_bin` (`0-5%` = 29,470 rows) vs `discount_band` (`0%` = 29,009 rows) | One canonical band defined in dbt; both legacy columns kept in raw only |
| DH-04 | 1 row with `sales = 0` (`profit_margin` NaN) | Margin computed as ratio of sums; row-level margin null-safe; flagged |
| DH-05 | `sales` stored as integers (source rounding); `profit` has decimals | Documented limitation; margins read as approximate at line level |
| DH-06 | 1 `(order_id, customer_id)` with more than one `order_date` | Warn-level check |
| DH-07 | Mojibake (`Â`/`Ã`) in 156 rows (product names) | Report count; repair only with a deterministic mapping |
| DH-08 | Constant column `column` (= 1) | Dropped in staging |
| DH-09 | Market codes in title case (`Us`, `Eu`, `Apac`, `Emea`, `Latam`) | Normalised in staging, mapping documented |
| DH-10 | README claims "a significant proportion" of customers are one-time buyers; data shows 8.74% (426 / 4,873) | Corrected in the docs refresh (Phase 8); README stays untouched until then |

Profiling checks that came back clean: no ship date before its order date (lag 0 to 7 days), no
nulls, stored `profit_margin` equals `profit / sales`, `is_loss_order` consistent with `profit < 0`.

### 3.4 Historical replay (not live data)

The snapshot is replayed as periodic batches to simulate an incoming order feed.
- Default batch unit: calendar month of `order_date` (48 batches); configurable.
- Each batch is written with a manifest (row count, column list, content hash, source fingerprint,
  generator commit) so loads are idempotent and auditable.
- Everything produced by replay is labelled as replayed historical data. Dates are never shifted
  to look current.

### 3.5 Synthetic events (explicitly synthetic)

- Generated by a seeded, versioned generator: sessions → `page_view` → `product_view` →
  `add_to_cart` → `checkout_start` → `purchase`.
- Every record carries `is_synthetic = true`, `generator_version` and `seed`; same seed and version
  give byte-identical output.
- Events may reference real `customer_id` / `product_id` values so joins are realistic. Synthetic
  `purchase` events are **not** orders and never feed revenue, retention, discount or regional
  KPIs.
- Kept in a separate Snowflake schema (`EVENTS_SYNTHETIC`), separate dbt models, and a separate
  Power BI page with a visible "Synthetic data" banner.
- Benchmarks of Spark processing are measured on this synthetic data and reported with hardware,
  data volume, configuration and raw timings. They are never extrapolated or invented.

## 4. Engineering rules

1. Work on feature branches; no force-push; no merge into `main` without the owner's review.
2. No credentials in code, logs, notebooks, screenshots, commit history or evidence files.
   Secrets live in `.env` (git-ignored) or the OS / AWS credential chain. `doctor` reports
   variable names, never values.
3. Commands are implemented only when their functionality exists. A pending command exits with
   code 2 and says it is pending; it never exits 0.
4. No empty scaffolds or TODO-only files. A directory appears in the phase that gives it working
   content.
5. Dependencies are pinned exactly in lock files (§5); container images are pinned to exact tags,
   and to digests when built. No `latest`.
6. Verify APIs and versions against official documentation or package metadata at the time of
   pinning, and record the source.
7. No billable cloud resources are created until the owner has reviewed and authorised the
   concrete resource plan ([ARCHITECTURE.md §8](ARCHITECTURE.md#8-cloud-resource-plan-draft--not-authorised)).
   Unrelated cloud resources are never modified.
8. No emails or external messages are sent by any component or by the agent.
9. Results are reported as measured. Benchmarks, test results, business impact and dashboard
   completion are never fabricated or rounded into claims the evidence does not support.

## 5. Environments and dependency matrix

### 5.1 Version-age policy

Packages are resolved with `uv pip compile --exclude-newer <date>`, and the date is at least 14 days
before the pin date (currently `2026-10-24`). Brand-new releases are excluded unless a security fix
justifies an exception, which must be recorded here. Run `make lock` to re-resolve.

### 5.2 Environments (kept separate where dependency stacks conflict)

| Environment | Python | Defined by | Used for |
|-------------|--------|-----------|----------|
| `core` (`.venv`) | 3.12 | `requirements/core.in` → `core.lock.txt` (96 pkgs) | replay, ingest, validate, dbt (Snowflake + local DuckDB), tests |
| `spark` (`.venv-spark`) | 3.12 + JDK 17/21 | `requirements/spark.in` → `spark.lock.txt` (14 pkgs) | synthetic event generation and PySpark processing |
| `airflow` (container) | 3.12 | `apache/airflow:3.3.2-python3.12` + `requirements/airflow.in` under the official constraints file | orchestration only |
| `dbt-runtime` (venv inside Airflow image) | 3.12 | `requirements/dbt-runtime.in` → `dbt-runtime.lock.txt` (81 pkgs) | `dbt build` called by Airflow tasks; isolated from Airflow's pinned tree |

### 5.3 Pinned matrix

| Component | Pin | Why this version | Verified by |
|-----------|-----|------------------|-------------|
| Python | 3.12.x | Supported by every component; `dbt-snowflake` classifiers stop at 3.13; macOS default here is 3.14 | PyPI classifiers |
| Apache Airflow | 3.3.2 | Latest patch of 3.3 (2026-09-17). 3.4.0 (2026-11-06) is inside the age window | PyPI; constraints file `constraints-3.3.2/constraints-3.12.txt` exists |
| Airflow providers | amazon 9.36.0, snowflake 6.17.0, common-sql 2.1.1, standard 1.19.0, postgres 7.0.2 | Exactly as pinned by the Airflow 3.3.2 constraints | Resolved with `uv pip compile -c constraints` (175 pkgs, linux/py3.12) |
| dbt-core | 1.12.6 | Latest 1.12 patch outside the age window | PyPI; `dbt --version` in `.venv` |
| dbt-snowflake | 1.12.4 | 1.12.5 is inside the window; needs `snowflake-connector-python <5` | PyPI `requires_dist` |
| dbt-duckdb (local only) | 1.11.0 (+ duckdb 1.5.6) | 1.11.1 is inside the window; DuckDB 2.0 is a new major | PyPI |
| snowflake-connector-python | 4.7.3 | Same as Airflow 3.3.2 constraints; within dbt-snowflake's `<5` | Constraints file |
| pandas (core) | 3.0.5 | Same as Airflow constraints | Constraints file |
| pandas (spark) | 2.3.3 | PySpark 4.2.0 requires pandas ≥ 2.2 and warns on pandas ≥ 3 | `pyspark/sql/pandas/utils.py` + observed FutureWarning |
| pyarrow | 25.0.1 | Airflow constraints; PySpark minimum is 18.0.0 | Constraints file, PySpark source |
| boto3 | 1.43.75 | Airflow constraints | Constraints file |
| PySpark | 4.2.0 | 4.2.1 (10-27) and 4.3.0 (10-30) are inside the window | PyPI; Spark 4.2 docs: Java 17/21/25, Python 3.10+ |
| Java (Spark) | 17 or 21 | Local: Temurin 21.0.11 | `java -version`, Spark docs |
| PostgreSQL (Airflow metadata) | `postgres:17.10-bookworm` | 17.11 was pushed 2026-11-05 (inside the window) | Docker Hub |
| Spark image base | `python:3.12.15-slim-bookworm` + OpenJDK 17 JRE | 3.12.16 is inside the window | Docker Hub |
| pytest / moto / ruff | 9.1.1 / 5.2.4 / 0.17.2 | Resolved under the policy | `core.lock.txt` |

## 6. Verification modes

| | Local mode (`L`) | Integration mode (`I`) |
|-|------------------|------------------------|
| Purpose | Prove logic is correct and reproducible without cloud access | Prove the real platform works end to end |
| Data | Fixtures (small, committed, edge cases from §3.3) and the local snapshot | Replay batches in a real S3 bucket |
| Storage | Local filesystem; `moto` for S3 code paths in unit tests | Amazon S3 |
| Warehouse | DuckDB via `dbt-duckdb`, only for model logic | Snowflake |
| Orchestration | DAG import/parse tests; Airflow in Compose without cloud connections | Airflow DAG runs against S3 + Snowflake |
| Spark | `local[*]` smoke tests on small synthetic volumes | Same jobs at benchmark volumes; outputs loaded to Snowflake |
| BI | n/a | Power BI Desktop connected to Snowflake marts, refreshed |
| Runs in CI | Yes (GitHub Actions) | Only by manual trigger with repository secrets configured (if ever) |

**Evidence rules**
1. Evidence is stored under `docs/evidence/local/` or `docs/evidence/integration/`, with the date,
   git commit, command, mode and outcome.
2. Integration evidence includes real identifiers with secrets redacted: S3 object ETag/version,
   Snowflake query IDs, dbt `invocation_id`, Airflow `run_id`, Power BI refresh timestamp.
3. An acceptance check tagged `I` is met **only** by integration evidence. Local runs, mocks
   (`moto`) and substitutes (DuckDB) never satisfy it, however complete they are.
4. Tests that need real cloud access are marked `@pytest.mark.integration`, are excluded by
   default, and fail rather than fall back to mocks when credentials are missing.

## 7. Command contract

All commands go through `make` (GNU Make ≥ 3.81; Windows via WSL2 or Git Bash).

| Command | Purpose | Modes | Status |
|---------|---------|-------|--------|
| `make setup` | Create `.venv` and `.venv-spark` from lock files | L | **Implemented** |
| `make doctor [MODE=integration]` | Check prerequisites; never prints secrets or calls the cloud | L, I | **Implemented** |
| `make test` | Unit tests (integration-marked tests excluded) | L | **Implemented** |
| `make lint` | Ruff lint | L | **Implemented** |
| `make lock` | Re-resolve lock files under §5.1 | L | **Implemented** |
| `make replay` | Write snapshot as manifest-tracked batches | L, I | Pending (P1) |
| `make ingest` | Upload batches to S3; load Snowflake RAW | I | Pending (P2–P3) |
| `make transform` | `dbt build` (DuckDB local / Snowflake integration) | L, I | Pending (P4) |
| `make validate` | Data-health checks, writing results to the data-health mart | L, I | Pending (P1/P4) |
| `make publish` | Refresh Power BI-facing Snowflake views and record publish evidence | I | Pending (P7) |
| `make events-generate` | Seeded synthetic events → Parquet | L, I | Pending (P6) |
| `make events-process` | PySpark sessionisation and funnel aggregation → Parquet | L, I | Pending (P6) |
| `make benchmark` | Measured Spark runs at fixed volumes | L | Pending (P6) |
| `make demo` | Local end-to-end walkthrough using only implemented commands | L | Pending (P8) |

## 8. Access requirements

Nothing below has been provided yet. As of 2026-11-07 `doctor` shows no AWS or Snowflake
configuration on this machine.

### AWS (needed from Phase 2)
- An AWS account where a dedicated bucket may be created, after the plan is authorised.
- Credentials through a named profile (IAM Identity Center/SSO preferred) exposed as
  `AWS_PROFILE`, plus `AWS_REGION` and `ECOM_S3_BUCKET`.
- Permissions for the pipeline principal, scoped to that bucket: `s3:ListBucket` and
  `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject` on the project prefix.
- One-time admin permissions to create the bucket and an IAM role (with trust policy) that the
  Snowflake storage integration assumes.

### Snowflake (needed from Phase 3)
- An account, ideally in the same cloud region as the S3 bucket to avoid cross-region transfer.
- A one-time admin (ACCOUNTADMIN or a role with CREATE INTEGRATION / CREATE DATABASE / CREATE
  WAREHOUSE / resource-monitor rights) to run the reviewed setup script.
- A service user for the pipeline with **key-pair authentication** (recommended; Snowflake is
  phasing out single-factor password sign-in). The private key stays outside the repo and is
  referenced by `SNOWFLAKE_PRIVATE_KEY_PATH`.
- Environment variables: `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER`, `SNOWFLAKE_ROLE`,
  `SNOWFLAKE_WAREHOUSE`, `SNOWFLAKE_DATABASE`, `SNOWFLAKE_STORAGE_INTEGRATION`.

### Docker (needed from Phase 5)
- Docker Desktop is installed here (CLI 29.5.2) but the daemon was not running on 2026-11-07.
- At least 4 GB of memory for Docker (8 GB recommended by Airflow's Compose guide) and Compose v2.

### Windows / Power BI (needed from Phase 7)
- Power BI Desktop runs only on Windows. This development machine is macOS (arm64), so a
  Windows 10/11 machine or VM where Power BI Desktop is installed is required.
- Network access from that machine to Snowflake, plus a Snowflake user and role with read-only
  access to the published schema.
- Publishing to the Power BI Service needs a Pro/PPU licence or capacity. Optional, and only if
  the owner wants it.
