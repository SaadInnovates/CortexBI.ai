"""Proactive alerts: what in a finished analysis deserves someone's attention.

Deterministic rules over :class:`AnalysisResult` (no model calls), so every alert is
reproducible and explainable. Each alert has a ``fingerprint`` naming the thing it is
about (metric and period, dimension...); the API stores one alert per fingerprint per
dataset, so re-running an analysis on unchanged data raises nothing new, while a new
period or a newly crossed threshold does.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from .models import AnalysisResult, MetricKind, TargetStatus

Severity = Literal["info", "warning", "critical"]
AlertKind = Literal["change", "anomaly", "forecast", "concentration", "target", "shift"]


@dataclass(frozen=True, slots=True)
class AlertRules:
    change_warning_pct: float = 15.0  # period over period
    change_critical_pct: float = 30.0
    anomaly_z: float = 3.5  # robust z-score of a period against its expected value
    anomaly_critical_z: float = 6.0
    forecast_drop_pct: float = 10.0  # forecast average vs the last complete period
    target_miss_pct: float = 10.0
    kpi_shift_pct: float = 10.0  # a KPI moved this much since the previous analysis


@dataclass(frozen=True, slots=True)
class AlertCandidate:
    kind: AlertKind
    severity: Severity
    title: str
    body: str
    fingerprint: str
    metric: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _money_like(result: AnalysisResult, metric: str) -> bool:
    for spec in result.semantic_model.metrics:
        if spec.column == metric:
            return spec.kind in (MetricKind.REVENUE, MetricKind.COST, MetricKind.PROFIT)
    return False


def _favourable(result: AnalysisResult, metric: str, up: bool) -> bool | None:
    """Is this move good news? None when the metric's kind doesn't say (e.g. an unlabelled number)."""
    for spec in result.semantic_model.metrics:
        if spec.column == metric:
            if spec.kind in (MetricKind.REVENUE, MetricKind.PROFIT, MetricKind.VOLUME):
                return up
            if spec.kind is MetricKind.COST:
                return not up
    return None


def _label(result: AnalysisResult, metric: str) -> str:
    for spec in result.semantic_model.metrics:
        if spec.column == metric and spec.label:
            return spec.label
    return metric.replace("_", " ")


def _amount(value: float, money: bool) -> str:
    sign = "-" if value < 0 else ""
    v = abs(value)
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= limit:
            text = f"{v / limit:.1f}{suffix}"
            break
    else:
        text = f"{v:,.0f}" if v >= 100 else f"{v:,.2f}"
    return f"{sign}${text}" if money else f"{sign}{text}"


def _period(day: date) -> str:
    return day.strftime("%b %Y") if day.day == 1 else day.isoformat()


def _change_severity(size_pct: float, favourable: bool | None, rules: AlertRules) -> Severity:
    if favourable:
        return "info"  # good news is still news, but it never outranks a problem
    return "critical" if size_pct >= rules.change_critical_pct else "warning"


def _changes(result: AnalysisResult, rules: AlertRules) -> list[AlertCandidate]:
    found = []
    for cmp in result.period_comparisons:
        if cmp.delta_pct is None or abs(cmp.delta_pct) < rules.change_warning_pct:
            continue
        money, label = _money_like(result, cmp.metric), _label(result, cmp.metric)
        up = cmp.delta_pct > 0
        body = (
            f"{label.capitalize()} was {_amount(cmp.current_value, money)} in "
            f"{_period(cmp.current_period)}, {'up' if up else 'down'} from "
            f"{_amount(cmp.previous_value, money)} in {_period(cmp.previous_period)}."
        )
        explanation = next((e for e in result.change_explanations if e.metric == cmp.metric), None)
        if explanation and explanation.contributors:
            top = explanation.contributors[0]
            body += (
                f" The biggest contributor was {explanation.dimension} {top.value} "
                f"({_amount(top.delta, money)})."
            )
        found.append(
            AlertCandidate(
                kind="change",
                severity=_change_severity(abs(cmp.delta_pct), _favourable(result, cmp.metric, up), rules),
                title=f"{label.capitalize()} {'rose' if up else 'fell'} {abs(cmp.delta_pct):.0f}% "
                f"in {_period(cmp.current_period)}",
                body=body,
                metric=cmp.metric,
                fingerprint=f"change:{cmp.metric}:{cmp.grain}:{cmp.current_period.isoformat()}",
                details={
                    "delta_pct": cmp.delta_pct,
                    "current": cmp.current_value,
                    "previous": cmp.previous_value,
                },
            )
        )
    return found


def _anomalies(result: AnalysisResult, rules: AlertRules) -> list[AlertCandidate]:
    if result.anomalies is None:
        return []
    found = []
    for point in result.anomalies.periods:
        if abs(point.robust_z) < rules.anomaly_z:
            continue
        money, label = _money_like(result, point.metric), _label(result, point.metric)
        direction = "higher" if point.value > point.expected else "lower"
        found.append(
            AlertCandidate(
                kind="anomaly",
                severity="critical" if abs(point.robust_z) >= rules.anomaly_critical_z else "warning",
                title=f"Unusual {label} in {_period(point.period)}",
                body=(
                    f"{label.capitalize()} was {_amount(point.value, money)}, far {direction} than the "
                    f"expected {_amount(point.expected, money)} for that period."
                ),
                metric=point.metric,
                fingerprint=f"anomaly:{point.metric}:{point.period.isoformat()}",
                details={"value": point.value, "expected": point.expected, "robust_z": point.robust_z},
            )
        )
    return found


def _forecasts(result: AnalysisResult, rules: AlertRules) -> list[AlertCandidate]:
    found = []
    for forecast in result.forecasts:
        trend = next(
            (t for t in result.trends if t.metric == forecast.metric and t.grain == forecast.grain), None
        )
        complete = [p for p in trend.points if not p.partial] if trend else []
        if not complete or not forecast.horizon or complete[-1].value <= 0:
            continue
        last = complete[-1].value
        ahead = sum(p.value for p in forecast.horizon) / len(forecast.horizon)
        drop = (last - ahead) / last * 100
        if drop < rules.forecast_drop_pct:
            continue
        money, label = _money_like(result, forecast.metric), _label(result, forecast.metric)
        found.append(
            AlertCandidate(
                kind="forecast",
                severity="warning",
                title=f"{label.capitalize()} is forecast to fall {drop:.0f}%",
                body=(
                    f"The forecast averages {_amount(ahead, money)} per period over the next "
                    f"{len(forecast.horizon)} periods, against {_amount(last, money)} in "
                    f"{_period(complete[-1].period)}."
                    + (
                        f" Backtest error: {forecast.backtest_mape:.0f}%."
                        if forecast.backtest_mape is not None
                        else ""
                    )
                ),
                metric=forecast.metric,
                fingerprint=f"forecast:{forecast.metric}:{forecast.horizon[0].period.isoformat()}",
                details={"last": last, "forecast_avg": ahead, "drop_pct": drop},
            )
        )
    return found


def _concentration(result: AnalysisResult) -> list[AlertCandidate]:
    return [
        AlertCandidate(
            kind="concentration",
            severity="warning",
            title=f"{c.top_share:.0%} of {_label(result, c.metric)} comes from one {c.dimension}",
            body=(
                f"{c.top_category} accounts for {c.top_share:.0%} of {_label(result, c.metric)} across "
                f"{c.category_count} {c.dimension} values. Losing it would hit results hard."
            ),
            metric=c.metric,
            fingerprint=f"concentration:{c.dimension}:{c.metric}:{c.top_category}",
            details={"top_share": c.top_share, "hhi": c.hhi},
        )
        for c in result.concentration
        if c.risk == "high"
    ]


def _targets(result: AnalysisResult, rules: AlertRules) -> list[AlertCandidate]:
    found = []
    for t in result.targets:
        if (
            t.status is not TargetStatus.BELOW
            or t.variance_pct is None
            or abs(t.variance_pct) < rules.target_miss_pct
        ):
            continue
        money = _money_like(result, t.metric)
        found.append(
            AlertCandidate(
                kind="target",
                severity="warning",
                title=f"{t.target_name} is {abs(t.variance_pct):.0f}% below target",
                body=f"Actual {_amount(t.actual, money)} against a target of {_amount(t.target, money)}.",
                metric=t.metric,
                fingerprint=f"target:{t.target_name}:{t.target:g}:{t.actual:.6g}",
                details={"actual": t.actual, "target": t.target, "variance_pct": t.variance_pct},
            )
        )
    return found


def _shifts(result: AnalysisResult, previous: AnalysisResult, rules: AlertRules) -> list[AlertCandidate]:
    """KPIs that moved since the last analysis of this dataset (new data, corrections)."""
    before = {k.id: k for k in previous.kpis}
    found = []
    for kpi in result.kpis:
        old = before.get(kpi.id)
        if old is None or old.value == 0 or kpi.unit == "percent":
            continue
        change = (kpi.value - old.value) / abs(old.value) * 100
        if abs(change) < rules.kpi_shift_pct:
            continue
        money = kpi.unit == "currency"
        found.append(
            AlertCandidate(
                kind="shift",
                severity="info",
                title=f"{kpi.label} changed {change:+.0f}% since the last analysis",
                body=f"Now {_amount(kpi.value, money)}, was {_amount(old.value, money)}.",
                metric=kpi.id,
                fingerprint=f"shift:{kpi.id}:{old.value:.6g}->{kpi.value:.6g}",
                details={"before": old.value, "after": kpi.value, "change_pct": change},
            )
        )
    return found


def detect_alerts(
    result: AnalysisResult, previous: AnalysisResult | None = None, rules: AlertRules | None = None
) -> list[AlertCandidate]:
    """All alerts for one analysis, most severe first."""
    rules = rules or AlertRules()
    found = [
        *_changes(result, rules),
        *_anomalies(result, rules),
        *_forecasts(result, rules),
        *_concentration(result),
        *_targets(result, rules),
        *(_shifts(result, previous, rules) if previous is not None else []),
    ]
    return sorted(found, key=lambda a: SEVERITY_ORDER[a.severity])
