"""Data preparation and profiling.

Ported from ``legacy/src/abia/analysis.py`` (``detect_schema``,
``validate_dataframe``, ``prepare_dataframe``) with these deliberate changes:

* numeric gaps are **not** median-filled: imputing revenue silently inflates
  totals. They stay missing; aggregations skip them and the profile says so;
* categorical gaps become an explicit ``"Unknown"`` (not the mode, which biases
  breakdowns toward the largest category), and every imputation is recorded;
* no ``_year/_month/_quarter`` columns are added: time bucketing belongs to the
  engine, and the legacy columns leaked into metrics, correlations and anomalies.
"""

from __future__ import annotations

import re

import pandas as pd

from .models import ColumnProfile, ColumnType, DataProfile

PARSE_THRESHOLD = 0.85
MIN_PARSED_VALUES = 3
UNKNOWN = "Unknown"
_BOOL_STRINGS = {"true": True, "false": False, "yes": True, "no": False}


def sanitize_column_name(name: object, index: int) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z]+", "_", str(name).strip().lower()).strip("_")
    return cleaned or f"column_{index + 1}"


def _unique_names(columns: list[object]) -> dict[str, str]:
    renamed: dict[str, str] = {}
    seen: dict[str, int] = {}
    for index, column in enumerate(columns):
        base = sanitize_column_name(column, index)
        count = seen.get(base, 0)
        seen[base] = count + 1
        renamed[str(column)] = base if count == 0 else f"{base}_{count + 1}"
    return renamed


def _coerce_text_column(series: pd.Series) -> tuple[pd.Series, ColumnType]:
    text = series.astype("string").str.strip()
    text = text.mask(text == "")
    non_null = int(text.notna().sum())
    if non_null == 0:
        return text, ColumnType.TEXT

    lowered = text.str.lower()
    if lowered.dropna().isin(list(_BOOL_STRINGS)).all():
        return lowered.map(_BOOL_STRINGS, na_action="ignore").astype("boolean"), ColumnType.BOOLEAN

    numeric = pd.to_numeric(text.str.replace(",", "", regex=False), errors="coerce")
    parsed = int(numeric.notna().sum())
    if parsed >= MIN_PARSED_VALUES and parsed / non_null >= PARSE_THRESHOLD:
        return numeric, ColumnType.NUMERIC

    dates = pd.to_datetime(text, errors="coerce", format="mixed")
    parsed = int(dates.notna().sum())
    if parsed >= MIN_PARSED_VALUES and parsed / non_null >= PARSE_THRESHOLD:
        return dates, ColumnType.DATETIME

    return text, ColumnType.CATEGORICAL


def _column_type(series: pd.Series) -> ColumnType:
    if pd.api.types.is_bool_dtype(series):
        return ColumnType.BOOLEAN
    if pd.api.types.is_numeric_dtype(series):
        return ColumnType.NUMERIC
    if pd.api.types.is_datetime64_any_dtype(series):
        return ColumnType.DATETIME
    return ColumnType.CATEGORICAL


def _sample(series: pd.Series) -> tuple[str, ...]:
    return tuple(str(v) for v in series.dropna().head(3).tolist())


def prepare(frame: pd.DataFrame) -> tuple[pd.DataFrame, DataProfile]:
    """Normalize names and types, drop exact duplicates, and profile the result."""
    missing_before = int(frame.isna().sum().sum())
    renamed = _unique_names(list(frame.columns))
    source_by_name = {new: old for old, new in renamed.items()}
    processed = frame.rename(columns=renamed).copy()

    types: dict[str, ColumnType] = {}
    for column in processed.columns:
        series = processed[column]
        if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
            processed[column], types[column] = _coerce_text_column(series)
        else:
            types[column] = _column_type(series)

    duplicates = int(processed.duplicated().sum())
    processed = processed.drop_duplicates().reset_index(drop=True)
    row_count = len(processed)

    profiles: list[ColumnProfile] = []
    issues: list[str] = []
    for column in processed.columns:
        series = processed[column]
        null_count = int(series.isna().sum())
        imputed, imputation = 0, None
        if types[column] in (ColumnType.CATEGORICAL, ColumnType.TEXT) and null_count:
            processed[column] = series.fillna(UNKNOWN)
            imputed, imputation = null_count, f"filled with '{UNKNOWN}'"
        elif null_count and types[column] is ColumnType.NUMERIC:
            issues.append(f"{column}: {null_count} missing values left as missing (excluded from totals).")
        elif null_count and types[column] is ColumnType.DATETIME:
            issues.append(f"{column}: {null_count} unparseable dates excluded from time analysis.")

        if null_count == row_count and row_count:
            issues.append(f"{column}: column is entirely empty.")

        profiles.append(
            ColumnProfile(
                name=column,
                source_name=source_by_name[column],
                type=types[column],
                null_ratio=round(null_count / row_count, 4) if row_count else 0.0,
                distinct_count=int(series.nunique(dropna=True)),
                sample_values=_sample(series),
                imputed_count=imputed,
                imputation=imputation,
            )
        )

    if row_count == 0:
        issues.insert(0, "The dataset has no rows.")
    if duplicates:
        issues.append(f"{duplicates} exact duplicate rows were removed.")

    profile = DataProfile(
        row_count=row_count,
        column_count=processed.shape[1],
        duplicate_rows_removed=duplicates,
        missing_cells_before=missing_before,
        missing_cells_after=int(processed.isna().sum().sum()),
        columns=tuple(profiles),
        issues=tuple(issues),
    )
    return processed, profile
