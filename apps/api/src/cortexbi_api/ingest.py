"""File sniffing, parsing and Parquet normalisation for uploaded datasets."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd

from cortexbi_core.analytics.models import DataProfile, SemanticModel
from cortexbi_core.analytics.profiling import prepare
from cortexbi_core.analytics.semantics import infer_semantic_model

from .errors import UnsupportedMedia

FORMATS = {".csv": "csv", ".tsv": "tsv", ".xlsx": "xlsx", ".parquet": "parquet", ".json": "json"}
_ZIP_MAGIC = b"PK\x03\x04"
_PARQUET_MAGIC = b"PAR1"


def detect_format(filename: str, head: bytes) -> str:
    """Trust content, not just the extension: the declared type must match the bytes."""
    declared = FORMATS.get(Path(filename).suffix.lower())
    if declared is None:
        raise UnsupportedMedia(f"Supported formats: {', '.join(sorted(FORMATS))}")
    if declared == "parquet" and not head.startswith(_PARQUET_MAGIC):
        raise UnsupportedMedia("File is not a valid Parquet file")
    if declared == "xlsx" and not head.startswith(_ZIP_MAGIC):
        raise UnsupportedMedia("File is not a valid .xlsx workbook")
    if declared in ("csv", "tsv", "json"):
        if b"\x00" in head:
            raise UnsupportedMedia("Text file contains binary data")
        try:
            head.decode("utf-8")
        except UnicodeDecodeError:
            try:
                head[:-3].decode("utf-8")  # the sample may cut a multi-byte character
            except UnicodeDecodeError as error:
                raise UnsupportedMedia("Text files must be UTF-8 encoded") from error
        if declared == "json" and head.lstrip()[:1] not in (b"[", b"{"):
            raise UnsupportedMedia("JSON must be an array of records or an object")
    return declared


def read_frame(path: Path, fmt: str, max_rows: int) -> pd.DataFrame:
    if fmt in ("csv", "tsv"):
        return pd.read_csv(path, sep="\t" if fmt == "tsv" else ",", nrows=max_rows, low_memory=False)
    if fmt == "xlsx":
        return pd.read_excel(path, nrows=max_rows, engine="openpyxl")
    if fmt == "parquet":
        with duckdb.connect() as con:
            return con.execute("SELECT * FROM read_parquet(?) LIMIT ?", [str(path), max_rows]).df()
    payload = json.loads(path.read_text(encoding="utf-8"))
    records = (
        payload
        if isinstance(payload, list)
        else next((v for v in payload.values() if isinstance(v, list)), [payload])
    )
    return pd.json_normalize(records[:max_rows], sep="__")


def normalise(frame: pd.DataFrame, parquet_path: Path) -> tuple[DataProfile, SemanticModel]:
    """Clean/type the frame, write it as Parquet, and infer the semantic model."""
    processed, profile = prepare(frame)
    model = infer_semantic_model(processed, profile)
    with duckdb.connect() as con:
        con.register("processed", processed)
        con.execute(f"COPY processed TO '{parquet_path.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    return profile, model


def load_parquet(path: Path, limit: int | None = None) -> pd.DataFrame:
    with duckdb.connect() as con:
        if limit is None:
            return con.execute("SELECT * FROM read_parquet(?)", [str(path)]).df()
        return con.execute("SELECT * FROM read_parquet(?) LIMIT ?", [str(path), limit]).df()
