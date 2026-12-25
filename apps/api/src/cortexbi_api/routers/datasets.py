"""Datasets: upload or import from a data source (async ingest), refresh, list/detail, semantic model,
preview, delete."""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on

from cortexbi_core.agents import modeler
from cortexbi_core.agents.trace import Trace
from cortexbi_core.analytics.models import DataProfile, SemanticModel
from cortexbi_core.analytics.semantics import semantic_problems
from cortexbi_core.connectors import KIND_LABELS, QUERY, ConnectorError, PostgresQuery, SourceQuery, postgres

from .. import audit, sources
from ..ai_usage import ensure_within_budget
from ..db import utcnow
from ..deps import AdminCtx, EditorCtx, ServicesDep, ViewerCtx, WorkspaceContext, client_ip
from ..errors import AppError, Conflict, NotFound, PayloadTooLarge
from ..ingest import detect_format, load_parquet
from ..models import AiCall, Connection, Dataset, DatasetStatus, DatasetVersion
from ..ratelimit import enforce
from ..schemas import (
    ColumnSuggestionOut,
    ConnectedDatasetIn,
    DatasetDetail,
    DatasetOut,
    DatasetSource,
    DatasetVersionDetail,
    DatasetVersionOut,
    PreviewOut,
    SemanticSuggestionOut,
)
from ..services import Services
from ..storage import dataset_prefix
from .connections import SourceProblem, get_connection

router = APIRouter(prefix="/workspaces/{workspace_id}/datasets", tags=["datasets"])
CHUNK = 1024 * 1024
SNIFF_BYTES = 8192
REFRESHES_PER_MINUTE = 10


async def _get_dataset(ctx: WorkspaceContext, dataset_id: uuid.UUID) -> Dataset:
    dataset = await ctx.session.scalar(
        select(Dataset).where(Dataset.id == dataset_id, Dataset.workspace_id == ctx.workspace_id)
    )
    if dataset is None:
        raise NotFound("Dataset not found")
    return dataset


async def _newest_version(
    ctx: WorkspaceContext, dataset_id: uuid.UUID, *, ready: bool = False
) -> DatasetVersion | None:
    query = select(DatasetVersion).where(
        DatasetVersion.dataset_id == dataset_id, DatasetVersion.workspace_id == ctx.workspace_id
    )
    if ready:
        query = query.where(DatasetVersion.status == DatasetStatus.READY)
    result = await ctx.session.scalar(query.order_by(DatasetVersion.version.desc()).limit(1))
    return result


async def latest_version(ctx: WorkspaceContext, dataset_id: uuid.UUID) -> DatasetVersion | None:
    """The version a dataset uses: its newest ready one. A newer upload or refresh that is still being
    read, or that failed, doesn't replace good data. Before any version is ready, the newest one."""
    return await _newest_version(ctx, dataset_id, ready=True) or await _newest_version(ctx, dataset_id)


def _newer(current: DatasetVersion | None, newest: DatasetVersion | None) -> DatasetVersionOut | None:
    if current is None or newest is None or newest.version <= current.version:
        return None
    return DatasetVersionOut.model_validate(newest)


def _source(dataset: Dataset, names: dict[uuid.UUID, str]) -> DatasetSource | None:
    if dataset.source_query is None:
        return None
    query = QUERY.validate_python(dataset.source_query)
    connection_id = dataset.connection_id if dataset.connection_id in names else None
    return DatasetSource(
        connection_id=connection_id,
        connection_name=names.get(connection_id) if connection_id else None,
        kind=query.kind,
        query=query,
        description=query.describe(),
    )


async def _connection_names(ctx: WorkspaceContext) -> dict[uuid.UUID, str]:
    rows = await ctx.session.execute(
        select(Connection.id, Connection.name).where(Connection.workspace_id == ctx.workspace_id)
    )
    return {row.id: row.name for row in rows}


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
    if dataset.source_query is not None:
        raise Conflict("This dataset is imported from a data source. Use Refresh data to update it.")
    return DatasetVersionOut.model_validate(await _create_version(ctx, services, dataset, file))


def _check_query(query: SourceQuery, connection: Connection) -> None:
    """Fail fast on what can be checked without connecting; the import job checks the rest."""
    if query.kind != connection.kind:
        label, source = KIND_LABELS[query.kind], KIND_LABELS[connection.kind]
        raise SourceProblem(f"This query is for {label}, but the data source is {source}.")
    if isinstance(query, PostgresQuery) and query.sql:
        try:
            postgres.check_query(query.sql)
        except ConnectorError as error:
            raise SourceProblem(str(error)) from error


@router.post("/connected", status_code=status.HTTP_202_ACCEPTED)
async def import_dataset(
    body: ConnectedDatasetIn, request: Request, ctx: EditorCtx, services: ServicesDep
) -> DatasetOut:
    """Import a table, collection or API endpoint as a dataset. It is fetched in the background,
    like an upload is read, and "Refresh data" fetches it again."""
    connection = await get_connection(ctx, body.connection_id)
    _check_query(body.query, connection)
    dataset = Dataset(
        workspace_id=ctx.workspace_id,
        name=body.name.strip(),
        description=body.description,
        created_by=ctx.user.id,
        connection_id=connection.id,
        source_query=body.query.model_dump(mode="json"),
    )
    ctx.session.add(dataset)
    await ctx.session.flush()
    version = await sources.new_pull_version(ctx.session, dataset, connection)
    audit.record(
        ctx.session,
        "dataset.imported",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dataset",
        target_id=dataset.id,
        ip=client_ip(request),
        connection_id=str(connection.id),
        kind=connection.kind,
    )
    await ctx.session.commit()
    await services.queue.enqueue(
        "ingest_dataset", workspace_id=str(ctx.workspace_id), version_id=str(version.id)
    )
    return DatasetOut(
        id=dataset.id,
        name=dataset.name,
        description=dataset.description,
        created_at=dataset.created_at,
        latest_version=DatasetVersionOut.model_validate(version),
        source=_source(dataset, {connection.id: connection.name}),
    )


@router.post("/{dataset_id}/refresh", status_code=status.HTTP_202_ACCEPTED)
async def refresh_dataset(
    dataset_id: uuid.UUID, request: Request, ctx: EditorCtx, services: ServicesDep
) -> DatasetVersionOut:
    """Fetch the dataset's query again, as a new version."""
    await enforce(services.redis, f"refresh:{ctx.workspace_id}", limit=REFRESHES_PER_MINUTE)
    dataset = await _get_dataset(ctx, dataset_id)
    if dataset.source_query is None:
        raise Conflict("This dataset was uploaded as a file. Upload a new version to update it.")
    if dataset.connection_id is None:
        raise Conflict("This dataset's data source was deleted, so it can't be refreshed.")
    if await sources.is_refreshing(ctx.session, dataset.id):
        raise Conflict("This dataset is already being refreshed.")
    connection = await get_connection(ctx, dataset.connection_id)
    version = await sources.new_pull_version(ctx.session, dataset, connection)
    audit.record(
        ctx.session,
        "dataset.refreshed",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dataset",
        target_id=dataset.id,
        ip=client_ip(request),
    )
    await ctx.session.commit()
    await services.queue.enqueue(
        "ingest_dataset", workspace_id=str(ctx.workspace_id), version_id=str(version.id)
    )
    return DatasetVersionOut.model_validate(version)


@router.get("")
async def list_datasets(ctx: ViewerCtx) -> list[DatasetOut]:
    datasets = (
        await ctx.session.scalars(
            select(Dataset)
            .where(Dataset.workspace_id == ctx.workspace_id)
            .order_by(Dataset.created_at.desc())
        )
    ).all()
    newest_per_dataset = (
        select(DatasetVersion)
        .where(DatasetVersion.workspace_id == ctx.workspace_id)
        .ext(distinct_on(DatasetVersion.dataset_id))
        .order_by(DatasetVersion.dataset_id, DatasetVersion.version.desc())
    )
    newest = {v.dataset_id: v for v in await ctx.session.scalars(newest_per_dataset)}
    ready = {
        v.dataset_id: v
        for v in await ctx.session.scalars(
            newest_per_dataset.where(DatasetVersion.status == DatasetStatus.READY)
        )
    }
    names = await _connection_names(ctx)
    out = []
    for d in datasets:
        current = ready.get(d.id) or newest.get(d.id)
        out.append(
            DatasetOut(
                id=d.id,
                name=d.name,
                description=d.description,
                created_at=d.created_at,
                latest_version=DatasetVersionOut.model_validate(current) if current else None,
                newer_version=_newer(current, newest.get(d.id)),
                source=_source(d, names),
            )
        )
    return out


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
        newer_version=_newer(version, await _newest_version(ctx, dataset_id)),
        source=_source(dataset, await _connection_names(ctx)),
    )


@router.put("/{dataset_id}/semantic-model")
async def update_semantic_model(
    dataset_id: uuid.UUID, body: SemanticModel, request: Request, ctx: EditorCtx
) -> DatasetVersionDetail:
    await _get_dataset(ctx, dataset_id)
    version = await latest_version(ctx, dataset_id)
    if version is None or version.status != DatasetStatus.READY or version.profile is None:
        raise Conflict("The dataset is not ready yet")
    if problems := semantic_problems(body, DataProfile.model_validate(version.profile)):
        raise InvalidSemanticModel("; ".join(problems), problems=problems)
    version.semantic_model = body.model_dump(mode="json")
    version.semantic_confirmed_at, version.semantic_confirmed_by = utcnow(), ctx.user.id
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


class InvalidSemanticModel(AppError):  # noqa: N818 - a problem document, named like the others
    status, code, title = 422, "invalid_semantic_model", "These column roles don't fit the data"


SUGGESTIONS_PER_MINUTE = 6


@router.post("/{dataset_id}/semantic-model/suggest")
async def suggest_semantic_model(
    dataset_id: uuid.UUID, ctx: EditorCtx, services: ServicesDep
) -> SemanticSuggestionOut:
    """Ask the AI what each column means. Returns a proposal; nothing is saved."""
    await _get_dataset(ctx, dataset_id)
    version = await latest_version(ctx, dataset_id)
    if version is None or version.status != DatasetStatus.READY or version.profile is None:
        raise Conflict("The dataset is not ready yet")
    await enforce(services.redis, f"semantic-suggest:{ctx.workspace_id}", limit=SUGGESTIONS_PER_MINUTE)
    provider = services.llm_for("modeler")
    if provider is not None:
        await ensure_within_budget(ctx.session, ctx.workspace_id)

    profile = DataProfile.model_validate(version.profile)
    current = SemanticModel.model_validate(version.semantic_model) if version.semantic_model else None
    baseline = SemanticModel.model_validate(version.semantic_guess) if version.semantic_guess else current
    trace = Trace()
    suggestion = await modeler.suggest_semantic_model(
        trace.wrap(provider, "modeler") if provider is not None else None,
        profile,
        baseline or SemanticModel(),
        current,
    )
    if suggestion.usage.calls:
        ctx.session.add(
            AiCall(
                workspace_id=ctx.workspace_id,
                purpose="modeler",
                usage={
                    **suggestion.usage.as_dict(),
                    "model": provider.model if provider else None,
                    "trace": trace.as_list(),
                },
                target_id=dataset_id,
                created_by=ctx.user.id,
            )
        )
        await ctx.session.commit()
    return SemanticSuggestionOut(
        semantic_model=suggestion.model.model_dump(mode="json"),
        columns=[
            ColumnSuggestionOut(
                column=c.column,
                role=c.role,
                kind=c.kind.value,
                aggregation=c.aggregation.value,
                label=c.label,
                reason=c.reason,
                changed=c.changed,
            )
            for c in suggestion.columns
        ],
        source=suggestion.source,
        note=suggestion.note,
        cost_usd=suggestion.usage.cost_usd,
    )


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
    columns, rows = sources.frame_rows(frame, len(frame))
    return PreviewOut(columns=columns, rows=rows)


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
