"""Headline KPIs, unit economics and target tracking.

Ported from legacy ``build_headline_metrics``, ``_build_unit_economics`` and
``_build_target_tracking``. Values are now numbers with stable IDs (legacy
returned preformatted strings like ``"1.23M"`` that nothing could compute on);
formatting is the presentation layer's job.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

import pandas as pd

from .models import Aggregation, Kpi, MetricKind, SemanticModel, TargetResult, TargetStatus
from .semantics import metric_kind

ON_TARGET_TOLERANCE_PCT = 1.0
_ROW_ALIASES = frozenset({"rows", "row_count", "records", "record_count"})


def _total(frame: pd.DataFrame, column: str) -> float:
    return float(pd.to_numeric(frame[column], errors="coerce").sum())


def headline_kpis(frame: pd.DataFrame, model: SemanticModel) -> tuple[Kpi, ...]:
    kpis = [Kpi(id="kpi.rows", label="Records", value=float(len(frame)), unit="count")]
    for spec in model.metrics:
        currency = spec.kind in (MetricKind.REVENUE, MetricKind.COST, MetricKind.PROFIT)
        if spec.aggregation is Aggregation.SUM:
            kpis.append(
                Kpi(
                    id=f"kpi.total.{spec.column}",
                    label=f"Total {spec.display}",
                    value=round(_total(frame, spec.column), 4),
                    unit="currency" if currency else "number",
                )
            )
        else:
            kpis.append(
                Kpi(
                    id=f"kpi.avg.{spec.column}",
                    label=f"Average {spec.display}",
                    value=round(float(frame[spec.column].mean()), 4),
                )
            )

    revenue, cost = model.metric(MetricKind.REVENUE), model.metric(MetricKind.COST)
    if revenue and cost and revenue.aggregation is Aggregation.SUM:
        total_revenue = _total(frame, revenue.column)
        if total_revenue:
            margin = (total_revenue - _total(frame, cost.column)) / total_revenue * 100
            kpis.append(
                Kpi(id="kpi.gross_margin_pct", label="Gross margin", value=round(margin, 4), unit="percent")
            )
    if model.entity_column:
        kpis.append(
            Kpi(
                id="kpi.entities",
                label=f"Distinct {model.entity_column}",
                value=float(frame[model.entity_column].nunique()),
                unit="count",
            )
        )
    return tuple(kpis)


def unit_economics(frame: pd.DataFrame, model: SemanticModel) -> tuple[Kpi, ...]:
    rows = max(len(frame), 1)
    revenue = model.metric(MetricKind.REVENUE)
    cost = model.metric(MetricKind.COST)
    profit = model.metric(MetricKind.PROFIT)
    volume = model.metric(MetricKind.VOLUME)
    out: list[Kpi] = []

    def add(kid: str, label: str, value: float, unit: Literal["currency", "percent"] = "currency") -> None:
        out.append(Kpi(id=f"unit.{kid}", label=label, value=round(value, 4), unit=unit))

    total_revenue = _total(frame, revenue.column) if revenue else 0.0
    total_cost = _total(frame, cost.column) if cost else 0.0
    if revenue:
        add("revenue_per_record", "Revenue per record", total_revenue / rows)
    if cost:
        add("cost_per_record", "Cost per record", total_cost / rows)
    if profit:
        add("profit_per_record", "Profit per record", _total(frame, profit.column) / rows)
    elif revenue and cost:
        add("gross_profit_per_record", "Gross profit per record", (total_revenue - total_cost) / rows)
    if volume and (units := _total(frame, volume.column)) > 0:
        if revenue:
            add("revenue_per_unit", "Revenue per unit", total_revenue / units)
        if cost:
            add("cost_per_unit", "Cost per unit", total_cost / units)
    if revenue and cost and total_revenue > 0:
        add("gross_margin_pct", "Gross margin", (total_revenue - total_cost) / total_revenue * 100, "percent")
    return tuple(out)


def _resolve_target_column(frame: pd.DataFrame, model: SemanticModel, name: str) -> str | None:
    wanted = name.strip().lower()
    columns = {m.column.lower(): m.column for m in model.metrics}
    if wanted in columns:
        return columns[wanted]
    try:
        spec = model.metric(MetricKind(wanted))
    except ValueError:
        spec = None
    if spec is None and (kind := metric_kind(wanted)) is not MetricKind.OTHER:
        spec = model.metric(kind)
    if spec:
        return spec.column
    return next((c for low, c in columns.items() if wanted in low or low in wanted), None)


def track_targets(
    frame: pd.DataFrame, model: SemanticModel, targets: Mapping[str, float] | None
) -> tuple[TargetResult, ...]:
    if not targets:
        return ()
    results: list[TargetResult] = []
    for name, raw_target in targets.items():
        try:
            target = float(raw_target)
        except (TypeError, ValueError):
            continue
        if name.strip().lower() in _ROW_ALIASES:
            column, actual = "row_count", float(len(frame))
        else:
            resolved = _resolve_target_column(frame, model, name)
            if resolved is None:
                continue
            column, actual = resolved, _total(frame, resolved)

        variance = actual - target
        variance_pct = variance / abs(target) * 100 if target else None
        if variance_pct is not None and abs(variance_pct) <= ON_TARGET_TOLERANCE_PCT:
            status = TargetStatus.ON_TARGET
        else:
            status = TargetStatus.ABOVE if variance > 0 else TargetStatus.BELOW
        results.append(
            TargetResult(
                target_name=name,
                metric=column,
                actual=round(actual, 4),
                target=round(target, 4),
                variance=round(variance, 4),
                variance_pct=round(variance_pct, 4) if variance_pct is not None else None,
                status=status,
            )
        )
    return tuple(results)
