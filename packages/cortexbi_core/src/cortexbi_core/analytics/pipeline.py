"""End-to-end deterministic analysis: frame in, typed :class:`AnalysisResult` out.

This is the computational core the agent layer (Phase 3) builds on: the LLM
plans, investigates and narrates, but every number it may cite comes from here
and is registered as a :class:`Fact`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import pandas as pd

from .anomalies import Sensitivity, detect_period_anomalies, detect_row_anomalies
from .concentration import concentration
from .customers import customer_analysis
from .drivers import anomaly_segments, explain_change, metric_drivers
from .engine import AnalyticsEngine
from .facts import collect_facts
from .forecast import forecast
from .kpis import headline_kpis, track_targets, unit_economics
from .models import (
    AnalysisResult,
    ChangeExplanation,
    ForecastResult,
    Grain,
    MetricSpec,
    PeriodAnomaly,
    PeriodComparison,
    SemanticModel,
    TrendResult,
)
from .profiling import prepare
from .semantics import infer_semantic_model
from .timeseries import (
    GRAIN_DAYS,
    SEASON_LENGTH,
    build_series,
    choose_grain,
    compare_periods,
    native_gap_days,
    trend,
)

MAX_TIME_METRICS = 3
PERIOD_ANOMALY_MAX_POINTS = 2000
FINE_GRAINS: tuple[Grain, ...] = ("day", "week", "month")


@dataclass(frozen=True, slots=True)
class AnalysisOptions:
    targets: Mapping[str, float] | None = None
    sensitivity: Sensitivity = "medium"
    semantic_model: SemanticModel | None = None
    # Called with (stage, message) as the pipeline advances; used for live progress.
    progress: Callable[[str, str], None] | None = None


def analyze(raw: pd.DataFrame, options: AnalysisOptions | None = None) -> AnalysisResult:
    options = options or AnalysisOptions()

    def step(stage: str, message: str) -> None:
        if options.progress is not None:
            options.progress(stage, message)

    step("profile", "Profiling and cleaning the data")
    frame, profile = prepare(raw)
    model = options.semantic_model or infer_semantic_model(frame, profile)
    warnings: list[str] = list(profile.issues)

    if not profile.is_valid:
        return AnalysisResult(semantic_model=model, profile=profile, warnings=tuple(warnings))

    engine = AnalyticsEngine.from_frame(frame)
    step("kpis", "Computing KPIs and unit economics")
    kpis = headline_kpis(frame, model) + unit_economics(frame, model)

    trends: list[TrendResult] = []
    comparisons: list[PeriodComparison] = []
    forecasts: list[ForecastResult] = []
    period_anomalies: tuple[PeriodAnomaly, ...] = ()
    if model.time_column and (bounds := engine.date_bounds(model.time_column)):
        step("timeseries", "Analysing trends and forecasting")
        gap = native_gap_days(engine.distinct_dates(model.time_column))
        grain = choose_grain(*bounds, gap)
        for spec in model.metrics[:MAX_TIME_METRICS]:
            points = build_series(
                engine, time_column=model.time_column, metric=spec, grain=grain, bounds=bounds, native_gap=gap
            )
            if (t := trend(spec.column, grain, points)) is not None:
                trends.append(t)
            if (c := compare_periods(spec.column, grain, points)) is not None:
                comparisons.append(c)
            if (f := forecast(spec.column, grain, points)) is not None:
                forecasts.append(f)

        primary = model.primary_metric
        if primary is not None and is_time_series(frame, model):
            period_anomalies = _period_anomalies(engine, model.time_column, primary, bounds, gap)
        if any(c.excluded_partial_period for c in comparisons):
            warnings.append(
                "The most recent period is incomplete and was excluded from trends and comparisons."
            )
    else:
        warnings.append("No usable date column: trends, comparisons and forecasts were skipped.")

    step("anomalies", "Detecting anomalies")
    anomalies = detect_row_anomalies(frame, model, options.sensitivity)
    if period_anomalies:
        anomalies = anomalies.model_copy(update={"periods": period_anomalies})

    step("drivers", "Explaining changes, drivers and customer segments")
    explanations: tuple[ChangeExplanation, ...] = ()
    primary = model.primary_metric
    primary_comparison = next((c for c in comparisons if primary and c.metric == primary.column), None)
    if primary is not None and primary_comparison is not None:
        explanations = explain_change(engine, primary_comparison, primary, model)

    result = AnalysisResult(
        semantic_model=model,
        profile=profile,
        kpis=kpis,
        trends=tuple(trends),
        period_comparisons=tuple(comparisons),
        forecasts=tuple(forecasts),
        targets=track_targets(frame, model, options.targets),
        concentration=concentration(engine, model.dimensions, primary),
        anomalies=anomalies,
        change_explanations=explanations,
        anomaly_segments=anomaly_segments(frame, anomalies.flagged_index, model.dimensions),
        drivers=metric_drivers(frame, model),
        customers=customer_analysis(frame, model),
        warnings=tuple(warnings),
    )
    return result.model_copy(update={"facts": collect_facts(result)})


def is_time_series(frame: pd.DataFrame, model: SemanticModel) -> bool:
    """True when rows are already period aggregates: one row per (time, *dimensions).

    For transaction-level data, per-period totals of a few events are mostly
    noise and the row-level detector already has the context it needs, so
    period (STL) detection only runs on pre-aggregated series.
    """
    if model.time_column is None:
        return False
    key = [model.time_column, *model.dimensions]
    return not bool(frame.duplicated(subset=key).any())


def _period_anomalies(
    engine: AnalyticsEngine,
    time_column: str,
    spec: MetricSpec,
    bounds: tuple[pd.Timestamp, pd.Timestamp],
    gap: float,
) -> tuple[PeriodAnomaly, ...]:
    """STL at the native grain of a pre-aggregated series, capped in length."""
    span_days = (bounds[1] - bounds[0]).days
    for grain in FINE_GRAINS:
        if GRAIN_DAYS[grain] < gap * 0.8:  # finer than the data itself
            continue
        if span_days / GRAIN_DAYS[grain] <= PERIOD_ANOMALY_MAX_POINTS:
            points = build_series(
                engine, time_column=time_column, metric=spec, grain=grain, bounds=bounds, native_gap=gap
            )
            return detect_period_anomalies(spec.column, points, SEASON_LENGTH[grain])
    return ()
