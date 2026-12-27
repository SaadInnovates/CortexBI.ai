"""Shared, read-only analysis tools: one implementation, three consumers.

* the single chat agent (:mod:`.chat`),
* the multi-agent team, where each specialist gets a subset (:mod:`.team`),
* external agents over MCP (the ``cortexbi-mcp`` package).

:class:`Toolkit` holds the data a tool needs (the SQL sandbox, precomputed
facts, the semantic model) and returns plain JSON-able dicts. :class:`ToolRunner`
adapts it to an LLM tool loop: it validates inputs, emits UI events, records
artifacts and turns errors into tool results the model can recover from.
"""

from __future__ import annotations

import json
import math
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..analytics.models import Fact, SemanticModel
from .llm import ToolCall, ToolResult, ToolSpec
from .sql import Sandbox, UnsafeSQLError

ROWS_TO_MODEL = 100  # e.g. two years of monthly rows for four groups fit whole
ROWS_TO_UI = 200
CHART_ROWS = 500
CHART_SERIES = 5  # the UI's palette has five series colours, assigned in a fixed order
MAX_FINDINGS = 80

EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]
ChartKind = Literal["bar", "line", "area", "pie", "scatter"]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunSQLInput(_Input):
    sql: str = Field(min_length=1, max_length=8000)
    purpose: str = Field(max_length=300)


class FindingsInput(_Input):
    prefix: str = Field(max_length=80)


class ChartInput(_Input):
    kind: ChartKind
    title: str = Field(max_length=120)
    sql: str = Field(min_length=1, max_length=8000)
    x: str
    y: list[str] = Field(min_length=1, max_length=6)
    series: str = Field(default="", max_length=128)


class ToolInputError(ValueError):
    """A tool was called with arguments it cannot use (reported back to the caller)."""


def _closed(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


SPECS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec(
            name="run_sql",
            description=(
                "Run one read-only DuckDB SELECT over the table `data` and get the rows back. "
                "Use it for any number the user asks about. Aggregate in SQL instead of fetching raw rows; "
                f"at most {ROWS_TO_MODEL} rows are shown to you. Compute totals, peaks, lows and rankings in "
                "SQL (SUM, MAX, sort with a LIMIT), never by reading them off a cut-off result."
            ),
            input_schema=_closed(
                {
                    "sql": {"type": "string", "description": "A single SELECT over `data`."},
                    "purpose": {
                        "type": "string",
                        "description": "One short sentence: what this query answers.",
                    },
                }
            ),
        ),
        ToolSpec(
            name="get_findings",
            description=(
                "Look up precomputed findings (trends, forecasts, anomalies, drivers, segments) from the "
                "latest analysis run. Pass a fact ID prefix such as 'trend.', 'forecast.revenue' or "
                "'anomalies', "
                "or '' for all."
            ),
            input_schema=_closed({"prefix": {"type": "string"}}),
        ),
        ToolSpec(
            name="make_chart",
            description=(
                "Render a chart for the user from a SELECT over `data`. x is the category/time column and y "
                "the numeric columns of the query result. When the result has one row per x AND group "
                "(e.g. month and channel), set series to the group column and give one y: each group "
                "becomes its own line or bar set (at most 5 groups). Otherwise series is ''. "
                "Use when a visual helps (trends, comparisons, shares)."
            ),
            input_schema=_closed(
                {
                    "kind": {"type": "string", "enum": ["bar", "line", "area", "pie", "scatter"]},
                    "title": {"type": "string"},
                    "sql": {"type": "string"},
                    "x": {"type": "string"},
                    "y": {"type": "array", "items": {"type": "string"}},
                    "series": {"type": "string"},
                }
            ),
        ),
    )
}


def specs(names: Iterable[str]) -> tuple[ToolSpec, ...]:
    return tuple(SPECS[name] for name in names)


def json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def schema_prompt(sandbox: Sandbox, semantic_model: SemanticModel | None, row_count: int | None) -> str:
    lines = ["Table `data` columns (name: type):"]
    lines += [f"- {name}: {kind}" for name, kind in sandbox.schema()]
    if row_count is not None:
        lines.append(f"Rows: {row_count}")
    if semantic_model is not None:
        metrics = ", ".join(f"{m.column} ({m.aggregation.value})" for m in semantic_model.metrics)
        lines += [
            "Semantic roles:",
            f"- time column: {semantic_model.time_column or 'none'}",
            f"- entity (customer) column: {semantic_model.entity_column or 'none'}",
            f"- metrics: {metrics or 'none'}",
            f"- dimensions: {', '.join(semantic_model.dimensions) or 'none'}",
        ]
    return "\n".join(lines)


def _short(value: Any) -> str:
    return f"{value:.6g}" if isinstance(value, (int, float)) else str(value)


@dataclass
class Toolkit:
    """The tools themselves. Pure data in, JSON-able dicts out; no LLM or UI concerns."""

    sandbox: Sandbox
    facts: Sequence[Fact] = ()
    semantic_model: SemanticModel | None = None
    row_count: int | None = None

    def describe(self) -> dict[str, Any]:
        model = self.semantic_model
        return {
            "table": "data",
            "columns": [{"name": n, "type": t} for n, t in self.sandbox.schema()],
            "row_count": self.row_count,
            "time_column": model.time_column if model else None,
            "entity_column": model.entity_column if model else None,
            "metrics": [{"column": m.column, "aggregation": m.aggregation.value} for m in model.metrics]
            if model
            else [],
            "dimensions": list(model.dimensions) if model else [],
            "findings_available": len(self.facts),
        }

    def schema_prompt(self) -> str:
        return schema_prompt(self.sandbox, self.semantic_model, self.row_count)

    def run_sql(self, sql: str, purpose: str = "", *, max_rows: int = 1000) -> dict[str, Any]:
        """Raises UnsafeSQLError for anything but a single read-only SELECT over `data`."""
        result = self.sandbox.run(sql, max_rows=max_rows)
        rows = [{k: json_value(v) for k, v in r.items()} for r in result.records()]
        return {
            "sql": result.sql,
            "purpose": purpose,
            "columns": list(result.columns),
            "rows": rows,
            "row_count": len(rows),
            "truncated": result.truncated,
        }

    def get_findings(self, prefix: str = "") -> list[dict[str, Any]]:
        matched = [f for f in self.facts if f.id.startswith(prefix)][:MAX_FINDINGS]
        return [{"id": f.id, "label": f.label, "value": json_value(f.value)} for f in matched]

    def make_chart(
        self,
        kind: ChartKind,
        title: str,
        sql: str,
        x: str,
        y: Sequence[str],
        *,
        series: str = "",
        check_rows: bool = True,
    ) -> dict[str, Any]:
        """A chart spec; with ``series`` the rows are pivoted to one column per group.

        ``check_rows`` refuses several rows per x (drawn as one zigzag line); refreshing a chart
        saved before that check existed turns it off.
        """
        result = self.sandbox.run(sql, max_rows=CHART_ROWS)
        missing = [c for c in (x, *y, *([series] if series else [])) if c not in result.columns]
        if missing:
            raise ToolInputError(f"Columns {missing} are not in the query result {list(result.columns)}")
        rows = [{k: json_value(v) for k, v in r.items()} for r in result.records()]
        if series:
            columns, rows = _pivot(rows, x, y, series)
        else:
            columns = list(y)
            if check_rows and kind in ("line", "area", "bar"):
                _require_one_row_per_x(rows, x)
        spec = {"kind": kind, "title": title, "x": x, "y": columns, "sql": result.sql, "data": rows}
        if series:
            spec |= {"series": series, "metric": y[0]}  # how to pivot again when the chart is refreshed
        return spec


def _cut_off_note(shown: int, total: str) -> str:
    """Said loudly: a partial result read as the whole one gives wrong peaks and totals."""
    return (
        f"\n\nONLY THE FIRST {shown} OF {total} ROWS ARE SHOWN; the rest are hidden from you. Do not state "
        "totals, averages, peaks, lows, rankings or 'latest' values from these rows: run another query "
        "that computes them (SUM, MAX, ORDER BY ... LIMIT) or narrows the result."
    )


def _require_one_row_per_x(rows: list[dict[str, Any]], x: str) -> None:
    """Several rows for one x would be drawn as a single zigzag line through every group."""
    seen: set[str] = set()
    for row in rows:
        key = str(row[x])
        if key in seen:
            raise ToolInputError(
                f"x value {key!r} appears in more than one row, so the groups would be drawn as one line. "
                "Set series to the column that tells the rows apart (one line per group), or aggregate "
                "to one row per x."
            )
        seen.add(key)


def _pivot(
    rows: list[dict[str, Any]], x: str, y: Sequence[str], series: str
) -> tuple[list[str], list[dict[str, Any]]]:
    """Long rows (x, group, value) to one row per x with a column per group, largest group first."""
    if len(y) != 1:
        raise ToolInputError("With series set, give exactly one y column (the value to plot per group).")
    metric = y[0]
    totals: dict[str, float] = {}
    for row in rows:
        value = row[metric]
        group = str(row[series])
        totals[group] = totals.get(group, 0.0) + (
            abs(float(value)) if isinstance(value, int | float) else 0.0
        )
    if len(totals) > CHART_SERIES:
        raise ToolInputError(
            f"series {series!r} has {len(totals)} groups; a chart shows at most {CHART_SERIES}. "
            "Filter to the largest groups or group them more coarsely in the SQL."
        )
    groups = sorted(totals, key=lambda g: -totals[g])
    pivoted: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row[x])
        target = pivoted.setdefault(key, {x: row[x], **dict.fromkeys(groups)})
        group = str(row[series])
        if target[group] is not None:
            raise ToolInputError(
                f"x value {key!r} has more than one row for {series} {group!r}; aggregate to one row per x "
                "and group."
            )
        target[group] = row[metric]
    return groups, list(pivoted.values())


@dataclass
class Artifacts:
    queries: list[dict[str, Any]] = field(default_factory=list)
    charts: list[dict[str, Any]] = field(default_factory=list)

    def extend(self, other: Artifacts) -> None:
        self.queries.extend(other.queries)
        self.charts.extend(other.charts)


@dataclass
class ToolRunner:
    """Runs model tool calls against a :class:`Toolkit`, limited to ``allowed`` tools."""

    toolkit: Toolkit
    allowed: frozenset[str]
    emit: EventSink
    artifacts: Artifacts = field(default_factory=Artifacts)

    @property
    def specs(self) -> tuple[ToolSpec, ...]:
        return specs(name for name in SPECS if name in self.allowed)

    async def __call__(self, call: ToolCall) -> ToolResult:
        if call.name not in self.allowed:
            return ToolResult(call.id, f"Tool {call.name!r} is not available to you", is_error=True)
        try:
            if call.name == "run_sql":
                return await self._run_sql(call, RunSQLInput.model_validate(call.input))
            if call.name == "get_findings":
                return self._findings(call, FindingsInput.model_validate(call.input))
            return await self._chart(call, ChartInput.model_validate(call.input))
        except ValidationError as error:
            # Covers truncated or mistyped inputs from streamed tool calls too.
            return ToolResult(call.id, f"Invalid input: {error.errors()[0]['msg']}", is_error=True)
        except (UnsafeSQLError, ToolInputError) as error:
            await self.emit("tool_error", {"tool": call.name, "message": str(error)})
            return ToolResult(call.id, str(error), is_error=True)

    async def _run_sql(self, call: ToolCall, args: RunSQLInput) -> ToolResult:
        await self.emit("sql", {"sql": args.sql, "purpose": args.purpose})
        query = self.toolkit.run_sql(args.sql, args.purpose)
        shown = query["rows"][:ROWS_TO_MODEL]
        query["rows"] = query["rows"][:ROWS_TO_UI]
        self.artifacts.queries.append(query)
        await self.emit("result", query)
        rows = json.dumps({"columns": query["columns"], "rows": shown})
        if len(shown) < query["row_count"] or query["truncated"]:
            plus = "+" if query["truncated"] else ""
            return ToolResult(call.id, rows + _cut_off_note(len(shown), f"{query['row_count']}{plus}"))
        return ToolResult(call.id, f"{rows} ({len(shown)} rows)")

    def _findings(self, call: ToolCall, args: FindingsInput) -> ToolResult:
        if not self.toolkit.facts:
            return ToolResult(call.id, "No analysis run has completed for this dataset yet.")
        found = self.toolkit.get_findings(args.prefix)
        if not found:
            return ToolResult(call.id, f"No findings start with {args.prefix!r}.")
        lines = (f"{f['id']} | {f['label']} | {_short(f['value'])}" for f in found)
        return ToolResult(call.id, "\n".join(lines))

    async def _chart(self, call: ToolCall, args: ChartInput) -> ToolResult:
        spec = self.toolkit.make_chart(args.kind, args.title, args.sql, args.x, args.y, series=args.series)
        self.artifacts.charts.append(spec)
        await self.emit("chart", spec)
        return ToolResult(call.id, f"Chart '{args.title}' rendered with {len(spec['data'])} points.")
