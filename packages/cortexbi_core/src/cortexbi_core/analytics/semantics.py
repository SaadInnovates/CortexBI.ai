"""Heuristic semantic-model inference: which columns are time, metrics, dimensions, IDs.

Ported from the legacy ``METRIC_HINTS`` / ``identify_business_columns`` /
``infer_entity_id_column`` with two fixes:

* hints match whole name *tokens*, so ``discount`` is no longer a volume metric
  (legacy substring matching found ``count`` in it);
* identifier-like columns (``order_id``, near-unique strings, sequential
  integers) are excluded from metrics and dimensions instead of being summed,
  correlated or used as concentration dimensions.

The result is a proposal: the API lets users edit it, and Phase 3 adds an
LLM-assisted proposal on top of this deterministic baseline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

import pandas as pd

from .models import (
    Aggregation,
    ColumnProfile,
    ColumnType,
    DataProfile,
    MetricKind,
    MetricSpec,
    SemanticModel,
)

METRIC_HINTS: dict[MetricKind, tuple[str, ...]] = {
    MetricKind.REVENUE: ("revenue", "sales", "amount", "turnover", "gmv", "income", "mrr", "arr"),
    MetricKind.COST: ("cost", "costs", "expense", "expenses", "spend", "cogs", "budget"),
    MetricKind.PROFIT: ("profit", "margin", "earnings"),
    MetricKind.VOLUME: ("units", "quantity", "qty", "orders", "volume", "count"),
}
RATE_TOKENS = frozenset({"rate", "pct", "percent", "ratio", "score", "avg", "average", "price", "mean"})
ENTITY_HINTS = ("customer", "client", "account", "user", "member", "subscriber", "buyer")
TIME_HINTS = ("date", "time", "day", "week", "month", "period", "timestamp", "created", "at")
ID_TOKENS = frozenset({"id", "uuid", "guid", "key", "code", "sku", "zip", "postcode"})

MAX_DIMENSION_CARDINALITY = 50
IDENTIFIER_DISTINCT_RATIO = 0.9


def _tokens(column: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", column.lower()) if t]


def _matches(tokens: list[str], hints: tuple[str, ...]) -> bool:
    return any(
        token == hint or (len(hint) > 3 and token.startswith(hint)) for token in tokens for hint in hints
    )


def metric_kind(column: str) -> MetricKind:
    tokens = _tokens(column)
    for kind, hints in METRIC_HINTS.items():
        if _matches(tokens, hints):
            return kind
    return MetricKind.OTHER


def _looks_like_identifier(column: str, series: pd.Series, col_type: ColumnType, rows: int) -> bool:
    tokens = _tokens(column)
    if tokens and (tokens[-1] in ID_TOKENS or tokens[0] in ID_TOKENS):
        return True
    non_null = series.dropna()
    if rows < 20 or non_null.empty:
        return False
    distinct_ratio = non_null.nunique() / len(non_null)
    if col_type is ColumnType.CATEGORICAL:
        return bool(distinct_ratio >= IDENTIFIER_DISTINCT_RATIO)
    if col_type is ColumnType.NUMERIC and pd.api.types.is_integer_dtype(non_null):
        ordered = non_null.sort_values()
        return bool(distinct_ratio == 1.0 and (ordered.diff().dropna() == 1).all())
    return False


def infer_semantic_model(frame: pd.DataFrame, profile: DataProfile) -> SemanticModel:
    rows = profile.row_count
    by_type: dict[ColumnType, list[str]] = {t: [] for t in ColumnType}
    for col in profile.columns:
        by_type[col.type].append(col.name)

    identifiers = [
        c.name for c in profile.columns if _looks_like_identifier(c.name, frame[c.name], c.type, rows)
    ]

    datetime_cols = by_type[ColumnType.DATETIME]
    time_column = next(
        (c for c in datetime_cols if _matches(_tokens(c), TIME_HINTS)),
        datetime_cols[0] if datetime_cols else None,
    )

    # An entity column names a repeating actor (customer_id), not a grouping of
    # them (customer_segment): it must look like an ID or be too high-cardinality
    # to be a dimension, and must repeat (fewer distinct values than rows).
    entity_column = next(
        (
            c
            for c in by_type[ColumnType.CATEGORICAL]
            if _matches(_tokens(c), ENTITY_HINTS)
            and (ID_TOKENS.intersection(_tokens(c)) or frame[c].nunique() > MAX_DIMENSION_CARDINALITY)
            and frame[c].nunique() < rows
        ),
        None,
    )

    metrics: list[MetricSpec] = []
    for column in by_type[ColumnType.NUMERIC]:
        if column in identifiers:
            continue
        aggregation = Aggregation.MEAN if RATE_TOKENS.intersection(_tokens(column)) else Aggregation.SUM
        metrics.append(MetricSpec(column=column, kind=metric_kind(column), aggregation=aggregation))

    kind_rank = {k: i for i, k in enumerate(METRIC_HINTS)}
    metrics.sort(key=lambda m: kind_rank.get(m.kind, len(kind_rank)))

    dimensions = [
        c.name
        for c in profile.columns
        if c.type in (ColumnType.CATEGORICAL, ColumnType.BOOLEAN)
        and c.name not in identifiers
        and c.name != entity_column
        and 2 <= c.distinct_count <= MAX_DIMENSION_CARDINALITY
    ]

    return SemanticModel(
        time_column=time_column,
        metrics=tuple(metrics),
        dimensions=tuple(dimensions),
        entity_column=entity_column,
        identifier_columns=tuple(c for c in identifiers if c != entity_column),
    )


# --------------------------------------------------------------------------- editing and validation

Role = Literal["time", "metric", "dimension", "entity", "identifier", "ignore"]
MAX_DIMENSION_VALUES = 200  # beyond this, grouping by the column produces an unreadable breakdown
MAX_LABEL_LENGTH = 60


@dataclass(frozen=True, slots=True)
class ColumnRole:
    """One column's role, the shape the editor and the AI modeler work with."""

    column: str
    role: Role
    kind: MetricKind = MetricKind.OTHER
    aggregation: Aggregation = Aggregation.SUM
    label: str | None = None


def roles_from_model(model: SemanticModel, profile: DataProfile) -> list[ColumnRole]:
    """Every profiled column with its role in ``model`` (unassigned columns are ``ignore``)."""
    metrics = {m.column: m for m in model.metrics}
    roles = []
    for col in profile.columns:
        name = col.name
        if name in metrics:
            m = metrics[name]
            roles.append(ColumnRole(name, "metric", m.kind, m.aggregation, m.label))
        elif name == model.time_column:
            roles.append(ColumnRole(name, "time"))
        elif name == model.entity_column:
            roles.append(ColumnRole(name, "entity"))
        elif name in model.dimensions:
            roles.append(ColumnRole(name, "dimension"))
        elif name in model.identifier_columns:
            roles.append(ColumnRole(name, "identifier"))
        else:
            roles.append(ColumnRole(name, "ignore"))
    return roles


def model_from_roles(roles: list[ColumnRole]) -> SemanticModel:
    def first(role: Role) -> str | None:
        return next((r.column for r in roles if r.role == role), None)

    metrics = [
        MetricSpec(column=r.column, kind=r.kind, aggregation=r.aggregation, label=(r.label or None))
        for r in roles
        if r.role == "metric"
    ]
    kind_rank = {k: i for i, k in enumerate(METRIC_HINTS)}
    metrics.sort(key=lambda m: kind_rank.get(m.kind, len(kind_rank)))  # primary metric first
    return SemanticModel(
        time_column=first("time"),
        metrics=tuple(metrics),
        dimensions=tuple(r.column for r in roles if r.role == "dimension"),
        entity_column=first("entity"),
        identifier_columns=tuple(r.column for r in roles if r.role == "identifier"),
    )


def role_problem(role: ColumnRole, column: ColumnProfile) -> str | None:
    """Why ``column`` can't take ``role``, or None if it can."""
    name = column.name
    if role.role == "metric" and column.type is not ColumnType.NUMERIC:
        return f"{name} holds {column.type.value} values, so it can't be a metric (metrics are numbers)"
    if role.role == "time" and column.type is not ColumnType.DATETIME:
        return f"{name} isn't a date column, so it can't be the time column"
    if role.role == "dimension" and column.type is ColumnType.DATETIME:
        return f"{name} is a date; use it as the time column rather than a group"
    if role.role == "dimension" and column.distinct_count > MAX_DIMENSION_VALUES:
        return f"{name} has {column.distinct_count:,} different values, too many to group by"
    if role.label and len(role.label) > MAX_LABEL_LENGTH:
        return f"The label for {name} is longer than {MAX_LABEL_LENGTH} characters"
    return None


def semantic_problems(model: SemanticModel, profile: DataProfile) -> list[str]:
    """Everything wrong with a semantic model for this data, in plain words; empty means valid."""
    columns = {c.name: c for c in profile.columns}
    assigned: dict[str, list[str]] = {}
    for role, names in (
        ("time", [model.time_column] if model.time_column else []),
        ("metric", list(model.metric_columns)),
        ("dimension", list(model.dimensions)),
        ("entity", [model.entity_column] if model.entity_column else []),
        ("identifier", list(model.identifier_columns)),
    ):
        for name in names:
            assigned.setdefault(name, []).append(role)

    problems = [f"There is no column called {name}" for name in assigned if name not in columns]
    problems += [
        f"{name} is used as both {' and '.join(roles)}; give each column one role"
        for name, roles in assigned.items()
        if len(roles) > 1
    ]
    labels = {m.column: m for m in model.metrics}
    for name, roles in assigned.items():
        if name not in columns or len(roles) > 1:
            continue
        spec = labels.get(name)
        candidate = ColumnRole(
            name,
            roles[0],  # type: ignore[arg-type]
            spec.kind if spec else MetricKind.OTHER,
            spec.aggregation if spec else Aggregation.SUM,
            spec.label if spec else None,
        )
        if (problem := role_problem(candidate, columns[name])) is not None:
            problems.append(problem)
    return problems
