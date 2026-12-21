"""Flatten an :class:`AnalysisResult` into citable :class:`Fact` records.

IDs are deterministic paths (``trend.revenue.total_change_pct``,
``concentration.region.top_share``). The Phase 3 narrative writer must cite
fact IDs for every number it states, and the grounding check verifies the
number against this registry, so the LLM cannot invent figures.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator

from .models import AnalysisResult, Fact

_Triple = tuple[str, str, float | None]


def _slug(value: object) -> str:
    return re.sub(r"[^0-9a-zA-Z]+", "_", str(value)).strip("_").lower() or "blank"


def _kpis(r: AnalysisResult) -> Iterator[_Triple]:
    for kpi in r.kpis:
        yield kpi.id, kpi.label, kpi.value


def _time(r: AnalysisResult) -> Iterator[_Triple]:
    for t in r.trends:
        yield (
            f"trend.{t.metric}.total_change_pct",
            f"{t.metric} trend change over the horizon (%)",
            t.total_change_pct,
        )
        yield (
            f"trend.{t.metric}.change_pct_per_period",
            f"{t.metric} change per {t.grain} (%)",
            t.change_pct_per_period,
        )
    for c in r.period_comparisons:
        base = f"compare.{c.metric}"
        yield f"{base}.current", f"{c.metric} in {c.current_period}", c.current_value
        yield f"{base}.previous", f"{c.metric} in {c.previous_period}", c.previous_value
        yield f"{base}.delta", f"{c.metric} change vs previous {c.grain}", c.delta
        yield f"{base}.delta_pct", f"{c.metric} change vs previous {c.grain} (%)", c.delta_pct
    for f in r.forecasts:
        yield (
            f"forecast.{f.metric}.backtest_mape",
            f"{f.metric} forecast backtest error (MAPE %)",
            f.backtest_mape,
        )
        for i, point in enumerate(f.horizon, start=1):
            base = f"forecast.{f.metric}.h{i}"
            yield f"{base}.value", f"{f.metric} forecast for {point.period}", point.value
            yield (
                f"{base}.lower_95",
                f"{f.metric} forecast 95% lower bound for {point.period}",
                point.lower_95,
            )
            yield (
                f"{base}.upper_95",
                f"{f.metric} forecast 95% upper bound for {point.period}",
                point.upper_95,
            )


def _targets_and_concentration(r: AnalysisResult) -> Iterator[_Triple]:
    for target in r.targets:
        base = f"target.{_slug(target.target_name)}"
        yield f"{base}.actual", f"{target.metric} actual", target.actual
        yield f"{base}.target", f"{target.metric} target", target.target
        yield f"{base}.variance_pct", f"{target.metric} variance to target (%)", target.variance_pct
    for conc in r.concentration:
        base = f"concentration.{conc.dimension}"
        top = f"Share of {conc.metric} from {conc.dimension}={conc.top_category}"
        yield f"{base}.top_share", top, conc.top_share
        yield (
            f"{base}.top3_share",
            f"Share of {conc.metric} from top 3 {conc.dimension} values",
            conc.top3_share,
        )
        yield f"{base}.hhi", f"HHI of {conc.metric} across {conc.dimension}", conc.hhi


def _anomalies(r: AnalysisResult) -> Iterator[_Triple]:
    if r.anomalies is not None:
        yield "anomalies.count", "Anomalous records", r.anomalies.anomaly_count
        yield "anomalies.rate", "Share of records flagged as anomalous", r.anomalies.anomaly_rate
        for p in r.anomalies.periods:
            yield f"anomalies.period.{p.period}.value", f"{p.metric} on {p.period}", p.value
            yield f"anomalies.period.{p.period}.expected", f"Expected {p.metric} on {p.period}", p.expected
    for lift in r.anomaly_segments:
        base = f"anomaly_segment.{lift.dimension}.{_slug(lift.value)}"
        label = f"Share of anomalies with {lift.dimension}={lift.value}"
        yield f"{base}.anomaly_share", label, lift.anomaly_share
        yield f"{base}.lift", f"Anomaly over-representation of {lift.dimension}={lift.value}", lift.lift


def _drivers(r: AnalysisResult) -> Iterator[_Triple]:
    for e in r.change_explanations:
        for s in e.contributors:
            base = f"change.{e.metric}.{e.dimension}.{_slug(s.value)}"
            yield f"{base}.delta", f"{e.metric} change from {e.dimension}={s.value}", s.delta
            label = f"Share of {e.metric} change from {e.dimension}={s.value}"
            yield f"{base}.share_of_change", label, s.share_of_change
    if r.drivers is not None:
        for d in r.drivers.drivers:
            label = f"Correlation of {d.metric} with {r.drivers.outcome}"
            yield f"driver.{d.metric}.correlation", label, d.correlation


def _customers(r: AnalysisResult) -> Iterator[_Triple]:
    if r.customers is None:
        return
    entity = r.customers.entity_column
    for seg in r.customers.rfm:
        base = f"rfm.{_slug(seg.segment)}"
        yield f"{base}.entity_count", f"{seg.segment} {entity} count", seg.entity_count
        yield f"{base}.total_monetary", f"{seg.segment} total value", seg.total_monetary
    for stage in r.customers.lifecycle:
        base = f"lifecycle.{_slug(stage.stage)}"
        yield f"{base}.count", f"{stage.stage} {entity} count", stage.count
        yield f"{base}.share", f"Share of {entity} in {stage.stage}", stage.share


COLLECTORS: tuple[Callable[[AnalysisResult], Iterator[_Triple]], ...] = (
    _kpis,
    _time,
    _targets_and_concentration,
    _anomalies,
    _drivers,
    _customers,
)


def collect_facts(result: AnalysisResult) -> tuple[Fact, ...]:
    return tuple(
        Fact(id=fid, label=label, value=float(value))
        for collector in COLLECTORS
        for fid, label, value in collector(result)
        if value is not None
    )
