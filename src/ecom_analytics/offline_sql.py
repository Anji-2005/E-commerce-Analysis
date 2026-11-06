"""Run sql/business_queries.sql OFFLINE on DuckDB against a CSV file.

Scope (docs/PROJECT_CONTRACT.md §2, §6): DuckDB is used solely for offline
SQL/fixture checks. Results from this module are never Snowflake evidence.
The CSV is read with every column as VARCHAR so all typing happens in the
SQL under test, exactly as written for Snowflake.
"""

from __future__ import annotations

import re
from pathlib import Path

import duckdb
import pandas as pd

from .source import REPO_ROOT

QUERIES_PATH = REPO_ROOT / "sql" / "business_queries.sql"
_NAME_RE = re.compile(r"^--\s*name:\s*([a-z0-9_]+)\s*$", re.MULTILINE)


def parse_named_statements(text: str) -> dict[str, str]:
    """Split a SQL file into {name: statement} using '-- name: <id>' markers."""
    marks = list(_NAME_RE.finditer(text))
    if not marks:
        raise ValueError("no '-- name:' markers found")
    out: dict[str, str] = {}
    for i, mk in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = text[mk.end() : end].strip()
        # Drop trailing comment-only lines (the next block's banner) and the final ';'.
        body = body.rstrip().rstrip(";").strip()
        if mk.group(1) in out:
            raise ValueError(f"duplicate statement name {mk.group(1)!r}")
        out[mk.group(1)] = body
    return out


class OfflineSql:
    """In-memory DuckDB session with the snapshot (or a fixture) as superstore_cleaned."""

    def __init__(self, csv_path: Path | str, queries_path: Path | str = QUERIES_PATH):
        self.statements = parse_named_statements(Path(queries_path).read_text(encoding="utf-8"))
        self.con = duckdb.connect(database=":memory:")
        # read_csv opens the file read-only; nothing is written back.
        self.con.execute(
            "CREATE TABLE superstore_cleaned AS "
            "SELECT * FROM read_csv(?, header = true, all_varchar = true)",
            [str(csv_path)],
        )
        for name, sql in self.statements.items():
            if name.startswith("view_"):
                self.con.execute(sql)

    def query(self, name: str) -> pd.DataFrame:
        if name.startswith("view_"):
            raise ValueError("views are created at start-up; query them by name instead")
        return self.con.execute(self.statements[name]).df()

    def query_names(self) -> list[str]:
        return [n for n in self.statements if not n.startswith("view_")]

    def close(self) -> None:
        self.con.close()
