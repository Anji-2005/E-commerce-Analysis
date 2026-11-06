# Implementation Status

Last updated: 2026-11-07, Phase 2 local preparation complete. Branch:
`feature/platform-foundation` (local only; not pushed, not merged).

Status legend: ✅ done (with evidence) · 🟡 partially done · ⏳ not started · ⛔ BLOCKED.
Mode tags: **L** = local evidence counts · **I** = only integration evidence against the real
service counts ([contract §6](PROJECT_CONTRACT.md#6-verification-modes)).

## Phase summary (authoritative sequence)

| Phase | Title | Status | Prerequisites still missing |
|-------|-------|--------|------------------------------|
| P0 | Project contract, architecture, environment planning | ✅ | n/a |
| P1 | Analytical audit and reproducible baseline | ✅ (closure checks done) | n/a |
| P2 | Runtime, AWS S3, and Snowflake foundation | 🟡 local preparation done; **integration ⛔ BLOCKED** | B1, B2, B5 (and B3 to build images) |
| P3 | Historical replay and reliable ingestion | ⏳ (local preparation can start) | B1, B2, B5, B6 for integration |
| P4 | dbt warehouse and business marts | ⏳ | B2 |
| P5 | Quality-gated publication | ⏳ | B2 |
| P6 | Airflow orchestration | ⏳ | B3; B1/B2 |
| P7 | Synthetic events and PySpark | ⏳ | none locally; B1–B3 for integration |
| P8 | Power BI integration and verification | ⏳ | B2, B4 |
| P9 | CI, benchmarks, and portfolio documentation | ⏳ | n/a |
| P10 | Final integration and acceptance testing | ⏳ | all of the above |

P2 and P3 allow local preparation without cloud access, but **they are not complete until their
integration checks pass against real S3 and Snowflake**.

## P0: Foundation (✅)

Evidence: [evidence/local/2026-11-07-phase0.md](evidence/local/2026-11-07-phase0.md). Its phase
numbers are pre-realignment and are left unedited as a historical record.

## P1: Analytical audit and reproducible baseline (✅)

Evidence: [evidence/local/2026-11-07-phase1.md](evidence/local/2026-11-07-phase1.md), plus the
closure checks below. Findings: [DATA_AUDIT.md](DATA_AUDIT.md). Definitions:
[METRIC_DICTIONARY.md](METRIC_DICTIONARY.md). Baseline `superstore_baseline.v1.json` and the CSV
are **unchanged**.

- **Owner's notebook edit preserved:** backed up (copy + patch +
  `refs/backups/owner-notebook-edit-2026-11-07`) and committed verbatim as `1f9d418`. It has
  three changes: the `df.describe()` comment (kept verbatim); cell 15 converted from code to
  markdown, which makes the notebook runnable (kept); and execution counts cleared on cells 3 and 5.
  *Correction:* the `1f9d418` commit message and the Phase 0 summary described only the comment,
  and wrongly said cells 3 and 5 were re-executed. The commit was not rewritten.
- **Keys:** (`order_id`, `customer_id`, `order_date`) is the *selected analytical order key*,
  supported by observed consistency; the source's own semantics remain uncertain. `customer_id`
  is an *observed account*, not a proven person. Market consistency was checked (0 of 4,873 ids
  span markets) before calling accounts market-level.

### P1 closure checks (owner review, 2026-11-07) ✅ (`tests/test_phase1_closure.py`)

| Check | Result |
|-------|--------|
| The 365-day repeat rate uses a full eligible follow-up window | ✅ Eligible = first order ≤ 2013-12-31 (4,628 accounts); 245 accounts first seen in 2014 are **excluded**, not counted as non-repeaters; rate 64.22% |
| Canada labelled with period and count; not presented as established poor retention | ✅ "2011-01-02 to 2014-12-30; 181 accounts, 205 orders; 21 of 181 repeat … does not by itself establish poor retention" |
| Discount findings state their grain and avoid universal or causal wording | ✅ Record-level and band-level findings are separate; band negatives are qualified by per-line shares (37.8% / 19.8% / 1.6% of lines still profitable or break-even); a test bans universal/causal words in the claims |
| No unsupported currency symbols | ✅ None in notebook outputs, prose or docs. The original's verbatim strings remain only in the baseline's `original_reported` block, which is quoted, not used |

## P2: Runtime, AWS S3, and Snowflake foundation (🟡 local done · ⛔ integration BLOCKED)

Evidence: [evidence/local/2026-11-07-phase2.md](evidence/local/2026-11-07-phase2.md).
Plan for review: [CLOUD_RESOURCE_PLAN.md](CLOUD_RESOURCE_PLAN.md). Setup:
[SETUP.md](SETUP.md). Costs and teardown: [COST_AND_CLEANUP.md](COST_AND_CLEANUP.md).

### Inspection (2026-11-07, names only)

No `AWS_*`, `SNOWFLAKE_*` or `ECOM_*` environment variables; no `~/.aws` (no profiles, no SSO
cache); `aws sts get-caller-identity` → `NoCredentials`; no Snowflake CLI or config; no `.env`;
Docker daemon not running (Compose v5.1.4 present). AWS CLI 2.34.63 and OpenSSL 3.6.2 are present.

### Verified capabilities (local, exact)

| Capability | Verified by |
|-----------|-------------|
| Reproducible local environments (`core` adds `cfn-lint` 1.58.0; locks re-resolve with no diff) | `make lock`, `make setup` |
| Configuration loading and validation; long-lived AWS keys flagged; private key inside the repo refused | `tests/test_platform_config.py` |
| Plan rendering and an approval fingerprint bound to names, region, quota and account (by hash), ignoring values discovered in pass 2 | tests; `make cloud-plan` |
| Every cloud-changing command refuses to run without a matching approval | tests; `make aws-apply` / `make smoke-cloud` → exit 3 "not authorised" |
| CloudFormation template valid | `make cloud-lint` (cfn-lint 1.58.0, exit 0) |
| Snowflake SQL renders with no unfilled tokens, is idempotent (`IF NOT EXISTS` on every CREATE, no `OR REPLACE`), scoped (teardown drops only `ECOM_*`), injection-safe | tests; offline render with fake values |
| Key-pair generation: encrypted PKCS#8, 0600 key / 0700 directory, refuses repo paths and short passphrases, fingerprint printed | manual offline run (throwaway key, deleted) |
| Redaction of keys, secrets, passwords, Snowflake hosts and account ids (data numbers left intact) | tests |
| `doctor` integration mode runs every probe and reports BLOCKED, without printing secrets; exit 1 | `make doctor MODE=integration`; hermetic test |
| `.gitignore` covers `.env*`, keys, `build/`, credentials files; `.dockerignore` allow-list | `git check-ignore` |

### Acceptance checks

| # | Check | Mode | Result |
|---|-------|------|--------|
| 2.1 | Local setup is reproducible | L | ✅ |
| 2.2 | Separate environments and container definitions for Airflow and Spark | L | 🟡 Dockerfiles written, bases pinned by digest; **not built** (Docker daemon not running) |
| 2.3 | `.env.example` has names and explanations only | L | ✅ |
| 2.4 | Ignore rules cover secrets, bulk data, local artifacts, keys, env files, temporary credentials | L | ✅ |
| 2.5 | Idempotent, project-scoped setup scripts/SQL | L | ✅ statically (lint, render, tests) · ⛔ never executed against real services |
| 2.6 | `doctor` checks config, AWS identity, bucket, Snowflake connectivity, warehouse, stage, Docker, runtime versions | L / **I** | ✅ implemented, local parts pass · ⛔ cloud probes BLOCKED |
| 2.7 | Logs redact credentials and connection details | L | ✅ |
| 2.8 | `docs/SETUP.md`, `docs/COST_AND_CLEANUP.md` (+ resource plan) | L | ✅ |
| 2.9 | Cloud configuration reproducible and scoped *in the cloud* | **I** | ⛔ BLOCKED (not provisioned) |
| 2.10 | Real S3 → Snowflake smoke test with a generated fixture, including cleanup | **I** | ⛔ **BLOCKED**: no AWS or Snowflake access, plan not authorised |
| 2.11 | No credentials in tracked files or tool output | L | ✅ staged-content scan, redaction tests |
| 2.12 | No mock presented as cloud evidence | L | ✅ no integration evidence exists |

### Known gaps (to close before P2 can complete)

- **No unit tests yet** for `keys.py`, the decision logic in `cloud_checks.py`, `smoke.py` or
  `aws_ops.py`. These paths have only been exercised manually and offline (keygen and render),
  and those manual runs found and fixed two real defects: `keygen --dir` passed a string where a
  path was expected (`13ebbb5`), and keygen waited indefinitely at its passphrase prompt when
  there was no terminal (`c5a1cf3`). The integration run will be their first real test.
- Airflow and Spark images have not been built.
- Snowflake SQL has not been executed on Snowflake, and the IAM policies have not been evaluated
  by AWS.

### Remaining setup steps (owner)

1. Decide C1–C5 in [CLOUD_RESOURCE_PLAN §1](CLOUD_RESOURCE_PLAN.md#1-decisions-needed-from-the-owner):
   Snowflake account, region, AWS account and identity, bucket name, credit quota.
2. Configure AWS profiles (SSO) and `.env` ([SETUP §B1–B3](SETUP.md)).
3. Review `make cloud-plan` and authorise it (C6: `ECOM_PROVISIONING_APPROVAL`).
4. Then: AWS pass 1 → Snowflake bootstrap (administrator, Snowsight) → AWS pass 2 → stages →
   `make doctor MODE=integration` → `make smoke-cloud`.
5. Start Docker Desktop to build and verify the images (`make images`).

## Planned acceptance checks (later phases)

| Phase | Check | Mode |
|-------|-------|------|
| P3 | 48 monthly batches totalling 51,290 lines; manifests reproduce; `_line_key` carried through | L |
| P3 | Upload and `COPY INTO RAW` idempotent; RAW totals equal the baseline exactly (**only once dataset upload is permitted**, C7) | **I** |
| P4 | dbt marts reconcile to `superstore_baseline.v1.json`; revised SQL results on Snowflake equal the baseline | **I** |
| P5 | Publication to `REPORTING` blocked when a blocking data-health check fails; succeeds otherwise | L + **I** |
| P6 | DAGs import in the Airflow image; replay DAG completes for one month and a backfill | L + **I** |
| P7 | Deterministic events; Spark smoke; Airflow triggers Spark, retries a forced failure, exposes no partial output | L + **I** |
| P8 | Power BI refreshed against `REPORTING` as `ECOM_REPORTER`; totals match; Synthetic page bannered | **I** (manual, Windows) |
| P9 | CI runs `make check`, `cloud-lint`, offline dbt/SQL checks, Spark smoke; benchmark results with machine spec | L (CI) |
| P10 | End-to-end acceptance on real services from a clean clone | **I** |

## Blockers

| ID | Blocker | Needed by | Owner action |
|----|---------|-----------|--------------|
| B1 | No AWS account access, profiles or region | P2 integration | C1–C3; configure SSO profiles |
| B2 | No Snowflake account or administrator | P2 integration | C1; run the rendered bootstrap |
| B3 | Docker daemon not running | P2 image build; P6 | Start Docker Desktop (≥ 4 GB, 8 GB recommended) |
| B4 | No Windows environment for Power BI Desktop; reporting-user authentication undecided | P8 | Provide a Windows 10/11 machine or VM; decide the auth method |
| B5 | Provisioning not authorised | P2 integration | Review the plan; set the approval fingerprint |
| B6 | Permitted use of the real dataset unclarified (licence unresolved) | P3 integration | Decide whether the dataset may be uploaded to private S3/Snowflake |

## Open decisions for the owner

| ID | Decision | Default if no answer |
|----|----------|---------------------|
| C1–C7 | Cloud plan decisions ([plan §1](CLOUD_RESOURCE_PLAN.md#1-decisions-needed-from-the-owner)) | Nothing is provisioned |
| D1 | Push the branch to GitHub? | Not pushed |
| D5 | Power BI Service publishing (needs a licence) | Desktop only |
| D7 | Licence position / permitted use (B6) | Dataset not uploaded |

## Change log

- 2026-11-07: P0 completed.
- 2026-11-07: P1 completed; order key revised from the P0 hypothesis.
- 2026-11-07: Authoritative phase sequence adopted (P0–P10). P1 closure checks added and passed.
  P2 local preparation completed; P2 integration checks BLOCKED pending access and authorisation.
