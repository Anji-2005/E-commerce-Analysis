# Project Contract

The binding decisions and constraints for extending the Superstore analysis into a reproducible
e-commerce analytics platform. Changes to this contract are made deliberately, in a commit that
explains why, and are reflected in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

- Contract version: 1.2 (Phase 2), 2026-11-07. Changes from 1.1: authoritative phase sequence
  (§7.1); the real-dataset upload is held until permitted use is clarified (§3.1); ingestion
  line identity (§3.4); the cloud foundation commands (§7.2); access requirements (§8).
  Version 1.1 re-validated the order key, documented customer identity limits, narrowed DuckDB
  scope and allowed the Phase 1 notebook/SQL corrections in place.
- Baseline: `origin/main` @ `53e9eb7` ("Completed E-commerce Business Health Analysis project")
- Working branch: `feature/platform-foundation`
- Companion documents: [METRIC_DICTIONARY.md](METRIC_DICTIONARY.md) (definitions),
  [DATA_AUDIT.md](DATA_AUDIT.md) (evidence behind §3)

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

**Local-only tooling.** DuckDB (the Python package, and later `dbt-duckdb`) is used **solely for
offline SQL and fixture checks**. `moto` is used solely for unit tests of S3 code paths. Neither is
part of the platform, a substitute for Snowflake or S3, a source of reported results, or evidence
of Snowflake/S3 integration. Known SQL-dialect differences are listed in
[METRIC_DICTIONARY.md → SQL portability](METRIC_DICTIONARY.md#sql-portability).

## 3. Data contract

### 3.1 Source snapshot

| Item | Value |
|------|-------|
| File | `data/processed/superstore_cleaned.csv` |
| Provenance | Tableau "Global Superstore" sample data → Kaggle `anandaramg/global-superstore` (txt) → Kaggle `fatihilhan/global-superstore-dataset` (CSV, via R) → owner preprocessing (dropped `row_id`, `year`, `market2`, `weeknum`) → original notebook (rewrote the file). See [DATA_AUDIT §2](DATA_AUDIT.md#2-provenance) |
| Raw source | **Not available** in the repository. Upstream preprocessing **cannot be reconstructed**, and the 32-column intermediate was overwritten |
| Licence | **Unresolved** (Kaggle uploads say Apache 2.0 and MIT; the originator is Tableau). Owner decision before redistributing further |
| Rows × columns | 51,290 × 35 |
| Fingerprint | SHA-256 `5957bb1427e3d9ba5ba044668091b2ddf61ff1aac4d0f5b4317b9efbfd8e8751` after CRLF→LF normalisation (equal to the git blob at `53e9eb7`) |
| Order dates | 2011-01-01 → 2014-12-31 (1,430 distinct days) |

Rules:
- The snapshot is **immutable input**. Pipelines read it and never write it. `load_snapshot()`
  refuses any other version, and `make doctor` fails if the fingerprint drifts.
- Lost decimals are never invented and dataset versions are never switched silently. Obtaining
  the upstream file (e.g. to recover `row_id`) would be a deliberate, recorded version change.
- `dashboard/PowerBI_file.pbix`, `images/` and `README.md` are preserved unchanged.
- **The real dataset is not uploaded to S3 or Snowflake, nor published anywhere, until its
  permitted use is clarified.** An uploader's licence on Kaggle does not by itself settle upstream
  rights, and no licence is chosen on the owner's behalf. Cloud smoke tests use entirely
  generated fixtures. The S3 bucket is never made public.
- `notebooks/ecommerce_analysis.ipynb` and `sql/business_queries.sql` were **corrected in place
  in Phase 1** at the owner's request. Originals: git `53e9eb7`; the owner's notebook edit: git
  `1f9d418` and `backups/owner-notebook-edit-2026-11-07/` (local, untracked).

### 3.2 Grain and keys (validated in Phase 1, [DATA_AUDIT §3–7](DATA_AUDIT.md))

Keys were chosen by testing whether attributes are *consistent* within a candidate key, never by
adding fields until rows became unique. The Phase 0 key `(order_id, customer_id)` was a
hypothesis; Phase 1 replaced it.

| Entity | Key | Status and evidence | Known limitation |
|--------|-----|---------------------|------------------|
| Line | `line_key` = `<source version>:<row number>` | Deterministic, tied to the immutable file. The genuine key `row_id` was dropped upstream | Not a business id; changes if the file is re-exported |
| Order | (`order_id`, `customer_id`, `order_date`) → 25,754 | **Selected analytical key, supported by observed consistency**: all 10 non-key order attributes are constant within the key; `order_id` alone is inconsistent for 659 ids | Not confirmed by source docs; the reuse mechanism is unknown |
| Customer | `customer_id` = observed customer account → 4,873 | Market consistency checked: each id has exactly 1 market (and 1 name, 1 segment), so accounts are market-level. 795 names × 5–7 ids each | **Person identity undeterminable**; no person-level metrics |
| Product | (none in Phase 1) | 457 `product_id`s carry more than one name | Analysis at category/sub-category level only |
| Geography | (`market`, `region`); (`country`, `state`); (`country`, `state`, `city`) | Region and state names repeat across markets and countries | Two countries span markets |

Consequences: order counts and AOV use the selected key (25,754 orders vs the original 25,035;
AOV 490.91 vs 505.01). Rankings group by `customer_id`; regional tables by (`market`, `region`).

### 3.3 Data-health register (initial)

Each item becomes an automated check whose result lands in the data-health mart (§1, area 4).

| ID | Finding (measured on snapshot) | Treatment (Phase 1 status) |
|----|-------------------------------|---------------------------|
| DH-01 | `order_id` reused by 659 ids across customers and dates (660 ids map to more than one selected-key order) | Validated order key; reuse counted by SQL `order_id_reuse` ✅ |
| DH-02 | 38 repeated `(order_id, product_id)` lines; 0 exact duplicate rows | All kept; repeated records vs duplicate loads distinguished ✅ |
| DH-03 | Inconsistent discount buckets: upstream `discount_bin`, notebook `discount_band`, notebook `>= 0.30` filter | One canonical band set in Python + SQL ✅ |
| DH-04 | 1 row with `sales = 0` | Null-safe margins; included in totals ✅ |
| DH-05 | `sales` integers (upstream rounding unknown); `profit` ≤ 5 dp | Documented; exact fixed-point sums ✅ |
| DH-06 | 1 `(order_id, customer_id)` with two order dates | Two orders under the selected key ✅ |
| DH-07 | Mojibake in 156 rows (`product_name`, `city`, `state`) | Reported, not repaired (open) |
| DH-08 | Constant column `column` (= 1; Tableau "number of records") | Ignored by the loader ✅; dropped in staging (later) |
| DH-09 | Title-case market codes | Kept; normalisation in staging (later) |
| DH-10 | README one-time-buyer claim contradicted (8.74% one-order accounts overall; Canada's low observed repeat rate, 21 of 181 accounts, is not established poor retention) | Notebook corrected ✅; README refresh in P9 |
| DH-11 | Legacy `profit_margin` changed unit (percent upstream → fraction now) | Not used; margins recomputed ✅ |
| DH-12 | Region and state names repeat across markets and countries | Composite geographic keys ✅ |
| DH-13 | 457 `product_id`s with more than one name; 1 with two sub-categories | Product-level analysis deferred (open) |
| DH-14 | Genuine `row_id` dropped upstream | Deterministic line key; limitation documented ✅ |

Profiling checks that came back clean: no ship date before its order date (lag 0 to 7 days), no
nulls, stored `profit_margin` equals `profit / sales`, `is_loss_order` consistent with `profit < 0`.

### 3.4 Historical replay (not live data), Phase 3

The snapshot is replayed as periodic batches to simulate an incoming order feed.
- Default batch unit: calendar month of `order_date` (48 batches); configurable.
- Each batch is written with a manifest (row count, column list, content hash, source fingerprint,
  generator commit) so loads are idempotent and auditable.
- Every line carries `_line_key = <snapshot version>:<row number>`. This is a pipeline-assigned
  identity bound to the snapshot version and row position, **not an original source
  identifier** (the upstream `row_id` was dropped; the dataset is not re-downloaded to recover it).
  The CSV and baseline version stay unchanged.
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
| `core` (`.venv`) | 3.12 | `requirements/core.in` → `core.lock.txt` | analytics package, notebook execution, replay, ingest, validate, dbt (Snowflake; DuckDB offline checks), tests |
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
| Notebook stack (core) | ipykernel 7.4.0, nbclient 0.11.0, nbformat 5.11.1, matplotlib 3.11.2, seaborn 0.13.2 | Added in P1 for headless execution; resolved under the policy; runs with pandas 3.0.5 without warnings | `core.lock.txt`; `make notebook` |

## 6. Verification modes

| | Local mode (`L`) | Integration mode (`I`) |
|-|------------------|------------------------|
| Purpose | Prove logic is correct and reproducible without cloud access | Prove the real platform works end to end |
| Data | Fixtures (small, committed, edge cases from §3.3) and the local snapshot | Replay batches in a real S3 bucket |
| Storage | Local filesystem; `moto` for S3 code paths in unit tests | Amazon S3 |
| Warehouse | DuckDB, solely for offline SQL/fixture checks (never a Snowflake substitute) | Snowflake |
| Orchestration | DAG import/parse tests; Airflow in Compose without cloud connections | Airflow DAG runs against S3 + Snowflake |
| Spark | `local[*]` smoke tests on small synthetic volumes | Same jobs triggered and monitored by Airflow; outputs loaded to Snowflake |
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

## 7. Phases and commands

### 7.1 Authoritative phase sequence

| Phase | Title |
|-------|-------|
| P0 | Project contract, architecture, environment planning |
| P1 | Analytical audit and reproducible baseline |
| P2 | Runtime, AWS S3, and Snowflake foundation |
| P3 | Historical replay and reliable ingestion |
| P4 | dbt warehouse and business marts |
| P5 | Quality-gated publication |
| P6 | Airflow orchestration |
| P7 | Synthetic events and PySpark |
| P8 | Power BI integration and verification |
| P9 | CI, benchmarks, and portfolio documentation |
| P10 | Final integration and acceptance testing |

A phase with integration acceptance checks is complete only when they pass against the real
services. Scripts, configuration checks and mocks never complete such a phase.

### 7.2 Command contract

All commands go through `make` (GNU Make ≥ 3.81; Windows via WSL2 or Git Bash).

| Command | Purpose | Modes | Status |
|---------|---------|-------|--------|
| `make setup` | Create `.venv` and `.venv-spark` from lock files | L | **Implemented** |
| `make doctor [MODE=integration]` | Check prerequisites; never prints secrets or calls the cloud | L, I | **Implemented** |
| `make test` | Unit, fixture and offline SQL-parity tests (integration and notebook markers excluded) | L | **Implemented** |
| `make lint` | Ruff lint | L | **Implemented** |
| `make lock` | Re-resolve lock files under §5.1 | L | **Implemented** |
| `make baseline` / `baseline-check` | Write / verify `baselines/superstore_baseline.v1.json` | L | **Implemented** (P1) |
| `make notebook` | Execute the analysis notebook start to finish; fail if the input changes | L | **Implemented** (P1) |
| `make check` | lint + test + baseline-check + doctor + notebook execution | L | **Implemented** (P1) |
| `make cloud-plan` / `cloud-lint` / `cloud-render` | Print the resource plan + approval fingerprint; lint the CloudFormation template; render Snowflake SQL into `build/` | L | **Implemented** (P2) |
| `make cloud-external-id` / `snowflake-keygen` | Generate the integration external id; create an encrypted key pair outside the repo | L | **Implemented** (P2) |
| `make aws-apply` / `smoke-cloud` / `aws-teardown` | Deploy the stack (2 passes); real S3→Snowflake smoke test; guarded teardown. **Refuse to run without `ECOM_PROVISIONING_APPROVAL` = plan fingerprint** | I | **Implemented, never run** (no access, not authorised) |
| `make images` | Build the Airflow and Spark images | L | **Implemented, not yet built** (Docker daemon not running) |
| `make replay` | Write snapshot as manifest-tracked batches | L, I | Pending (P3) |
| `make ingest` | Upload batches to S3; load Snowflake RAW | I | Pending (P3) |
| `make transform` | `dbt build` (Snowflake; DuckDB only for offline checks) | L, I | Pending (P4) |
| `make validate` | Data-health checks (quality gate), writing results to `OPS` | L, I | Pending (P5) |
| `make publish` | Quality-gated publication to `REPORTING`, with publish evidence | I | Pending (P5) |
| `make events-generate` | Seeded synthetic events → Parquet | L, I | Pending (P7) |
| `make events-process` | PySpark sessionisation and funnel aggregation → Parquet (Airflow-triggered in integration) | L, I | Pending (P7) |
| `make benchmark` | Measured Spark runs at fixed volumes | L | Pending (P9) |
| `make demo` | Local end-to-end walkthrough using only implemented commands | L | Pending (P10) |


## 8. Access requirements

Nothing below has been provided yet. As of 2026-11-07 this machine has no AWS credentials,
profiles or SSO cache, no Snowflake configuration, no `.env`, and the Docker daemon is not running.
P2 and P3 permit local preparation without cloud access, but **their integration acceptance
checks require real S3 and Snowflake**. Exact permissions:
[CLOUD_RESOURCE_PLAN.md §4](CLOUD_RESOURCE_PLAN.md#4-exact-permissions).

### AWS (needed for P2 integration acceptance)
- An AWS account where a dedicated bucket may be created, after the plan is authorised.
- Named profiles, with no access keys: a setup profile (`ECOM_AWS_ADMIN_PROFILE`) for the one-time
  stack deployment, and a runtime profile (`AWS_PROFILE`) that assumes the `ecom-analytics-pipeline`
  role. Also `AWS_REGION`, `ECOM_S3_BUCKET` and `ECOM_PIPELINE_PRINCIPAL_ARN`.
- The setup principal needs CloudFormation, S3-bucket and `ecom-analytics-*` IAM-role permissions
  (plan §4.1).

### Snowflake (needed for P2 integration acceptance)
- An account, ideally in the same cloud region as the S3 bucket to avoid cross-region transfer.
- A one-time administrator holding USERADMIN, SYSADMIN, SECURITYADMIN and ACCOUNTADMIN to run
  the rendered bootstrap in Snowsight. ACCOUNTADMIN is used only there, never at runtime.
- A service user for the pipeline with **key-pair authentication** (recommended; Snowflake is
  phasing out single-factor password sign-in). The private key stays outside the repo and is
  referenced by `SNOWFLAKE_PRIVATE_KEY_PATH`.
- Environment variables: `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_PRIVATE_KEY_PATH`,
  `SNOWFLAKE_PRIVATE_KEY_PASSPHRASE`, `ECOM_SNOWFLAKE_EXTERNAL_ID`, `ECOM_SNOWFLAKE_IAM_USER_ARN`
  (pass 2) and `ECOM_SNOWFLAKE_CREDIT_QUOTA` (see `.env.example`).

### Docker (needed to build images; required from P6)
- Docker Desktop is installed here (CLI 29.5.2) but the daemon was not running on 2026-11-07.
- At least 4 GB of memory for Docker (8 GB recommended by Airflow's Compose guide) and Compose v2.

### Windows / Power BI (needed for P8)
- Power BI Desktop runs only on Windows. This development machine is macOS (arm64), so a
  Windows 10/11 machine or VM where Power BI Desktop is installed is required.
- Network access from that machine to Snowflake, plus a Snowflake user and role with read-only
  access to the published schema.
- Publishing to the Power BI Service needs a Pro/PPU licence or capacity. Optional, and only if
  the owner wants it.
