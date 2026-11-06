"""Static checks on the committed analysis notebook, plus an opt-in execution test."""

from __future__ import annotations

import json
import re
import subprocess
import sys

import pytest

from ecom_analytics import CALCULATION_VERSION
from ecom_analytics.source import REPO_ROOT

NOTEBOOK = REPO_ROOT / "notebooks" / "ecommerce_analysis.ipynb"
OWNER_LINE = "df.describe() #.describe() provides summary statistics like count, mean, etc.  "
WRITE_PATTERNS = re.compile(
    r"\.to_(csv|parquet|excel|json|pickle|feather|sql)\(|write_text\(|write_bytes\(|"
    r"open\([^)]*['\"][wa]b?\+?['\"]|savefig\("
)


@pytest.fixture(scope="module")
def nb():
    return json.loads(NOTEBOOK.read_text(encoding="utf-8"))


def code_cells(nb):
    return [c for c in nb["cells"] if c["cell_type"] == "code"]


def test_notebook_never_writes_files(nb):
    offenders = [
        i for i, c in enumerate(code_cells(nb)) if WRITE_PATTERNS.search("".join(c["source"]))
    ]
    assert offenders == [], f"code cells with file writes: {offenders}"


def test_committed_notebook_was_executed_start_to_finish(nb):
    cells = code_cells(nb)
    assert [c["execution_count"] for c in cells] == list(range(1, len(cells) + 1))
    errors = [i for i, c in enumerate(cells) for o in c["outputs"] if o["output_type"] == "error"]
    assert errors == []


def test_saved_outputs_match_current_calculation_version(nb):
    text = "".join(
        "".join(o.get("text", ""))
        for c in code_cells(nb)
        for o in c["outputs"]
        if o["output_type"] == "stream"
    )
    assert f"calculation version {CALCULATION_VERSION}" in text, "re-run `make notebook`"


def test_owner_edit_preserved(nb):
    assert any("".join(c["source"]) == OWNER_LINE for c in code_cells(nb))


def test_prose_is_not_hidden_in_print_statements(nb):
    # Recommendations/insights belong in markdown cells, not print("""...""") blocks.
    for c in code_cells(nb):
        assert 'print("""' not in "".join(c["source"])


def test_no_absolute_paths_in_outputs(nb):
    assert "/Users/" not in json.dumps(nb) and "C:\\\\Users" not in json.dumps(nb)


@pytest.mark.notebook
def test_notebook_executes(tmp_path):
    out = tmp_path / "executed.ipynb"
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "run_notebook.py"), "--output", str(out)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
