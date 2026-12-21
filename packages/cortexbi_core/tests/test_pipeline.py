from __future__ import annotations

import math
from functools import cache

import pandas as pd
import pytest

from cortexbi_core.analytics import AnalysisOptions, AnalysisResult, analyze
from cortexbi_core.analytics.models import MetricKind, MetricSpec, SemanticModel
from cortexbi_core.datasets import retail_sales, saas_subscriptions


@cache
def _retail() -> AnalysisResult:
    return analyze(retail_sales().frame, AnalysisOptions(targets={"revenue": 50_000_000}))


class TestAnalyze:
    def test_recovers_known_retail_signal(self) -> None:
        result = _retail()
        revenue_trend = next(t for t in result.trends if t.metric == "revenue")
        assert revenue_trend.direction == "up"
        assert revenue_trend.total_change_pct == pytest.approx(30, abs=10), "generator: ~15%/yr for 2 years"

        december = next(c for c in result.period_comparisons if c.metric == "revenue")
        assert (december.previous_period.month, december.current_period.month) == (11, 12)
        assert december.delta_pct == pytest.approx(25, abs=12), "generator: 25% December uplift"

        region = next(c for c in result.concentration if c.dimension == "region")
        assert region.top_category == "North"

        forecast = next(f for f in result.forecasts if f.metric == "revenue")
        assert forecast.backtest_mape is not None
        assert forecast.backtest_mape < 35

        (target,) = result.targets
        assert target.metric == "revenue"

    def test_facts_are_unique_finite_and_cover_sections(self) -> None:
        facts = _retail().facts
        ids = [f.id for f in facts]
        assert len(ids) == len(set(ids))
        assert all(math.isfinite(f.value) for f in facts)
        prefixes = {fid.split(".")[0] for fid in ids}
        assert {
            "kpi",
            "unit",
            "trend",
            "compare",
            "forecast",
            "target",
            "concentration",
            "anomalies",
        } <= prefixes
        assert {"change", "driver", "rfm", "lifecycle"} <= prefixes

    def test_result_round_trips_through_json(self) -> None:
        result = _retail()
        assert AnalysisResult.model_validate_json(result.model_dump_json()) == result

    def test_user_semantic_model_overrides_inference(self) -> None:
        frame = saas_subscriptions().frame
        model = SemanticModel(
            time_column="month",
            metrics=(MetricSpec(column="seats", kind=MetricKind.VOLUME),),
            dimensions=("region",),
        )
        result = analyze(frame, AnalysisOptions(semantic_model=model))
        assert result.semantic_model == model
        assert {t.metric for t in result.trends} == {"seats"}
        assert {c.dimension for c in result.concentration} == {"region"}
        assert result.customers is None

    def test_degrades_gracefully_without_dates(self) -> None:
        frame = pd.DataFrame({"region": list("ABCDE") * 4, "revenue": range(20)})
        result = analyze(frame)
        assert result.trends == ()
        assert any("No usable date column" in w for w in result.warnings)
        assert result.concentration

    def test_empty_input(self) -> None:
        result = analyze(pd.DataFrame())
        assert not result.profile.is_valid
        assert result.facts == ()

    def test_reports_progress_stages_in_order(self) -> None:
        stages: list[str] = []
        options = AnalysisOptions(progress=lambda stage, _msg: stages.append(stage))
        analyze(retail_sales(rows=500).frame, options)
        assert stages == ["profile", "kpis", "timeseries", "anomalies", "drivers"]
