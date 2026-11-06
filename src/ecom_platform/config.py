"""Project configuration: environment loading, validation, resource naming, plan.

Values come from the process environment, falling back to the git-ignored `.env`
file. Nothing here prints or logs a value; callers report variable *names*.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOTENV_PATH = REPO_ROOT / ".env"

PROJECT_TAG = "ecommerce-analytics"
NAME_PREFIX = "ecom-analytics"

# S3 layout (contract: one private bucket, these prefixes). `smoke/` holds only the
# generated smoke-test fixture and is cleaned up by the test and by a 1-day lifecycle rule.
S3_PREFIXES = ("raw/orders/", "raw/events/", "curated/events/", "quarantine/", "manifests/")
SMOKE_PREFIX = "smoke/"
# Prefixes Snowflake may read through the storage integration (least privilege).
SNOWFLAKE_READ_PREFIXES = ("raw/", "curated/", "manifests/", SMOKE_PREFIX)

# Snowflake object names (uppercase, unquoted identifiers).
SF = {
    "database": "ECOM_ANALYTICS",
    "schemas": ("RAW", "WORK", "OPS", "REPORTING", "EVENTS_SYNTHETIC"),
    "warehouse": "ECOM_WH",
    "resource_monitor": "ECOM_RM",
    "integration": "ECOM_S3_INT",
    "role_loader": "ECOM_LOADER",
    "role_transformer": "ECOM_TRANSFORMER",
    "role_reporter": "ECOM_REPORTER",
    "service_user": "ECOM_PIPELINE_SVC",
    "file_format_csv": "FF_CSV",
    "file_format_parquet": "FF_PARQUET",
    "stages": {  # stage name -> S3 prefix
        "STG_RAW": "raw/",
        "STG_CURATED": "curated/",
        "STG_MANIFESTS": "manifests/",
        "STG_SMOKE": SMOKE_PREFIX,
    },
}
AWS_NAMES = {
    "stack": f"{NAME_PREFIX}-foundation",
    "pipeline_role": f"{NAME_PREFIX}-pipeline",
    "snowflake_role": f"{NAME_PREFIX}-snowflake-read",
}

# ----------------------------------------------------------------- validators ---

_RE = {
    "aws_region": re.compile(r"^[a-z]{2}(-gov)?-[a-z]+-\d$"),
    "bucket": re.compile(r"^(?!xn--)(?!.*-s3alias$)[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$"),
    "aws_profile": re.compile(r"^[A-Za-z0-9_.+=@-]{1,128}$"),
    "principal_arn": re.compile(r"^arn:aws:(iam|sts)::\d{12}:[A-Za-z0-9+=,.@_/*-]+$"),
    "iam_user_arn": re.compile(r"^arn:aws:iam::\d{12}:user/[A-Za-z0-9+=,.@_/-]+$"),
    "external_id": re.compile(r"^[A-Za-z0-9+=,.@:/_-]{2,1224}$"),
    # org-account (preferred) or legacy locator with optional region/cloud parts
    "sf_account": re.compile(r"^[A-Za-z0-9_]+(-[A-Za-z0-9_]+)?(\.[a-z0-9-]+){0,2}$"),
    "sf_identifier": re.compile(r"^[A-Z][A-Z0-9_]{0,254}$"),
    "credit_quota": re.compile(r"^[1-9]\d{0,3}$"),
}


class ConfigError(ValueError):
    pass


def parse_dotenv(text: str) -> dict[str, str]:
    """KEY=VALUE lines, optional `export`, quotes and trailing ' #' comments."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        out[key] = value
    return out


def load_env(dotenv: Path = DOTENV_PATH, environ: dict[str, str] | None = None) -> dict[str, str]:
    env: dict[str, str] = {}
    if dotenv.is_file():
        env.update(parse_dotenv(dotenv.read_text(encoding="utf-8", errors="replace")))
    env.update(os.environ if environ is None else environ)
    return {k: v for k, v in env.items() if v != ""}


# --------------------------------------------------------------------- config ---


@dataclass(frozen=True)
class Settings:
    """Typed view of the configuration. Missing optional values are None."""

    aws_profile: str | None
    aws_admin_profile: str | None
    aws_region: str | None
    bucket: str | None
    pipeline_principal_arn: str | None
    sf_account: str | None
    sf_user: str
    sf_private_key_path: str | None
    sf_private_key_passphrase_set: bool
    sf_external_id: str | None
    sf_iam_user_arn: str | None
    credit_quota: str | None
    approval: str | None
    problems: tuple[str, ...] = field(default=())

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        e = load_env() if env is None else env
        problems: list[str] = []

        def get(name: str, kind: str | None = None) -> str | None:
            v = e.get(name)
            if v is not None and kind and not _RE[kind].fullmatch(v):
                problems.append(f"{name}: invalid format")
            return v

        sf_user = e.get("SNOWFLAKE_USER", SF["service_user"])
        if not _RE["sf_identifier"].fullmatch(sf_user):
            problems.append("SNOWFLAKE_USER: must be an unquoted uppercase identifier")
        key_path = e.get("SNOWFLAKE_PRIVATE_KEY_PATH")
        if key_path:
            kp = Path(key_path).expanduser().resolve()
            if kp.is_relative_to(REPO_ROOT):
                problems.append("SNOWFLAKE_PRIVATE_KEY_PATH: key must live outside the repository")
        for fixed, expected in (
            ("SNOWFLAKE_DATABASE", SF["database"]),
            ("SNOWFLAKE_WAREHOUSE", SF["warehouse"]),
            ("SNOWFLAKE_STORAGE_INTEGRATION", SF["integration"]),
        ):
            if e.get(fixed) not in (None, expected):
                problems.append(
                    f"{fixed}: this project uses {expected}; other names are unsupported"
                )
        if "AWS_ACCESS_KEY_ID" in e or "AWS_SECRET_ACCESS_KEY" in e:
            problems.append(
                "AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY are set: use AWS_PROFILE "
                "(SSO or role) instead of long-lived keys"
            )
        return cls(
            aws_profile=get("AWS_PROFILE", "aws_profile"),
            aws_admin_profile=get("ECOM_AWS_ADMIN_PROFILE", "aws_profile"),
            aws_region=get("AWS_REGION", "aws_region"),
            bucket=get("ECOM_S3_BUCKET", "bucket"),
            pipeline_principal_arn=get("ECOM_PIPELINE_PRINCIPAL_ARN", "principal_arn"),
            sf_account=get("SNOWFLAKE_ACCOUNT", "sf_account"),
            sf_user=sf_user,
            sf_private_key_path=key_path,
            sf_private_key_passphrase_set=bool(e.get("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE")),
            sf_external_id=get("ECOM_SNOWFLAKE_EXTERNAL_ID", "external_id"),
            sf_iam_user_arn=get("ECOM_SNOWFLAKE_IAM_USER_ARN", "iam_user_arn"),
            credit_quota=get("ECOM_SNOWFLAKE_CREDIT_QUOTA", "credit_quota"),
            approval=e.get("ECOM_PROVISIONING_APPROVAL"),
            problems=tuple(problems),
        )

    def missing(self, *names: str) -> list[str]:
        mapping = {
            "AWS_PROFILE": self.aws_profile,
            "ECOM_AWS_ADMIN_PROFILE": self.aws_admin_profile,
            "AWS_REGION": self.aws_region,
            "ECOM_S3_BUCKET": self.bucket,
            "ECOM_PIPELINE_PRINCIPAL_ARN": self.pipeline_principal_arn,
            "SNOWFLAKE_ACCOUNT": self.sf_account,
            "SNOWFLAKE_PRIVATE_KEY_PATH": self.sf_private_key_path,
            "ECOM_SNOWFLAKE_EXTERNAL_ID": self.sf_external_id,
            "ECOM_SNOWFLAKE_IAM_USER_ARN": self.sf_iam_user_arn,
            "ECOM_SNOWFLAKE_CREDIT_QUOTA": self.credit_quota,
        }
        return [n for n in names if not mapping[n]]


def snowflake_region_for(aws_region: str) -> str:
    """Snowflake CURRENT_REGION() value for an AWS region, e.g. ap-south-1 -> AWS_AP_SOUTH_1."""
    return "AWS_" + aws_region.upper().replace("-", "_")


# ----------------------------------------------------------------------- plan ---


@dataclass(frozen=True)
class Plan:
    """Concrete, project-scoped resource plan rendered from Settings."""

    settings: Settings

    def as_dict(self, for_fingerprint: bool = False) -> dict:
        s = self.settings
        bucket = s.bucket or "<ECOM_S3_BUCKET>"
        region = s.aws_region or "<AWS_REGION>"
        acct = "<aws-account-id>"
        if s.pipeline_principal_arn and re.search(r"::(\d{12}):", s.pipeline_principal_arn):
            acct = re.search(r"::(\d{12}):", s.pipeline_principal_arn).group(1)
        return {
            "plan_version": 1,
            "project_tag": PROJECT_TAG,
            "aws": {
                "region": region,
                "cloudformation_stack": AWS_NAMES["stack"],
                "s3_bucket": {
                    "name": bucket,
                    "public_access": "blocked (all four Block Public Access settings)",
                    "encryption": "SSE-S3 (AES256)",
                    "object_ownership": "BucketOwnerEnforced (ACLs disabled)",
                    "versioning": "enabled; non-current versions expire after 30 days",
                    "tls": "bucket policy denies non-TLS and TLS < 1.2",
                    "prefixes": list(S3_PREFIXES) + [SMOKE_PREFIX + " (temporary; 1-day expiry)"],
                    "deletion_policy": "Retain (stack deletion never deletes data)",
                },
                "iam_roles": {
                    AWS_NAMES["pipeline_role"]: {
                        "assumed_by": s.pipeline_principal_arn or "<ECOM_PIPELINE_PRINCIPAL_ARN>",
                        "purpose": "pipeline + doctor + smoke test; no long-lived keys",
                    },
                    AWS_NAMES["snowflake_role"]: {
                        # Discovered from Snowflake in pass 2, so excluded from the fingerprint.
                        "assumed_by": (
                            "<STORAGE_AWS_IAM_USER_ARN from DESC INTEGRATION>"
                            if for_fingerprint or not s.sf_iam_user_arn
                            else s.sf_iam_user_arn
                        )
                        + " with sts:ExternalId",
                        "created": "second pass, after the Snowflake integration exists",
                        "read_prefixes": list(SNOWFLAKE_READ_PREFIXES),
                    },
                },
                "role_arns": {
                    k: f"arn:aws:iam::{acct}:role/{v}"
                    for k, v in (
                        ("pipeline", AWS_NAMES["pipeline_role"]),
                        ("snowflake", AWS_NAMES["snowflake_role"]),
                    )
                },
            },
            "snowflake": {
                # Bound by hash so an approval cannot be replayed against another account.
                "account_ref": (
                    "sha256:" + hashlib.sha256(s.sf_account.lower().encode()).hexdigest()[:8]
                    if s.sf_account
                    else "<SNOWFLAKE_ACCOUNT>"
                ),
                "expected_region": snowflake_region_for(s.aws_region)
                if s.aws_region
                else "<AWS_ region>",
                "database": SF["database"],
                "schemas": list(SF["schemas"]),
                "warehouse": {
                    "name": SF["warehouse"],
                    "size": "XSMALL",
                    "auto_suspend_s": 60,
                    "auto_resume": True,
                    "initially_suspended": True,
                    "statement_timeout_s": 600,
                    "statement_queued_timeout_s": 300,
                },
                "resource_monitor": {
                    "name": SF["resource_monitor"],
                    "monthly_credit_quota": s.credit_quota
                    or "<ECOM_SNOWFLAKE_CREDIT_QUOTA: owner decision>",
                    "triggers": "suspend at 100%, suspend immediately at 110% "
                    "(no NOTIFY: sends no email)",
                },
                "storage_integration": SF["integration"],
                "stages": {f"OPS.{k}": f"s3://{bucket}/{v}" for k, v in SF["stages"].items()},
                "file_formats": [
                    f"OPS.{SF['file_format_csv']}",
                    f"OPS.{SF['file_format_parquet']}",
                ],
                "roles": {
                    SF["role_loader"]: "write RAW/OPS, use stages",
                    SF["role_transformer"]: "read RAW/OPS, build WORK/REPORTING/EVENTS_SYNTHETIC",
                    SF["role_reporter"]: "read-only REPORTING",
                },
                "service_user": {
                    "name": s.sf_user,
                    "type": "SERVICE",
                    "auth": "RSA key pair",
                    "roles": [SF["role_loader"], SF["role_transformer"]],
                    "default_secondary_roles": "none",
                },
                "setup_roles": "USERADMIN, SECURITYADMIN, SYSADMIN; ACCOUNTADMIN only for the "
                "integration and resource monitor (one-time, never at runtime)",
            },
        }

    def fingerprint(self) -> str:
        canonical = json.dumps(
            self.as_dict(for_fingerprint=True), sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def require_approval(settings: Settings) -> str:
    """Return the plan fingerprint if the owner's approval token matches it, else raise."""
    if settings.problems:
        raise ConfigError("configuration problems: " + "; ".join(settings.problems))
    fp = Plan(settings).fingerprint()
    if settings.approval != fp:
        raise ConfigError(
            "provisioning is not authorised for this exact plan. "
            "Review `make cloud-plan`, then set "
            f"ECOM_PROVISIONING_APPROVAL={fp} (any change to names/region/quota changes the value)"
        )
    return fp
