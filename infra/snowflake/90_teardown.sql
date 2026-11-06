-- =====================================================================
-- Snowflake teardown for the e-commerce analytics project. TEMPLATE.
-- DESTRUCTIVE: drops the project database (all data), warehouse, resource
-- monitor, storage integration, service user and project roles. It touches
-- only objects named below; nothing else in the account is affected.
-- Run manually after reviewing; see docs/COST_AND_CLEANUP.md.
-- =====================================================================
USE ROLE SYSADMIN;
DROP DATABASE IF EXISTS {{DATABASE}};
DROP WAREHOUSE IF EXISTS {{WAREHOUSE}};

USE ROLE ACCOUNTADMIN;
DROP RESOURCE MONITOR IF EXISTS {{RESOURCE_MONITOR}};
DROP STORAGE INTEGRATION IF EXISTS {{INTEGRATION}};

USE ROLE USERADMIN;
DROP USER IF EXISTS {{SERVICE_USER}};
DROP ROLE IF EXISTS {{ROLE_REPORTER}};
DROP ROLE IF EXISTS {{ROLE_TRANSFORMER}};
DROP ROLE IF EXISTS {{ROLE_LOADER}};
