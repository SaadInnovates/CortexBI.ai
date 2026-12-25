"""Alerts inbox and scheduled re-analysis of datasets."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy import case, func, select, update

from .. import audit
from ..alerting import FREQUENCIES
from ..db import utcnow
from ..deps import EditorCtx, ViewerCtx, client_ip
from ..errors import NotFound
from ..models import Alert, AnalysisSchedule, Dataset
from ..notify import require_members
from ..schemas import AlertOut, AlertsOut, ReadAllOut, ScheduleIn, ScheduleOut, UnreadOut
from .datasets import _get_dataset

SEVERITY_RANK = case({"critical": 0, "warning": 1}, value=Alert.severity, else_=2)

router = APIRouter(prefix="/workspaces/{workspace_id}/alerts", tags=["alerts"])
schedules = APIRouter(prefix="/workspaces/{workspace_id}/datasets/{dataset_id}/schedule", tags=["alerts"])


@router.get("")
async def list_alerts(
    ctx: ViewerCtx,
    unread: bool = False,
    dataset_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> AlertsOut:
    query = (
        select(Alert, Dataset.name)
        .join(Dataset, Dataset.id == Alert.dataset_id)
        .where(Alert.workspace_id == ctx.workspace_id)
    )
    if unread:
        query = query.where(Alert.read_at.is_(None))
    if dataset_id is not None:
        query = query.where(Alert.dataset_id == dataset_id)
    rows = await ctx.session.execute(
        query.order_by(Alert.created_at.desc(), SEVERITY_RANK, Alert.id).limit(limit)
    )
    items = [AlertOut.model_validate(a).model_copy(update={"dataset_name": name}) for a, name in rows.all()]
    count = await ctx.session.scalar(
        select(func.count()).where(Alert.workspace_id == ctx.workspace_id, Alert.read_at.is_(None))
    )
    return AlertsOut(items=items, unread=count or 0)


@router.get("/unread")
async def unread_count(ctx: ViewerCtx) -> UnreadOut:
    """Cheap enough to poll: drives the badge in the app's navigation."""
    row = await ctx.session.execute(
        select(func.count(), func.count().filter(Alert.severity == "critical")).where(
            Alert.workspace_id == ctx.workspace_id, Alert.read_at.is_(None)
        )
    )
    total, critical = row.one()
    return UnreadOut(unread=total, critical=critical)


@router.post("/{alert_id}/read")
async def mark_read(alert_id: uuid.UUID, ctx: ViewerCtx) -> AlertOut:
    alert = await ctx.session.scalar(
        select(Alert).where(Alert.id == alert_id, Alert.workspace_id == ctx.workspace_id)
    )
    if alert is None:
        raise NotFound("Alert not found")
    if alert.read_at is None:
        alert.read_at = utcnow()
        await ctx.session.commit()
    return AlertOut.model_validate(alert)


@router.post("/read-all")
async def mark_all_read(ctx: ViewerCtx) -> ReadAllOut:
    result = await ctx.session.execute(
        update(Alert)
        .where(Alert.workspace_id == ctx.workspace_id, Alert.read_at.is_(None))
        .values(read_at=utcnow())
    )
    await ctx.session.commit()
    return ReadAllOut(marked=result.rowcount or 0)  # type: ignore[attr-defined]


def _schedule_out(schedule: AnalysisSchedule | None) -> ScheduleOut:
    if schedule is None:
        return ScheduleOut(frequency="off", next_run_at=None, last_run_at=None)
    return ScheduleOut(
        frequency="daily" if schedule.frequency == "daily" else "weekly",
        next_run_at=schedule.next_run_at,
        last_run_at=schedule.last_run_at,
        report_recipients=list(schedule.report_recipients),
    )


@schedules.get("")
async def get_schedule(dataset_id: uuid.UUID, ctx: ViewerCtx) -> ScheduleOut:
    await _get_dataset(ctx, dataset_id)  # 404 unless it is this workspace's dataset
    return _schedule_out(await ctx.session.get(AnalysisSchedule, dataset_id))


@schedules.put("")
async def set_schedule(
    dataset_id: uuid.UUID, body: ScheduleIn, request: Request, ctx: EditorCtx
) -> ScheduleOut:
    await _get_dataset(ctx, dataset_id)
    recipients = (
        await require_members(ctx.session, ctx.workspace_id, body.report_recipients, "Report emails")
        if body.report_recipients
        else body.report_recipients  # None keeps the list, [] clears it
    )
    schedule = await ctx.session.get(AnalysisSchedule, dataset_id)
    if body.frequency == "off":
        if schedule is not None:
            await ctx.session.delete(schedule)
        schedule = None
    elif schedule is None:
        schedule = AnalysisSchedule(
            dataset_id=dataset_id,
            workspace_id=ctx.workspace_id,
            frequency=body.frequency,
            next_run_at=utcnow() + FREQUENCIES[body.frequency],
            created_by=ctx.user.id,
            report_recipients=[],
        )
        ctx.session.add(schedule)
    elif schedule.frequency != body.frequency:
        schedule.frequency = body.frequency
        schedule.next_run_at = (schedule.last_run_at or utcnow()) + FREQUENCIES[body.frequency]
    if schedule is not None and recipients is not None:
        schedule.report_recipients = recipients
    audit.record(
        ctx.session,
        "dataset.schedule_set",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dataset",
        target_id=dataset_id,
        ip=client_ip(request),
        frequency=body.frequency,
        report_recipients=len(schedule.report_recipients) if schedule else 0,
    )
    await ctx.session.commit()
    return _schedule_out(schedule)
