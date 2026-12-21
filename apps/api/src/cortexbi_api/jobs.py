"""Background jobs (Arq): dataset ingestion and analysis runs.

Run a worker with ``arq cortexbi_api.jobs.WorkerSettings``. Every job opens its
own session scoped to the job's workspace, so row-level security applies to
workers exactly as it does to API requests.
"""

from __future__ import annotations

import tempfile
import traceback
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

import anyio
import structlog
from anyio import from_thread
from arq.connections import RedisSettings
from sqlalchemy.ext.asyncio import AsyncSession

from cortexbi_core.agents.llm import Usage
from cortexbi_core.agents.narrative import Narrative, template_narrative, write_narrative
from cortexbi_core.analytics import AnalysisOptions, analyze
from cortexbi_core.analytics.models import AnalysisResult, SemanticModel

from .db import set_tenant
from .events import emit
from .ingest import load_parquet, normalise, read_frame
from .models import AnalysisRun, DatasetStatus, DatasetVersion, ReviewPolicy, RunStatus, Workspace
from .services import Services, build_services
from .settings import get_settings

log = structlog.get_logger("cortexbi.jobs")
ERROR_LIMIT = 2000


def _services(ctx: dict[str, Any]) -> Services:
    services: Services = ctx["services"]
    return services


def _short_error(error: BaseException) -> str:
    """Store a user-facing message; the traceback goes to logs only."""
    return f"{type(error).__name__}: {error}"[:ERROR_LIMIT]


async def ingest_dataset(ctx: dict[str, Any], *, workspace_id: str, version_id: str) -> None:
    services = _services(ctx)
    ws, vid = uuid.UUID(workspace_id), uuid.UUID(version_id)
    async with services.sessions() as session:
        await set_tenant(session, ws)
        version = await session.get(DatasetVersion, vid)
        if version is None:
            log.warning("ingest.version_missing", version_id=version_id)
            return
        version.status = DatasetStatus.INGESTING
        await session.commit()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / f"source.{version.source_format}"
                parquet = Path(tmp) / "data.parquet"
                await services.storage.download_file(version.source_key, source)
                fmt, max_rows = version.source_format, services.settings.max_ingest_rows
                frame = await anyio.to_thread.run_sync(read_frame, source, fmt, max_rows)
                profile, model = await anyio.to_thread.run_sync(normalise, frame, parquet)
                parquet_key = version.source_key.rsplit("/", 1)[0] + "/data.parquet"
                await services.storage.upload_file(parquet, parquet_key)
        except Exception as error:
            log.error("ingest.failed", version_id=version_id, error=traceback.format_exc())
            version.status, version.error = DatasetStatus.FAILED, _short_error(error)
            await session.commit()
            return

        version.status = DatasetStatus.READY
        version.parquet_key = parquet_key
        version.row_count, version.column_count = profile.row_count, profile.column_count
        version.profile = profile.model_dump(mode="json")
        version.semantic_model = model.model_dump(mode="json")
        version.error = None
        await session.commit()
        log.info("ingest.done", version_id=version_id, rows=profile.row_count)


async def run_analysis(ctx: dict[str, Any], *, workspace_id: str, run_id: str) -> None:
    services = _services(ctx)
    ws, rid = uuid.UUID(workspace_id), uuid.UUID(run_id)
    async with services.sessions() as session:
        await set_tenant(session, ws)
        run = await session.get(AnalysisRun, rid)
        if run is None or RunStatus(run.status) is not RunStatus.QUEUED:
            return  # already processed (Arq may redeliver a job)
        version = await session.get(DatasetVersion, run.dataset_version_id)
        if version is None or version.parquet_key is None:
            run.status, run.error = RunStatus.FAILED, "Dataset version is not available"
            await session.commit()
            return

        async def event(type_: str, message: str, data: dict[str, Any] | None = None) -> None:
            await emit(
                session, services.redis, workspace_id=ws, run_id=rid, type=type_, message=message, data=data
            )

        run.status, run.started_at = RunStatus.RUNNING, datetime.now(UTC)
        await session.commit()
        await event("started", "Analysis started", {"dataset_version": version.version})

        try:
            with tempfile.TemporaryDirectory() as tmp:
                local = Path(tmp) / "data.parquet"
                await services.storage.download_file(version.parquet_key, local)
                frame = await anyio.to_thread.run_sync(load_parquet, local)

            def progress(stage: str, message: str) -> None:
                # Called from the analysis thread; hop back onto the event loop to emit.
                from_thread.run(event, "progress", message, {"stage": stage})

            options = AnalysisOptions(
                targets=run.params.get("targets") or None,
                sensitivity=run.params.get("sensitivity", "medium"),
                semantic_model=SemanticModel.model_validate(version.semantic_model)
                if version.semantic_model
                else None,
                progress=progress,
            )
            result = await anyio.to_thread.run_sync(analyze, frame, options)
        except Exception as error:
            log.error("run.failed", run_id=run_id, error=traceback.format_exc())
            await session.rollback()
            run.status, run.error, run.finished_at = RunStatus.FAILED, _short_error(error), datetime.now(UTC)
            await session.commit()
            await event("failed", "Analysis failed", {"error": run.error})
            return

        run.result = result.model_dump(mode="json")
        await session.commit()
        await finalize(session, services, run, result, event)


EventFn = Callable[[str, str, dict[str, Any] | None], Awaitable[None]]
HIGH_ANOMALY_RATE = 0.05


def review_reason(policy: ReviewPolicy, narrative: Narrative, result: AnalysisResult) -> str | None:
    """Why a person must approve this run, or None to publish it directly."""
    if policy is ReviewPolicy.NEVER:
        return None
    if policy is ReviewPolicy.ALWAYS:
        return "This workspace requires review of every analysis."
    if narrative.grounding_violations:
        return "The AI narrative failed its grounding check; a template summary was used instead."
    if narrative.review.needs_human_review or narrative.review.confidence == "low":
        return f"The analyst flagged this for review: {narrative.review.reason}"
    if result.anomalies is not None and result.anomalies.anomaly_rate > HIGH_ANOMALY_RATE:
        return f"{result.anomalies.anomaly_rate:.0%} of records were flagged as anomalous."
    return None


async def finalize(
    session: AsyncSession,
    services: Services,
    run: AnalysisRun,
    result: AnalysisResult,
    event: EventFn,
    *,
    feedback: str | None = None,
) -> None:
    """Write the narrative, account for its cost, then publish or pause for review."""
    await event("progress", "Writing the executive summary", {"stage": "narrative"})
    if services.llm is not None:
        outcome = await write_narrative(services.llm, result, feedback=feedback)
        narrative, usage = outcome.narrative, outcome.usage
    else:
        narrative, usage = template_narrative(result), Usage()

    run.result = {**(run.result or {}), "narrative": narrative.model_dump(mode="json")}
    total = Usage(**{k: v for k, v in (run.llm_usage or {}).items() if k in Usage.__slots__}) + usage
    run.llm_usage = {**total.as_dict(), "model": services.llm.model if services.llm else None}

    workspace = await session.get(Workspace, run.workspace_id)
    policy = ReviewPolicy(workspace.review_policy) if workspace else ReviewPolicy.AUTO
    reason = review_reason(policy, narrative, result)
    summary = {
        "facts": len(result.facts),
        "anomalies": result.anomalies.anomaly_count if result.anomalies else 0,
        "narrative_source": narrative.source,
        "cost_usd": total.cost_usd,
    }
    if reason is not None:
        run.status, run.review_reason = RunStatus.AWAITING_REVIEW, reason
        await session.commit()
        await event("review_required", reason, summary)
        return
    run.status, run.finished_at = RunStatus.SUCCEEDED, datetime.now(UTC)
    await session.commit()
    await event("completed", "Analysis complete", summary)


async def revise_narrative(ctx: dict[str, Any], *, workspace_id: str, run_id: str) -> None:
    """Rewrite the narrative with reviewer feedback; the run returns to review afterwards."""
    services = _services(ctx)
    ws, rid = uuid.UUID(workspace_id), uuid.UUID(run_id)
    async with services.sessions() as session:
        await set_tenant(session, ws)
        run = await session.get(AnalysisRun, rid)
        if run is None or RunStatus(run.status) is not RunStatus.RUNNING or not run.result:
            return

        async def event(type_: str, message: str, data: dict[str, Any] | None = None) -> None:
            await emit(
                session, services.redis, workspace_id=ws, run_id=rid, type=type_, message=message, data=data
            )

        stored = {k: v for k, v in run.result.items() if k != "narrative"}
        result = AnalysisResult.model_validate(stored)
        # A revised narrative always goes back to a person: the feedback loop ends with an approval.
        previous_reason = run.review_reason
        await finalize(session, services, run, result, event, feedback=run.review_feedback)
        if RunStatus(run.status) is RunStatus.SUCCEEDED:
            run.status, run.finished_at = RunStatus.AWAITING_REVIEW, None
            run.review_reason = previous_reason or "Revised narrative awaiting approval."
            await session.commit()
            await event("review_required", run.review_reason, None)


async def startup(ctx: dict[str, Any]) -> None:
    ctx["services"] = await build_services(get_settings())


async def shutdown(ctx: dict[str, Any]) -> None:
    await _services(ctx).close()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [ingest_dataset, run_analysis, revise_narrative]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4
    job_timeout = 30 * 60
