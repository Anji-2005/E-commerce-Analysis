"""Phase 2 configuration, approval gate, redaction and SQL rendering (local logic only)."""

from __future__ import annotations

import logging
import re

import pytest

from ecom_platform import redaction
from ecom_platform.config import (
    REPO_ROOT,
    SNOWFLAKE_READ_PREFIXES,
    ConfigError,
    Plan,
    Settings,
    require_approval,
    snowflake_region_for,
)
from ecom_platform.snowflake_sql import public_key_body, render, render_all

ACCT = "123456789012"
GOOD = {
    "AWS_PROFILE": "ecom-pipeline",
    "ECOM_AWS_ADMIN_PROFILE": "ecom-admin",
    "AWS_REGION": "ap-south-1",
    "ECOM_S3_BUCKET": "ecom-analytics-123456789012-ap-south-1",
    "ECOM_PIPELINE_PRINCIPAL_ARN": f"arn:aws:iam::{ACCT}:role/aws-reserved/sso.amazonaws.com/*",
    "SNOWFLAKE_ACCOUNT": "myorg-myaccount",
    "SNOWFLAKE_PRIVATE_KEY_PATH": "/opt/ecom-test-keys/rsa_key.p8",
    "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE": "a-long-passphrase",
    "ECOM_SNOWFLAKE_EXTERNAL_ID": "ecom-abcdefghijklmnop",
    "ECOM_SNOWFLAKE_CREDIT_QUOTA": "5",
}


def settings(**over) -> Settings:
    env = dict(GOOD)
    for k, v in over.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    return Settings.from_env(env)


# ------------------------------------------------------------------ config ---


def test_good_configuration_has_no_problems():
    s = settings()
    assert s.problems == ()
    assert s.sf_private_key_passphrase_set is True


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("AWS_REGION", "Mumbai"),
        ("ECOM_S3_BUCKET", "Bad_Bucket"),
        ("ECOM_S3_BUCKET", "x"),
        ("ECOM_PIPELINE_PRINCIPAL_ARN", "arn:aws:iam::12:role/x"),
        ("ECOM_SNOWFLAKE_CREDIT_QUOTA", "0"),
        ("SNOWFLAKE_ACCOUNT", "acct;drop"),
    ],
)
def test_invalid_formats_are_reported_by_name(key, value):
    s = settings(**{key: value})
    assert any(p.startswith(key) for p in s.problems)


def test_private_key_inside_repo_is_rejected():
    s = settings(SNOWFLAKE_PRIVATE_KEY_PATH=str(REPO_ROOT / "rsa_key.p8"))
    assert any("outside the repository" in p for p in s.problems)


def test_long_lived_access_keys_are_a_problem():
    s = settings(AWS_ACCESS_KEY_ID="AKIAIOSFODNN7EXAMPLE")
    assert any("long-lived" in p for p in s.problems)


def test_snowflake_region_mapping():
    assert snowflake_region_for("ap-south-1") == "AWS_AP_SOUTH_1"
    assert snowflake_region_for("us-east-1") == "AWS_US_EAST_1"


# ----------------------------------------------------------- approval gate ---


def test_fingerprint_is_deterministic_and_binds_choices():
    base = Plan(settings()).fingerprint()
    assert base == Plan(settings()).fingerprint()
    assert re.fullmatch(r"[0-9a-f]{16}", base)
    for key, value in [
        ("AWS_REGION", "eu-west-1"),
        ("ECOM_S3_BUCKET", "other-bucket-name"),
        ("ECOM_SNOWFLAKE_CREDIT_QUOTA", "10"),
        ("SNOWFLAKE_ACCOUNT", "otherorg-acct"),
    ]:
        assert Plan(settings(**{key: value})).fingerprint() != base, key


def test_fingerprint_ignores_values_discovered_in_pass_two():
    base = Plan(settings()).fingerprint()
    later = settings(ECOM_SNOWFLAKE_IAM_USER_ARN=f"arn:aws:iam::{ACCT}:user/abc-snowflake")
    assert Plan(later).fingerprint() == base


def test_provisioning_refused_without_matching_approval():
    with pytest.raises(ConfigError, match="not authorised"):
        require_approval(settings())
    with pytest.raises(ConfigError, match="not authorised"):
        require_approval(settings(ECOM_PROVISIONING_APPROVAL="0000000000000000"))
    fp = Plan(settings()).fingerprint()
    assert require_approval(settings(ECOM_PROVISIONING_APPROVAL=fp)) == fp


def test_approval_refused_when_configuration_has_problems():
    bad = settings(AWS_REGION="nowhere")
    with pytest.raises(ConfigError, match="configuration problems"):
        require_approval(bad)


def test_plan_shows_no_account_identifier_in_clear():
    d = Plan(settings()).as_dict()
    assert "myorg-myaccount" not in str(d)
    assert d["snowflake"]["account_ref"].startswith("sha256:")


# --------------------------------------------------------------- redaction ---


@pytest.mark.parametrize(
    ("raw", "must_not_contain"),
    [
        (
            "-----BEGIN ENCRYPTED PRIVATE KEY-----\nMIIabc\n-----END ENCRYPTED PRIVATE KEY-----",
            "MIIabc",
        ),
        ("key AKIAIOSFODNN7EXAMPLE used", "IOSFODNN7EXAMPLE"),
        ("aws_secret_access_key=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "wJalrXUtnFEMI"),
        ("password: hunter2-secret", "hunter2"),
        ("https://user:s3cr3tpw@example.com/x", "s3cr3tpw"),
        ("connect to myorg-myaccount.snowflakecomputing.com failed", "myorg-myaccount"),
        ("arn:aws:iam::123456789012:role/x", "12345678"),
        ('{"Account": "123456789012"}', "12345678"),
    ],
)
def test_redaction_patterns(raw, must_not_contain):
    out = redaction.redact(raw)
    assert must_not_contain not in out
    assert "***" in out or "REDACTED" in out


def test_redaction_keeps_last_four_account_digits_and_data_numbers():
    assert "***9012" in redaction.redact("arn:aws:iam::123456789012:role/x")
    # 12-digit data values (e.g. fixed-point profit total) are not account ids.
    assert redaction.redact("profit_e5 146745729128") == "profit_e5 146745729128"


def test_registered_secret_is_redacted_everywhere():
    redaction.register_secret("ecom-very-specific-external-id")
    assert "ecom-very-specific" not in redaction.redact("id=ecom-very-specific-external-id end")


def test_logging_filter_redacts_formatted_arguments(caplog):
    logger = redaction.get_logger("ecom_platform.test")
    logger.propagate = True
    with caplog.at_level(logging.INFO, logger="ecom_platform.test"):
        logger.info("login to %s with password=%s", "acme-xy1.snowflakecomputing.com", "pw12345")
    text = caplog.text
    assert "acme-xy1" not in text and "pw12345" not in text


# ---------------------------------------------------------------- SQL render ---

PUBLIC_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    + "\n".join(["A" * 64] * 5)
    + "\nAQAB\n-----END PUBLIC KEY-----\n"
)


@pytest.fixture(scope="module")
def rendered():
    return render_all(settings(), ACCT, PUBLIC_PEM)


def test_render_fills_every_token(rendered):
    assert set(rendered) == {"01_bootstrap.sql", "02_stages.sql", "90_teardown.sql"}
    for name, text in rendered.items():
        assert "{{" not in text, name


def test_bootstrap_is_idempotent_and_scoped(rendered):
    sql = rendered["01_bootstrap.sql"]
    creates = [ln for ln in sql.splitlines() if ln.lstrip().startswith("CREATE ")]
    assert len(creates) >= 12
    assert all("IF NOT EXISTS" in ln for ln in creates), [
        ln for ln in creates if "IF NOT EXISTS" not in ln
    ]
    assert "OR REPLACE" not in sql
    assert "TYPE = SERVICE" in sql and "DEFAULT_SECONDARY_ROLES = ()" in sql
    assert "AUTO_SUSPEND = 60" in sql and "WAREHOUSE_SIZE = 'XSMALL'" in sql
    assert "CREDIT_QUOTA = 5" in sql and "DO NOTIFY" not in sql
    assert f"arn:aws:iam::{ACCT}:role/ecom-analytics-snowflake-read" in sql
    for prefix in SNOWFLAKE_READ_PREFIXES:
        assert f"'s3://{GOOD['ECOM_S3_BUCKET']}/{prefix}'" in sql
    # The reporting role gets SELECT on REPORTING only.
    reporter_grants = [ln for ln in sql.splitlines() if "TO ROLE ECOM_REPORTER" in ln]
    assert all(
        "REPORTING" in ln or "WAREHOUSE" in ln or ln.startswith("GRANT USAGE ON DATABASE")
        for ln in reporter_grants
    )
    assert not any(w in ln for ln in reporter_grants for w in ("INSERT", "CREATE", "RAW", "OPS"))


def test_stages_cover_only_readable_prefixes(rendered):
    sql = rendered["02_stages.sql"]
    urls = re.findall(r"URL = '(s3://[^']+)'", sql)
    assert sorted(set(urls)) == sorted(
        f"s3://{GOOD['ECOM_S3_BUCKET']}/{p}" for p in SNOWFLAKE_READ_PREFIXES
    )
    assert "quarantine" not in sql


def test_teardown_touches_only_project_objects(rendered):
    drops = re.findall(r"DROP \w+(?: \w+)? IF EXISTS (\w+)", rendered["90_teardown.sql"])
    assert drops and all(d.startswith("ECOM_") for d in drops)


def test_public_key_body_extraction():
    assert public_key_body(PUBLIC_PEM).endswith("AQAB")
    with pytest.raises(ConfigError):
        public_key_body("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----")


def test_unrendered_token_is_an_error():
    with pytest.raises(ConfigError):
        render("SELECT {{MISSING}}", {})


def test_injection_through_configuration_is_rejected():
    with pytest.raises(ConfigError):
        render_all(
            settings(ECOM_SNOWFLAKE_EXTERNAL_ID="x' ; DROP DATABASE y; --"), ACCT, PUBLIC_PEM
        )


def test_runtime_code_never_uses_admin_roles():
    for path in (REPO_ROOT / "src" / "ecom_platform").glob("*.py"):
        text = path.read_text()
        for role in ("ACCOUNTADMIN", "SECURITYADMIN", "USERADMIN"):
            uses = [
                ln
                for ln in text.splitlines()
                if role in ln
                and "ADMIN_ROLES" not in ln
                and "setup_roles" not in ln
                and not ln.strip().startswith(("#", '"', "'"))
            ]
            assert uses == [], (path.name, role, uses)
