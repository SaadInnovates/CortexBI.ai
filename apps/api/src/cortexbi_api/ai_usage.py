"""AI spend per workspace: month-to-date total, the budget check and the usage report.

Every chat answer stores its usage (and a per-call trace) on the assistant
message; every analysis run stores the summary's usage on the run; other AI work
(column-role suggestions) is an ``ai_calls`` row. The report reads all three for a
window. Rows written before traces existed still count: their totals become one
synthetic trace entry.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cortexbi_core.agents.trace import summarize

from .db import utcnow
from .errors import BudgetExceeded
from .models import AiCall, AnalysisRun, ChatMessage, Workspace

MAX_DAYS = 90


def month_start(now: datetime) -> datetime:
    return datetime(now.year, now.month, 1, tzinfo=UTC)


async def month_spend(session: AsyncSession, workspace_id: uuid.UUID, now: datetime | None = None) -> float:
    start = month_start(now or utcnow())
    chat = await session.scalar(
        select(func.coalesce(func.sum(ChatMessage.usage["cost_usd"].as_float()), 0.0)).where(
            ChatMessage.workspace_id == workspace_id, ChatMessage.created_at >= start
        )
    )
    runs = await session.scalar(
        select(func.coalesce(func.sum(AnalysisRun.llm_usage["cost_usd"].as_float()), 0.0)).where(
            AnalysisRun.workspace_id == workspace_id, AnalysisRun.created_at >= start
        )
    )
    other = await session.scalar(
        select(func.coalesce(func.sum(AiCall.usage["cost_usd"].as_float()), 0.0)).where(
            AiCall.workspace_id == workspace_id, AiCall.created_at >= start
        )
    )
    return round(float(chat or 0.0) + float(runs or 0.0) + float(other or 0.0), 6)


async def ensure_within_budget(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Refuse new AI work once this month's spend has reached the workspace's limit."""
    row = (
        await session.execute(
            select(Workspace.ai_monthly_budget_usd, Workspace.demo_expires_at).where(
                Workspace.id == workspace_id
            )
        )
    ).one_or_none()
    budget = row.ai_monthly_budget_usd if row else None
    if budget is None:
        return
    spent = await month_spend(session, workspace_id)
    if spent >= budget and row is not None and row.demo_expires_at is not None:
        raise BudgetExceeded(
            "The demo's AI allowance is used up. Create a free account to keep asking questions "
            "and running analyses.",
            spent_usd=spent,
            budget_usd=budget,
        )
    if spent >= budget:
        raise BudgetExceeded(
            f"This workspace has used ${spent:.2f} of its ${budget:.2f} monthly AI budget. "
            "An admin can raise the limit on the AI usage page.",
            spent_usd=spent,
            budget_usd=budget,
        )


def _entries(usage: dict[str, Any], default_agent: str) -> list[dict[str, Any]]:
    trace = usage.get("trace")
    if isinstance(trace, list) and trace:
        return [e for e in trace if isinstance(e, dict)]
    if not usage.get("calls"):
        return []
    return [
        {
            "agent": default_agent,
            "model": usage.get("model") or "unknown",
            "input_tokens": int(usage.get("input_tokens", 0)) + int(usage.get("cache_read_tokens", 0)),
            "output_tokens": int(usage.get("output_tokens", 0)),
            "cost_usd": float(usage.get("cost_usd", 0.0)),
            "duration_ms": 0,
        }
    ]


async def usage_report(session: AsyncSession, workspace_id: uuid.UUID, days: int) -> dict[str, Any]:
    now = utcnow()
    days = max(1, min(days, MAX_DAYS))
    first_day = (now - timedelta(days=days - 1)).date()
    since = datetime.combine(first_day, datetime.min.time(), tzinfo=UTC)

    chat_rows = (
        await session.execute(
            select(ChatMessage.created_at, ChatMessage.usage).where(
                ChatMessage.workspace_id == workspace_id,
                ChatMessage.role == "assistant",
                ChatMessage.created_at >= since,
            )
        )
    ).all()
    run_rows = (
        await session.execute(
            select(AnalysisRun.created_at, AnalysisRun.llm_usage).where(
                AnalysisRun.workspace_id == workspace_id, AnalysisRun.created_at >= since
            )
        )
    ).all()

    other_rows = (
        await session.execute(
            select(AiCall.created_at, AiCall.usage, AiCall.purpose).where(
                AiCall.workspace_id == workspace_id, AiCall.created_at >= since
            )
        )
    ).all()

    daily: dict[date, dict[str, Any]] = {
        first_day + timedelta(days=i): {"chat_cost_usd": 0.0, "analysis_cost_usd": 0.0, "other_cost_usd": 0.0}
        for i in range(days)
    }
    entries: list[dict[str, Any]] = []
    totals = {"cost_usd": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0, "answers": 0, "analyses": 0}

    def add(created: datetime, usage: dict[str, Any], kind: str, agent: str) -> None:
        cost = float(usage.get("cost_usd", 0.0) or 0.0)
        bucket = daily.get(created.astimezone(UTC).date())
        if bucket is not None:
            bucket[f"{kind}_cost_usd"] = round(bucket[f"{kind}_cost_usd"] + cost, 6)
        totals["cost_usd"] = round(totals["cost_usd"] + cost, 6)
        totals["calls"] += int(usage.get("calls", 0) or 0)
        totals["input_tokens"] += int(usage.get("input_tokens", 0) or 0) + int(
            usage.get("cache_read_tokens", 0) or 0
        )
        totals["output_tokens"] += int(usage.get("output_tokens", 0) or 0)
        entries.extend(_entries(usage, agent))

    for created, usage in chat_rows:
        totals["answers"] += 1
        add(created, usage or {}, "chat", "assistant")
    for created, usage in run_rows:
        if (usage or {}).get("calls"):
            totals["analyses"] += 1
        add(created, usage or {}, "analysis", "narrative")
    for created, usage, purpose in other_rows:
        add(created, usage or {}, "other", purpose)

    budget = await session.scalar(select(Workspace.ai_monthly_budget_usd).where(Workspace.id == workspace_id))
    month_to_date = await month_spend(session, workspace_id, now)
    return {
        "days": days,
        "since": since,
        "totals": totals,
        "month_to_date_usd": month_to_date,
        "budget_usd": budget,
        "budget_used_pct": round(100 * month_to_date / budget, 1) if budget else None,
        "daily": [{"date": day, **values} for day, values in sorted(daily.items())],
        "by_model": [{"name": r.pop("model"), **r} for r in summarize(entries, "model")],
        "by_agent": [{"name": r.pop("agent"), **r} for r in summarize(entries, "agent")],
    }
