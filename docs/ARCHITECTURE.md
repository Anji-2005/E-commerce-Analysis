# Architecture

Component responsibilities, data flows and workflows for the e-commerce analytics platform.
Binding decisions are in [PROJECT_CONTRACT.md](PROJECT_CONTRACT.md); progress is tracked in
[IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md); the concrete cloud plan is in
[CLOUD_RESOURCE_PLAN.md](CLOUD_RESOURCE_PLAN.md). Components marked *(planned, Pn)* do not
exist yet.

## 1. System overview

```mermaid
flowchart LR
  subgraph Repo["Repository (immutable inputs)"]
    SNAP["superstore_cleaned.csv<br/>sha256 5957bb14…"]
  end

  subgraph Core["Core pipeline (Python 3.12)"]
    REPLAY["replay<br/>monthly batches + manifests"]
    VALID["validate<br/>quality gate"]
  end

  subgraph Ext["Event extension (Spark env)"]
    GEN["events-generate<br/>seeded SYNTHETIC events"]
    SPARK["events-process<br/>PySpark → Parquet"]
  end

  subgraph AWS["Amazon S3 (one private bucket)"]
    RO["raw/orders/"]
    RE["raw/events/"]
    CE["curated/events/"]
    Q["quarantine/"]
    M["manifests/"]
  end

  subgraph SF["Snowflake: ECOM_ANALYTICS"]
    RAW["RAW"]
    WORK["WORK (dbt working models)"]
    OPS["OPS (stages, audit, data health)"]
    REP["REPORTING (published marts)"]
    EVS["EVENTS_SYNTHETIC"]
  end

  AF["Airflow 3.3.2<br/>(Docker Compose, Postgres metadata)"]
  PBI["Power BI Desktop<br/>(Windows, ECOM_REPORTER read-only)"]

  SNAP --> REPLAY --> RO --> RAW --> WORK --> REP --> PBI
  REPLAY -. rejects .-> Q
  REPLAY --> M
  VALID --> OPS
  VALID -. gates .-> REP
  GEN --> RE --> SPARK --> CE --> EVS --> WORK
  AF -. orchestrates .-> REPLAY
  AF -. orchestrates .-> RAW
  AF -. orchestrates .-> WORK
  AF -. orchestrates .-> VALID
  AF -. triggers, monitors, retries .-> GEN
  AF -. triggers, monitors, retries .-> SPARK
```

## 2. Component responsibilities

| Component | Responsibility | Does **not** | Phase |
|-----------|----------------|--------------|-------|
| `scripts/doctor.py` | Local: toolchain, environments, source fingerprint, secret hygiene. Integration: read-only probes of AWS identity, bucket posture, Snowflake key-pair login, roles, warehouse, stage | Change cloud resources; print secret values | P0 ✅ / P2 (code ✅, cloud BLOCKED) |
| Analytics package `src/ecom_analytics` | Read-only snapshot loader (checksum, exact money, line key), metric definitions, baseline artifact, offline SQL parity runner | Write the snapshot; serve as a warehouse | P1 ✅ |
| Analysis notebook | Exploration and charts using the package; runs start to finish (`make notebook`) | Write files; define metrics | P1 ✅ |
| Platform package `src/ecom_platform` | Configuration and validation, plan and approval fingerprint, redaction, SQL rendering, key-pair generation, CloudFormation deploy/teardown, smoke test | Provision anything without a matching approval token | P2 (code ✅, cloud BLOCKED) |
| Replay (`make replay`) | Split the snapshot into monthly batches with manifests (row count, schema, content hash, source fingerprint, line keys `<version>:<row>`) | Change values; shift dates; invent source ids | P3 |
| Ingest (`make ingest`) | Upload batches + manifests (skip unchanged by checksum); `COPY INTO RAW`; load audit; rejects to `quarantine/`. **Real dataset upload on hold** until its permitted use is clarified | Transform data | P3 |
| dbt project (`make transform`) | WORK (staging/intermediate) → REPORTING marts; tests | Load raw files; call cloud APIs | P4 |
| Quality gate (`make validate`, `make publish`) | Data-health checks into `OPS`; publish to `REPORTING` only when blocking checks pass | Fix data silently; publish failing builds | P5 |
| Airflow | Schedule, trigger and monitor replay, load, dbt, gate **and Spark** tasks; retries, timeouts, failure propagation | Import PySpark or dbt into its own Python environment; hold business logic | P6 |
| Synthetic generator | Seeded, versioned clickstream with `is_synthetic=true` | Produce orders or revenue | P7 |
| PySpark job | Sessionise events, build funnel steps, write partitioned Parquet and a run manifest. Runs locally via `make events-process`; in integration it is **triggered and monitored by Airflow** | Write to Snowflake directly; share an interpreter with Airflow | P7 |
| Power BI report (new) | Pages: Executive, Retention, Discount, Regional, Data Health, Synthetic Funnel (with banner), reading `REPORTING` as `ECOM_REPORTER` | Overwrite `dashboard/PowerBI_file.pbix` | P8 |
| CI, benchmarks, docs | GitHub Actions running local-mode checks; Spark benchmark harness; portfolio documentation | Treat local success as integration evidence | P9 |
| Final acceptance | End-to-end integration run and acceptance tests across all components | n/a | P10 |

## 3. Storage layout

### 3.1 S3: one dedicated private bucket (`ECOM_S3_BUCKET`)

```text
raw/orders/batch_month=YYYY-MM/part-0000.<fmt>        (P3; on hold for the real dataset)
raw/orders/batch_month=YYYY-MM/_manifest.json
raw/events/gen_version=v1/seed=N/event_date=YYYY-MM-DD/*.parquet      (P7, synthetic)
curated/events/{sessions,funnel_daily}/event_date=YYYY-MM-DD/*.parquet (P7, synthetic)
quarantine/<source>/<run_id>/...                      (rejected inputs, with reason files)
manifests/<run_id>.json                               (run-level manifests)
smoke/<run_id>/fixture.csv                            (P2 smoke test only; generated; 1-day expiry)
```

Security: Block Public Access on, SSE-S3, ACLs disabled, TLS ≥ 1.2 enforced by the bucket
policy, versioning with 30-day expiry of non-current versions. **The bucket is never made public.**

### 3.2 Snowflake (`ECOM_ANALYTICS`)

| Schema | Written by | Contents |
|--------|-----------|----------|
| `RAW` | `ECOM_LOADER` (`COPY INTO`) | Landed source tables, with `_line_key`, `_batch_month`, `_manifest_sha256`, `_loaded_at` |
| `WORK` | `ECOM_TRANSFORMER` (dbt) | Staging and intermediate models |
| `OPS` | loader + transformer | External stages (`STG_RAW`, `STG_CURATED`, `STG_MANIFESTS`, `STG_SMOKE`), file formats, load audit, data-health results |
| `REPORTING` | `ECOM_TRANSFORMER` (gated publish) | Marts and views for BI; `ECOM_REPORTER` has read-only access here only |
| `EVENTS_SYNTHETIC` | transformer | Synthetic sessions and funnel tables; every table includes `is_synthetic` |

### 3.3 Line identity used for ingestion

`_line_key = <first 12 hex of the snapshot SHA-256>:<1-based data row number>`
(e.g. `5957bb1427e3:000001`). This is a **pipeline-assigned identity tied to this snapshot
version and row position. It is not an original source identifier**: the upstream `row_id` was
dropped before the CSV was produced, and the dataset is deliberately not re-downloaded to recover
it. Re-loading the same file yields the same keys (idempotent); a different file version yields
different keys.

## 4. dbt design *(planned, P4)*

- **Sources**: `RAW.superstore_order_lines`, `EVENTS_SYNTHETIC.*`, with freshness on `_loaded_at`.
- **WORK / staging**: `stg_superstore__order_lines` keeps `_line_key`, ignores `column`,
  normalises market codes, applies the canonical discount bands, and computes null-safe margins.
- **WORK / intermediate**: `int_orders` at the selected analytical order key (`order_id`,
  `customer_id`, `order_date`), `int_customer_orders` (observed customer accounts).
- **REPORTING marts**
  - Retention: `dim_customers`, `fct_orders`, `customer_cohort_monthly`, `customer_repeat_365d`.
  - Discount: `discount_band_profitability`, `category_discount_matrix`.
  - Regional: `regional_performance` at (`market`, `region`) and (`country`, `state`).
  - Health: data-health results in `OPS`, surfaced through a reporting view.
  - Synthetic: `fct_sessions_synthetic`, `funnel_daily_synthetic` (tag `synthetic`).
- **Reconciliation**: marts are tested against `baselines/superstore_baseline.v1.json`.
- **Portability**: dbt cross-database macros. DuckDB serves only for offline checks (contract §2).
- **Targets**: `snowflake` (key-pair auth via env vars), plus an offline-check target.
  `profiles.yml` is never committed.

## 5. Orchestration *(planned, P6)*

- **Compose services**: `postgres` (`postgres:17.10-bookworm@sha256:9b18b783…`, metadata only),
  `airflow-init`, `airflow-apiserver`, `airflow-scheduler`, `airflow-dag-processor`,
  `airflow-triggerer`. Executor: `LocalExecutor`.
- **Image**: `docker/airflow/Dockerfile` (P2): `apache/airflow:3.3.2-python3.12` pinned by digest,
  providers under the vendored official constraints, and an isolated dbt venv at `/opt/dbt-venv`.
- **AWS credentials in containers**: the pipeline role via a mounted, read-only AWS config. SSO
  session expiry has to be handled in P6. No access keys.
- **DAG `superstore_replay`**: one run per replay month:
  `replay_batch → upload_s3 → copy_into_raw → dbt_build → quality_gate → publish`.
  Idempotent per batch month.
- **DAG `synthetic_events_pipeline`: Airflow triggers, monitors and handles failures of Spark.**
  `generate_events → spark_process → validate_spark_output → load_events_synthetic → dbt_build(tag:synthetic)`.
  - *Dependency separation:* Spark runs from its own environment (`docker/spark/Dockerfile` /
    `spark.lock.txt`: PySpark 4.2, pandas 2.3, JRE 17), launched as a separate process. Airflow's
    interpreter never imports PySpark.
  - *Monitoring:* driver output goes to the task log. A run manifest records inputs, row counts,
    duration, config and exit status. `execution_timeout` bounds runtime.
  - *Failure handling:* a non-zero exit fails the task. Retries use backoff. Outputs land in a
    `run_id`-scoped path and are promoted only after validation. Downstream tasks stop after a
    failure. Callbacks only log; no emails or external messages.
  - *Open choice (decided with measurements in P7):* (a) a separate venv + JRE in the Airflow
    worker image; (b) a dedicated Spark container started by Airflow, with restricted
    Docker-socket access. Kubernetes and remote clusters are excluded.
- **Connections** come from environment variables populated from `.env`; nothing is stored in
  DAG code.

## 6. Event-processing extension *(planned, P7)*

- Generator: seeded numpy `Generator`, versioned schema, Parquet partitioned by `event_date`.
- PySpark job (`local[*]` by default): dedupe → sessionise (30-minute inactivity) → step flags →
  daily funnel by step, segment and market. Output: Parquet + manifest.
- Benchmark (P9): fixed volumes and repetitions, with machine spec captured. Raw results are
  stored in `docs/evidence/local/`.

## 7. Workflows

### 7.1 Local development (mode L)

```text
make setup → make doctor → make lint → make test                  (P0)
make baseline-check → make notebook   (or: make check)            (P1)
make cloud-plan → make cloud-lint → make cloud-render             (P2, offline)
make replay                                                       (P3)
make transform → make validate → make publish                     (P4–P5; DuckDB only for offline checks)
make events-generate → make events-process                        (P7)
make benchmark                                                    (P9)
```

### 7.2 Integration run (mode I): only after the owner's authorisation

```text
make doctor MODE=integration      # read-only probes; BLOCKED counts as failure
make aws-apply / Snowflake bootstrap / make aws-apply / stages   # docs/SETUP.md B5–B7
make smoke-cloud                  # generated fixture S3 -> stage -> temp table -> verify -> cleanup
(P3+) make ingest, make transform, make validate, make publish; Airflow runs; Power BI refresh
```

### 7.3 CI *(planned, P9)*

GitHub Actions on push/PR: `make setup`, `make check`, `make cloud-lint`, offline dbt/SQL
checks, Spark smoke (Temurin 17/21). No cloud secrets are used in the default workflow.

## 8. Cloud resources

See [CLOUD_RESOURCE_PLAN.md](CLOUD_RESOURCE_PLAN.md) for the plan: names, regions, types,
permissions and cost drivers. Setup is in [SETUP.md](SETUP.md); costs and teardown in
[COST_AND_CLEANUP.md](COST_AND_CLEANUP.md). Infrastructure code: `infra/aws/ecom-foundation.yaml`
(CloudFormation) and `infra/snowflake/*.sql` (templates rendered by `make cloud-render`). All
of it is idempotent and tagged or commented `project=ecommerce-analytics`.

## 9. Security

- **Secrets:** AWS through named profiles (SSO / assumed role); no access keys are created, and
  their presence triggers a warning. Snowflake through an encrypted key pair outside the repo.
  `.gitignore` blocks `.env*`, keys, rendered `build/` files and credentials files, and `doctor`
  fails if any is tracked.
- **Redaction:** `ecom_platform.redaction` masks private keys, AWS key ids, secrets and passwords
  in key=value pairs and URLs, Snowflake hostnames, AWS account ids in ARN/account contexts
  (last 4 digits kept), long tokens and registered values (passphrase, external id). It applies to
  every log line, error message and evidence file from the platform code.
- **Least privilege:** separate loader, transformer and reporter roles. A read-only Snowflake
  read role limited to four prefixes. The pipeline role may delete only under `smoke/`.
  `ACCOUNTADMIN` is used only in the one-time bootstrap.
- **Approval gate:** cloud-changing commands require `ECOM_PROVISIONING_APPROVAL` equal to the
  current plan fingerprint.
- **Data:** the real dataset is not uploaded until its permitted use is clarified. The Power BI
  artifact will be a `.pbit` plus screenshots, with no embedded credentials.
