"""Root-cause and driver analysis.

Replaces two legacy heuristics:

* ``_build_root_cause_analysis`` compared the mean of anomalous rows with a
  baseline mean that *included those same anomalies*, then attached a canned
  sentence per metric family ("pricing shifts or channel underperformance").
  It never said *where* the problem was. Here:

  - :func:`explain_change` decomposes a period-over-period delta across each
    dimension (additive for SUM metrics) and ranks dimensions by how much of
    the change their top values explain ("North accounts for 71% of the drop");
  - :func:`anomaly_segments` finds dimension values over-represented among
    anomalous rows ("62% of anomalies are channel=Partner vs 25% of all rows"),
    keeping only those a Bonferroni-corrected binomial test says are not chance.

* ``_build_sensitivity_analysis`` labelled plain correlations as "elasticity"
  and "leverage". :func:`metric_drivers` reports the same association honestly:
  Pearson r with a 95% Fisher confidence interval, explicitly correlational.
"""

from __future__ import annotations

import math

import pandas as pd
from scipy import stats

from .engine import AnalyticsEngine
from .models import (
    Aggregation,
    ChangeExplanation,
    DriverAnalysis,
    MetricDriver,
    MetricSpec,
    PeriodComparison,
    SegmentContribution,
    SegmentLift,
    SemanticModel,
)

TOP_CONTRIBUTORS = 5
MIN_LIFT = 1.5
MIN_ANOMALIES_IN_SEGMENT = 2
MIN_DRIVER_ROWS = 10
SEGMENT_ALPHA = 0.01  # family-wise, Bonferroni-corrected over all tested segments
_Z95 = 1.959964


def explain_change(
    engine: AnalyticsEngine,
    comparison: PeriodComparison,
    metric: MetricSpec,
    model: SemanticModel,
    max_dimensions: int = 3,
) -> tuple[ChangeExplanation, ...]:
    if metric.aggregation is not Aggregation.SUM or not model.time_column or comparison.delta == 0:
        return ()

    explanations: list[ChangeExplanation] = []
    value_counts: dict[str, int] = {}
    for dimension in model.dimensions:
        table = engine.totals_by_for_periods(
            dimension=dimension,
            metric=metric.column,
            aggregation=metric.aggregation,
            time_column=model.time_column,
            grain=comparison.grain,
            periods=(comparison.previous_period, comparison.current_period),
        )
        if table.empty:
            continue
        value_counts[dimension] = len(table)
        table["delta"] = table["current"].astype(float) - table["previous"].astype(float)
        absolute_mass = float(table["delta"].abs().sum())
        if absolute_mass == 0:
            continue
        table = table.reindex(table["delta"].abs().sort_values(ascending=False).index)

        # How concentrated the movement is: share of gross (absolute) movement
        # carried by the top-2 values. Net-delta shares can exceed 100% when
        # segments offset each other, so they cannot rank dimensions.
        explained = float(table["delta"].abs().head(2).sum()) / absolute_mass
        explanations.append(
            ChangeExplanation(
                metric=metric.column,
                total_delta=round(comparison.delta, 4),
                dimension=dimension,
                explained_share=round(explained, 4),
                contributors=tuple(
                    SegmentContribution(
                        dimension=dimension,
                        value=str(row["category"]),
                        previous=round(float(row["previous"]), 4),
                        current=round(float(row["current"]), 4),
                        delta=round(float(row["delta"]), 4),
                        share_of_change=round(float(row["delta"]) / comparison.delta, 4),
                    )
                    for row in table.head(TOP_CONTRIBUTORS).to_dict("records")
                ),
            )
        )

    # Rank by excess over a uniform split: with 3 values the top 2 carry 67% of
    # the movement by default, so raw shares would always favour few-valued dimensions.
    def excess(e: ChangeExplanation) -> float:
        n = value_counts[e.dimension]
        return e.explained_share - min(2, n) / n

    explanations.sort(key=excess, reverse=True)
    return tuple(explanations[:max_dimensions])


def anomaly_segments(
    frame: pd.DataFrame, flagged_index: tuple[int, ...], dimensions: tuple[str, ...]
) -> tuple[SegmentLift, ...]:
    if len(flagged_index) < MIN_ANOMALIES_IN_SEGMENT or len(frame) == 0:
        return ()
    anomalous = frame.loc[list(flagged_index)]
    tests = sum(int(anomalous[d].nunique()) for d in dimensions) or 1
    lifts: list[SegmentLift] = []
    for dimension in dimensions:
        baseline = frame[dimension].astype(str).value_counts(normalize=True)
        counts = anomalous[dimension].astype(str).value_counts()
        for value, count in counts.items():
            if count < MIN_ANOMALIES_IN_SEGMENT:
                continue
            anomaly_share = count / len(anomalous)
            base_share = float(baseline.get(value, 0.0))
            if base_share == 0:
                continue
            lift = anomaly_share / base_share
            p_value = stats.binomtest(int(count), len(anomalous), base_share, alternative="greater").pvalue
            if lift >= MIN_LIFT and p_value * tests < SEGMENT_ALPHA:
                lifts.append(
                    SegmentLift(
                        dimension=dimension,
                        value=str(value),
                        anomaly_share=round(anomaly_share, 4),
                        baseline_share=round(base_share, 4),
                        lift=round(lift, 4),
                    )
                )
    lifts.sort(key=lambda s: s.lift * s.anomaly_share, reverse=True)
    return tuple(lifts[:10])


def _fisher_ci(r: float, n: int) -> tuple[float, float]:
    if n <= 3 or abs(r) >= 1:
        return r, r
    z, se = math.atanh(r), 1 / math.sqrt(n - 3)
    return math.tanh(z - _Z95 * se), math.tanh(z + _Z95 * se)


def metric_drivers(frame: pd.DataFrame, model: SemanticModel) -> DriverAnalysis | None:
    outcome = model.primary_metric
    if outcome is None or len(model.metrics) < 2:
        return None
    drivers: list[MetricDriver] = []
    for spec in model.metrics:
        if spec.column == outcome.column:
            continue
        pair = frame[[spec.column, outcome.column]].apply(pd.to_numeric, errors="coerce").dropna()
        if len(pair) < MIN_DRIVER_ROWS or pair[spec.column].std() == 0 or pair[outcome.column].std() == 0:
            continue
        r = float(pair[spec.column].corr(pair[outcome.column]))
        if math.isnan(r):
            continue
        low, high = _fisher_ci(r, len(pair))
        strength = "strong" if abs(r) >= 0.5 else "moderate" if abs(r) >= 0.3 else "weak"
        drivers.append(
            MetricDriver(
                metric=spec.column,
                correlation=round(r, 4),
                ci_low=round(low, 4),
                ci_high=round(high, 4),
                strength=strength,
            )
        )
    drivers.sort(key=lambda d: abs(d.correlation), reverse=True)
    return DriverAnalysis(outcome=outcome.column, drivers=tuple(drivers))
