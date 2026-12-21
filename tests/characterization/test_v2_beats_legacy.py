"""The v2 anomaly detector must dominate the recorded legacy baseline.

``snapshots/anomaly_recall.json`` is what legacy IsolationForest achieved on the
seeded datasets. v2 must find at least as many seeded anomalies while raising
fewer flags in total, on every dataset.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cortexbi_core.analytics.anomalies import detect_row_anomalies
from cortexbi_core.analytics.profiling import prepare
from cortexbi_core.analytics.semantics import infer_semantic_model
from cortexbi_core.datasets import ALL_GENERATORS

pytestmark = pytest.mark.characterization

BASELINE_PATH = Path(__file__).parent / "snapshots" / "anomaly_recall.json"
BASELINE = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(BASELINE))
def test_v2_detector_dominates_legacy(name: str) -> None:
    dataset = ALL_GENERATORS[name]()
    frame, profile = prepare(dataset.frame)
    report = detect_row_anomalies(frame, infer_semantic_model(frame, profile))

    found = len(set(report.flagged_index) & set(dataset.anomaly_index))
    legacy = BASELINE[name]
    assert found >= legacy["found"]
    assert found == legacy["seeded"], "v2 finds every seeded anomaly"
    assert report.anomaly_count < legacy["flagged_total"]
