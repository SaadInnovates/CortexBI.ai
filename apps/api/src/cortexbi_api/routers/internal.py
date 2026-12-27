"""Routes for the hosting platform, not for people: Vercel Schedules start the timed jobs here.

Each call must carry ``Authorization: Bearer <CRON_SECRET>`` (Vercel sends it). The job is put
on the queue and the call returns at once; the job itself runs like any other.
"""

from __future__ import annotations

import hmac
from typing import Literal

from fastapi import APIRouter, Request, status

from ..deps import ServicesDep
from ..errors import NotFound, Unauthorized

router = APIRouter(prefix="/internal", tags=["internal"], include_in_schema=False)

ScheduledJob = Literal["scheduled_analyses", "clean_up_demos", "daily_digests"]


@router.post("/schedules/{job}", status_code=status.HTTP_202_ACCEPTED)
async def start_scheduled_job(job: ScheduledJob, request: Request, services: ServicesDep) -> dict[str, str]:
    secret = services.settings.cron_secret
    if secret is None or not secret.get_secret_value():
        raise NotFound("Not found")  # no schedules configured: the route doesn't exist
    sent = request.headers.get("Authorization", "")
    if not hmac.compare_digest(sent.encode(), f"Bearer {secret.get_secret_value()}".encode()):
        raise Unauthorized("Missing or wrong schedule secret")
    await services.queue.enqueue(job)
    return {"queued": job}
