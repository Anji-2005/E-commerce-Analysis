# Cloud Resource Plan (Phase 2)

**Status: DRAFT, AWAITING THE OWNER'S PROVISIONING AUTHORISATION.** Nothing in this
document has been created. As of 2026-11-07 this machine has no AWS credentials or profiles,
no Snowflake account configuration and no `.env`, so every integration check is **BLOCKED**.

`make cloud-plan` prints this plan with your actual values and a 16-character **plan
fingerprint**. Every cloud-changing command (`aws-apply`, `smoke-cloud`, `aws-teardown`)
refuses to run unless `ECOM_PROVISIONING_APPROVAL` equals that fingerprint. Changing a
name, region, account or quota changes the fingerprint, so an approval cannot be reused for
a different plan.

## 1. Decisions needed from the owner

| ID | Decision | Notes |
|----|----------|-------|
| C1 | **Snowflake account:** existing account, or a new one | An existing account is **not relocated**; the bucket follows its region. A new account's region is chosen at sign-up |
| C2 | **AWS region** (and so the Snowflake region) | Same region for both (§2). If C1 is an existing account, this is decided by C1 |
| C3 | **AWS account and identity** | Which account; which existing principal (e.g. an IAM Identity Center permission set) may assume the pipeline role; which principal runs the one-time stack deployment |
| C4 | **Bucket name** | Globally unique. Suggested: `ecom-analytics-<account-id>-<region>` |
| C5 | **Snowflake monthly credit quota** for `ECOM_RM` | Whole credits. The warehouse suspends at 100% and suspends immediately at 110% |
| C6 | **Authorise the plan** by setting `ECOM_PROVISIONING_APPROVAL=<fingerprint>` | Covers AWS pass 1 and 2, the Snowflake bootstrap you run, and one smoke test |
| C7 | **Real dataset upload stays on hold** until its permitted use is clarified | This plan uploads only a generated smoke fixture; `raw/orders/` stays empty |

## 2. Region options

Snowflake runs in specific AWS regions (Snowflake docs, "Supported cloud regions"). Matching
the bucket region to the Snowflake account region avoids cross-region data transfer and
latency. The `doctor` check `sf-connect` warns when they differ.

| AWS region | Snowflake on AWS | Consider when |
|------------|------------------|---------------|
| `ap-south-1` (Mumbai) | yes | Your users or work are in South Asia |
| `ap-southeast-1` (Singapore) | yes | South-East Asia |
| `eu-west-1` (Ireland) / `eu-central-1` (Frankfurt) | yes | Europe |
| `us-east-1` (N. Virginia) / `us-west-2` (Oregon) | yes | North America; often the first regions to get new features |

Credit and storage prices vary by region and Snowflake edition, and S3 prices vary by
region. **Check the current Snowflake and AWS pricing pages for your region.** This plan
quotes no prices.

## 3. Resources

### 3.1 AWS: one CloudFormation stack `ecom-analytics-foundation` (`infra/aws/ecom-foundation.yaml`)

| Resource | Type | Configuration |
|----------|------|---------------|
| `<ECOM_S3_BUCKET>` | `AWS::S3::Bucket` | Block Public Access (all 4) on; SSE-S3 (AES256); ACLs disabled (BucketOwnerEnforced); versioning on; lifecycle: non-current versions expire after 30 days, incomplete multipart uploads abort after 7 days, `smoke/` objects expire after 1 day; `DeletionPolicy: Retain`; tag `project=ecommerce-analytics` |
| bucket policy | `AWS::S3::BucketPolicy` | Denies any request without TLS, or with TLS < 1.2. **No public or cross-account grants** |
| `ecom-analytics-pipeline` | `AWS::IAM::Role` | Assumable only by principals matching `ECOM_PIPELINE_PRINCIPAL_ARN` in the same account; 1-hour sessions; inline policy §4.2. **No access keys are created** |
| `ecom-analytics-snowflake-read` | `AWS::IAM::Role` (pass 2 only) | Trusted only by Snowflake's `STORAGE_AWS_IAM_USER_ARN` with `sts:ExternalId`; read-only policy §4.3 |

Prefixes: `raw/orders/`, `raw/events/`, `curated/events/`, `quarantine/`, `manifests/`, and
`smoke/` (temporary; smoke-test fixture only).

**Not created:** KMS keys, VPCs/endpoints, NAT, EC2, Lambda, Glue, EMR, MWAA, Redshift, AWS
Budgets, or IAM users and access keys.

### 3.2 Snowflake (`infra/snowflake/01_bootstrap.sql`, `02_stages.sql`)

| Object | Configuration |
|--------|---------------|
| Database `ECOM_ANALYTICS` | `DATA_RETENTION_TIME_IN_DAYS = 1` |
| Schemas | `RAW` (landed data), `WORK` (working models), `OPS` (stages, file formats, load audit, data health), `REPORTING` (published marts), `EVENTS_SYNTHETIC` (synthetic events only) |
| Warehouse `ECOM_WH` | `XSMALL`; `AUTO_SUSPEND = 60`; `AUTO_RESUME = TRUE`; `INITIALLY_SUSPENDED = TRUE`; statement timeout 600 s; queued timeout 300 s |
| Resource monitor `ECOM_RM` | Monthly quota = C5; at 100% `SUSPEND`, at 110% `SUSPEND_IMMEDIATE`; assigned to `ECOM_WH`; no `NOTIFY` triggers, so it sends no messages |
| Storage integration `ECOM_S3_INT` | S3; role `arn:aws:iam::<account>:role/ecom-analytics-snowflake-read`; explicit `STORAGE_AWS_EXTERNAL_ID`; allowed locations `raw/`, `curated/`, `manifests/`, `smoke/` only |
| Stages `OPS.STG_RAW`, `OPS.STG_CURATED`, `OPS.STG_MANIFESTS`, `OPS.STG_SMOKE` | One per readable prefix; default file format `OPS.FF_CSV` (also `OPS.FF_PARQUET`) |
| Roles | `ECOM_LOADER`, `ECOM_TRANSFORMER`, `ECOM_REPORTER`; all granted to `SYSADMIN` for administration |
| User `ECOM_PIPELINE_SVC` | `TYPE = SERVICE` (no password login); RSA key pair; roles LOADER + TRANSFORMER; `DEFAULT_SECONDARY_ROLES = ()` |

The Power BI user (with `ECOM_REPORTER`) is created in Phase 8, once the Windows/Power BI
access and its authentication method are known.

## 4. Exact permissions

### 4.1 One-time AWS setup principal (`ECOM_AWS_ADMIN_PROFILE`)

Needed only to deploy, update and tear down the stack. Scope it to the resources below if you
build a dedicated policy.

| Service | Actions | Resource scope |
|---------|---------|----------------|
| CloudFormation | `CreateChangeSet`, `ExecuteChangeSet`, `DescribeChangeSet`, `DeleteChangeSet`, `DescribeStacks`, `DescribeStackEvents`, `GetTemplateSummary`, `ListStackResources`, `DeleteStack` | `arn:aws:cloudformation:<region>:<account>:stack/ecom-analytics-foundation/*` |
| S3 (bucket) | `CreateBucket`, `PutBucketPolicy`, `GetBucketPolicy`, `DeleteBucketPolicy`, `PutBucketPublicAccessBlock`, `GetBucketPublicAccessBlock`, `PutEncryptionConfiguration`, `GetEncryptionConfiguration`, `PutBucketVersioning`, `GetBucketVersioning`, `PutLifecycleConfiguration`, `GetLifecycleConfiguration`, `PutBucketOwnershipControls`, `GetBucketOwnershipControls`, `PutBucketTagging`, `GetBucketTagging`, `ListBucketVersions`, `DeleteBucket` | `arn:aws:s3:::<bucket>` |
| S3 (teardown only) | `DeleteObject`, `DeleteObjectVersion` | `arn:aws:s3:::<bucket>/*` |
| IAM | `CreateRole`, `GetRole`, `UpdateRole`, `UpdateAssumeRolePolicy`, `DeleteRole`, `PutRolePolicy`, `GetRolePolicy`, `DeleteRolePolicy`, `ListRolePolicies`, `ListAttachedRolePolicies`, `TagRole`, `UntagRole` | `arn:aws:iam::<account>:role/ecom-analytics-*` |
| STS | `GetCallerIdentity` | `*` |

### 4.2 Runtime: `ecom-analytics-pipeline` role (inline policy in the template)

| Actions | Resource / condition |
|---------|----------------------|
| `s3:GetBucketLocation`, `GetBucketPublicAccessBlock`, `GetBucketPolicyStatus`, `GetEncryptionConfiguration`, `GetBucketVersioning` (read-only posture checks for `doctor`) | the bucket |
| `s3:ListBucket`, `s3:ListBucketVersions` | the bucket, only for `s3:prefix` ∈ `raw/*`, `curated/*`, `quarantine/*`, `manifests/*`, `smoke/*` |
| `s3:GetObject`, `GetObjectVersion`, `PutObject` | objects under those five prefixes |
| `s3:DeleteObject`, `DeleteObjectVersion` | objects under `smoke/*` **only** |

### 4.3 Runtime: `ecom-analytics-snowflake-read` role (for the storage integration)

| Actions | Resource / condition |
|---------|----------------------|
| `s3:GetObject`, `s3:GetObjectVersion` | `raw/*`, `curated/*`, `manifests/*`, `smoke/*` |
| `s3:ListBucket` | the bucket, `s3:prefix` ∈ those four |
| `s3:GetBucketLocation` | the bucket (separate statement: these requests carry no prefix) |

No write or delete, and no access to `quarantine/`. These are the read-only actions in
Snowflake's storage-integration guide.

### 4.4 Snowflake setup (one time, by an administrator in Snowsight)

| Role | Runs |
|------|------|
| `USERADMIN` | Create the 3 project roles and the service user; set its public key |
| `SYSADMIN` | Create the database, schemas, warehouse, file formats and (pass 2) stages |
| `ACCOUNTADMIN` | Create the resource monitor and assign it; create the storage integration; grant `USAGE` on it to `SYSADMIN`; `DESC INTEGRATION`. **Setup only; never used at runtime** |
| `SECURITYADMIN` | All grants, including future grants (which need `MANAGE GRANTS` in standard schemas) |

### 4.5 Snowflake runtime privileges

| Privilege | LOADER | TRANSFORMER | REPORTER |
|-----------|:------:|:-----------:|:--------:|
| `USAGE` on `ECOM_WH`, `ECOM_ANALYTICS` | ✓ | ✓ | ✓ |
| `RAW` | USAGE, CREATE TABLE | USAGE, SELECT (all + future) | none |
| `OPS` | USAGE, CREATE TABLE; file formats; stages | USAGE, CREATE TABLE, SELECT (all + future) | none |
| `WORK`, `EVENTS_SYNTHETIC` | none | USAGE, CREATE TABLE, CREATE VIEW | none |
| `REPORTING` | none | USAGE, CREATE TABLE, CREATE VIEW | USAGE, SELECT on all + future tables and views (read-only) |

`doctor` fails if the service user can assume any administrative role (`sf-roles`).

## 5. Cost-driving operations

| Operation | Driver | Controls |
|-----------|--------|----------|
| Any query/COPY needing `ECOM_WH` | Credits: X-Small = 1 credit/hour (Gen1), billed per second with a **60-second minimum each time the warehouse resumes** (Snowflake docs) | XS size, 60 s auto-suspend, statement timeouts, monthly resource monitor. `doctor` uses only context/metadata commands and `USE WAREHOUSE`, which does not resume it |
| Smoke test (`make smoke-cloud`) | One warehouse resume (≈ 60 s minimum), a few S3 requests, < 1 KB of storage for minutes | Run on demand only; cleans up; `smoke/` 1-day expiry as a backstop |
| Snowflake storage | Bytes stored (tiny here) | 1-day Time Travel |
| S3 storage and requests | GB-month (including non-current versions) and PUT/LIST/GET counts | Lifecycle rules; dataset upload on hold |
| Cross-region transfer | Only if bucket and Snowflake regions differ | Same-region choice (§2) |
| Cloud services | Snowflake bills cloud-services usage above a share of daily compute (see its consumption table) | Few, small statements |

## 6. Provisioning sequence (after authorisation)

1. `make aws-apply`: **pass 1**, bucket + bucket policy + pipeline role.
2. `make cloud-render`, then run `build/snowflake/01_bootstrap.sql` in Snowsight.
   `DESC INTEGRATION` at the end shows `STORAGE_AWS_IAM_USER_ARN`.
3. Put that value in `ECOM_SNOWFLAKE_IAM_USER_ARN`, then `make aws-apply`: **pass 2** adds the
   Snowflake read role. The fingerprint does not change for this value.
4. Run `build/snowflake/02_stages.sql` in Snowsight.
5. `make doctor MODE=integration`: every probe must PASS.
6. `make smoke-cloud`: upload the generated fixture → LIST/SELECT via the stage → COPY into a
   TEMPORARY table → verify rows, sum and hash → drop the table, delete the object version →
   evidence in `docs/evidence/integration/`.

Teardown is in [COST_AND_CLEANUP.md](COST_AND_CLEANUP.md).
