"""Analysis runs: create (queued job), list, detail, and live progress over SSE."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from .. import audit, demo
from ..ai_usage import ensure_within_budget
from ..db import set_tenant
from ..deps import EditorCtx, ServicesDep, ViewerCtx, WorkspaceContext, client_ip
from ..errors import Conflict, NotFound
from ..events import TERMINAL_EVENTS, channel, emit, serialize
from ..models import AnalysisRun, DatasetStatus, RunEvent, RunStatus
from ..notify import require_members
from ..ratelimit import enforce
from ..reports import MEDIA_TYPES, Format, load_report, render
from ..reports.delivery import queue_scheduled_report
from ..schemas import ReportEmailIn, ReportEmailOut, ReviewIn, RunDetail, RunIn, RunOut
from ..services import Services
from .datasets import _get_dataset, latest_version

router = APIRouter(prefix="/workspaces/{workspace_id}/runs", tags=["runs"])
HEARTBEAT_SECONDS = 15.0


async def _get_run(ctx: WorkspaceContext, run_id: uuid.UUID) -> AnalysisRun:
    run = await ctx.session.scalar(
        select(AnalysisRun).where(AnalysisRun.id == run_id, AnalysisRun.workspace_id == ctx.workspace_id)
    )
    if run is None:
        raise NotFound("Run not found")
    return run


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_run(body: RunIn, request: Request, ctx: EditorCtx, services: ServicesDep) -> RunOut:
    await _get_dataset(ctx, body.dataset_id)
    version = await latest_version(ctx, body.dataset_id)
    if version is None or version.status != DatasetStatus.READY:
        raise Conflict("The dataset is not ready for analysis yet")
    await ensure_within_budget(ctx.session, ctx.workspace_id)
    run = AnalysisRun(
        workspace_id=ctx.workspace_id,
        dataset_id=body.dataset_id,
        dataset_version_id=version.id,
        params=body.model_dump(mode="json", exclude={"dataset_id"}),
        created_by=ctx.user.id,
    )
    ctx.session.add(run)
    audit.record(
        ctx.session,
        "run.created",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dataset",
        target_id=body.dataset_id,
        ip=client_ip(request),
    )
    await ctx.session.commit()
    await services.queue.enqueue("run_analysis", workspace_id=str(ctx.workspace_id), run_id=str(run.id))
    return RunOut.model_validate(run)


@router.post("/{run_id}/review")
async def review_run(
    run_id: uuid.UUID, body: ReviewIn, request: Request, ctx: EditorCtx, services: ServicesDep
) -> RunDetail:
    """Approve the run's narrative, or send it back with feedback for a revision."""
    run = await ctx.session.scalar(
        select(AnalysisRun)
        .where(AnalysisRun.id == run_id, AnalysisRun.workspace_id == ctx.workspace_id)
        .with_for_update()  # two reviewers clicking at once: only one decision wins
    )
    if run is None:
        raise NotFound("Run not found")
    if RunStatus(run.status) is not RunStatus.AWAITING_REVIEW:
        raise Conflict(f"The run is {run.status}, not awaiting review")

    now = datetime.now(UTC)
    run.review_decision, run.reviewed_by, run.reviewed_at = body.decision, ctx.user.id, now
    run.review_feedback = body.feedback
    audit.record(
        ctx.session,
        f"run.review.{body.decision}",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="run",
        target_id=run.id,
        ip=client_ip(request),
    )
    if body.decision == "approve":
        run.status, run.finished_at = RunStatus.SUCCEEDED, now
        await ctx.session.commit()
        await emit(
            ctx.session,
            services.redis,
            workspace_id=ctx.workspace_id,
            run_id=run.id,
            type="completed",
            message="Approved by reviewer",
            data={"reviewer": str(ctx.user.id)},
        )
        await queue_scheduled_report(ctx.session, services, run)
    else:
        run.status = RunStatus.RUNNING
        await ctx.session.commit()
        await emit(
            ctx.session,
            services.redis,
            workspace_id=ctx.workspace_id,
            run_id=run.id,
            type="resumed",
            message="Changes requested; revising the narrative",
            data={"feedback": body.feedback},
        )
        await services.queue.enqueue(
            "revise_narrative", workspace_id=str(ctx.workspace_id), run_id=str(run.id)
        )
    return RunDetail.model_validate(run)


@router.get("")
async def list_runs(ctx: ViewerCtx, dataset_id: uuid.UUID | None = None, limit: int = 50) -> list[RunOut]:
    query = select(AnalysisRun).where(AnalysisRun.workspace_id == ctx.workspace_id)
    if dataset_id is not None:
        query = query.where(AnalysisRun.dataset_id == dataset_id)
    rows = await ctx.session.scalars(
        query.order_by(AnalysisRun.created_at.desc()).limit(min(max(limit, 1), 200))
    )
    return [RunOut.model_validate(r) for r in rows]


@router.get("/{run_id}")
async def get_run(run_id: uuid.UUID, ctx: ViewerCtx) -> RunDetail:
    return RunDetail.model_validate(await _get_run(ctx, run_id))


# The HTML report is a whole page served from the API's origin: no scripts, no outside requests.
REPORT_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"
)
REPORT_EMAILS_PER_HOUR = 20


async def _finished(ctx: WorkspaceContext, run_id: uuid.UUID) -> AnalysisRun:
    """A run whose report may leave the app: finished, and approved if it needed a review."""
    run = await _get_run(ctx, run_id)
    if RunStatus(run.status) is not RunStatus.SUCCEEDED or not run.result:
        raise Conflict(f"The run is {run.status}: a report is ready once the analysis has finished")
    return run


@router.get(
    "/{run_id}/report",
    response_class=Response,
    responses={200: {"content": {media: {} for media in MEDIA_TYPES.values()}}},
)
async def download_report(
    run_id: uuid.UUID,
    request: Request,
    ctx: ViewerCtx,
    services: ServicesDep,
    format: Annotated[Format, Query()] = "pdf",
) -> Response:
    """The run's report as a PDF, a standalone HTML page or Markdown, as a download."""
    run = await _finished(ctx, run_id)
    report = await load_report(ctx.session, services.settings, run)
    body = await render(report, format)
    audit.record(
        ctx.session,
        "run.report.download",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="run",
        target_id=run.id,
        ip=client_ip(request),
        format=format,
    )
    await ctx.session.commit()
    headers = {
        "Content-Disposition": f'attachment; filename="{report.filename_stem}.{format}"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if format == "html":
        headers["Content-Security-Policy"] = REPORT_CSP
    return Response(body, media_type=MEDIA_TYPES[format], headers=headers)


@router.post("/{run_id}/report/email", status_code=status.HTTP_202_ACCEPTED)
async def email_report(
    run_id: uuid.UUID, body: ReportEmailIn, request: Request, ctx: ViewerCtx, services: ServicesDep
) -> ReportEmailOut:
    """Email the report (PDF attached) to members of the workspace. Anyone who can read it may share it."""
    await demo.forbid_demo_workspace(ctx.session, ctx.workspace_id)
    run = await _finished(ctx, run_id)
    await enforce(
        services.redis, f"report-email:{ctx.user.id}", limit=REPORT_EMAILS_PER_HOUR, window_seconds=3600
    )
    recipients = await require_members(ctx.session, ctx.workspace_id, body.recipients, "Report emails")
    audit.record(
        ctx.session,
        "run.report.email",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="run",
        target_id=run.id,
        ip=client_ip(request),
        recipients=len(recipients),
    )
    await ctx.session.commit()
    await services.queue.enqueue(
        "email_report",
        workspace_id=str(ctx.workspace_id),
        run_id=str(run.id),
        recipients=recipients,
        sender_id=str(ctx.user.id),
    )
    return ReportEmailOut(queued=len(recipients))


def _sse(event: dict[str, Any]) -> str:
    return f"id: {event['seq']}\nevent: {event['type']}\ndata: {json.dumps(event)}\n\n"


async def stream_events(
    services: Services, workspace_id: uuid.UUID, run_id: uuid.UUID, after: int, request: Request | None = None
) -> AsyncIterator[str]:
    """Replay persisted events after ``after``, then follow live ones until a terminal event.

    Subscribe *before* replaying, then drop live events already replayed:
    otherwise an event published between the replay query and the subscribe
    call would be lost.
    """
    pubsub = services.redis.pubsub()
    await pubsub.subscribe(channel(run_id))
    try:
        async with services.sessions() as session:
            await set_tenant(session, workspace_id)
            replay = (
                await session.scalars(
                    select(RunEvent)
                    .where(RunEvent.run_id == run_id, RunEvent.seq > after)
                    .order_by(RunEvent.seq)
                )
            ).all()
        last = after
        for event in replay:
            payload = serialize(event)
            last = payload["seq"]
            yield _sse(payload)
        # A run can pause (review_required) and resume, so only the latest event decides
        # whether the timeline has ended; earlier pauses are just history.
        if replay and replay[-1].type in TERMINAL_EVENTS:
            return

        idle = 0.0
        while True:
            if request is not None and await request.is_disconnected():
                return
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if message is None:
                idle += 1.0
                if idle >= HEARTBEAT_SECONDS:
                    idle = 0.0
                    yield ": keep-alive\n\n"  # comment line; keeps proxies from closing the stream
                continue
            idle = 0.0
            payload = json.loads(message["data"])
            if payload["seq"] <= last:
                continue
            last = payload["seq"]
            yield _sse(payload)
            if payload["type"] in TERMINAL_EVENTS:
                return
    finally:
        await pubsub.unsubscribe(channel(run_id))
        await pubsub.aclose()  # type: ignore[no-untyped-call]  # redis-py leaves it unannotated


@router.get("/{run_id}/events", response_class=StreamingResponse)
async def run_events(
    run_id: uuid.UUID,
    request: Request,
    ctx: ViewerCtx,
    services: ServicesDep,
    last_event_id: Annotated[int | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    await _get_run(ctx, run_id)  # authorise before the stream starts
    return StreamingResponse(
        stream_events(services, ctx.workspace_id, run_id, last_event_id or 0, request),
        media_type="text/event-stream",
        # no-transform stops proxies (and Next.js's gzip) from buffering the stream until it ends.
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
