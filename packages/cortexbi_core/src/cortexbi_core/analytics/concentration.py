"""Concentration risk (top-category share and Herfindahl-Hirschman index).

Ported from legacy ``_build_concentration_analysis`` with two fixes:

* only semantic **dimensions** are analysed: legacy took the first three string
  columns, which for order-level data meant computing "concentration" over
  ``order_id`` (always near zero) and missing the real business dimensions;
* risk uses the **normalized** HHI. Raw HHI has a floor of ``1/n``, so with four
  regions it can never be below 0.25 and legacy flagged every 4-value
  dimension as "high" risk, even a perfectly even split.
"""

from __future__ import annotations

from .engine import AnalyticsEngine
from .models import Aggregation, ConcentrationResult, MetricSpec

HIGH_TOP_SHARE, MODERATE_TOP_SHARE = 0.5, 0.35
HIGH_NHHI, MODERATE_NHHI = 0.25, 0.10


def normalized_hhi(hhi: float, n: int) -> float:
    if n <= 1:
        return 1.0
    return max(0.0, (hhi - 1 / n) / (1 - 1 / n))


def concentration(
    engine: AnalyticsEngine, dimensions: tuple[str, ...], metric: MetricSpec | None
) -> tuple[ConcentrationResult, ...]:
    use_metric = metric if metric and metric.aggregation is Aggregation.SUM else None
    results: list[ConcentrationResult] = []
    for dimension in dimensions:
        grouped = engine.totals_by(dimension, use_metric.column if use_metric else None, Aggregation.SUM)
        grouped = grouped[grouped["value"] > 0]
        total = float(grouped["value"].sum())
        if grouped.empty or total <= 0:
            continue

        shares = grouped["value"].astype(float) / total
        hhi = float((shares**2).sum())
        nhhi = normalized_hhi(hhi, len(shares))
        top_share = float(shares.iloc[0])
        if top_share >= HIGH_TOP_SHARE or nhhi >= HIGH_NHHI:
            risk = "high"
        elif top_share >= MODERATE_TOP_SHARE or nhhi >= MODERATE_NHHI:
            risk = "moderate"
        else:
            risk = "low"
        results.append(
            ConcentrationResult(
                dimension=dimension,
                metric=use_metric.column if use_metric else "record_count",
                category_count=len(shares),
                top_category=str(grouped["category"].iloc[0]),
                top_share=round(top_share, 4),
                top3_share=round(min(float(shares.head(3).sum()), 1.0), 4),
                hhi=round(min(hhi, 1.0), 4),
                normalized_hhi=round(nhhi, 4),
                risk=risk,
            )
        )
    order = {"high": 0, "moderate": 1, "low": 2}
    return tuple(sorted(results, key=lambda r: (order[r.risk], -r.top_share)))
