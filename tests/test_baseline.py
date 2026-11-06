"""Baseline artifact: reproducible, version-bound, and honest about the original values."""

from __future__ import annotations

import json
import os

import pytest

from ecom_analytics import CALCULATION_VERSION
from ecom_analytics.baseline import BASELINE_PATH, ORIGINAL_REPORTED, build_baseline, money, render
from ecom_analytics.source import (
    SNAPSHOT_PATH,
    SNAPSHOT_SHA256,
    SourceError,
    load_lines,
    load_snapshot,
    normalised_sha256,
)


@pytest.fixture(scope="module")
def committed():
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def test_committed_baseline_reproduces_byte_for_byte():
    assert render(build_baseline()) == BASELINE_PATH.read_text(encoding="utf-8")


def test_baseline_is_bound_to_source_and_calculation_version(committed):
    assert committed["source"]["sha256_lf_normalised"] == SNAPSHOT_SHA256
    assert committed["calculation_version"] == CALCULATION_VERSION


def test_original_values_preserved_verbatim(committed):
    assert committed["original_reported"] == ORIGINAL_REPORTED
    v = committed["original_reported"]["values"]
    assert v["Total Orders"] == "25,035"
    assert v["Average Order Value"] == "$505.01"
    assert v["Loss Order Rate"] == "24.46%"


def test_every_changed_metric_has_a_reason(committed):
    for r in committed["reconciliation_to_original"]:
        assert r["original"] and r["reason"] and r["status"]
    changed = {r["metric"] for r in committed["reconciliation_to_original"]}
    assert {"Total Orders", "Average Order Value", "Loss Order Rate"} <= changed


def test_reference_totals(committed):
    t = committed["totals"]
    assert t["lines"] == 51290
    assert t["sales"] == "12642905.00000"
    assert t["dataset_reported_profit"] == "1467457.29128"
    assert t["distinct_orders"] == 25754
    assert t["distinct_customers"] == 4873
    assert committed["order_header_inconsistencies"] == dict.fromkeys(
        committed["order_header_inconsistencies"], 0
    )


def test_money_formatting():
    assert money(146745729128) == "1467457.29128"
    assert money(-111000) == "-1.11000"
    assert money(0) == "0.00000"


# --------------------------------------------------------- source safety ---


def test_loading_never_modifies_the_snapshot():
    before = (normalised_sha256(SNAPSHOT_PATH), os.stat(SNAPSHOT_PATH).st_mtime_ns)
    load_snapshot()
    build_baseline()
    assert (normalised_sha256(SNAPSHOT_PATH), os.stat(SNAPSHOT_PATH).st_mtime_ns) == before


def test_wrong_dataset_version_is_refused(tmp_path):
    altered = tmp_path / "superstore_cleaned.csv"
    altered.write_bytes(SNAPSHOT_PATH.read_bytes().replace(b"Xerox 225", b"Xerox 226", 1))
    with pytest.raises(SourceError, match="refusing"):
        load_lines(altered, SNAPSHOT_SHA256)


def test_doctor_and_package_agree_on_the_fingerprint():
    import importlib.util
    import sys

    from ecom_analytics.source import REPO_ROOT

    spec = importlib.util.spec_from_file_location("doctor_fp", REPO_ROOT / "scripts" / "doctor.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["doctor_fp"] = mod
    spec.loader.exec_module(mod)
    assert mod.SOURCE_SNAPSHOT_SHA256 == SNAPSHOT_SHA256
