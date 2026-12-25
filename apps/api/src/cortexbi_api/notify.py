"""Sending alerts to Slack, to members by email, or to a signed webhook: instantly or as a daily digest.

Slack channels accept only Slack incoming-webhook URLs. Webhook channels accept any public https
address, reached through the same guarded transport as REST data sources (no private or local
addresses, checked again on every connection), and each request is signed in the Standard Webhooks
format so the receiver can tell it came from CortexBI. Redirects are never followed and every request
has a short timeout. Email goes only to people who are still members of the workspace. Failures are
retried a few times, then recorded on the channel for the settings page.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import smtplib
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape as html_escape
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cortexbi_core.connectors import ConnectorError
from cortexbi_core.connectors.net import check_url, safe_transport

from .crypto import SecretUnreadableError, decrypt
from .db import set_tenant, utcnow
from .errors import InvalidRecipientsProblem
from .mail import Email, ListItem, button, email_page, item_list, one_line, paragraph
from .models import Alert, Dataset, Membership, NotificationChannel, User, Workspace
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
MAX_URL_LENGTH = 2000
MAX_RECIPIENTS = 20
USER_AGENT = "CortexBI-Webhooks/1"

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


def check_webhook_url(url: str, *, allow_http: bool = False) -> str:
    """The URL, trimmed, if CortexBI may post to it; otherwise InvalidWebhookError.

    Whether its host resolves to a public address is checked when connecting (safe_transport),
    so a name that later points somewhere private is still refused.
    """
    url = url.strip()
    if len(url) > MAX_URL_LENGTH:
        raise InvalidWebhookError(f"The address is longer than {MAX_URL_LENGTH} characters")
    try:
        check_url(httpx.URL(url), allow_http=allow_http)
    except (ConnectorError, httpx.InvalidURL) as error:
        raise InvalidWebhookError(
            f"Enter the https:// address that should receive alerts ({error})"
        ) from error
    return url


def new_signing_secret() -> str:
    """A Standard Webhooks signing secret: ``whsec_`` and 32 random bytes in base64."""
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


def sign(secret: str, message_id: str, timestamp: int, body: bytes) -> str:
    """The ``webhook-signature`` header value: HMAC-SHA256 over ``id.timestamp.body``."""
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{message_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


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
    lead = _lead(workspace_name, len(ordered), digest=digest)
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


def _alert_json(settings: Settings, workspace_id: uuid.UUID, alert: AlertView) -> dict[str, Any]:
    return {
        "id": str(alert.id),
        "severity": alert.severity,
        "title": alert.title,
        "body": alert.body,
        "dataset": {"id": str(alert.dataset_id), "name": alert.dataset_name},
        "run_id": str(alert.run_id) if alert.run_id else None,
        "url": _link(settings, workspace_id, alert),
    }


def webhook_event(
    settings: Settings,
    workspace_id: uuid.UUID,
    workspace_name: str,
    alerts: Sequence[AlertView] | None,
    *,
    digest: bool = False,
) -> dict[str, Any]:
    """The JSON a webhook receives. ``alerts`` None is the test event sent when setting one up."""
    kind = "test" if alerts is None else "alerts.digest" if digest else "alerts.created"
    ordered = sorted(alerts or [], key=lambda a: SEVERITY_RANK.get(a.severity, 3))
    return {
        "type": kind,
        "timestamp": utcnow().isoformat(),
        "workspace": {"id": str(workspace_id), "name": workspace_name},
        "alerts": [_alert_json(settings, workspace_id, a) for a in ordered],
    }


def _lead(workspace_name: str, count: int, *, digest: bool) -> str:
    noun = "alert" if count == 1 else "alerts"
    return (
        f"Daily digest for {workspace_name}: {count} {noun}"
        if digest
        else f"{count} new {noun} in {workspace_name}"
    )


def alerts_email(
    settings: Settings,
    workspace_id: uuid.UUID,
    workspace_name: str,
    alerts: Sequence[AlertView] | None,
    *,
    to: str,
    digest: bool = False,
) -> Email:
    """One email for one or more alerts (most severe first). ``alerts`` None is the test message."""
    workspace_name = one_line(workspace_name)
    inbox = f"{settings.web_url.rstrip('/')}/w/{workspace_id}/alerts"
    footer = f"You get these because an admin of {workspace_name} added you to its alert emails."
    if alerts is None:
        heading = "Alerts are connected"
        lead = f"This address now receives alerts from the {workspace_name} workspace on CortexBI."
        text = f"{lead}\n\nSee the alert inbox: {inbox}\n\n{footer}\n"
        html = email_page(
            heading, paragraph(lead) + button("Open the alert inbox", inbox), html_escape(footer)
        )
        return Email(
            to=to, subject=f"CortexBI alerts from {workspace_name} will arrive here", text=text, html=html
        )

    ordered = sorted(alerts, key=lambda a: SEVERITY_RANK.get(a.severity, 3))
    shown, rest = ordered[:MAX_ALERTS_PER_MESSAGE], len(ordered) - MAX_ALERTS_PER_MESSAGE
    heading = _lead(workspace_name, len(ordered), digest=digest)
    items, lines = [], []
    for a in shown:
        label, link = SEVERITY_LABEL.get(a.severity, a.severity), _link(settings, workspace_id, a)
        lines.append(f"[{label}] {a.title}\n{a.body}\n{a.dataset_name}: {link}\n")
        color = SEVERITY_COLOR.get(a.severity, SEVERITY_COLOR["info"])
        items.append(
            ListItem(a.title, a.body, f"{label}, {a.dataset_name}.", link, "Open in CortexBI", color)
        )
    more = (f"And {rest} more.", "See all alerts", inbox) if rest > 0 else None
    if more:
        lines.append(f"...and {rest} more: {inbox}\n")
    text = heading + "\n\n" + "\n".join(lines) + f"\n{footer}\n"
    subject = one_line(f"{heading}: {ordered[0].title}" if len(ordered) == 1 else heading)
    return Email(
        to=to,
        subject=subject,
        text=text,
        html=email_page(heading, item_list(items, more), html_escape(footer)),
    )


async def _post_with_retries(label: str, send: Callable[[], Awaitable[httpx.Response]], sleep: Sleep) -> None:
    """Retry rate limits, timeouts and server errors; DeliveryError at once for anything else."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = await send()
        except httpx.HTTPError as error:
            problem = f"couldn't reach {label} ({type(error).__name__})"
            retry_in = float(2**attempt)
        else:
            if response.is_success:
                return
            if response.is_redirect:
                raise DeliveryError(f"{label} redirected elsewhere; use the final address")
            body = response.text[:100]
            problem = f"{label} answered {response.status_code}{f': {body}' if body else ''}"
            if response.status_code not in (408, 429) and response.status_code < 500:
                raise DeliveryError(problem)  # revoked, not found, forbidden: retrying won't help
            retry_in = min(float(response.headers.get("retry-after", 2**attempt)), MAX_RETRY_AFTER)
        if attempt == ATTEMPTS:
            raise DeliveryError(problem)
        log.warning("notify.retrying", target=label, attempt=attempt, problem=problem)
        await sleep(retry_in)


async def post_webhook(
    services: Services,
    url: str,
    signing_secret: str,
    event: dict[str, Any],
    *,
    sleep: Sleep = asyncio.sleep,
) -> None:
    """POST a signed event. The id stays the same across retries so receivers can drop duplicates."""
    settings = services.settings
    url = check_webhook_url(url, allow_http=settings.connector_allow_http)
    body = json.dumps(event, separators=(",", ":"), ensure_ascii=False).encode()
    message_id = f"msg_{uuid.uuid4().hex}"
    transport = services.http_transport or safe_transport(
        allow_private=settings.connector_allow_private_hosts
    )

    async with httpx.AsyncClient(
        transport=transport, timeout=TIMEOUT_SECONDS, follow_redirects=False
    ) as client:

        async def send() -> httpx.Response:
            timestamp = int(time.time())
            headers = {
                "content-type": "application/json",
                "user-agent": USER_AGENT,
                "webhook-id": message_id,
                "webhook-timestamp": str(timestamp),
                "webhook-signature": sign(signing_secret, message_id, timestamp, body),
            }
            return await client.post(url, content=body, headers=headers)

        try:
            await _post_with_retries("the webhook", send, sleep)
        except ConnectorError as error:  # a private or unresolvable address, found when connecting
            raise DeliveryError(str(error)) from error


async def member_recipients(
    session: AsyncSession, workspace_id: uuid.UUID, wanted: Sequence[str]
) -> list[str]:
    """Those of ``wanted`` who are members of the workspace now (people removed since get nothing)."""
    if not wanted:
        return []
    rows = await session.scalars(
        select(func.lower(User.email))
        .join(Membership, Membership.user_id == User.id)
        .where(
            Membership.workspace_id == workspace_id, func.lower(User.email).in_([w.lower() for w in wanted])
        )
    )
    return sorted(set(rows))


async def require_members(
    session: AsyncSession, workspace_id: uuid.UUID, wanted: Sequence[str], what: str
) -> list[str]:
    """``wanted``, when all are members: CortexBI mails only its own members, never anyone else.

    ``what`` names the mail in the error, e.g. "Alert emails".
    """
    if not wanted:
        raise InvalidRecipientsProblem("Choose at least one member to email")
    members = await member_recipients(session, workspace_id, wanted)
    outsiders = sorted({w.lower() for w in wanted} - set(members))
    if outsiders:
        raise InvalidRecipientsProblem(
            f"{what} go only to members of this workspace. Not members: {', '.join(outsiders)}"
        )
    return members


async def post_slack(
    services: Services, url: str, payload: dict[str, Any], *, sleep: Sleep = asyncio.sleep
) -> None:
    """POST to a webhook, retrying rate limits and server errors; DeliveryError when it gives up."""
    url = check_slack_url(url)
    async with httpx.AsyncClient(
        transport=services.http_transport, timeout=TIMEOUT_SECONDS, follow_redirects=False
    ) as client:
        await _post_with_retries("Slack", lambda: client.post(url, json=payload), sleep)


async def _views(session: AsyncSession, query: Any) -> list[AlertView]:
    rows = await session.execute(
        query.join(Dataset, Dataset.id == Alert.dataset_id).add_columns(Dataset.name)
    )
    return [
        AlertView(a.id, a.severity, a.title, a.body, name, a.run_id, a.dataset_id) for a, name in rows.all()
    ]


async def deliver(
    session: AsyncSession,
    services: Services,
    channel: NotificationChannel,
    workspace_name: str,
    alerts: Sequence[AlertView] | None,
    *,
    digest: bool = False,
    sleep: Sleep = asyncio.sleep,
) -> None:
    """Send alerts (or, with ``alerts`` None, a test message) to one channel; DeliveryError on failure."""
    settings, workspace_id = services.settings, channel.workspace_id
    if channel.kind == "email":
        recipients = await member_recipients(session, workspace_id, channel.config.get("recipients", []))
        if not recipients:
            raise DeliveryError("none of its recipients is a member of this workspace any more")
        if not services.mailer.configured:
            raise DeliveryError("email isn't set up on this server (SMTP_HOST)")
        for to in recipients:
            message = alerts_email(settings, workspace_id, workspace_name, alerts, to=to, digest=digest)
            try:
                await services.mailer.send(message)
            except (OSError, smtplib.SMTPException) as error:
                raise DeliveryError(
                    f"the mail server refused the message ({type(error).__name__})"
                ) from error
        return
    if channel.secret is None:
        raise DeliveryError("the channel has no address saved; edit it to add one")
    url = decrypt(settings, channel.secret)
    if channel.kind == "webhook":
        if channel.signing_secret is None:
            raise DeliveryError("the channel has no signing secret; rotate it to make one")
        event = webhook_event(settings, workspace_id, workspace_name, alerts, digest=digest)
        await post_webhook(services, url, decrypt(settings, channel.signing_secret), event, sleep=sleep)
        return
    payload = (
        connected_message(workspace_name)
        if alerts is None
        else slack_message(settings, workspace_id, workspace_name, alerts, digest=digest)
    )
    await post_slack(services, url, payload, sleep=sleep)


async def _send(
    session: AsyncSession,
    services: Services,
    channel: NotificationChannel,
    workspace_name: str,
    alerts: Sequence[AlertView],
    *,
    digest: bool = False,
    sleep: Sleep,
) -> bool:
    try:
        await deliver(session, services, channel, workspace_name, alerts, digest=digest, sleep=sleep)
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
                name = workspace.name if workspace else ""
                sent += await _send(session, services, channel, name, chosen, sleep=sleep)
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
                if await _send(session, services, channel, name, chosen, digest=True, sleep=sleep):
                    channel.digest_through = now
                    sent += 1
            await session.commit()
    return sent
