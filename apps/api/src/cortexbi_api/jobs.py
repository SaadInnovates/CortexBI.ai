"""Background jobs (Arq): dataset ingestion and analysis runs.

Run a worker with ``arq cortexbi_api.jobs.WorkerSettings``. Every job opens its
own session scoped to the job's workspace, so row-level security applies to
workers exactly as it does to API requests.
"""

from __future__ import annotations

import smtplib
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
from arq import Retry, cron
from arq.connections import RedisSettings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cortexbi_core.agents.llm import Usage
from cortexbi_core.agents.narrative import PROVIDER_ERROR, Narrative, template_narrative, write_narrative
from cortexbi_core.agents.trace import Trace
from cortexbi_core.agents.tracing import flush_langsmith
from cortexbi_core.analytics import AnalysisOptions, analyze
from cortexbi_core.analytics.models import AnalysisResult, DataProfile, SemanticModel
from cortexbi_core.analytics.semantics import semantic_problems
from cortexbi_core.connectors import ConnectorError

from . import demo, notify, sources
from .alerting import queue_scheduled_run, raise_system_alert, record_alerts, run_due_schedules
from .db import set_tenant, utcnow
from .events import emit
from .ingest import load_parquet, normalise, read_frame
from .mail import Attachment, Email
from .models import AnalysisRun, DatasetStatus, DatasetVersion, ReviewPolicy, RunStatus, Workspace
from .reports.delivery import queue_scheduled_report, send_report
from .services import Services, build_services
from .settings import get_settings
from .telemetry import init_langsmith, init_sentry, init_tracing

log = structlog.get_logger("cortexbi.jobs")
ERROR_LIMIT = 2000


def _services(ctx: dict[str, Any]) -> Services:
    services: Services = ctx["services"]
    return services


def _short_error(error: BaseException) -> str:
    """Store a user-facing message; the traceback goes to logs only."""
    return f"{type(error).__name__}: {error}"[:ERROR_LIMIT]


async def ingest_dataset(
    ctx: dict[str, Any],
    *,
    workspace_id: str,
    version_id: str,
    then_analyse: bool = False,
    run_by: str | None = None,
    scheduled: bool = True,
) -> None:
    """Read an uploaded file, or pull from the dataset's connection, into Parquet and profile it.

    ``then_analyse`` (scheduled refreshes, and a new demo's sample data) queues an analysis of the new
    version once it is ready, or raises an alert saying why the refresh failed. ``scheduled`` says
    whether that analysis is a scheduled one (which emails the schedule's report).
    """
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
                parquet = Path(tmp) / "data.parquet"
                if sources.is_pull(version):
                    pulled = await sources.pull_for_version(session, services, version)
                    frame = await anyio.to_thread.run_sync(sources.text_safe, pulled)
                    snapshot = Path(tmp) / "source.parquet"
                    version.size_bytes = await anyio.to_thread.run_sync(
                        sources.write_snapshot, frame, snapshot
                    )
                    await services.storage.upload_file(snapshot, version.source_key)
                else:
                    source = Path(tmp) / f"source.{version.source_format}"
                    await services.storage.download_file(version.source_key, source)
                    fmt, max_rows = version.source_format, services.settings.max_ingest_rows
                    frame = await anyio.to_thread.run_sync(read_frame, source, fmt, max_rows)
                profile, model = await anyio.to_thread.run_sync(normalise, frame, parquet)
                parquet_key = version.source_key.rsplit("/", 1)[0] + "/data.parquet"
                await services.storage.upload_file(parquet, parquet_key)
        except Exception as error:
            log.error("ingest.failed", version_id=version_id, error=traceback.format_exc())
            message = str(error) if isinstance(error, ConnectorError) else _short_error(error)
            version.status, version.error = DatasetStatus.FAILED, message[:ERROR_LIMIT]
            if then_analyse:
                await raise_system_alert(
                    session,
                    workspace_id=ws,
                    dataset_id=version.dataset_id,
                    title="Scheduled analysis skipped: couldn't refresh the data",
                    body=f"{message} The next scheduled analysis will try again.",
                    fingerprint=f"refresh-failed:{utcnow():%Y-%m-%d}",
                )
            await session.commit()
            return

        version.status = DatasetStatus.READY
        version.parquet_key = parquet_key
        version.row_count, version.column_count = profile.row_count, profile.column_count
        version.profile = profile.model_dump(mode="json")
        version.semantic_guess = model.model_dump(mode="json")
        version.semantic_model = version.semantic_guess
        if (confirmed := await _confirmed_roles_that_fit(session, version, profile)) is not None:
            previous, data = confirmed
            version.semantic_model = data
            version.semantic_confirmed_at = utcnow()
            version.semantic_confirmed_by = previous.semantic_confirmed_by
        version.error = None
        await session.commit()
        log.info("ingest.done", version_id=version_id, rows=profile.row_count)
        if then_analyse:
            await queue_scheduled_run(
                session,
                services,
                version,
                created_by=uuid.UUID(run_by) if run_by else None,
                scheduled=scheduled,
            )


async def _confirmed_roles_that_fit(
    session: AsyncSession, version: DatasetVersion, profile: DataProfile
) -> tuple[DatasetVersion, dict[str, Any]] | None:
    """The previous version's confirmed column roles, if they are still valid for the new data.

    Confirm once: re-uploading a monthly export keeps the roles someone checked, unless the columns
    changed in a way that breaks them (then the new rule-based guess is used, unconfirmed).
    """
    previous = await session.scalar(
        select(DatasetVersion)
        .where(
            DatasetVersion.dataset_id == version.dataset_id,
            DatasetVersion.version < version.version,
            DatasetVersion.semantic_confirmed_at.is_not(None),
        )
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    )
    if previous is None or previous.semantic_model is None:
        return None
    model = SemanticModel.model_validate(previous.semantic_model)
    if semantic_problems(model, profile):
        return None
    return previous, previous.semantic_model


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
        try:
            raised = await record_alerts(session, run, result)
        except Exception:  # alerts are a bonus: never fail the analysis over them
            await session.rollback()
            log.error("alerts.failed", run_id=run_id, error=traceback.format_exc())
        else:
            if raised:
                noun = "alert" if len(raised) == 1 else "alerts"
                await event(
                    "progress", f"Raised {len(raised)} new {noun}", {"stage": "alerts", "alerts": len(raised)}
                )
                if await notify.has_instant_channels(session):
                    await services.queue.enqueue(
                        "deliver_alerts", workspace_id=workspace_id, alert_ids=[str(i) for i in raised]
                    )
        await finalize(session, services, run, result, event)
        await queue_scheduled_report(session, services, run)  # a run held for review waits for approval


EventFn = Callable[[str, str, dict[str, Any] | None], Awaitable[None]]
HIGH_ANOMALY_RATE = 0.05


def review_reason(  # noqa: PLR0911 - one return per reason, in priority order
    policy: ReviewPolicy, narrative: Narrative, result: AnalysisResult
) -> str | None:
    """Why a person must approve this run, or None to publish it directly."""
    if policy is ReviewPolicy.NEVER:
        return None
    if policy is ReviewPolicy.ALWAYS:
        return "This workspace requires review of every analysis."
    if any(v.startswith(PROVIDER_ERROR) for v in narrative.grounding_violations):
        return (
            "The AI summary couldn't be generated (the AI provider returned an error); "
            "a template summary was used instead."
        )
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
    writer = services.llm_for("narrative")
    trace = Trace()
    if writer is not None:
        outcome = await write_narrative(trace.wrap(writer, "narrative"), result, feedback=feedback)
        narrative, usage = outcome.narrative, outcome.usage
    else:
        narrative, usage = template_narrative(result), Usage()

    run.result = {**(run.result or {}), "narrative": narrative.model_dump(mode="json")}
    total = Usage(**{k: v for k, v in (run.llm_usage or {}).items() if k in Usage.__slots__}) + usage
    previous = (run.llm_usage or {}).get("trace") or []  # a revision adds to the first summary's calls
    run.llm_usage = {
        **total.as_dict(),
        "model": writer.model if writer else None,
        "trace": [*previous, *trace.as_list()],
    }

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


async def scheduled_analyses(ctx: dict[str, Any]) -> None:
    """Cron: queue an analysis for every dataset whose schedule is due."""
    queued = await run_due_schedules(_services(ctx))
    if queued:
        log.info("schedules.queued", count=queued)


EMAIL_ATTEMPTS = 4


async def send_email(
    ctx: dict[str, Any],
    *,
    to: str,
    subject: str,
    text: str,
    html: str | None = None,
    attachments: list[tuple[str, str, bytes]] | None = None,
) -> None:
    """Send one message; a mail server that's down or busy gets a few more tries, minutes apart.

    ``attachments`` are (filename, content type, bytes) tuples, plain data so the queue can carry them.
    """
    services = _services(ctx)
    if demo.is_demo_address(to):  # a demo visitor's made-up address: nothing could ever arrive
        log.info("email.skipped_demo", subject=subject)
        return
    files = tuple(Attachment(name, kind, data) for name, kind, data in attachments or ())
    try:
        await services.mailer.send(Email(to=to, subject=subject, text=text, html=html, attachments=files))
    except (OSError, smtplib.SMTPException) as error:
        attempt = int(ctx.get("job_try", 1))
        log.warning("email.failed", subject=subject, attempt=attempt, error=str(error))
        if attempt < EMAIL_ATTEMPTS and not isinstance(error, smtplib.SMTPRecipientsRefused):
            raise Retry(defer=60 * attempt) from error
        raise
    log.info("email.sent", subject=subject)


async def email_report(
    ctx: dict[str, Any],
    *,
    workspace_id: str,
    run_id: str,
    recipients: list[str] | None = None,
    sender_id: str | None = None,
) -> None:
    """Email a finished run's report as a PDF: to ``recipients``, or else to its schedule's list."""
    services = _services(ctx)
    ws = uuid.UUID(workspace_id)
    async with services.sessions() as session:
        await set_tenant(session, ws)
        run = await session.get(AnalysisRun, uuid.UUID(run_id))
        if run is None:
            return
        await send_report(
            session,
            services,
            run,
            recipients=recipients,
            sender_id=uuid.UUID(sender_id) if sender_id else None,
        )


async def deliver_alerts(ctx: dict[str, Any], *, workspace_id: str, alert_ids: list[str]) -> None:
    """Post new alerts to the workspace's instant notification channels (Slack)."""
    await notify.deliver_alerts(_services(ctx), uuid.UUID(workspace_id), [uuid.UUID(i) for i in alert_ids])


async def daily_digests(ctx: dict[str, Any]) -> None:
    sent = await notify.send_digests(_services(ctx))
    if sent:
        log.info("digests.sent", count=sent)


async def clean_up_demos(ctx: dict[str, Any]) -> None:
    """Delete demo workspaces and visitor accounts whose time is up."""
    services = _services(ctx)
    async with services.sessions() as session:
        await demo.cleanup(session, services)


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    init_sentry(settings, "worker")
    init_langsmith(settings)
    ctx["services"] = services = await build_services(settings)
    init_tracing(settings, engine=services.engine)


async def shutdown(ctx: dict[str, Any]) -> None:
    flush_langsmith()
    await _services(ctx).close()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        ingest_dataset,
        run_analysis,
        revise_narrative,
        deliver_alerts,
        send_email,
        email_report,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(scheduled_analyses, minute={0, 15, 30, 45}, run_at_startup=True),
        cron(clean_up_demos, minute={5, 35}, run_at_startup=True),
        cron(daily_digests, hour=8, minute=0),  # 08:00 UTC
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4
    job_timeout = 30 * 60
