"""Typed analysis contracts.

Every analytics module returns these models; nothing downstream (API, agents,
frontend) sees a raw ``dict[str, Any]``. Numeric findings are additionally
flattened into :class:`Fact` records with stable IDs so the agent layer can
cite them and the grounding check can verify any number in a narrative.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --------------------------------------------------------------------------- semantics


class MetricKind(StrEnum):
    REVENUE = "revenue"
    COST = "cost"
    PROFIT = "profit"
    VOLUME = "volume"
    OTHER = "other"


class Aggregation(StrEnum):
    SUM = "sum"
    MEAN = "mean"


class MetricSpec(Model):
    column: str
    kind: MetricKind = MetricKind.OTHER
    aggregation: Aggregation = Aggregation.SUM
    label: str | None = None

    @property
    def display(self) -> str:
        return self.label or self.column


class SemanticModel(Model):
    """Column roles for a dataset. Inferred heuristically, editable by the user."""

    time_column: str | None = None
    metrics: tuple[MetricSpec, ...] = ()
    dimensions: tuple[str, ...] = ()
    entity_column: str | None = None
    identifier_columns: tuple[str, ...] = ()

    def metric(self, kind: MetricKind) -> MetricSpec | None:
        return next((m for m in self.metrics if m.kind is kind), None)

    @property
    def primary_metric(self) -> MetricSpec | None:
        for kind in (MetricKind.REVENUE, MetricKind.PROFIT, MetricKind.VOLUME, MetricKind.COST):
            if (spec := self.metric(kind)) is not None:
                return spec
        return self.metrics[0] if self.metrics else None

    @property
    def metric_columns(self) -> tuple[str, ...]:
        return tuple(m.column for m in self.metrics)


# --------------------------------------------------------------------------- profiling


class ColumnType(StrEnum):
    NUMERIC = "numeric"
    DATETIME = "datetime"
    CATEGORICAL = "categorical"
    BOOLEAN = "boolean"
    TEXT = "text"


class ColumnProfile(Model):
    name: str
    source_name: str
    type: ColumnType
    null_ratio: float
    distinct_count: int
    sample_values: tuple[str, ...]
    imputed_count: int = 0
    imputation: str | None = None


class DataProfile(Model):
    row_count: int
    column_count: int
    duplicate_rows_removed: int
    missing_cells_before: int
    missing_cells_after: int
    columns: tuple[ColumnProfile, ...]
    issues: tuple[str, ...] = ()

    @property
    def is_valid(self) -> bool:
        return self.row_count > 0 and self.column_count > 0


# --------------------------------------------------------------------------- time series

Grain = Literal["day", "week", "month", "quarter", "year"]
Direction = Literal["up", "down", "flat"]


class SeriesPoint(Model):
    period: date
    value: float
    partial: bool = False


class TrendResult(Model):
    metric: str
    grain: Grain
    points: tuple[SeriesPoint, ...]
    slope_per_period: float
    change_pct_per_period: float
    total_change_pct: float
    p_value: float
    direction: Direction
    significant: bool


class PeriodComparison(Model):
    metric: str
    grain: Grain
    current_period: date
    previous_period: date
    current_value: float
    previous_value: float
    delta: float
    delta_pct: float | None
    direction: Direction
    excluded_partial_period: date | None = None


class ForecastPoint(Model):
    period: date
    value: float
    lower_80: float
    upper_80: float
    lower_95: float
    upper_95: float


class ForecastResult(Model):
    metric: str
    grain: Grain
    method: str
    horizon: tuple[ForecastPoint, ...]
    backtest_mape: float | None
    training_points: int
    seasonal: bool


# --------------------------------------------------------------------------- KPIs


class Kpi(Model):
    id: str
    label: str
    value: float
    unit: Literal["count", "currency", "percent", "number"] = "number"


class TargetStatus(StrEnum):
    ON_TARGET = "on_target"
    ABOVE = "above_target"
    BELOW = "below_target"


class TargetResult(Model):
    target_name: str
    metric: str
    actual: float
    target: float
    variance: float
    variance_pct: float | None
    status: TargetStatus


# --------------------------------------------------------------------------- concentration


class ConcentrationResult(Model):
    dimension: str
    metric: str
    category_count: int
    top_category: str
    top_share: float = Field(ge=0, le=1)
    top3_share: float = Field(ge=0, le=1)
    hhi: float = Field(ge=0, le=1)
    normalized_hhi: float = Field(ge=0, le=1)
    risk: Literal["low", "moderate", "high"]


# --------------------------------------------------------------------------- anomalies


class FeatureContribution(Model):
    feature: str
    robust_z: float


class RowAnomaly(Model):
    row_index: int
    score: float
    contributions: tuple[FeatureContribution, ...]
    values: dict[str, float | str | None]


class PeriodAnomaly(Model):
    metric: str
    period: date
    value: float
    expected: float
    robust_z: float


class AnomalyReport(Model):
    method: str
    features: tuple[str, ...]
    row_count: int
    anomaly_count: int
    anomaly_rate: float
    rows: tuple[RowAnomaly, ...]
    periods: tuple[PeriodAnomaly, ...] = ()

    @property
    def flagged_index(self) -> tuple[int, ...]:
        return tuple(r.row_index for r in self.rows)


# --------------------------------------------------------------------------- drivers / root cause


class SegmentContribution(Model):
    dimension: str
    value: str
    previous: float
    current: float
    delta: float
    share_of_change: float | None


class ChangeExplanation(Model):
    """Which dimension values explain a period-over-period change."""

    metric: str
    total_delta: float
    dimension: str
    explained_share: float
    contributors: tuple[SegmentContribution, ...]


class SegmentLift(Model):
    dimension: str
    value: str
    anomaly_share: float
    baseline_share: float
    lift: float


class MetricDriver(Model):
    metric: str
    correlation: float
    ci_low: float
    ci_high: float
    strength: Literal["weak", "moderate", "strong"]


class DriverAnalysis(Model):
    outcome: str
    drivers: tuple[MetricDriver, ...]
    note: str = "Correlational: these show association, not causation."


# --------------------------------------------------------------------------- customers


class RfmSegment(Model):
    segment: Literal["VIP", "Loyal", "Passive", "At-Risk"]
    entity_count: int
    avg_recency_days: float
    avg_frequency: float
    avg_monetary: float
    total_monetary: float


class LifecycleStage(Model):
    stage: Literal["New", "Active", "At-Risk", "Churned"]
    count: int
    share: float


class CustomerAnalysis(Model):
    entity_column: str
    entity_count: int
    rfm: tuple[RfmSegment, ...]
    lifecycle: tuple[LifecycleStage, ...]


# --------------------------------------------------------------------------- result


class Fact(Model):
    """A single citable number. IDs are stable across runs of the same dataset."""

    id: str
    label: str
    value: float


class AnalysisResult(Model):
    semantic_model: SemanticModel
    profile: DataProfile
    kpis: tuple[Kpi, ...] = ()
    trends: tuple[TrendResult, ...] = ()
    period_comparisons: tuple[PeriodComparison, ...] = ()
    forecasts: tuple[ForecastResult, ...] = ()
    targets: tuple[TargetResult, ...] = ()
    concentration: tuple[ConcentrationResult, ...] = ()
    anomalies: AnomalyReport | None = None
    change_explanations: tuple[ChangeExplanation, ...] = ()
    anomaly_segments: tuple[SegmentLift, ...] = ()
    drivers: DriverAnalysis | None = None
    customers: CustomerAnalysis | None = None
    facts: tuple[Fact, ...] = ()
    warnings: tuple[str, ...] = ()
