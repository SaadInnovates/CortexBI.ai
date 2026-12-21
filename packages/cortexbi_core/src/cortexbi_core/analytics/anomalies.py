"""Anomaly detection: contextual robust z-scores for rows, STL residuals for periods.

Replaces legacy ``detect_anomalies`` (IsolationForest on the first 6 numeric
columns, contamination 5%, which by construction flags 5% of *every* dataset)
after measuring both on labelled synthetic data (``tests/characterization``):

==================  ==========================  ===========================
dataset             legacy (flagged / recall)   this module (flagged / recall)
==================  ==========================  ===========================
retail_sales        250 flagged, 28/30 found    30 flagged, 30/30 found
saas_subscriptions  178 flagged, 1/3 found      9 flagged, 3/3 found (top 3)
marketing_spend     21 flagged, 1/1 found       1 flagged, 1/1 found
==================  ==========================  ===========================

How it works:

1. Features are each metric (log1p for non-negative metrics) plus the log-ratio
   of every metric pair, so a revenue spike with normal cost is caught even if
   revenue alone is within the global range.
2. Each feature is robust-z-scored (median/MAD) **within the groups of the
   dimension that best explains it** (e.g. MRR within plan), so a value that is
   normal for Enterprise but 20x for Starter is still found.
3. A row is flagged when its largest |z| exceeds the sensitivity threshold;
   the top features are returned as the explanation.
"""

from __future__ import annotations

import itertools
import warnings
from typing import Literal

import numpy as np
import pandas as pd
from statsmodels.tsa.seasonal import STL

from .models import AnomalyReport, FeatureContribution, PeriodAnomaly, RowAnomaly, SemanticModel, SeriesPoint

Sensitivity = Literal["low", "medium", "high"]
THRESHOLDS: dict[Sensitivity, float] = {"low": 8.0, "medium": 6.0, "high": 4.5}
MAX_METRICS = 6
MIN_ROWS = 10
MIN_GROUP_ROWS = 20
MAX_CONTEXT_CARDINALITY = 20
CONTEXT_IMPROVEMENT = 0.7  # a dimension must cut spread by 30% to be used as context
MAX_REPORTED_ROWS = 50
# STL residuals understate noise (seasonal/trend absorb part of it), so their
# robust z runs hot. Calibrated by simulation (30 seeds, ~3.5k normal days,
# weekly seasonality, sigma=2% noise): with a 31-period seasonal smoother no
# normal day exceeded z=5.8 while 3x spikes scored >100. 7 leaves margin both ways.
PERIOD_Z = 7.0
STL_SEASONAL_SMOOTHER = 31
_MAD_TO_SD = 1.4826
_EPS = 1e-9


def _robust_location_scale(values: pd.Series) -> tuple[float, float]:
    clean = values.dropna()
    if clean.empty:
        return 0.0, 1.0
    median = float(clean.median())
    mad = float((clean - median).abs().median()) * _MAD_TO_SD
    if mad > _EPS:
        return median, mad
    iqr = float(clean.quantile(0.75) - clean.quantile(0.25)) / 1.349
    if iqr > _EPS:
        return median, iqr
    sd = float(clean.std())
    return median, sd if sd > _EPS else 1.0


def robust_z(values: pd.Series) -> pd.Series:
    median, scale = _robust_location_scale(values)
    return (values - median) / scale


def build_features(frame: pd.DataFrame, metrics: tuple[str, ...]) -> pd.DataFrame:
    base: dict[str, pd.Series] = {}
    for column in metrics[:MAX_METRICS]:
        values = pd.to_numeric(frame[column], errors="coerce").astype(float)
        non_negative = bool((values.dropna() >= 0).all())
        base[column] = values.clip(lower=0).transform(np.log1p) if non_negative else values
    features = dict(base)
    for left, right in itertools.combinations(list(base), 2):
        features[f"{left}/{right}"] = base[left] - base[right]
    return pd.DataFrame(features, index=frame.index)


def contextual_z(frame: pd.DataFrame, features: pd.DataFrame, dimensions: tuple[str, ...]) -> pd.DataFrame:
    candidates = []
    for dimension in dimensions:
        sizes = frame[dimension].value_counts()
        if 1 < len(sizes) <= MAX_CONTEXT_CARDINALITY and sizes.min() >= MIN_GROUP_ROWS:
            candidates.append((dimension, sizes))

    scored: dict[str, pd.Series] = {}
    for feature in features.columns:
        values = features[feature]
        best = robust_z(values)
        best_spread = _robust_location_scale(values)[1]
        for dimension, sizes in candidates:
            groups = frame[dimension]
            spreads = values.groupby(groups).agg(lambda s: _robust_location_scale(s)[1])
            weighted = float((spreads * sizes.reindex(spreads.index)).sum() / sizes.sum())
            if weighted < CONTEXT_IMPROVEMENT * best_spread:
                best_spread = weighted
                best = values.groupby(groups).transform(robust_z)
        scored[feature] = best
    return pd.DataFrame(scored, index=features.index).fillna(0.0)


def _json_value(value: object) -> float | str | None:
    if value is None or (isinstance(value, float) and np.isnan(value)) or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (bool, np.bool_)):
        return str(bool(value))
    if isinstance(value, (int, float, np.integer, np.floating)):
        return float(value)
    return str(value)


def detect_row_anomalies(
    frame: pd.DataFrame, model: SemanticModel, sensitivity: Sensitivity = "medium"
) -> AnomalyReport:
    metrics = model.metric_columns
    if len(frame) < MIN_ROWS or not metrics:
        return AnomalyReport(
            method="contextual_robust_z",
            features=(),
            row_count=len(frame),
            anomaly_count=0,
            anomaly_rate=0.0,
            rows=(),
        )

    features = build_features(frame, metrics)
    z = contextual_z(frame, features, model.dimensions)
    score = z.abs().max(axis=1)
    flagged = score[score > THRESHOLDS[sensitivity]].sort_values(ascending=False)

    shown_columns = [c for c in (model.time_column, *model.dimensions[:3], *metrics) if c]
    rows = []
    top_flagged = flagged.head(MAX_REPORTED_ROWS)
    for index, value in zip(top_flagged.index.to_list(), top_flagged.to_list(), strict=True):
        row_z = z.loc[index]
        top = row_z.abs().sort_values(ascending=False).head(3).index.to_list()
        record = frame.loc[index, shown_columns].to_dict()
        rows.append(
            RowAnomaly(
                row_index=int(index),
                score=round(float(value), 4),
                contributions=tuple(
                    FeatureContribution(feature=str(name), robust_z=round(float(row_z[name]), 4))
                    for name in top
                ),
                values={str(c): _json_value(v) for c, v in record.items()},
            )
        )
    return AnomalyReport(
        method="contextual_robust_z",
        features=tuple(features.columns),
        row_count=len(frame),
        anomaly_count=len(flagged),
        anomaly_rate=round(len(flagged) / len(frame), 6),
        rows=tuple(rows),
    )


def detect_period_anomalies(
    metric: str, points: tuple[SeriesPoint, ...], season: int | None
) -> tuple[PeriodAnomaly, ...]:
    """Flag periods whose STL residual is an outlier (robust z above :data:`PERIOD_Z`)."""
    complete = [p for p in points if not p.partial]
    if season is None or len(complete) < 2 * season + 1:
        return ()
    values = pd.Series([p.value for p in complete], dtype=float)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        decomposition = STL(
            values.to_numpy(), period=season, seasonal=STL_SEASONAL_SMOOTHER, robust=True
        ).fit()
    residual = pd.Series(decomposition.resid)
    z = robust_z(residual)
    expected = values - residual
    return tuple(
        PeriodAnomaly(
            metric=metric,
            period=complete[i].period,
            value=round(float(values[i]), 4),
            expected=round(float(expected[i]), 4),
            robust_z=round(float(z[i]), 4),
        )
        for i in z.index[z.abs() > PERIOD_Z]
    )
