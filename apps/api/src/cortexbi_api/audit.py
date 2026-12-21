"""Append-only audit trail (the app role has no UPDATE/DELETE on audit_log)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditLog


def record(
    session: AsyncSession,
    action: str,
    *,
    actor_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    ip: str | None = None,
    **details: Any,
) -> None:
    session.add(
        AuditLog(
            action=action,
            actor_id=actor_id,
            workspace_id=workspace_id,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            ip=ip,
            details=details,
        )
    )
