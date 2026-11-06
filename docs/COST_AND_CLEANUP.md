# Cost and Cleanup

Applies once resources exist. **As of 2026-11-07 nothing has been provisioned and nothing is
incurring cost.** This document quotes no prices: they depend on region, edition and contract,
so check the current Snowflake and AWS pricing pages.

## 1. What can cost money

| Item | Driver | Built-in control |
|------|--------|------------------|
| `ECOM_WH` (Snowflake) | Credits while running. X-Small = 1 credit/hour (Gen1), per-second billing with a 60-second minimum per resume | XSMALL; auto-suspend 60 s; `INITIALLY_SUSPENDED`; statement timeout 600 s; queued timeout 300 s |
| All project warehouse use | Monthly credits | Resource monitor `ECOM_RM`: suspend at 100%, suspend immediately at 110% of the owner-chosen quota |
| Snowflake storage | Stored bytes plus Time Travel | `DATA_RETENTION_TIME_IN_DAYS = 1` |
| Snowflake cloud services | Metadata/compilation work above Snowflake's daily allowance | Few, small statements |
| S3 storage | GB-month, including non-current versions | Lifecycle: non-current versions 30 days; `smoke/` 1 day; multipart abort 7 days |
| S3 requests | PUT/LIST/GET counts | Small batch counts by design |
| Data transfer | Cross-region reads | Bucket and Snowflake in the same region |

Not used and therefore not billed: KMS keys, NAT gateways, compute instances, managed
Airflow, Glue, EMR.

## 2. Monitoring

- **Snowflake:** Snowsight → Admin → Cost Management, or as an administrator:
  ```sql
  SHOW RESOURCE MONITORS LIKE 'ECOM_RM';         -- used vs quota
  SELECT start_time, credits_used
  FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
  WHERE warehouse_name = 'ECOM_WH' ORDER BY start_time DESC LIMIT 50;  -- ACCOUNT_USAGE lags by up to a few hours
  ```
- **AWS:** Cost Explorer filtered by tag `project = ecommerce-analytics` (activate it as a
  cost-allocation tag first). An AWS Budget alert is a sensible owner-side addition. It is not
  created by this project, because budgets send notifications.
- **Locally:** `make doctor MODE=integration` reports warehouse size, auto-suspend and monitor
  assignment, and fails if any of them drift.

## 3. Cleanup (complete removal)

Run in this order. Each step touches only project-named objects.

1. **Snowflake** (administrator): `make cloud-render`, review `build/snowflake/90_teardown.sql`,
   and run it in Snowsight. It drops `ECOM_ANALYTICS` (all project data), `ECOM_WH`, `ECOM_RM`,
   `ECOM_S3_INT`, `ECOM_PIPELINE_SVC` and the three project roles. Verify:
   ```sql
   SHOW DATABASES LIKE 'ECOM_ANALYTICS'; SHOW WAREHOUSES LIKE 'ECOM_WH';
   SHOW INTEGRATIONS LIKE 'ECOM_S3_INT'; SHOW ROLES LIKE 'ECOM_%';   -- all empty
   ```
2. **AWS** (approval still required):
   ```bash
   make aws-teardown CONFIRM_BUCKET=<exact bucket name>
   ```
   This deletes the CloudFormation stack (both IAM roles and the bucket policy), then every
   object version and delete marker, then the bucket, which the stack retains by design.
   Irreversible. Verify:
   ```bash
   aws cloudformation describe-stacks --stack-name ecom-analytics-foundation --profile <admin>  # "does not exist"
   aws s3api head-bucket --bucket <bucket> --profile <admin>                                       # 404/403
   ```
3. **Local:** delete `~/.ecom-analytics/snowflake/` (the key pair), the `ecom-pipeline` and
   `ecom-admin` profiles if no longer wanted, and the cloud values in `.env`.

## 4. Partial cleanup

- **Stop compute only:** `ALTER WAREHOUSE ECOM_WH SUSPEND;` (it auto-suspends after 60 s anyway).
- **Leftover smoke-test objects** (normally removed by the test) are expired by the 1-day `smoke/`
  lifecycle rule.
