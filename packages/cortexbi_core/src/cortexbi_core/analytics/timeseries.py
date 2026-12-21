"""Time grain selection, bucketed series, trends and period comparison.

Fixes relative to the legacy ``_build_trends`` / ``_build_period_comparison``:

* **partial periods**: legacy compared the in-progress month against a full
  previous month, so every mid-month run reported a fake drop. Buckets whose
  coverage is below :data:`PARTIAL_COVERAGE` are flagged and excluded from
  trends and comparisons;
* **trend direction**: legacy compared the first and last bucket only, so a
  single noisy endpoint decided "upward/downward". Now an OLS slope with a
  p-value is fitted over all complete buckets;
* **grain**: chosen from the data's native granularity and span (finest grain
  with at most :data:`MAX_PERIODS` buckets) instead of span-only thresholds;
* empty buckets inside the range are filled (0 for counts/sums) so series are
  regular, which forecasting and STL require.
"""

from __future__ import annotations

from typing import get_args

import numpy as np
import pandas as pd
from scipy import stats

from .engine import AnalyticsEngine
from .models import Aggregation, Grain, MetricSpec, PeriodComparison, SeriesPoint, TrendResult

GRAINS: tuple[Grain, ...] = get_args(Grain)
GRAIN_DAYS: dict[Grain, float] = {"day": 1, "week": 7, "month": 30.44, "quarter": 91.31, "year": 365.25}
PANDAS_FREQ: dict[Grain, str] = {"day": "D", "week": "W-MON", "month": "MS", "quarter": "QS", "year": "YS"}
SEASON_LENGTH: dict[Grain, int | None] = {"day": 7, "week": 52, "month": 12, "quarter": 4, "year": None}

MAX_PERIODS = 36
MIN_TREND_POINTS = 4
PARTIAL_COVERAGE = 0.9
SIGNIFICANCE = 0.05
MATERIAL_CHANGE_PCT = 5.0


def native_gap_days(dates: pd.Series) -> float:
    unique = pd.Series(pd.to_datetime(dates).dropna().unique()).sort_values()
    if len(unique) < 2:
        return 1.0
    gaps = unique.diff().dropna().dt.total_seconds() / 86_400
    return max(float(gaps.median()), 1.0)


def choose_grain(start: pd.Timestamp, end: pd.Timestamp, native_gap: float) -> Grain:
    span_days = max((end - start).days, 1)
    eligible = [g for g in GRAINS if GRAIN_DAYS[g] >= native_gap * 0.8]
    for grain in eligible:
        if span_days / GRAIN_DAYS[grain] <= MAX_PERIODS:
            return grain
    return eligible[-1] if eligible else "year"


def _bucket_end(start: pd.Timestamp, grain: Grain) -> pd.Timestamp:
    offset = pd.tseries.frequencies.to_offset(PANDAS_FREQ[grain])
    return start + offset


def build_series(
    engine: AnalyticsEngine,
    *,
    time_column: str,
    metric: MetricSpec | None,
    grain: Grain,
    bounds: tuple[pd.Timestamp, pd.Timestamp],
    native_gap: float,
) -> tuple[SeriesPoint, ...]:
    aggregation = metric.aggregation if metric else Aggregation.SUM
    raw = engine.time_series(time_column, metric.column if metric else None, aggregation, grain)
    if raw.empty:
        return ()

    raw["period"] = pd.to_datetime(raw["period"])
    full_index = pd.date_range(raw["period"].min(), raw["period"].max(), freq=PANDAS_FREQ[grain])
    series = raw.set_index("period")["value"].astype(float).reindex(full_index)
    series = series.fillna(0.0) if aggregation is Aggregation.SUM else series.interpolate().bfill()

    start, end = bounds
    gap = pd.Timedelta(days=native_gap)
    points: list[SeriesPoint] = []
    last = len(series) - 1
    periods: list[pd.Timestamp] = list(pd.DatetimeIndex(series.index))
    for i, (bucket_start, value) in enumerate(zip(periods, series.to_list(), strict=True)):
        bucket_end = _bucket_end(bucket_start, grain)
        length = bucket_end - bucket_start
        partial = False
        if i == 0:
            partial = (bucket_end - start) / length < PARTIAL_COVERAGE
        if i == last:
            partial = partial or (end - bucket_start + gap) / length < PARTIAL_COVERAGE
        points.append(SeriesPoint(period=bucket_start.date(), value=float(value), partial=partial))
    return tuple(points)


def trend(metric: str, grain: Grain, points: tuple[SeriesPoint, ...]) -> TrendResult | None:
    complete = [p for p in points if not p.partial]
    if len(complete) < MIN_TREND_POINTS:
        return None

    y = np.array([p.value for p in complete], dtype=float)
    x = np.arange(len(y), dtype=float)
    if np.allclose(y, y[0]):
        slope, intercept, p_value = 0.0, float(y[0]), 1.0
    else:
        fit = stats.linregress(x, y)
        slope, intercept, p_value = float(fit.slope), float(fit.intercept), float(fit.pvalue)

    mean = float(np.mean(y))
    fitted_start = intercept
    fitted_end = intercept + slope * (len(y) - 1)
    total_change = (fitted_end - fitted_start) / abs(fitted_start) * 100 if fitted_start else 0.0
    significant = p_value < SIGNIFICANCE and abs(total_change) >= MATERIAL_CHANGE_PCT
    direction = ("up" if slope > 0 else "down") if significant else "flat"

    return TrendResult(
        metric=metric,
        grain=grain,
        points=points,
        slope_per_period=round(slope, 6),
        change_pct_per_period=round(slope / abs(mean) * 100, 4) if mean else 0.0,
        total_change_pct=round(total_change, 4),
        p_value=round(p_value, 6),
        direction=direction,
        significant=significant,
    )


def compare_periods(metric: str, grain: Grain, points: tuple[SeriesPoint, ...]) -> PeriodComparison | None:
    excluded = points[-1].period if points and points[-1].partial else None
    complete = [p for p in points if not p.partial]
    if len(complete) < 2:
        return None

    previous, current = complete[-2], complete[-1]
    delta = current.value - previous.value
    return PeriodComparison(
        metric=metric,
        grain=grain,
        current_period=current.period,
        previous_period=previous.period,
        current_value=round(current.value, 4),
        previous_value=round(previous.value, 4),
        delta=round(delta, 4),
        delta_pct=round(delta / abs(previous.value) * 100, 4) if previous.value else None,
        direction="up" if delta > 0 else "down" if delta < 0 else "flat",
        excluded_partial_period=excluded,
    )
