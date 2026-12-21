"""Run progress events: persisted (for replay) then published (for live SSE)."""

from __future__ import annotations

import json
import uuid
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import RunEvent

# The stream closes on these; "review_required" pauses the run until a reviewer acts.
TERMINAL_EVENTS = frozenset({"completed", "failed", "review_required"})


def channel(run_id: uuid.UUID) -> str:
    return f"cortexbi:run:{run_id}"


def serialize(event: RunEvent) -> dict[str, Any]:
    return {
        "seq": event.seq,
        "type": event.type,
        "message": event.message,
        "data": event.data,
        "at": event.created_at.isoformat(),
    }


async def emit(
    session: AsyncSession,
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    type: str,
    message: str,
    data: dict[str, Any] | None = None,
) -> RunEvent:
    """Commit the event first, then publish: a subscriber can never see an event
    that a later replay would not also return."""
    last = await session.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run_id))
    event = RunEvent(
        workspace_id=workspace_id,
        run_id=run_id,
        seq=(last or 0) + 1,
        type=type,
        message=message,
        data=data or {},
    )
    session.add(event)
    await session.commit()
    await redis.publish(channel(run_id), json.dumps(serialize(event)))
    return event
