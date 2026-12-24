from __future__ import annotations

from datetime import date
from functools import cache

from cortexbi_core.analytics import AnalysisOptions, AnalysisResult, analyze
from cortexbi_core.analytics.alerts import AlertRules, detect_alerts
from cortexbi_core.analytics.models import (
    ConcentrationResult,
    ForecastPoint,
    ForecastResult,
    Kpi,
    PeriodAnomaly,
    PeriodComparison,
    SeriesPoint,
    TrendResult,
)
from cortexbi_core.datasets import retail_sales


@cache
def _retail() -> AnalysisResult:
    return analyze(retail_sales().frame, AnalysisOptions())


def _comparison(delta_pct: float) -> PeriodComparison:
    previous = 100_000.0
    current = previous * (1 + delta_pct / 100)
    return PeriodComparison(
        metric="revenue",
        grain="month",
        current_period=date(2025, 12, 1),
        previous_period=date(2025, 11, 1),
        current_value=current,
        previous_value=previous,
        delta=current - previous,
        delta_pct=delta_pct,
        direction="up" if delta_pct > 0 else "down",
    )


def test_real_analysis_raises_the_december_jump_with_its_driver() -> None:
    alerts = detect_alerts(_retail())
    change = next(a for a in alerts if a.kind == "change" and a.metric == "revenue")
    assert change.title.startswith("Revenue rose")
    assert "Dec 2025" in change.title
    assert "$" in change.body  # revenue is formatted as money
    assert change.fingerprint == "change:revenue:month:2025-12-01"
    # Most severe first, fingerprints unique (the API stores one alert per fingerprint).
    order = {"critical": 0, "warning": 1, "info": 2}
    assert [order[a.severity] for a in alerts] == sorted(order[a.severity] for a in alerts)
    assert len({a.fingerprint for a in alerts}) == len(alerts)


def test_change_thresholds_set_the_severity() -> None:
    base = _retail()
    for delta, expected in ((5.0, None), (-18.0, "warning"), (-45.0, "critical")):
        result = base.model_copy(
            update={"period_comparisons": (_comparison(delta),), "change_explanations": ()}
        )
        changes = [a for a in detect_alerts(result) if a.kind == "change"]
        if expected is None:
            assert changes == []
        else:
            assert changes[0].severity == expected
            assert "fell" in changes[0].title


def test_good_news_is_info_and_bad_news_is_a_warning() -> None:
    alerts = {a.metric: a for a in detect_alerts(_retail()) if a.kind == "change"}
    assert alerts["revenue"].title.startswith("Revenue rose")
    assert alerts["revenue"].severity == "info", "more revenue is good news"
    cost = _retail().model_copy(
        update={"period_comparisons": (_comparison(20.0).model_copy(update={"metric": "cost"}),)}
    )
    rising_cost = next(a for a in detect_alerts(cost) if a.kind == "change")
    assert rising_cost.severity == "warning", "rising cost is not"


def test_anomalous_period_and_forecast_drop() -> None:
    base = _retail()
    anomalies = base.anomalies
    assert anomalies is not None
    spike = PeriodAnomaly(
        metric="revenue", period=date(2025, 6, 1), value=900_000, expected=300_000, robust_z=7.2
    )
    trend = TrendResult(
        metric="revenue",
        grain="month",
        points=(
            SeriesPoint(period=date(2025, 11, 1), value=100.0),
            SeriesPoint(period=date(2025, 12, 1), value=200.0),
        ),
        slope_per_period=1,
        change_pct_per_period=1,
        total_change_pct=1,
        p_value=0.01,
        direction="up",
        significant=True,
    )
    forecast = ForecastResult(
        metric="revenue",
        grain="month",
        method="ets",
        horizon=(
            ForecastPoint(
                period=date(2026, 1, 1),
                value=150.0,
                lower_80=140.0,
                upper_80=160.0,
                lower_95=130.0,
                upper_95=170.0,
            ),
            ForecastPoint(
                period=date(2026, 2, 1),
                value=150.0,
                lower_80=140.0,
                upper_80=160.0,
                lower_95=130.0,
                upper_95=170.0,
            ),
        ),
        backtest_mape=8.0,
        training_points=24,
        seasonal=True,
    )
    result = base.model_copy(
        update={
            "anomalies": anomalies.model_copy(update={"periods": (spike,)}),
            "trends": (trend,),
            "forecasts": (forecast,),
        }
    )
    alerts = {a.kind: a for a in detect_alerts(result)}
    assert alerts["anomaly"].severity == "critical"
    assert "higher than the expected" in alerts["anomaly"].body
    assert alerts["forecast"].title == "Revenue is forecast to fall 25%"
    assert "Backtest error: 8%" in alerts["forecast"].body


def test_concentration_and_kpi_shift_since_last_run() -> None:
    base = _retail()
    risky = ConcentrationResult(
        dimension="region",
        metric="revenue",
        category_count=4,
        top_category="North",
        top_share=0.72,
        top3_share=0.95,
        hhi=0.55,
        normalized_hhi=0.4,
        risk="high",
    )
    previous = base.model_copy(
        update={
            "kpis": (Kpi(id="kpi.total.revenue", label="Total revenue", value=1_000_000, unit="currency"),)
        }
    )
    current = base.model_copy(
        update={
            "concentration": (risky,),
            "kpis": (Kpi(id="kpi.total.revenue", label="Total revenue", value=1_250_000, unit="currency"),),
        }
    )
    alerts = {a.kind: a for a in detect_alerts(current, previous)}
    assert alerts["concentration"].title == "72% of revenue comes from one region"
    assert alerts["shift"].title == "Total revenue changed +25% since the last analysis"
    assert alerts["shift"].body == "Now $1.2M, was $1.0M."
    assert "shift" not in {a.kind for a in detect_alerts(current)}  # no previous run, no shift


def test_rules_are_configurable() -> None:
    result = _retail().model_copy(update={"period_comparisons": (_comparison(-18.0),)})
    assert any(a.kind == "change" for a in detect_alerts(result))
    assert not any(a.kind == "change" for a in detect_alerts(result, rules=AlertRules(change_warning_pct=20)))
