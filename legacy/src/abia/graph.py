from __future__ import annotations

import json
import importlib
from io import BytesIO
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

import pandas as pd
from langgraph.graph import END, START, StateGraph


MongoClient = None

from .analysis import compute_statistics, detect_anomalies, detect_schema, prepare_dataframe, validate_dataframe, _build_root_cause_analysis
from .config import AppConfig
from .llm import NarrativeLLM
from .reporting import build_report_html, build_report_json, build_report_markdown, build_report_payload
from .state import ABIAState


class ABIAWorkflow:
    def __init__(self, config: AppConfig | None = None) -> None:
        self.config = config or AppConfig.from_env()
        self.llm = NarrativeLLM(self.config)
        self.graph = self._build_graph()

    def invoke(self, source_type: str, source_config: dict[str, Any]) -> ABIAState:
        initial_state: ABIAState = {
            "run_id": str(uuid4()),
            "source_type": source_type,
            "source_config": source_config,
            "alerts": [],
            "issues": [],
            "human_review": {"status": "not_requested"},
            "human_review_cycles": 0,
            "alert_dispatch": {"status": "not_configured", "delivered": False},
            "needs_human_review": False,
            "iteration_count": 0,
        }
        return self.graph.invoke(initial_state)

    def _build_graph(self):
        builder = StateGraph(ABIAState)
        builder.add_node("ingestion", self.ingestion_agent)
        builder.add_node("processing", self.processing_agent)
        builder.add_node("statistics_node", self.statistics_agent)
        builder.add_node("anomaly_detection_node", self.anomaly_agent)
        builder.add_node("insight_generation", self.insight_agent)
        builder.add_node("strategy_recommendation", self.strategy_agent)
        builder.add_node("human_review_node", self.human_review_agent)
        builder.add_node("report_generation", self.report_agent)
        builder.add_node("alert_dispatch_node", self.alert_dispatch_agent)

        builder.add_edge(START, "ingestion")
        builder.add_edge("ingestion", "processing")
        builder.add_conditional_edges(
            "processing",
            self.route_after_processing,
            {
                "statistics_node": "statistics_node",
                "report_generation": "report_generation",
            },
        )
        builder.add_conditional_edges(
            "statistics_node",
            self.route_after_statistics,
            {
                "anomaly_detection_node": "anomaly_detection_node",
                "insight_generation": "insight_generation",
            },
        )
        builder.add_edge("anomaly_detection_node", "insight_generation")
        builder.add_edge("insight_generation", "strategy_recommendation")
        builder.add_conditional_edges(
            "strategy_recommendation",
            self.route_after_strategy,
            {
                "insight_generation": "insight_generation",
                "human_review": "human_review_node",
                "report_generation": "report_generation",
            },
        )
        builder.add_conditional_edges(
            "human_review_node",
            self.route_after_human_review,
            {
                "insight_generation": "insight_generation",
                "report_generation": "report_generation",
            },
        )
        builder.add_edge("report_generation", "alert_dispatch_node")
        builder.add_edge("alert_dispatch_node", END)
        return builder.compile()

    def route_after_processing(self, state: ABIAState) -> str:
        validation = state.get("validation", {})
        processing_summary = state.get("processing_summary", {})
        if not validation.get("is_valid"):
            return "report_generation"
        if processing_summary.get("row_count_after_processing", 0) < 1:
            return "report_generation"
        return "statistics_node"

    def route_after_statistics(self, state: ABIAState) -> str:
        statistics = state.get("statistics", {})
        return "anomaly_detection_node" if statistics.get("numeric_column_count", 0) > 0 else "insight_generation"

    def route_after_strategy(self, state: ABIAState) -> str:
        recommendations = state.get("recommendations", {})
        if recommendations.get("needs_refinement"):
            return "insight_generation"
        return "human_review" if self._should_request_human_review(state) else "report_generation"

    def route_after_human_review(self, state: ABIAState) -> str:
        human_review = state.get("human_review", {})
        if human_review.get("status") == "needs_revision" and state.get("human_review_cycles", 0) <= 1:
            return "insight_generation"
        return "report_generation"

    def ingestion_agent(self, state: ABIAState) -> ABIAState:
        raw_data = self._load_dataframe(state.get("source_type", "csv"), state.get("source_config", {}))
        source_config = state.get("source_config", {})
        validation = validate_dataframe(raw_data)
        metadata = {
            "source_name": self._source_name(state.get("source_type", "csv"), source_config),
            "row_count": int(raw_data.shape[0]),
            "column_count": int(raw_data.shape[1]),
        }
        if source_config.get("document_id"):
            metadata["selected_document_id"] = str(source_config.get("document_id"))
        return {
            "raw_data": raw_data,
            "schema": detect_schema(raw_data),
            "validation": validation,
            "metadata": metadata,
            "issues": validation.get("issues", []),
            "needs_human_review": not validation.get("is_valid", False),
        }

    def processing_agent(self, state: ABIAState) -> ABIAState:
        processed_data, processing_summary = prepare_dataframe(state["raw_data"])
        needs_human_review = state.get("needs_human_review", False) or bool(
            processing_summary.get("missing_values_before", 0) > 0.2 * max(len(processed_data), 1)
        )
        return {
            "processed_data": processed_data,
            "processing_summary": processing_summary,
            "needs_human_review": needs_human_review,
        }

    def statistics_agent(self, state: ABIAState) -> ABIAState:
        source_config = state.get("source_config", {}) if isinstance(state.get("source_config", {}), dict) else {}
        target_config = source_config.get("kpi_targets") if isinstance(source_config.get("kpi_targets"), dict) else None
        statistics = compute_statistics(state["processed_data"], targets=target_config)
        return {"statistics": statistics}

    def anomaly_agent(self, state: ABIAState) -> ABIAState:
        processed_data, anomaly_detection = detect_anomalies(
            state["processed_data"],
            contamination=self.config.anomaly_contamination,
        )
        needs_human_review = state.get("needs_human_review", False) or anomaly_detection.get("anomaly_rate", 0.0) >= 0.1
        alerts = state.get("alerts", []) + anomaly_detection.get("alerts", [])

        # Compute root cause analysis using anomalies
        anomalies = processed_data[processed_data.get("abia_is_anomaly", False)] if "abia_is_anomaly" in processed_data.columns else None
        root_causes = _build_root_cause_analysis(state["processed_data"], anomalies)

        return {
            "processed_data": processed_data,
            "anomaly_detection": anomaly_detection,
            "root_causes": root_causes,
            "alerts": alerts,
            "needs_human_review": needs_human_review,
        }

    def insight_agent(self, state: ABIAState) -> ABIAState:
        statistics = state.get("statistics", {})
        anomaly_detection = state.get("anomaly_detection", {})
        root_causes = state.get("root_causes", [])
        processing_summary = state.get("processing_summary", {})
        human_review = state.get("human_review", {})
        key_points: list[str] = []

        correlations = statistics.get("top_correlations", [])
        if correlations:
            top_correlation = correlations[0]
            key_points.append(
                f"The strongest structural relationship is between {top_correlation['left']} and {top_correlation['right']} at {top_correlation['correlation']}."
            )

        trends = statistics.get("trend_analysis", [])
        if trends:
            top_trend = trends[0]
            key_points.append(
                f"{top_trend['metric_column']} shows a {top_trend['direction']} trend with {top_trend['change_pct']} percent change over the observed horizon."
            )

        period_comparison = statistics.get("period_comparison", [])
        if period_comparison:
            latest_change = period_comparison[0]
            key_points.append(
                f"Latest period performance shows {latest_change['metric_column']} moved {latest_change['direction']} by {latest_change['delta_pct']} percent versus the previous period."
            )

        concentration_analysis = statistics.get("concentration_analysis", [])
        if concentration_analysis and concentration_analysis[0].get("risk_level") in {"high", "moderate"}:
            concentration = concentration_analysis[0]
            key_points.append(
                f"{concentration['dimension']} concentration is {concentration['risk_level']}, with {concentration['top_category']} contributing {concentration['top_share']:.1%} of {concentration['metric_column']}."
            )

        forecast_analysis = statistics.get("forecast_analysis", [])
        if forecast_analysis:
            forecast = forecast_analysis[0]
            key_points.append(
                f"The next projected {forecast['metric_column']} value is {forecast['forecast_value']} for {forecast['next_period']} with {forecast['confidence']} confidence."
            )

        target_tracking = statistics.get("target_tracking", [])
        if target_tracking:
            target = target_tracking[0]
            key_points.append(
                f"Target tracking shows {target['metric_column']} is {target['status'].replace('_', ' ')} by {target['variance_pct']} percent versus target."
            )

        rfm_segmentation = statistics.get("rfm_segmentation", {})
        rfm_segments = rfm_segmentation.get("segments", []) if isinstance(rfm_segmentation, dict) else []
        if rfm_segments:
            top_segment = max(rfm_segments, key=lambda item: float(item.get("total_value", 0.0)))
            key_points.append(
                f"Customer value is concentrated in the {top_segment['segment']} segment, contributing {format(float(top_segment['total_value']), ',.2f')} in tracked value across {top_segment['customer_count']} entities."
            )

        lifecycle_stages = statistics.get("lifecycle_stages", {})
        lifecycle_list = lifecycle_stages.get("stages", []) if isinstance(lifecycle_stages, dict) else []
        if lifecycle_list:
            risk_stage = next((stage for stage in lifecycle_list if stage.get("stage") in {"At-Risk", "Churned"}), None)
            if risk_stage:
                key_points.append(
                    f"Lifecycle analysis shows {risk_stage['percentage']} percent of tracked entities are in the {risk_stage['stage']} stage, which creates a retention risk." 
                )

        sensitivity_analysis = statistics.get("sensitivity_analysis", {})
        sensitivity_metrics = sensitivity_analysis.get("metrics", []) if isinstance(sensitivity_analysis, dict) else []
        if sensitivity_metrics:
            top_driver = sensitivity_metrics[0]
            outcome_metric = sensitivity_analysis.get("outcome_metric", "the primary outcome")
            key_points.append(
                f"Sensitivity analysis identifies {top_driver['metric']} as the strongest driver of {outcome_metric}, with {top_driver['leverage']} leverage and correlation {top_driver['correlation']}."
            )

        if anomaly_detection.get("anomaly_count", 0) > 0:
            key_points.append(
                f"The anomaly agent flagged {anomaly_detection['anomaly_count']} records, representing {anomaly_detection['anomaly_rate']:.1%} of the processed dataset."
            )
            # Add root cause analysis insights
            if root_causes:
                top_cause = root_causes[0]
                key_points.append(
                    f"Root cause analysis: anomalies are primarily associated with {top_cause['metric']} running {top_cause['direction']} baseline by {top_cause['contribution_score']:.0f} percent impact."
                )

        if processing_summary.get("duplicates_removed", 0) > 0:
            key_points.append(
                f"The processing agent removed {processing_summary['duplicates_removed']} duplicate rows before analysis."
            )

        review_notes = str(human_review.get("notes") or "").strip()
        if review_notes:
            key_points.append(f"Human reviewer context: {review_notes}")

        if not key_points:
            key_points.append("The dataset is structurally clean but contains limited analytical signal for advanced inference.")

        executive_summary = self.llm.render_executive_summary(
            headline_metrics=statistics.get("headline_metrics", []),
            key_points=key_points,
            alerts=state.get("alerts", []),
            refinement=state.get("iteration_count", 0) > 0,
        )

        implications = self._build_business_implications(statistics, anomaly_detection)
        return {
            "insights": {
                "key_points": key_points,
                "business_implications": implications,
                "executive_summary": executive_summary,
            }
        }

    def strategy_agent(self, state: ABIAState) -> ABIAState:
        actions = self._build_actions(state)
        confidence = self._estimate_confidence(state)
        needs_refinement = confidence < 0.6 and state.get("iteration_count", 0) < 1
        next_iteration = state.get("iteration_count", 0) + 1 if needs_refinement else state.get("iteration_count", 0)
        narrative = self.llm.render_strategy_narrative(
            executive_summary=state.get("insights", {}).get("executive_summary", ""),
            actions=actions,
            confidence=confidence,
        )
        return {
            "recommendations": {
                "actions": actions,
                "confidence": round(confidence, 2),
                "finalized": not state.get("needs_human_review", False),
                "needs_refinement": needs_refinement,
                "narrative": narrative,
            },
            "iteration_count": next_iteration,
        }

    def human_review_agent(self, state: ABIAState) -> ABIAState:
        review_config = self._get_human_review_config(state)
        required = bool(review_config.get("required")) or state.get("needs_human_review", False)
        decision = str(review_config.get("decision") or "pending").strip().lower()
        reviewer = str(review_config.get("reviewer") or "").strip() or "Unassigned"
        notes = str(review_config.get("notes") or "").strip()
        cycles = state.get("human_review_cycles", 0)

        if not required and not notes and reviewer == "Unassigned":
            status = "not_requested"
        elif decision == "approved":
            status = "approved"
        elif decision == "needs_revision":
            status = "needs_revision"
        elif required:
            status = "pending"
        else:
            status = "advisory"

        alerts = list(state.get("alerts", []))
        issues = list(state.get("issues", []))
        recommendations = dict(state.get("recommendations", {}))

        if status == "pending":
            alerts.append("Human review is pending before recommendations are finalized.")
            issues.append("Analyst approval is required before the report should be treated as final.")
            recommendations["finalized"] = False
        elif status == "needs_revision":
            alerts.append("Human reviewer requested recommendation revisions.")
            issues.append("Human reviewer requested another reasoning pass before finalization.")
            recommendations["finalized"] = False
        elif status == "approved":
            recommendations["finalized"] = True

        human_review = {
            "status": status,
            "required": required,
            "reviewer": reviewer,
            "notes": notes or None,
            "decision": decision,
        }

        return {
            "human_review": human_review,
            "human_review_cycles": cycles + (1 if status == "needs_revision" else 0),
            "alerts": alerts,
            "issues": issues,
            "needs_human_review": required and status != "approved",
            "recommendations": recommendations,
        }

    def report_agent(self, state: ABIAState) -> ABIAState:
        report_markdown = build_report_markdown(state)
        report_html = build_report_html(state)
        report_json = build_report_json(state)
        report = {
            "markdown": report_markdown,
            "html": report_html,
            "json": report_json,
            "payload": build_report_payload(state),
            "executive_summary": state.get("insights", {}).get("executive_summary", ""),
            "generated": True,
        }
        return {"report": report}

    def alert_dispatch_agent(self, state: ABIAState) -> ABIAState:
        alert_config = self._get_alert_config(state)
        webhook_url = str(alert_config.get("webhook_url") or "").strip()
        send_on_anomalies = bool(alert_config.get("send_on_anomalies", True))
        send_on_human_review = bool(alert_config.get("send_on_human_review", True))

        if not webhook_url:
            return {
                "alert_dispatch": {
                    "status": "not_configured",
                    "delivered": False,
                    "detail": "No alert webhook URL was provided.",
                }
            }

        should_send = bool(state.get("alerts")) and send_on_anomalies
        if state.get("needs_human_review") and send_on_human_review:
            should_send = True

        if not should_send:
            return {
                "alert_dispatch": {
                    "status": "skipped",
                    "delivered": False,
                    "detail": "Alert conditions were not met for this run.",
                }
            }

        payload = {
            "run_id": state.get("run_id"),
            "source_type": state.get("source_type"),
            "source_name": state.get("metadata", {}).get("source_name"),
            "alerts": state.get("alerts", []),
            "needs_human_review": state.get("needs_human_review", False),
            "human_review": state.get("human_review", {}),
            "report": state.get("report", {}).get("payload", build_report_payload(state)),
        }

        request = Request(
            webhook_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urlopen(request, timeout=self.config.default_api_timeout) as response:
                status_code = getattr(response, "status", 200)
        except (HTTPError, URLError, TimeoutError, ValueError) as error:
            return {
                "alert_dispatch": {
                    "status": "failed",
                    "delivered": False,
                    "detail": str(error),
                }
            }

        return {
            "alert_dispatch": {
                "status": "delivered",
                "delivered": True,
                "detail": f"Webhook accepted alert payload with status {status_code}.",
                "webhook_url": webhook_url,
            }
        }

    def _build_business_implications(
        self,
        statistics: dict[str, Any],
        anomaly_detection: dict[str, Any],
    ) -> list[str]:
        implications: list[str] = []

        correlations = statistics.get("top_correlations", [])
        if correlations:
            top_correlation = correlations[0]
            implications.append(
                f"Operational levers tied to {top_correlation['left']} are likely to influence {top_correlation['right']}."
            )

        trends = statistics.get("trend_analysis", [])
        if trends:
            top_trend = trends[0]
            if top_trend["direction"] == "downward":
                implications.append(
                    f"The decline in {top_trend['metric_column']} suggests weakening commercial or operational performance."
                )
            elif top_trend["direction"] == "upward":
                implications.append(
                    f"The growth in {top_trend['metric_column']} indicates momentum that can be reinforced through focused execution."
                )

        period_comparison = statistics.get("period_comparison", [])
        if period_comparison:
            latest_change = period_comparison[0]
            if latest_change["direction"] == "down" and latest_change["delta_pct"] <= -5:
                implications.append(
                    f"Recent deterioration in {latest_change['metric_column']} indicates near-term performance pressure rather than a purely historical issue."
                )

        concentration_analysis = statistics.get("concentration_analysis", [])
        if concentration_analysis and concentration_analysis[0].get("risk_level") != "low":
            concentration = concentration_analysis[0]
            implications.append(
                f"Performance is concentrated in {concentration['dimension']}, which raises resilience risk if {concentration['top_category']} softens."
            )

        forecast_analysis = statistics.get("forecast_analysis", [])
        if forecast_analysis:
            forecast = forecast_analysis[0]
            if forecast["projected_change_pct"] < -3:
                implications.append(
                    f"The forecast points to weakening {forecast['metric_column']} in the next cycle, so near-term planning assumptions should be stress-tested."
                )
            elif forecast["projected_change_pct"] > 3:
                implications.append(
                    f"The forecast suggests additional upside in {forecast['metric_column']}, which supports proactive capacity and budget planning."
                )

        target_tracking = statistics.get("target_tracking", [])
        if target_tracking:
            target = target_tracking[0]
            if target["status"] == "below_target":
                implications.append(
                    f"Performance is below the stated target for {target['metric_column']}, which narrows execution margin for the next operating cycle."
                )

        rfm_segmentation = statistics.get("rfm_segmentation", {})
        rfm_segments = rfm_segmentation.get("segments", []) if isinstance(rfm_segmentation, dict) else []
        if rfm_segments:
            at_risk_segment = next((segment for segment in rfm_segments if segment.get("segment") == "At-Risk"), None)
            if at_risk_segment and at_risk_segment.get("customer_count", 0) > 0:
                implications.append(
                    "A material share of customers is in the at-risk cohort, so retention performance may deteriorate unless recovery actions are prioritized."
                )

        lifecycle_stages = statistics.get("lifecycle_stages", {})
        lifecycle_list = lifecycle_stages.get("stages", []) if isinstance(lifecycle_stages, dict) else []
        if lifecycle_list:
            churned = next((stage for stage in lifecycle_list if stage.get("stage") == "Churned"), None)
            if churned and churned.get("percentage", 0.0) >= 10:
                implications.append(
                    "Churned entities represent a meaningful share of the observed base, which signals pressure on retention and lifetime value."
                )

        sensitivity_analysis = statistics.get("sensitivity_analysis", {})
        sensitivity_metrics = sensitivity_analysis.get("metrics", []) if isinstance(sensitivity_analysis, dict) else []
        if sensitivity_metrics:
            top_driver = sensitivity_metrics[0]
            implications.append(
                f"The business is most sensitive to changes in {top_driver['metric']}, so scenario planning should stress-test that lever before decisions are locked."
            )

        if anomaly_detection.get("anomaly_count", 0) > 0:
            implications.append(
                "Outlier events may reflect control failures, demand shocks, or process bottlenecks that merit targeted investigation."
            )

        if not implications:
            implications.append("The dataset supports baseline monitoring, but business action should stay conservative until more signal is available.")

        return implications

    def _build_actions(self, state: ABIAState) -> list[str]:
        statistics = state.get("statistics", {})
        anomaly_detection = state.get("anomaly_detection", {})
        root_causes = state.get("root_causes", [])
        actions: list[str] = []

        trends = statistics.get("trend_analysis", [])
        if trends:
            top_trend = trends[0]
            if top_trend["direction"] == "downward":
                actions.append(
                    f"Launch a root-cause review for {top_trend['metric_column']} and compare channel, region, or product drivers before the next operating cycle."
                )
            elif top_trend["direction"] == "upward":
                actions.append(
                    f"Reallocate budget toward the segments driving the {top_trend['metric_column']} uplift to compound momentum while monitoring margin impact."
                )

        correlations = statistics.get("top_correlations", [])
        if correlations:
            top_correlation = correlations[0]
            actions.append(
                f"Instrument {top_correlation['left']} as a leading indicator for {top_correlation['right']} in management reporting and forecasting."
            )

        period_comparison = statistics.get("period_comparison", [])
        if period_comparison:
            latest_change = period_comparison[0]
            if latest_change["direction"] == "down":
                actions.append(
                    f"Run an immediate variance review on {latest_change['metric_column']} between {latest_change['previous_period']} and {latest_change['current_period']} to isolate the operational driver of the decline."
                )

        concentration_analysis = statistics.get("concentration_analysis", [])
        if concentration_analysis and concentration_analysis[0].get("risk_level") in {"high", "moderate"}:
            concentration = concentration_analysis[0]
            actions.append(
                f"Reduce dependency on {concentration['top_category']} within {concentration['dimension']} by building a diversification plan and defining concentration guardrails."
            )

        forecast_analysis = statistics.get("forecast_analysis", [])
        if forecast_analysis:
            forecast = forecast_analysis[0]
            if forecast["projected_change_pct"] < -3:
                actions.append(
                    f"Treat the projected {forecast['metric_column']} slowdown for {forecast['next_period']} as a planning scenario and adjust near-term demand, supply, or spend assumptions."
                )

        target_tracking = statistics.get("target_tracking", [])
        if target_tracking:
            target = target_tracking[0]
            if target["status"] == "below_target":
                actions.append(
                    f"Close the gap on {target['metric_column']} by assigning an owner to recover the {target['variance_pct']} percent variance versus target before the next review cycle."
                )

        rfm_segmentation = statistics.get("rfm_segmentation", {})
        rfm_segments = rfm_segmentation.get("segments", []) if isinstance(rfm_segmentation, dict) else []
        at_risk_segment = next((segment for segment in rfm_segments if segment.get("segment") == "At-Risk"), None)
        if at_risk_segment:
            actions.append(
                "Launch a retention playbook for the at-risk cohort and track win-back, outreach, and service recovery by owner."
            )

        lifecycle_stages = statistics.get("lifecycle_stages", {})
        lifecycle_list = lifecycle_stages.get("stages", []) if isinstance(lifecycle_stages, dict) else []
        churned_stage = next((stage for stage in lifecycle_list if stage.get("stage") == "Churned"), None)
        if churned_stage:
            actions.append(
                "Review churned accounts for common failure patterns and feed those signals into onboarding, service, or pricing interventions."
            )

        sensitivity_analysis = statistics.get("sensitivity_analysis", {})
        sensitivity_metrics = sensitivity_analysis.get("metrics", []) if isinstance(sensitivity_analysis, dict) else []
        if sensitivity_metrics:
            top_driver = sensitivity_metrics[0]
            actions.append(
                f"Model upside and downside scenarios for {top_driver['metric']} before the next planning cycle because it is the strongest observed driver of the primary outcome."
            )

        if root_causes:
            top_cause = root_causes[0]
            actions.append(
                f"Investigate anomalous behavior in {top_cause['metric']} first and validate whether the issue is driven by process breakdowns, demand volatility, or pricing and mix shifts."
            )

        if anomaly_detection.get("anomaly_count", 0) > 0:
            actions.append(
                "Escalate the top anomalous records to finance or operations owners and validate whether they represent fraud, process exceptions, or data capture errors."
            )

        if not actions:
            actions.append("Maintain automated monitoring and collect more history before committing to structural interventions.")
            actions.append("Standardize key metrics across teams so future analytical runs produce stronger comparative signals.")

        return actions[:4]

    def _estimate_confidence(self, state: ABIAState) -> float:
        statistics = state.get("statistics", {})
        anomaly_detection = state.get("anomaly_detection", {})
        score = 0.35
        if statistics.get("numeric_column_count", 0) >= 2:
            score += 0.15
        if statistics.get("top_correlations"):
            score += 0.15
        if statistics.get("trend_analysis"):
            score += 0.15
        if statistics.get("period_comparison"):
            score += 0.05
        if statistics.get("forecast_analysis"):
            score += 0.05
        if statistics.get("concentration_analysis"):
            score += 0.05
        if statistics.get("target_tracking"):
            score += 0.05
        if statistics.get("rfm_segmentation", {}).get("segments"):
            score += 0.05
        if statistics.get("lifecycle_stages", {}).get("stages"):
            score += 0.05
        if statistics.get("sensitivity_analysis", {}).get("metrics"):
            score += 0.05
        if anomaly_detection.get("anomaly_count", 0) > 0:
            score += 0.1
        if state.get("root_causes"):
            score += 0.05
        if statistics.get("row_count", 0) >= 50:
            score += 0.1
        if state.get("human_review", {}).get("status") == "approved":
            score += 0.05
        return min(score, 0.95)

    def _load_dataframe(self, source_type: str, source_config: dict[str, Any]) -> pd.DataFrame:
        if source_type == "csv":
            return self._load_csv(source_config)
        if source_type == "api":
            return self._load_api(source_config)
        if source_type == "mongodb":
            return self._load_mongodb(source_config)
        raise ValueError(f"Unsupported source type: {source_type}")

    def _load_csv(self, source_config: dict[str, Any]) -> pd.DataFrame:
        file_bytes = source_config.get("file_bytes")
        file_path = source_config.get("file_path")
        if file_bytes:
            return pd.read_csv(BytesIO(file_bytes), nrows=self.config.max_rows)
        if file_path:
            return pd.read_csv(file_path, nrows=self.config.max_rows)
        raise ValueError("CSV ingestion requires either file_bytes or file_path.")

    def _load_api(self, source_config: dict[str, Any]) -> pd.DataFrame:
        url = str(source_config.get("url") or "").strip()
        if not url:
            raise ValueError("API ingestion requires a URL.")

        method = str(source_config.get("method") or "GET").upper()
        if method not in {"GET", "POST"}:
            raise ValueError("API ingestion currently supports GET or POST requests.")

        headers = self._normalize_mongodb_document(source_config.get("headers"), field_name="headers") or {}
        params = self._normalize_mongodb_document(source_config.get("query_params"), field_name="query_params") or {}
        body = self._normalize_mongodb_document(source_config.get("body"), field_name="body")
        data_path = str(source_config.get("data_path") or "").strip()
        timeout = max(int(source_config.get("timeout", self.config.default_api_timeout)), 5)

        request_url = self._append_query_params(url, params)
        request_data = None
        if method == "POST" and body is not None:
            request_data = json.dumps(body).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")

        request = Request(request_url, data=request_data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = json.load(response)
        except (HTTPError, URLError, TimeoutError, ValueError) as error:
            raise ValueError(f"API ingestion failed: {error}") from error

        records = self._extract_records_from_payload(payload, data_path)
        return self._records_to_dataframe(records)

    def _load_mongodb(self, source_config: dict[str, Any]) -> pd.DataFrame:
        mongo_client_class = MongoClient or self._import_mongo_client()

        uri = source_config.get("uri") or self._build_mongodb_uri(source_config)
        database_name = str(source_config.get("database") or self.config.default_mongodb_database).strip()
        collection_name = str(source_config.get("collection") or self.config.default_mongodb_collection).strip()
        filter_document = self._build_mongodb_filter_document(source_config)
        projection_document = self._normalize_mongodb_document(
            source_config.get("projection"),
            field_name="projection",
        )

        if not database_name:
            raise ValueError("MongoDB ingestion requires a database name.")
        if not collection_name:
            raise ValueError("MongoDB ingestion requires a collection name.")

        client = mongo_client_class(uri)
        try:
            cursor = client[database_name][collection_name].find(filter_document, projection_document).limit(
                self.config.max_rows
            )
            records = list(cursor)
        finally:
            client.close()

        records = [self._serialize_mongodb_record(record) for record in records]

        return self._records_to_dataframe(records)

    def _build_mongodb_uri(self, source_config: dict[str, Any]) -> str:
        user = str(source_config.get("user", self.config.default_mongodb_user)).strip()
        password = str(source_config.get("password", self.config.default_mongodb_password)).strip()
        host = str(source_config.get("host", self.config.default_mongodb_host)).strip()
        port = int(source_config.get("port", self.config.default_mongodb_port))

        if not host:
            raise ValueError("MongoDB ingestion requires either a connection URI or a host name.")

        credentials = ""
        if user:
            credentials = quote_plus(user)
            if password:
                credentials = f"{credentials}:{quote_plus(password)}"
            credentials = f"{credentials}@"

        return f"mongodb://{credentials}{host}:{port}/"

    @staticmethod
    def _normalize_mongodb_document(document: Any, field_name: str) -> dict[str, Any] | None:
        if document is None:
            return None
        if not isinstance(document, dict):
            raise ValueError(f"MongoDB {field_name} must be a JSON object.")
        return document

    def _build_mongodb_filter_document(
        self,
        source_config: dict[str, Any],
        include_document_selection: bool = True,
    ) -> dict[str, Any]:
        filter_document = dict(
            self._normalize_mongodb_document(source_config.get("filter"), field_name="filter") or {}
        )
        if not include_document_selection:
            return filter_document

        document_id_field = str(source_config.get("document_id_field") or "_id").strip() or "_id"
        document_id = source_config.get("document_id")
        document_ids = source_config.get("document_ids")

        if document_id not in {None, ""}:
            filter_document[document_id_field] = self._coerce_mongodb_identifier(document_id, document_id_field)
        elif isinstance(document_ids, list) and document_ids:
            filter_document[document_id_field] = {
                "$in": [self._coerce_mongodb_identifier(value, document_id_field) for value in document_ids]
            }

        return filter_document

    @staticmethod
    def _append_query_params(url: str, params: dict[str, Any]) -> str:
        if not params:
            return url
        separator = "&" if "?" in url else "?"
        return f"{url}{separator}{urlencode(params, doseq=True)}"

    @staticmethod
    def _extract_records_from_payload(payload: Any, data_path: str) -> list[Any]:
        current = payload
        if data_path:
            for segment in [part for part in data_path.split(".") if part]:
                if isinstance(current, dict):
                    current = current.get(segment)
                elif isinstance(current, list) and segment.isdigit():
                    index = int(segment)
                    current = current[index] if 0 <= index < len(current) else None
                else:
                    current = None
                if current is None:
                    break

        if current is None:
            return []
        if isinstance(current, list):
            return current
        if isinstance(current, dict):
            for key in ["records", "items", "results", "data"]:
                value = current.get(key)
                if isinstance(value, list):
                    return value
            return [current]
        return [{"value": current}]

    @staticmethod
    def _normalize_cell_value(value: Any) -> Any:
        if isinstance(value, (dict, list, tuple, set)):
            return json.dumps(value, default=str, sort_keys=True)
        return value

    def _records_to_dataframe(self, records: list[Any]) -> pd.DataFrame:
        if not records:
            return pd.DataFrame()

        normalized_records: list[dict[str, Any]] = []
        for record in records:
            if isinstance(record, dict):
                normalized_records.append(record)
            else:
                normalized_records.append({"value": record})

        frame = pd.json_normalize(normalized_records, sep="__")
        for column in frame.columns:
            frame[column] = frame[column].map(self._normalize_cell_value)
        return frame

    @staticmethod
    def _serialize_mongodb_record(record: dict[str, Any]) -> dict[str, Any]:
        return json.loads(json.dumps(record, default=str))

    @staticmethod
    def _import_mongo_client() -> Any:
        try:
            pymongo = importlib.import_module("pymongo")
        except ImportError as error:
            raise ImportError(
                "MongoDB ingestion requires pymongo. Reinstall the project dependencies to enable it."
            ) from error
        return pymongo.MongoClient

    @staticmethod
    def _import_object_id() -> Any:
        try:
            bson = importlib.import_module("bson")
        except ImportError:
            return None
        return getattr(bson, "ObjectId", None)

    def _coerce_mongodb_identifier(self, value: Any, field_name: str) -> Any:
        if field_name != "_id" or not isinstance(value, str):
            return value

        object_id_class = self._import_object_id()
        if object_id_class is None:
            return value

        try:
            if object_id_class.is_valid(value):
                return object_id_class(value)
        except Exception:
            return value
        return value

    @staticmethod
    def _should_request_human_review(state: ABIAState) -> bool:
        human_review = state.get("human_review", {})
        source_config = state.get("source_config", {}) if isinstance(state.get("source_config", {}), dict) else {}
        review_config = source_config.get("human_review", {}) if isinstance(source_config.get("human_review", {}), dict) else {}
        if human_review.get("status") == "needs_revision" and state.get("human_review_cycles", 0) > 1:
            return False
        return bool(
            state.get("needs_human_review", False)
            or review_config.get("required")
            or review_config.get("notes")
            or review_config.get("reviewer")
            or human_review.get("status") not in {None, "not_requested"}
        )

    @staticmethod
    def _get_human_review_config(state: ABIAState) -> dict[str, Any]:
        source_config = state.get("source_config", {})
        review_config = source_config.get("human_review", {}) if isinstance(source_config, dict) else {}
        return review_config if isinstance(review_config, dict) else {}

    @staticmethod
    def _get_alert_config(state: ABIAState) -> dict[str, Any]:
        source_config = state.get("source_config", {})
        alert_config = source_config.get("alerting", {}) if isinstance(source_config, dict) else {}
        return alert_config if isinstance(alert_config, dict) else {}

    @staticmethod
    def _source_name(source_type: str, source_config: dict[str, Any]) -> str:
        if source_type == "csv":
            return str(source_config.get("filename") or source_config.get("file_path") or "uploaded_csv")
        if source_type == "api":
            return str(source_config.get("url") or "api_endpoint")
        if source_type == "mongodb":
            collection_name = str(source_config.get("collection") or "mongodb_collection")
            if source_config.get("document_id"):
                return f"{collection_name}:{source_config['document_id']}"
            return collection_name
        return "unknown_source"