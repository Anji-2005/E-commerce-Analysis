"""AWS provisioning via CloudFormation (idempotent) and guarded teardown.

Deploys run with the setup-only ECOM_AWS_ADMIN_PROFILE; runtime code uses
AWS_PROFILE (the pipeline role). No access keys are created.
`aws cloudformation deploy --no-fail-on-empty-changeset` makes re-runs no-ops.
"""

from __future__ import annotations

import subprocess

from .config import AWS_NAMES, PROJECT_TAG, REPO_ROOT, ConfigError, Settings, require_approval
from .redaction import get_logger, redact, register_secret

LOG = get_logger("ecom_platform.aws")
TEMPLATE = REPO_ROOT / "infra" / "aws" / "ecom-foundation.yaml"


def deploy_args(s: Settings) -> list[str]:
    missing = s.missing(
        "ECOM_AWS_ADMIN_PROFILE", "AWS_REGION", "ECOM_S3_BUCKET", "ECOM_PIPELINE_PRINCIPAL_ARN"
    )
    if missing:
        raise ConfigError("missing configuration: " + ", ".join(missing))
    params = [
        f"BucketName={s.bucket}",
        f"PipelinePrincipalArnPattern={s.pipeline_principal_arn}",
        f"SnowflakeIamUserArn={s.sf_iam_user_arn or ''}",
        # The read role is created only when BOTH values are set (template condition).
        f"SnowflakeExternalId={s.sf_external_id or ''}",
    ]
    return [
        "aws",
        "cloudformation",
        "deploy",
        "--profile",
        s.aws_admin_profile,
        "--region",
        s.aws_region,
        "--stack-name",
        AWS_NAMES["stack"],
        "--template-file",
        str(TEMPLATE),
        "--capabilities",
        "CAPABILITY_NAMED_IAM",
        "--no-fail-on-empty-changeset",
        "--tags",
        f"project={PROJECT_TAG}",
        "--parameter-overrides",
        *params,
    ]


def deploy(s: Settings) -> int:
    fp = require_approval(s)
    register_secret(s.sf_external_id)
    args = deploy_args(s)
    phase = (
        "pass 2 (with Snowflake read role)"
        if s.sf_iam_user_arn
        else "pass 1 (bucket + pipeline role)"
    )
    LOG.info("deploying %s for approved plan %s: %s", AWS_NAMES["stack"], fp, phase)
    proc = subprocess.run(args, capture_output=True, text=True, check=False)
    for line in (proc.stdout + proc.stderr).splitlines():
        LOG.info("%s", redact(line))
    return proc.returncode


def teardown(s: Settings, confirm_bucket: str, session_factory=None) -> None:
    """Delete the stack, then every object version and the bucket. Irreversible."""
    require_approval(s)
    if confirm_bucket != s.bucket:
        raise ConfigError("confirmation does not match ECOM_S3_BUCKET; nothing deleted")
    import boto3

    session = (
        session_factory
        or (lambda: boto3.Session(profile_name=s.aws_admin_profile, region_name=s.aws_region))
    )()
    cfn = session.client("cloudformation")
    LOG.info("deleting stack %s", AWS_NAMES["stack"])
    cfn.delete_stack(StackName=AWS_NAMES["stack"])
    cfn.get_waiter("stack_delete_complete").wait(StackName=AWS_NAMES["stack"])
    # The bucket has DeletionPolicy: Retain, so it survives stack deletion: empty and delete it.
    s3 = session.client("s3")
    paginator = s3.get_paginator("list_object_versions")
    deleted = 0
    for page in paginator.paginate(Bucket=s.bucket):
        objs = [
            {"Key": v["Key"], "VersionId": v["VersionId"]}
            for v in page.get("Versions", []) + page.get("DeleteMarkers", [])
        ]
        for i in range(0, len(objs), 1000):
            s3.delete_objects(
                Bucket=s.bucket, Delete={"Objects": objs[i : i + 1000], "Quiet": True}
            )
            deleted += len(objs[i : i + 1000])
    s3.delete_bucket(Bucket=s.bucket)
    LOG.info("deleted %d object versions and bucket %s", deleted, s.bucket)
