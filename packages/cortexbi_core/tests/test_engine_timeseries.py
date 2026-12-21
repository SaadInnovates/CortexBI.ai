from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from cortexbi_core.analytics.engine import AnalyticsEngine, quote_ident
from cortexbi_core.analytics.forecast import forecast
from cortexbi_core.analytics.models import Aggregation, MetricSpec, SeriesPoint
from cortexbi_core.analytics.timeseries import (
    build_series,
    choose_grain,
    compare_periods,
    native_gap_days,
    trend,
)


def _daily(start: str, end: str, value: float = 10.0) -> pd.DataFrame:
    days = pd.date_range(start, end, freq="D")
    return pd.DataFrame(
        {"day": days, "amount": value, "region": ["N", "S"] * (len(days) // 2) + ["N"] * (len(days) % 2)}
    )


def _points(values: list[float], start: str = "2024-01-01", freq: str = "MS") -> tuple[SeriesPoint, ...]:
    periods = pd.date_range(start, periods=len(values), freq=freq)
    return tuple(SeriesPoint(period=p.date(), value=v) for p, v in zip(periods, values, strict=True))


class TestEngine:
    def test_time_series_matches_pandas(self) -> None:
        frame = _daily("2025-01-01", "2025-03-31")
        engine = AnalyticsEngine.from_frame(frame)
        monthly = engine.time_series("day", "amount", Aggregation.SUM, "month")
        expected = frame.groupby(frame["day"].dt.to_period("M"))["amount"].sum().tolist()
        assert monthly["value"].tolist() == expected
        assert engine.row_count() == len(frame)

    def test_identifiers_are_quoted(self) -> None:
        frame = pd.DataFrame({'we"ird; DROP TABLE x': ["a", "b", "a"], "v": [1, 2, 3]})
        engine = AnalyticsEngine.from_frame(frame)
        totals = engine.totals_by('we"ird; DROP TABLE x', "v", Aggregation.SUM)
        assert dict(zip(totals["category"], totals["value"], strict=True)) == {"a": 4, "b": 2}
        assert quote_ident('a"b') == '"a""b"'

    def test_rejects_unknown_grain(self) -> None:
        engine = AnalyticsEngine.from_frame(_daily("2025-01-01", "2025-01-10"))
        with pytest.raises(ValueError, match="grain"):
            engine.time_series("day", "amount", Aggregation.SUM, "fortnight")  # type: ignore[arg-type]

    def test_totals_for_two_periods(self) -> None:
        frame = _daily("2025-01-01", "2025-02-28")
        engine = AnalyticsEngine.from_frame(frame)
        table = engine.totals_by_for_periods(
            dimension="region",
            metric="amount",
            aggregation=Aggregation.SUM,
            time_column="day",
            grain="month",
            periods=(date(2025, 1, 1), date(2025, 2, 1)),
        )
        assert table["previous"].sum() == 310.0
        assert table["current"].sum() == 280.0

    def test_from_parquet(self, tmp_path: Path) -> None:
        path = tmp_path / "data.parquet"
        con = duckdb.connect()
        con.register("src", _daily("2025-01-01", "2025-01-31"))
        con.execute(f"COPY src TO '{path.as_posix()}' (FORMAT PARQUET)")
        engine = AnalyticsEngine.from_parquet(path)
        assert engine.row_count() == 31


class TestTimeSeries:
    def test_grain_respects_native_granularity_and_span(self) -> None:
        start = pd.Timestamp("2024-01-01")
        assert choose_grain(start, pd.Timestamp("2024-01-20"), 1.0) == "day"
        assert choose_grain(start, pd.Timestamp("2024-06-30"), 1.0) == "week"
        assert choose_grain(start, pd.Timestamp("2025-12-31"), 1.0) == "month"
        assert choose_grain(start, pd.Timestamp("2024-06-30"), 31.0) == "month", "never finer than the data"

    def test_partial_last_period_is_flagged_and_excluded(self) -> None:
        """Legacy compared a half-finished month to a full one and reported a fake ~50% drop."""
        frame = _daily("2025-01-01", "2025-03-15")
        engine = AnalyticsEngine.from_frame(frame)
        bounds = engine.date_bounds("day")
        assert bounds is not None
        points = build_series(
            engine,
            time_column="day",
            metric=MetricSpec(column="amount"),
            grain="month",
            bounds=bounds,
            native_gap=native_gap_days(engine.distinct_dates("day")),
        )
        assert [p.partial for p in points] == [False, False, True]
        comparison = compare_periods("amount", "month", points)
        assert comparison is not None
        assert comparison.current_period == date(2025, 2, 1)
        assert comparison.excluded_partial_period == date(2025, 3, 1)

    def test_empty_buckets_are_zero_filled(self) -> None:
        frame = pd.DataFrame({"day": pd.to_datetime(["2025-01-05", "2025-03-05"]), "amount": [1.0, 2.0]})
        engine = AnalyticsEngine.from_frame(frame)
        bounds = engine.date_bounds("day")
        assert bounds is not None
        points = build_series(
            engine,
            time_column="day",
            metric=MetricSpec(column="amount"),
            grain="month",
            bounds=bounds,
            native_gap=1,
        )
        assert [p.value for p in points] == [1.0, 0.0, 2.0]

    def test_trend_requires_significance(self) -> None:
        rising = trend("m", "month", _points([100 + 10 * i for i in range(12)]))
        assert rising is not None
        assert rising.direction == "up"
        assert rising.significant
        rng = np.random.default_rng(1)
        noise = trend("m", "month", _points(list(100 + rng.normal(0, 5, 12))))
        assert noise is not None
        assert noise.direction == "flat"
        assert trend("m", "month", _points([1.0, 2.0, 3.0])) is None


class TestForecast:
    def test_intervals_are_ordered_and_contain_point(self) -> None:
        result = forecast("m", "month", _points([100 + 5 * i for i in range(24)]))
        assert result is not None
        for p in result.horizon:
            assert p.lower_95 <= p.lower_80 <= p.value <= p.upper_80 <= p.upper_95

    def test_seasonal_model_on_seasonal_series(self) -> None:
        values = [1000 + 300 * np.sin(2 * np.pi * i / 12) + 5 * i for i in range(36)]
        result = forecast("m", "month", _points(values))
        assert result is not None
        assert result.seasonal
        assert result.backtest_mape is not None
        assert result.backtest_mape < 10

    def test_short_series_falls_back_to_linear(self) -> None:
        result = forecast("m", "month", _points([10.0, 12.0, 13.0, 15.0, 16.0]))
        assert result is not None
        assert result.method == "linear"

    def test_non_negative_history_never_forecasts_negative(self) -> None:
        result = forecast("m", "month", _points([50.0, 40.0, 30.0, 20.0, 10.0, 5.0, 2.0, 1.0, 0.5]))
        assert result is not None
        assert all(p.lower_95 >= 0 and p.value >= 0 for p in result.horizon)

    def test_partial_points_are_not_trained_on(self) -> None:
        points = (*_points([100.0] * 10), SeriesPoint(period=date(2024, 11, 1), value=1.0, partial=True))
        result = forecast("m", "month", points)
        assert result is not None
        assert result.training_points == 10
