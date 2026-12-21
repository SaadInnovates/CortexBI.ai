from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import re
from typing import Any

import pandas as pd

from .analysis import METRIC_HINTS, format_metric, identify_business_columns, infer_time_frequency, primary_datetime_column, prioritized_metric_columns
from . import graph as graph_module
from .config import AppConfig
from .graph import ABIAWorkflow
from .llm import NarrativeLLM


def run_abia_analysis(
    source_type: str,
    source_config: dict[str, Any],
    app_config: AppConfig | None = None,
):
    workflow = ABIAWorkflow(app_config or AppConfig.from_env())
    return workflow.invoke(source_type=source_type, source_config=source_config)


def answer_business_question(
    question: str,
    result: dict[str, Any],
    app_config: AppConfig | None = None,
) -> dict[str, Any]:
    normalized_question = question.strip()
    if not normalized_question:
        return {
            "answer": "Ask a business question about totals, trends, anomalies, forecasts, segments, root causes, or what-if scenarios.",
            "table": [],
            "chart": None,
            "matched": False,
        }

    frame = result.get("processed_data")
    if not isinstance(frame, pd.DataFrame):
        frame = pd.DataFrame()

    deterministic = _answer_question_deterministically(normalized_question, result, frame)
    if deterministic.get("matched"):
        return deterministic

    config = app_config or AppConfig.from_env()
    llm = NarrativeLLM(config)
    context = {
        "executive_summary": result.get("insights", {}).get("executive_summary", ""),
        "headline_metrics": result.get("statistics", {}).get("headline_metrics", []),
        "period_comparison": result.get("statistics", {}).get("period_comparison", []),
        "forecast_analysis": result.get("statistics", {}).get("forecast_analysis", []),
        "concentration_analysis": result.get("statistics", {}).get("concentration_analysis", []),
        "rfm_segmentation": result.get("statistics", {}).get("rfm_segmentation", {}),
        "lifecycle_stages": result.get("statistics", {}).get("lifecycle_stages", {}),
        "sensitivity_analysis": result.get("statistics", {}).get("sensitivity_analysis", {}),
        "anomaly_detection": result.get("anomaly_detection", {}),
        "root_causes": result.get("root_causes", []),
    }
    return {
        "answer": llm.answer_business_question(normalized_question, context),
        "table": [],
        "chart": None,
        "matched": False,
    }


def save_analysis_history_entry(
    entry: dict[str, Any],
    app_config: AppConfig | None = None,
) -> dict[str, Any]:
    config = app_config or AppConfig.from_env()
    _, client, collection = _open_mongodb_collection(_history_collection_source_config(config), config)
    try:
        result = collection.insert_one(dict(entry))
    finally:
        client.close()

    return {
        "status": "inserted",
        "document_id": str(getattr(result, "inserted_id", None) or ""),
    }


def list_analysis_history_entries(
    limit: int = 10,
    app_config: AppConfig | None = None,
) -> list[dict[str, Any]]:
    config = app_config or AppConfig.from_env()
    _, client, collection = _open_mongodb_collection(_history_collection_source_config(config), config)
    try:
        cursor = collection.find({}, None)
        if hasattr(cursor, "sort"):
            cursor = cursor.sort("created_at", -1)
        if hasattr(cursor, "limit"):
            records = list(cursor.limit(max(limit, 1)))
        else:
            records = list(cursor)[: max(limit, 1)]
    finally:
        client.close()

    if not records:
        return []

    if not hasattr(collection.find({}, None), "sort"):
        records = sorted(records, key=lambda record: str(record.get("created_at", "")), reverse=True)[: max(limit, 1)]

    return [_serialize_history_record(record) for record in records]


def clear_analysis_history_entries(
    app_config: AppConfig | None = None,
) -> dict[str, Any]:
    config = app_config or AppConfig.from_env()
    _, client, collection = _open_mongodb_collection(_history_collection_source_config(config), config)
    try:
        result = collection.delete_many({})
    finally:
        client.close()

    return {
        "deleted_count": int(getattr(result, "deleted_count", 0)),
    }


def list_mongodb_documents(
    source_config: dict[str, Any],
    limit: int = 20,
    app_config: AppConfig | None = None,
) -> list[dict[str, Any]]:
    workflow, client, collection = _open_mongodb_collection(source_config, app_config)
    try:
        filter_document = workflow._build_mongodb_filter_document(source_config, include_document_selection=False)
        projection_document = workflow._normalize_mongodb_document(
            source_config.get("projection"),
            field_name="projection",
        )
        records = list(collection.find(filter_document, projection_document).limit(max(limit, 1)))
    finally:
        client.close()

    return [workflow._serialize_mongodb_record(record) for record in records]


def list_mongodb_databases(
    source_config: dict[str, Any],
    app_config: AppConfig | None = None,
) -> list[str]:
    workflow = ABIAWorkflow(app_config or AppConfig.from_env())
    mongo_client_class = graph_module.MongoClient or workflow._import_mongo_client()
    uri = source_config.get("uri") or workflow._build_mongodb_uri(source_config)
    client = mongo_client_class(uri)
    try:
        databases = client.list_database_names()
    finally:
        client.close()
    return [str(name) for name in databases]


def list_mongodb_collections(
    source_config: dict[str, Any],
    app_config: AppConfig | None = None,
) -> list[str]:
    workflow = ABIAWorkflow(app_config or AppConfig.from_env())
    mongo_client_class = graph_module.MongoClient or workflow._import_mongo_client()
    uri = source_config.get("uri") or workflow._build_mongodb_uri(source_config)
    database_name = str(source_config.get("database") or workflow.config.default_mongodb_database).strip()
    if not database_name:
        raise ValueError("MongoDB collection discovery requires a database name.")

    client = mongo_client_class(uri)
    try:
        collections = client[database_name].list_collection_names()
    finally:
        client.close()
    return [str(name) for name in collections]


def get_mongodb_collection_stats(
    source_config: dict[str, Any],
    app_config: AppConfig | None = None,
) -> dict[str, Any]:
    workflow, client, collection = _open_mongodb_collection(source_config, app_config)
    try:
        filter_document = workflow._build_mongodb_filter_document(source_config, include_document_selection=False)
        documents = list(collection.find(filter_document, None).limit(100))
        if hasattr(collection, "count_documents"):
            document_count = collection.count_documents(filter_document)
        else:
            document_count = len(documents)
    finally:
        client.close()

    field_names: set[str] = set()
    for record in documents:
        serialized = workflow._serialize_mongodb_record(record)
        normalized = pd.json_normalize([serialized], sep="__")
        field_names.update(str(column) for column in normalized.columns)

    return {
        "document_count": int(document_count),
        "sampled_document_count": len(documents),
        "field_count": len(field_names),
        "sample_fields": sorted(field_names)[:12],
    }


def upsert_mongodb_document(
    source_config: dict[str, Any],
    document: dict[str, Any],
    app_config: AppConfig | None = None,
) -> dict[str, Any]:
    workflow, client, collection = _open_mongodb_collection(source_config, app_config)
    try:
        clean_document = dict(document)
        if "_id" in clean_document:
            document_id = workflow._coerce_mongodb_identifier(clean_document["_id"], "_id")
            clean_document["_id"] = document_id
            result = collection.replace_one({"_id": document_id}, clean_document, upsert=True)
            record_id = getattr(result, "upserted_id", None) or document_id
            action = "updated" if getattr(result, "matched_count", 0) else "inserted"
        else:
            result = collection.insert_one(clean_document)
            record_id = getattr(result, "inserted_id", None)
            action = "inserted"
    finally:
        client.close()

    return {
        "status": action,
        "document_id": str(record_id) if record_id is not None else None,
    }


def delete_mongodb_document(
    source_config: dict[str, Any],
    document_id: str,
    app_config: AppConfig | None = None,
) -> dict[str, Any]:
    workflow, client, collection = _open_mongodb_collection(source_config, app_config)
    try:
        document_id_field = str(source_config.get("document_id_field") or "_id").strip() or "_id"
        filter_document = {
            document_id_field: workflow._coerce_mongodb_identifier(document_id, document_id_field)
        }
        result = collection.delete_one(filter_document)
    finally:
        client.close()

    return {
        "deleted_count": int(getattr(result, "deleted_count", 0)),
        "document_id": document_id,
    }


def seed_sample_sales_collection(
    source_config: dict[str, Any],
    app_config: AppConfig | None = None,
    sample_csv_path: str | None = None,
    replace_existing: bool = False,
) -> dict[str, Any]:
    sample_path = Path(sample_csv_path) if sample_csv_path else Path(__file__).resolve().parents[2] / "data" / "sample_sales.csv"
    return import_csv_into_mongodb(
        source_config,
        csv_path=str(sample_path),
        app_config=app_config,
        replace_existing=replace_existing,
    )


def import_csv_into_mongodb(
    source_config: dict[str, Any],
    csv_bytes: bytes | None = None,
    csv_path: str | None = None,
    app_config: AppConfig | None = None,
    replace_existing: bool = False,
) -> dict[str, Any]:
    workflow, client, collection = _open_mongodb_collection(source_config, app_config)
    source_label = csv_path or "uploaded_csv"
    if csv_bytes is not None:
        frame = pd.read_csv(BytesIO(csv_bytes))
    elif csv_path:
        frame = pd.read_csv(csv_path)
    else:
        raise ValueError("CSV import requires either csv_bytes or csv_path.")

    records = frame.to_dict(orient="records")
    try:
        deleted_count = 0
        if replace_existing:
            delete_result = collection.delete_many({})
            deleted_count = int(getattr(delete_result, "deleted_count", 0))
        insert_result = collection.insert_many(records)
    finally:
        client.close()

    inserted_ids = getattr(insert_result, "inserted_ids", [])
    return {
        "inserted_count": len(inserted_ids),
        "deleted_count": deleted_count,
        "sample_path": str(source_label),
    }


def get_mongodb_collection_trends(
    source_config: dict[str, Any],
    app_config: AppConfig | None = None,
    sample_limit: int = 500,
) -> dict[str, Any]:
    workflow, client, collection = _open_mongodb_collection(source_config, app_config)
    try:
        filter_document = workflow._build_mongodb_filter_document(source_config, include_document_selection=False)
        records = list(collection.find(filter_document, None).limit(max(sample_limit, 20)))
    finally:
        client.close()

    serialized_records = [workflow._serialize_mongodb_record(record) for record in records]
    frame = workflow._records_to_dataframe(serialized_records)
    if frame.empty:
        return {"date_column": None, "frequency": None, "series": []}

    candidate_date_columns: list[str] = []
    converted_dates: dict[str, pd.Series] = {}
    for column in frame.columns:
        series = frame[column]
        if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
            continue
        converted = pd.to_datetime(series.astype("string").str.strip(), errors="coerce", format="mixed")
        if converted.notna().sum() >= 3 and converted.notna().mean() >= 0.6:
            candidate_date_columns.append(column)
            converted_dates[column] = converted

    if not candidate_date_columns:
        return {"date_column": None, "frequency": None, "series": []}

    date_column = candidate_date_columns[0]
    working = frame.copy()
    working[date_column] = converted_dates[date_column]
    working = working.dropna(subset=[date_column]).sort_values(date_column)
    if working.empty:
        return {"date_column": date_column, "frequency": None, "series": []}

    numeric_columns: list[str] = []
    for column in working.columns:
        if column == date_column or column.startswith("_id"):
            continue
        series = working[column]
        if pd.api.types.is_numeric_dtype(series):
            numeric_columns.append(column)
            continue
        if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
            converted = pd.to_numeric(series.astype("string").str.replace(",", "", regex=False), errors="coerce")
            if converted.notna().sum() >= 3 and converted.notna().mean() >= 0.6:
                working[column] = converted
                numeric_columns.append(column)

    period_span = working[date_column].max() - working[date_column].min()
    if pd.isna(period_span):
        frequency = "D"
    else:
        frequency = "ME" if period_span.days > 90 else "W" if period_span.days > 30 else "D"

    grouped = working.groupby(pd.Grouper(key=date_column, freq=frequency))
    series_payload: list[dict[str, Any]] = []
    counts = grouped.size().reset_index(name="value")
    counts = counts.dropna(subset=[date_column])
    if not counts.empty:
        series_payload.append(
            {
                "metric": "document_count",
                "points": [
                    {"period": value.isoformat(), "value": int(metric)}
                    for value, metric in zip(counts[date_column], counts["value"])
                ],
            }
        )

    for metric_column in numeric_columns[:2]:
        trend = grouped[metric_column].sum().reset_index(name="value").dropna(subset=[date_column])
        if trend.empty:
            continue
        series_payload.append(
            {
                "metric": metric_column,
                "points": [
                    {"period": value.isoformat(), "value": float(metric)}
                    for value, metric in zip(trend[date_column], trend["value"])
                ],
            }
        )

    return {
        "date_column": date_column,
        "frequency": frequency,
        "series": series_payload,
    }


def _open_mongodb_collection(
    source_config: dict[str, Any],
    app_config: AppConfig | None = None,
) -> tuple[ABIAWorkflow, Any, Any]:
    workflow = ABIAWorkflow(app_config or AppConfig.from_env())
    mongo_client_class = graph_module.MongoClient or workflow._import_mongo_client()
    uri = source_config.get("uri") or workflow._build_mongodb_uri(source_config)
    database_name = str(source_config.get("database") or workflow.config.default_mongodb_database).strip()
    collection_name = str(source_config.get("collection") or workflow.config.default_mongodb_collection).strip()

    if not database_name:
        raise ValueError("MongoDB data management requires a database name.")
    if not collection_name:
        raise ValueError("MongoDB data management requires a collection name.")

    client = mongo_client_class(uri)
    return workflow, client, client[database_name][collection_name]


def _history_collection_source_config(config: AppConfig) -> dict[str, Any]:
    return {
        "uri": config.default_mongodb_uri,
        "host": config.default_mongodb_host,
        "port": config.default_mongodb_port,
        "user": config.default_mongodb_user,
        "password": config.default_mongodb_password,
        "database": config.default_mongodb_database,
        "collection": config.default_mongodb_history_collection,
    }


def _serialize_history_record(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _serialize_history_record(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize_history_record(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize_history_record(item) for item in value]
    if isinstance(value, (str, int, float, bool, bytes)) or value is None:
        return value
    return str(value)


def _answer_question_deterministically(
    question: str,
    result: dict[str, Any],
    frame: pd.DataFrame,
) -> dict[str, Any]:
    question_lower = question.lower()
    statistics = result.get("statistics", {})
    anomaly_detection = result.get("anomaly_detection", {})
    insights = result.get("insights", {})

    if any(term in question_lower for term in ("summary", "overview", "headline")):
        return {
            "answer": insights.get("executive_summary", "No executive summary is available yet."),
            "table": [],
            "chart": None,
            "matched": True,
        }

    if any(term in question_lower for term in ("anomaly", "anomalies", "outlier", "outliers")):
        anomaly_count = anomaly_detection.get("anomaly_count", 0)
        anomaly_rate = anomaly_detection.get("anomaly_rate", 0.0)
        answer = f"CortexBI flagged {anomaly_count} anomalies, which is {anomaly_rate:.1%} of the processed dataset."
        top_anomalies = anomaly_detection.get("top_anomalies", [])
        return {"answer": answer, "table": top_anomalies, "chart": None, "matched": True}

    if any(term in question_lower for term in ("root cause", "why did", "why are", "why were", "driver of anomalies", "cause of anomalies")):
        root_causes = result.get("root_causes", [])
        if root_causes:
            top_cause = root_causes[0]
            answer = (
                f"The strongest anomaly driver is {top_cause['metric']}, which is running {top_cause['direction']} baseline. "
                f"This suggests {top_cause['possible_driver'].lower()}."
            )
            return {"answer": answer, "table": root_causes, "chart": None, "matched": True}
        return {"answer": "No root-cause evidence is available because no material anomalies were detected.", "table": [], "chart": None, "matched": True}

    if any(term in question_lower for term in ("forecast", "predict", "projection", "next period")):
        forecasts = statistics.get("forecast_analysis", [])
        if forecasts:
            forecast = forecasts[0]
            answer = (
                f"The next {forecast['metric_column']} forecast for {forecast['next_period']} is {format_metric(float(forecast['forecast_value']))}, "
                f"a projected change of {forecast['projected_change_pct']}% with {forecast['confidence']} confidence."
            )
            return {"answer": answer, "table": forecasts, "chart": None, "matched": True}

    if any(term in question_lower for term in ("compare", "previous period", "period over period", "delta", "change versus")):
        comparisons = statistics.get("period_comparison", [])
        if comparisons:
            comparison = comparisons[0]
            answer = (
                f"{comparison['metric_column']} moved {comparison['direction']} from {format_metric(float(comparison['previous_value']))} in {comparison['previous_period']} "
                f"to {format_metric(float(comparison['current_value']))} in {comparison['current_period']}, a {comparison['delta_pct']}% change."
            )
            return {"answer": answer, "table": comparisons, "chart": None, "matched": True}

    if any(term in question_lower for term in ("concentration", "dependency", "dependence", "concentrated", "risk")):
        concentration = statistics.get("concentration_analysis", [])
        if concentration:
            top_dimension = concentration[0]
            answer = (
                f"The highest concentration risk is in {top_dimension['dimension']}, where {top_dimension['top_category']} accounts for "
                f"{top_dimension['top_share']:.1%} of {top_dimension['metric_column']} and the concentration risk is {top_dimension['risk_level']}."
            )
            return {"answer": answer, "table": concentration, "chart": None, "matched": True}

    if any(term in question_lower for term in ("target", "goal", "plan", "quota", "variance to target")):
        target_tracking = statistics.get("target_tracking", [])
        if target_tracking:
            target = target_tracking[0]
            answer = (
                f"{target['metric_column']} is {target['status'].replace('_', ' ')} by {target['variance_pct']}% versus the configured target "
                f"({format_metric(float(target['actual_value']))} actual against {format_metric(float(target['target_value']))} target)."
            )
            return {"answer": answer, "table": target_tracking, "chart": None, "matched": True}
        return {"answer": "No KPI targets are configured for this run yet.", "table": [], "chart": None, "matched": True}

    if any(term in question_lower for term in ("segment", "segmentation", "cohort", "rfm", "vip", "at-risk customers")):
        rfm_segmentation = statistics.get("rfm_segmentation", {})
        segments = rfm_segmentation.get("segments", []) if isinstance(rfm_segmentation, dict) else []
        if segments:
            top_segment = max(segments, key=lambda item: float(item.get("total_value", 0.0)))
            answer = (
                f"The highest-value segment is {top_segment['segment']}, with {top_segment['customer_count']} entities and "
                f"{format_metric(float(top_segment['total_value']))} in total value."
            )
            return {"answer": answer, "table": segments, "chart": None, "matched": True}
        return {"answer": "RFM segmentation is not available for this dataset because an entity ID or monetary driver could not be inferred.", "table": [], "chart": None, "matched": True}

    if any(term in question_lower for term in ("lifecycle", "churn", "retention", "at-risk", "active customers")):
        lifecycle_stages = statistics.get("lifecycle_stages", {})
        stages = lifecycle_stages.get("stages", []) if isinstance(lifecycle_stages, dict) else []
        if stages:
            risk_stage = next((stage for stage in stages if stage.get("stage") in {"At-Risk", "Churned"}), stages[0])
            answer = (
                f"Lifecycle analysis shows {risk_stage['percentage']}% of entities are in the {risk_stage['stage']} stage. "
                f"{lifecycle_stages.get('summary', '')}"
            )
            return {"answer": answer, "table": stages, "chart": None, "matched": True}
        return {"answer": "Lifecycle stage analysis is not available for this dataset.", "table": [], "chart": None, "matched": True}

    what_if_response = _build_what_if_response(question_lower, statistics, frame)
    if what_if_response is not None:
        return what_if_response

    if any(term in question_lower for term in ("sensitivity", "driver", "drivers", "what drives", "impact", "leverage")):
        sensitivity_analysis = statistics.get("sensitivity_analysis", {})
        metrics = sensitivity_analysis.get("metrics", []) if isinstance(sensitivity_analysis, dict) else []
        if metrics:
            top_driver = metrics[0]
            outcome_metric = sensitivity_analysis.get("outcome_metric", "the primary outcome")
            answer = (
                f"The strongest observed driver of {outcome_metric} is {top_driver['metric']}, with correlation {top_driver['correlation']} "
                f"and {top_driver['leverage']} leverage."
            )
            return {"answer": answer, "table": metrics, "chart": None, "matched": True}
        return {"answer": "Sensitivity analysis is not available because the dataset does not have enough numeric relationships.", "table": [], "chart": None, "matched": True}

    chart_response = _build_chart_response(question_lower, frame)
    if chart_response is not None:
        return chart_response

    metric_column = _match_metric_column(question_lower, frame)
    dimension_column = _match_dimension_column(question_lower, frame)
    limit = _extract_limit(question_lower)

    if metric_column and any(term in question_lower for term in ("total", "sum", "overall")):
        total_value = float(frame[metric_column].sum()) if metric_column in frame.columns else 0.0
        return {
            "answer": f"Total {metric_column} is {format_metric(total_value)}.",
            "table": [],
            "chart": None,
            "matched": True,
        }

    if metric_column and any(term in question_lower for term in ("average", "avg", "mean")) and not dimension_column:
        average_value = float(frame[metric_column].mean()) if metric_column in frame.columns and not frame.empty else 0.0
        return {
            "answer": f"Average {metric_column} is {format_metric(average_value)} per record.",
            "table": [],
            "chart": None,
            "matched": True,
        }

    ranking_direction = None
    if any(term in question_lower for term in ("top", "best", "highest", "leading")):
        ranking_direction = "desc"
    elif any(term in question_lower for term in ("bottom", "lowest", "worst")):
        ranking_direction = "asc"

    if metric_column and dimension_column and ranking_direction:
        aggregation = "mean" if any(term in question_lower for term in ("average", "avg", "mean")) else "sum"
        grouped = (
            frame.groupby(dimension_column, dropna=False)[metric_column]
            .agg(aggregation)
            .reset_index(name=metric_column)
            .sort_values(metric_column, ascending=ranking_direction == "asc")
            .head(limit)
        )
        answer = (
            f"Showing the {'top' if ranking_direction == 'desc' else 'bottom'} {len(grouped)} {dimension_column} values by "
            f"{'average' if aggregation == 'mean' else 'total'} {metric_column}."
        )
        return {
            "answer": answer,
            "table": _frame_to_records(grouped),
            "chart": None,
            "matched": True,
        }

    return {
        "answer": "I can answer questions about totals, averages, anomalies, root causes, segments, lifecycle stages, sensitivity drivers, period changes, concentration risk, forecasts, and what-if scenarios.",
        "table": [],
        "chart": None,
        "matched": False,
    }


def _build_what_if_response(
    question_lower: str,
    statistics: dict[str, Any],
    frame: pd.DataFrame,
) -> dict[str, Any] | None:
    if "what if" not in question_lower and "scenario" not in question_lower:
        return None

    metric_column = _match_metric_column(question_lower, frame)
    if metric_column is None:
        return None

    change_match = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", question_lower)
    if change_match is None:
        return None

    pct_change = float(change_match.group(1))
    if any(term in question_lower for term in ("decrease", "drop", "decline", "down")) and pct_change > 0:
        pct_change = -pct_change

    current_total = float(frame[metric_column].sum()) if metric_column in frame.columns else 0.0
    scenario_total = current_total * (1 + (pct_change / 100))

    sensitivity_analysis = statistics.get("sensitivity_analysis", {})
    outcome_metric = sensitivity_analysis.get("outcome_metric") if isinstance(sensitivity_analysis, dict) else None
    sensitivity_metrics = sensitivity_analysis.get("metrics", []) if isinstance(sensitivity_analysis, dict) else []
    linked_driver = next((item for item in sensitivity_metrics if item.get("metric") == metric_column), None)

    answer = (
        f"If {metric_column} changes by {pct_change:.1f}%, the modeled total moves from {format_metric(current_total)} to {format_metric(scenario_total)}."
    )
    table = [
        {
            "metric": metric_column,
            "current_total": round(current_total, 4),
            "scenario_total": round(scenario_total, 4),
            "change_pct": round(pct_change, 2),
        }
    ]

    if outcome_metric and linked_driver and outcome_metric in frame.columns:
        current_outcome_total = float(frame[outcome_metric].sum())
        estimated_outcome_pct = pct_change * float(linked_driver.get("correlation", 0.0))
        scenario_outcome_total = current_outcome_total * (1 + (estimated_outcome_pct / 100))
        answer += (
            f" Based on the observed relationship with {outcome_metric}, that implies an estimated {estimated_outcome_pct:.1f}% change in {outcome_metric}, "
            f"moving it from {format_metric(current_outcome_total)} to {format_metric(scenario_outcome_total)}."
        )
        table.append(
            {
                "metric": outcome_metric,
                "current_total": round(current_outcome_total, 4),
                "scenario_total": round(scenario_outcome_total, 4),
                "change_pct": round(estimated_outcome_pct, 2),
            }
        )

    return {"answer": answer, "table": table, "chart": None, "matched": True}


def _build_chart_response(question_lower: str, frame: pd.DataFrame) -> dict[str, Any] | None:
    if frame.empty:
        return None
    if not any(term in question_lower for term in ("plot", "chart", "visualize", "graph", "show me")):
        return None

    metric_column = _match_metric_column(question_lower, frame)
    if metric_column is None:
        return None

    dimension_column = _match_dimension_column(question_lower, frame)
    time_column = primary_datetime_column(frame)

    if time_column and any(term in question_lower for term in ("trend", "over time", "timeline", "monthly", "weekly", "daily")):
        frequency = infer_time_frequency(frame[time_column]) or "D"
        trend_frame = (
            frame[[time_column, metric_column]]
            .dropna()
            .sort_values(time_column)
            .groupby(pd.Grouper(key=time_column, freq=frequency))[metric_column]
            .sum()
            .reset_index()
            .dropna()
        )
        if trend_frame.empty:
            return None
        return {
            "answer": f"Rendering {metric_column} over time.",
            "table": _frame_to_records(trend_frame),
            "chart": {
                "kind": "line",
                "data": _frame_to_records(trend_frame),
                "x": time_column,
                "y": metric_column,
                "title": f"{metric_column} over time",
            },
            "matched": True,
        }

    if dimension_column:
        aggregation = "mean" if any(term in question_lower for term in ("average", "avg", "mean")) else "sum"
        grouped = (
            frame.groupby(dimension_column, dropna=False)[metric_column]
            .agg(aggregation)
            .reset_index(name=metric_column)
            .sort_values(metric_column, ascending=False)
            .head(_extract_limit(question_lower))
        )
        if grouped.empty:
            return None
        return {
            "answer": f"Rendering {metric_column} by {dimension_column}.",
            "table": _frame_to_records(grouped),
            "chart": {
                "kind": "bar",
                "data": _frame_to_records(grouped),
                "x": dimension_column,
                "y": metric_column,
                "title": f"{metric_column} by {dimension_column}",
            },
            "matched": True,
        }

    return None


def _match_metric_column(question_lower: str, frame: pd.DataFrame) -> str | None:
    if frame.empty:
        return None

    business_columns = identify_business_columns(frame)
    for label, hints in METRIC_HINTS.items():
        if any(hint in question_lower for hint in hints) and business_columns.get(label):
            return business_columns[label]

    numeric_columns = frame.select_dtypes(include=["number"]).columns.tolist()
    for column in numeric_columns:
        normalized = column.lower().replace("_", " ")
        if column.lower() in question_lower or normalized in question_lower:
            return column

    prioritized = prioritized_metric_columns(frame, limit=1)
    return prioritized[0] if prioritized else None


def _match_dimension_column(question_lower: str, frame: pd.DataFrame) -> str | None:
    if frame.empty:
        return None

    categorical_columns = [
        column
        for column in frame.columns
        if not pd.api.types.is_numeric_dtype(frame[column])
        and not pd.api.types.is_datetime64_any_dtype(frame[column])
        and not str(column).startswith("abia_")
    ]
    for column in categorical_columns:
        normalized = column.lower().replace("_", " ")
        parts = [part for part in normalized.split() if len(part) >= 4]
        if normalized in question_lower or any(part in question_lower for part in parts):
            return column

    return categorical_columns[0] if categorical_columns else None


def _extract_limit(question_lower: str) -> int:
    match = re.search(r"\b(?:top|bottom)\s+(\d+)\b", question_lower)
    if not match:
        return 5
    return max(1, min(int(match.group(1)), 20))


def _frame_to_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return json.loads(json.dumps(frame.to_dict(orient="records"), default=str))