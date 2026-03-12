from __future__ import annotations

import re
from typing import Any

import numpy as np
import pandas as pd
from pandas.tseries.offsets import MonthEnd
from sklearn.ensemble import IsolationForest


METRIC_HINTS: dict[str, tuple[str, ...]] = {
    "revenue": ("revenue", "sales", "amount", "turnover", "gmv", "income"),
    "cost": ("cost", "expense", "spend", "cogs", "budget"),
    "profit": ("profit", "margin", "earnings"),
    "volume": ("units", "quantity", "orders", "volume", "count"),
}

ENTITY_ID_HINTS: tuple[str, ...] = (
    "customer_id",
    "customer",
    "client_id",
    "client",
    "account_id",
    "account",
    "user_id",
    "user",
    "member_id",
    "member",
)


def make_serializable(value: Any) -> Any:
    if isinstance(value, (np.integer, np.floating)):
        return value.item()
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, np.datetime64):
        return pd.Timestamp(value).isoformat()
    if pd.isna(value):
        return None
    return value


def serialize_records(frame: pd.DataFrame, limit: int = 20) -> list[dict[str, Any]]:
    if frame.empty:
        return []

    serialized: list[dict[str, Any]] = []
    for record in frame.head(limit).to_dict(orient="records"):
        serialized.append({key: make_serializable(value) for key, value in record.items()})
    return serialized


def sanitize_column_name(name: Any, index: int) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z]+", "_", str(name).strip().lower()).strip("_")
    return cleaned or f"column_{index + 1}"


def detect_schema(frame: pd.DataFrame) -> dict[str, Any]:
    schema_columns: list[dict[str, Any]] = []
    for column in frame.columns:
        series = frame[column]
        non_null = series.dropna()
        schema_columns.append(
            {
                "name": str(column),
                "dtype": str(series.dtype),
                "null_ratio": round(float(series.isna().mean()), 4),
                "unique_values": int(non_null.nunique()),
                "sample_values": [make_serializable(value) for value in non_null.head(3).tolist()],
            }
        )

    return {
        "column_count": int(frame.shape[1]),
        "row_count": int(frame.shape[0]),
        "columns": schema_columns,
    }


def validate_dataframe(frame: pd.DataFrame) -> dict[str, Any]:
    empty_columns = [str(column) for column in frame.columns if frame[column].isna().all()]
    duplicate_rows = int(frame.duplicated().sum())
    issues: list[str] = []

    if frame.empty:
        issues.append("The input dataset is empty.")
    if frame.shape[1] == 0:
        issues.append("The input dataset has no usable columns.")
    if empty_columns:
        issues.append(f"{len(empty_columns)} columns are entirely empty.")
    if duplicate_rows:
        issues.append(f"{duplicate_rows} duplicate rows were detected before processing.")

    return {
        "is_valid": not frame.empty and frame.shape[1] > 0,
        "row_count": int(frame.shape[0]),
        "column_count": int(frame.shape[1]),
        "duplicate_rows": duplicate_rows,
        "empty_columns": empty_columns,
        "issues": issues,
    }


def prepare_dataframe(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    processed = frame.copy()
    missing_before = int(processed.isna().sum().sum())

    renamed_columns: dict[str, str] = {}
    seen_names: dict[str, int] = {}
    for index, column in enumerate(processed.columns):
        base_name = sanitize_column_name(column, index)
        count = seen_names.get(base_name, 0)
        seen_names[base_name] = count + 1
        renamed_columns[str(column)] = base_name if count == 0 else f"{base_name}_{count + 1}"
    processed = processed.rename(columns=renamed_columns)

    conversion_notes: list[str] = []
    for column in processed.columns:
        series = processed[column]
        if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
            string_values = series.astype("string").str.strip()
            numeric_values = pd.to_numeric(string_values.str.replace(",", "", regex=False), errors="coerce")
            if numeric_values.notna().mean() >= 0.85 and numeric_values.notna().sum() >= 3:
                processed[column] = numeric_values
                conversion_notes.append(f"Converted {column} to numeric.")
                continue

            datetime_values = pd.to_datetime(string_values, errors="coerce", format="mixed")
            if datetime_values.notna().mean() >= 0.85 and datetime_values.notna().sum() >= 3:
                processed[column] = datetime_values
                conversion_notes.append(f"Converted {column} to datetime.")

    duplicates_removed = int(processed.duplicated().sum())
    processed = processed.drop_duplicates().reset_index(drop=True)

    numeric_columns = processed.select_dtypes(include=["number"]).columns.tolist()
    datetime_columns = processed.select_dtypes(include=["datetime", "datetimetz"]).columns.tolist()
    categorical_columns = [
        column
        for column in processed.columns
        if column not in numeric_columns and column not in datetime_columns
    ]

    for column in numeric_columns:
        if processed[column].isna().any():
            fill_value = float(processed[column].median()) if processed[column].notna().any() else 0.0
            processed[column] = processed[column].fillna(fill_value)

    for column in datetime_columns:
        if processed[column].isna().any():
            processed[column] = processed[column].ffill().bfill()

    for column in categorical_columns:
        string_values = processed[column].astype("string").str.strip()
        non_blank = string_values.replace("", pd.NA).dropna()
        fill_value = non_blank.mode().iloc[0] if not non_blank.empty else "Unknown"
        processed[column] = string_values.replace("", pd.NA).fillna(fill_value)

    generated_features: list[str] = []
    for column in datetime_columns[:2]:
        processed[f"{column}_year"] = processed[column].dt.year
        processed[f"{column}_month"] = processed[column].dt.month
        processed[f"{column}_quarter"] = processed[column].dt.quarter
        generated_features.extend(
            [f"{column}_year", f"{column}_month", f"{column}_quarter"]
        )

    missing_after = int(processed.isna().sum().sum())
    numeric_columns = processed.select_dtypes(include=["number"]).columns.tolist()
    datetime_columns = processed.select_dtypes(include=["datetime", "datetimetz"]).columns.tolist()
    categorical_columns = [
        column
        for column in processed.columns
        if column not in numeric_columns and column not in datetime_columns
    ]

    summary = {
        "renamed_columns": renamed_columns,
        "conversion_notes": conversion_notes,
        "duplicates_removed": duplicates_removed,
        "missing_values_before": missing_before,
        "missing_values_after": missing_after,
        "generated_features": generated_features,
        "numeric_columns": numeric_columns,
        "datetime_columns": datetime_columns,
        "categorical_columns": categorical_columns,
        "row_count_after_processing": int(processed.shape[0]),
        "column_count_after_processing": int(processed.shape[1]),
    }
    return processed, summary


def _matching_columns(columns: list[str], hints: tuple[str, ...]) -> list[str]:
    return [column for column in columns if any(hint in column for hint in hints)]


def identify_business_columns(frame: pd.DataFrame) -> dict[str, str | None]:
    numeric_columns = frame.select_dtypes(include=["number"]).columns.tolist()
    business_columns: dict[str, str | None] = {}
    for label, hints in METRIC_HINTS.items():
        matches = _matching_columns(numeric_columns, hints)
        business_columns[label] = matches[0] if matches else None
    return business_columns


def infer_entity_id_column(frame: pd.DataFrame) -> str | None:
    categorical_columns = frame.select_dtypes(exclude=["number", "datetime", "datetimetz"]).columns.tolist()
    for hint in ENTITY_ID_HINTS:
        for column in categorical_columns:
            if hint in column.lower():
                return column
    return None


def prioritized_metric_columns(frame: pd.DataFrame, limit: int = 2) -> list[str]:
    numeric_columns = frame.select_dtypes(include=["number"]).columns.tolist()
    business_columns = identify_business_columns(frame)
    prioritized_columns = [
        column
        for column in [
            business_columns.get("revenue"),
            business_columns.get("cost"),
            business_columns.get("profit"),
            business_columns.get("volume"),
        ]
        if column
    ]
    fallback_columns = [column for column in numeric_columns if column not in prioritized_columns]
    return (prioritized_columns + fallback_columns)[:limit]


def primary_datetime_column(frame: pd.DataFrame) -> str | None:
    datetime_columns = frame.select_dtypes(include=["datetime", "datetimetz"]).columns.tolist()
    return datetime_columns[0] if datetime_columns else None


def infer_time_frequency(series: pd.Series) -> str | None:
    if series.empty:
        return None
    period_span = series.max() - series.min()
    if pd.isna(period_span):
        return None
    return "ME" if period_span.days > 90 else "W" if period_span.days > 30 else "D"


def advance_period(value: pd.Timestamp, frequency: str | None) -> pd.Timestamp:
    if frequency == "ME":
        return value + MonthEnd(1)
    if frequency == "W":
        return value + pd.Timedelta(weeks=1)
    return value + pd.Timedelta(days=1)


def format_metric(value: float) -> str:
    magnitude = abs(value)
    if magnitude >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f}B"
    if magnitude >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    if magnitude >= 1_000:
        return f"{value / 1_000:.2f}K"
    return f"{value:.2f}"


def build_headline_metrics(frame: pd.DataFrame) -> list[dict[str, str]]:
    metrics = [
        {"label": "Rows", "value": f"{len(frame):,}"},
        {"label": "Columns", "value": str(len(frame.columns))},
    ]

    business_columns = identify_business_columns(frame)
    revenue_column = business_columns.get("revenue")
    cost_column = business_columns.get("cost")
    profit_column = business_columns.get("profit")
    volume_column = business_columns.get("volume")

    if revenue_column:
        metrics.append(
            {
                "label": f"Total {revenue_column}",
                "value": format_metric(float(frame[revenue_column].sum())),
            }
        )
    if cost_column:
        metrics.append(
            {
                "label": f"Total {cost_column}",
                "value": format_metric(float(frame[cost_column].sum())),
            }
        )
    if volume_column:
        metrics.append(
            {
                "label": f"Total {volume_column}",
                "value": format_metric(float(frame[volume_column].sum())),
            }
        )

    if revenue_column and cost_column:
        total_revenue = float(frame[revenue_column].sum())
        total_cost = float(frame[cost_column].sum())
        margin = 0.0 if total_revenue == 0 else ((total_revenue - total_cost) / total_revenue) * 100
        metrics.append({"label": "Estimated margin", "value": f"{margin:.1f}%"})
    elif profit_column:
        metrics.append(
            {
                "label": f"Total {profit_column}",
                "value": format_metric(float(frame[profit_column].sum())),
            }
        )

    return metrics[:6]


def _build_numeric_summary(frame: pd.DataFrame) -> list[dict[str, Any]]:
    numeric_frame = frame.select_dtypes(include=["number"])
    if numeric_frame.empty:
        return []

    summary_frame = numeric_frame.describe().transpose().reset_index().rename(columns={"index": "column"})
    return serialize_records(summary_frame)


def _build_correlations(frame: pd.DataFrame) -> list[dict[str, Any]]:
    numeric_columns = frame.select_dtypes(include=["number"]).columns.tolist()
    if len(numeric_columns) < 2:
        return []

    correlation_matrix = frame[numeric_columns].corr().abs()
    pairs: list[dict[str, Any]] = []
    for index, left in enumerate(numeric_columns):
        for right in numeric_columns[index + 1 :]:
            score = correlation_matrix.loc[left, right]
            if not np.isnan(score):
                pairs.append(
                    {
                        "left": left,
                        "right": right,
                        "correlation": round(float(score), 3),
                    }
                )
    pairs.sort(key=lambda item: item["correlation"], reverse=True)
    return pairs[:5]


def _build_trends(frame: pd.DataFrame) -> list[dict[str, Any]]:
    time_column = primary_datetime_column(frame)
    metric_columns = prioritized_metric_columns(frame, limit=2)
    if not time_column or not metric_columns:
        return []

    frequency = infer_time_frequency(frame[time_column])
    if frequency is None:
        return []
    trends: list[dict[str, Any]] = []

    for metric_column in metric_columns:
        trend_frame = (
            frame[[time_column, metric_column]]
            .dropna()
            .sort_values(time_column)
            .groupby(pd.Grouper(key=time_column, freq=frequency))[metric_column]
            .sum()
            .reset_index()
            .dropna()
        )

        if len(trend_frame) < 3:
            continue

        first_value = float(trend_frame[metric_column].iloc[0])
        last_value = float(trend_frame[metric_column].iloc[-1])
        change_pct = 0.0 if first_value == 0 else ((last_value - first_value) / abs(first_value)) * 100
        direction = "upward" if change_pct > 5 else "downward" if change_pct < -5 else "stable"
        trends.append(
            {
                "time_column": time_column,
                "metric_column": metric_column,
                "frequency": frequency,
                "direction": direction,
                "change_pct": round(change_pct, 2),
                "points": [
                    {
                        "period": make_serializable(value),
                        "value": make_serializable(metric),
                    }
                    for value, metric in zip(trend_frame[time_column], trend_frame[metric_column])
                ],
            }
        )
    return trends


def _build_category_breakdowns(frame: pd.DataFrame) -> dict[str, list[dict[str, Any]]]:
    categorical_columns = frame.select_dtypes(exclude=["number", "datetime", "datetimetz"]).columns.tolist()
    breakdowns: dict[str, list[dict[str, Any]]] = {}
    for column in categorical_columns[:4]:
        counts = frame[column].value_counts(dropna=False).head(5).reset_index()
        counts.columns = [column, "count"]
        breakdowns[column] = serialize_records(counts)
    return breakdowns


def _build_period_comparison(frame: pd.DataFrame) -> list[dict[str, Any]]:
    time_column = primary_datetime_column(frame)
    metric_columns = prioritized_metric_columns(frame, limit=3)
    if not time_column or not metric_columns:
        return []

    frequency = infer_time_frequency(frame[time_column])
    if frequency is None:
        return []

    comparisons: list[dict[str, Any]] = []
    for metric_column in metric_columns:
        comparison_frame = (
            frame[[time_column, metric_column]]
            .dropna()
            .sort_values(time_column)
            .groupby(pd.Grouper(key=time_column, freq=frequency))[metric_column]
            .sum()
            .reset_index()
            .dropna()
        )
        if len(comparison_frame) < 2:
            continue

        previous_row = comparison_frame.iloc[-2]
        current_row = comparison_frame.iloc[-1]
        previous_value = float(previous_row[metric_column])
        current_value = float(current_row[metric_column])
        delta = current_value - previous_value
        delta_pct = 0.0 if previous_value == 0 else (delta / abs(previous_value)) * 100
        comparisons.append(
            {
                "metric_column": metric_column,
                "time_column": time_column,
                "frequency": frequency,
                "current_period": make_serializable(current_row[time_column]),
                "previous_period": make_serializable(previous_row[time_column]),
                "current_value": round(current_value, 4),
                "previous_value": round(previous_value, 4),
                "delta": round(delta, 4),
                "delta_pct": round(delta_pct, 2),
                "direction": "up" if delta > 0 else "down" if delta < 0 else "flat",
            }
        )
    return comparisons


def _build_concentration_analysis(frame: pd.DataFrame) -> list[dict[str, Any]]:
    categorical_columns = frame.select_dtypes(exclude=["number", "datetime", "datetimetz"]).columns.tolist()
    metric_columns = prioritized_metric_columns(frame, limit=1)
    if not categorical_columns:
        return []

    metric_column = metric_columns[0] if metric_columns else None
    concentration: list[dict[str, Any]] = []
    for column in categorical_columns[:3]:
        if metric_column:
            grouped = (
                frame.groupby(column, dropna=False)[metric_column]
                .sum()
                .reset_index(name="value")
                .sort_values("value", ascending=False)
            )
        else:
            grouped = (
                frame.groupby(column, dropna=False)
                .size()
                .reset_index(name="value")
                .sort_values("value", ascending=False)
            )
        if grouped.empty:
            continue

        total_value = float(grouped["value"].sum())
        if total_value <= 0:
            continue

        top_value = float(grouped.iloc[0]["value"])
        top3_value = float(grouped.head(3)["value"].sum())
        shares = grouped["value"] / total_value
        hhi = float((shares.pow(2)).sum())
        top_category = grouped.iloc[0][column]
        top_share = top_value / total_value
        top3_share = top3_value / total_value
        risk_level = "high" if top_share >= 0.5 or hhi >= 0.25 else "moderate" if top_share >= 0.35 or hhi >= 0.18 else "low"
        concentration.append(
            {
                "dimension": column,
                "metric_column": metric_column or "record_count",
                "top_category": make_serializable(top_category),
                "top_share": round(top_share, 4),
                "top3_share": round(top3_share, 4),
                "hhi": round(hhi, 4),
                "risk_level": risk_level,
            }
        )
    return concentration


def _build_forecast_analysis(frame: pd.DataFrame) -> list[dict[str, Any]]:
    forecasts: list[dict[str, Any]] = []
    for trend in _build_trends(frame):
        points = trend.get("points", [])
        if len(points) < 3:
            continue

        values = np.array([float(point["value"]) for point in points], dtype=float)
        x_values = np.arange(len(values), dtype=float)
        slope, intercept = np.polyfit(x_values, values, deg=1)
        projected_value = max(float(slope * len(values) + intercept), 0.0)
        fitted_values = slope * x_values + intercept
        total_variance = float(np.sum((values - values.mean()) ** 2))
        residual_variance = float(np.sum((values - fitted_values) ** 2))
        fit_score = 0.0 if total_variance == 0 else max(0.0, 1 - (residual_variance / total_variance))
        last_period = pd.to_datetime(points[-1]["period"])
        next_period = advance_period(last_period, str(trend.get("frequency") or "D"))
        forecasts.append(
            {
                "metric_column": trend["metric_column"],
                "frequency": trend.get("frequency"),
                "current_value": round(float(values[-1]), 4),
                "forecast_value": round(projected_value, 4),
                "projected_change_pct": round(0.0 if values[-1] == 0 else ((projected_value - values[-1]) / abs(values[-1])) * 100, 2),
                "next_period": make_serializable(next_period),
                "fit_score": round(fit_score, 3),
                "confidence": "high" if fit_score >= 0.8 else "moderate" if fit_score >= 0.5 else "low",
            }
        )
    return forecasts


def _build_unit_economics(frame: pd.DataFrame) -> list[dict[str, Any]]:
    business_columns = identify_business_columns(frame)
    revenue_column = business_columns.get("revenue")
    cost_column = business_columns.get("cost")
    volume_column = business_columns.get("volume")
    profit_column = business_columns.get("profit")
    metrics: list[dict[str, Any]] = []

    row_count = max(len(frame.index), 1)
    if revenue_column:
        total_revenue = float(frame[revenue_column].sum())
        metrics.append({"label": "Average revenue per record", "value": round(total_revenue / row_count, 4)})
    else:
        total_revenue = 0.0

    if cost_column:
        total_cost = float(frame[cost_column].sum())
        metrics.append({"label": "Average cost per record", "value": round(total_cost / row_count, 4)})
    else:
        total_cost = 0.0

    if profit_column:
        total_profit = float(frame[profit_column].sum())
        metrics.append({"label": "Average profit per record", "value": round(total_profit / row_count, 4)})
    elif revenue_column and cost_column:
        total_profit = total_revenue - total_cost
        metrics.append({"label": "Average gross profit per record", "value": round(total_profit / row_count, 4)})

    if revenue_column and volume_column:
        total_units = float(frame[volume_column].sum())
        if total_units > 0:
            metrics.append({"label": "Revenue per unit", "value": round(total_revenue / total_units, 4)})
    if cost_column and volume_column:
        total_units = float(frame[volume_column].sum())
        if total_units > 0:
            metrics.append({"label": "Cost per unit", "value": round(total_cost / total_units, 4)})
    if revenue_column and cost_column and total_revenue > 0:
        metrics.append({"label": "Gross margin percent", "value": round(((total_revenue - total_cost) / total_revenue) * 100, 2)})
    return metrics


def _resolve_target_metric_column(frame: pd.DataFrame, metric_name: str) -> str | None:
    normalized_name = metric_name.strip().lower()
    if not normalized_name:
        return None

    numeric_columns = frame.select_dtypes(include=["number"]).columns.tolist()
    if normalized_name in {column.lower() for column in numeric_columns}:
        return next(column for column in numeric_columns if column.lower() == normalized_name)

    business_columns = identify_business_columns(frame)
    if normalized_name in business_columns and business_columns[normalized_name]:
        return business_columns[normalized_name]

    for column in numeric_columns:
        if normalized_name in column.lower() or column.lower() in normalized_name:
            return column

    hints = METRIC_HINTS.get(normalized_name)
    if hints:
        matches = _matching_columns(numeric_columns, hints)
        if matches:
            return matches[0]

    return None


def _build_target_tracking(
    frame: pd.DataFrame,
    targets: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not targets:
        return []

    tracking: list[dict[str, Any]] = []
    row_count = float(len(frame.index))
    for target_name, target_value in targets.items():
        if not isinstance(target_name, str):
            continue

        try:
            target_numeric = float(target_value)
        except (TypeError, ValueError):
            continue

        normalized_name = target_name.strip().lower()
        if normalized_name in {"rows", "row_count", "records"}:
            actual_value = row_count
            metric_column = "row_count"
        else:
            metric_column = _resolve_target_metric_column(frame, target_name)
            if not metric_column:
                continue
            actual_value = float(frame[metric_column].sum())

        variance = actual_value - target_numeric
        variance_pct = 0.0 if target_numeric == 0 else (variance / abs(target_numeric)) * 100
        if abs(variance_pct) <= 1:
            status = "on_target"
        else:
            status = "above_target" if variance > 0 else "below_target"

        tracking.append(
            {
                "target_name": target_name,
                "metric_column": metric_column,
                "actual_value": round(actual_value, 4),
                "target_value": round(target_numeric, 4),
                "variance": round(variance, 4),
                "variance_pct": round(variance_pct, 2),
                "status": status,
            }
        )

    return tracking


def _build_root_cause_analysis(
    frame: pd.DataFrame,
    anomalies: pd.DataFrame | None = None,
) -> list[dict[str, Any]]:
    if anomalies is None or len(anomalies) == 0:
        return []

    numeric_columns = frame.select_dtypes(include=["number"]).columns.tolist()
    if len(numeric_columns) < 2:
        return []

    rca_results: list[dict[str, Any]] = []
    baseline_means = frame[numeric_columns].mean()
    baseline_stds = frame[numeric_columns].std()

    # Compute which anomalies are above/below baseline for each metric
    for col in numeric_columns:
        anomaly_values = anomalies[col].dropna()
        if len(anomaly_values) == 0:
            continue

        baseline_mean = baseline_means[col]
        baseline_std = baseline_stds[col]
        if baseline_std == 0:
            baseline_std = 1

        anomaly_mean = anomaly_values.mean()
        deviation = (anomaly_mean - baseline_mean) / baseline_std if baseline_std != 0 else 0

        if abs(deviation) > 0.3:
            direction = "above" if anomaly_mean > baseline_mean else "below"
            contribution_score = round(abs(deviation) * 100, 1)
            metric_lower = col.lower()
            if any(hint in metric_lower for hint in METRIC_HINTS["cost"]):
                possible_driver = "Cost inflation, budget overrun, or inefficient operating activity"
            elif any(hint in metric_lower for hint in METRIC_HINTS["revenue"]):
                possible_driver = "Demand mix changes, pricing shifts, or channel underperformance"
            elif any(hint in metric_lower for hint in METRIC_HINTS["profit"]):
                possible_driver = "Margin compression or unfavorable cost-to-revenue mix"
            elif any(hint in metric_lower for hint in METRIC_HINTS["volume"]):
                possible_driver = "Order volume swings, fulfillment disruption, or inventory availability"
            else:
                possible_driver = "Operational variance relative to the normal baseline"

            rca_results.append({
                "metric": col,
                "direction": direction,
                "baseline_value": round(baseline_mean, 4),
                "anomaly_avg": round(anomaly_mean, 4),
                "deviation_std": round(abs(deviation), 2),
                "contribution_score": contribution_score,
                "affected_anomalies": int(len(anomaly_values)),
                "possible_driver": possible_driver,
            })

    # Sort by contribution score (highest impact first)
    rca_results.sort(key=lambda x: x["contribution_score"], reverse=True)
    return rca_results[:10]  # Top 10 contributing factors


def _build_rfm_segmentation(frame: pd.DataFrame) -> dict[str, Any]:
    date_col = primary_datetime_column(frame)
    id_col = infer_entity_id_column(frame)
    business_columns = identify_business_columns(frame)
    monetary_col = business_columns.get("revenue") or business_columns.get("profit")

    if not date_col or not id_col or not monetary_col:
        return {
            "segments": [],
            "summary": "Insufficient data for RFM segmentation (need a datetime column, an entity ID column, and a revenue or profit metric).",
        }

    try:
        max_date = frame[date_col].max()
        rfm_data = frame.groupby(id_col).agg({
            date_col: lambda x: (max_date - x.max()).days,
            id_col: "count",
            monetary_col: "sum",
        }).rename(columns={
            date_col: "recency_days",
            id_col: "frequency",
            monetary_col: "monetary_value",
        })

        rfm_data["r_score"] = pd.qcut(rfm_data["recency_days"], q=4, labels=[4, 3, 2, 1], duplicates="drop")
        rfm_data["f_score"] = pd.qcut(rfm_data["frequency"].rank(method="first"), q=4, labels=[1, 2, 3, 4], duplicates="drop")
        rfm_data["m_score"] = pd.qcut(rfm_data["monetary_value"], q=4, labels=[1, 2, 3, 4], duplicates="drop")

        rfm_data["rfm_score"] = (rfm_data["r_score"].astype(int) + rfm_data["f_score"].astype(int) + rfm_data["m_score"].astype(int)) / 3
        rfm_data["rfm_segment"] = pd.cut(rfm_data["rfm_score"], bins=[0, 1.5, 2.5, 3.5, 4], labels=["At-Risk", "Passive", "Loyal", "VIP"])

        segments = rfm_data.groupby("rfm_segment").agg({
            "recency_days": "mean",
            "frequency": "mean",
            "monetary_value": ["mean", "sum"],
            "rfm_score": "count",
        }).round(2)

        segment_list: list[dict[str, Any]] = []
        for segment_name in ["VIP", "Loyal", "Passive", "At-Risk"]:
            if segment_name in segments.index:
                segment_data = segments.loc[segment_name]
                count = int(segment_data[("rfm_score", "count")])
                segment_list.append({
                    "segment": segment_name,
                    "customer_count": count,
                    "avg_recency_days": round(float(segment_data[("recency_days", "mean")]), 1),
                    "avg_frequency": round(float(segment_data[("frequency", "mean")]), 1),
                    "avg_monetary_value": round(float(segment_data[("monetary_value", "mean")]), 2),
                    "total_value": round(float(segment_data[("monetary_value", "sum")]), 2),
                })

        return {
            "segments": segment_list,
            "total_customers": len(rfm_data),
            "summary": f"RFM segmentation: {len(rfm_data)} entities were classified using {id_col} and {monetary_col}.",
        }
    except Exception as e:
        return {
            "segments": [],
            "summary": f"RFM segmentation computation failed: {str(e)}",
        }


def _build_lifecycle_stages(frame: pd.DataFrame) -> dict[str, Any]:
    date_col = primary_datetime_column(frame)
    id_col = infer_entity_id_column(frame)

    if not date_col or not id_col:
        return {
            "stages": [],
            "summary": "Insufficient data for lifecycle analysis (need a datetime column and an entity ID column).",
        }

    try:
        max_date = frame[date_col].max()
        first_seen = frame.groupby(id_col)[date_col].min()
        last_seen = frame.groupby(id_col)[date_col].max()

        days_since_first = (max_date - first_seen).dt.days
        days_since_last = (max_date - last_seen).dt.days

        lifecycle_map = []
        for entity_id in first_seen.index:
            days_old = days_since_first[entity_id]
            days_inactive = days_since_last[entity_id]

            if days_old <= 30:
                stage = "New"
            elif days_inactive > 90:
                stage = "Churned"
            elif days_inactive > 30:
                stage = "At-Risk"
            else:
                stage = "Active"

            lifecycle_map.append({
                "stage": stage,
                "days_since_first": days_old,
                "days_since_last": days_inactive,
            })

        lifecycle_df = pd.DataFrame(lifecycle_map)
        stage_counts = lifecycle_df["stage"].value_counts().to_dict()

        stages_list: list[dict[str, Any]] = []
        for stage in ["New", "Active", "At-Risk", "Churned"]:
            count = stage_counts.get(stage, 0)
            if count > 0:
                pct = (count / len(lifecycle_df)) * 100
                stages_list.append({
                    "stage": stage,
                    "count": count,
                    "percentage": round(pct, 1),
                })

        return {
            "stages": stages_list,
            "total_entities": len(first_seen),
            "summary": f"Lifecycle: {stage_counts.get('New', 0)} new, {stage_counts.get('Active', 0)} active, {stage_counts.get('At-Risk', 0)} at-risk, {stage_counts.get('Churned', 0)} churned.",
        }
    except Exception as e:
        return {
            "stages": [],
            "summary": f"Lifecycle analysis failed: {str(e)}",
        }


def _build_sensitivity_analysis(frame: pd.DataFrame) -> dict[str, Any]:
    numeric_columns = frame.select_dtypes(include=["number"]).columns.tolist()

    if len(numeric_columns) < 2:
        return {
            "metrics": [],
            "summary": "Insufficient numeric metrics for sensitivity analysis.",
        }

    metric_hints_combined = {
        "profit": METRIC_HINTS["profit"],
        "revenue": METRIC_HINTS["revenue"],
        "cost": METRIC_HINTS["cost"],
        "volume": METRIC_HINTS["volume"],
    }

    outcomes = []
    for col in numeric_columns:
        col_lower = col.lower()
        for metric_type, hints in metric_hints_combined.items():
            if any(hint in col_lower for hint in hints):
                outcomes.append((col, metric_type))
                break

    if not outcomes:
        variances = frame[numeric_columns].var().sort_values(ascending=False)
        outcomes = [(variances.index[0], "outcome")]

    primary_outcome = outcomes[0][0]
    outcome_std = frame[primary_outcome].std()

    sensitivity_results: list[dict[str, Any]] = []
    for col in numeric_columns:
        if col == primary_outcome:
            continue

        col_data = frame[[col, primary_outcome]].dropna()
        if len(col_data) < 3:
            continue

        correlation = col_data[col].corr(col_data[primary_outcome])
        if pd.isna(correlation):
            continue

        col_std = col_data[col].std()
        if col_std > 0 and outcome_std > 0:
            elasticity = (correlation * outcome_std) / col_std
        else:
            elasticity = 0

        if abs(correlation) > 0.1:
            sensitivity_results.append({
                "metric": col,
                "correlation": round(correlation, 3),
                "elasticity": round(elasticity, 3),
                "leverage": "high" if abs(correlation) > 0.5 else "medium" if abs(correlation) > 0.3 else "low",
            })

    sensitivity_results.sort(key=lambda x: abs(x["correlation"]), reverse=True)

    return {
        "outcome_metric": primary_outcome,
        "metrics": sensitivity_results[:10],
        "summary": f"Sensitivity: {len(sensitivity_results)} metrics analyzed; top factor is {sensitivity_results[0]['metric'] if sensitivity_results else 'none'} with correlation {sensitivity_results[0]['correlation'] if sensitivity_results else 0}.",
    }


def compute_statistics(
    frame: pd.DataFrame,
    targets: dict[str, Any] | None = None,
) -> dict[str, Any]:
    numeric_columns = frame.select_dtypes(include=["number"]).columns.tolist()
    categorical_columns = frame.select_dtypes(exclude=["number", "datetime", "datetimetz"]).columns.tolist()
    datetime_columns = frame.select_dtypes(include=["datetime", "datetimetz"]).columns.tolist()

    return {
        "row_count": int(frame.shape[0]),
        "column_count": int(frame.shape[1]),
        "numeric_column_count": int(len(numeric_columns)),
        "categorical_column_count": int(len(categorical_columns)),
        "datetime_column_count": int(len(datetime_columns)),
        "headline_metrics": build_headline_metrics(frame),
        "numeric_summary": _build_numeric_summary(frame),
        "top_correlations": _build_correlations(frame),
        "trend_analysis": _build_trends(frame),
        "period_comparison": _build_period_comparison(frame),
        "concentration_analysis": _build_concentration_analysis(frame),
        "forecast_analysis": _build_forecast_analysis(frame),
        "unit_economics": _build_unit_economics(frame),
        "target_tracking": _build_target_tracking(frame, targets),
        "category_breakdowns": _build_category_breakdowns(frame),
        "rfm_segmentation": _build_rfm_segmentation(frame),
        "lifecycle_stages": _build_lifecycle_stages(frame),
        "sensitivity_analysis": _build_sensitivity_analysis(frame),
    }


def detect_anomalies(frame: pd.DataFrame, contamination: float = 0.05) -> tuple[pd.DataFrame, dict[str, Any]]:
    numeric_columns = frame.select_dtypes(include=["number"]).columns.tolist()
    annotated = frame.copy()
    annotated["abia_anomaly_score"] = 0.0
    annotated["abia_is_anomaly"] = False

    if not numeric_columns:
        return annotated, {
            "anomaly_count": 0,
            "anomaly_rate": 0.0,
            "feature_columns": [],
            "alerts": ["No numeric columns were available for anomaly detection."],
            "top_anomalies": [],
        }

    feature_columns = numeric_columns[: min(6, len(numeric_columns))]
    feature_frame = annotated[feature_columns].replace([np.inf, -np.inf], np.nan).dropna()
    if len(feature_frame) < 5:
        return annotated, {
            "anomaly_count": 0,
            "anomaly_rate": 0.0,
            "feature_columns": feature_columns,
            "alerts": ["Too few complete numeric records were available for robust anomaly detection."],
            "top_anomalies": [],
        }

    if len(feature_frame) < 12:
        standardized = (feature_frame - feature_frame.mean()) / feature_frame.std(ddof=0).replace(0, 1)
        scores = standardized.abs().max(axis=1)
        threshold = max(float(scores.quantile(1 - contamination)), 2.5)
        anomaly_index = scores[scores >= threshold].index
    else:
        model = IsolationForest(
            contamination=min(max(contamination, 0.01), 0.25),
            n_estimators=250,
            random_state=42,
        )
        model.fit(feature_frame)
        scores = pd.Series(-model.score_samples(feature_frame), index=feature_frame.index)
        predictions = pd.Series(model.predict(feature_frame), index=feature_frame.index)
        anomaly_index = predictions[predictions == -1].index

    annotated.loc[scores.index, "abia_anomaly_score"] = scores
    annotated.loc[anomaly_index, "abia_is_anomaly"] = True

    anomalies = annotated.loc[annotated["abia_is_anomaly"]].sort_values("abia_anomaly_score", ascending=False)
    anomaly_count = int(len(anomalies))
    anomaly_rate = 0.0 if len(annotated) == 0 else anomaly_count / len(annotated)
    alerts: list[str] = []
    if anomaly_count == 0:
        alerts.append("No statistically significant anomalies were detected in the processed dataset.")
    else:
        alerts.append(f"Detected {anomaly_count} anomalous records across {len(feature_columns)} numeric dimensions.")
        if anomaly_rate >= 0.1:
            alerts.append("Anomaly density is elevated and warrants human review.")

    top_columns = feature_columns[:3]
    top_anomalies = serialize_records(anomalies[top_columns + ["abia_anomaly_score"]], limit=15)

    return annotated, {
        "anomaly_count": anomaly_count,
        "anomaly_rate": round(anomaly_rate, 4),
        "feature_columns": feature_columns,
        "alerts": alerts,
        "top_anomalies": top_anomalies,
    }