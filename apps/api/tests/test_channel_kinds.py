"""Email and signed-webhook notification channels, beside Slack."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from cortexbi_api import notify
from cortexbi_api.mail import LogMailer, MemoryMailer
from cortexbi_api.notify import DeliveryError, InvalidWebhookError, check_webhook_url, sign
from cortexbi_api.services import Services
from cortexbi_api.settings import Settings

from .test_ai import _ready_dataset, _run

pytestmark = pytest.mark.integration

RECEIVER = "https://hooks.receiver.example/cortexbi?team=data"


def _verify(secret: str, headers: httpx.Headers, body: bytes) -> bool:
    """What a receiver does, written from the Standard Webhooks spec rather than from our code."""
    key = base64.b64decode(secret.split("_", 1)[1])
    signed = f"{headers['webhook-id']}.{headers['webhook-timestamp']}.{body.decode()}".encode()
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    fresh = abs(time.time() - int(headers["webhook-timestamp"])) < 300
    return fresh and any(
        hmac.compare_digest(f"v1,{expected}", part) for part in headers["webhook-signature"].split()
    )


class Receiver:
    """Stands in for the customer's endpoint: records requests and answers with scripted statuses."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.statuses: list[int] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status = self.statuses.pop(0) if self.statuses else 204
        headers = {"location": "https://elsewhere.example/"} if 300 <= status < 400 else {}
        return httpx.Response(status, headers=headers)

    def events(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]


@pytest.fixture
def receiver(services: Services) -> Receiver:
    fake = Receiver()
    services.http_transport = httpx.MockTransport(fake)
    return fake


async def _no_sleep(_: float) -> None:
    return None


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.receiver.example/x",
        "https://user:pw@hooks.receiver.example/x",
        "ftp://hooks.receiver.example/x",
        "not a url",
        "https://example.com/" + "a" * 2000,
    ],
)
def test_webhook_addresses_must_be_plain_https(url: str) -> None:
    with pytest.raises(InvalidWebhookError):
        check_webhook_url(url)


def test_signatures_follow_the_standard_webhooks_format() -> None:
    secret = notify.new_signing_secret()
    assert secret.startswith("whsec_")
    assert len(base64.b64decode(secret.removeprefix("whsec_"))) == 32
    body = b'{"type":"test"}'
    now = int(time.time())
    headers = httpx.Headers(
        {
            "webhook-id": "msg_1",
            "webhook-timestamp": str(now),
            "webhook-signature": sign(secret, "msg_1", now, body),
        }
    )
    assert _verify(secret, headers, body)
    assert not _verify(secret, headers, b'{"type":"tampered"}')
    assert not _verify(notify.new_signing_secret(), headers, body)


async def test_webhooks_are_signed_tested_rotated_and_receive_alerts(
    client: httpx.AsyncClient,
    queue: Any,
    services: Services,
    receiver: Receiver,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "hooks@example.com", "Hana")
    ws = await first_workspace(client)
    base = f"/api/v1/workspaces/{ws}/notifications"

    missing = await client.post(base, json={"kind": "webhook", "name": "Ops"})
    assert missing.status_code == 422
    created = (
        await client.post(
            base, json={"kind": "webhook", "name": "Ops", "webhook_url": RECEIVER, "min_severity": "info"}
        )
    ).json()
    secret = created["signing_secret"]
    assert secret.startswith("whsec_")
    assert (created["host"], created["kind"]) == ("hooks.receiver.example", "webhook")
    [listed] = (await client.get(base)).json()
    assert listed["signing_secret"] is None, "shown once, at creation"
    assert RECEIVER not in json.dumps(listed)

    assert (await client.post(f"{base}/{created['id']}/test")).json() == {"ok": True, "error": None}
    assert (await client.get(base)).json()[0]["last_delivered_at"] is not None, "a test counts as a delivery"
    [test] = receiver.requests
    assert str(test.url) == RECEIVER
    assert test.headers["user-agent"] == notify.USER_AGENT
    assert _verify(secret, test.headers, test.content)
    assert json.loads(test.content)["type"] == "test"

    dataset_id = await _ready_dataset(client, queue, ws)
    await _run(client, queue, ws, dataset_id)
    alerts = (await client.get(f"/api/v1/workspaces/{ws}/alerts")).json()["items"]
    event = receiver.events()[-1]
    assert event["type"] == "alerts.created"
    assert event["workspace"]["id"] == ws
    assert {a["id"] for a in event["alerts"]} == {a["id"] for a in alerts}
    assert all(a["url"].startswith(f"http://localhost:3000/w/{ws}/") for a in event["alerts"])
    assert _verify(secret, receiver.requests[-1].headers, receiver.requests[-1].content)

    rotated = (await client.post(f"{base}/{created['id']}/rotate-secret")).json()["signing_secret"]
    assert rotated != secret
    await client.post(f"{base}/{created['id']}/test")
    assert _verify(rotated, receiver.requests[-1].headers, receiver.requests[-1].content)
    assert not _verify(secret, receiver.requests[-1].headers, receiver.requests[-1].content)

    slack = (
        await client.post(
            base, json={"name": "Slack", "webhook_url": "https://hooks.slack.com/services/T0/B0/abcdefghijkl"}
        )
    ).json()
    assert (await client.post(f"{base}/{slack['id']}/rotate-secret")).status_code == 409


async def test_webhook_failures_retry_only_when_it_can_help(services: Services, receiver: Receiver) -> None:
    secret = notify.new_signing_secret()
    receiver.statuses = [503, 429, 204]
    await notify.post_webhook(services, RECEIVER, secret, {"type": "test"}, sleep=_no_sleep)
    ids = {r.headers["webhook-id"] for r in receiver.requests}
    assert len(receiver.requests) == 3
    assert len(ids) == 1, "retries keep the id so receivers can drop repeats"

    for status, fragment in ((302, "redirected"), (410, "410")):
        receiver.requests.clear()
        receiver.statuses = [status]
        with pytest.raises(DeliveryError, match=fragment):
            await notify.post_webhook(services, RECEIVER, secret, {"type": "test"}, sleep=_no_sleep)
        assert len(receiver.requests) == 1


async def test_webhooks_never_reach_private_addresses(services: Services) -> None:
    services.http_transport = None  # the real, guarded transport
    for url in ("https://127.0.0.1/hook", "https://169.254.169.254/latest/meta-data", "https://[::1]/hook"):
        with pytest.raises(DeliveryError, match=r"(?i)not allowed|private|blocked"):
            await notify.post_webhook(
                services, url, notify.new_signing_secret(), {"type": "test"}, sleep=_no_sleep
            )


async def test_alert_emails_go_only_to_current_members(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    services: Services,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "mail-owner@example.com", "Mo")
    ws = await first_workspace(client)
    teammate = make_client()
    await register(teammate, "mail-mate@example.com", "Tess")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "mail-mate@example.com"})
    base = f"/api/v1/workspaces/{ws}/notifications"
    assert (await client.get(f"{base}/options")).json() == {"email": True}

    outsider = await client.post(
        base,
        json={
            "kind": "email",
            "name": "Team",
            "recipients": ["mail-owner@example.com", "stranger@example.com"],
        },
    )
    assert outsider.status_code == 422
    assert "stranger@example.com" in outsider.json()["detail"]
    assert (
        await client.post(base, json={"kind": "email", "name": "Team", "recipients": []})
    ).status_code == 422

    created = (
        await client.post(
            base,
            json={
                "kind": "email",
                "name": "Team",
                "recipients": ["Mail-Owner@example.com", "mail-mate@example.com"],
                "min_severity": "info",
            },
        )
    ).json()
    assert created["recipients"] == ["mail-mate@example.com", "mail-owner@example.com"]
    assert created["signing_secret"] is None

    mailer = services.mailer
    assert isinstance(mailer, MemoryMailer)
    assert (await client.post(f"{base}/{created['id']}/test")).json()["ok"] is True
    assert sorted(m.to for m in mailer.outbox) == ["mail-mate@example.com", "mail-owner@example.com"]
    mailer.outbox.clear()

    dataset_id = await _ready_dataset(client, queue, ws)
    await _run(client, queue, ws, dataset_id)
    alerts = (await client.get(f"/api/v1/workspaces/{ws}/alerts")).json()["items"]
    assert len(mailer.outbox) == 2
    message = mailer.outbox[0]
    assert message.subject.startswith(f"{len(alerts)} new alert")
    assert message.html is not None
    assert f"/w/{ws}/runs/" in message.html
    assert f"/w/{ws}/runs/" in message.text
    assert "\n" not in message.subject

    # Removed members stop getting mail; with nobody left the channel reports why.
    mate = next(
        m for m in (await client.get(f"/api/v1/workspaces/{ws}/members")).json() if m["name"] == "Tess"
    )
    await client.delete(f"/api/v1/workspaces/{ws}/members/{mate['user_id']}")
    mailer.outbox.clear()
    await client.post(f"{base}/{created['id']}/test")
    assert [m.to for m in mailer.outbox] == ["mail-owner@example.com"]

    services.mailer = LogMailer()
    assert (await client.get(f"{base}/options")).json() == {"email": False}
    failed = (await client.post(f"{base}/{created['id']}/test")).json()
    assert failed["ok"] is False
    assert "SMTP_HOST" in failed["error"]


def test_alert_email_escapes_data_values() -> None:

    alert = notify.AlertView(
        uuid.uuid4(),
        "warning",
        "<script>x</script> drop",
        "Body & more",
        "Shop\r\nBcc: x",
        None,
        uuid.uuid4(),
    )
    message = notify.alerts_email(
        Settings(env="development", web_url="https://app.example"),
        uuid.uuid4(),
        "Acme\nBcc: everyone@example.com",
        [alert],
        to="a@example.com",
    )
    assert "\n" not in message.subject
    assert "\r" not in message.subject
    assert message.html is not None
    assert "<script>" not in message.html
    assert "&lt;script&gt;" in message.html
