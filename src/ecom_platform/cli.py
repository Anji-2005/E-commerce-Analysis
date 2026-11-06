"""Command line for the Phase 2 foundation:  PYTHONPATH=src python -m ecom_platform.cli <cmd>

Offline (no cloud calls):  plan, render, keygen, new-external-id
Cloud, read-only:          (see scripts/doctor.py --mode integration)
Cloud, changing (each requires ECOM_PROVISIONING_APPROVAL = current plan fingerprint):
                           aws-apply, smoke, aws-teardown
Snowflake setup SQL is rendered for review and run by an administrator (docs/SETUP.md).
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import secrets
import sys

from .config import REPO_ROOT, ConfigError, Plan, Settings, require_approval
from .redaction import get_logger, redact

LOG = get_logger("ecom_platform.cli")
BUILD_DIR = REPO_ROOT / "build"


def _account_from_principal(s: Settings) -> str | None:
    m = re.search(r"::(\d{12}):", s.pipeline_principal_arn or "")
    return m.group(1) if m else None


def cmd_plan(args, s: Settings) -> int:
    plan = Plan(s)
    if args.json:
        print(json.dumps(plan.as_dict(), indent=2))
    else:
        d = plan.as_dict()
        print(redact(json.dumps(d, indent=2)))
        print(f"\nplan fingerprint: {plan.fingerprint()}")
        if s.problems:
            print("configuration problems:\n  - " + "\n  - ".join(s.problems))
        print(
            "To authorise provisioning of exactly this plan, set "
            f"ECOM_PROVISIONING_APPROVAL={plan.fingerprint()} in .env (owner decision)."
        )
    return 0


def cmd_render(args, s: Settings) -> int:
    from .snowflake_sql import render_all, write_rendered

    acct = _account_from_principal(s)
    pub = None
    if args.public_key:
        pub = open(os.path.expanduser(args.public_key), encoding="utf-8").read()
    rendered = render_all(s, acct, pub)
    paths = write_rendered(rendered, BUILD_DIR / "snowflake")
    for p in paths:
        print(f"rendered {p.relative_to(REPO_ROOT)} (git-ignored; contains project identifiers)")
    if not pub:
        print("note: no --public-key given; RSA_PUBLIC_KEY left as a placeholder")
    return 0


def cmd_keygen(args, s: Settings) -> int:
    from pathlib import Path

    from .keys import DEFAULT_KEY_DIR, generate

    key_dir = Path(os.path.expanduser(args.dir)).resolve() if args.dir else DEFAULT_KEY_DIR
    # Validate the destination before asking for anything, and never block on a
    # prompt when there is no terminal (e.g. CI or a scripted run).
    if key_dir.is_relative_to(REPO_ROOT):
        raise ConfigError("refusing to write keys inside the repository")
    passphrase = os.environ.get("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE")
    if not passphrase:
        if not sys.stdin.isatty():
            raise ConfigError(
                "no terminal for the passphrase prompt; set SNOWFLAKE_PRIVATE_KEY_PASSPHRASE"
            )
        passphrase = getpass.getpass("Passphrase for the new private key (min 12 chars): ")
    info = generate(passphrase, key_dir=key_dir, overwrite=args.rotate)
    print(f"private key: {info['private_key_path']} (mode 0600, encrypted)")
    print(f"public key:  {info['public_key_path']}")
    print(f"fingerprint: {info['fingerprint']} (compare with RSA_PUBLIC_KEY_FP in DESC USER)")
    return 0


def cmd_new_external_id(args, s: Settings) -> int:
    print("ecom-" + secrets.token_urlsafe(24))
    print(
        "(set as ECOM_SNOWFLAKE_EXTERNAL_ID in .env before rendering; treat as sensitive)",
        file=sys.stderr,
    )
    return 0


def cmd_aws_apply(args, s: Settings) -> int:
    from .aws_ops import deploy

    return deploy(s)


def cmd_smoke(args, s: Settings) -> int:
    import boto3

    from .cloud_checks import connect_snowflake
    from .smoke import run_smoke

    require_approval(s)
    missing = s.missing(
        "AWS_PROFILE",
        "AWS_REGION",
        "ECOM_S3_BUCKET",
        "SNOWFLAKE_ACCOUNT",
        "SNOWFLAKE_PRIVATE_KEY_PATH",
    )
    if missing:
        raise ConfigError("missing configuration: " + ", ".join(missing))
    passphrase = os.environ.get("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE") or (
        getpass.getpass("Private key passphrase: ") if sys.stdin.isatty() else None
    )
    result = run_smoke(
        s,
        session_factory=lambda: boto3.Session(profile_name=s.aws_profile, region_name=s.aws_region),
        connect=lambda: connect_snowflake(s, passphrase),
    )
    print(
        redact(
            json.dumps({k: result[k] for k in ("run_id", "passed", "steps", "cleanup")}, indent=2)
        )
    )
    if "error" in result:
        print("error:", result["error"])
    print("evidence:", result.get("evidence_file"))
    return 0 if result["passed"] else 1


def cmd_aws_teardown(args, s: Settings) -> int:
    from .aws_ops import teardown

    teardown(s, args.confirm_bucket)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ecom_platform", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("plan")
    sp.add_argument("--json", action="store_true")  # noqa: E702
    sp = sub.add_parser("render")
    sp.add_argument("--public-key")  # noqa: E702
    sp = sub.add_parser("keygen")
    sp.add_argument("--dir")
    sp.add_argument("--rotate", action="store_true")  # noqa: E702
    sub.add_parser("new-external-id")
    sub.add_parser("aws-apply")
    sub.add_parser("smoke")
    sp = sub.add_parser("aws-teardown")
    sp.add_argument("--confirm-bucket", required=True)  # noqa: E702
    args = p.parse_args(argv)
    s = Settings.from_env()
    handler = {
        "plan": cmd_plan,
        "render": cmd_render,
        "keygen": cmd_keygen,
        "new-external-id": cmd_new_external_id,
        "aws-apply": cmd_aws_apply,
        "smoke": cmd_smoke,
        "aws-teardown": cmd_aws_teardown,
    }[args.cmd]
    try:
        return handler(args, s)
    except ConfigError as exc:
        print(f"{args.cmd}: {redact(exc)}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
