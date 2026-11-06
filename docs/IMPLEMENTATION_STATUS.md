# Implementation Status

Last updated: 2026-11-07, end of Phase 0. Branch: `feature/platform-foundation`.

Status legend: ✅ done (with evidence) · 🟡 in progress · ⏳ not started · ⛔ blocked.
Mode tags: **L** = local evidence counts · **I** = only integration evidence counts
([contract §6](PROJECT_CONTRACT.md#6-verification-modes)).

## Phase summary

| Phase | Scope | Status | Blocked by |
|-------|-------|--------|------------|
| P0 | Repository inspection, contract, architecture, version matrix, command runner, doctor | ✅ | n/a |
| P1 | Fixtures, product profiling, replay, local data-health checks, CI workflow | ⏳ | n/a |
| P2 | S3 bucket + upload of replay batches | ⏳ | B1, B5 |
| P3 | Snowflake setup, external stage, `COPY INTO RAW`, load audit | ⏳ | B2, B5 |
| P4 | dbt project: staging → marts, tests, data-health mart (DuckDB local, Snowflake integration) | ⏳ | B2 for the I checks |
| P5 | Airflow in Docker Compose; replay and events DAGs | ⏳ | B3; B1/B2 for the I checks |
| P6 | Synthetic events, PySpark processing, Parquet, benchmark | ⏳ | n/a (local); B1/B2 for loading |
| P7 | Power BI report on Snowflake `PUBLISH`, `make publish` | ⏳ | B2, B4 |
| P8 | `make demo`, README refresh (incl. DH-10 correction), final evidence review | ⏳ | n/a |

## P0: Foundation (✅ complete)

### Findings
- The local folder was **not a git repository**. Its contents match `origin/main@53e9eb7` except
  for (a) CRLF line endings on README/SQL/CSV, (b) the executable bit on all files and (c) **one
  genuine local edit**: a comment added to notebook cell 5 (`df.describe()`), with cells 3 and 5
  re-executed. Git was attached without touching the working tree (`git init` →
  `fetch` → `reset --mixed origin/main`). The repo-local setting `core.fileMode=false` and the new
  `.gitattributes` neutralise (a) and (b). The notebook edit is left **uncommitted** for the
  owner to decide (D2).
- There is no raw data: the only input is the processed CSV, and the notebook rewrites it in place
  (cell 9). The contract therefore fingerprints it as an immutable snapshot.
- Profiling found key and quality issues that change published KPIs: order key, customer key,
  two inconsistent discount bucketings, and a README retention claim contradicted by the data.
  These are recorded as data-health register DH-01…DH-10 in the contract.
- Runtime: macOS arm64, 24 GB RAM, Python 3.14 (system) with uv 0.11.19 supplying 3.12.13, Temurin
  JDK 21, Docker Desktop CLI 29.5.2 (daemon stopped), AWS CLI 2.34 (unconfigured), no Snowflake
  or dbt config, GNU Make 3.81, `gh` authenticated.
- PySpark 4.2.0 warns that pandas ≥ 3 is not fully supported, which confirms that the Spark
  environment must stay separate (pandas 2.3.3) from core/Airflow (pandas 3.0.5).

### Acceptance checks

| # | Check | Mode | Result | Evidence |
|---|-------|------|--------|----------|
| 0.1 | Feature branch created from `origin/main`; nothing pushed, nothing merged | L | ✅ | `git branch -vv`; [evidence](evidence/local/2026-11-07-phase0.md#git) |
| 0.2 | Original artifacts unchanged (CSV fingerprint equals `53e9eb7` blob) | L | ✅ | `doctor` source-snapshot PASS |
| 0.3 | Contract, architecture and status docs exist | L | ✅ | `docs/` |
| 0.4 | All lock files resolve under the version-age policy | L | ✅ | `make lock` |
| 0.5 | Airflow 3.3.2 + providers resolve against the official constraints | L | ✅ | `uv pip compile -c constraints-3.12.txt` (175 pkgs) |
| 0.6 | `make setup` builds both environments | L | ✅ | evidence file |
| 0.7 | `make doctor` passes in local mode and reports integration gaps without printing secrets | L | ✅ | evidence file + `test_integration_mode_never_prints_secret_values` |
| 0.8 | `make test` passes | L | ✅ | 18 passed |
| 0.9 | `make lint` passes | L | ✅ | ruff: all checks passed |
| 0.10 | Pending commands exit non-zero | L | ✅ | `make ingest` → exit 2 |
| 0.11 | Spark 4.2.0 runs on local Java 21 with Arrow → pandas 2.3.3 | L | ✅ | ad-hoc sanity run (not a test; Spark smoke tests come in P6) |

## Planned acceptance checks (later phases)

| Phase | # | Check | Mode |
|-------|---|-------|------|
| P1 | 1.1 | Fixtures cover DH-01…DH-09 edge cases | L |
| P1 | 1.2 | `make replay` produces 48 monthly batches whose row total is 51,290 and whose manifests reproduce byte for byte on rerun | L |
| P1 | 1.3 | `make validate` (local) emits a result for every DH check | L |
| P1 | 1.4 | GitHub Actions runs setup, lint and test on a PR | L (CI) |
| P2 | 2.1 | Batches present in S3 with ETags matching local hashes; a rerun uploads nothing | **I** |
| P3 | 3.1 | `RAW.SUPERSTORE_ORDER_LINES` row count = 51,290; `LOAD_AUDIT` matches manifests; a reload is idempotent | **I** |
| P4 | 4.1 | `dbt build --target local` passes on DuckDB | L |
| P4 | 4.2 | `dbt build --target snowflake` passes; mart totals reconcile to source (sales 12,642,905; profit 1,467,457.29) | **I** |
| P4 | 4.3 | Order count on the `(order_id, customer_id)` key = 25,753 | L + **I** |
| P5 | 5.1 | DAGs import without errors in the Airflow 3.3.2 image | L |
| P5 | 5.2 | `superstore_replay` completes for one month and for a backfill against real S3 + Snowflake | **I** |
| P6 | 6.1 | Same seed + version → identical event Parquet (hash) | L |
| P6 | 6.2 | Spark smoke tests pass (`local[2]`) | L |
| P6 | 6.3 | Benchmark results stored with machine spec and raw timings | L |
| P6 | 6.4 | Processed events loaded to `EVENTS_SYNTHETIC`; every row has `is_synthetic = true` | **I** |
| P7 | 7.1 | Power BI Desktop refreshed against `PUBLISH`; totals match Snowflake; Synthetic page shows its banner | **I** (manual, Windows) |
| P8 | 8.1 | `make demo` runs end to end on a clean clone (local mode) | L |

## Blockers

| ID | Blocker | Needed by | Owner action |
|----|---------|-----------|--------------|
| B1 | No AWS credentials, region or bucket configured | P2 | Provide an account, a profile and a region (contract §8) |
| B2 | No Snowflake account or service user | P3 | Provide account details and an admin to run the reviewed setup |
| B3 | Docker daemon not running | P5 | Start Docker Desktop; allocate ≥ 4 GB (8 GB recommended) |
| B4 | No Windows environment for Power BI Desktop | P7 | Provide a Windows 10/11 machine or VM |
| B5 | Cloud resource plan not yet authorised | P2/P3 | Review [ARCHITECTURE §8](ARCHITECTURE.md#8-cloud-resource-plan-draft--not-authorised) |

## Open decisions for the owner

| ID | Decision | Default if no answer |
|----|----------|---------------------|
| D1 | Push `feature/platform-foundation` to GitHub? | Not pushed |
| D2 | Commit the local notebook edit (cell 5 comment + re-run outputs)? | Left uncommitted, untouched |
| D3 | AWS region (Snowflake account in the same region) | Required before P2 |
| D4 | Snowflake monthly credit quota for `ECOM_RM` | Required before P3 |
| D5 | Publish to the Power BI Service (needs a licence) or Desktop only? | Desktop only |

## Change log

- 2026-11-07: Phase 0 completed: repository inspected, git attached, contract, architecture and
  status written, environments locked and built, `setup`/`doctor`/`test`/`lint`/`lock` implemented.
