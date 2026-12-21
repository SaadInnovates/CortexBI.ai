"""Read-only SQL over one dataset, for model-written queries.

Two independent layers, so a gap in one is covered by the other:

1. **Static validation** (sqlglot): exactly one statement, and it must be a
   query (SELECT / set operation / CTE). Every table reference must be the
   dataset view ``data`` or a CTE defined in the query: no schemas, file
   paths or table functions such as ``read_csv('/etc/passwd')``. Functions
   that touch files, the network, settings or the environment are denied.
2. **Sandboxed execution** (DuckDB): the data is copied into an in-memory
   table, then external access is disabled and the configuration locked, so
   even a query that slipped past validation cannot read files, attach
   databases or change settings. Queries have a timeout and a row cap.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

TABLE = "data"
MAX_ROWS = 1000
TIMEOUT_SECONDS = 10.0
_DENIED_FUNCTION = re.compile(
    r"read|scan|glob|getenv|setting|system|load|install|attach|copy|export|import|pragma|query|"
    r"^sql|duckdb_|file|http|sniff|secret|checkpoint|vacuum|sleep",
    re.IGNORECASE,
)


class UnsafeSQLError(ValueError):
    """The query is not allowed; the message is safe to show to the model and the user."""


def validate(sql: str) -> str:
    """Return a normalised, single read-only query over ``data`` or raise :class:`UnsafeSQLError`."""
    text = sql.strip().rstrip(";").strip()
    if not text:
        raise UnsafeSQLError("Empty query")
    try:
        statements = [s for s in sqlglot.parse(text, read="duckdb") if s is not None]
    except ParseError as error:
        raise UnsafeSQLError(f"Could not parse SQL: {str(error).splitlines()[0]}") from error
    if len(statements) != 1:
        raise UnsafeSQLError("Exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise UnsafeSQLError(f"Only SELECT queries are allowed (got {tree.key.upper()})")

    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise UnsafeSQLError("Table functions are not allowed; query the `data` table")
        if table.args.get("db") or table.args.get("catalog"):
            raise UnsafeSQLError("Schema-qualified tables are not allowed; query the `data` table")
        if table.name.lower() not in {TABLE, *ctes}:
            raise UnsafeSQLError(f"Unknown table {table.name!r}; the only table is `data`")

    for function in tree.find_all(exp.Func):
        name = function.name if isinstance(function, exp.Anonymous) else function.sql_name()
        if _DENIED_FUNCTION.search(name or ""):
            raise UnsafeSQLError(f"Function {name!r} is not allowed")
    return tree.sql(dialect="duckdb")


@dataclass(frozen=True, slots=True)
class QueryResult:
    sql: str
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool

    def records(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row, strict=True)) for row in self.rows]


class Sandbox:
    """One locked-down DuckDB connection holding a single dataset as ``data``."""

    def __init__(self, con: duckdb.DuckDBPyConnection) -> None:
        self._con = con
        self._lock = threading.Lock()  # a connection is not safe for concurrent use

    @classmethod
    def from_parquet(cls, path: Path) -> Sandbox:
        con = duckdb.connect()
        con.execute(f"CREATE TABLE {TABLE} AS SELECT * FROM read_parquet(?)", [str(path)])
        return cls._locked(con)

    @classmethod
    def from_frame(cls, frame: pd.DataFrame) -> Sandbox:
        con = duckdb.connect()
        con.register("_source", frame)
        con.execute(f"CREATE TABLE {TABLE} AS SELECT * FROM _source")
        con.unregister("_source")
        return cls._locked(con)

    @classmethod
    def _locked(cls, con: duckdb.DuckDBPyConnection) -> Sandbox:
        con.execute("SET enable_external_access = false")
        con.execute("SET autoinstall_known_extensions = false")
        con.execute("SET autoload_known_extensions = false")
        con.execute("SET lock_configuration = true")
        return cls(con)

    def schema(self) -> list[tuple[str, str]]:
        with self._lock:
            rows = self._con.execute(f"DESCRIBE {TABLE}").fetchall()
        return [(str(r[0]), str(r[1])) for r in rows]

    def run(self, sql: str, *, max_rows: int = MAX_ROWS, timeout: float = TIMEOUT_SECONDS) -> QueryResult:
        query = validate(sql)
        wrapped = f"SELECT * FROM ({query}) AS q LIMIT {max_rows + 1}"
        with self._lock:
            timer = threading.Timer(timeout, self._con.interrupt)
            timer.start()
            try:
                cursor = self._con.execute(wrapped)
                columns = tuple(str(d[0]) for d in cursor.description or ())
                rows = cursor.fetchall()
            except duckdb.InterruptException as error:
                raise UnsafeSQLError(f"Query exceeded the {timeout:.0f}s time limit") from error
            except duckdb.Error as error:
                raise UnsafeSQLError(f"Query failed: {str(error).splitlines()[0]}") from error
            finally:
                timer.cancel()
        return QueryResult(query, columns, tuple(rows[:max_rows]), truncated=len(rows) > max_rows)

    def close(self) -> None:
        self._con.close()
