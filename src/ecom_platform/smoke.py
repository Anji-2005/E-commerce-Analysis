"""Real S3 -> Snowflake smoke test using an entirely generated fixture.

No row of the Superstore dataset is used: upload of the actual dataset is on hold
until its permitted use is clarified (DATA_AUDIT §2.2).

Flow: upload fixture to s3://<bucket>/smoke/<run_id>/ -> LIST and SELECT it through
the Snowflake external stage -> COPY INTO a TEMPORARY table -> verify rows, sum and
content hash -> drop the table and permanently delete the S3 object version.
Cleanup runs even when a step fails. The result (identifiers, no secrets) is
written to docs/evidence/integration/.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from .config import REPO_ROOT, SF, SMOKE_PREFIX, Settings
from .redaction import get_logger, redact

LOG = get_logger("ecom_platform.smoke")
EVIDENCE_DIR = REPO_ROOT / "docs" / "evidence" / "integration"
COLUMNS = ("fixture_id", "label", "amount", "event_date", "is_synthetic")
# Run ids are generated here and are the only variable part of the SQL below.
RUN_ID_RE = re.compile(r"^\d{8}t\d{6}z-[0-9a-f]{6}$")


def new_run_id(now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return now.strftime("%Y%m%dt%H%M%Sz") + "-" + secrets.token_hex(3)


def make_fixture(n: int = 5) -> tuple[bytes, dict]:
    """Deterministic generated rows (not derived from any real data)."""
    rows = [
        (i, f"generated-row-{i}", f"{Decimal(i) * Decimal('1.25'):.2f}", f"2000-01-{i:02d}", "true")
        for i in range(1, n + 1)
    ]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    w.writerows(rows)
    data = buf.getvalue().encode()
    expected = {
        "rows": n,
        "amount_sum": f"{sum(Decimal(r[2]) for r in rows):.2f}",
        "content_sha256": canonical_hash([(r[0], r[1], r[2], r[3], True) for r in rows]),
        "file_sha256": hashlib.sha256(data).hexdigest(),
    }
    return data, expected


def canonical_hash(rows) -> str:
    """Order-independent hash of (id, label, amount, date, flag) tuples, typed loosely."""
    norm = sorted(
        f"{int(r[0])}|{r[1]}|{Decimal(str(r[2])):.2f}|{str(r[3])[:10]}|{str(r[4]).lower()}"
        for r in rows
    )
    return hashlib.sha256("\n".join(norm).encode()).hexdigest()


def run_smoke(
    s: Settings,
    session_factory: Callable[[], object],
    connect: Callable[[], object],
    run_id: str | None = None,
    write_evidence: bool = True,
) -> dict:
    run_id = run_id or new_run_id()
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError("run_id must match the generated format")
    # All SQL in this function is built from fixed project identifiers plus the
    # validated run_id, never from user or configuration input (hence noqa: S608).
    key = f"{SMOKE_PREFIX}{run_id}/fixture.csv"
    table = f"{SF['database']}.OPS.SMOKE_{run_id.upper().replace('-', '_')}"
    stage = f"@{SF['database']}.OPS.STG_SMOKE/{run_id}/"
    fmt = f"{SF['database']}.OPS.{SF['file_format_csv']}"
    data, expected = make_fixture()
    result: dict = {
        "check": "s3_to_snowflake_smoke",
        "mode": "INTEGRATION",
        "run_id": run_id,
        "started_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "fixture": "generated (no source-dataset rows)",
        "expected": expected,
        "s3": {"bucket": s.bucket, "key": key, "region": s.aws_region},
        "snowflake": {},
        "steps": {},
        "cleanup": {},
        "passed": False,
    }
    s3 = conn = None
    version_id = None
    try:
        s3 = session_factory().client("s3", region_name=s.aws_region)
        put = s3.put_object(
            Bucket=s.bucket, Key=key, Body=data, ContentType="text/csv", ChecksumAlgorithm="SHA256"
        )
        version_id = put.get("VersionId")
        result["s3"].update(etag=put.get("ETag", "").strip('"'), version_id=version_id)
        result["steps"]["s3_upload"] = "ok"

        conn = connect()
        cur = conn.cursor()
        qids = result["snowflake"].setdefault("query_ids", {})

        cur.execute(f"LIST {stage}")
        qids["list"] = cur.sfqid
        listed = cur.fetchall()
        result["steps"]["stage_list"] = f"{len(listed)} file(s)"
        if len(listed) != 1:
            raise RuntimeError(f"expected 1 file via stage, saw {len(listed)}")

        cur.execute(
            f"SELECT $1, $2, $3, $4, $5 FROM {stage}fixture.csv (FILE_FORMAT => '{fmt}')"  # noqa: S608
        )
        qids["stage_select"] = cur.sfqid
        via_stage = cur.fetchall()
        result["steps"]["stage_select_rows"] = len(via_stage)

        cur.execute(
            f"CREATE TEMPORARY TABLE {table} (fixture_id INTEGER, label VARCHAR, "
            "amount NUMBER(12, 2), "
            "event_date DATE, is_synthetic BOOLEAN)"
        )
        cur.execute(
            f"COPY INTO {table} FROM {stage} FILES = ('fixture.csv') "
            f"FILE_FORMAT = (FORMAT_NAME = '{fmt}') ON_ERROR = ABORT_STATEMENT"
        )
        qids["copy"] = cur.sfqid
        copy_rows = cur.fetchall()
        loaded = sum(int(r[3]) for r in copy_rows) if copy_rows and len(copy_rows[0]) > 3 else None
        result["steps"]["copy_rows_loaded"] = loaded

        cur.execute(
            "SELECT fixture_id, label, amount, event_date, is_synthetic "  # noqa: S608
            f"FROM {table} ORDER BY fixture_id"
        )
        qids["verify"] = cur.sfqid
        got = cur.fetchall()
        observed = {
            "rows": len(got),
            "amount_sum": f"{sum(Decimal(str(r[2])) for r in got):.2f}",
            "content_sha256": canonical_hash(got),
        }
        result["observed"] = observed
        result["passed"] = (
            observed["rows"] == expected["rows"]
            and observed["amount_sum"] == expected["amount_sum"]
            and observed["content_sha256"] == expected["content_sha256"]
            and len(via_stage) == expected["rows"]
            and loaded == expected["rows"]
        )
    except Exception as exc:  # noqa: BLE001
        result["error"] = redact(f"{type(exc).__name__}: {exc}")[:500]
        LOG.error("smoke test failed: %s", result["error"])
    finally:
        if conn is not None:
            try:
                conn.cursor().execute(f"DROP TABLE IF EXISTS {table}")
                result["cleanup"]["snowflake_table"] = "dropped"
            except Exception as exc:  # noqa: BLE001
                result["cleanup"]["snowflake_table"] = redact(str(exc))[:200]
            conn.close()
        if s3 is not None and version_id is not None:
            try:
                s3.delete_object(Bucket=s.bucket, Key=key, VersionId=version_id)
                left = s3.list_object_versions(Bucket=s.bucket, Prefix=f"{SMOKE_PREFIX}{run_id}/")
                remaining = len(left.get("Versions", [])) + len(left.get("DeleteMarkers", []))
                result["cleanup"]["s3_object"] = (
                    "version deleted" if remaining == 0 else f"{remaining} left"
                )
            except Exception as exc:  # noqa: BLE001
                result["cleanup"]["s3_object"] = redact(str(exc))[:200]
        result["finished_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
        clean = (
            result["cleanup"].get("snowflake_table") == "dropped"
            and result["cleanup"].get("s3_object") == "version deleted"
        )
        result["passed"] = bool(result["passed"] and clean)
    if write_evidence:
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        path = EVIDENCE_DIR / f"smoke-{run_id}.json"
        path.write_text(redact(json.dumps(result, indent=2)) + "\n", encoding="utf-8")
        result["evidence_file"] = str(Path(path).relative_to(REPO_ROOT))
    return result
