"""Render the Snowflake setup templates in infra/snowflake/ with validated values.

Every substituted value is checked against a strict pattern before it reaches
SQL, so configuration cannot inject statements. Rendering fails if any
`{{TOKEN}}` is left unfilled.
"""

from __future__ import annotations

import re
from pathlib import Path

from .config import AWS_NAMES, REPO_ROOT, SF, SNOWFLAKE_READ_PREFIXES, ConfigError, Settings

TEMPLATE_DIR = REPO_ROOT / "infra" / "snowflake"
_TOKEN = re.compile(r"\{\{([A-Z_]+)\}\}")
_IDENT = re.compile(r"^[A-Z][A-Z0-9_]{0,254}$")
_PUBKEY_BODY = re.compile(r"^[A-Za-z0-9+/=]{200,1000}$")


def public_key_body(pem_text: str) -> str:
    """The base64 body of a PEM public key, as RSA_PUBLIC_KEY expects."""
    lines = [ln.strip() for ln in pem_text.strip().splitlines()]
    if (
        not lines
        or lines[0] != "-----BEGIN PUBLIC KEY-----"
        or lines[-1] != "-----END PUBLIC KEY-----"
    ):
        raise ConfigError("public key must be a PEM 'BEGIN PUBLIC KEY' block")
    body = "".join(lines[1:-1])
    if not _PUBKEY_BODY.fullmatch(body):
        raise ConfigError("public key body is not valid base64 of the expected length")
    return body


def _sql_string(value: str, pattern: re.Pattern[str]) -> str:
    if "'" in value or "\\" in value or not pattern.fullmatch(value):
        raise ConfigError("value rejected for SQL substitution")
    return value


def base_values(settings: Settings, aws_account_id: str | None, public_key_pem: str | None) -> dict:
    if settings.problems:
        raise ConfigError("configuration problems: " + "; ".join(settings.problems))
    missing = settings.missing(
        "ECOM_S3_BUCKET", "ECOM_SNOWFLAKE_EXTERNAL_ID", "ECOM_SNOWFLAKE_CREDIT_QUOTA"
    )
    if missing:
        raise ConfigError("missing configuration: " + ", ".join(missing))
    if not aws_account_id or not re.fullmatch(r"\d{12}", aws_account_id):
        raise ConfigError("AWS account id required (12 digits) to build the role ARN")
    values = {
        "DATABASE": SF["database"],
        "WAREHOUSE": SF["warehouse"],
        "RESOURCE_MONITOR": SF["resource_monitor"],
        "INTEGRATION": SF["integration"],
        "ROLE_LOADER": SF["role_loader"],
        "ROLE_TRANSFORMER": SF["role_transformer"],
        "ROLE_REPORTER": SF["role_reporter"],
        "SERVICE_USER": settings.sf_user,
        "FF_CSV": SF["file_format_csv"],
        "FF_PARQUET": SF["file_format_parquet"],
    }
    for k, v in values.items():
        if not _IDENT.fullmatch(v):
            raise ConfigError(f"{k}: not a safe identifier")
    values["CREDIT_QUOTA"] = str(int(settings.credit_quota))
    values["SNOWFLAKE_ROLE_ARN"] = _sql_string(
        f"arn:aws:iam::{aws_account_id}:role/{AWS_NAMES['snowflake_role']}",
        re.compile(r"^arn:aws:iam::\d{12}:role/[A-Za-z0-9+=,.@_-]+$"),
    )
    values["EXTERNAL_ID"] = _sql_string(
        settings.sf_external_id, re.compile(r"^[A-Za-z0-9+=,.@:/_-]{2,1224}$")
    )
    values["ALLOWED_LOCATIONS"] = ", ".join(
        "'"
        + _sql_string(f"s3://{settings.bucket}/{p}", re.compile(r"^s3://[a-z0-9.-]+/[a-z/]+$"))
        + "'"
        for p in SNOWFLAKE_READ_PREFIXES
    )
    values["RSA_PUBLIC_KEY"] = (
        public_key_body(public_key_pem) if public_key_pem else "<PUBLIC KEY BODY>"
    )
    return values


def stage_values(settings: Settings) -> dict:
    db, ff, integ = SF["database"], SF["file_format_csv"], SF["integration"]
    stmts, grants = [], []
    for name, prefix in SF["stages"].items():
        url = _sql_string(
            f"s3://{settings.bucket}/{prefix}", re.compile(r"^s3://[a-z0-9.-]+/[a-z/]+$")
        )
        fq = f"{db}.OPS.{name}"
        stmts.append(
            f"CREATE STAGE IF NOT EXISTS {fq}\n    URL = '{url}'\n"
            f"    STORAGE_INTEGRATION = {integ}\n"
            f"    FILE_FORMAT = {db}.OPS.{ff}\n    COMMENT = 'project=ecommerce-analytics';\n"
            f"ALTER STAGE {fq} SET URL = '{url}' STORAGE_INTEGRATION = {integ};"
        )
        grants.append(f"GRANT USAGE ON STAGE {fq} TO ROLE {SF['role_loader']};")
    return {"STAGE_STATEMENTS": "\n".join(stmts), "STAGE_GRANTS": "\n".join(grants)}


def render(template: str, values: dict) -> str:
    def sub(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in values:
            raise ConfigError(f"template token {{{{{key}}}}} has no value")
        return values[key]

    out = _TOKEN.sub(sub, template)
    if _TOKEN.search(out):
        raise ConfigError("unrendered tokens remain")
    return out


def render_all(
    settings: Settings, aws_account_id: str, public_key_pem: str | None
) -> dict[str, str]:
    values = base_values(settings, aws_account_id, public_key_pem) | stage_values(settings)
    return {
        p.name: render(p.read_text(encoding="utf-8"), values)
        for p in sorted(TEMPLATE_DIR.glob("*.sql"))
    }


def write_rendered(rendered: dict[str, str], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, text in rendered.items():
        p = out_dir / name
        p.write_text(text, encoding="utf-8")
        p.chmod(0o600)
        paths.append(p)
    return paths
