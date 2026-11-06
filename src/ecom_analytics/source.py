"""Read-only access to the immutable source snapshot.

Nothing in this module writes files. The snapshot is identified by a
line-ending-normalised SHA-256 (docs/PROJECT_CONTRACT.md §3.1) and each data
row receives a deterministic line key tied to that version and row position.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_RELPATH = "data/processed/superstore_cleaned.csv"
SNAPSHOT_PATH = REPO_ROOT / SNAPSHOT_RELPATH
SNAPSHOT_SHA256 = "5957bb1427e3d9ba5ba044668091b2ddf61ff1aac4d0f5b4317b9efbfd8e8751"

# Exact fixed-point scale for money: the snapshot has <= 5 decimals in profit and
# shipping_cost and 0 in sales (profiled 2026-11-07). Discount has <= 3 decimals.
MONEY_SCALE = 5
DISCOUNT_SCALE = 3

REQUIRED_COLUMNS = (
    "order_id",
    "order_date",
    "ship_date",
    "ship_mode",
    "order_priority",
    "customer_id",
    "customer_name",
    "segment",
    "market",
    "region",
    "country",
    "state",
    "city",
    "product_id",
    "product_name",
    "category",
    "sub_category",
    "sales",
    "quantity",
    "discount",
    "profit",
    "shipping_cost",
)

_DECIMAL_RE = re.compile(r"^-?\d+(\.\d+)?$")


class SourceError(ValueError):
    """The source file is not the expected version or violates its schema."""


@dataclass(frozen=True)
class SourceInfo:
    path: str
    sha256: str
    rows: int

    @property
    def version(self) -> str:
        """Short source-version id embedded in every line key."""
        return self.sha256[:12]


def normalised_sha256(path: Path | str) -> str:
    """SHA-256 after CRLF->LF normalisation (same algorithm as scripts/doctor.py)."""
    digest = hashlib.sha256()
    pending_cr = False
    with Path(path).open("rb") as fh:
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


def to_scaled_int(values: pd.Series, scale: int, column: str = "value") -> pd.Series:
    """Parse decimal strings exactly into int64 units of 10**-scale.

    Raises SourceError on non-decimal text (e.g. 'inf', '1e-3', '') or when a
    value has more decimals than `scale` - precision is never silently dropped.
    """
    s = values.astype(str).str.strip()
    bad = ~s.str.fullmatch(_DECIMAL_RE)
    if bad.any():
        raise SourceError(f"{column}: {int(bad.sum())} non-decimal values, e.g. {s[bad].iloc[0]!r}")
    negative = s.str.startswith("-")
    body = s.str.lstrip("-")
    parts = body.str.split(".", n=1, expand=True)
    whole = parts[0]
    frac = parts[1].fillna("") if parts.shape[1] > 1 else pd.Series("", index=s.index)
    too_precise = frac.str.len() > scale
    if too_precise.any():
        raise SourceError(
            f"{column}: {int(too_precise.sum())} values exceed {scale} decimals, "
            f"e.g. {s[too_precise].iloc[0]!r}"
        )
    units = whole.astype(np.int64) * (10**scale) + frac.str.ljust(scale, "0").replace(
        "", "0"
    ).astype(np.int64)
    return units.where(~negative, -units).astype(np.int64)


def read_source(
    path: Path | str, expected_sha256: str | None = None
) -> tuple[pd.DataFrame, SourceInfo]:
    """Read a source CSV as text, verifying its checksum when one is expected."""
    path = Path(path)
    sha = normalised_sha256(path)
    if expected_sha256 is not None and sha != expected_sha256:
        raise SourceError(
            f"{path.name}: sha256 {sha[:12]}... does not match expected "
            f"{expected_sha256[:12]}... - refusing to analyse a different dataset version"
        )
    raw = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
    missing = [c for c in REQUIRED_COLUMNS if c not in raw.columns]
    if missing:
        raise SourceError(f"{path.name}: missing required columns {missing}")
    return raw, SourceInfo(path=str(path), sha256=sha, rows=len(raw))


def build_lines(raw: pd.DataFrame, info: SourceInfo) -> pd.DataFrame:
    """Typed order-line table (one row per source data row; nothing dropped)."""
    from .metrics import discount_band  # local import avoids a cycle

    n = len(raw)
    line_number = np.arange(1, n + 1)
    out = pd.DataFrame(index=raw.index)
    out["line_number"] = line_number
    out["line_key"] = [f"{info.version}:{i:06d}" for i in line_number]
    for col in REQUIRED_COLUMNS:
        if col not in {
            "order_date",
            "ship_date",
            "sales",
            "quantity",
            "discount",
            "profit",
            "shipping_cost",
        }:
            out[col] = raw[col]
    out["order_date"] = pd.to_datetime(raw["order_date"], format="%Y-%m-%d")
    out["ship_date"] = pd.to_datetime(raw["ship_date"], format="%Y-%m-%d")
    out["quantity"] = raw["quantity"].astype(np.int64)
    out["sales_e5"] = to_scaled_int(raw["sales"], MONEY_SCALE, "sales")
    out["profit_e5"] = to_scaled_int(raw["profit"], MONEY_SCALE, "profit")
    out["shipping_cost_e5"] = to_scaled_int(raw["shipping_cost"], MONEY_SCALE, "shipping_cost")
    out["discount_permille"] = to_scaled_int(raw["discount"], DISCOUNT_SCALE, "discount")
    # Float views for exploration and charts. Reported totals use the *_e5 columns.
    out["sales"] = out["sales_e5"] / 10**MONEY_SCALE
    out["profit"] = out["profit_e5"] / 10**MONEY_SCALE
    out["shipping_cost"] = out["shipping_cost_e5"] / 10**MONEY_SCALE
    out["discount"] = out["discount_permille"] / 10**DISCOUNT_SCALE
    out["discount_band"] = discount_band(out["discount_permille"])
    out["is_loss_line"] = out["profit_e5"] < 0
    # Null (not inf, not 0) when sales is zero - see METRIC_DICTIONARY "zero handling".
    out["line_margin"] = out["profit"] / out["sales"].where(out["sales_e5"] != 0)
    out["order_key"] = out["order_id"] + "|" + out["customer_id"] + "|" + raw["order_date"]
    out["days_to_ship"] = (out["ship_date"] - out["order_date"]).dt.days.astype(np.int64)
    out["order_year"] = out["order_date"].dt.year.astype(np.int64)
    out["year_month"] = out["order_date"].dt.strftime("%Y-%m")
    out.attrs["source"] = info
    return out


def load_lines(path: Path | str, expected_sha256: str | None = None) -> pd.DataFrame:
    raw, info = read_source(path, expected_sha256)
    return build_lines(raw, info)


def load_snapshot(path: Path | str = SNAPSHOT_PATH, verify: bool = True) -> pd.DataFrame:
    """Load the contract snapshot; fails if it is not the fingerprinted version."""
    return load_lines(path, SNAPSHOT_SHA256 if verify else None)


def duplicate_line_keys(lines: pd.DataFrame) -> int:
    """Lines whose key repeats: the same source row loaded more than once.

    This is a *load* defect (e.g. a file appended twice). It is distinct from
    repeated business values, which are counted by `repeated_business_records`.
    """
    return int(lines["line_key"].duplicated().sum())


def repeated_business_records(raw: pd.DataFrame) -> int:
    """Rows whose every source value equals an earlier row's values.

    These are kept: without a source row id we cannot tell a true duplicate
    from two identical purchases (contract DH-02).
    """
    return int(raw.duplicated().sum())
