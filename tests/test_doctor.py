"""Unit tests for scripts/doctor.py (local mode; no network, no cloud)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("doctor", REPO_ROOT / "scripts" / "doctor.py")
doctor = importlib.util.module_from_spec(_spec)
sys.modules["doctor"] = doctor  # dataclasses resolve annotations via sys.modules
_spec.loader.exec_module(doctor)


# ------------------------------------------------------------ .env parsing ---


def test_parse_dotenv_handles_quotes_export_and_comments():
    text = "\n".join(
        [
            "# comment",
            "",
            "AWS_REGION=eu-west-2",
            "export SNOWFLAKE_ROLE='TRANSFORMER'",
            'SNOWFLAKE_USER="svc user"',
            "ECOM_S3_PREFIX=analytics # trailing comment",
            "EMPTY=",
            "not a valid line",
            "1BAD=x",
        ]
    )
    env = doctor.parse_dotenv(text)
    assert env == {
        "AWS_REGION": "eu-west-2",
        "SNOWFLAKE_ROLE": "TRANSFORMER",
        "SNOWFLAKE_USER": "svc user",
        "ECOM_S3_PREFIX": "analytics",
        "EMPTY": "",
    }


def test_process_environment_overrides_dotenv(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("AWS_REGION=from-file\nECOM_S3_BUCKET=bucket-a\n")
    env = doctor.effective_env(dotenv, environ={"AWS_REGION": "from-env"})
    assert env["AWS_REGION"] == "from-env"
    assert env["ECOM_S3_BUCKET"] == "bucket-a"


def test_missing_dotenv_is_fine(tmp_path):
    assert doctor.effective_env(tmp_path / "nope.env", environ={}) == {}


# ------------------------------------------------------------ env groups ---


def test_env_group_reports_names_never_values():
    canary = "canary-value-123"
    env = {"SNOWFLAKE_ACCOUNT": canary, "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE": canary}
    ok, detail = doctor.evaluate_env_group(env, doctor.ENV_GROUPS["snowflake"])
    assert not ok
    assert "SNOWFLAKE_PRIVATE_KEY_PATH" in detail
    assert canary not in detail


def test_aws_group_requires_a_profile_not_access_keys():
    env = {"AWS_REGION": "eu-west-2", "ECOM_S3_BUCKET": "b", "AWS_ACCESS_KEY_ID": "AKIA..."}
    ok, detail = doctor.evaluate_env_group(env, doctor.ENV_GROUPS["aws"])
    assert not ok and "AWS_PROFILE" in detail
    env["AWS_PROFILE"] = "ecom-pipeline"
    ok, detail = doctor.evaluate_env_group(env, doctor.ENV_GROUPS["aws"])
    assert ok and "NOT verified" in detail


def test_any_of_semantics_still_supported():
    spec = {"all_of": ["A"], "any_of": ["B", "C"]}
    assert doctor.evaluate_env_group({"A": "1", "C": "1"}, spec)[0]
    ok, detail = doctor.evaluate_env_group({"A": "1"}, spec)
    assert not ok and "B | C" in detail


def test_long_lived_keys_are_flagged():
    assert doctor.check_long_lived_keys({"AWS_SECRET_ACCESS_KEY": "x"}).status == doctor.WARN
    assert doctor.check_long_lived_keys({}).status == doctor.PASS


def test_integration_mode_never_prints_secret_values(tmp_path, monkeypatch, capsys):
    # Hermetic: an isolated root with no .env, so no real credentials are ever picked up
    # and no cloud call can happen; the probes must report BLOCKED.
    (tmp_path / "src").symlink_to(REPO_ROOT / "src")
    for name in list(os.environ):
        if name.startswith(("AWS_", "SNOWFLAKE_", "ECOM_")):
            monkeypatch.delenv(name, raising=False)
    canary = "canary-do-not-print-9f8e7d"
    for name in ("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "AWS_SECRET_ACCESS_KEY", "SNOWFLAKE_ACCOUNT"):
        monkeypatch.setenv(name, canary)
    real_collect = doctor.collect
    monkeypatch.setattr(doctor, "collect", lambda mode: real_collect(mode, root=tmp_path))
    code = doctor.main(["--mode", "integration", "--json"])
    out = capsys.readouterr().out
    assert canary not in out
    payload = json.loads(out)
    assert code == 1 and not payload["ok"]
    statuses = {c["name"]: c["status"] for c in payload["checks"]}
    assert statuses["sf-connect"] == "BLOCKED" and statuses["aws-identity"] == "BLOCKED"


# ------------------------------------------------------------ java parsing ---


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ('openjdk version "21.0.11" 2026-04-21 LTS', 21),
        ('openjdk version "17.0.12" 2024-07-16', 17),
        ('java version "1.8.0_392"', 8),
        ('openjdk version "25" 2025-09-16', 25),
        ("garbage", None),
    ],
)
def test_parse_java_major(output, expected):
    assert doctor.parse_java_major(output) == expected


# ------------------------------------------------------- snapshot hashing ---


def test_normalised_sha256_ignores_crlf(tmp_path):
    lf = tmp_path / "lf.csv"
    crlf = tmp_path / "crlf.csv"
    lf.write_bytes(b"a,b\n1,2\n")
    crlf.write_bytes(b"a,b\r\n1,2\r\n")
    expected = hashlib.sha256(b"a,b\n1,2\n").hexdigest()
    assert doctor.normalised_sha256(lf) == expected
    assert doctor.normalised_sha256(crlf) == expected


def test_normalised_sha256_handles_crlf_split_across_chunks(tmp_path, monkeypatch):
    # Force a CR to land exactly at a chunk boundary.
    path = tmp_path / "x.csv"
    data = b"x" * ((1 << 20) - 1) + b"\r\n" + b"tail\r\n"
    path.write_bytes(data)
    expected = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
    assert doctor.normalised_sha256(path) == expected


def test_lone_cr_is_preserved(tmp_path):
    path = tmp_path / "x.txt"
    path.write_bytes(b"a\rb\r")
    assert doctor.normalised_sha256(path) == hashlib.sha256(b"a\rb\r").hexdigest()


def test_repository_source_snapshot_matches_contract():
    """The committed Superstore snapshot is the contract's immutable source."""
    check = doctor.check_source_snapshot(REPO_ROOT)
    assert check.status == doctor.PASS, check.detail


def test_source_snapshot_change_is_reported(tmp_path):
    target = tmp_path / doctor.SOURCE_SNAPSHOT
    target.parent.mkdir(parents=True)
    target.write_text("category,sales\nX,1\n")
    check = doctor.check_source_snapshot(tmp_path)
    assert check.status == doctor.FAIL
    assert "git checkout" in check.detail


# -------------------------------------------------------------- lock files ---


def test_lock_files_exist_and_pin_exact_versions():
    for rel in doctor.LOCK_FILES:
        lines = [
            ln
            for ln in (REPO_ROOT / rel).read_text().splitlines()
            if ln and not ln.startswith((" ", "#"))
        ]
        assert lines, f"{rel} is empty"
        unpinned = [ln for ln in lines if "==" not in ln]
        assert not unpinned, f"{rel} has unpinned entries: {unpinned}"
