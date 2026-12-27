"""Dashboards: charts, tables and notes pinned from chat answers, arranged and shared read-only.

A widget stores a snapshot of what it shows, so a dashboard (and its public link) renders
without the AI and without touching the dataset. Refreshing re-runs each widget's saved SQL
against the latest version of its dataset; no model is involved.
"""

from __future__ import annotations

import logging
import secrets
import uuid
from typing import Any

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import delete, func, select

from cortexbi_core.agents.toolkit import Toolkit

from .. import audit
from ..db import set_tenant, utcnow
from ..deps import AdminCtx, EditorCtx, ServicesDep, SessionDep, ViewerCtx, WorkspaceContext, client_ip
from ..errors import Conflict, NotFound
from ..models import (
    ChatMessage,
    Conversation,
    Dashboard,
    DashboardShare,
    DashboardWidget,
    DatasetStatus,
    Workspace,
)
from ..ratelimit import enforce
from ..schemas import (
    DashboardDetail,
    DashboardIn,
    DashboardOut,
    DashboardUpdate,
    LayoutIn,
    RefreshOut,
    SharedDashboardOut,
    ShareOut,
    WidgetIn,
    WidgetOut,
    WidgetUpdate,
)
from ..security import hash_refresh_token as sha256_hex
from .datasets import latest_version

log = logging.getLogger(__name__)

# What a saved chart keeps: the drawing, and for grouped charts how to pivot it again on refresh.
CHART_KEYS = ("kind", "title", "x", "y", "sql", "data", "series", "metric")
router = APIRouter(prefix="/workspaces/{workspace_id}/dashboards", tags=["dashboards"])
public = APIRouter(prefix="/shared", tags=["shared"])

MAX_WIDGETS = 40
TABLE_ROWS = 100  # a pinned table keeps at most this many rows
SHARE_VIEWS_PER_MINUTE = 60


async def _get(ctx: WorkspaceContext, dashboard_id: uuid.UUID) -> Dashboard:
    dashboard = await ctx.session.scalar(
        select(Dashboard).where(Dashboard.id == dashboard_id, Dashboard.workspace_id == ctx.workspace_id)
    )
    if dashboard is None:
        raise NotFound("Dashboard not found")
    return dashboard


async def _widgets(session: Any, dashboard_id: uuid.UUID) -> list[DashboardWidget]:
    rows = await session.scalars(
        select(DashboardWidget)
        .where(DashboardWidget.dashboard_id == dashboard_id)
        .order_by(DashboardWidget.position, DashboardWidget.created_at)
    )
    return list(rows)


async def _detail(ctx: WorkspaceContext, dashboard: Dashboard) -> DashboardDetail:
    widgets = await _widgets(ctx.session, dashboard.id)
    shared = await ctx.session.scalar(select(func.count()).where(DashboardShare.dashboard_id == dashboard.id))
    return DashboardDetail(
        **DashboardOut.model_validate(dashboard).model_dump(exclude={"widget_count", "shared"}),
        widget_count=len(widgets),
        shared=bool(shared),
        widgets=[WidgetOut.model_validate(w) for w in widgets],
    )


@router.get("")
async def list_dashboards(ctx: ViewerCtx) -> list[DashboardOut]:
    counts = (
        select(DashboardWidget.dashboard_id, func.count().label("n"))
        .where(DashboardWidget.workspace_id == ctx.workspace_id)
        .group_by(DashboardWidget.dashboard_id)
        .subquery()
    )
    rows = await ctx.session.execute(
        select(Dashboard, func.coalesce(counts.c.n, 0), DashboardShare.id.is_not(None))
        .outerjoin(counts, counts.c.dashboard_id == Dashboard.id)
        .outerjoin(DashboardShare, DashboardShare.dashboard_id == Dashboard.id)
        .where(Dashboard.workspace_id == ctx.workspace_id)
        .order_by(Dashboard.updated_at.desc())
        .limit(200)
    )
    return [
        DashboardOut(
            **DashboardOut.model_validate(d).model_dump(exclude={"widget_count", "shared"}),
            widget_count=n,
            shared=shared,
        )
        for d, n, shared in rows.all()
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_dashboard(body: DashboardIn, request: Request, ctx: EditorCtx) -> DashboardDetail:
    dashboard = Dashboard(
        workspace_id=ctx.workspace_id, name=body.name, description=body.description, created_by=ctx.user.id
    )
    ctx.session.add(dashboard)
    await ctx.session.flush()
    audit.record(
        ctx.session,
        "dashboard.created",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dashboard",
        target_id=dashboard.id,
        ip=client_ip(request),
    )
    await ctx.session.commit()
    return DashboardDetail(**DashboardOut.model_validate(dashboard).model_dump(), widgets=[])


@router.get("/{dashboard_id}")
async def get_dashboard(dashboard_id: uuid.UUID, ctx: ViewerCtx) -> DashboardDetail:
    return await _detail(ctx, await _get(ctx, dashboard_id))


@router.patch("/{dashboard_id}")
async def update_dashboard(dashboard_id: uuid.UUID, body: DashboardUpdate, ctx: EditorCtx) -> DashboardDetail:
    dashboard = await _get(ctx, dashboard_id)
    if body.name is not None:
        dashboard.name = body.name
    if "description" in body.model_fields_set:
        dashboard.description = body.description
    dashboard.updated_at = utcnow()
    await ctx.session.commit()
    return await _detail(ctx, dashboard)


@router.delete("/{dashboard_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dashboard(dashboard_id: uuid.UUID, request: Request, ctx: EditorCtx) -> None:
    dashboard = await _get(ctx, dashboard_id)
    await ctx.session.delete(dashboard)
    audit.record(
        ctx.session,
        "dashboard.deleted",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dashboard",
        target_id=dashboard_id,
        ip=client_ip(request),
    )
    await ctx.session.commit()


# ----------------------------------------------------------------------------- widgets


async def _snapshot(ctx: WorkspaceContext, body: WidgetIn) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
    """Returns (kind, title, spec, source) for a new widget."""
    if body.text is not None:
        return "note", body.title or "Note", {"text": body.text}, {}
    assert body.source is not None  # noqa: S101 - guaranteed by WidgetIn's validator
    source = body.source
    row = await ctx.session.execute(
        select(ChatMessage, Conversation.dataset_id)
        .join(Conversation, Conversation.id == ChatMessage.conversation_id)
        .where(
            ChatMessage.id == source.message_id,
            ChatMessage.workspace_id == ctx.workspace_id,
            ChatMessage.role == "assistant",
        )
    )
    found = row.first()
    if found is None:
        raise NotFound("That answer was not found")
    message, dataset_id = found
    items = (message.artifacts or {}).get("charts" if source.kind == "chart" else "queries") or []
    if source.index >= len(items):
        raise NotFound(f"That answer has no {source.kind} number {source.index + 1}")
    item = items[source.index]
    origin = {
        "dataset_id": str(dataset_id),
        "conversation_id": str(message.conversation_id),
        "message_id": message.id,
    }
    if source.kind == "chart":
        spec = {k: item[k] for k in CHART_KEYS if k in item}
        return "chart", body.title or str(item.get("title") or "Chart"), spec, origin
    spec = {
        "sql": item.get("sql"),
        "purpose": item.get("purpose"),
        "columns": item.get("columns", []),
        "rows": (item.get("rows") or [])[:TABLE_ROWS],
        "row_count": item.get("row_count", 0),
        "truncated": bool(item.get("truncated")) or len(item.get("rows") or []) > TABLE_ROWS,
    }
    title = body.title or str(item.get("purpose") or "Query result").capitalize()
    return "table", title[:200], spec, origin


@router.post("/{dashboard_id}/widgets", status_code=status.HTTP_201_CREATED)
async def add_widget(dashboard_id: uuid.UUID, body: WidgetIn, ctx: EditorCtx) -> WidgetOut:
    dashboard = await _get(ctx, dashboard_id)
    existing = await ctx.session.scalar(
        select(func.count()).where(DashboardWidget.dashboard_id == dashboard.id)
    )
    if (existing or 0) >= MAX_WIDGETS:
        raise Conflict(f"A dashboard holds up to {MAX_WIDGETS} widgets")
    kind, title, spec, source = await _snapshot(ctx, body)
    last = await ctx.session.scalar(
        select(func.max(DashboardWidget.position)).where(DashboardWidget.dashboard_id == dashboard.id)
    )
    widget = DashboardWidget(
        workspace_id=ctx.workspace_id,
        dashboard_id=dashboard.id,
        kind=kind,
        title=title,
        spec=spec,
        source=source,
        position=(last if last is not None else -1) + 1,
        size="full"
        if kind == "table" and body.size == "half" and len(spec.get("columns", [])) > 4
        else body.size,
        refreshed_at=utcnow() if kind != "note" else None,
    )
    ctx.session.add(widget)
    dashboard.updated_at = utcnow()
    await ctx.session.commit()
    return WidgetOut.model_validate(widget)


async def _get_widget(
    ctx: WorkspaceContext, dashboard_id: uuid.UUID, widget_id: uuid.UUID
) -> DashboardWidget:
    widget = await ctx.session.scalar(
        select(DashboardWidget).where(
            DashboardWidget.id == widget_id,
            DashboardWidget.dashboard_id == dashboard_id,
            DashboardWidget.workspace_id == ctx.workspace_id,
        )
    )
    if widget is None:
        raise NotFound("Widget not found")
    return widget


@router.patch("/{dashboard_id}/widgets/{widget_id}")
async def update_widget(
    dashboard_id: uuid.UUID, widget_id: uuid.UUID, body: WidgetUpdate, ctx: EditorCtx
) -> WidgetOut:
    widget = await _get_widget(ctx, dashboard_id, widget_id)
    if body.title is not None:
        widget.title = body.title
    if body.size is not None:
        widget.size = body.size
    if body.text is not None:
        if widget.kind != "note":
            raise Conflict("Only notes have editable text")
        widget.spec = {"text": body.text}
    await ctx.session.commit()
    return WidgetOut.model_validate(widget)


@router.delete("/{dashboard_id}/widgets/{widget_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_widget(dashboard_id: uuid.UUID, widget_id: uuid.UUID, ctx: EditorCtx) -> None:
    widget = await _get_widget(ctx, dashboard_id, widget_id)
    await ctx.session.delete(widget)
    await ctx.session.commit()


@router.put("/{dashboard_id}/layout")
async def set_layout(dashboard_id: uuid.UUID, body: LayoutIn, ctx: EditorCtx) -> DashboardDetail:
    dashboard = await _get(ctx, dashboard_id)
    widgets = {w.id: w for w in await _widgets(ctx.session, dashboard.id)}
    if set(body.widget_ids) != set(widgets) or len(body.widget_ids) != len(widgets):
        raise Conflict("The layout must list every widget on the dashboard exactly once")
    for position, widget_id in enumerate(body.widget_ids):
        widgets[widget_id].position = position
    dashboard.updated_at = utcnow()
    await ctx.session.commit()
    return await _detail(ctx, dashboard)


@router.post("/{dashboard_id}/refresh")
async def refresh_dashboard(dashboard_id: uuid.UUID, ctx: EditorCtx, services: ServicesDep) -> RefreshOut:
    """Re-run each chart's and table's SQL against the latest version of its dataset."""
    dashboard = await _get(ctx, dashboard_id)
    toolkits: dict[str, Toolkit | None] = {}
    refreshed, failed = 0, []
    for widget in await _widgets(ctx.session, dashboard.id):
        sql = widget.spec.get("sql")
        dataset_id = widget.source.get("dataset_id")
        if widget.kind == "note" or not sql or not dataset_id:
            continue
        if dataset_id not in toolkits:
            version = await latest_version(ctx, uuid.UUID(dataset_id))
            ready = version is not None and version.status == DatasetStatus.READY and version.parquet_key
            toolkits[dataset_id] = (
                Toolkit(await services.sandboxes.get(services.storage, version.id, version.parquet_key))
                if ready and version is not None and version.parquet_key
                else None
            )
        toolkit = toolkits[dataset_id]
        if toolkit is None:
            failed.append(widget.title)
            continue
        try:
            if widget.kind == "chart":
                spec = widget.spec
                series = spec.get("series") or ""
                y = [spec["metric"]] if series else spec["y"]
                fresh = toolkit.make_chart(
                    spec["kind"], spec["title"], sql, spec["x"], y, series=series, check_rows=False
                )
                widget.spec = {k: fresh[k] for k in CHART_KEYS if k in fresh}
            else:
                result = toolkit.run_sql(sql, widget.spec.get("purpose") or "", max_rows=TABLE_ROWS + 1)
                widget.spec = {
                    **widget.spec,
                    "columns": result["columns"],
                    "rows": result["rows"][:TABLE_ROWS],
                    "row_count": result["row_count"],
                    "truncated": bool(result["truncated"]) or len(result["rows"]) > TABLE_ROWS,
                }
        except Exception:
            log.warning("dashboard widget refresh failed", extra={"widget_id": str(widget.id)}, exc_info=True)
            failed.append(widget.title)
            continue
        widget.refreshed_at = utcnow()
        refreshed += 1
    dashboard.updated_at = utcnow()
    await ctx.session.commit()
    return RefreshOut(refreshed=refreshed, failed=failed)


# ----------------------------------------------------------------------------- sharing


@router.post("/{dashboard_id}/share", status_code=status.HTTP_201_CREATED)
async def share_dashboard(dashboard_id: uuid.UUID, request: Request, ctx: AdminCtx) -> ShareOut:
    """Create the public link, replacing any earlier one (whose URL stops working)."""
    dashboard = await _get(ctx, dashboard_id)
    await ctx.session.execute(delete(DashboardShare).where(DashboardShare.dashboard_id == dashboard.id))
    token = secrets.token_urlsafe(24)
    ctx.session.add(
        DashboardShare(
            token_hash=sha256_hex(token),
            dashboard_id=dashboard.id,
            workspace_id=ctx.workspace_id,
            created_by=ctx.user.id,
        )
    )
    audit.record(
        ctx.session,
        "dashboard.shared",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dashboard",
        target_id=dashboard.id,
        ip=client_ip(request),
    )
    await ctx.session.commit()
    return ShareOut(token=token, path=f"/share/{token}")


@router.delete("/{dashboard_id}/share", status_code=status.HTTP_204_NO_CONTENT)
async def unshare_dashboard(dashboard_id: uuid.UUID, request: Request, ctx: AdminCtx) -> None:
    dashboard = await _get(ctx, dashboard_id)
    await ctx.session.execute(delete(DashboardShare).where(DashboardShare.dashboard_id == dashboard.id))
    audit.record(
        ctx.session,
        "dashboard.unshared",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="dashboard",
        target_id=dashboard.id,
        ip=client_ip(request),
    )
    await ctx.session.commit()


@public.get("/{token}")
async def view_shared(
    token: str, request: Request, response: Response, session: SessionDep, services: ServicesDep
) -> SharedDashboardOut:
    """Anyone with the link can read the dashboard; nothing else in the workspace is reachable."""
    await enforce(services.redis, f"share:{client_ip(request)}", limit=SHARE_VIEWS_PER_MINUTE)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    if len(token) > 64:
        raise NotFound("This link doesn't work. It may have been turned off.")
    share = await session.scalar(select(DashboardShare).where(DashboardShare.token_hash == sha256_hex(token)))
    if share is None:
        raise NotFound("This link doesn't work. It may have been turned off.")
    await set_tenant(session, share.workspace_id)
    dashboard = await session.get(Dashboard, share.dashboard_id)
    workspace = await session.get(Workspace, share.workspace_id)
    if dashboard is None or workspace is None:
        raise NotFound("This link doesn't work. It may have been turned off.")
    widgets = await _widgets(session, dashboard.id)
    return SharedDashboardOut(
        name=dashboard.name,
        description=dashboard.description,
        workspace_name=workspace.name,
        updated_at=dashboard.updated_at,
        # Visitors see what the widgets show, not the SQL behind them or where they came from.
        widgets=[
            WidgetOut.model_validate(w).model_copy(
                update={"spec": {k: v for k, v in w.spec.items() if k != "sql"}}
            )
            for w in widgets
        ],
    )
