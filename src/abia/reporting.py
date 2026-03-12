from __future__ import annotations

import json
from html import escape
from datetime import UTC, datetime
from typing import Any


def build_report_payload(state: dict[str, Any]) -> dict[str, Any]:
    metadata = state.get("metadata", {})
    statistics = state.get("statistics", {})
    anomaly_detection = state.get("anomaly_detection", {})
    root_causes = state.get("root_causes", [])
    insights = state.get("insights", {})
    recommendations = state.get("recommendations", {})
    validation = state.get("validation", {})
    processing_summary = state.get("processing_summary", {})
    human_review = state.get("human_review", {})
    alert_dispatch = state.get("alert_dispatch", {})

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "source": {
            "type": state.get("source_type", "unknown"),
            "name": metadata.get("source_name", "unknown"),
            "rows": validation.get("row_count", 0),
            "columns": validation.get("column_count", 0),
        },
        "executive_summary": insights.get("executive_summary", "No executive summary available."),
        "headline_metrics": statistics.get("headline_metrics", []),
        "data_quality": {
            "duplicates_removed": processing_summary.get("duplicates_removed", 0),
            "missing_values_before": processing_summary.get("missing_values_before", 0),
            "missing_values_after": processing_summary.get("missing_values_after", 0),
            "human_review_required": state.get("needs_human_review", False),
            "issues": state.get("issues", []),
            "conversion_notes": processing_summary.get("conversion_notes", []),
        },
        "statistical_findings": {
            "correlations": statistics.get("top_correlations", []),
            "trend_analysis": statistics.get("trend_analysis", []),
            "period_comparison": statistics.get("period_comparison", []),
            "forecast_analysis": statistics.get("forecast_analysis", []),
            "concentration_analysis": statistics.get("concentration_analysis", []),
            "unit_economics": statistics.get("unit_economics", []),
            "target_tracking": statistics.get("target_tracking", []),
            "rfm_segmentation": statistics.get("rfm_segmentation", {}),
            "lifecycle_stages": statistics.get("lifecycle_stages", {}),
            "sensitivity_analysis": statistics.get("sensitivity_analysis", {}),
            "category_breakdowns": statistics.get("category_breakdowns", {}),
        },
        "anomaly_review": {
            "alerts": anomaly_detection.get("alerts", []),
            "top_anomalies": anomaly_detection.get("top_anomalies", []),
            "root_causes": root_causes,
        },
        "human_review": human_review,
        "strategic_recommendations": {
            "narrative": recommendations.get("narrative", "No strategy narrative available."),
            "actions": recommendations.get("actions", []),
            "confidence": recommendations.get("confidence", 0.0),
            "finalized": recommendations.get("finalized", True),
        },
        "alert_dispatch": alert_dispatch,
    }


def build_report_markdown(state: dict[str, Any]) -> str:
    payload = build_report_payload(state)
    headline_metrics = payload["headline_metrics"]
    correlations = payload["statistical_findings"]["correlations"]
    period_comparison = payload["statistical_findings"]["period_comparison"]
    forecast_analysis = payload["statistical_findings"]["forecast_analysis"]
    concentration_analysis = payload["statistical_findings"]["concentration_analysis"]
    unit_economics = payload["statistical_findings"]["unit_economics"]
    target_tracking = payload["statistical_findings"]["target_tracking"]
    rfm_segmentation = payload["statistical_findings"]["rfm_segmentation"]
    lifecycle_stages = payload["statistical_findings"]["lifecycle_stages"]
    sensitivity_analysis = payload["statistical_findings"]["sensitivity_analysis"]
    root_causes = payload["anomaly_review"].get("root_causes", [])
    anomaly_alerts = payload["anomaly_review"]["alerts"]
    actions = payload["strategic_recommendations"]["actions"]
    issues = payload["data_quality"]["issues"]
    conversion_notes = payload["data_quality"]["conversion_notes"]
    human_review = payload.get("human_review", {})
    alert_dispatch = payload.get("alert_dispatch", {})

    metric_lines = "\n".join(f"- {item['label']}: {item['value']}" for item in headline_metrics) or "- No headline metrics available"
    correlation_lines = "\n".join(
        f"- {item['left']} vs {item['right']}: correlation {item['correlation']}"
        for item in correlations
    ) or "- No strong correlations detected"
    period_lines = "\n".join(
        f"- {item['metric_column']}: {item['direction']} {item['delta_pct']}% from {item['previous_period']} to {item['current_period']}"
        for item in period_comparison
    ) or "- No period comparison available"
    forecast_lines = "\n".join(
        f"- {item['metric_column']}: forecast {item['forecast_value']} for {item['next_period']} ({item['projected_change_pct']}%, {item['confidence']} confidence)"
        for item in forecast_analysis
    ) or "- No forecast was generated"
    concentration_lines = "\n".join(
        f"- {item['dimension']}: top category {item['top_category']} contributes {item['top_share']:.1%} of {item['metric_column']} ({item['risk_level']} risk)"
        for item in concentration_analysis
    ) or "- No concentration risks were detected"
    unit_economics_lines = "\n".join(
        f"- {item['label']}: {item['value']}"
        for item in unit_economics
    ) or "- No unit economics metrics available"
    target_lines = "\n".join(
        f"- {item['metric_column']}: actual {item['actual_value']} vs target {item['target_value']} ({item['variance_pct']}%, {item['status']})"
        for item in target_tracking
    ) or "- No KPI targets were configured"
    
    # New sections
    rfm_segments = rfm_segmentation.get("segments", [])
    rfm_lines = "\n".join(
        f"- {seg['segment']}: {seg['customer_count']} customers (Avg lifetime value: ${seg['avg_monetary_value']:.2f})"
        for seg in rfm_segments
    ) or "- RFM segmentation not available"
    
    lifecycle_list = lifecycle_stages.get("stages", [])
    lifecycle_lines = "\n".join(
        f"- {stage['stage']}: {stage['count']} entities ({stage['percentage']:.1f}%)"
        for stage in lifecycle_list
    ) or "- Lifecycle analysis not available"
    
    sensitivity_metrics = sensitivity_analysis.get("metrics", [])
    sensitivity_lines = "\n".join(
        f"- {m['metric']}: correlation {m['correlation']}, elasticity {m['elasticity']} ({m['leverage']} leverage)"
        for m in sensitivity_metrics
    ) or "- Sensitivity analysis not available"
    
    root_cause_lines = "\n".join(
        f"- {rc['metric']}: {rc['direction']} baseline (contribution score: {rc['contribution_score']:.0f})"
        for rc in root_causes
    ) or "- No root causes identified"
    
    anomaly_lines = "\n".join(f"- {alert}" for alert in anomaly_alerts) or "- No anomaly alerts"
    action_lines = "\n".join(f"- {action}" for action in actions) or "- No strategic actions proposed"
    issue_lines = "\n".join(f"- {issue}" for issue in issues) or "- No structural data issues flagged"
    conversion_lines = "\n".join(f"- {note}" for note in conversion_notes) or "- No conversion adjustments were recorded"
    review_lines = "\n".join(
        [
            f"- Status: {human_review.get('status', 'not_requested')}",
            f"- Reviewer: {human_review.get('reviewer', 'Unassigned')}",
            f"- Notes: {human_review.get('notes', 'No reviewer notes provided.')}",
        ]
    )
    alert_dispatch_lines = "\n".join(
        [
            f"- Status: {alert_dispatch.get('status', 'not_configured')}",
            f"- Delivered: {alert_dispatch.get('delivered', False)}",
            f"- Detail: {alert_dispatch.get('detail', 'No alert dispatch activity recorded.')}",
        ]
    )

    return f"""# Autonomous Business Intelligence Report

Generated at: {payload['generated_at']}

## Source Context

- Source type: {payload['source']['type']}
- Source name: {payload['source']['name']}
- Rows ingested: {payload['source']['rows']}
- Columns ingested: {payload['source']['columns']}

## Executive Summary

{payload['executive_summary']}

## Headline Metrics

{metric_lines}

## Data Quality and Processing

- Duplicate rows removed: {payload['data_quality']['duplicates_removed']}
- Missing values before cleaning: {payload['data_quality']['missing_values_before']}
- Missing values after cleaning: {payload['data_quality']['missing_values_after']}
- Human review required: {payload['data_quality']['human_review_required']}

### Data Issues

{issue_lines}

### Conversion Notes

{conversion_lines}

## Statistical Findings

### Correlations

{correlation_lines}

### Period Comparison

{period_lines}

### Forecast Outlook

{forecast_lines}

### Concentration Risk

{concentration_lines}

### Unit Economics

{unit_economics_lines}

### KPI Targets

{target_lines}

## Customer & Entity Cohort Analysis

### RFM Segmentation (Recency, Frequency, Monetary)

{rfm_lines}

### Lifecycle Stages

{lifecycle_lines}

## Strategic Sensitivity Analysis

Metric impact on key outcomes (elasticity: % change in outcome per 1% input change):

{sensitivity_lines}

## Anomaly Review

### Detected Anomalies

{anomaly_lines}

### Root Cause Analysis

Contributing factors to anomalies:

{root_cause_lines}

## Human Review

{review_lines}

## Strategic Recommendations

{payload['strategic_recommendations']['narrative']}

### Recommended Actions

{action_lines}

## Alert Dispatch

{alert_dispatch_lines}
"""


def build_report_html(state: dict[str, Any]) -> str:
    payload = build_report_payload(state)

    def render_list(items: list[str]) -> str:
        if not items:
            return "<li>None</li>"
        return "".join(f"<li>{escape(str(item))}</li>" for item in items)

    def render_metrics(metrics: list[dict[str, Any]]) -> str:
        if not metrics:
            return "<li>No headline metrics available</li>"
        return "".join(
            f"<li><strong>{escape(str(item['label']))}:</strong> {escape(str(item['value']))}</li>"
            for item in metrics
        )

    rfm_segments = payload["statistical_findings"].get("rfm_segmentation", {}).get("segments", [])
    lifecycle_stages = payload["statistical_findings"].get("lifecycle_stages", {}).get("stages", [])
    sensitivity_metrics = payload["statistical_findings"].get("sensitivity_analysis", {}).get("metrics", [])
    root_causes = payload["anomaly_review"].get("root_causes", [])

    return f"""<!DOCTYPE html>
<html lang=\"en\">
<head>
    <meta charset=\"utf-8\" />
    <title>ABIA Report</title>
    <style>
        body {{ font-family: Segoe UI, sans-serif; margin: 32px; color: #16202a; }}
        h1, h2, h3 {{ color: #0f4c5c; }}
        section {{ margin-bottom: 24px; }}
        .meta {{ color: #49626f; }}
    </style>
</head>
<body>
    <h1>Autonomous Business Intelligence Report</h1>
    <p class=\"meta\">Generated at: {escape(payload['generated_at'])}</p>
    <section>
        <h2>Executive Summary</h2>
        <p>{escape(payload['executive_summary'])}</p>
    </section>
    <section>
        <h2>Source Context</h2>
        <ul>
            <li><strong>Source type:</strong> {escape(str(payload['source']['type']))}</li>
            <li><strong>Source name:</strong> {escape(str(payload['source']['name']))}</li>
            <li><strong>Rows:</strong> {escape(str(payload['source']['rows']))}</li>
            <li><strong>Columns:</strong> {escape(str(payload['source']['columns']))}</li>
        </ul>
    </section>
    <section>
        <h2>Headline Metrics</h2>
        <ul>{render_metrics(payload['headline_metrics'])}</ul>
    </section>
    <section>
        <h2>Advanced Business Intelligence</h2>
        <h3>Period Comparison</h3>
        <ul>{render_list([f"{item['metric_column']}: {item['direction']} {item['delta_pct']}% from {item['previous_period']} to {item['current_period']}" for item in payload['statistical_findings']['period_comparison']])}</ul>
        <h3>Forecast Outlook</h3>
        <ul>{render_list([f"{item['metric_column']}: forecast {item['forecast_value']} for {item['next_period']} ({item['projected_change_pct']}%, {item['confidence']} confidence)" for item in payload['statistical_findings']['forecast_analysis']])}</ul>
        <h3>Concentration Risk</h3>
        <ul>{render_list([f"{item['dimension']}: top category {item['top_category']} contributes {item['top_share']:.1%} of {item['metric_column']} ({item['risk_level']} risk)" for item in payload['statistical_findings']['concentration_analysis']])}</ul>
        <h3>Unit Economics</h3>
        <ul>{render_list([f"{item['label']}: {item['value']}" for item in payload['statistical_findings']['unit_economics']])}</ul>
        <h3>KPI Targets</h3>
        <ul>{render_list([f"{item['metric_column']}: actual {item['actual_value']} vs target {item['target_value']} ({item['variance_pct']}%, {item['status']})" for item in payload['statistical_findings']['target_tracking']])}</ul>
        <h3>RFM Segmentation</h3>
        <ul>{render_list([f"{item['segment']}: {item['customer_count']} entities, average value {item['avg_monetary_value']}" for item in rfm_segments])}</ul>
        <h3>Lifecycle Stages</h3>
        <ul>{render_list([f"{item['stage']}: {item['count']} entities ({item['percentage']}%)" for item in lifecycle_stages])}</ul>
        <h3>Sensitivity Analysis</h3>
        <ul>{render_list([f"{item['metric']}: correlation {item['correlation']}, elasticity {item['elasticity']} ({item['leverage']} leverage)" for item in sensitivity_metrics])}</ul>
    </section>
    <section>
        <h2>Data Quality</h2>
        <ul>
            <li><strong>Duplicate rows removed:</strong> {escape(str(payload['data_quality']['duplicates_removed']))}</li>
            <li><strong>Missing values before cleaning:</strong> {escape(str(payload['data_quality']['missing_values_before']))}</li>
            <li><strong>Missing values after cleaning:</strong> {escape(str(payload['data_quality']['missing_values_after']))}</li>
            <li><strong>Human review required:</strong> {escape(str(payload['data_quality']['human_review_required']))}</li>
        </ul>
        <h3>Issues</h3>
        <ul>{render_list(payload['data_quality']['issues'])}</ul>
        <h3>Conversion Notes</h3>
        <ul>{render_list(payload['data_quality']['conversion_notes'])}</ul>
    </section>
    <section>
        <h2>Anomaly Review</h2>
        <ul>{render_list(payload['anomaly_review']['alerts'])}</ul>
        <h3>Root Causes</h3>
        <ul>{render_list([f"{item['metric']}: {item['direction']} baseline, possible driver: {item['possible_driver']}" for item in root_causes])}</ul>
    </section>
    <section>
        <h2>Human Review</h2>
        <ul>
            <li><strong>Status:</strong> {escape(str(payload['human_review'].get('status', 'not_requested')))}</li>
            <li><strong>Reviewer:</strong> {escape(str(payload['human_review'].get('reviewer', 'Unassigned')))}</li>
            <li><strong>Notes:</strong> {escape(str(payload['human_review'].get('notes', 'No reviewer notes provided.')))}</li>
        </ul>
    </section>
    <section>
        <h2>Strategic Recommendations</h2>
        <p>{escape(str(payload['strategic_recommendations']['narrative']))}</p>
        <h3>Recommended Actions</h3>
        <ul>{render_list(payload['strategic_recommendations']['actions'])}</ul>
    </section>
    <section>
        <h2>Alert Dispatch</h2>
        <ul>
            <li><strong>Status:</strong> {escape(str(payload['alert_dispatch'].get('status', 'not_configured')))}</li>
            <li><strong>Delivered:</strong> {escape(str(payload['alert_dispatch'].get('delivered', False)))}</li>
            <li><strong>Detail:</strong> {escape(str(payload['alert_dispatch'].get('detail', 'No alert dispatch activity recorded.')))}</li>
        </ul>
    </section>
</body>
</html>
"""


def build_report_json(state: dict[str, Any]) -> str:
    return json.dumps(build_report_payload(state), indent=2)