"""Turn JSON documents (API responses, MongoDB documents) into a table.

Ported from the original app's ingestion: find the list of records in a payload, flatten nested
objects into ``parent__child`` columns, and keep lists as JSON text so every cell is a scalar.
"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd

# Where APIs usually put their records when the payload is an object rather than a list.
RECORD_KEYS = ("records", "items", "results", "data", "rows", "entries")


def value_at(payload: Any, path: str) -> Any:
    """The value at a dotted path such as ``data.items`` or ``pages.0.rows``; None if it isn't there."""
    current = payload
    for segment in (part for part in path.split(".") if part):
        if isinstance(current, dict):
            current = current.get(segment)
        elif isinstance(current, list) and segment.isdigit() and int(segment) < len(current):
            current = current[int(segment)]
        else:
            return None
        if current is None:
            return None
    return current


def extract_records(payload: Any, path: str = "") -> list[Any]:
    """The records in ``payload``: the list at ``path``, or the payload itself, or a well-known key."""
    current = value_at(payload, path) if path else payload
    if current is None:
        return []
    if isinstance(current, list):
        return current
    if isinstance(current, dict):
        for key in RECORD_KEYS:
            if isinstance(current.get(key), list):
                return list(current[key])
        return [current]
    return [{"value": current}]


def _cell(value: Any) -> Any:
    if isinstance(value, (dict, list, tuple, set)):
        return json.dumps(value, default=str, sort_keys=True)
    return value


def records_to_frame(records: list[Any], max_rows: int) -> pd.DataFrame:
    rows = [r if isinstance(r, dict) else {"value": r} for r in records[:max_rows]]
    if not rows:
        return pd.DataFrame()
    frame = pd.json_normalize(rows, sep="__")
    for column in frame.columns:
        if frame[column].map(lambda v: isinstance(v, (dict, list, tuple, set))).any():
            frame[column] = frame[column].map(_cell)
    return frame
