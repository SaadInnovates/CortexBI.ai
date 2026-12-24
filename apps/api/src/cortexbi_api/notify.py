"""Sending alerts to Slack: instantly after an analysis, or as a daily digest.

Only Slack incoming-webhook URLs are accepted (``https://hooks.slack.com/services/...``), redirects are
never followed, and every request has a short timeout, so a stored URL can't be used to make the server
call anything else. Failures are retried a few times, then recorded on the channel for the settings page.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .crypto import SecretUnreadableError, decrypt
from .db import set_tenant, utcnow
from .models import Alert, Dataset, NotificationChannel, Workspace
from .services import Services
from .settings import Settings

log = structlog.get_logger("cortexbi.notify")

SLACK_HOST = "hooks.slack.com"
SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}
SEVERITY_COLOR = {"critical": "#f0717a", "warning": "#f2a93b", "info": "#43d3ee"}
SEVERITY_LABEL = {"critical": "Critical", "warning": "Warning", "info": "Info"}
MAX_ALERTS_PER_MESSAGE = 10
ATTEMPTS = 3
TIMEOUT_SECONDS = 10.0
MAX_RETRY_AFTER = 30.0
DIGEST_WINDOW = timedelta(days=1)
ERROR_LIMIT = 300

Sleep = Callable[[float], Awaitable[None]]


class InvalidWebhookError(ValueError):
    pass


class DeliveryError(RuntimeError):
    pass


def check_slack_url(url: str) -> str:
    """The URL, trimmed, if it is a Slack incoming webhook; otherwise InvalidWebhookError."""
    url = url.strip()
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.hostname != SLACK_HOST
        or parts.port not in (None, 443)
        or parts.username
        or parts.password
        or not parts.path.startswith("/services/")
        or len(parts.path.split("/")) < 5  # /services/T…/B…/secret
    ):
        raise InvalidWebhookError("Enter a Slack incoming webhook URL (https://hooks.slack.com/services/…)")
    return url


def _escape(text: str) -> str:
    """Slack mrkdwn treats &, < and > as control characters; alert text comes from data values."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@dataclass(frozen=True, slots=True)
class AlertView:
    id: uuid.UUID
    severity: str
    title: str
    body: str
    dataset_name: str
    run_id: uuid.UUID | None
    dataset_id: uuid.UUID


def _link(settings: Settings, workspace_id: uuid.UUID, alert: AlertView) -> str:
    base = f"{settings.web_url.rstrip('/')}/w/{workspace_id}"
    return f"{base}/runs/{alert.run_id}" if alert.run_id else f"{base}/datasets/{alert.dataset_id}"


def _attachment(settings: Settings, workspace_id: uuid.UUID, alert: AlertView) -> dict[str, Any]:
    return {
        "color": SEVERITY_COLOR.get(alert.severity, SEVERITY_COLOR["info"]),
        "blocks": [
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*{_escape(alert.title)}*\n{_escape(alert.body)}"},
            },
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"{SEVERITY_LABEL.get(alert.severity, alert.severity)} | "
                        f"{_escape(alert.dataset_name)} | "
                        f"<{_link(settings, workspace_id, alert)}|Open in CortexBI>",
                    }
                ],
            },
        ],
    }


def slack_message(
    settings: Settings,
    workspace_id: uuid.UUID,
    workspace_name: str,
    alerts: Sequence[AlertView],
    *,
    digest: bool = False,
) -> dict[str, Any]:
    """One message for one or more alerts (most severe first), capped so it stays readable."""
    ordered = sorted(alerts, key=lambda a: SEVERITY_RANK.get(a.severity, 3))
    shown, rest = ordered[:MAX_ALERTS_PER_MESSAGE], len(ordered) - MAX_ALERTS_PER_MESSAGE
    noun = "alert" if len(ordered) == 1 else "alerts"
    lead = (
        f"Daily digest for {workspace_name}: {len(ordered)} {noun}"
        if digest
        else f"{len(ordered)} new {noun} in {workspace_name}"
    )
    attachments = [_attachment(settings, workspace_id, a) for a in shown]
    if rest > 0:
        inbox = f"{settings.web_url.rstrip('/')}/w/{workspace_id}/alerts"
        attachments.append(
            {
                "blocks": [
                    {
                        "type": "context",
                        "elements": [
                            {"type": "mrkdwn", "text": f"…and {rest} more. <{inbox}|See all alerts>"}
                        ],
                    }
                ]
            }
        )
    return {
        "text": _escape(f"{lead}: {ordered[0].title}" if len(ordered) == 1 else lead),  # notification preview
        "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": f"*{_escape(lead)}*"}}],
        "attachments": attachments,
    }


def connected_message(workspace_name: str) -> dict[str, Any]:
    text = f"CortexBI is connected. Alerts from {workspace_name} will be posted here."
    return {
        "text": text,
        "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": f":white_check_mark: {_escape(text)}"}}
        ],
    }


async def post_slack(
    services: Services, url: str, payload: dict[str, Any], *, sleep: Sleep = asyncio.sleep
) -> None:
    """POST to a webhook, retrying rate limits and server errors; DeliveryError when it gives up."""
    url = check_slack_url(url)
    async with httpx.AsyncClient(
        transport=services.http_transport, timeout=TIMEOUT_SECONDS, follow_redirects=False
    ) as client:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                response = await client.post(url, json=payload)
            except httpx.HTTPError as error:
                problem = f"couldn't reach Slack ({type(error).__name__})"
                retry_in = float(2**attempt)
            else:
                if response.is_success:
                    return
                body = response.text[:100]
                problem = f"Slack answered {response.status_code}{f': {body}' if body else ''}"
                if response.status_code != 429 and response.status_code < 500:
                    raise DeliveryError(
                        problem
                    )  # 4xx: revoked webhook, archived channel; retrying won't help
                retry_in = min(float(response.headers.get("retry-after", 2**attempt)), MAX_RETRY_AFTER)
            if attempt == ATTEMPTS:
                raise DeliveryError(problem)
            log.warning("slack.retrying", attempt=attempt, problem=problem)
            await sleep(retry_in)


async def _views(session: AsyncSession, query: Any) -> list[AlertView]:
    rows = await session.execute(
        query.join(Dataset, Dataset.id == Alert.dataset_id).add_columns(Dataset.name)
    )
    return [
        AlertView(a.id, a.severity, a.title, a.body, name, a.run_id, a.dataset_id) for a, name in rows.all()
    ]


async def _send(
    session: AsyncSession,
    services: Services,
    channel: NotificationChannel,
    payload: dict[str, Any],
    sleep: Sleep,
) -> bool:
    try:
        await post_slack(services, decrypt(services.settings, channel.secret), payload, sleep=sleep)
    except (DeliveryError, SecretUnreadableError, InvalidWebhookError) as error:
        channel.last_error, channel.last_error_at = str(error)[:ERROR_LIMIT], utcnow()
        log.warning("notify.failed", channel_id=str(channel.id), error=str(error))
        return False
    channel.last_delivered_at, channel.last_error, channel.last_error_at = utcnow(), None, None
    return True


def _wanted(channel: NotificationChannel, severity: str) -> bool:
    return SEVERITY_RANK.get(severity, 3) <= SEVERITY_RANK.get(channel.min_severity, 2)


async def has_instant_channels(session: AsyncSession) -> bool:
    """Whether the session's workspace (RLS-scoped) sends alerts as they happen; skips a needless job."""
    found = await session.scalar(
        select(NotificationChannel.id)
        .where(NotificationChannel.enabled.is_(True), NotificationChannel.mode == "instant")
        .limit(1)
    )
    return found is not None


async def deliver_alerts(
    services: Services,
    workspace_id: uuid.UUID,
    alert_ids: Sequence[uuid.UUID],
    *,
    sleep: Sleep = asyncio.sleep,
) -> int:
    """Post freshly raised alerts to every instant channel that wants them. Returns messages sent."""
    sent = 0
    async with services.sessions() as session:
        await set_tenant(session, workspace_id)
        channels = list(
            await session.scalars(
                select(NotificationChannel).where(
                    NotificationChannel.enabled.is_(True), NotificationChannel.mode == "instant"
                )
            )
        )
        if not channels or not alert_ids:
            return 0
        workspace = await session.get(Workspace, workspace_id)
        alerts = await _views(session, select(Alert).where(Alert.id.in_(list(alert_ids))))
        for channel in channels:
            chosen = [a for a in alerts if _wanted(channel, a.severity)]
            if chosen:
                payload = slack_message(
                    services.settings, workspace_id, workspace.name if workspace else "", chosen
                )
                sent += await _send(session, services, channel, payload, sleep)
        await session.commit()
    return sent


async def send_digests(
    services: Services, now: datetime | None = None, *, sleep: Sleep = asyncio.sleep
) -> int:
    """Cron: one message per digest channel with the alerts raised since its last digest."""
    now = now or utcnow()
    async with services.sessions() as session:
        workspaces = list((await session.execute(select(Workspace.id, Workspace.name))).all())
    sent = 0
    for workspace_id, name in workspaces:
        async with services.sessions() as session:
            await set_tenant(session, workspace_id)
            channels = list(
                await session.scalars(
                    select(NotificationChannel).where(
                        NotificationChannel.enabled.is_(True), NotificationChannel.mode == "digest"
                    )
                )
            )
            for channel in channels:
                since = max(channel.digest_through or channel.created_at, now - DIGEST_WINDOW * 7)
                alerts = await _views(
                    session,
                    select(Alert)
                    .where(Alert.created_at > since, Alert.created_at <= now)
                    .order_by(Alert.created_at),
                )
                chosen = [a for a in alerts if _wanted(channel, a.severity)]
                if not chosen:
                    channel.digest_through = now  # nothing to say; never send an empty digest
                    continue
                if await _send(
                    session,
                    services,
                    channel,
                    slack_message(services.settings, workspace_id, name, chosen, digest=True),
                    sleep,
                ):
                    channel.digest_through = now
                    sent += 1
            await session.commit()
    return sent
