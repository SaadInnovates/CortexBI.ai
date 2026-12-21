"""Customer (entity) analytics: RFM segmentation and lifecycle stages.

Ported from legacy ``_build_rfm_segmentation`` / ``_build_lifecycle_stages``.
Changes: the entity comes from the semantic model (legacy guessed it by
substring, so ``customer_segment`` could be treated as a customer ID); all
three RFM scores use rank-based quartiles, so ties can no longer make
``qcut`` drop bins and crash; failures raise instead of being swallowed into a
summary string; lifecycle windows scale with each dataset's repeat cadence.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .models import CustomerAnalysis, LifecycleStage, MetricKind, RfmSegment, SemanticModel

RFM_ORDER = ("VIP", "Loyal", "Passive", "At-Risk")
STAGE_ORDER = ("New", "Active", "At-Risk", "Churned")
MIN_ENTITIES = 8


@dataclass(frozen=True, slots=True)
class LifecycleWindows:
    new_days: int = 30
    at_risk_days: int = 30
    churned_days: int = 90

    @classmethod
    def from_cadence(cls, frame: pd.DataFrame, entity: str, time: str) -> LifecycleWindows:
        """Scale windows to how often entities normally return.

        Fixed 30/90-day windows (legacy) call most customers "churned" when the
        typical repeat purchase is ~4 months apart. Here "at risk" means silent
        for 2x the median gap between an entity's events, "churned" 4x.
        """
        gaps = frame[[entity, time]].dropna().sort_values(time).groupby(entity)[time].diff().dropna().dt.days
        gaps = gaps[gaps > 0]
        if gaps.empty:
            return cls()
        typical = float(gaps.median())
        return cls(
            new_days=max(30, round(typical)),
            at_risk_days=max(30, round(2 * typical)),
            churned_days=max(90, round(4 * typical)),
        )


def _quartile_score(values: pd.Series, ascending: bool) -> pd.Series:
    ranked = values.rank(method="first", ascending=ascending)
    return pd.qcut(ranked, q=4, labels=[1, 2, 3, 4]).astype(int)


def rfm(frame: pd.DataFrame, model: SemanticModel) -> tuple[RfmSegment, ...]:
    monetary = model.metric(MetricKind.REVENUE) or model.metric(MetricKind.PROFIT)
    time, entity = model.time_column, model.entity_column
    if not (time and entity and monetary):
        return ()

    data = frame[[entity, time, monetary.column]].dropna(subset=[time])
    as_of = data[time].max()
    per_entity = data.groupby(entity).agg(
        last_seen=(time, "max"), frequency=(time, "size"), monetary=(monetary.column, "sum")
    )
    if len(per_entity) < MIN_ENTITIES:
        return ()
    per_entity["recency_days"] = (as_of - per_entity["last_seen"]).dt.days

    score = (
        _quartile_score(per_entity["recency_days"], ascending=False)
        + _quartile_score(per_entity["frequency"], ascending=True)
        + _quartile_score(per_entity["monetary"], ascending=True)
    ) / 3
    per_entity["segment"] = pd.cut(score, bins=[0, 1.5, 2.5, 3.5, 4], labels=list(reversed(RFM_ORDER)))

    segments: list[RfmSegment] = []
    for name in RFM_ORDER:
        group = per_entity[per_entity["segment"] == name]
        if group.empty:
            continue
        segments.append(
            RfmSegment(
                segment=name,
                entity_count=len(group),
                avg_recency_days=round(float(group["recency_days"].mean()), 2),
                avg_frequency=round(float(group["frequency"].mean()), 2),
                avg_monetary=round(float(group["monetary"].mean()), 4),
                total_monetary=round(float(group["monetary"].sum()), 4),
            )
        )
    return tuple(segments)


def lifecycle(
    frame: pd.DataFrame, model: SemanticModel, windows: LifecycleWindows | None = None
) -> tuple[LifecycleStage, ...]:
    time, entity = model.time_column, model.entity_column
    if not (time and entity):
        return ()
    windows = windows or LifecycleWindows.from_cadence(frame, entity, time)
    data = frame[[entity, time]].dropna()
    as_of = data[time].max()
    seen = data.groupby(entity)[time].agg(["min", "max"])
    if len(seen) < MIN_ENTITIES:
        return ()
    age = (as_of - seen["min"]).dt.days
    inactive = (as_of - seen["max"]).dt.days

    stage = pd.Series("Active", index=seen.index)
    stage[inactive > windows.at_risk_days] = "At-Risk"
    stage[inactive > windows.churned_days] = "Churned"
    stage[age <= windows.new_days] = "New"

    counts = stage.value_counts()
    return tuple(
        LifecycleStage(stage=name, count=int(counts[name]), share=round(float(counts[name]) / len(stage), 4))
        for name in STAGE_ORDER
        if name in counts
    )


def customer_analysis(frame: pd.DataFrame, model: SemanticModel) -> CustomerAnalysis | None:
    if not model.entity_column or not model.time_column:
        return None
    segments, stages = rfm(frame, model), lifecycle(frame, model)
    if not segments and not stages:
        return None
    return CustomerAnalysis(
        entity_column=model.entity_column,
        entity_count=int(frame[model.entity_column].nunique()),
        rfm=segments,
        lifecycle=stages,
    )
