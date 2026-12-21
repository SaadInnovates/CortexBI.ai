"""Characterization tests: pin the legacy analytics output before porting it.

These snapshot what `legacy/src/abia/analysis.py` produces today. They are not a
statement that the output is *correct*; they make every behavioural change in
the Phase 1 port deliberate. When a change is intended, regenerate with:

    CORTEXBI_UPDATE_SNAPSHOTS=1 uv run pytest tests/characterization
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from abia.analysis import compute_statistics, detect_anomalies, prepare_dataframe
from cortexbi_core.datasets import ALL_GENERATORS

pytestmark = pytest.mark.characterization

SNAPSHOT_DIR = Path(__file__).parent / "snapshots"
LEGACY_SAMPLE = Path(__file__).resolve().parents[2] / "legacy" / "data" / "sample_sales.csv"
UPDATE = os.getenv("CORTEXBI_UPDATE_SNAPSHOTS") == "1"
FLOAT_DIGITS = 4


def _normalize(value: Any) -> Any:  # noqa: PLR0911 - flat type dispatch reads best
    """Make output JSON-stable: round floats, stringify everything exotic."""
    if isinstance(value, dict):
        return {str(k): _normalize(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        return round(value, FLOAT_DIGITS)
    if hasattr(value, "item"):  # numpy scalar
        return _normalize(value.item())
    return str(value)


def _run_legacy_pipeline(frame: pd.DataFrame) -> dict[str, Any]:
    processed, processing_summary = prepare_dataframe(frame)
    statistics = compute_statistics(processed)
    annotated, anomaly_summary = detect_anomalies(processed)
    flagged = sorted(int(i) for i in annotated.index[annotated["abia_is_anomaly"]])
    return {
        "processing_summary": processing_summary,
        "statistics": statistics,
        "anomaly_summary": anomaly_summary,
        "flagged_index": flagged,
    }


def _datasets() -> dict[str, tuple[pd.DataFrame, tuple[int, ...]]]:
    cases: dict[str, tuple[pd.DataFrame, tuple[int, ...]]] = {
        "sample_sales": (pd.read_csv(LEGACY_SAMPLE), ()),
    }
    for name, generator in ALL_GENERATORS.items():
        dataset = generator()
        cases[name] = (dataset.frame, dataset.anomaly_index)
    return cases


CASES = _datasets()


@pytest.mark.parametrize("name", sorted(CASES))
def test_legacy_output_matches_snapshot(name: str) -> None:
    frame, _ = CASES[name]
    actual = _normalize(_run_legacy_pipeline(frame))
    snapshot_path = SNAPSHOT_DIR / f"{name}.json"

    if UPDATE or not snapshot_path.exists():
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        snapshot_path.write_text(json.dumps(actual, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if not UPDATE:
            pytest.fail(f"Snapshot {snapshot_path.name} was missing and has been created; rerun to verify.")

    expected = json.loads(snapshot_path.read_text(encoding="utf-8"))
    assert actual == expected


def test_legacy_anomaly_recall_baseline() -> None:
    """Record how many seeded anomalies the legacy detector finds.

    This is the baseline the Phase 1 detector must beat; the snapshot itself
    lives in `anomaly_recall.json` so the improvement is visible in review.
    """
    recall: dict[str, dict[str, Any]] = {}
    for name, (frame, truth) in CASES.items():
        if not truth:
            continue
        flagged = set(_run_legacy_pipeline(frame)["flagged_index"])
        hits = len(flagged & set(truth))
        recall[name] = {
            "seeded": len(truth),
            "found": hits,
            "recall": round(hits / len(truth), 4),
            "flagged_total": len(flagged),
        }

    snapshot_path = SNAPSHOT_DIR / "anomaly_recall.json"
    if UPDATE or not snapshot_path.exists():
        snapshot_path.write_text(json.dumps(recall, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert recall == json.loads(snapshot_path.read_text(encoding="utf-8"))
