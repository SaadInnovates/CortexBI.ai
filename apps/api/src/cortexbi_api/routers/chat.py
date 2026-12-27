"""Ask CortexBI: conversations over a dataset, answered by the chat agent and streamed over SSE.

``POST .../conversations/{id}/messages`` returns ``text/event-stream`` with
events ``text`` (answer deltas), ``sql`` / ``result`` (each query and its
rows), ``chart`` (typed chart specs), ``tool_error``, ``error`` and finally
``done`` (stored message id and token/cost usage).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from cortexbi_core.agents.chat import Answerer, ChatAgent, facts_from_result
from cortexbi_core.agents.llm import Turn, turn_from_json, turn_to_json
from cortexbi_core.agents.team import SPECIALISTS, TeamAgent
from cortexbi_core.analytics.models import SemanticModel

from .. import audit
from ..ai_usage import ensure_within_budget
from ..db import set_tenant, utcnow
from ..deps import EditorCtx, ServicesDep, ViewerCtx, WorkspaceContext, client_ip
from ..errors import Conflict, NotFound, ServiceUnavailable
from ..models import AnalysisRun, ChatMessage, Conversation, DatasetStatus, RunStatus
from ..ratelimit import enforce
from ..schemas import AskIn, ChatMessageOut, ConversationDetail, ConversationIn, ConversationOut
from ..services import Services
from .datasets import _get_dataset, latest_version

router = APIRouter(prefix="/workspaces/{workspace_id}/conversations", tags=["chat"])
# A quiet stream (a slow model, a fallback provider retrying) gets a comment line this often, so
# proxies with an idle timeout (Next.js rewrites: 30 s) don't cut the answer off.
HEARTBEAT_SECONDS = 15.0


async def _get_conversation(ctx: WorkspaceContext, conversation_id: uuid.UUID) -> Conversation:
    conversation = await ctx.session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.workspace_id == ctx.workspace_id
        )
    )
    if conversation is None:
        raise NotFound("Conversation not found")
    return conversation


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_conversation(body: ConversationIn, request: Request, ctx: EditorCtx) -> ConversationOut:
    dataset = await _get_dataset(ctx, body.dataset_id)
    conversation = Conversation(
        workspace_id=ctx.workspace_id,
        dataset_id=dataset.id,
        title=body.title or f"{DEFAULT_TITLE}{dataset.name}",
        created_by=ctx.user.id,
    )
    ctx.session.add(conversation)
    audit.record(
        ctx.session,
        "conversation.created",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dataset",
        target_id=dataset.id,
        ip=client_ip(request),
    )
    await ctx.session.commit()
    return ConversationOut.model_validate(conversation)


@router.get("")
async def list_conversations(ctx: ViewerCtx, dataset_id: uuid.UUID | None = None) -> list[ConversationOut]:
    query = select(Conversation).where(Conversation.workspace_id == ctx.workspace_id)
    if dataset_id is not None:
        query = query.where(Conversation.dataset_id == dataset_id)
    rows = await ctx.session.scalars(query.order_by(Conversation.updated_at.desc()).limit(100))
    return [ConversationOut.model_validate(r) for r in rows]


@router.get("/{conversation_id}")
async def get_conversation(conversation_id: uuid.UUID, ctx: ViewerCtx) -> ConversationDetail:
    conversation = await _get_conversation(ctx, conversation_id)
    messages = await ctx.session.scalars(
        select(ChatMessage).where(ChatMessage.conversation_id == conversation.id).order_by(ChatMessage.seq)
    )
    return ConversationDetail(
        **ConversationOut.model_validate(conversation).model_dump(),
        messages=[ChatMessageOut.model_validate(m) for m in messages],
    )


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(conversation_id: uuid.UUID, ctx: EditorCtx) -> None:
    conversation = await _get_conversation(ctx, conversation_id)
    await ctx.session.delete(conversation)
    await ctx.session.commit()


ACTIVITY_EVENTS = frozenset({"agent", "result", "chart", "tool_error"})


TITLE_LENGTH = 80
DEFAULT_TITLE = "Questions about "  # replaced by the first question unless a title was given


def title_from(question: str) -> str:
    """A conversation is named after its first question, cut at a word boundary."""
    text = " ".join(question.split())
    if len(text) <= TITLE_LENGTH:
        return text
    cut = text[: TITLE_LENGTH - 1].rsplit(" ", 1)[0]
    return cut.rstrip(",.;:") + "\u2026"


def activity_log(
    events: list[tuple[str, dict[str, Any]]], queries: list[Any], charts: list[Any]
) -> list[dict[str, Any]]:
    """The answer's steps in the order they streamed; queries and charts by index, not copied.

    Team specialists' artifacts are merged as each one finishes, so stream order and storage
    order differ. The streamed payload is the stored object itself, so identity finds the index.
    """
    query_at = {id(q): i for i, q in enumerate(queries)}
    chart_at = {id(c): i for i, c in enumerate(charts)}
    log: list[dict[str, Any]] = []
    for kind, payload in events:
        if kind == "agent":
            log.append(
                {"kind": "agent", **{k: payload[k] for k in ("agent", "status", "task") if k in payload}}
            )
        elif kind == "tool_error":
            log.append(
                {
                    "kind": "tool_error",
                    "message": str(payload.get("message", "")),
                    "agent": payload.get("agent"),
                }
            )
        elif kind == "result" and id(payload) in query_at:
            log.append({"kind": "query", "index": query_at[id(payload)]})
        elif kind == "chart" and id(payload) in chart_at:
            log.append({"kind": "chart", "index": chart_at[id(payload)]})
    return log


def _sse(kind: str, payload: dict[str, Any]) -> str:
    return f"event: {kind}\ndata: {json.dumps(payload, default=str)}\n\n"


@router.post("/{conversation_id}/messages", response_class=StreamingResponse)
async def ask(
    conversation_id: uuid.UUID, body: AskIn, ctx: EditorCtx, services: ServicesDep
) -> StreamingResponse:
    if services.llm is None:
        raise ServiceUnavailable("AI features are not configured (set LLM_PROVIDER and credentials)")
    await enforce(services.redis, f"chat:{ctx.user.id}", limit=services.settings.chat_rate_limit_per_minute)
    await ensure_within_budget(ctx.session, ctx.workspace_id)
    conversation = await _get_conversation(ctx, conversation_id)
    version = await latest_version(ctx, conversation.dataset_id)
    if version is None or version.status != DatasetStatus.READY or version.parquet_key is None:
        raise Conflict("The dataset is not ready yet")

    exchanges = await ctx.session.scalar(
        select(func.count()).where(
            ChatMessage.conversation_id == conversation.id, ChatMessage.role == "assistant"
        )
    )
    if (exchanges or 0) >= services.settings.chat_max_exchanges:
        # History is replayed verbatim (never trimmed, which would invalidate cached reasoning), so cap it.
        raise Conflict("This conversation is full; start a new one")

    # Everything the agent needs is loaded now, while the request is authorised and scoped.
    history_rows = await ctx.session.scalars(
        select(ChatMessage.turns)
        .where(ChatMessage.conversation_id == conversation.id, ChatMessage.role == "assistant")
        .order_by(ChatMessage.seq)
    )
    history = [turn_from_json(t) for turns in history_rows for t in turns]
    latest_run = await ctx.session.scalar(
        select(AnalysisRun.result)
        .where(AnalysisRun.dataset_id == conversation.dataset_id, AnalysisRun.status == RunStatus.SUCCEEDED)
        .order_by(AnalysisRun.created_at.desc())
        .limit(1)
    )
    sandbox = await services.sandboxes.get(services.storage, version.id, version.parquet_key)
    context: dict[str, Any] = {
        "sandbox": sandbox,
        "facts": facts_from_result(latest_run),
        "semantic_model": SemanticModel.model_validate(version.semantic_model)
        if version.semantic_model
        else None,
        "row_count": version.row_count,
    }
    agent: Answerer
    models: list[str]
    if services.settings.chat_mode == "team":
        lead = services.llm_for("lead") or services.llm
        specialists = {s.name: p for s in SPECIALISTS if (p := services.llm_for(s.name)) is not None}
        team = TeamAgent(provider=lead, providers=specialists, **context)
        agent, models = team, team.models
    else:
        agent, models = ChatAgent(provider=services.llm, **context), [services.llm.model]
    return StreamingResponse(
        _answer_stream(
            services=services,
            models=models,
            workspace_id=ctx.workspace_id,
            conversation_id=conversation.id,
            agent=agent,
            history=history,
            question=body.question,
        ),
        media_type="text/event-stream",
        # no-transform stops proxies (and Next.js's gzip) from buffering the stream until it ends.
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


async def _answer_stream(
    *,
    services: Services,
    models: list[str],
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    agent: Answerer,
    history: list[Turn],
    question: str,
) -> AsyncIterator[str]:
    """Runs after the request handler returns, so it uses its own tenant-scoped session."""
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
    events: list[tuple[str, dict[str, Any]]] = []  # what happened, in order, for replaying saved answers

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        if kind in ACTIVITY_EVENTS:
            events.append((kind, payload))
        await queue.put((kind, payload))

    async def run() -> Any:
        try:
            return await agent.answer(history, question, emit)
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
            except TimeoutError:
                yield ": keep-alive\n\n"  # comment line; the client's parser skips it
                continue
            if item is None:
                break
            yield _sse(*item)
        outcome = await task
    except asyncio.CancelledError:
        task.cancel()  # client went away: stop spending tokens
        with contextlib.suppress(asyncio.CancelledError):
            await task
        raise

    async with services.sessions() as session:
        await set_tenant(session, workspace_id)
        last = await session.scalar(
            select(func.max(ChatMessage.seq)).where(ChatMessage.conversation_id == conversation_id)
        )
        seq = (last or 0) + 1
        usage = {**outcome.usage.as_dict(), "model": ", ".join(models), "trace": list(outcome.trace)}
        session.add(
            ChatMessage(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                seq=seq,
                role="user",
                content=question,
            )
        )
        reply = ChatMessage(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            seq=seq + 1,
            role="assistant",
            content=outcome.answer,
            artifacts={
                "queries": outcome.artifacts.queries,
                "charts": outcome.artifacts.charts,
                "activity": activity_log(events, outcome.artifacts.queries, outcome.artifacts.charts),
            },
            turns=[] if outcome.stopped_early else [turn_to_json(t) for t in outcome.new_turns],
            usage=usage,
        )
        session.add(reply)
        conversation = await session.get(Conversation, conversation_id)
        if conversation is not None:
            conversation.updated_at = utcnow()
            if seq == 1 and conversation.title.startswith(DEFAULT_TITLE):
                conversation.title = title_from(question)
        await session.commit()
        yield _sse("done", {"message_id": reply.id, "usage": usage, "stopped_early": outcome.stopped_early})
