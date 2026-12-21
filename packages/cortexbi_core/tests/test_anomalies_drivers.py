from __future__ import annotations

from datetime import date
from functools import cache

import numpy as np
import pandas as pd
import pytest

from cortexbi_core.analytics.anomalies import detect_period_anomalies, detect_row_anomalies
from cortexbi_core.analytics.customers import LifecycleWindows, customer_analysis
from cortexbi_core.analytics.drivers import anomaly_segments, explain_change, metric_drivers
from cortexbi_core.analytics.engine import AnalyticsEngine
from cortexbi_core.analytics.models import MetricSpec, PeriodComparison, SemanticModel, SeriesPoint
from cortexbi_core.analytics.pipeline import is_time_series
from cortexbi_core.analytics.profiling import prepare
from cortexbi_core.analytics.semantics import infer_semantic_model
from cortexbi_core.datasets import ALL_GENERATORS, SyntheticDataset


@cache
def _prepared(name: str) -> tuple[SyntheticDataset, pd.DataFrame, SemanticModel]:
    dataset = ALL_GENERATORS[name]()
    frame, profile = prepare(dataset.frame)
    return dataset, frame, infer_semantic_model(frame, profile)


class TestRowAnomaliesGolden:
    """Quality bars measured against seeded ground truth (legacy: see characterization snapshots)."""

    @pytest.mark.parametrize(
        ("name", "max_flagged"),
        [("retail_sales", 30), ("saas_subscriptions", 9), ("marketing_spend", 1)],
    )
    def test_finds_every_seeded_anomaly_with_few_false_alarms(self, name: str, max_flagged: int) -> None:
        dataset, frame, model = _prepared(name)
        report = detect_row_anomalies(frame, model)
        assert set(dataset.anomaly_index) <= set(report.flagged_index)
        assert report.anomaly_count <= max_flagged

    def test_seeded_anomalies_rank_first(self) -> None:
        """Contextual scoring: a 20x MRR glitch on Starter is normal for Enterprise globally."""
        dataset, frame, model = _prepared("saas_subscriptions")
        report = detect_row_anomalies(frame, model)
        top = {r.row_index for r in report.rows[: len(dataset.anomaly_index)]}
        assert top == set(dataset.anomaly_index)

    def test_explanations_name_the_broken_metric(self) -> None:
        _, frame, model = _prepared("retail_sales")
        report = detect_row_anomalies(frame, model)
        for row in report.rows:
            assert "revenue" in row.contributions[0].feature
            assert row.values["revenue"] is not None

    def test_sensitivity_is_monotonic(self) -> None:
        _, frame, model = _prepared("saas_subscriptions")
        low, medium, high = (
            set(detect_row_anomalies(frame, model, s).flagged_index) for s in ("low", "medium", "high")
        )
        assert low <= medium <= high

    def test_tiny_or_metricless_frames_are_safe(self) -> None:
        tiny = pd.DataFrame({"v": [1.0, 2.0]})
        assert detect_row_anomalies(tiny, SemanticModel(metrics=(MetricSpec(column="v"),))).anomaly_count == 0
        assert detect_row_anomalies(tiny, SemanticModel()).anomaly_count == 0


class TestPeriodAnomalies:
    def test_stl_finds_spikes_in_a_daily_series(self) -> None:
        rng = np.random.default_rng(7)
        days = pd.date_range("2025-01-01", periods=120, freq="D")
        weekly = np.where(days.day_of_week >= 5, 1.3, 1.0)
        values = 1000 * weekly + rng.normal(0, 20, len(days))
        values[[40, 90]] *= 3
        points = tuple(
            SeriesPoint(period=d.date(), value=float(v)) for d, v in zip(days, values, strict=True)
        )
        found = {p.period for p in detect_period_anomalies("m", points, season=7)}
        assert found == {days[40].date(), days[90].date()}

    def test_only_pre_aggregated_data_counts_as_time_series(self) -> None:
        _, retail, retail_model = _prepared("retail_sales")
        _, marketing, marketing_model = _prepared("marketing_spend")
        assert not is_time_series(retail, retail_model)
        assert is_time_series(marketing, marketing_model)


class TestDrivers:
    def test_explain_change_finds_the_segment(self) -> None:
        frame = pd.DataFrame(
            {
                "day": pd.to_datetime(["2025-01-10"] * 3 + ["2025-02-10"] * 3),
                "region": ["N", "S", "E"] * 2,
                "revenue": [100.0, 50, 50, 20, 52, 49],
            }
        )
        model = SemanticModel(
            time_column="day", metrics=(MetricSpec(column="revenue"),), dimensions=("region",)
        )
        comparison = PeriodComparison(
            metric="revenue",
            grain="month",
            current_period=date(2025, 2, 1),
            previous_period=date(2025, 1, 1),
            current_value=121,
            previous_value=200,
            delta=-79,
            delta_pct=-39.5,
            direction="down",
        )
        (explanation,) = explain_change(
            AnalyticsEngine.from_frame(frame), comparison, model.metrics[0], model
        )
        top = explanation.contributors[0]
        assert (top.value, top.delta) == ("N", -80.0)
        assert top.share_of_change == pytest.approx(80 / 79, abs=1e-3)

    def test_anomaly_segments_require_significance(self) -> None:
        frame = pd.DataFrame({"channel": ["A"] * 50 + ["B"] * 50})
        planted = tuple(range(10))  # all in channel A, base rate 50%
        (lift,) = anomaly_segments(frame, planted, ("channel",))
        assert (lift.value, lift.lift) == ("A", 2.0)
        assert anomaly_segments(frame, (0, 1, 50, 51), ("channel",)) == ()

    def test_retail_random_spikes_have_no_segment(self) -> None:
        dataset, frame, model = _prepared("retail_sales")
        assert anomaly_segments(frame, dataset.anomaly_index, model.dimensions) == ()

    def test_metric_drivers_have_confidence_intervals(self) -> None:
        _, frame, model = _prepared("marketing_spend")
        analysis = metric_drivers(frame, model)
        assert analysis is not None
        assert analysis.outcome == "revenue"
        for driver in analysis.drivers:
            assert driver.ci_low <= driver.correlation <= driver.ci_high
        assert "causation" in analysis.note


class TestCustomers:
    def test_windows_follow_purchase_cadence(self) -> None:
        _, frame, model = _prepared("retail_sales")
        assert model.entity_column
        assert model.time_column
        windows = LifecycleWindows.from_cadence(frame, model.entity_column, model.time_column)
        assert windows.churned_days > LifecycleWindows().churned_days

    def test_segments_partition_entities(self) -> None:
        _, frame, model = _prepared("retail_sales")
        analysis = customer_analysis(frame, model)
        assert analysis is not None
        assert sum(s.entity_count for s in analysis.rfm) == analysis.entity_count
        assert sum(s.count for s in analysis.lifecycle) == analysis.entity_count
        assert sum(s.share for s in analysis.lifecycle) == pytest.approx(1.0, abs=1e-3)
        churned = next(s for s in analysis.lifecycle if s.stage == "Churned")
        assert churned.share < 0.25, "cadence-aware windows; legacy called ~half the base churned"

    def test_requires_entity_and_time(self) -> None:
        _, frame, model = _prepared("marketing_spend")
        assert customer_analysis(frame, model) is None
