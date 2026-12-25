"""Notification channels: where a workspace's alerts are sent (Slack, email to members, signed webhooks)."""

from __future__ import annotations

import uuid

import httpx
from fastapi import APIRouter, Request, Response, status
from sqlalchemy import func, select

from .. import audit
from ..crypto import SecretUnreadableError, encrypt, hint
from ..db import utcnow
from ..deps import AdminCtx, ServicesDep, ViewerCtx, client_ip
from ..errors import AppError, Conflict, NotFound
from ..models import NotificationChannel, Workspace
from ..notify import (
    DeliveryError,
    InvalidWebhookError,
    check_slack_url,
    check_webhook_url,
    deliver,
    member_recipients,
    new_signing_secret,
)
from ..ratelimit import enforce
from ..schemas import ChannelIn, ChannelOptions, ChannelOut, ChannelTestOut, ChannelUpdate
from ..settings import Settings

MAX_CHANNELS = 5
TESTS_PER_MINUTE = 10

router = APIRouter(prefix="/workspaces/{workspace_id}/notifications", tags=["notifications"])


class InvalidWebhookProblem(AppError):  # noqa: N818 - a problem document, named like the others
    status, code, title = 422, "invalid_webhook", "Invalid webhook URL"


class InvalidRecipientsProblem(AppError):  # noqa: N818 - a problem document, named like the others
    status, code, title = 422, "invalid_recipients", "Invalid recipients"


def _url(kind: str, url: str, settings: Settings) -> str:
    try:
        if kind == "slack":
            return check_slack_url(url)
        return check_webhook_url(url, allow_http=settings.connector_allow_http)
    except InvalidWebhookError as error:
        raise InvalidWebhookProblem(str(error)) from error


def _set_url(channel: NotificationChannel, url: str, settings: Settings) -> None:
    channel.secret, channel.secret_hint = encrypt(settings, url), hint(url)
    if channel.kind == "webhook":
        channel.config = {**channel.config, "host": httpx.URL(url).host}


async def _recipients(ctx: AdminCtx, wanted: list[str] | None) -> list[str]:
    """Email goes only to members, so a channel can't be used to mail anyone else."""
    if not wanted:
        raise InvalidRecipientsProblem("Choose at least one member to email")
    members = await member_recipients(ctx.session, ctx.workspace_id, wanted)
    outsiders = sorted(set(wanted) - set(members))
    if outsiders:
        raise InvalidRecipientsProblem(
            f"Alert emails go only to members of this workspace. Not members: {', '.join(outsiders)}"
        )
    return members


def _out(channel: NotificationChannel, *, signing_secret: str | None = None) -> ChannelOut:
    return ChannelOut(
        id=channel.id,
        kind=channel.kind,
        name=channel.name,
        secret_hint=channel.secret_hint,
        host=channel.config.get("host"),
        recipients=list(channel.config.get("recipients", [])),
        min_severity=channel.min_severity,
        mode=channel.mode,
        enabled=channel.enabled,
        last_delivered_at=channel.last_delivered_at,
        last_error=channel.last_error,
        last_error_at=channel.last_error_at,
        created_at=channel.created_at,
        signing_secret=signing_secret,
    )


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
    return [_out(c) for c in rows]


@router.get("/options")
async def channel_options(ctx: ViewerCtx, services: ServicesDep) -> ChannelOptions:
    return ChannelOptions(email=services.mailer.configured)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_channel(
    body: ChannelIn, request: Request, ctx: AdminCtx, services: ServicesDep
) -> ChannelOut:
    count = await ctx.session.scalar(
        select(func.count()).where(NotificationChannel.workspace_id == ctx.workspace_id)
    )
    if (count or 0) >= MAX_CHANNELS:
        raise Conflict(f"A workspace can have at most {MAX_CHANNELS} notification channels")
    channel = NotificationChannel(
        workspace_id=ctx.workspace_id,
        kind=body.kind,
        name=body.name.strip(),
        secret_hint="",
        config={},
        min_severity=body.min_severity,
        mode=body.mode,
        created_by=ctx.user.id,
    )
    signing_secret = None
    if body.kind == "email":
        channel.config = {"recipients": await _recipients(ctx, body.recipients)}
    else:
        if body.webhook_url is None:
            raise InvalidWebhookProblem("Enter the address alerts should be sent to")
        _set_url(
            channel,
            _url(body.kind, body.webhook_url.get_secret_value(), services.settings),
            services.settings,
        )
        if body.kind == "webhook":
            signing_secret = new_signing_secret()
            channel.signing_secret = encrypt(services.settings, signing_secret)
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
    return _out(channel, signing_secret=signing_secret)


@router.patch("/{channel_id}")
async def update_channel(
    channel_id: uuid.UUID, body: ChannelUpdate, request: Request, ctx: AdminCtx, services: ServicesDep
) -> ChannelOut:
    channel = await _channel(ctx, channel_id)
    if body.webhook_url is not None and channel.kind != "email":
        _set_url(
            channel,
            _url(channel.kind, body.webhook_url.get_secret_value(), services.settings),
            services.settings,
        )
        channel.last_error = channel.last_error_at = None
    if body.recipients is not None and channel.kind == "email":
        channel.config = {**channel.config, "recipients": await _recipients(ctx, body.recipients)}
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
    return _out(channel)


@router.post("/{channel_id}/rotate-secret")
async def rotate_secret(
    channel_id: uuid.UUID, request: Request, ctx: AdminCtx, services: ServicesDep
) -> ChannelOut:
    """A new signing secret for a webhook, shown once; the old one stops working at once."""
    channel = await _channel(ctx, channel_id)
    if channel.kind != "webhook":
        raise Conflict("Only webhook channels have a signing secret")
    signing_secret = new_signing_secret()
    channel.signing_secret = encrypt(services.settings, signing_secret)
    audit.record(
        ctx.session,
        "notifications.secret_rotated",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="notification_channel",
        target_id=channel.id,
        ip=client_ip(request),
    )
    await ctx.session.commit()
    return _out(channel, signing_secret=signing_secret)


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
    """Send a 'connected' message now, so the person setting it up sees it arrive."""
    await enforce(services.redis, f"notify-test:{ctx.workspace_id}", limit=TESTS_PER_MINUTE)
    channel = await _channel(ctx, channel_id)
    workspace = await ctx.session.get(Workspace, ctx.workspace_id)
    try:
        await deliver(ctx.session, services, channel, workspace.name if workspace else "", None)
    except (DeliveryError, SecretUnreadableError, InvalidWebhookError) as error:
        channel.last_error, channel.last_error_at = str(error)[:300], utcnow()
        await ctx.session.commit()
        return ChannelTestOut(ok=False, error=str(error))
    channel.last_delivered_at, channel.last_error, channel.last_error_at = utcnow(), None, None
    await ctx.session.commit()
    return ChannelTestOut(ok=True)
