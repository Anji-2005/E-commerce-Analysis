-- =====================================================================
-- External stages (Phase 2, pass 2). TEMPLATE - render with `make cloud-render`.
-- Run after the AWS stack has been re-deployed with the Snowflake IAM user ARN,
-- so the read role trusts the integration. Idempotent.
-- One stage per readable prefix: least privilege matches the IAM policy and the
-- integration's STORAGE_ALLOWED_LOCATIONS.
-- =====================================================================
USE ROLE SYSADMIN;
{{STAGE_STATEMENTS}}

USE ROLE SECURITYADMIN;
{{STAGE_GRANTS}}
