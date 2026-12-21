"""Forecasting with prediction intervals and a holdout backtest.

Replaces the legacy ``np.polyfit`` straight line (no uncertainty, no accuracy
measure) with a damped-trend ETS model (seasonal when there are at least two
full seasons), 80/95% prediction intervals, and a backtest MAPE on the last
few complete periods so every forecast states how wrong it has recently been.
Short series fall back to a linear model with residual-based intervals and say so.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.tsa.exponential_smoothing.ets import ETSModel

from .models import ForecastPoint, ForecastResult, Grain, SeriesPoint
from .timeseries import PANDAS_FREQ, SEASON_LENGTH

HORIZON = 3
MIN_ETS_POINTS = 8
MIN_POINTS = 4
_Z80 = float(stats.norm.ppf(0.9))
_Z95 = float(stats.norm.ppf(0.975))


def _fit_ets(y: np.ndarray, grain: Grain, horizon: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    """Return (mean, 80% band, 95% band, seasonal); each band is a 2xH lower/upper array."""
    season = SEASON_LENGTH[grain]
    seasonal = season is not None and len(y) >= 2 * season
    # get_prediction needs an indexed Series, not a bare ndarray.
    model = ETSModel(
        pd.Series(y),
        error="add",
        trend="add",
        damped_trend=True,
        seasonal="add" if seasonal else None,
        seasonal_periods=season if seasonal else None,
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = model.fit(disp=False)
        prediction = fit.get_prediction(start=len(y), end=len(y) + horizon - 1)
        frame80 = prediction.summary_frame(alpha=0.2)
        frame95 = prediction.summary_frame(alpha=0.05)
    mean = frame80["mean"].to_numpy(dtype=float)
    bounds = np.vstack(
        [
            frame80["pi_lower"].to_numpy(dtype=float),
            frame80["pi_upper"].to_numpy(dtype=float),
            frame95["pi_lower"].to_numpy(dtype=float),
            frame95["pi_upper"].to_numpy(dtype=float),
        ]
    )
    return mean, bounds[:2], bounds[2:], seasonal


def _fit_linear(y: np.ndarray, horizon: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    x = np.arange(len(y), dtype=float)
    slope, intercept = np.polyfit(x, y, deg=1)
    residual_sd = float(np.std(y - (slope * x + intercept), ddof=min(2, len(y) - 1)))
    future = np.arange(len(y), len(y) + horizon, dtype=float)
    mean = slope * future + intercept
    widen = np.sqrt(1 + np.arange(1, horizon + 1) / len(y))
    return (
        mean,
        np.vstack([mean - _Z80 * residual_sd * widen, mean + _Z80 * residual_sd * widen]),
        np.vstack([mean - _Z95 * residual_sd * widen, mean + _Z95 * residual_sd * widen]),
        False,
    )


_Prediction = tuple[np.ndarray, np.ndarray, np.ndarray, bool, str]


def _predict(y: np.ndarray, grain: Grain, horizon: int) -> _Prediction:
    if len(y) >= MIN_ETS_POINTS and not np.allclose(y, y[0]):
        try:
            mean, b80, b95, seasonal = _fit_ets(y, grain, horizon)
            if np.all(np.isfinite(mean)) and np.all(np.isfinite(b95)):
                return mean, b80, b95, seasonal, "ets_damped" + ("_seasonal" if seasonal else "")
        except (ValueError, np.linalg.LinAlgError):
            pass
    mean, b80, b95, seasonal = _fit_linear(y, horizon)
    return mean, b80, b95, seasonal, "linear"


def _backtest_mape(y: np.ndarray, grain: Grain) -> float | None:
    holdout = min(HORIZON, len(y) // 4)
    if holdout < 1 or len(y) - holdout < MIN_POINTS:
        return None
    mean, *_ = _predict(y[:-holdout], grain, holdout)
    actual = y[-holdout:]
    mask = actual != 0
    if not mask.any():
        return None
    return float(np.mean(np.abs((actual[mask] - mean[mask]) / actual[mask])) * 100)


def forecast(metric: str, grain: Grain, points: tuple[SeriesPoint, ...]) -> ForecastResult | None:
    complete = [p for p in points if not p.partial]
    if len(complete) < MIN_POINTS:
        return None

    y = np.array([p.value for p in complete], dtype=float)
    mean, band80, band95, seasonal, method = _predict(y, grain, HORIZON)
    if (y >= 0).all():  # a non-negative history (sales, counts) cannot forecast below zero
        mean, band80, band95 = np.maximum(mean, 0), np.maximum(band80, 0), np.maximum(band95, 0)

    last = pd.Timestamp(complete[-1].period)
    future = pd.date_range(last, periods=HORIZON + 1, freq=PANDAS_FREQ[grain])[1:]
    mape = _backtest_mape(y, grain)
    return ForecastResult(
        metric=metric,
        grain=grain,
        method=method,
        horizon=tuple(
            ForecastPoint(
                period=period.date(),
                value=round(float(mean[i]), 4),
                lower_80=round(float(band80[0, i]), 4),
                upper_80=round(float(band80[1, i]), 4),
                lower_95=round(float(band95[0, i]), 4),
                upper_95=round(float(band95[1, i]), 4),
            )
            for i, period in enumerate(future)
        ),
        backtest_mape=round(mape, 4) if mape is not None else None,
        training_points=len(y),
        seasonal=seasonal,
    )
