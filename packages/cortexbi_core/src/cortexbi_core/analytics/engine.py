"""DuckDB execution engine for aggregations.

Aggregations (time buckets, group-bys, period slices) run in DuckDB, which
scans Parquet files directly, so dataset size is no longer bounded by the
legacy 50k-row pandas cap. pandas is used only for ML steps on the frame.

All identifiers are quoted with :func:`quote_ident`; grains and aggregations are
validated enums, and values are always bound as parameters, never interpolated.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import get_args

import duckdb
import pandas as pd

from .models import Aggregation, Grain

VIEW = "data"
_GRAINS: frozenset[str] = frozenset(get_args(Grain))


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _agg_sql(aggregation: Aggregation, column: str | None) -> str:
    if column is None:
        return "COUNT(*)"
    fn = {Aggregation.SUM: "SUM", Aggregation.MEAN: "AVG"}[aggregation]
    return f"{fn}({quote_ident(column)})"


def _grain_sql(grain: Grain) -> str:
    if grain not in _GRAINS:
        raise ValueError(f"Unsupported grain: {grain!r}")
    return f"'{grain}'"


class AnalyticsEngine:
    """A read-only analytical view named ``data`` over a frame or Parquet file."""

    def __init__(self, connection: duckdb.DuckDBPyConnection) -> None:
        self._con = connection

    @classmethod
    def from_frame(cls, frame: pd.DataFrame) -> AnalyticsEngine:
        con = duckdb.connect(":memory:")
        con.register("_source_frame", frame)
        con.execute(f"CREATE VIEW {VIEW} AS SELECT * FROM _source_frame")
        return cls(con)

    @classmethod
    def from_parquet(cls, path: str | Path) -> AnalyticsEngine:
        con = duckdb.connect(":memory:")
        literal = str(path).replace("'", "''")
        con.execute(f"CREATE VIEW {VIEW} AS SELECT * FROM read_parquet('{literal}')")
        return cls(con)

    def query(self, sql: str, params: list[object] | None = None) -> pd.DataFrame:
        return self._con.execute(sql, params or []).df()

    def row_count(self) -> int:
        result = self._con.execute(f"SELECT COUNT(*) FROM {VIEW}").fetchone()
        return int(result[0]) if result else 0

    def date_bounds(self, time_column: str) -> tuple[pd.Timestamp, pd.Timestamp] | None:
        t = quote_ident(time_column)
        row = self._con.execute(f"SELECT MIN({t}), MAX({t}) FROM {VIEW}").fetchone()
        if not row or row[0] is None:
            return None
        return pd.Timestamp(row[0]), pd.Timestamp(row[1])

    def distinct_dates(self, time_column: str) -> pd.Series:
        t = quote_ident(time_column)
        frame = self.query(
            f"SELECT DISTINCT CAST({t} AS DATE) AS d FROM {VIEW} WHERE {t} IS NOT NULL ORDER BY d"
        )
        return pd.to_datetime(frame["d"])

    def time_series(
        self, time_column: str, metric: str | None, aggregation: Aggregation, grain: Grain
    ) -> pd.DataFrame:
        """Columns: ``period`` (bucket start), ``value``."""
        t = quote_ident(time_column)
        return self.query(
            f"""
            SELECT CAST(date_trunc({_grain_sql(grain)}, {t}) AS DATE) AS period,
                   {_agg_sql(aggregation, metric)} AS value
            FROM {VIEW}
            WHERE {t} IS NOT NULL
            GROUP BY 1 ORDER BY 1
            """
        )

    def totals_by(self, dimension: str, metric: str | None, aggregation: Aggregation) -> pd.DataFrame:
        """Columns: ``category``, ``value``; ordered by value descending."""
        d = quote_ident(dimension)
        return self.query(
            f"""
            SELECT CAST({d} AS VARCHAR) AS category, {_agg_sql(aggregation, metric)} AS value
            FROM {VIEW}
            GROUP BY 1 ORDER BY value DESC NULLS LAST, category
            """
        )

    def totals_by_for_periods(
        self,
        *,
        dimension: str,
        metric: str,
        aggregation: Aggregation,
        time_column: str,
        grain: Grain,
        periods: tuple[date, date],
    ) -> pd.DataFrame:
        """Columns: ``category``, ``previous``, ``current`` for two bucket starts."""
        d, t = quote_ident(dimension), quote_ident(time_column)
        agg = _agg_sql(aggregation, metric)
        bucket = f"CAST(date_trunc({_grain_sql(grain)}, {t}) AS DATE)"
        return self.query(
            f"""
            SELECT CAST({d} AS VARCHAR) AS category,
                   COALESCE({agg} FILTER (WHERE {bucket} = ?), 0) AS previous,
                   COALESCE({agg} FILTER (WHERE {bucket} = ?), 0) AS current
            FROM {VIEW}
            WHERE {t} IS NOT NULL AND {bucket} IN (?, ?)
            GROUP BY 1 ORDER BY 1
            """,
            [periods[0], periods[1], periods[0], periods[1]],
        )
