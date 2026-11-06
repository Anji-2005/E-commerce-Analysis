# Setup

Part A works today and needs no cloud access. Part B provisions cloud resources and must
**not** be started until the owner has authorised the plan in
[CLOUD_RESOURCE_PLAN.md](CLOUD_RESOURCE_PLAN.md). Costs and teardown:
[COST_AND_CLEANUP.md](COST_AND_CLEANUP.md).

## Part A: local (reproducible, no cloud)

Requirements: macOS or Linux (Windows via WSL2), `uv`, GNU Make ≥ 3.81, JDK 17 or 21 for
Spark, and AWS CLI v2 (only for Part B). Docker Desktop is needed from Phase 6.

```bash
make setup     # .venv (core) and .venv-spark from requirements/*.lock.txt (Python 3.12 via uv)
make doctor    # local checks; never contacts the cloud and never prints secret values
make check     # lint + tests + baseline reproducibility + doctor + notebook execution
make cloud-plan cloud-lint   # render the resource plan; validate the CloudFormation template
```

Environments are separate where stacks conflict (contract §5): `core` (pandas 3), `spark`
(pandas 2.3 + PySpark 4.2), the Airflow image (official 3.3.2 constraints, vendored in
`requirements/constraints-airflow-3.3.2-py3.12.txt`) and a dbt venv inside it. Image
definitions are in `docker/` (`make images`; base images are pinned by digest).

## Part B: cloud foundation (only after authorisation)

### B1. AWS identity: profiles, not access keys

Use IAM Identity Center (SSO) or an existing role. Example `~/.aws/config` (outside the repo):

```ini
[sso-session corp]
sso_start_url = https://<your-portal>.awsapps.com/start
sso_region = <identity-center-region>
sso_registration_scopes = sso:account:access

# One-time stack deployment (needs the permissions in CLOUD_RESOURCE_PLAN §4.1)
[profile ecom-admin]
sso_session = corp
sso_account_id = <account-id>
sso_role_name = <permission-set-with-setup-rights>
region = <region>

# Runtime: assumes the least-privilege pipeline role created by the stack
[profile ecom-pipeline]
role_arn = arn:aws:iam::<account-id>:role/ecom-analytics-pipeline
source_profile = ecom-admin
region = <region>
```

Then run `aws sso login --sso-session corp`. Never put access keys in `.env`: `doctor` warns
about them and the provisioning commands refuse to run with them.

### B2. Snowflake service-user key pair and external id

```bash
make snowflake-keygen      # encrypted PKCS#8 key in ~/.ecom-analytics/snowflake/ (0600), prints fingerprint
make cloud-external-id     # random external id for the storage integration
```

### B3. Configure `.env`

`cp .env.example .env`, then fill in the names described there. Set `chmod 600 .env` if
you store the key passphrase in it; exporting it for the session is preferable. Then:

```bash
make cloud-plan            # review every name, the region and the quota; note the fingerprint
make doctor MODE=integration   # expected now: AWS probes start working; Snowflake BLOCKED
```

### B4. Authorise the plan (owner decision)

Set `ECOM_PROVISIONING_APPROVAL=<fingerprint from make cloud-plan>` in `.env`.

### B5. AWS pass 1

```bash
make aws-apply             # CloudFormation stack: bucket, bucket policy, pipeline role (idempotent)
```

### B6. Snowflake bootstrap (administrator, Snowsight)

```bash
make cloud-render          # writes build/snowflake/*.sql (git-ignored, mode 0600)
```

Open `build/snowflake/01_bootstrap.sql`, review it and run it in a Snowsight worksheet as a
user who holds `USERADMIN`, `SYSADMIN`, `SECURITYADMIN` and `ACCOUNTADMIN`. It is idempotent.
The final `DESC INTEGRATION` shows `STORAGE_AWS_IAM_USER_ARN` and `STORAGE_AWS_EXTERNAL_ID`.
The external id must equal `ECOM_SNOWFLAKE_EXTERNAL_ID`.

### B7. AWS pass 2, then stages

Set `ECOM_SNOWFLAKE_IAM_USER_ARN=<STORAGE_AWS_IAM_USER_ARN>` in `.env` (the fingerprint is
unaffected), then:

```bash
make aws-apply             # adds ecom-analytics-snowflake-read with the external-id condition
```

Run `build/snowflake/02_stages.sql` in Snowsight.

### B8. Verify

```bash
make doctor MODE=integration   # all probes must PASS: identity, bucket posture, key-pair login,
                               # no admin roles, warehouse settings + monitor, LIST via stage
make smoke-cloud               # real S3 -> Snowflake round trip with a GENERATED fixture
```

The smoke test writes `docs/evidence/integration/smoke-<run_id>.json` (identifiers only,
redacted). It **fails** unless the rows, sum and content hash match *and* cleanup succeeded.

### B9. Power BI (Phase 8): access still needed

A Windows 10/11 machine or VM with Power BI Desktop, network access to Snowflake, and a
decision on the reporting user's authentication method (see the status blockers).

## Troubleshooting

| Symptom | Likely cause |
|---------|-------------|
| `aws-apply: provisioning is not authorised` | `ECOM_PROVISIONING_APPROVAL` is missing or the plan changed; re-check `make cloud-plan` |
| `sf-stage` FAIL "not authorized to perform sts:AssumeRole" | Pass 2 not deployed, or the external id or IAM user ARN differs from `DESC INTEGRATION` |
| `sf-connect` WARN cross-region | Bucket region ≠ Snowflake region; transfer charges and latency apply |
| `sf-roles` FAIL | The service user was granted an administrative role; revoke it |
| `s3-bucket` FAIL "Block Public Access not fully enabled" | Bucket settings drifted from the template; re-run `make aws-apply` |
