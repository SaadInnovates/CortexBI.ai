from __future__ import annotations

from typing import Any, TypedDict

import pandas as pd


class ABIAState(TypedDict, total=False):
    run_id: str
    source_type: str
    source_config: dict[str, Any]
    raw_data: pd.DataFrame
    processed_data: pd.DataFrame
    schema: dict[str, Any]
    validation: dict[str, Any]
    processing_summary: dict[str, Any]
    statistics: dict[str, Any]
    anomaly_detection: dict[str, Any]
    root_causes: list[dict[str, Any]]
    insights: dict[str, Any]
    recommendations: dict[str, Any]
    report: dict[str, Any]
    metadata: dict[str, Any]
    alerts: list[str]
    issues: list[str]
    human_review: dict[str, Any]
    human_review_cycles: int
    alert_dispatch: dict[str, Any]
    needs_human_review: bool
    iteration_count: int