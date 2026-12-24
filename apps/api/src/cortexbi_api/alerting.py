"""Turning finished analyses into alerts, and running scheduled re-analyses.

``record_alerts`` runs in the worker right after an analysis computes (before the narrative,
so alerts never wait on the AI or on a review). ``run_due_schedules`` is an Arq cron job.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from cortexbi_core.analytics.alerts import detect_alerts
from cortexbi_core.analytics.models import AnalysisResult

from .ai_usage import month_spend
from .db import set_tenant, utcnow
from .models import (
    Alert,
    AnalysisRun,
    AnalysisSchedule,
    Dataset,
    DatasetStatus,
    DatasetVersion,
    RunStatus,
    Workspace,
)
from .services import Services

log = structlog.get_logger("cortexbi.alerts")

FREQUENCIES = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}
SCHEDULE_BATCH = 50
_FINISHED = (RunStatus.SUCCEEDED, RunStatus.AWAITING_REVIEW)


def _result(stored: dict[str, Any] | None) -> AnalysisResult | None:
    if not stored:
        return None
    try:
        return AnalysisResult.model_validate({k: v for k, v in stored.items() if k != "narrative"})
    except ValueError:  # stored by an older version with a different shape
        return None


async def record_alerts(session: AsyncSession, run: AnalysisRun, result: AnalysisResult) -> list[uuid.UUID]:
    """Store this analysis's alerts; findings already raised for the dataset are skipped."""
    previous_row = await session.scalar(
        select(AnalysisRun.result)
        .where(
            AnalysisRun.dataset_id == run.dataset_id,
            AnalysisRun.id != run.id,
            AnalysisRun.status.in_(_FINISHED),
        )
        .order_by(AnalysisRun.created_at.desc())
        .limit(1)
    )
    candidates = detect_alerts(result, _result(previous_row))
    if not candidates:
        return []
    now = utcnow()  # one timestamp per batch: the inbox orders by time, then severity
    rows = [
        {
            "id": uuid.uuid4(),
            "workspace_id": run.workspace_id,
            "dataset_id": run.dataset_id,
            "run_id": run.id,
            "kind": c.kind,
            "severity": c.severity,
            "title": c.title[:200],
            "body": c.body,
            "metric": c.metric,
            "details": c.details,
            "fingerprint": c.fingerprint[:300],
            "created_at": now,
        }
        for c in candidates
    ]
    inserted = await session.execute(
        insert(Alert)
        .values(rows)
        .on_conflict_do_nothing(constraint="uq_alerts_dataset_fingerprint")
        .returning(Alert.id)
    )
    ids = list(inserted.scalars())
    await session.commit()
    return ids


async def _raise_system_alert(
    session: AsyncSession, schedule: AnalysisSchedule, title: str, body: str, fingerprint: str
) -> None:
    await session.execute(
        insert(Alert)
        .values(
            id=uuid.uuid4(),
            workspace_id=schedule.workspace_id,
            dataset_id=schedule.dataset_id,
            kind="system",
            severity="info",
            title=title,
            body=body,
            details={},
            fingerprint=fingerprint,
            created_at=utcnow(),
        )
        .on_conflict_do_nothing(constraint="uq_alerts_dataset_fingerprint")
    )


async def run_due_schedules(services: Services, now: datetime | None = None) -> int:
    """Start an analysis for every schedule that is due. Returns how many runs were queued."""
    now = now or utcnow()
    async with services.sessions() as session:
        due = list(
            await session.scalars(
                select(AnalysisSchedule)
                .where(AnalysisSchedule.next_run_at <= now)
                .order_by(AnalysisSchedule.next_run_at)
                .limit(SCHEDULE_BATCH)
            )
        )
        # Claim them first, so a slow batch is never picked up twice by the next tick.
        for schedule in due:
            schedule.next_run_at = now + FREQUENCIES.get(schedule.frequency, FREQUENCIES["weekly"])
            schedule.last_run_at = now
        await session.commit()

    queued = 0
    for schedule in due:
        async with services.sessions() as session:
            await set_tenant(session, schedule.workspace_id)
            if await _start_scheduled_run(session, services, schedule, now):
                queued += 1
    return queued


async def _start_scheduled_run(
    session: AsyncSession, services: Services, schedule: AnalysisSchedule, now: datetime
) -> bool:
    dataset = await session.get(Dataset, schedule.dataset_id)
    version = await session.scalar(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == schedule.dataset_id)
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    )
    if dataset is None or version is None or version.status != DatasetStatus.READY:
        log.info("schedule.skipped_not_ready", dataset_id=str(schedule.dataset_id))
        return False
    budget = await session.scalar(
        select(Workspace.ai_monthly_budget_usd).where(Workspace.id == schedule.workspace_id)
    )
    if budget is not None and await month_spend(session, schedule.workspace_id, now) >= budget:
        await _raise_system_alert(
            session,
            schedule,
            title=f"Scheduled analysis of {dataset.name} skipped",
            body="This month's AI budget is used up. Raise it on the AI usage page to resume scheduled runs.",
            fingerprint=f"budget-skip:{now:%Y-%m}",
        )
        await session.commit()
        return False
    run = AnalysisRun(
        workspace_id=schedule.workspace_id,
        dataset_id=schedule.dataset_id,
        dataset_version_id=version.id,
        params={"targets": {}, "sensitivity": "medium", "scheduled": True},
        created_by=schedule.created_by,
    )
    session.add(run)
    await session.commit()
    await services.queue.enqueue("run_analysis", workspace_id=str(schedule.workspace_id), run_id=str(run.id))
    log.info("schedule.queued", dataset_id=str(schedule.dataset_id), run_id=str(run.id))
    return True
