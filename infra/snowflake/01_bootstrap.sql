-- =====================================================================
-- Snowflake bootstrap for the e-commerce analytics project (Phase 2)
--
-- TEMPLATE: render with `make cloud-render` (fills the double-brace placeholders
-- from .env after validation), review the rendered file in build/snowflake/, then
-- run it once as an administrator in a Snowsight worksheet (docs/SETUP.md).
--
-- Idempotent: every object uses IF NOT EXISTS and settings are re-asserted
-- with ALTER, so re-running converges instead of failing or duplicating.
-- Setup roles: USERADMIN, SYSADMIN, SECURITYADMIN, and ACCOUNTADMIN only for
-- the storage integration and the resource monitor. Runtime never uses them.
-- Comments tag every object with project=ecommerce-analytics.
-- =====================================================================

-- ---------------------------------------------------------------- roles
USE ROLE USERADMIN;
CREATE ROLE IF NOT EXISTS {{ROLE_LOADER}}      COMMENT = 'project=ecommerce-analytics; loads RAW/OPS';
CREATE ROLE IF NOT EXISTS {{ROLE_TRANSFORMER}} COMMENT = 'project=ecommerce-analytics; dbt transformations';
CREATE ROLE IF NOT EXISTS {{ROLE_REPORTER}}    COMMENT = 'project=ecommerce-analytics; read-only reporting';

-- Service user: key-pair only (TYPE = SERVICE has no password login).
CREATE USER IF NOT EXISTS {{SERVICE_USER}}
    TYPE = SERVICE
    DEFAULT_ROLE = {{ROLE_LOADER}}
    DEFAULT_WAREHOUSE = {{WAREHOUSE}}
    DEFAULT_SECONDARY_ROLES = ()
    COMMENT = 'project=ecommerce-analytics; pipeline service user';
ALTER USER {{SERVICE_USER}} SET
    TYPE = SERVICE
    DEFAULT_ROLE = {{ROLE_LOADER}}
    DEFAULT_WAREHOUSE = {{WAREHOUSE}}
    DEFAULT_SECONDARY_ROLES = ()
    RSA_PUBLIC_KEY = '{{RSA_PUBLIC_KEY}}';

-- ------------------------------------------------- database, schemas, warehouse
USE ROLE SYSADMIN;
CREATE DATABASE IF NOT EXISTS {{DATABASE}}
    DATA_RETENTION_TIME_IN_DAYS = 1
    COMMENT = 'project=ecommerce-analytics';
ALTER DATABASE {{DATABASE}} SET DATA_RETENTION_TIME_IN_DAYS = 1;

CREATE SCHEMA IF NOT EXISTS {{DATABASE}}.RAW              COMMENT = 'project=ecommerce-analytics; landed source data';
CREATE SCHEMA IF NOT EXISTS {{DATABASE}}.WORK             COMMENT = 'project=ecommerce-analytics; working models (dbt staging/intermediate)';
CREATE SCHEMA IF NOT EXISTS {{DATABASE}}.OPS              COMMENT = 'project=ecommerce-analytics; operations: stages, formats, load audit, data health';
CREATE SCHEMA IF NOT EXISTS {{DATABASE}}.REPORTING        COMMENT = 'project=ecommerce-analytics; published marts (read-only for reporting)';
CREATE SCHEMA IF NOT EXISTS {{DATABASE}}.EVENTS_SYNTHETIC COMMENT = 'project=ecommerce-analytics; explicitly synthetic events';

CREATE WAREHOUSE IF NOT EXISTS {{WAREHOUSE}} WITH
    WAREHOUSE_SIZE = 'XSMALL'
    AUTO_SUSPEND = 60
    AUTO_RESUME = TRUE
    INITIALLY_SUSPENDED = TRUE
    STATEMENT_TIMEOUT_IN_SECONDS = 600
    STATEMENT_QUEUED_TIMEOUT_IN_SECONDS = 300
    COMMENT = 'project=ecommerce-analytics';
ALTER WAREHOUSE {{WAREHOUSE}} SET
    WAREHOUSE_SIZE = 'XSMALL'
    AUTO_SUSPEND = 60
    AUTO_RESUME = TRUE
    STATEMENT_TIMEOUT_IN_SECONDS = 600
    STATEMENT_QUEUED_TIMEOUT_IN_SECONDS = 300;

CREATE FILE FORMAT IF NOT EXISTS {{DATABASE}}.OPS.{{FF_CSV}}
    TYPE = CSV
    SKIP_HEADER = 1
    FIELD_OPTIONALLY_ENCLOSED_BY = '"'
    ERROR_ON_COLUMN_COUNT_MISMATCH = TRUE
    COMMENT = 'project=ecommerce-analytics';
CREATE FILE FORMAT IF NOT EXISTS {{DATABASE}}.OPS.{{FF_PARQUET}}
    TYPE = PARQUET
    COMMENT = 'project=ecommerce-analytics';

-- ------------------------------------------- cost control + S3 integration
USE ROLE ACCOUNTADMIN;
-- No NOTIFY triggers: this setup sends no emails or messages. Owners may add them.
CREATE RESOURCE MONITOR IF NOT EXISTS {{RESOURCE_MONITOR}} WITH
    CREDIT_QUOTA = {{CREDIT_QUOTA}}
    FREQUENCY = MONTHLY
    START_TIMESTAMP = IMMEDIATELY
    TRIGGERS ON 100 PERCENT DO SUSPEND
             ON 110 PERCENT DO SUSPEND_IMMEDIATE;
ALTER RESOURCE MONITOR {{RESOURCE_MONITOR}} SET
    CREDIT_QUOTA = {{CREDIT_QUOTA}}
    TRIGGERS ON 100 PERCENT DO SUSPEND
             ON 110 PERCENT DO SUSPEND_IMMEDIATE;
ALTER WAREHOUSE {{WAREHOUSE}} SET RESOURCE_MONITOR = {{RESOURCE_MONITOR}};

-- The external id is set explicitly so the AWS trust policy survives a re-create.
CREATE STORAGE INTEGRATION IF NOT EXISTS {{INTEGRATION}}
    TYPE = EXTERNAL_STAGE
    STORAGE_PROVIDER = 'S3'
    ENABLED = TRUE
    STORAGE_AWS_ROLE_ARN = '{{SNOWFLAKE_ROLE_ARN}}'
    STORAGE_AWS_EXTERNAL_ID = '{{EXTERNAL_ID}}'
    STORAGE_ALLOWED_LOCATIONS = ({{ALLOWED_LOCATIONS}})
    COMMENT = 'project=ecommerce-analytics';
ALTER STORAGE INTEGRATION {{INTEGRATION}} SET
    ENABLED = TRUE
    STORAGE_AWS_ROLE_ARN = '{{SNOWFLAKE_ROLE_ARN}}'
    STORAGE_ALLOWED_LOCATIONS = ({{ALLOWED_LOCATIONS}});
-- Lets SYSADMIN create the external stages in 02_stages.sql.
GRANT USAGE ON INTEGRATION {{INTEGRATION}} TO ROLE SYSADMIN;

-- ----------------------------------------------------------------- grants
USE ROLE SECURITYADMIN;
-- Role hierarchy: project roles roll up to SYSADMIN for administration.
GRANT ROLE {{ROLE_LOADER}}      TO ROLE SYSADMIN;
GRANT ROLE {{ROLE_TRANSFORMER}} TO ROLE SYSADMIN;
GRANT ROLE {{ROLE_REPORTER}}    TO ROLE SYSADMIN;
GRANT ROLE {{ROLE_LOADER}}      TO USER {{SERVICE_USER}};
GRANT ROLE {{ROLE_TRANSFORMER}} TO USER {{SERVICE_USER}};

GRANT USAGE ON WAREHOUSE {{WAREHOUSE}} TO ROLE {{ROLE_LOADER}};
GRANT USAGE ON WAREHOUSE {{WAREHOUSE}} TO ROLE {{ROLE_TRANSFORMER}};
GRANT USAGE ON WAREHOUSE {{WAREHOUSE}} TO ROLE {{ROLE_REPORTER}};
GRANT USAGE ON DATABASE {{DATABASE}} TO ROLE {{ROLE_LOADER}};
GRANT USAGE ON DATABASE {{DATABASE}} TO ROLE {{ROLE_TRANSFORMER}};
GRANT USAGE ON DATABASE {{DATABASE}} TO ROLE {{ROLE_REPORTER}};

-- Loader: writes RAW and OPS, reads nothing else.
GRANT USAGE, CREATE TABLE ON SCHEMA {{DATABASE}}.RAW TO ROLE {{ROLE_LOADER}};
GRANT USAGE, CREATE TABLE ON SCHEMA {{DATABASE}}.OPS TO ROLE {{ROLE_LOADER}};
GRANT USAGE ON FILE FORMAT {{DATABASE}}.OPS.{{FF_CSV}}     TO ROLE {{ROLE_LOADER}};
GRANT USAGE ON FILE FORMAT {{DATABASE}}.OPS.{{FF_PARQUET}} TO ROLE {{ROLE_LOADER}};

-- Transformer: reads RAW and OPS; builds WORK, REPORTING, EVENTS_SYNTHETIC; writes OPS results.
GRANT USAGE ON SCHEMA {{DATABASE}}.RAW TO ROLE {{ROLE_TRANSFORMER}};
GRANT SELECT ON ALL TABLES IN SCHEMA {{DATABASE}}.RAW TO ROLE {{ROLE_TRANSFORMER}};
GRANT SELECT ON FUTURE TABLES IN SCHEMA {{DATABASE}}.RAW TO ROLE {{ROLE_TRANSFORMER}};
GRANT USAGE, CREATE TABLE ON SCHEMA {{DATABASE}}.OPS TO ROLE {{ROLE_TRANSFORMER}};
GRANT SELECT ON ALL TABLES IN SCHEMA {{DATABASE}}.OPS TO ROLE {{ROLE_TRANSFORMER}};
GRANT SELECT ON FUTURE TABLES IN SCHEMA {{DATABASE}}.OPS TO ROLE {{ROLE_TRANSFORMER}};
GRANT USAGE, CREATE TABLE, CREATE VIEW ON SCHEMA {{DATABASE}}.WORK             TO ROLE {{ROLE_TRANSFORMER}};
GRANT USAGE, CREATE TABLE, CREATE VIEW ON SCHEMA {{DATABASE}}.REPORTING        TO ROLE {{ROLE_TRANSFORMER}};
GRANT USAGE, CREATE TABLE, CREATE VIEW ON SCHEMA {{DATABASE}}.EVENTS_SYNTHETIC TO ROLE {{ROLE_TRANSFORMER}};

-- Reporter: read-only on REPORTING; no access to RAW, WORK, OPS or stages.
GRANT USAGE ON SCHEMA {{DATABASE}}.REPORTING TO ROLE {{ROLE_REPORTER}};
GRANT SELECT ON ALL TABLES IN SCHEMA {{DATABASE}}.REPORTING    TO ROLE {{ROLE_REPORTER}};
GRANT SELECT ON ALL VIEWS IN SCHEMA {{DATABASE}}.REPORTING     TO ROLE {{ROLE_REPORTER}};
GRANT SELECT ON FUTURE TABLES IN SCHEMA {{DATABASE}}.REPORTING TO ROLE {{ROLE_REPORTER}};
GRANT SELECT ON FUTURE VIEWS IN SCHEMA {{DATABASE}}.REPORTING  TO ROLE {{ROLE_REPORTER}};

-- ------------------------------------------------------- values for pass 2
-- Copy STORAGE_AWS_IAM_USER_ARN into ECOM_SNOWFLAKE_IAM_USER_ARN in .env, check that
-- STORAGE_AWS_EXTERNAL_ID equals ECOM_SNOWFLAKE_EXTERNAL_ID, then run `make aws-apply` again.
USE ROLE ACCOUNTADMIN;
DESC INTEGRATION {{INTEGRATION}};
