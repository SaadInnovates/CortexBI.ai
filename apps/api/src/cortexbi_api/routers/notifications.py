"""Notification channels: where a workspace's alerts are sent (Slack incoming webhooks)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import func, select

from .. import audit
from ..crypto import SecretUnreadableError, decrypt, encrypt, hint
from ..deps import AdminCtx, ServicesDep, ViewerCtx, client_ip
from ..errors import AppError, Conflict, NotFound
from ..models import NotificationChannel, Workspace
from ..notify import DeliveryError, InvalidWebhookError, check_slack_url, connected_message, post_slack
from ..ratelimit import enforce
from ..schemas import ChannelIn, ChannelOut, ChannelTestOut, ChannelUpdate

MAX_CHANNELS = 5
TESTS_PER_MINUTE = 10

router = APIRouter(prefix="/workspaces/{workspace_id}/notifications", tags=["notifications"])


class InvalidWebhookProblem(AppError):  # noqa: N818 - a problem document, named like the others
    status, code, title = 422, "invalid_webhook", "Invalid webhook URL"


def _webhook(url: str) -> str:
    try:
        return check_slack_url(url)
    except InvalidWebhookError as error:
        raise InvalidWebhookProblem(str(error)) from error


async def _channel(ctx: ViewerCtx, channel_id: uuid.UUID) -> NotificationChannel:
    channel = await ctx.session.scalar(
        select(NotificationChannel).where(
            NotificationChannel.id == channel_id, NotificationChannel.workspace_id == ctx.workspace_id
        )
    )
    if channel is None:
        raise NotFound("Notification channel not found")
    return channel


@router.get("")
async def list_channels(ctx: ViewerCtx) -> list[ChannelOut]:
    rows = await ctx.session.scalars(
        select(NotificationChannel)
        .where(NotificationChannel.workspace_id == ctx.workspace_id)
        .order_by(NotificationChannel.created_at)
    )
    return [ChannelOut.model_validate(c) for c in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_channel(
    body: ChannelIn, request: Request, ctx: AdminCtx, services: ServicesDep
) -> ChannelOut:
    url = _webhook(body.webhook_url.get_secret_value())
    count = await ctx.session.scalar(
        select(func.count()).where(NotificationChannel.workspace_id == ctx.workspace_id)
    )
    if (count or 0) >= MAX_CHANNELS:
        raise Conflict(f"A workspace can have at most {MAX_CHANNELS} notification channels")
    channel = NotificationChannel(
        workspace_id=ctx.workspace_id,
        kind=body.kind,
        name=body.name.strip(),
        secret=encrypt(services.settings, url),
        secret_hint=hint(url),
        min_severity=body.min_severity,
        mode=body.mode,
        created_by=ctx.user.id,
    )
    ctx.session.add(channel)
    await ctx.session.flush()
    audit.record(
        ctx.session,
        "notifications.channel_created",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="notification_channel",
        target_id=channel.id,
        ip=client_ip(request),
        kind=body.kind,
    )
    await ctx.session.commit()
    return ChannelOut.model_validate(channel)


@router.patch("/{channel_id}")
async def update_channel(
    channel_id: uuid.UUID, body: ChannelUpdate, request: Request, ctx: AdminCtx, services: ServicesDep
) -> ChannelOut:
    channel = await _channel(ctx, channel_id)
    if body.webhook_url is not None:
        url = _webhook(body.webhook_url.get_secret_value())
        channel.secret, channel.secret_hint = encrypt(services.settings, url), hint(url)
        channel.last_error = channel.last_error_at = None
    if body.name is not None:
        channel.name = body.name.strip()
    if body.min_severity is not None:
        channel.min_severity = body.min_severity
    if body.mode is not None and body.mode != channel.mode:
        channel.mode = body.mode
        channel.digest_through = None  # a new digest starts from when the channel was created
    if body.enabled is not None:
        channel.enabled = body.enabled
    audit.record(
        ctx.session,
        "notifications.channel_updated",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="notification_channel",
        target_id=channel.id,
        ip=client_ip(request),
        fields=sorted(body.model_fields_set),
    )
    await ctx.session.commit()
    return ChannelOut.model_validate(channel)


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel(channel_id: uuid.UUID, request: Request, ctx: AdminCtx) -> Response:
    channel = await _channel(ctx, channel_id)
    await ctx.session.delete(channel)
    audit.record(
        ctx.session,
        "notifications.channel_deleted",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="notification_channel",
        target_id=channel_id,
        ip=client_ip(request),
    )
    await ctx.session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{channel_id}/test")
async def test_channel(channel_id: uuid.UUID, ctx: AdminCtx, services: ServicesDep) -> ChannelTestOut:
    """Post a 'connected' message now, so the person setting it up sees it arrive."""
    await enforce(services.redis, f"notify-test:{ctx.workspace_id}", limit=TESTS_PER_MINUTE)
    channel = await _channel(ctx, channel_id)
    workspace = await ctx.session.get(Workspace, ctx.workspace_id)
    try:
        url = decrypt(services.settings, channel.secret)
        await post_slack(services, url, connected_message(workspace.name if workspace else ""))
    except (DeliveryError, SecretUnreadableError, InvalidWebhookError) as error:
        channel.last_error = str(error)[:300]
        await ctx.session.commit()
        return ChannelTestOut(ok=False, error=str(error))
    channel.last_error = channel.last_error_at = None
    await ctx.session.commit()
    return ChannelTestOut(ok=True)
