"""Read-only integration probes for `make doctor MODE=integration`.

Each probe either reports what it observed against the real service, or BLOCKED
when its prerequisites are missing. Nothing here creates, modifies or deletes
cloud resources. Snowflake probes use metadata/context commands only and do not
need the warehouse to run (USE WAREHOUSE checks the privilege without resuming).

Clients are injected so the decision logic can be unit-tested with fakes. Such
tests prove the logic only; they are never integration evidence (contract §6).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .config import SF, Settings, snowflake_region_for
from .redaction import redact, register_secrets

PASS, WARN, FAIL, BLOCKED, INFO = "PASS", "WARN", "FAIL", "BLOCKED", "INFO"
ADMIN_ROLES = {"ACCOUNTADMIN", "SECURITYADMIN", "SYSADMIN", "USERADMIN", "ORGADMIN"}


@dataclass
class Check:
    name: str
    status: str
    detail: str


def _err(exc: BaseException) -> str:
    return redact(f"{type(exc).__name__}: {exc}")[:300]


# ------------------------------------------------------------------- config ---


def check_config(s: Settings) -> list[Check]:
    out = [
        Check(
            "cfg-format",
            FAIL if s.problems else PASS,
            "; ".join(s.problems) if s.problems else "all set values have valid formats",
        )
    ]
    aws_missing = s.missing("AWS_PROFILE", "AWS_REGION", "ECOM_S3_BUCKET")
    out.append(
        Check(
            "cfg-aws",
            BLOCKED if aws_missing else PASS,
            "missing: " + ", ".join(aws_missing) if aws_missing else "set (values not shown)",
        )
    )
    sf_missing = s.missing("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_PRIVATE_KEY_PATH")
    if s.sf_private_key_path and not s.sf_private_key_passphrase_set:
        sf_missing.append("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE")
    out.append(
        Check(
            "cfg-snowflake",
            BLOCKED if sf_missing else PASS,
            "missing: " + ", ".join(sf_missing) if sf_missing else "set (values not shown)",
        )
    )
    return out


# ---------------------------------------------------------------------- AWS ---


def check_aws(
    s: Settings, session_factory: Callable[[], object] | None = None
) -> tuple[list[Check], str | None]:
    """Identity, region and bucket posture. Returns (checks, account_id or None)."""
    if s.missing("AWS_PROFILE", "AWS_REGION", "ECOM_S3_BUCKET"):
        return [
            Check(n, BLOCKED, "AWS configuration incomplete") for n in ("aws-identity", "s3-bucket")
        ], None
    try:
        if session_factory is None:
            import boto3

            def session_factory():
                return boto3.Session(profile_name=s.aws_profile, region_name=s.aws_region)

        session = session_factory()
        ident = session.client("sts").get_caller_identity()
    except Exception as exc:  # noqa: BLE001
        return [
            Check("aws-identity", FAIL, _err(exc)),
            Check("s3-bucket", BLOCKED, "no AWS identity"),
        ], None

    account = ident.get("Account", "")
    checks = [Check("aws-identity", PASS, redact(f"arn {ident.get('Arn', '?')}"))]
    if ":assumed-role/ecom-analytics-pipeline/" not in ident.get("Arn", ""):
        checks.append(
            Check(
                "aws-role",
                WARN,
                "profile is not the ecom-analytics-pipeline role; least privilege not in use",
            )
        )
    s3 = session.client("s3", region_name=s.aws_region)
    b = s.bucket
    try:
        s3.head_bucket(Bucket=b)
        loc = s3.get_bucket_location(Bucket=b).get("LocationConstraint") or "us-east-1"
        pab = s3.get_public_access_block(Bucket=b)["PublicAccessBlockConfiguration"]
        enc = s3.get_bucket_encryption(Bucket=b)["ServerSideEncryptionConfiguration"]["Rules"]
        algo = enc[0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"]
        status = s3.get_bucket_policy_status(Bucket=b)["PolicyStatus"]["IsPublic"]
        versioning = s3.get_bucket_versioning(Bucket=b).get("Status")
        s3.list_objects_v2(Bucket=b, Prefix="smoke/", MaxKeys=1)
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("s3-bucket", FAIL, _err(exc)))
        return checks, account
    problems = []
    if loc != s.aws_region:
        problems.append(f"bucket region {loc} != AWS_REGION {s.aws_region}")
    if not all(
        pab.get(k)
        for k in (
            "BlockPublicAcls",
            "IgnorePublicAcls",
            "BlockPublicPolicy",
            "RestrictPublicBuckets",
        )
    ):
        problems.append("Block Public Access not fully enabled")
    if status:
        problems.append("bucket policy is PUBLIC")
    if algo not in ("AES256", "aws:kms", "aws:kms:dsse"):
        problems.append(f"unexpected encryption {algo}")
    if versioning != "Enabled":
        problems.append("versioning not enabled")
    checks.append(
        Check(
            "s3-bucket",
            FAIL if problems else PASS,
            "; ".join(problems)
            if problems
            else f"reachable, region {loc}, public access blocked, {algo}, versioning on, list ok",
        )
    )
    return checks, account


# ---------------------------------------------------------------- Snowflake ---


def connect_snowflake(s: Settings, passphrase: str | None, role: str | None = None):
    """Key-pair connection as the service user. Raises on failure."""
    import snowflake.connector

    from .keys import load_private_key_der

    register_secrets([passphrase, s.sf_account])
    return snowflake.connector.connect(
        account=s.sf_account,
        user=s.sf_user,
        private_key=load_private_key_der(s.sf_private_key_path, passphrase),
        role=role or SF["role_loader"],
        database=SF["database"],
        schema="OPS",
        login_timeout=30,
        network_timeout=60,
        client_session_keep_alive=False,
    )


def _rows(cur, sql: str) -> list[dict]:
    cur.execute(sql)
    cols = [d[0].lower() for d in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def check_snowflake(s: Settings, connect: Callable[[], object] | None) -> list[Check]:
    names = ("sf-connect", "sf-roles", "sf-warehouse", "sf-stage")
    if connect is None or s.missing("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_PRIVATE_KEY_PATH"):
        return [Check(n, BLOCKED, "Snowflake configuration incomplete") for n in names]
    try:
        conn = connect()
    except Exception as exc:  # noqa: BLE001
        return [Check("sf-connect", FAIL, _err(exc))] + [
            Check(n, BLOCKED, "not connected") for n in names[1:]
        ]
    out: list[Check] = []
    try:
        cur = conn.cursor()
        ctx = _rows(
            cur,
            "SELECT CURRENT_USER() AS u, CURRENT_ROLE() AS r, CURRENT_REGION() AS reg, "
            "CURRENT_VERSION() AS v, CURRENT_AVAILABLE_ROLES() AS roles",
        )[0]
        region_ok = s.aws_region and ctx["reg"] == snowflake_region_for(s.aws_region)
        out.append(
            Check(
                "sf-connect",
                PASS if region_ok else WARN,
                f"key-pair login as {ctx['u']}, role {ctx['r']}, Snowflake {ctx['v']}, region "
                f"{ctx['reg']}"
                + ("" if region_ok else f" (S3 region is {s.aws_region}: cross-region)"),
            )
        )
        avail = {x.strip(' "[]').upper() for x in str(ctx["roles"]).split(",")}
        admin = sorted(avail & ADMIN_ROLES)
        out.append(
            Check(
                "sf-roles",
                FAIL if admin else PASS,
                f"service user can assume admin roles {admin}"
                if admin
                else "no administrative roles available to the service user",
            )
        )
        try:
            cur.execute(f"USE WAREHOUSE {SF['warehouse']}")
            wh = _rows(cur, f"SHOW WAREHOUSES LIKE '{SF['warehouse']}'")
            w = wh[0] if wh else {}
            issues = []
            if str(w.get("size", "")).replace("-", "").upper() != "XSMALL":
                issues.append(f"size {w.get('size')}")
            if str(w.get("auto_suspend")) != "60":
                issues.append(f"auto_suspend {w.get('auto_suspend')}")
            if str(w.get("auto_resume")).lower() != "true":
                issues.append("auto_resume off")
            if (w.get("resource_monitor") or "null").upper() != SF["resource_monitor"]:
                issues.append(f"resource monitor {w.get('resource_monitor')}")
            out.append(
                Check(
                    "sf-warehouse",
                    FAIL if issues else PASS,
                    "; ".join(issues)
                    if issues
                    else "usage ok; XSMALL, auto-suspend 60 s, auto-resume, "
                    f"monitor {SF['resource_monitor']}, "
                    f"state {w.get('state')}",
                )
            )
        except Exception as exc:  # noqa: BLE001
            out.append(Check("sf-warehouse", FAIL, _err(exc)))
        try:
            listed = _rows(cur, f"LIST @{SF['database']}.OPS.STG_SMOKE")
            out.append(
                Check(
                    "sf-stage",
                    PASS,
                    "LIST @OPS.STG_SMOKE ok through the storage integration "
                    f"({len(listed)} objects)",
                )
            )
        except Exception as exc:  # noqa: BLE001
            out.append(Check("sf-stage", FAIL, _err(exc)))
    finally:
        conn.close()
    return out


def run(s: Settings, passphrase: str | None) -> list[Check]:
    checks = check_config(s)
    aws_checks, _ = check_aws(s)
    checks += aws_checks
    can_connect = not s.missing("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_PRIVATE_KEY_PATH") and passphrase
    checks += check_snowflake(
        s, (lambda: connect_snowflake(s, passphrase)) if can_connect else None
    )
    return checks
