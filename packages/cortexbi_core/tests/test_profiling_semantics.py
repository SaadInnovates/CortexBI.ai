from __future__ import annotations

import numpy as np
import pandas as pd
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.extra.pandas import column, data_frames

from cortexbi_core.analytics.models import Aggregation, ColumnProfile, ColumnType, DataProfile, MetricKind
from cortexbi_core.analytics.profiling import UNKNOWN, prepare
from cortexbi_core.analytics.semantics import infer_semantic_model, metric_kind


def _profile_by_name(profile: DataProfile) -> dict[str, ColumnProfile]:
    return {c.name: c for c in profile.columns}


class TestPrepare:
    def test_names_are_sanitized_and_deduplicated(self) -> None:
        frame = pd.DataFrame([[1, 2, 3]], columns=["Order Date", "order-date", "  "])
        processed, profile = prepare(frame)
        assert list(processed.columns) == ["order_date", "order_date_2", "column_3"]
        assert [c.source_name for c in profile.columns] == ["Order Date", "order-date", "  "]

    def test_types_are_inferred_from_text(self) -> None:
        frame = pd.DataFrame(
            {
                "amount": ["1,200", "3,400.50", "99", "12"],
                "when": ["2025-01-01", "2025-02-01", "2025-03-01", "2025-04-01"],
                "active": ["yes", "no", "Yes", "NO"],
                "region": ["North", "South", "East", "West"],
            }
        )
        processed, profile = prepare(frame)
        types = {c.name: c.type for c in profile.columns}
        assert types == {
            "amount": ColumnType.NUMERIC,
            "when": ColumnType.DATETIME,
            "active": ColumnType.BOOLEAN,
            "region": ColumnType.CATEGORICAL,
        }
        assert processed["amount"].tolist() == [1200.0, 3400.5, 99.0, 12.0]

    def test_numeric_gaps_are_not_invented(self) -> None:
        """Legacy median-filled revenue gaps, inflating totals; v2 leaves them missing."""
        frame = pd.DataFrame({"revenue": [100.0, None, 300.0, None], "region": ["a", None, "b", "c"]})
        processed, profile = prepare(frame)
        assert processed["revenue"].sum() == 400.0
        assert processed["revenue"].isna().sum() == 2
        assert any("revenue: 2 missing" in issue for issue in profile.issues)

    def test_categorical_gaps_are_explicit_and_recorded(self) -> None:
        frame = pd.DataFrame({"region": ["a", None, "", "b"], "x": [1, 2, 3, 4]})
        processed, profile = prepare(frame)
        assert processed["region"].tolist() == ["a", UNKNOWN, UNKNOWN, "b"]
        region = _profile_by_name(profile)["region"]
        assert region.imputed_count == 2
        assert region.imputation is not None

    def test_duplicates_removed_and_no_generated_columns(self) -> None:
        frame = pd.DataFrame({"d": ["2025-01-01"] * 3 + ["2025-02-01"], "v": [1, 1, 1, 2]})
        processed, profile = prepare(frame)
        assert profile.duplicate_rows_removed == 2
        assert len(processed) == 2
        assert list(processed.columns) == ["d", "v"], "no _year/_month/_quarter leakage"

    def test_empty_frame_is_invalid(self) -> None:
        _, profile = prepare(pd.DataFrame())
        assert not profile.is_valid

    @settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(
        data_frames(
            [
                column("num", elements=st.one_of(st.none(), st.floats(-1e6, 1e6, allow_nan=False))),
                column("cat", elements=st.one_of(st.none(), st.sampled_from(["a", "b", "", " c "]))),
            ]
        )
    )
    def test_prepare_invariants(self, frame: pd.DataFrame) -> None:
        processed, profile = prepare(frame)
        assert len(processed) <= len(frame)
        assert profile.row_count == len(processed)
        for col in profile.columns:
            if col.type in (ColumnType.CATEGORICAL, ColumnType.TEXT):
                assert processed[col.name].notna().all()


class TestSemantics:
    def test_metric_kind_uses_tokens_not_substrings(self) -> None:
        assert metric_kind("discount") is MetricKind.OTHER  # legacy: "count" -> volume
        assert metric_kind("units_sold") is MetricKind.VOLUME
        assert metric_kind("net_revenue") is MetricKind.REVENUE
        assert metric_kind("mrr") is MetricKind.REVENUE
        assert metric_kind("expenses") is MetricKind.COST

    def test_roles_on_order_level_data(self) -> None:
        rng = np.random.default_rng(0)
        n = 200
        frame = pd.DataFrame(
            {
                "order_id": [f"O-{i}" for i in range(n)],
                "order_date": pd.date_range("2025-01-01", periods=n, freq="D").astype(str),
                "customer_id": [f"C-{i % 40}" for i in range(n)],
                "customer_segment": rng.choice(["SMB", "Enterprise"], n),
                "region": rng.choice(["N", "S", "E"], n),
                "revenue": rng.uniform(10, 100, n),
                "conversion_rate": rng.uniform(0, 1, n),
                "row_number": np.arange(1, n + 1),
            }
        )
        processed, profile = prepare(frame)
        model = infer_semantic_model(processed, profile)

        assert model.time_column == "order_date"
        assert model.entity_column == "customer_id"
        assert "order_id" in model.identifier_columns
        assert "customer_segment" in model.dimensions, "a segment is a dimension, not the entity"
        assert set(model.dimensions) == {"customer_segment", "region"}
        metrics = {m.column: m for m in model.metrics}
        assert "row_number" not in metrics, "sequential integers are identifiers, not metrics"
        assert metrics["conversion_rate"].aggregation is Aggregation.MEAN
        assert model.primary_metric is not None
        assert model.primary_metric.column == "revenue"
