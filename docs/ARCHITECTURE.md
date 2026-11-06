# Architecture

Component responsibilities, data flows and workflows for the e-commerce analytics platform.
Binding decisions are in [PROJECT_CONTRACT.md](PROJECT_CONTRACT.md); progress is tracked in
[IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md). Components marked *(planned, Pn)* do not
exist yet.

## 1. System overview

```mermaid
flowchart LR
  subgraph Repo["Repository (immutable inputs)"]
    SNAP["superstore_cleaned.csv<br/>sha256 5957bb14…"]
  end

  subgraph Core["Core pipeline (Python 3.12)"]
    REPLAY["replay<br/>monthly batches + manifest"]
    VALID["validate<br/>data-health checks"]
  end

  subgraph Ext["Event extension (Spark env)"]
    GEN["events-generate<br/>seeded SYNTHETIC events"]
    SPARK["events-process<br/>PySpark → Parquet"]
  end

  subgraph AWS["Amazon S3"]
    LAND["landing/superstore/"]
    EVL["landing/events_synthetic/"]
    EVP["processed/events_synthetic/"]
  end

  subgraph SF["Snowflake: ECOM_ANALYTICS"]
    RAW["RAW"]
    DBT["dbt: STAGING → MARTS"]
    DH["DATA_HEALTH"]
    EVS["EVENTS_SYNTHETIC"]
    PUB["PUBLISH (views for BI)"]
  end

  AF["Airflow 3.3.2<br/>(Docker Compose, Postgres metadata)"]
  PBI["Power BI Desktop<br/>(Windows)"]

  SNAP --> REPLAY --> LAND --> RAW --> DBT --> PUB --> PBI
  VALID --> DH --> PUB
  GEN --> EVL --> SPARK --> EVP --> EVS --> DBT
  AF -. orchestrates .-> REPLAY
  AF -. orchestrates .-> RAW
  AF -. orchestrates .-> DBT
  AF -. orchestrates .-> VALID
```

## 2. Component responsibilities

| Component | Responsibility | Does **not** | Phase |
|-----------|----------------|--------------|-------|
| `scripts/doctor.py` | Check toolchain, environments, source fingerprint, secret hygiene and config presence | Contact AWS or Snowflake; print secret values | P0 ✅ |
| Replay (`make replay`) | Split the snapshot into monthly batches (Parquet) with manifests: row count, schema, content hash, source fingerprint, git commit | Change values or shift dates | P1 |
| Ingest (`make ingest`) | Upload batches + manifests to S3 (skip if the ETag matches); run `COPY INTO RAW` from an external stage; record load audit rows | Transform data | P2–P3 |
| dbt project (`make transform`) | Staging → intermediate → marts; tests; data-health results; docs | Load raw files; call cloud APIs | P4 |
| Validate (`make validate`) | Run checks DH-01…DH-n (§3.3 of the contract) and write results to `DATA_HEALTH` | Fix data silently | P1 (local) / P4 |
| Airflow | Schedule and retry tasks, pass the batch date, make reruns visible | Run Spark; hold business logic; run dbt in its own Python env | P5 |
| Synthetic generator | Seeded, versioned clickstream with `is_synthetic=true` | Produce orders or revenue | P6 |
| PySpark job | Sessionise events, build funnel steps, write partitioned Parquet; benchmark harness | Write to Snowflake directly | P6 |
| Publish (`make publish`) | Refresh secure views in `PUBLISH`; record row counts and timestamps for BI verification | Change the original `.pbix` | P7 |
| Power BI report (new) | Pages: Executive, Retention, Discount, Regional, Data Health, Synthetic Funnel (with banner) | Overwrite `dashboard/PowerBI_file.pbix` | P7 |
| CI (GitHub Actions) | Local-mode checks on every push/PR: lint, unit tests, dbt build on DuckDB, Spark smoke | Treat local success as integration evidence | P1+ |

## 3. Storage layout

### 3.1 S3 (single dedicated bucket, prefix `${ECOM_S3_PREFIX}`)

```text
landing/superstore/batch_month=YYYY-MM/part-0000.parquet
landing/superstore/batch_month=YYYY-MM/_manifest.json
landing/events_synthetic/gen_version=v1/seed=N/event_date=YYYY-MM-DD/*.parquet
processed/events_synthetic/{sessions,funnel_daily}/event_date=YYYY-MM-DD/*.parquet
processed/events_synthetic/_manifest.json
```

### 3.2 Snowflake (`ECOM_ANALYTICS`)

| Schema | Written by | Contents |
|--------|-----------|----------|
| `RAW` | ingest (`COPY INTO`) | `SUPERSTORE_ORDER_LINES` (source columns + `_batch_month`, `_manifest_hash`, `_loaded_at`), `LOAD_AUDIT` |
| `STAGING` | dbt | Typed, renamed, normalised models (`stg_*`) |
| `MARTS` | dbt | Retention, discount and regional facts and dimensions |
| `DATA_HEALTH` | dbt + validate | Per-run check results: check id, severity, failing rows, run id, timestamp |
| `EVENTS_SYNTHETIC` | ingest + dbt | Synthetic sessions and funnel tables; every table includes `is_synthetic` |
| `PUBLISH` | dbt (views) | The only schema Power BI reads |

## 4. dbt design *(planned, P4)*

- **Sources**: `raw.superstore_order_lines`, `events_synthetic.*`, with freshness on `_loaded_at`.
- **Staging**: `stg_superstore__order_lines` adds `order_line_key`, drops `column`, normalises
  market codes, defines the single canonical discount band, and computes null-safe margins.
- **Intermediate**: `int_orders` (grain `(order_id, customer_id)`), `int_customer_orders`.
- **Marts**
  - Retention: `dim_customers`, `fct_orders`, `customer_cohort_monthly` (first-order cohort ×
    months since), `customer_repeat_intervals`.
  - Discount: `discount_band_profitability`, `category_discount_matrix`.
  - Regional: `regional_performance` (market → region → country → state).
  - Health: `data_health_results`.
  - Synthetic: `fct_sessions_synthetic`, `funnel_daily_synthetic` (tag `synthetic`).
- **Portability**: models use dbt cross-database macros (`dbt.date_trunc`, `dbt.datediff`,
  `dbt.safe_cast`, …). Adapter-specific SQL is isolated in dispatched macros, so the same models run
  on Snowflake (integration) and DuckDB (local logic checks only).
- **Targets**: `local` (dbt-duckdb, file under git-ignored `data/warehouse_local/`) and
  `snowflake` (key-pair auth via env vars). `profiles.yml` is never committed; only
  `dbt/profiles.example.yml` is.

## 5. Orchestration *(planned, P5)*

- **Compose services**: `postgres` (`postgres:17.10-bookworm`, metadata only), `airflow-init`,
  `airflow-apiserver`, `airflow-scheduler`, `airflow-dag-processor`, `airflow-triggerer`.
  Executor: `LocalExecutor`. No Redis or Celery, so the stack stays small.
- **Image**: `apache/airflow:3.3.2-python3.12` + providers (installed with the official constraints
  file) + an isolated dbt venv at `/opt/dbt-venv` built from `dbt-runtime.lock.txt`.
- **DAG `superstore_replay`**: one run per replay month (logical date = batch month):
  `replay_batch → upload_s3 → copy_into_raw → dbt_build → data_health → publish_views`.
  Every task is idempotent per batch month, so reruns are safe.
- **DAG `synthetic_events_load`**: waits for the processed-events manifest in S3, then
  `copy_into_events_synthetic → dbt_build(tag:synthetic)`.
- **Spark is not run by Airflow.** Event processing runs in the Spark environment or container
  (`make events-process`), and Airflow only loads its Parquet outputs. This keeps the JVM and the
  Spark/pandas 2.x stack out of the Airflow image and avoids mounting the Docker socket.
- **Connections** come from environment variables (`AIRFLOW_CONN_*`) populated from `.env`;
  nothing is stored in DAG code.

## 6. Event-processing extension *(planned, P6)*

- Generator (Spark env, Python): seeded with numpy `Generator`, versioned schema, writes Parquet
  partitioned by `event_date`.
- PySpark job (`local[*]` by default): dedupe → sessionise (30-minute inactivity, configurable)
  → step flags per session → daily funnel and conversion by step, segment and market.
  Output: Parquet + manifest.
- Benchmark: fixed volumes (sizes decided in P6), N repetitions, wall-clock per stage, Spark
  config, and machine spec captured automatically. Raw results are stored in
  `docs/evidence/local/`.

## 7. Workflows

### 7.1 Local development (mode L)

```text
make setup → make doctor → make test → make lint
              (P1+) make replay → make validate → (P4) make transform   [dbt target: local/DuckDB]
              (P6)  make events-generate → make events-process → make benchmark
```

### 7.2 Integration run (mode I): only after resource authorisation

```text
make doctor MODE=integration      # config present (not proof of connectivity)
make ingest                       # real S3 upload + Snowflake COPY INTO; IDs captured
make transform                    # dbt build --target snowflake; run_results.json kept
make validate && make publish
Airflow: trigger superstore_replay for one month, then a backfill; capture run_ids
Power BI Desktop (Windows): refresh against PUBLISH; screenshot + refresh time + row counts
```

### 7.3 CI *(planned, P1)*

GitHub Actions on push/PR: `make setup`, `make lint`, `make test`; later also dbt on DuckDB and a
Spark smoke job (Temurin 17/21). No cloud secrets are used in the default workflow.

## 8. Cloud resource plan (DRAFT, NOT AUTHORISED)

Nothing here will be created until the owner reviews and authorises it. All resources are tagged
or commented `project=ecommerce-analytics` so they can be told apart from unrelated resources,
which will not be touched.

### 8.1 AWS

| Resource | Configuration | Billing driver |
|----------|--------------|----------------|
| S3 bucket (1), owner-chosen globally unique name, region = owner's choice | Block Public Access (all four) on; SSE-S3; versioning on; lifecycle rule: expire non-current versions after 30 days, abort incomplete multipart uploads after 7 days | Storage (source ≈ 15 MB; event volumes set in P6) + requests |
| IAM role `ecom-snowflake-s3-read` | Trusted only by the Snowflake integration's IAM user with its external ID; `s3:GetObject`, `s3:GetObjectVersion` on the project prefix; `s3:ListBucket` limited to that prefix | None |
| IAM policy for the pipeline principal | `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject` on the prefix; `s3:ListBucket` limited to the prefix | None |

Not used: Glue, Lambda, EMR, MWAA, Redshift, KMS customer-managed keys.

### 8.2 Snowflake

| Object | Configuration | Billing driver |
|--------|--------------|----------------|
| Warehouse `ECOM_WH` | `XSMALL`, `AUTO_SUSPEND = 60`, `AUTO_RESUME = TRUE`, `INITIALLY_SUSPENDED = TRUE` | Credits while running (X-Small = 1 credit/hour per Snowflake docs, billed per second after the first minute) |
| Resource monitor `ECOM_RM` | Monthly credit quota chosen by the owner; notify at 75%, suspend at 100% | None |
| Database `ECOM_ANALYTICS` + schemas from §3.2 | Standard tables, `DATA_RETENTION_TIME_IN_DAYS = 1` | Storage (small) |
| Storage integration `ECOM_S3_INT` + external stage `RAW.LANDING_STAGE` | Allowed location limited to the project prefix | None |
| Roles | `ECOM_LOADER` (RAW write), `ECOM_TRANSFORMER` (dbt), `ECOM_REPORTER` (PUBLISH read only) | None |
| Users | `ECOM_PIPELINE_SVC` (key-pair, TYPE = SERVICE); BI user with `ECOM_REPORTER` | None |

The setup is delivered as reviewed scripts (`infra/snowflake/*.sql`, `infra/aws/*.json`) in P2/P3
and run by the owner or by the agent after explicit approval. Teardown scripts are delivered
alongside them.

## 9. Security

- Secrets: `.env` (git-ignored), AWS credential chain or SSO profile, Snowflake key-pair file
  outside the repo. `.gitignore` blocks `.env*`, keys and `profiles.yml`; `doctor` fails if
  any of them is tracked.
- Least privilege: separate roles for loading, transforming and reporting; S3 access limited to
  the project prefix.
- Evidence and logs record identifiers (query IDs, ETags, run IDs), never credentials, account
  locators in URLs, or connection strings.
- The Power BI artifact for the new report is saved as a `.pbit` template plus screenshots; no
  embedded credentials.
