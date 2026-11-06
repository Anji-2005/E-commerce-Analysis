# Implementation Status

Last updated: 2026-11-07, end of Phase 1. Branch: `feature/platform-foundation` (local only; not
pushed, not merged).

Status legend: ✅ done (with evidence) · 🟡 in progress · ⏳ not started · ⛔ blocked.
Mode tags: **L** = local evidence counts · **I** = only integration evidence counts
([contract §6](PROJECT_CONTRACT.md#6-verification-modes)).

## Phase summary

Phases 0, 1, 3 and 9 follow the owner's phase sequence. **Rows marked † are my reconstruction**:
the original phase prompts were not available to me, so their scope and order need the owner's
confirmation.

| Phase | Scope | Status | Prerequisites |
|-------|-------|--------|---------------|
| P0 | Repository inspection, contract, architecture, version matrix, command runner, doctor | ✅ | n/a |
| P1 | Analytical audit, metric definitions, reproducible baseline, notebook/SQL corrections, fixture tests | ✅ | n/a |
| P2† | Local data-health checks (`make validate`, local mode) for DH-01…DH-14 | ⏳ | n/a |
| P3 | Historical replay: monthly batches + manifests (`make replay`) | ⏳ | n/a |
| P4† | S3 landing and Snowflake RAW load (`make ingest`) | ⏳ | B1, B2, B5 |
| P5† | dbt models (staging → marts, data-health mart) on Snowflake | ⏳ | B2 for the I checks |
| P6† | Airflow in Docker Compose: replay/load/dbt DAGs | ⏳ | B3; B1/B2 for the I checks |
| P7† | Synthetic events, PySpark processing (triggered and monitored by Airflow), Parquet, benchmark | ⏳ | n/a (local); B1–B3 for integration |
| P8† | Power BI on Snowflake `PUBLISH`, `make publish` | ⏳ | B2, B4 |
| P9 | Comprehensive CI (GitHub Actions), `make demo`, README refresh (DH-10), final evidence review | ⏳ | n/a |

**Re-sequenced from Phase 0 (no completed work discarded):** replay moved from "P1" to **P3**, CI
from "P1" to **P9**, and fixtures became Phase 1 fixture tests (done). Local data-health checks
moved to P2†. Every pending Make target still exits with code 2.

## P0: Foundation (✅ complete)

Evidence: [evidence/local/2026-11-07-phase0.md](evidence/local/2026-11-07-phase0.md). The phase
numbers inside that file are the pre-renumbering ones and are left unedited as a historical record.

| # | Check | Mode | Result |
|---|-------|------|--------|
| 0.1 | Feature branch from `origin/main`; nothing pushed or merged | L | ✅ |
| 0.2 | Source snapshot fingerprint equals the `53e9eb7` blob | L | ✅ |
| 0.3–0.11 | Docs, locks, Airflow constraints, setup, doctor, tests, lint, pending exit codes, Spark/Java sanity | L | ✅ |

## P1: Analytical baseline and reproducibility (✅ complete)

Evidence: [evidence/local/2026-11-07-phase1.md](evidence/local/2026-11-07-phase1.md). Findings:
[DATA_AUDIT.md](DATA_AUDIT.md). Definitions: [METRIC_DICTIONARY.md](METRIC_DICTIONARY.md).

### Delivered
- **Owner's notebook edit preserved:** backed up (copy + patch + `refs/backups/owner-notebook-edit-2026-11-07`;
  patch verified to rebuild the file byte for byte) and committed verbatim as `1f9d418`. A
  cell-by-cell diff shows **three** changes: the `df.describe()` comment (kept verbatim), cell 15
  converted from code to markdown (which makes the notebook runnable; kept, since all prose is in
  markdown), and execution counts cleared on cells 3 and 5.
  *Correction:* the `1f9d418` commit message and the Phase 0 summary described only the comment,
  and wrongly said cells 3 and 5 were re-executed. The commit was not rewritten; this entry and
  the backup README are the corrected record.
- **Audit:** original notebook executed against a copy. Profile, provenance, and order, customer,
  product and geographic identity were investigated as hypotheses.
- **Package `src/ecom_analytics`:** read-only checksum-verified loader, exact fixed-point money,
  deterministic line key, metric definitions, baseline builder, offline SQL runner.
- **Baseline artifact:** `baselines/superstore_baseline.v1.json` (source checksum, calculation
  version 1.0.0, totals, 12 segment views, original values verbatim, reconciliation with reasons).
- **Notebook:** revised in place; read-only; runs start to finish; byte-stable re-runs.
- **SQL:** revised in place; selected analytical keys; portable subset; offline parity with Python.
- **Tests:** 90 default tests + 1 notebook-execution test. A mutation check confirmed they fail
  when the discount boundary or the order key is broken.
- **Commands:** `make baseline`, `baseline-check`, `notebook`, `check`.

### Acceptance checks

| # | Check | Mode | Result | Evidence |
|---|-------|------|--------|----------|
| 1.1 | Original input unchanged | L | ✅ | SHA-256 before/after each step; `test_loading_never_modifies_the_snapshot`; runner check |
| 1.2 | Notebook executes successfully, start to finish | L | ✅ | `make notebook`: 36 code cells, no errors; `test_notebook_executes`. (The `main` version failed at cell 15 with `SyntaxError`; the owner's version ran) |
| 1.3 | Revised SQL and Python agree on core reference metrics | L (DuckDB, offline) | ✅ | `tests/test_sql_parity.py`: 8 query checks × (fixture, snapshot) = 16 cases |
| 1.4 | Recommendations reflect verified findings and limits | L | ✅ | Notebook §8; DATA_AUDIT §8 |
| 1.5 | Source uncertainty documented, not silently corrected | L | ✅ | DATA_AUDIT §2, §10; contract §3 |
| 1.6 | Provenance traced; raw unavailable; baseline immutable with checksum | L | ✅ | DATA_AUDIT §2 |
| 1.7 | Record keys defined with limitations | L | ✅ | Contract §3.2; DATA_AUDIT §3.3–4 |
| 1.8 | Metric dictionary covers all required metrics | L | ✅ | METRIC_DICTIONARY.md |
| 1.9 | Baseline artifact reproduces byte for byte | L | ✅ | `make baseline-check`; `test_committed_baseline_reproduces_byte_for_byte` |
| 1.10 | Fixture tests: mixed-sign orders, zero sales, discount boundaries, shared names, duplicate file vs repeated record | L | ✅ | `tests/test_metrics.py` |
| 1.11 | Original KPIs preserved; corrected metrics explained | L | ✅ | Baseline `original_reported` + `reconciliation_to_original` |
| 1.12 | Snowflake execution of revised SQL | **I** | ⏳ not attempted (no access) | none; DuckDB parity does **not** count |

### Results (corrected baseline vs original)

| Metric | Original (provisional) | Corrected | Why |
|--------|------------------------|-----------|-----|
| Sales | 12,642,905.00 | 12,642,905 | unchanged |
| Dataset-reported profit | 1,467,457.29 | 1,467,457.29128 | unchanged |
| Distinct orders | 25,035 | **25,754** | `order_id` reused across distinct transactions |
| AOV | 505.01 | **490.91** | corrected denominator |
| Loss rate | 24.46% "orders" | 24.46% **lines**; 24.52% orders | mislabelled line rate |
| Repeat-customer rate | 91.26% | 91.26% (+ 64.22% within 365 days) | same value; censoring qualified |
| High-discount group | ≥ 30%: 10,701 lines | > 30%: 10,361 lines | boundary aligned with bands |

## Planned acceptance checks (later phases)

| Phase | # | Check | Mode |
|-------|---|-------|------|
| P2† | 2.1 | `make validate` emits a pass/warn/fail result for every DH check, locally | L |
| P3 | 3.1 | `make replay` produces 48 monthly batches totalling 51,290 lines; manifests reproduce byte for byte; line keys carried through | L |
| P4† | 4.1 | Batches in S3 with ETags matching manifests; a rerun uploads nothing | **I** |
| P4† | 4.2 | `RAW` row count 51,290; sales and profit equal the baseline exactly; reload idempotent | **I** |
| P5† | 5.1 | dbt marts reconcile to `superstore_baseline.v1.json` (totals and segments) | **I** |
| P5† | 5.2 | Revised SQL runs on Snowflake with the same results as the baseline | **I** |
| P6† | 6.1 | DAGs import in the Airflow 3.3.2 image | L |
| P6† | 6.2 | Replay DAG completes for one month and a backfill against real S3 + Snowflake | **I** |
| P7† | 7.1 | Same seed + version → identical event Parquet | L |
| P7† | 7.2 | Spark smoke tests pass (`local[2]`) | L |
| P7† | 7.3 | Airflow triggers the Spark job; a forced failure is retried, surfaced, and leaves no partial output | L (Compose) + **I** |
| P7† | 7.4 | Benchmark results stored with machine spec and raw timings | L |
| P8† | 8.1 | Power BI refreshed against `PUBLISH`; totals match the baseline; Synthetic page shows its banner | **I** (manual, Windows) |
| P9 | 9.1 | CI runs `make check` (incl. notebook), offline dbt/SQL checks and Spark smoke on every PR | L (CI) |
| P9 | 9.2 | `make demo` runs end to end on a clean clone | L |

## Blockers

None blocks Phases 2–3. Cloud provisioning and the related decisions stay **pending** until the
owner authorises them.

| ID | Blocker | Needed by | Owner action |
|----|---------|-----------|--------------|
| B1 | No AWS credentials, region or bucket | P4† | Provide when ready (contract §8) |
| B2 | No Snowflake account or service user | P4† | Provide when ready |
| B3 | Docker daemon not running | P6† | Start Docker Desktop (≥ 4 GB, 8 GB recommended) |
| B4 | No Windows environment for Power BI Desktop | P8† | Provide a Windows 10/11 machine or VM |
| B5 | Cloud resource plan not authorised | P4† | Review [ARCHITECTURE §8](ARCHITECTURE.md#8-cloud-resource-plan-draft--not-authorised) |

## Open decisions for the owner

| ID | Decision | Default if no answer |
|----|----------|---------------------|
| D1 | Push the branch to GitHub? | Not pushed |
| D2 | Keep the owner-edit commit `1f9d418` as a separate commit? | Kept |
| D3 | AWS region (Snowflake account in the same region) | Pending (cloud) |
| D4 | Snowflake monthly credit quota | Pending (cloud) |
| D5 | Power BI Service publishing (needs a licence) | Desktop only |
| D6 | Confirm or correct the † phase titles against the original phase prompts | † order used |
| D7 | Licence position before redistributing the data to S3/BI (DATA_AUDIT §2.2) | Pending |
| D8 | Obtain the upstream Kaggle file to recover `row_id`? (a recorded dataset-version change) | No; current snapshot stays the baseline |

## Change log

- 2026-11-07: Phase 0 completed.
- 2026-11-07: Phase sequence realigned (replay → P3, CI → P9). Phase 1 completed: audit, metric
  dictionary, baseline artifact, corrected notebook and SQL, fixture and parity tests. The order
  key was revised from the Phase 0 hypothesis `(order_id, customer_id)` to the validated
  `(order_id, customer_id, order_date)`.
