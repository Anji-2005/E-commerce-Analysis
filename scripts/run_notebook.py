#!/usr/bin/env python3
"""Execute the analysis notebook start to finish, headlessly, saving outputs in place.

Guarantees checked here (Phase 1 acceptance):
  * the source snapshot is byte-identical before and after execution;
  * every code cell runs, in order, with no error output;
  * cell timing metadata is not recorded, so re-runs produce small diffs.

Usage: python scripts/run_notebook.py [notebook] [--output PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

import nbformat
from nbclient import NotebookClient
from nbclient.exceptions import CellExecutionError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_NOTEBOOK = ROOT / "notebooks" / "ecommerce_analysis.ipynb"
SNAPSHOT = ROOT / "data" / "processed" / "superstore_cleaned.csv"


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("notebook", nargs="?", type=Path, default=DEFAULT_NOTEBOOK)
    p.add_argument("--output", type=Path, help="write executed notebook here (default: in place)")
    p.add_argument("--timeout", type=int, default=600)
    args = p.parse_args(argv)

    before = file_sha256(SNAPSHOT)
    nb = nbformat.read(args.notebook, as_version=4)
    client = NotebookClient(
        nb,
        timeout=args.timeout,
        kernel_name="python3",
        record_timing=False,
        resources={"metadata": {"path": str(args.notebook.parent)}},
    )
    started = time.time()
    failure = None
    try:
        client.execute()
    except CellExecutionError as exc:
        failure = str(exc).splitlines()[0]
    # Checked whether or not execution failed; any other exception propagates.
    if file_sha256(SNAPSHOT) != before:
        print("FATAL: source snapshot changed during notebook execution", file=sys.stderr)
        return 2
    if failure is not None:
        print(f"notebook FAILED: {failure}", file=sys.stderr)
        return 1

    code_cells = [c for c in nb.cells if c.cell_type == "code"]
    errors = [
        i for i, c in enumerate(code_cells) if any(o.output_type == "error" for o in c.outputs)
    ]
    if errors:
        print(f"notebook has error outputs in code cells {errors}", file=sys.stderr)
        return 1
    out = args.output or args.notebook
    nbformat.write(nb, out)
    shown = out.relative_to(ROOT) if out.is_relative_to(ROOT) else out
    print(
        f"notebook OK: {len(code_cells)} code cells executed in {time.time() - started:.1f}s; "
        f"snapshot unchanged (sha256 {before[:12]}...); saved {shown}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
