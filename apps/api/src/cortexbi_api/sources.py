"""Pulling data through saved connections, for the API (check, preview) and the worker (import, refresh).

A connected dataset's versions are pulls: each one fetches the dataset's query again, stores what came
back as a Parquet snapshot at ``source_key`` and is then ingested exactly like an uploaded file. A
version is a pull when its ``source_format`` is a connector kind (postgres, mongodb, rest).
"""

from __future__ import annotations

import json
import math
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cortexbi_core import connectors
from cortexbi_core.connectors import ConnectionConfig, ConnectorError, Limits, Network, SourceQuery

from .crypto import SecretUnreadableError, decrypt
from .db import utcnow
from .models import Connection, Dataset, DatasetStatus, DatasetVersion
from .services import Services
from .storage import dataset_prefix

PREVIEW_ROWS = 50
_BUSY = (DatasetStatus.PENDING, DatasetStatus.INGESTING)


def is_pull(version: DatasetVersion) -> bool:
    return version.source_format in connectors.KINDS


def network(services: Services) -> Network:
    settings = services.settings
    return Network(
        allow_private=settings.connector_allow_private_hosts,
        allow_http=settings.connector_allow_http,
        transport=services.http_transport,
        mongo_factory=services.mongo_factory,
    )


def limits(services: Services, *, max_rows: int | None = None, max_pages: int = 20) -> Limits:
    settings = services.settings
    return Limits(
        max_rows=min(max_rows or settings.connector_max_rows, settings.max_ingest_rows),
        max_bytes=settings.connector_max_bytes,
        timeout_seconds=settings.connector_timeout_seconds,
        max_pages=max_pages,
    )


def config_of(connection: Connection) -> ConnectionConfig:
    return connectors.CONFIG.validate_python(connection.config)


def secret_of(services: Services, connection: Connection) -> str | None:
    if not connection.secret:
        return None
    try:
        return decrypt(services.settings, connection.secret)
    except SecretUnreadableError as error:
        raise ConnectorError(
            "The saved password or key can't be read any more. Enter it again on the Data sources page."
        ) from error


async def pull(
    services: Services,
    connection: Connection,
    query: SourceQuery,
    *,
    max_rows: int | None = None,
    max_pages: int = 20,
) -> pd.DataFrame:
    """Fetch the query's rows. Success marks the connection as working (the caller commits). A failure is
    left to the caller: it may be the query's fault (a missing table) rather than the connection's."""
    frame = await connectors.fetch(
        config_of(connection),
        secret_of(services, connection),
        query,
        limits(services, max_rows=max_rows, max_pages=max_pages),
        network(services),
    )
    connection.last_checked_at, connection.last_error = utcnow(), None
    return frame


async def is_refreshing(session: AsyncSession, dataset_id: uuid.UUID) -> bool:
    busy = await session.scalar(
        select(func.count())
        .select_from(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset_id, DatasetVersion.status.in_(_BUSY))
    )
    return bool(busy)


async def new_pull_version(session: AsyncSession, dataset: Dataset, connection: Connection) -> DatasetVersion:
    """A pending version that the ingest job fills by pulling the dataset's query (the caller commits)."""
    query = connectors.QUERY.validate_python(dataset.source_query)
    current = await session.scalar(
        select(func.max(DatasetVersion.version)).where(DatasetVersion.dataset_id == dataset.id)
    )
    number = (current or 0) + 1
    version = DatasetVersion(
        workspace_id=dataset.workspace_id,
        dataset_id=dataset.id,
        version=number,
        status=DatasetStatus.PENDING,
        source_filename=query.describe()[:255],
        source_format=connection.kind,
        source_key=f"{dataset_prefix(dataset.workspace_id, dataset.id)}/v{number}/source.parquet",
        size_bytes=0,
    )
    session.add(version)
    return version


async def pull_for_version(
    session: AsyncSession, services: Services, version: DatasetVersion
) -> pd.DataFrame:
    dataset = await session.get(Dataset, version.dataset_id)
    connection_id = dataset.connection_id if dataset is not None else None
    connection = await session.get(Connection, connection_id) if connection_id else None
    if dataset is None or connection is None or dataset.source_query is None:
        raise ConnectorError("This dataset's data source was deleted, so it can't be refreshed.")
    frame = await pull(services, connection, connectors.QUERY.validate_python(dataset.source_query))
    if frame.empty or not len(frame.columns):
        raise ConnectorError("The source returned no rows, so there's nothing to analyse.")
    return frame


def _text(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return str(value)


def text_safe(frame: pd.DataFrame) -> pd.DataFrame:
    """Columns that mix types (an API sending 7 and "7") become text, as they would in a CSV."""
    safe = frame.copy()
    for column in safe.columns:
        if pd.api.types.is_object_dtype(safe[column]):
            safe[column] = safe[column].map(_text)
    return safe


def write_snapshot(frame: pd.DataFrame, path: Path) -> int:
    with duckdb.connect() as con:
        con.register("snapshot", frame)
        con.execute(f"COPY snapshot TO '{path.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    return path.stat().st_size


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "item"):
        return json_safe(value.item())
    return json.loads(json.dumps(value, default=str))


def frame_rows(frame: pd.DataFrame, limit: int) -> tuple[list[str], list[dict[str, Any]]]:
    """Column names and the first rows, ready for JSON: missing values become null."""
    head = frame.head(limit)
    head = head.astype(object).where(head.notna(), None)
    rows = [{str(k): json_safe(v) for k, v in row.items()} for row in head.to_dict("records")]
    return [str(c) for c in head.columns], rows
