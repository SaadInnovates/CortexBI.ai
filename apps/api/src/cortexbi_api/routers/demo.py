"""The public demo: one call signs a visitor in to a fresh workspace with sample data."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, Response, status

from .. import audit, demo
from ..deps import ServicesDep, SessionDep, client_ip
from ..errors import NotFound, ServiceUnavailable
from ..ratelimit import enforce
from ..schemas import DemoOut
from .auth import _issue

router = APIRouter(prefix="/demo", tags=["demo"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def start_demo(
    request: Request, response: Response, session: SessionDep, services: ServicesDep
) -> DemoOut:
    """Create a temporary workspace with sample data and sign in to it. No account needed."""
    settings = services.settings
    if not settings.demo_enabled:
        raise NotFound("The demo isn't available on this server")
    ip = client_ip(request)
    await enforce(services.redis, f"demo:{ip}", limit=settings.demo_per_ip_per_hour, window_seconds=3600)
    if await demo.live_count(session) >= settings.demo_max_active:
        raise ServiceUnavailable("The demo is very busy right now. Try again in a little while.")
    user, workspace_id, expires_at = await demo.start(session, services)
    audit.record(session, "demo.started", actor_id=user.id, workspace_id=workspace_id, ip=ip)
    await _issue(services, session, user, response, uuid.uuid4())
    return DemoOut(workspace_id=workspace_id, expires_at=expires_at)
