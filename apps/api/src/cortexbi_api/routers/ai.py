"""AI usage and spend for a workspace."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ..ai_usage import MAX_DAYS, usage_report
from ..deps import ViewerCtx
from ..schemas import AiUsageOut

router = APIRouter(prefix="/workspaces/{workspace_id}/ai", tags=["ai"])


@router.get("/usage")
async def get_usage(ctx: ViewerCtx, days: Annotated[int, Query(ge=1, le=MAX_DAYS)] = 30) -> AiUsageOut:
    return AiUsageOut.model_validate(await usage_report(ctx.session, ctx.workspace_id, days))
