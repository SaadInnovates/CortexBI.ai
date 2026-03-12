from __future__ import annotations

import copy
import json
import math
from datetime import UTC, datetime
from pathlib import Path
import sys
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


from abia.config import AppConfig
from abia.service import (
    answer_business_question,
    clear_analysis_history_entries,
    delete_mongodb_document,
    get_mongodb_collection_trends,
    get_mongodb_collection_stats,
    import_csv_into_mongodb,
    list_mongodb_collections,
    list_mongodb_databases,
    list_mongodb_documents,
    list_analysis_history_entries,
    run_abia_analysis,
    save_analysis_history_entry,
    seed_sample_sales_collection,
    upsert_mongodb_document,
)


load_dotenv()


def main() -> None:
    st.set_page_config(
        page_title="CortexBI | Autonomous Business Intelligence",
        page_icon="AI",
        layout="wide",
    )

    st.title("CortexBI")
    st.caption(
        "Autonomous business intelligence with local MongoDB defaults, API ingestion, anomaly detection, strategic recommendations, and executive reporting."
    )

    config = AppConfig.from_env()
    initialize_analysis_history(config)
    with st.sidebar:
        st.header("Data Source")
        source_mode = st.radio("Choose an input", options=["MongoDB", "CSV Upload", "API JSON"])
        source_payload, source_type = build_source_payload(source_mode, config)
        run_analysis = st.button("Run CortexBI Analysis", type="primary", use_container_width=True)

        st.divider()
        workflow_controls = build_workflow_controls(config)

        st.divider()
        st.subheader("Model Layer")
        if config.llm_enabled:
            st.success(f"Groq model enabled: {config.llm_model_name}")
        else:
            st.info("No Groq credentials detected. CortexBI will use its deterministic narrative fallback.")

    if source_type == "mongodb" and source_payload is not None:
        source_payload = render_mongodb_manager(source_payload, config)

    if source_payload is not None:
        source_payload.update(workflow_controls)

    if run_analysis:
        if source_payload is None:
            st.error("Provide a valid data source before running the analysis.")
        else:
            with st.spinner("Running the multi-agent BI workflow..."):
                try:
                    result = run_abia_analysis(source_type=source_type, source_config=source_payload, app_config=config)
                    st.session_state["abia_result"] = result
                    record_analysis_history(source_type, source_payload, result, config)
                except Exception as error:
                    st.exception(error)

    result = st.session_state.get("abia_result")
    if result:
        render_dashboard(result, config)
    else:
        render_empty_state()

    render_testing_samples()
    render_analysis_history(config)


def build_source_payload(source_mode: str, config: AppConfig) -> tuple[dict[str, object] | None, str]:
    if source_mode == "MongoDB":
        st.caption("CortexBI starts in local MongoDB mode with localhost:27017 and analytics.sales prefilled.")
        uri = st.text_input(
            "Connection URI",
            value=config.default_mongodb_uri,
            placeholder="CortexBI defaults this to mongodb://localhost:27017/.",
        )
        host = st.text_input("Host", value=config.default_mongodb_host)
        port = st.number_input("Port", value=config.default_mongodb_port, step=1)
        user = st.text_input("User", value=config.default_mongodb_user)
        password = st.text_input("Password", value=config.default_mongodb_password, type="password")
        connection_payload = {
            "uri": uri.strip() or None,
            "host": host,
            "port": int(port),
            "user": user,
            "password": password,
        }
        database, collection = render_mongodb_connection_picker(connection_payload, config)
        filter_text = st.text_area("Filter JSON", placeholder='Optional. Example: {"region": "North"}')
        projection_text = st.text_area("Projection JSON", placeholder='Optional. Example: {"_id": 0, "revenue": 1, "cost": 1}')

        filter_document, filter_valid = parse_json_object(filter_text, field_name="Filter JSON", empty_value={})
        projection_document, projection_valid = parse_json_object(
            projection_text,
            field_name="Projection JSON",
            empty_value=None,
        )

        if not filter_valid or not projection_valid or not database or not collection:
            return None, "mongodb"

        return {
            "uri": uri.strip() or None,
            "host": host,
            "port": int(port),
            "user": user,
            "password": password,
            "database": database,
            "collection": collection.strip(),
            "filter": filter_document,
            "projection": projection_document,
        }, "mongodb"

    if source_mode == "CSV Upload":
        uploaded_file = st.file_uploader("Upload a CSV file", type=["csv"])
        sample_path = ROOT / "data" / "sample_sales.csv"
        st.caption(f"A starter dataset is available at: {sample_path}")
        if not uploaded_file:
            return None, "csv"
        return {
            "file_bytes": uploaded_file.getvalue(),
            "filename": uploaded_file.name,
        }, "csv"

    if source_mode == "API JSON":
        st.caption("Connect to a JSON API endpoint and optionally extract records from a nested payload path.")
        url = st.text_input("Endpoint URL", placeholder="https://api.example.com/v1/sales")
        method = st.selectbox("Method", options=["GET", "POST"], index=0)
        headers_text = st.text_area("Headers JSON", placeholder='Optional. Example: {"Authorization": "Bearer token"}')
        query_params_text = st.text_area("Query Params JSON", placeholder='Optional. Example: {"limit": 1000}')
        body_text = st.text_area("Request Body JSON", placeholder='Optional for POST. Example: {"region": "North"}')
        data_path = st.text_input("Records Path", placeholder="Optional. Example: data.items")

        headers, headers_valid = parse_json_object(headers_text, field_name="Headers JSON", empty_value={})
        query_params, query_valid = parse_json_object(
            query_params_text,
            field_name="Query Params JSON",
            empty_value={},
        )
        body, body_valid = parse_json_object(body_text, field_name="Request Body JSON", empty_value=None)

        if not url.strip() or not headers_valid or not query_valid or not body_valid:
            return None, "api"

        return {
            "url": url.strip(),
            "method": method,
            "headers": headers,
            "query_params": query_params,
            "body": body,
            "data_path": data_path.strip() or None,
            "timeout": config.default_api_timeout,
        }, "api"

    return None, "mongodb"


def build_workflow_controls(config: AppConfig) -> dict[str, object]:
    st.divider()
    st.subheader("Workflow Controls")
    require_review = st.checkbox("Require analyst review before final report", value=False)
    reviewer = st.text_input("Reviewer", placeholder="Optional reviewer name")
    review_decision = st.selectbox(
        "Review decision",
        options=["Pending", "Approved", "Needs revision"],
        index=0,
    )
    review_notes = st.text_area(
        "Review notes",
        placeholder="Optional context, concerns, or business constraints for the agent.",
    )
    kpi_targets_text = st.text_area(
        "KPI Targets JSON",
        placeholder='Optional. Example: {"revenue": 120000, "units": 100}',
    )
    webhook_url = st.text_input("Alert webhook URL", value=config.default_alert_webhook_url)
    send_on_anomalies = st.checkbox("Send alerts for anomaly findings", value=True)
    send_on_human_review = st.checkbox("Send alerts when human review is required", value=True)

    kpi_targets, targets_valid = parse_json_object(
        kpi_targets_text,
        field_name="KPI Targets JSON",
        empty_value={},
    )
    if not targets_valid:
        kpi_targets = {}

    return {
        "human_review": {
            "required": require_review,
            "reviewer": reviewer.strip() or None,
            "decision": review_decision.strip().lower().replace(" ", "_"),
            "notes": review_notes.strip() or None,
        },
        "kpi_targets": kpi_targets or {},
        "alerting": {
            "webhook_url": webhook_url.strip() or None,
            "send_on_anomalies": send_on_anomalies,
            "send_on_human_review": send_on_human_review,
        },
    }


def render_mongodb_manager(source_config: dict[str, object], config: AppConfig) -> dict[str, object]:
    st.subheader("MongoDB Data Manager")
    st.caption(
        "Preview collection records, load sample sales data, edit JSON documents, delete records, and choose a specific document to analyze."
    )

    docs_key = _mongodb_state_key(source_config, "docs")
    editor_key = _mongodb_state_key(source_config, "editor")
    scope_key = _mongodb_state_key(source_config, "scope")
    select_key = _mongodb_state_key(source_config, "selected")
    manual_key = _mongodb_state_key(source_config, "manual")
    limit_key = _mongodb_state_key(source_config, "limit")
    replace_key = _mongodb_state_key(source_config, "replace")
    form_values_key = _mongodb_state_key(source_config, "form-values")
    stats_key = _mongodb_state_key(source_config, "stats")
    trends_key = _mongodb_state_key(source_config, "trends")

    if docs_key not in st.session_state:
        st.session_state[docs_key] = []
    if editor_key not in st.session_state:
        st.session_state[editor_key] = ""
    if limit_key not in st.session_state:
        st.session_state[limit_key] = 20
    if form_values_key not in st.session_state:
        st.session_state[form_values_key] = default_document_form_values()

    left, right = st.columns([1.6, 1.0])

    with left:
        st.markdown("### Collection Preview")
        preview_limit = st.number_input(
            "Preview rows",
            min_value=1,
            max_value=200,
            step=1,
            key=limit_key,
        )
        action_left, action_middle, action_right = st.columns(3)
        if action_left.button("Refresh Preview", use_container_width=True, key=f"refresh::{docs_key}"):
            _refresh_mongodb_preview(source_config, config, docs_key, int(preview_limit))
            _refresh_mongodb_stats(source_config, config, stats_key)
            _refresh_mongodb_trends(source_config, config, trends_key)
        replace_existing = action_middle.checkbox("Replace on seed", key=replace_key)
        if action_right.button("Load Sample Sales", use_container_width=True, key=f"seed::{docs_key}"):
            try:
                outcome = seed_sample_sales_collection(
                    source_config,
                    app_config=config,
                    sample_csv_path=str(ROOT / "data" / "sample_sales.csv"),
                    replace_existing=replace_existing,
                )
            except Exception as error:
                st.error(f"Could not seed sample sales data: {error}")
            else:
                st.success(
                    f"Loaded {outcome['inserted_count']} sample documents into {source_config['database']}.{source_config['collection']}."
                )
                _refresh_mongodb_preview(source_config, config, docs_key, int(preview_limit))
                _refresh_mongodb_stats(source_config, config, stats_key)
                _refresh_mongodb_trends(source_config, config, trends_key)

        stats = st.session_state.get(stats_key)
        if stats:
            metric_left, metric_middle, metric_right = st.columns(3)
            metric_left.metric("Documents", stats.get("document_count", 0))
            metric_middle.metric("Sampled", stats.get("sampled_document_count", 0))
            metric_right.metric("Fields", stats.get("field_count", 0))
            sample_fields = stats.get("sample_fields", [])
            if sample_fields:
                st.caption("Sample fields: " + ", ".join(sample_fields))

        st.markdown("### Bulk CSV Import")
        uploaded_csv = st.file_uploader(
            "Upload CSV into this collection",
            type=["csv"],
            key=f"mongodb-import::{docs_key}",
        )
        import_left, import_right = st.columns(2)
        import_replace_existing = import_left.checkbox(
            "Replace collection before import",
            key=f"import-replace::{docs_key}",
        )
        if import_right.button("Import CSV", use_container_width=True, key=f"import::{docs_key}"):
            if uploaded_csv is None:
                st.error("Choose a CSV file before importing into MongoDB.")
            else:
                try:
                    outcome = import_csv_into_mongodb(
                        source_config,
                        csv_bytes=uploaded_csv.getvalue(),
                        app_config=config,
                        replace_existing=import_replace_existing,
                    )
                except Exception as error:
                    st.error(f"Could not import the CSV into MongoDB: {error}")
                else:
                    st.success(
                        f"Imported {outcome['inserted_count']} records from {uploaded_csv.name}."
                    )
                    _refresh_mongodb_preview(source_config, config, docs_key, int(preview_limit))
                    _refresh_mongodb_stats(source_config, config, stats_key)
                    _refresh_mongodb_trends(source_config, config, trends_key)

        preview_docs = st.session_state.get(docs_key, [])
        trends_payload = st.session_state.get(trends_key)
        if trends_payload and trends_payload.get("series"):
            st.markdown("### Collection Trends")
            trend_options = [series.get("metric", "metric") for series in trends_payload["series"]]
            selected_metric = st.selectbox(
                "Trend metric",
                options=trend_options,
                key=f"trend-metric::{docs_key}",
            )
            selected_series = next(
                (series for series in trends_payload["series"] if series.get("metric") == selected_metric),
                trends_payload["series"][0],
            )
            trend_frame = pd.DataFrame(selected_series.get("points", []))
            if not trend_frame.empty:
                trend_frame["period"] = pd.to_datetime(trend_frame["period"])
                trend_chart = px.line(
                    trend_frame,
                    x="period",
                    y="value",
                    markers=True,
                    title=f"{selected_metric} over time",
                )
                st.plotly_chart(trend_chart, use_container_width=True)
                st.caption(
                    f"Detected date field: {trends_payload.get('date_column') or 'unknown'} | Frequency: {trends_payload.get('frequency') or 'unknown'}"
                )
        elif preview_docs:
            st.caption("Refresh Preview to update collection trends when date-based fields are available.")

        if preview_docs:
            preview_frame = pd.json_normalize(preview_docs, sep="__")
            st.dataframe(preview_frame.head(int(preview_limit)), use_container_width=True)
        else:
            st.info("No preview documents loaded yet. Use Refresh Preview or Load Sample Sales.")

        st.markdown("### Analysis Scope")
        scope = st.radio(
            "Choose what CortexBI should analyze",
            options=["Entire collection", "Specific document"],
            horizontal=True,
            key=scope_key,
        )

        selected_document_id = ""
        available_ids = [str(document.get("_id")) for document in preview_docs if document.get("_id") is not None]
        if scope == "Specific document":
            if available_ids:
                selected_document_id = st.selectbox(
                    "Select a previewed document",
                    options=[""] + available_ids,
                    format_func=lambda value: value or "Choose a document",
                    key=select_key,
                )
            manual_document_id = st.text_input("Or enter a document _id manually", key=manual_key)
            selected_document_id = manual_document_id.strip() or selected_document_id
            if selected_document_id:
                source_config["document_id"] = selected_document_id
                st.info(f"Only document {selected_document_id} will be processed in the next analysis run.")
            else:
                source_config.pop("document_id", None)
        else:
            source_config.pop("document_id", None)

    with right:
        st.markdown("### Document Editor")
        selected_document = next(
            (
                document
                for document in st.session_state.get(docs_key, [])
                if str(document.get("_id")) == str(source_config.get("document_id", ""))
            ),
            None,
        )
        if st.button(
            "Load Selected Into Editor",
            use_container_width=True,
            disabled=selected_document is None,
            key=f"load-editor::{docs_key}",
        ):
            st.session_state[editor_key] = json.dumps(selected_document, indent=2)
            st.session_state[form_values_key] = to_document_form_values(selected_document)

        st.markdown("### Quick Form")
        form_default = st.session_state.get(form_values_key, default_document_form_values())
        with st.form(f"mongodb-form::{docs_key}"):
            form_id = st.text_input("_id", value=str(form_default.get("_id", "")))
            form_order_date = st.text_input("order_date", value=str(form_default.get("order_date", "")))
            form_region = st.text_input("region", value=str(form_default.get("region", "")))
            form_product = st.text_input("product", value=str(form_default.get("product", "")))
            form_segment = st.text_input("customer_segment", value=str(form_default.get("customer_segment", "")))
            form_revenue = st.number_input("revenue", value=float(form_default.get("revenue", 0.0)), step=1000.0)
            form_cost = st.number_input("cost", value=float(form_default.get("cost", 0.0)), step=1000.0)
            form_units = st.number_input("units", min_value=0, value=int(form_default.get("units", 0)), step=1)
            form_notes = st.text_area("notes", value=str(form_default.get("notes", "")))
            apply_form = st.form_submit_button("Use Form Values In Editor", use_container_width=True)

        if apply_form:
            document = {
                "order_date": form_order_date.strip(),
                "region": form_region.strip(),
                "product": form_product.strip(),
                "customer_segment": form_segment.strip(),
                "revenue": form_revenue,
                "cost": form_cost,
                "units": form_units,
            }
            if form_id.strip():
                document["_id"] = form_id.strip()
            if form_notes.strip():
                document["notes"] = form_notes.strip()

            st.session_state[form_values_key] = to_document_form_values(document)
            st.session_state[editor_key] = json.dumps(document, indent=2)

        helper_left, helper_right = st.columns(2)
        if helper_left.button("Fill Sample Form", use_container_width=True, key=f"sample-form::{docs_key}"):
            sample_document = default_document_form_values(sample=True)
            st.session_state[form_values_key] = sample_document
            st.session_state[editor_key] = json.dumps(compose_document_from_form(sample_document), indent=2)
        if helper_right.button("Clear Editor", use_container_width=True, key=f"clear-form::{docs_key}"):
            st.session_state[form_values_key] = default_document_form_values()
            st.session_state[editor_key] = ""

        st.text_area(
            "Document JSON",
            key=editor_key,
            height=260,
            placeholder='{"order_date": "2025-07-01", "region": "North", "revenue": 51000, "cost": 31000, "units": 39}',
        )

        save_left, save_right = st.columns(2)
        if save_left.button("Save Document", use_container_width=True, key=f"save::{docs_key}"):
            try:
                document = json.loads(st.session_state.get(editor_key, "") or "{}")
                if not isinstance(document, dict):
                    raise ValueError("Document JSON must decode to an object.")
                outcome = upsert_mongodb_document(source_config, document, app_config=config)
            except Exception as error:
                st.error(f"Could not save the document: {error}")
            else:
                st.success(f"Document {outcome['status']} successfully.")
                st.session_state[form_values_key] = to_document_form_values(document)
                _refresh_mongodb_preview(source_config, config, docs_key, int(st.session_state[limit_key]))
                _refresh_mongodb_stats(source_config, config, stats_key)
                _refresh_mongodb_trends(source_config, config, trends_key)

        if save_right.button(
            "Delete Selected",
            use_container_width=True,
            disabled=not source_config.get("document_id"),
            key=f"delete::{docs_key}",
        ):
            try:
                outcome = delete_mongodb_document(
                    source_config,
                    str(source_config.get("document_id")),
                    app_config=config,
                )
            except Exception as error:
                st.error(f"Could not delete the document: {error}")
            else:
                st.success(f"Deleted {outcome['deleted_count']} document(s).")
                source_config.pop("document_id", None)
                st.session_state[select_key] = ""
                st.session_state[manual_key] = ""
                st.session_state[form_values_key] = default_document_form_values()
                st.session_state[editor_key] = ""
                _refresh_mongodb_preview(source_config, config, docs_key, int(st.session_state[limit_key]))
                _refresh_mongodb_stats(source_config, config, stats_key)
                _refresh_mongodb_trends(source_config, config, trends_key)

    return source_config


def render_mongodb_connection_picker(
    connection_payload: dict[str, object],
    config: AppConfig,
) -> tuple[str, str]:
    database_key = f"mongodb-picker::{str(connection_payload.get('uri') or connection_payload.get('host') or 'local')}::database"
    collection_key = f"mongodb-picker::{str(connection_payload.get('uri') or connection_payload.get('host') or 'local')}::collection"

    database = config.default_mongodb_database
    collection = config.default_mongodb_collection

    discovery_failed = False
    try:
        databases = list_mongodb_databases(connection_payload, app_config=config)
    except Exception:
        databases = []
        discovery_failed = True

    if databases:
        database = st.selectbox(
            "Database",
            options=databases,
            index=databases.index(config.default_mongodb_database) if config.default_mongodb_database in databases else 0,
            key=database_key,
        )
    else:
        database = st.text_input("Database", value=config.default_mongodb_database, key=database_key)

    collection_payload = dict(connection_payload)
    collection_payload["database"] = database
    try:
        collections = list_mongodb_collections(collection_payload, app_config=config) if database else []
    except Exception:
        collections = []
        discovery_failed = True

    if collections:
        collection = st.selectbox(
            "Collection",
            options=collections,
            index=collections.index(config.default_mongodb_collection) if config.default_mongodb_collection in collections else 0,
            key=collection_key,
        )
    else:
        collection = st.text_input("Collection", value=config.default_mongodb_collection, key=collection_key)

    if discovery_failed:
        st.caption("Database and collection auto-discovery was not available, so CortexBI fell back to manual inputs.")

    return database, collection


def _mongodb_state_key(source_config: dict[str, object], suffix: str) -> str:
    database = str(source_config.get("database") or "analytics")
    collection = str(source_config.get("collection") or "sales")
    return f"mongodb::{database}::{collection}::{suffix}"


def _refresh_mongodb_preview(
    source_config: dict[str, object],
    config: AppConfig,
    docs_key: str,
    limit: int,
) -> None:
    try:
        st.session_state[docs_key] = list_mongodb_documents(source_config, limit=limit, app_config=config)
    except Exception as error:
        st.error(f"Could not load MongoDB preview data: {error}")


def _refresh_mongodb_stats(
    source_config: dict[str, object],
    config: AppConfig,
    stats_key: str,
) -> None:
    try:
        st.session_state[stats_key] = get_mongodb_collection_stats(source_config, app_config=config)
    except Exception as error:
        st.error(f"Could not load MongoDB collection stats: {error}")


def _refresh_mongodb_trends(
    source_config: dict[str, object],
    config: AppConfig,
    trends_key: str,
) -> None:
    try:
        st.session_state[trends_key] = get_mongodb_collection_trends(source_config, app_config=config)
    except Exception as error:
        st.error(f"Could not load MongoDB collection trends: {error}")


def initialize_analysis_history(config: AppConfig) -> None:
    if st.session_state.get("abia_history_initialized"):
        return

    st.session_state["abia_history_initialized"] = True
    st.session_state.setdefault("abia_analysis_history", [])

    try:
        persisted_entries = list_analysis_history_entries(limit=10, app_config=config)
    except Exception:
        st.session_state["abia_history_storage"] = "session"
        return

    restored_entries = [_restore_history_entry(entry) for entry in reversed(persisted_entries)]
    st.session_state["abia_analysis_history"] = restored_entries
    st.session_state["abia_history_storage"] = "mongodb"


def record_analysis_history(
    source_type: str,
    source_payload: dict[str, object],
    result: dict[str, object],
    config: AppConfig,
) -> None:
    history = st.session_state.setdefault("abia_analysis_history", [])
    timestamp = datetime.now(UTC)
    headline_metrics = result.get("statistics", {}).get("headline_metrics", [])
    metric_summary = ", ".join(
        f"{metric.get('label', 'Metric')}: {metric.get('value', 'n/a')}"
        for metric in headline_metrics[:3]
    )
    history_entry = {
        "timestamp": timestamp.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "created_at": timestamp.isoformat(),
        "source_type": source_type,
        "source_payload": copy.deepcopy(source_payload),
        "result": copy.deepcopy(result),
        "summary": metric_summary or "Analysis completed",
    }
    history.append(history_entry)
    st.session_state["abia_analysis_history"] = history[-10:]

    try:
        save_analysis_history_entry(_serialize_history_entry(history_entry), app_config=config)
    except Exception:
        st.session_state["abia_history_storage"] = "session"
    else:
        st.session_state["abia_history_storage"] = "mongodb"


def build_history_comparison(entries: list[dict[str, object]]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for entry in entries:
        result = entry.get("result", {})
        statistics = result.get("statistics", {})
        recommendations = result.get("recommendations", {})
        anomaly_detection = result.get("anomaly_detection", {})
        rows.append(
            {
                "Run": f"{entry.get('timestamp', 'Unknown')} | {str(entry.get('source_type', '')).upper()}",
                "Needs review": bool(result.get("needs_human_review")),
                "Anomalies": anomaly_detection.get("anomaly_count", 0),
                "Anomaly rate": anomaly_detection.get("anomaly_rate", 0.0),
                "Recommendation confidence": recommendations.get("confidence", 0.0),
                "Summary": entry.get("summary", ""),
                "Executive summary": result.get("insights", {}).get("executive_summary", ""),
                "Metrics": "; ".join(
                    f"{metric.get('label', 'Metric')}: {metric.get('value', 'n/a')}"
                    for metric in statistics.get("headline_metrics", [])[:4]
                ),
            }
        )
    return pd.DataFrame(rows)


def render_analysis_history(config: AppConfig) -> None:
    history = st.session_state.get("abia_analysis_history", [])
    if not history:
        return

    st.subheader("Analysis History")
    st.caption("Reload prior runs, rerun them with the same inputs, or compare recent analyses side by side.")
    if st.session_state.get("abia_history_storage") == "mongodb":
        st.caption(
            f"Persistent history is stored in {config.default_mongodb_database}.{config.default_mongodb_history_collection}."
        )
    else:
        st.caption("Persistent MongoDB history is unavailable right now, so history is limited to the current Streamlit session.")

    labels = [
        f"{entry.get('timestamp', 'Unknown')} | {str(entry.get('source_type', '')).upper()} | {entry.get('summary', 'Analysis completed')}"
        for entry in history
    ]
    selected_label = st.selectbox(
        "Saved runs",
        options=labels,
        index=len(labels) - 1,
        key="abia-history-selected",
    )
    selected_index = labels.index(selected_label)
    selected_entry = history[selected_index]

    action_left, action_middle, action_right = st.columns(3)
    if action_left.button("Load Selected Result", use_container_width=True, key="history-load"):
        st.session_state["abia_result"] = copy.deepcopy(selected_entry["result"])

    if action_middle.button("Rerun Selected", use_container_width=True, key="history-rerun"):
        try:
            rerun_result = run_abia_analysis(
                source_type=str(selected_entry["source_type"]),
                source_config=copy.deepcopy(selected_entry["source_payload"]),
                app_config=config,
            )
        except Exception as error:
            st.error(f"Could not rerun the selected analysis: {error}")
        else:
            st.session_state["abia_result"] = rerun_result
            record_analysis_history(
                str(selected_entry["source_type"]),
                copy.deepcopy(selected_entry["source_payload"]),
                rerun_result,
                config,
            )
            st.success("Selected analysis reran successfully.")

    if action_right.button("Clear History", use_container_width=True, key="history-clear"):
        if st.session_state.get("abia_history_storage") == "mongodb":
            try:
                clear_analysis_history_entries(app_config=config)
            except Exception as error:
                st.error(f"Could not clear persisted analysis history: {error}")
                return
        st.session_state["abia_analysis_history"] = []
        return

    compare_labels = st.multiselect(
        "Compare runs",
        options=labels,
        default=labels[-2:] if len(labels) >= 2 else labels,
        max_selections=2,
        key="abia-history-compare",
    )
    if compare_labels:
        compare_entries = [history[labels.index(label)] for label in compare_labels]
        comparison_frame = build_history_comparison(compare_entries)
        if not comparison_frame.empty:
            st.dataframe(comparison_frame, use_container_width=True)


def _serialize_history_entry(entry: dict[str, object]) -> dict[str, Any]:
    return {
        "timestamp": str(entry.get("timestamp", "")),
        "created_at": str(entry.get("created_at", "")),
        "source_type": str(entry.get("source_type", "")),
        "source_payload": _serialize_history_value(entry.get("source_payload")),
        "result": _serialize_history_value(entry.get("result")),
        "summary": str(entry.get("summary", "")),
    }


def _restore_history_entry(entry: dict[str, object]) -> dict[str, object]:
    return {
        "timestamp": str(entry.get("timestamp", "")),
        "created_at": str(entry.get("created_at", "")),
        "source_type": str(entry.get("source_type", "")),
        "source_payload": _deserialize_history_value(entry.get("source_payload")),
        "result": _deserialize_history_value(entry.get("result")),
        "summary": str(entry.get("summary", "")),
    }


def _serialize_history_value(value: Any) -> Any:
    if isinstance(value, pd.DataFrame):
        preview = value.head(250).to_dict(orient="records")
        return {
            "__cortexbi_type__": "dataframe",
            "row_count": int(len(value.index)),
            "records": _serialize_history_value(preview),
        }
    if isinstance(value, dict):
        return {str(key): _serialize_history_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize_history_value(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize_history_value(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bytes):
        return value
    if isinstance(value, (str, bool)) or value is None:
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if math.isfinite(value):
            return float(value)
        return str(value)
    return str(value)


def _deserialize_history_value(value: Any) -> Any:
    if isinstance(value, dict):
        if value.get("__cortexbi_type__") == "dataframe":
            records = value.get("records", [])
            if isinstance(records, list):
                return pd.DataFrame(_deserialize_history_value(records))
            return pd.DataFrame()
        return {str(key): _deserialize_history_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_deserialize_history_value(item) for item in value]
    return value


def default_document_form_values(sample: bool = False) -> dict[str, object]:
    if sample:
        return {
            "_id": "",
            "order_date": "2025-07-01",
            "region": "North",
            "product": "Insights Cloud",
            "customer_segment": "Enterprise",
            "revenue": 61000.0,
            "cost": 37800.0,
            "units": 44,
            "notes": "Sample document created from CortexBI quick form.",
        }
    return {
        "_id": "",
        "order_date": "",
        "region": "",
        "product": "",
        "customer_segment": "",
        "revenue": 0.0,
        "cost": 0.0,
        "units": 0,
        "notes": "",
    }


def to_document_form_values(document: dict[str, object]) -> dict[str, object]:
    values = default_document_form_values()
    values.update(
        {
            "_id": str(document.get("_id", "")),
            "order_date": str(document.get("order_date", "")),
            "region": str(document.get("region", "")),
            "product": str(document.get("product", "")),
            "customer_segment": str(document.get("customer_segment", document.get("customer__segment", ""))),
            "revenue": float(document.get("revenue", 0.0) or 0.0),
            "cost": float(document.get("cost", 0.0) or 0.0),
            "units": int(document.get("units", 0) or 0),
            "notes": str(document.get("notes", "")),
        }
    )
    return values


def compose_document_from_form(values: dict[str, object]) -> dict[str, object]:
    document = {
        "order_date": str(values.get("order_date", "")).strip(),
        "region": str(values.get("region", "")).strip(),
        "product": str(values.get("product", "")).strip(),
        "customer_segment": str(values.get("customer_segment", "")).strip(),
        "revenue": float(values.get("revenue", 0.0) or 0.0),
        "cost": float(values.get("cost", 0.0) or 0.0),
        "units": int(values.get("units", 0) or 0),
    }
    if str(values.get("_id", "")).strip():
        document["_id"] = str(values["_id"]).strip()
    if str(values.get("notes", "")).strip():
        document["notes"] = str(values["notes"]).strip()
    return document


def render_testing_samples() -> None:
    with st.expander("Testing Samples", expanded=False):
        st.markdown(
            """
### MongoDB Sample Inputs

Use local MongoDB defaults in the app:

```text
Connection URI: mongodb://localhost:27017/
Database: analytics
Collection: sales
Filter JSON: {"region": "North"}
Projection JSON: {"_id": 1, "order_date": 1, "product": 1, "customer_segment": 1, "revenue": 1, "cost": 1, "units": 1}
```

To test full collection analysis, click `Load Sample Sales`, then `Refresh Preview`, then run CortexBI.

To test single-document analysis:

1. Click `Refresh Preview`.
2. Choose `Specific document`.
3. Pick one `_id` from the preview or type it manually.
4. Run CortexBI.

### Public API Samples

Sample 1: Sales-like cart totals from DummyJSON

```text
Endpoint URL: https://dummyjson.com/carts?limit=30
Method: GET
Headers JSON: {}
Query Params JSON: {}
Request Body JSON: {}
Records Path: carts
```

Sample 2: Product catalog analysis

```text
Endpoint URL: https://dummyjson.com/products?limit=50
Method: GET
Headers JSON: {}
Query Params JSON: {}
Request Body JSON: {}
Records Path: products
```

### Alert Webhook Sample

Use this to verify alert delivery without setting up your own webhook server:

```text
Alert webhook URL: https://httpbin.org/post
```

### Human Review Sample Inputs

```text
Require analyst review before final report: checked
Reviewer: Finance Lead
Review decision: Pending
Review notes: Confirm whether June revenue includes one-off enterprise contracts.
```

### KPI Target Sample

```text
KPI Targets JSON: {"revenue": 120000, "units": 100}
```

### Ask CortexBI Sample Questions

```text
What is total revenue?
Top 3 regions by revenue
Are we on target for revenue?
What changed versus the previous period?
Plot revenue by region
Plot revenue trend over time
```
"""
        )


def parse_json_object(
    raw_value: str,
    field_name: str,
    empty_value: dict[str, object] | None,
) -> tuple[dict[str, object] | None, bool]:
    stripped = raw_value.strip()
    if not stripped:
        return empty_value, True

    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as error:
        st.error(f"{field_name} must be valid JSON: {error.msg}.")
        return None, False

    if not isinstance(parsed, dict):
        st.error(f"{field_name} must decode to a JSON object.")
        return None, False

    return parsed, True


def render_empty_state() -> None:
    st.info(
        "Start with local MongoDB, upload a CSV, or pull JSON from an API, then run CortexBI to generate executive insights and recommendations."
    )
    st.markdown(
        """
### What CortexBI Does

- Data ingestion agent: loads CSVs, MongoDB collections, or JSON API payloads and validates the schema.
- Data processing agent: standardizes columns, handles missing data, and engineers time features.
- Statistical analysis agent: computes KPIs, correlations, trends, and category breakdowns.
- Anomaly detection agent: flags outlier transactions or records.
- Insight and strategy agents: translate findings into business language and recommended actions.
- Report generation agent: assembles executive-ready markdown, HTML, and JSON reports.
"""
    )


def render_dashboard(result: dict[str, object], config: AppConfig) -> None:
    statistics = result.get("statistics", {})
    insights = result.get("insights", {})
    recommendations = result.get("recommendations", {})
    validation = result.get("validation", {})
    processing_summary = result.get("processing_summary", {})
    anomaly_detection = result.get("anomaly_detection", {})
    report = result.get("report", {})
    processed_data = result.get("processed_data")
    human_review = result.get("human_review", {})
    alert_dispatch = result.get("alert_dispatch", {})

    if result.get("needs_human_review"):
        st.warning("CortexBI recommends human review because the dataset quality or anomaly density indicates elevated decision risk.")

    st.subheader("Executive Summary")
    st.write(insights.get("executive_summary", "No executive summary available."))

    render_metrics(statistics.get("headline_metrics", []))

    summary_tab, intelligence_tab, quality_tab, visuals_tab, anomaly_tab, action_tab, chat_tab, report_tab = st.tabs(
        ["Summary", "Intelligence", "Data Quality", "Visuals", "Anomalies", "Recommendations", "Ask CortexBI", "Report"]
    )

    with summary_tab:
        st.markdown("### Insight Highlights")
        for point in insights.get("key_points", []):
            st.markdown(f"- {point}")
        st.markdown("### Business Implications")
        for implication in insights.get("business_implications", []):
            st.markdown(f"- {implication}")

    with intelligence_tab:
        render_advanced_intelligence(statistics)

    with quality_tab:
        left, right = st.columns(2)
        left.metric("Rows", validation.get("row_count", 0))
        right.metric("Columns", validation.get("column_count", 0))
        left.metric("Duplicate rows removed", processing_summary.get("duplicates_removed", 0))
        right.metric("Missing values resolved", processing_summary.get("missing_values_before", 0) - processing_summary.get("missing_values_after", 0))

        issues = result.get("issues", [])
        if issues:
            st.markdown("### Data Issues")
            for issue in issues:
                st.markdown(f"- {issue}")

        with st.expander("Processed data preview", expanded=False):
            if isinstance(processed_data, pd.DataFrame):
                st.dataframe(processed_data.head(100), use_container_width=True)

    with visuals_tab:
        render_visuals(processed_data if isinstance(processed_data, pd.DataFrame) else pd.DataFrame(), statistics)

    with anomaly_tab:
        if anomaly_detection:
            st.metric("Anomalies detected", anomaly_detection.get("anomaly_count", 0))
            st.metric("Anomaly rate", f"{anomaly_detection.get('anomaly_rate', 0.0):.1%}")
            for alert in anomaly_detection.get("alerts", []):
                st.markdown(f"- {alert}")
            anomaly_rows = anomaly_detection.get("top_anomalies", [])
            if anomaly_rows:
                st.dataframe(pd.DataFrame(anomaly_rows), use_container_width=True)
            
            # NEW: Root Cause Analysis
            root_causes = result.get("root_causes", [])
            if root_causes:
                st.markdown("### Root Cause Analysis")
                st.write("Contributing factors to detected anomalies:")
                rca_frame = pd.DataFrame(root_causes)
                st.dataframe(rca_frame, use_container_width=True)
                rca_chart = px.bar(
                    rca_frame,
                    x="metric",
                    y="contribution_score",
                    color="direction",
                    title="Root cause contribution scores",
                )
                st.plotly_chart(rca_chart, use_container_width=True)
        else:
            st.info("No anomaly analysis was produced for this run.")

    with action_tab:
        st.markdown("### Strategy Narrative")
        st.write(recommendations.get("narrative", "No strategic narrative available."))
        if human_review:
            st.markdown("### Human Review")
            st.write(f"Status: {human_review.get('status', 'not_requested')}")
            if human_review.get("reviewer"):
                st.write(f"Reviewer: {human_review['reviewer']}")
            if human_review.get("notes"):
                st.write(f"Notes: {human_review['notes']}")
        st.markdown("### Recommended Actions")
        for action in recommendations.get("actions", []):
            st.markdown(f"- {action}")
        st.metric("Recommendation confidence", recommendations.get("confidence", 0.0))
        st.metric("Recommendation finalized", "Yes" if recommendations.get("finalized", True) else "No")

    with chat_tab:
        render_query_assistant(result, config)

    with report_tab:
        markdown_report = report.get("markdown", "")
        html_report = report.get("html", "")
        json_report = report.get("json", "")
        st.markdown(markdown_report)
        left, middle, right = st.columns(3)
        left.download_button(
            "Download Markdown",
            data=markdown_report,
            file_name="cortexbi_report.md",
            mime="text/markdown",
            use_container_width=True,
        )
        middle.download_button(
            "Download HTML",
            data=html_report,
            file_name="cortexbi_report.html",
            mime="text/html",
            use_container_width=True,
        )
        right.download_button(
            "Download JSON",
            data=json_report,
            file_name="cortexbi_report.json",
            mime="application/json",
            use_container_width=True,
        )
        if alert_dispatch:
            st.markdown("### Alert Dispatch")
            st.write(f"Status: {alert_dispatch.get('status', 'not_configured')}")
            st.write(alert_dispatch.get("detail", "No alert delivery activity was recorded."))


def render_advanced_intelligence(statistics: dict[str, object]) -> None:
    unit_economics = statistics.get("unit_economics", [])
    if unit_economics:
        st.markdown("### Unit Economics")
        metric_columns = st.columns(min(len(unit_economics), 4))
        for index, metric in enumerate(unit_economics[:4]):
            metric_columns[index].metric(metric.get("label", "Metric"), metric.get("value", "n/a"))

    period_comparison = statistics.get("period_comparison", [])
    if period_comparison:
        st.markdown("### Period Comparison")
        comparison_frame = pd.DataFrame(period_comparison)
        st.dataframe(comparison_frame, use_container_width=True)

    forecast_analysis = statistics.get("forecast_analysis", [])
    if forecast_analysis:
        st.markdown("### Forecast Outlook")
        forecast_frame = pd.DataFrame(forecast_analysis)
        st.dataframe(forecast_frame, use_container_width=True)

    concentration_analysis = statistics.get("concentration_analysis", [])
    if concentration_analysis:
        st.markdown("### Concentration Risk")
        concentration_frame = pd.DataFrame(concentration_analysis)
        st.dataframe(concentration_frame, use_container_width=True)
        chart_frame = concentration_frame.copy()
        chart_frame["top_share"] = chart_frame["top_share"].astype(float)
        concentration_chart = px.bar(
            chart_frame,
            x="dimension",
            y="top_share",
            color="risk_level",
            title="Top-category concentration by dimension",
        )
        st.plotly_chart(concentration_chart, use_container_width=True)

    target_tracking = statistics.get("target_tracking", [])
    if target_tracking:
        st.markdown("### KPI Target Tracking")
        target_frame = pd.DataFrame(target_tracking)
        st.dataframe(target_frame, use_container_width=True)
        target_chart = px.bar(
            target_frame,
            x="metric_column",
            y="variance_pct",
            color="status",
            title="Variance to target by metric",
        )
        st.plotly_chart(target_chart, use_container_width=True)

    # NEW: RFM Segmentation
    rfm_segmentation = statistics.get("rfm_segmentation", {})
    rfm_segments = rfm_segmentation.get("segments", [])
    if rfm_segments:
        st.markdown("### Customer Segmentation (RFM Analysis)")
        st.write(rfm_segmentation.get("summary", ""))
        rfm_frame = pd.DataFrame(rfm_segments)
        st.dataframe(rfm_frame, use_container_width=True)
        rfm_chart = px.bar(
            rfm_frame,
            x="segment",
            y="customer_count",
            title="Customer distribution by RFM segment",
        )
        st.plotly_chart(rfm_chart, use_container_width=True)

    # NEW: Lifecycle Stages
    lifecycle_stages = statistics.get("lifecycle_stages", {})
    lifecycle_list = lifecycle_stages.get("stages", [])
    if lifecycle_list:
        st.markdown("### Lifecycle Stages")
        st.write(lifecycle_stages.get("summary", ""))
        lifecycle_frame = pd.DataFrame(lifecycle_list)
        st.dataframe(lifecycle_frame, use_container_width=True)
        lifecycle_chart = px.pie(
            lifecycle_frame,
            values="count",
            names="stage",
            title="Entity distribution by lifecycle stage",
        )
        st.plotly_chart(lifecycle_chart, use_container_width=True)

    # NEW: Sensitivity Analysis
    sensitivity_analysis = statistics.get("sensitivity_analysis", {})
    sensitivity_metrics = sensitivity_analysis.get("metrics", [])
    if sensitivity_metrics:
        st.markdown("### Parameter Sensitivity Analysis")
        st.write(f"**Outcome metric:** {sensitivity_analysis.get('outcome_metric', 'Unknown')}")
        st.write(sensitivity_analysis.get("summary", ""))
        sensitivity_frame = pd.DataFrame(sensitivity_metrics)
        st.dataframe(sensitivity_frame, use_container_width=True)
        sensitivity_chart = px.bar(
            sensitivity_frame,
            x="metric",
            y="correlation",
            color="leverage",
            title="Metric correlation with primary outcome (elasticity impact)",
        )
        st.plotly_chart(sensitivity_chart, use_container_width=True)

    if not any([unit_economics, period_comparison, forecast_analysis, concentration_analysis, target_tracking, rfm_segments, lifecycle_list, sensitivity_metrics]):
        st.info("Advanced business intelligence outputs were not available for this dataset.")


def render_query_assistant(result: dict[str, object], config: AppConfig) -> None:
    run_id = str(result.get("run_id") or "default")
    chat_key = f"cortexbi-chat::{run_id}"
    if chat_key not in st.session_state:
        st.session_state[chat_key] = [
            {
                "role": "assistant",
                "content": "Ask about totals, trends, anomalies, root causes, customer segments, sensitivity drivers, forecasts, or what-if scenarios.",
                "table": [],
                "chart": None,
            }
        ]

    st.caption("Try: 'What is total revenue?', 'Why did anomalies happen?', 'What are the customer segments?', 'Which metrics drive profit?', or 'What if revenue increases 10%?'")
    clear_chat = st.button("Clear Chat", key=f"clear-chat::{run_id}")
    if clear_chat:
        st.session_state[chat_key] = [
            {
                "role": "assistant",
                "content": "Chat cleared. Ask a new business question.",
                "table": [],
                "chart": None,
            }
        ]

    chat_history = st.session_state.get(chat_key, [])
    for message in chat_history:
        with st.chat_message(message.get("role", "assistant")):
            st.write(message.get("content", ""))
            chart = message.get("chart")
            if isinstance(chart, dict):
                render_chat_chart(chart)
            table = message.get("table", [])
            if table:
                st.dataframe(pd.DataFrame(table), use_container_width=True)

    question = st.chat_input(
        "Ask CortexBI about this analysis",
        key=f"chat-input::{run_id}",
    )
    if question:
        with st.chat_message("user"):
            st.write(question)
        chat_history.append({"role": "user", "content": question, "table": [], "chart": None})
        response = answer_business_question(question, result, app_config=config)
        assistant_message = {
            "role": "assistant",
            "content": response.get("answer", "No answer was generated."),
            "table": response.get("table", []),
            "chart": response.get("chart"),
        }
        chat_history.append(assistant_message)
        st.session_state[chat_key] = chat_history
        with st.chat_message("assistant"):
            st.write(assistant_message["content"])
            if isinstance(assistant_message["chart"], dict):
                render_chat_chart(assistant_message["chart"])
            if assistant_message["table"]:
                st.dataframe(pd.DataFrame(assistant_message["table"]), use_container_width=True)


def render_chat_chart(chart: dict[str, object]) -> None:
    data = chart.get("data", [])
    x_column = str(chart.get("x") or "")
    y_column = str(chart.get("y") or "")
    title = str(chart.get("title") or "Chart")
    kind = str(chart.get("kind") or "bar")
    if not isinstance(data, list) or not data or not x_column or not y_column:
        return

    frame = pd.DataFrame(data)
    if frame.empty or x_column not in frame.columns or y_column not in frame.columns:
        return

    if kind == "line":
        if pd.api.types.is_object_dtype(frame[x_column]) or pd.api.types.is_string_dtype(frame[x_column]):
            converted = pd.to_datetime(frame[x_column], errors="coerce", format="mixed")
            if converted.notna().any():
                frame[x_column] = converted
        figure = px.line(frame, x=x_column, y=y_column, markers=True, title=title)
    else:
        figure = px.bar(frame, x=x_column, y=y_column, title=title)
    st.plotly_chart(figure, use_container_width=True)


def render_metrics(metrics: list[dict[str, str]]) -> None:
    if not metrics:
        return
    columns = st.columns(len(metrics))
    for index, metric in enumerate(metrics):
        columns[index].metric(metric["label"], metric["value"])


def render_visuals(frame: pd.DataFrame, statistics: dict[str, object]) -> None:
    if frame.empty:
        st.info("No processed data is available for charting.")
        return

    trend_analysis = statistics.get("trend_analysis", [])
    if trend_analysis:
        trend = trend_analysis[0]
        trend_frame = pd.DataFrame(trend.get("points", []))
        if not trend_frame.empty:
            trend_frame["period"] = pd.to_datetime(trend_frame["period"])
            figure = px.line(
                trend_frame,
                x="period",
                y="value",
                markers=True,
                title=f"Trend for {trend['metric_column']}",
            )
            st.plotly_chart(figure, use_container_width=True)

    numeric_columns = [
        column
        for column in frame.select_dtypes(include=["number"]).columns.tolist()
        if not column.startswith("abia_") and not column.endswith(("_year", "_month", "_quarter"))
    ]
    datetime_columns = frame.select_dtypes(include=["datetime", "datetimetz"]).columns.tolist()
    categorical_columns = [
        column
        for column in frame.columns
        if column not in numeric_columns and column not in datetime_columns and not column.startswith("abia_")
    ]

    if categorical_columns and numeric_columns:
        breakdown = (
            frame.groupby(categorical_columns[0], dropna=False)[numeric_columns[0]]
            .sum()
            .reset_index()
            .sort_values(numeric_columns[0], ascending=False)
            .head(10)
        )
        figure = px.bar(
            breakdown,
            x=categorical_columns[0],
            y=numeric_columns[0],
            title=f"{numeric_columns[0]} by {categorical_columns[0]}",
        )
        st.plotly_chart(figure, use_container_width=True)

    if len(numeric_columns) >= 2 and "abia_is_anomaly" in frame.columns:
        scatter = px.scatter(
            frame,
            x=numeric_columns[0],
            y=numeric_columns[1],
            color=frame["abia_is_anomaly"].map({True: "Anomaly", False: "Normal"}),
            title="Anomaly distribution",
            hover_data=frame.columns[: min(5, len(frame.columns))],
        )
        st.plotly_chart(scatter, use_container_width=True)


if __name__ == "__main__":
    main()