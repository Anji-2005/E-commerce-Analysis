#!/usr/bin/env python3
"""Environment doctor for the e-commerce analytics platform.

Standard library only, so it can run before `make setup`.

Design rules (see docs/PROJECT_CONTRACT.md):
  * Never prints secret VALUES - only whether a variable is set.
  * Local mode never contacts AWS or Snowflake.
  * Integration mode adds READ-ONLY probes (src/ecom_platform/cloud_checks.py):
    AWS identity, bucket posture, Snowflake key-pair login, roles, warehouse,
    external stage. They create, change or delete nothing. A probe whose
    prerequisites are missing reports BLOCKED, which fails integration mode.
    "set" for a variable means configured, never verified.

Usage:
  python scripts/doctor.py                    # local mode
  python scripts/doctor.py --mode integration # local + integration prerequisites
  python scripts/doctor.py --json             # machine-readable output
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# SHA-256 of data/processed/superstore_cleaned.csv after CRLF->LF normalisation.
# Equals the git blob content at commit 53e9eb7 (origin/main, the original project).
SOURCE_SNAPSHOT = Path("data/processed/superstore_cleaned.csv")
SOURCE_SNAPSHOT_SHA256 = "5957bb1427e3d9ba5ba044668091b2ddf61ff1aac4d0f5b4317b9efbfd8e8751"

REQUIRED_PYTHON = (3, 12)
MIN_JAVA = 17
MIN_DOCKER_MEM_GIB = 4.0  # Airflow docker-compose docs: >=4 GB minimum, 8 GB recommended
LOCK_FILES = (
    "requirements/core.lock.txt",
    "requirements/spark.lock.txt",
    "requirements/dbt-runtime.lock.txt",
)

# Integration prerequisites: each group passes if every name in `all_of` is set
# and (when given) at least one name in `any_of` is set.
ENV_GROUPS = {
    "aws": {
        # Runtime profile (pipeline role) + setup-only admin profile; no access keys.
        "all_of": ["AWS_PROFILE", "AWS_REGION", "ECOM_S3_BUCKET"],
    },
    "aws-setup": {
        "all_of": ["ECOM_AWS_ADMIN_PROFILE", "ECOM_PIPELINE_PRINCIPAL_ARN"],
    },
    "snowflake": {
        "all_of": [
            "SNOWFLAKE_ACCOUNT",
            "SNOWFLAKE_PRIVATE_KEY_PATH",
            "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
            "ECOM_SNOWFLAKE_EXTERNAL_ID",
            "ECOM_SNOWFLAKE_CREDIT_QUOTA",
        ],
    },
}
LONG_LIVED_KEY_VARS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")
MIN_AWS_CLI = (2, 0)

PASS, WARN, FAIL, INFO, BLOCKED = "PASS", "WARN", "FAIL", "INFO", "BLOCKED"


@dataclass
class Check:
    name: str
    status: str
    detail: str


# ---------------------------------------------------------------- helpers ---


def run(argv: list[str], timeout: float = 15.0) -> tuple[int, str]:
    """Run a fixed argv; return (returncode, combined output). Never raises."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def parse_dotenv(text: str) -> dict[str, str]:
    """Minimal .env parser: KEY=VALUE lines, optional `export`, quotes, # comments."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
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


def effective_env(dotenv_path: Path, environ: dict[str, str] | None = None) -> dict[str, str]:
    """Process environment overrides .env, matching docker compose / python-dotenv semantics."""
    env: dict[str, str] = {}
    if dotenv_path.is_file():
        env.update(parse_dotenv(dotenv_path.read_text(encoding="utf-8", errors="replace")))
    env.update(os.environ if environ is None else environ)
    return env


def parse_java_major(version_output: str) -> int | None:
    """Extract the major version from `java -version` output (handles 1.8 and 17+ styles)."""
    m = re.search(r'version "(\d+)(?:\.(\d+))?', version_output)
    if not m:
        return None
    major = int(m.group(1))
    if major == 1 and m.group(2):  # "1.8.0_392" -> 8
        major = int(m.group(2))
    return major


def normalised_sha256(path: Path) -> str:
    """SHA-256 after CRLF->LF normalisation, so Windows and Unix checkouts hash the same."""
    digest = hashlib.sha256()
    pending_cr = False
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            if pending_cr:
                chunk = b"\r" + chunk
                pending_cr = False
            if chunk.endswith(b"\r"):
                chunk, pending_cr = chunk[:-1], True
            digest.update(chunk.replace(b"\r\n", b"\n"))
    if pending_cr:
        digest.update(b"\r")
    return digest.hexdigest()


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def evaluate_env_group(env: dict[str, str], spec: dict[str, list[str]]) -> tuple[bool, str]:
    """Return (ok, detail). Detail lists variable NAMES only - never values."""
    missing = [k for k in spec.get("all_of", []) if not env.get(k)]
    any_of = spec.get("any_of", [])
    any_ok = (not any_of) or any(env.get(k) for k in any_of)
    parts = []
    if missing:
        parts.append("missing: " + ", ".join(missing))
    if not any_ok:
        parts.append("need one of: " + " | ".join(any_of))
    if not parts:
        return True, "all required variables set (values not shown; connectivity NOT verified)"
    return False, "; ".join(parts)


# ----------------------------------------------------------------- checks ---


def check_uv() -> Check:
    code, out = run(["uv", "--version"])
    if code == 0:
        return Check("uv", PASS, out.splitlines()[0])
    return Check("uv", FAIL, "uv not found - install from https://docs.astral.sh/uv/")


def check_venv(label: str, venv: Path, required: bool) -> Check:
    py = venv_python(venv)
    if not py.exists():
        return Check(label, FAIL if required else WARN, f"{venv.name} missing - run `make setup`")
    code, out = run([str(py), "-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"])
    if code != 0:
        return Check(label, FAIL, f"{py} is not runnable")
    major_minor = tuple(int(x) for x in out.split(".")[:2])
    if major_minor != REQUIRED_PYTHON:
        want = ".".join(map(str, REQUIRED_PYTHON))
        return Check(label, FAIL, f"Python {out}, contract requires {want}.x")
    return Check(label, PASS, f"Python {out} at {venv.name}")


def check_java() -> Check:
    code, out = run(["java", "-version"])
    if code == 127:
        return Check("java", WARN, f"java not found - Spark needs JDK {MIN_JAVA} or 21")
    major = parse_java_major(out)
    if major is None:
        return Check("java", WARN, "could not parse `java -version` output")
    if major < MIN_JAVA:
        return Check("java", WARN, f"Java {major} found; Spark 4.2 needs {MIN_JAVA}/21/25")
    return Check("java", PASS, f"Java {major}")


def check_source_snapshot(root: Path) -> Check:
    path = root / SOURCE_SNAPSHOT
    if not path.is_file():
        return Check("source-snapshot", FAIL, f"{SOURCE_SNAPSHOT} not found")
    actual = normalised_sha256(path)
    if actual != SOURCE_SNAPSHOT_SHA256:
        return Check(
            "source-snapshot",
            FAIL,
            f"{SOURCE_SNAPSHOT} changed (sha256 {actual[:12]}..., expected "
            f"{SOURCE_SNAPSHOT_SHA256[:12]}...). The notebook rewrites this file; restore it "
            f"with `git checkout -- {SOURCE_SNAPSHOT}`.",
        )
    return Check("source-snapshot", PASS, f"matches contract sha256 {actual[:12]}...")


def check_lock_files(root: Path) -> Check:
    missing = [p for p in LOCK_FILES if not (root / p).is_file()]
    if missing:
        return Check("lock-files", FAIL, "missing: " + ", ".join(missing))
    return Check("lock-files", PASS, f"{len(LOCK_FILES)} lock files present")


def check_secret_hygiene(root: Path) -> Check:
    code, out = run(["git", "-C", str(root), "ls-files", "--", ".env", "*.pem", "*.p8", "*.key"])
    if code != 0:
        return Check("secret-hygiene", WARN, "not a git checkout; cannot verify tracked files")
    if out:
        return Check("secret-hygiene", FAIL, "secret-like files are tracked by git: " + out)
    return Check("secret-hygiene", PASS, "no .env/key files tracked by git")


def check_docker(required: bool) -> list[Check]:
    sev = FAIL if required else WARN
    code, out = run(["docker", "version", "--format", "{{.Client.Version}}"])
    if code == 127:
        return [Check("docker", sev, "docker CLI not found")]
    checks = [Check("docker-cli", PASS, f"client {out.splitlines()[0] if out else '?'}")]
    code, out = run(["docker", "info", "--format", "{{.ServerVersion}} {{.MemTotal}}"], timeout=20)
    if code != 0:
        checks.append(Check("docker-daemon", sev, "daemon not reachable - start Docker Desktop"))
        return checks
    server, _, mem = out.partition(" ")
    checks.append(Check("docker-daemon", PASS, f"server {server}"))
    try:
        gib = int(mem) / (1 << 30)
        status = PASS if gib >= MIN_DOCKER_MEM_GIB else sev
        checks.append(Check("docker-memory", status, f"{gib:.1f} GiB (Airflow needs >= 4, 8 rec.)"))
    except ValueError:
        checks.append(Check("docker-memory", WARN, "could not read Docker memory"))
    code, out = run(["docker", "compose", "version", "--short"])
    checks.append(
        Check("docker-compose", PASS, f"v{out}")
        if code == 0
        else Check("docker-compose", sev, "Compose v2 plugin not available")
    )
    return checks


def check_env_groups(env: dict[str, str], required: bool) -> list[Check]:
    checks = []
    for group, spec in ENV_GROUPS.items():
        ok, detail = evaluate_env_group(env, spec)
        checks.append(Check(f"env-{group}", PASS if ok else (FAIL if required else INFO), detail))
    return checks


def check_long_lived_keys(env: dict[str, str]) -> Check:
    present = [k for k in LONG_LIVED_KEY_VARS if env.get(k)]
    if present:
        return Check(
            "aws-keys",
            WARN,
            "long-lived key variables set: "
            + ", ".join(present)
            + " - prefer AWS_PROFILE (SSO / assumed role)",
        )
    return Check("aws-keys", PASS, "no long-lived AWS key variables set")


def check_aws_cli(required: bool) -> Check:
    code, out = run(["aws", "--version"])
    m = re.search(r"aws-cli/(\d+)\.(\d+)\.(\d+)", out)
    if code != 0 or not m:
        return Check(
            "aws-cli", FAIL if required else WARN, "AWS CLI v2 not found (needed for aws-apply)"
        )
    version = tuple(int(x) for x in m.groups())
    ok = version[:2] >= MIN_AWS_CLI
    return Check("aws-cli", PASS if ok else FAIL, f"aws-cli {'.'.join(map(str, version))}")


def integration_checks(root: Path) -> list[Check]:
    """Read-only cloud probes from the core environment (src/ecom_platform)."""
    src = str(root / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    try:
        from ecom_platform import cloud_checks
        from ecom_platform.config import Settings, load_env
    except ImportError as exc:
        return [
            Check("cloud-probes", FAIL, f"core environment missing ({exc.name}); run `make setup`")
        ]
    env = load_env(root / ".env")
    probes = cloud_checks.run(Settings.from_env(env), env.get("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE"))
    return [Check(c.name, c.status, c.detail) for c in probes]


def collect(mode: str, root: Path = REPO_ROOT) -> list[Check]:
    integration = mode == "integration"
    env = effective_env(root / ".env")
    checks = [
        check_uv(),
        check_lock_files(root),
        check_venv("venv-core", root / ".venv", required=True),
        check_venv("venv-spark", root / ".venv-spark", required=False),
        check_java(),
        check_source_snapshot(root),
        check_secret_hygiene(root),
        check_long_lived_keys(env),
        check_aws_cli(required=integration),
    ]
    checks += check_docker(required=integration)
    checks += check_env_groups(env, required=integration)
    if integration:
        checks += integration_checks(root)
        checks.append(
            Check(
                "power-bi",
                INFO,
                "Power BI Desktop runs on Windows only; verified manually in Phase 8 "
                "(docs/SETUP.md)",
            )
        )
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mode", choices=["local", "integration"], default="local")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args(argv)

    checks = collect(args.mode)
    bad = {FAIL, BLOCKED} if args.mode == "integration" else {FAIL}
    failed = [c for c in checks if c.status in bad]
    if args.json:
        payload = {"mode": args.mode, "ok": not failed, "checks": [asdict(c) for c in checks]}
        print(json.dumps(payload, indent=2))
    else:
        scope = (
            "read-only cloud probes included"
            if args.mode == "integration"
            else "local checks only; no cloud calls are made"
        )
        print(f"doctor ({args.mode} mode) - {scope}\n")
        for c in checks:
            print(f"  [{c.status}] {c.name:<16} {c.detail}")
        print(f"\n{'OK' if not failed else f'{len(failed)} required check(s) failed or blocked'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
