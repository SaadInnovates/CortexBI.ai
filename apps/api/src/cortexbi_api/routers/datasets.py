"""Datasets: upload (async ingest), list/detail, semantic model, preview, delete."""

from __future__ import annotations

import json
import math
import tempfile
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on

from cortexbi_core.analytics.models import SemanticModel

from .. import audit
from ..deps import AdminCtx, EditorCtx, ServicesDep, ViewerCtx, WorkspaceContext, client_ip
from ..errors import Conflict, NotFound, PayloadTooLarge
from ..ingest import detect_format, load_parquet
from ..models import Dataset, DatasetStatus, DatasetVersion
from ..schemas import DatasetDetail, DatasetOut, DatasetVersionDetail, DatasetVersionOut, PreviewOut
from ..services import Services

router = APIRouter(prefix="/workspaces/{workspace_id}/datasets", tags=["datasets"])
CHUNK = 1024 * 1024
SNIFF_BYTES = 8192


def dataset_prefix(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> str:
    return f"workspaces/{workspace_id}/datasets/{dataset_id}"


async def _get_dataset(ctx: WorkspaceContext, dataset_id: uuid.UUID) -> Dataset:
    dataset = await ctx.session.scalar(
        select(Dataset).where(Dataset.id == dataset_id, Dataset.workspace_id == ctx.workspace_id)
    )
    if dataset is None:
        raise NotFound("Dataset not found")
    return dataset


async def latest_version(ctx: WorkspaceContext, dataset_id: uuid.UUID) -> DatasetVersion | None:
    result = await ctx.session.scalar(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset_id, DatasetVersion.workspace_id == ctx.workspace_id)
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    )
    return result


async def _spool_upload(upload: UploadFile, limit: int, directory: Path) -> tuple[Path, int, bytes]:
    """Stream to disk with a hard size cap (never trust Content-Length)."""
    path = directory / "upload"
    size, head = 0, b""
    with path.open("wb") as out:
        while chunk := await upload.read(CHUNK):
            if len(head) < SNIFF_BYTES:
                head += chunk[: SNIFF_BYTES - len(head)]
            size += len(chunk)
            if size > limit:
                raise PayloadTooLarge(f"Uploads are limited to {limit // (1024 * 1024)} MB")
            out.write(chunk)
    return path, size, head


async def _create_version(
    ctx: WorkspaceContext, services: Services, dataset: Dataset, upload: UploadFile
) -> DatasetVersion:
    filename = Path(upload.filename or "upload").name[:255]
    with tempfile.TemporaryDirectory() as tmp:
        path, size, head = await _spool_upload(upload, services.settings.max_upload_bytes, Path(tmp))
        if size == 0:
            raise Conflict("The uploaded file is empty")
        fmt = detect_format(filename, head)
        current = await ctx.session.scalar(
            select(func.max(DatasetVersion.version)).where(DatasetVersion.dataset_id == dataset.id)
        )
        number = (current or 0) + 1
        key = f"{dataset_prefix(ctx.workspace_id, dataset.id)}/v{number}/source.{fmt}"
        await services.storage.upload_file(path, key)

    version = DatasetVersion(
        workspace_id=ctx.workspace_id,
        dataset_id=dataset.id,
        version=number,
        status=DatasetStatus.PENDING,
        source_filename=filename,
        source_format=fmt,
        source_key=key,
        size_bytes=size,
    )
    ctx.session.add(version)
    await ctx.session.commit()
    await services.queue.enqueue(
        "ingest_dataset", workspace_id=str(ctx.workspace_id), version_id=str(version.id)
    )
    return version


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def upload_dataset(
    *,
    request: Request,
    ctx: EditorCtx,
    services: ServicesDep,
    file: Annotated[UploadFile, File()],
    name: Annotated[str | None, Form(max_length=200)] = None,
    description: Annotated[str | None, Form(max_length=2000)] = None,
) -> DatasetOut:
    display = name or Path(file.filename or "dataset").stem[:200] or "dataset"
    dataset = Dataset(
        workspace_id=ctx.workspace_id, name=display, description=description, created_by=ctx.user.id
    )
    ctx.session.add(dataset)
    await ctx.session.flush()
    version = await _create_version(ctx, services, dataset, file)
    audit.record(
        ctx.session,
        "dataset.uploaded",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dataset",
        target_id=dataset.id,
        ip=client_ip(request),
        size_bytes=version.size_bytes,
    )
    await ctx.session.commit()
    return DatasetOut(
        id=dataset.id,
        name=dataset.name,
        description=dataset.description,
        created_at=dataset.created_at,
        latest_version=DatasetVersionOut.model_validate(version),
    )


@router.post("/{dataset_id}/versions", status_code=status.HTTP_202_ACCEPTED)
async def upload_version(
    dataset_id: uuid.UUID, ctx: EditorCtx, services: ServicesDep, file: Annotated[UploadFile, File()]
) -> DatasetVersionOut:
    dataset = await _get_dataset(ctx, dataset_id)
    return DatasetVersionOut.model_validate(await _create_version(ctx, services, dataset, file))


@router.get("")
async def list_datasets(ctx: ViewerCtx) -> list[DatasetOut]:
    datasets = (
        await ctx.session.scalars(
            select(Dataset)
            .where(Dataset.workspace_id == ctx.workspace_id)
            .order_by(Dataset.created_at.desc())
        )
    ).all()
    versions = (
        await ctx.session.scalars(
            select(DatasetVersion)
            .where(DatasetVersion.workspace_id == ctx.workspace_id)
            .ext(distinct_on(DatasetVersion.dataset_id))
            .order_by(DatasetVersion.dataset_id, DatasetVersion.version.desc())
        )
    ).all()
    latest = {v.dataset_id: v for v in versions}
    return [
        DatasetOut(
            id=d.id,
            name=d.name,
            description=d.description,
            created_at=d.created_at,
            latest_version=DatasetVersionOut.model_validate(latest[d.id]) if d.id in latest else None,
        )
        for d in datasets
    ]


@router.get("/{dataset_id}")
async def get_dataset(dataset_id: uuid.UUID, ctx: ViewerCtx) -> DatasetDetail:
    dataset = await _get_dataset(ctx, dataset_id)
    version = await latest_version(ctx, dataset_id)
    return DatasetDetail(
        id=dataset.id,
        name=dataset.name,
        description=dataset.description,
        created_at=dataset.created_at,
        latest_version=DatasetVersionDetail.model_validate(version) if version else None,
    )


@router.put("/{dataset_id}/semantic-model")
async def update_semantic_model(
    dataset_id: uuid.UUID, body: SemanticModel, request: Request, ctx: EditorCtx
) -> DatasetVersionDetail:
    await _get_dataset(ctx, dataset_id)
    version = await latest_version(ctx, dataset_id)
    if version is None or version.status != DatasetStatus.READY or version.profile is None:
        raise Conflict("The dataset is not ready yet")
    columns = {c["name"] for c in version.profile["columns"]}
    referenced = {
        *(m.column for m in body.metrics),
        *body.dimensions,
        *body.identifier_columns,
        *(c for c in (body.time_column, body.entity_column) if c),
    }
    if unknown := sorted(referenced - columns):
        raise Conflict(f"Unknown columns: {', '.join(unknown)}")
    version.semantic_model = body.model_dump(mode="json")
    audit.record(
        ctx.session,
        "dataset.semantic_model_updated",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dataset",
        target_id=dataset_id,
        ip=client_ip(request),
    )
    await ctx.session.commit()
    return DatasetVersionDetail.model_validate(version)


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "item"):
        return _json_safe(value.item())
    return json.loads(json.dumps(value, default=str))


@router.get("/{dataset_id}/preview")
async def preview(
    dataset_id: uuid.UUID, ctx: ViewerCtx, services: ServicesDep, limit: int = 100
) -> PreviewOut:
    await _get_dataset(ctx, dataset_id)
    version = await latest_version(ctx, dataset_id)
    if version is None or version.parquet_key is None:
        raise Conflict("The dataset is not ready yet")
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "data.parquet"
        await services.storage.download_file(version.parquet_key, local)
        frame = load_parquet(local, limit=min(max(limit, 1), 1000))
    frame = frame.astype(object).where(frame.notna(), None)
    return PreviewOut(
        columns=[str(c) for c in frame.columns],
        rows=[{str(k): _json_safe(v) for k, v in row.items()} for row in frame.to_dict("records")],
    )


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dataset(
    dataset_id: uuid.UUID, request: Request, ctx: AdminCtx, services: ServicesDep
) -> None:
    dataset = await _get_dataset(ctx, dataset_id)
    await ctx.session.delete(dataset)
    audit.record(
        ctx.session,
        "dataset.deleted",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dataset",
        target_id=dataset_id,
        ip=client_ip(request),
        name=dataset.name,
    )
    await ctx.session.commit()
    await services.storage.delete_prefix(dataset_prefix(ctx.workspace_id, dataset_id))
