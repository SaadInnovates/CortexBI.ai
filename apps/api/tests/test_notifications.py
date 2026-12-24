"""Slack notifications: webhook validation, encryption, delivery, digests, retries, roles and tenancy."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from cortexbi_api import notify
from cortexbi_api.db import utcnow
from cortexbi_api.notify import AlertView, DeliveryError, InvalidWebhookError, check_slack_url, slack_message
from cortexbi_api.services import Services

from .conftest import OWNER_URL
from .test_ai import _ready_dataset, _run

pytestmark = pytest.mark.integration

HOOK = "https://hooks.slack.com/services/T0FAKE/B0FAKE/fakefakefakefake1234"


class FakeSlack:
    """Stands in for Slack: records each posted message and answers with scripted statuses."""

    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self.statuses: list[int] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "hooks.slack.com"
        self.posts.append(json.loads(request.content))
        status = self.statuses.pop(0) if self.statuses else 200
        return httpx.Response(status, text="ok" if status == 200 else "no_service")


@pytest.fixture
def slack(services: Services) -> FakeSlack:
    fake = FakeSlack()
    services.http_transport = httpx.MockTransport(fake)
    return fake


async def _no_sleep(_: float) -> None:
    return None


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.slack.com/services/T/B/x",  # not https
        "https://hooks.slack.com.evil.example/services/T/B/x",
        "https://evil.example/services/T/B/x",
        "https://user:pw@hooks.slack.com/services/T/B/x",
        "https://hooks.slack.com:8443/services/T/B/x",
        "https://hooks.slack.com/api/chat.postMessage",
        "https://hooks.slack.com/services/T",
        "http://169.254.169.254/latest/meta-data",
    ],
)
def test_only_slack_webhooks_are_accepted(url: str) -> None:
    with pytest.raises(InvalidWebhookError):
        check_slack_url(url)


def test_a_real_looking_webhook_is_accepted_and_text_is_escaped() -> None:
    assert check_slack_url(f"  {HOOK} ") == HOOK
    alert = AlertView(uuid.uuid4(), "warning", "Sales <b> & co", "x > y", "data<set>", None, uuid.uuid4())
    message = slack_message(notify_settings(), uuid.uuid4(), "Acme & Sons", [alert])
    dumped = json.dumps(message)
    assert "Sales &lt;b&gt; &amp; co" in dumped
    assert "<b>" not in dumped
    assert "Acme &amp; Sons" in dumped


def notify_settings() -> Any:
    from cortexbi_api.settings import Settings  # noqa: PLC0415 - only needed by this helper

    return Settings(env="development", web_url="https://app.example")


async def test_channels_are_encrypted_tested_and_managed_by_admins(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    slack: FakeSlack,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "notify@example.com")
    ws = await first_workspace(client)
    base = f"/api/v1/workspaces/{ws}/notifications"

    bad = await client.post(base, json={"name": "Ops", "webhook_url": "https://evil.example/services/a/b/c"})
    assert bad.status_code == 422
    assert bad.json()["type"].endswith("/invalid_webhook")

    created = await client.post(base, json={"name": "Ops", "webhook_url": HOOK, "min_severity": "warning"})
    assert created.status_code == 201
    channel = created.json()
    hint = channel["secret_hint"]
    assert hint == "…" + HOOK[-4:]
    assert HOOK not in created.text, "the URL never comes back"
    assert HOOK not in (await client.get(base)).text

    engine_url = OWNER_URL  # read the raw row as the table owner: the URL is stored encrypted
    from sqlalchemy.ext.asyncio import create_async_engine  # noqa: PLC0415

    owner = create_async_engine(engine_url)
    async with owner.connect() as connection:
        stored = (await connection.execute(text("SELECT secret FROM notification_channels"))).scalar_one()
    await owner.dispose()
    assert "hooks.slack.com" not in stored

    url = f"{base}/{channel['id']}"
    assert (await client.post(f"{url}/test")).json() == {"ok": True, "error": None}
    assert "CortexBI is connected" in slack.posts[-1]["text"]

    slack.statuses = [404]
    failed = (await client.post(f"{url}/test")).json()
    assert failed["ok"] is False
    assert "404" in failed["error"]
    assert (await client.get(base)).json()[0]["last_error"].startswith("Slack answered 404")

    updated = (
        await client.patch(url, json={"mode": "digest", "enabled": False, "min_severity": "critical"})
    ).json()
    assert (updated["mode"], updated["enabled"], updated["min_severity"]) == ("digest", False, "critical")
    rotated = (await client.patch(url, json={"webhook_url": HOOK.replace("1234", "9876")})).json()
    assert rotated["secret_hint"].endswith("9876")
    assert rotated["last_error"] is None

    for i in range(4):
        await client.post(base, json={"name": f"Extra {i}", "webhook_url": HOOK})
    assert (await client.post(base, json={"name": "Sixth", "webhook_url": HOOK})).status_code == 409

    # A viewer sees the channels (without URLs) but can't change or test them.
    viewer = make_client()
    await register(viewer, "viewer-notify@example.com")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "viewer-notify@example.com"})
    assert (await viewer.get(base)).status_code == 200
    assert (await viewer.post(base, json={"name": "Mine", "webhook_url": HOOK})).status_code == 403
    assert (await viewer.post(f"{url}/test")).status_code == 403
    assert (await viewer.delete(url)).status_code == 403

    # Another workspace can't see or touch them.
    outsider = make_client()
    await register(outsider, "outsider-notify@example.com")
    other = await first_workspace(outsider)
    assert (await outsider.get(base)).status_code == 404
    assert (await outsider.get(f"/api/v1/workspaces/{other}/notifications")).json() == []
    assert (
        await outsider.post(f"/api/v1/workspaces/{other}/notifications/{channel['id']}/test")
    ).status_code == 404

    assert (await client.delete(url)).status_code == 204
    assert len((await client.get(base)).json()) == 4


async def test_alerts_are_posted_instantly_or_in_a_digest(
    client: httpx.AsyncClient,
    queue: Any,
    services: Services,
    slack: FakeSlack,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "deliver@example.com")
    ws = await first_workspace(client)
    base = f"/api/v1/workspaces/{ws}/notifications"
    everything = (
        await client.post(base, json={"name": "All", "webhook_url": HOOK, "min_severity": "info"})
    ).json()
    await client.post(base, json={"name": "Pager", "webhook_url": HOOK, "min_severity": "critical"})
    await client.post(
        base, json={"name": "Daily", "webhook_url": HOOK, "min_severity": "info", "mode": "digest"}
    )
    off = (await client.post(base, json={"name": "Off", "webhook_url": HOOK, "min_severity": "info"})).json()
    await client.patch(f"{base}/{off['id']}", json={"enabled": False})

    dataset_id = await _ready_dataset(client, queue, ws)
    await _run(client, queue, ws, dataset_id)
    alerts = (await client.get(f"/api/v1/workspaces/{ws}/alerts")).json()["items"]
    assert alerts
    critical = [a for a in alerts if a["severity"] == "critical"]

    # One message per interested instant channel, holding every alert it asked for.
    expected = 1 + (1 if critical else 0)
    assert len(slack.posts) == expected
    message = slack.posts[0]
    assert message["text"].startswith(f"{len(alerts)} new alert")
    assert len(message["attachments"]) == min(len(alerts), notify.MAX_ALERTS_PER_MESSAGE)
    assert f"/w/{ws}/runs/" in json.dumps(message), "each alert links back to its analysis"
    channels = {c["name"]: c for c in (await client.get(base)).json()}
    assert channels["All"]["last_delivered_at"] is not None
    assert channels["Off"]["last_delivered_at"] is None
    assert everything["id"] == channels["All"]["id"]

    # The digest holds the same alerts once, then has nothing new to say.
    slack.posts.clear()
    later = utcnow() + timedelta(minutes=1)
    assert await notify.send_digests(services, later, sleep=_no_sleep) == 1
    assert slack.posts[0]["text"].startswith("Daily digest for")
    assert await notify.send_digests(services, later + timedelta(days=1), sleep=_no_sleep) == 0
    assert len(slack.posts) == 1


async def test_slack_rate_limits_and_outages_are_retried_but_rejections_are_not(
    services: Services, slack: FakeSlack
) -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    payload = {"text": "hi"}
    slack.statuses = [429, 200]
    await notify.post_slack(services, HOOK, payload, sleep=sleep)
    assert len(slack.posts) == 2
    assert len(waits) == 1

    slack.statuses = [500, 502, 503]
    with pytest.raises(DeliveryError, match="503"):
        await notify.post_slack(services, HOOK, payload, sleep=sleep)

    slack.posts.clear()
    slack.statuses = [404]
    with pytest.raises(DeliveryError, match="404"):
        await notify.post_slack(services, HOOK, payload, sleep=sleep)
    assert len(slack.posts) == 1, "a revoked webhook is not retried"
