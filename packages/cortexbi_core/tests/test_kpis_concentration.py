from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from abia.analysis import _build_target_tracking, _build_unit_economics
from abia.analysis import prepare_dataframe as legacy_prepare
from cortexbi_core.analytics.concentration import concentration, normalized_hhi
from cortexbi_core.analytics.engine import AnalyticsEngine
from cortexbi_core.analytics.kpis import headline_kpis, track_targets, unit_economics
from cortexbi_core.analytics.models import MetricSpec, SemanticModel, TargetStatus
from cortexbi_core.analytics.profiling import prepare
from cortexbi_core.analytics.semantics import infer_semantic_model

SAMPLE = Path(__file__).resolve().parents[3] / "legacy" / "data" / "sample_sales.csv"


@pytest.fixture(scope="module")
def sample() -> tuple[pd.DataFrame, SemanticModel]:
    processed, profile = prepare(pd.read_csv(SAMPLE))
    return processed, infer_semantic_model(processed, profile)


class TestParityWithLegacy:
    """Logic ported unchanged must produce identical numbers to legacy."""

    LABELS: ClassVar[dict[str, str]] = {
        "Average revenue per record": "unit.revenue_per_record",
        "Average cost per record": "unit.cost_per_record",
        "Average gross profit per record": "unit.gross_profit_per_record",
        "Revenue per unit": "unit.revenue_per_unit",
        "Cost per unit": "unit.cost_per_unit",
        "Gross margin percent": "unit.gross_margin_pct",
    }

    def test_unit_economics(self, sample: tuple[pd.DataFrame, SemanticModel]) -> None:
        frame, model = sample
        legacy_frame, _ = legacy_prepare(pd.read_csv(SAMPLE))
        legacy = {m["label"]: m["value"] for m in _build_unit_economics(legacy_frame)}
        ours = {k.id: k.value for k in unit_economics(frame, model)}
        assert {self.LABELS[label]: pytest.approx(value, abs=0.01) for label, value in legacy.items()} == ours

    def test_target_tracking(self, sample: tuple[pd.DataFrame, SemanticModel]) -> None:
        frame, model = sample
        targets = {"revenue": 500_000, "units": 300, "rows": 13, "nonexistent": 5}
        legacy_frame, _ = legacy_prepare(pd.read_csv(SAMPLE))
        legacy = {t["target_name"]: t for t in _build_target_tracking(legacy_frame, targets)}
        ours = {t.target_name: t for t in track_targets(frame, model, targets)}
        assert set(ours) == set(legacy) == {"revenue", "units", "rows"}
        for name, ported in ours.items():
            assert ported.actual == pytest.approx(legacy[name]["actual_value"])
            assert ported.variance_pct == pytest.approx(legacy[name]["variance_pct"], abs=0.01)
            assert ported.status.value == legacy[name]["status"]


class TestKpis:
    def test_headline_values_are_numbers_with_stable_ids(
        self, sample: tuple[pd.DataFrame, SemanticModel]
    ) -> None:
        frame, model = sample
        kpis = {k.id: k for k in headline_kpis(frame, model)}
        assert kpis["kpi.rows"].value == len(frame)
        assert kpis["kpi.total.revenue"].value == pytest.approx(frame["revenue"].sum())
        expected_margin = (frame["revenue"].sum() - frame["cost"].sum()) / frame["revenue"].sum() * 100
        assert kpis["kpi.gross_margin_pct"].value == pytest.approx(expected_margin, abs=1e-3)

    def test_on_target_tolerance(self, sample: tuple[pd.DataFrame, SemanticModel]) -> None:
        frame, model = sample
        total = float(frame["revenue"].sum())
        (result,) = track_targets(frame, model, {"revenue": total * 1.005})
        assert result.status is TargetStatus.ON_TARGET
        (zero,) = track_targets(frame, model, {"revenue": 0})
        assert zero.variance_pct is None


def _engine(categories: list[str], values: list[float]) -> AnalyticsEngine:
    return AnalyticsEngine.from_frame(pd.DataFrame({"dim": categories, "v": values}))


class TestConcentration:
    def test_even_split_is_low_risk(self) -> None:
        """Legacy: raw HHI floor is 1/n, so every 4-value dimension was 'high' risk."""
        (result,) = concentration(_engine(list("ABCD"), [25.0] * 4), ("dim",), MetricSpec(column="v"))
        assert result.hhi == pytest.approx(0.25)
        assert result.normalized_hhi == pytest.approx(0.0)
        assert result.risk == "low"

    def test_dominant_category_is_high_risk(self) -> None:
        (result,) = concentration(_engine(list("ABCD"), [70.0, 10, 10, 10]), ("dim",), MetricSpec(column="v"))
        assert result.top_category == "A"
        assert result.top_share == pytest.approx(0.7)
        assert result.risk == "high"

    def test_counts_rows_without_metric(self) -> None:
        (result,) = concentration(_engine(["A", "A", "B"], [0, 0, 0]), ("dim",), None)
        assert result.metric == "record_count"
        assert result.top_share == pytest.approx(2 / 3, abs=1e-4)

    @settings(max_examples=60, deadline=None)
    @given(st.lists(st.floats(0.01, 1e6), min_size=1, max_size=12))
    def test_bounds(self, values: list[float]) -> None:
        cats = [f"c{i}" for i in range(len(values))]
        (result,) = concentration(_engine(cats, values), ("dim",), MetricSpec(column="v"))
        assert 1 / len(values) - 1e-4 <= result.hhi <= 1.0  # outputs are rounded to 4 dp
        assert 0.0 <= result.normalized_hhi <= 1.0
        assert result.top_share <= result.top3_share <= 1.0
        assert result.top_share == pytest.approx(max(values) / sum(values), abs=1e-4)

    def test_normalized_hhi_extremes(self) -> None:
        assert normalized_hhi(1.0, 5) == pytest.approx(1.0)
        assert normalized_hhi(0.2, 5) == pytest.approx(0.0)
        assert normalized_hhi(1.0, 1) == 1.0
        assert np.isclose(normalized_hhi(0.5, 2), 0.0)
