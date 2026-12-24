"""End-to-end through the production path: Arq over Redis, objects in S3 (SeaweedFS).

The other API tests use InlineQueue and local storage for speed; this one
proves the real queue and storage backends work with the same job code.
"""

from __future__ import annotations

import io
import sys
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from arq.connections import RedisSettings
from arq.worker import Worker
from asgi_lifespan import LifespanManager

from cortexbi_api import jobs
from cortexbi_api.main import create_app
from cortexbi_api.services import ArqQueue, Services, build_services
from cortexbi_api.settings import Settings
from cortexbi_core.datasets.synthetic import retail_sales

pytestmark = pytest.mark.integration


@pytest.fixture
async def s3_services(services: Services, settings: Settings) -> AsyncIterator[Services]:
    """Same DB/Redis as ``services`` (already truncated), but real S3 and a real Arq queue."""
    s3_settings = settings.model_copy(update={"storage_backend": "s3", "s3_bucket": "cortexbi-test"})
    try:
        built = await build_services(s3_settings, queue=ArqQueue(s3_settings))
    except Exception as error:  # pragma: no cover - environment guard
        pytest.skip(f"S3 endpoint not reachable (run `make up`): {error}")
    yield built
    await built.close()


async def test_upload_and_run_through_arq_and_s3(
    s3_services: Services, register: Any, first_workspace: Any
) -> None:
    app = create_app(s3_services.settings, s3_services)
    buffer = io.StringIO()
    retail_sales(rows=600).frame.to_csv(buffer, index=False)

    worker = Worker(
        functions=[jobs.ingest_dataset, jobs.run_analysis, jobs.deliver_alerts],
        redis_settings=RedisSettings.from_dsn(s3_services.settings.redis_url),
        ctx={"services": s3_services},
        burst=True,  # process what is queued, then exit
        poll_delay=0.05,
        handle_signals=False,
    )
    async with (
        LifespanManager(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Origin": "http://localhost:3000"},
        ) as client,
    ):
        await register(client, "arq@example.com")
        ws = await first_workspace(client)
        upload = await client.post(
            f"/api/v1/workspaces/{ws}/datasets", files={"file": ("retail.csv", buffer.getvalue().encode())}
        )
        dataset_id = upload.json()["id"]
        await worker.main()

        dataset = (await client.get(f"/api/v1/workspaces/{ws}/datasets/{dataset_id}")).json()
        assert dataset["latest_version"]["status"] == "ready", dataset["latest_version"]["error"]

        run = await client.post(f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": dataset_id})
        await worker.main()
        detail = (await client.get(f"/api/v1/workspaces/{ws}/runs/{run.json()['id']}")).json()
        assert detail["status"] == "succeeded", detail["error"]
        assert worker.jobs_complete == 2
        assert worker.jobs_failed == 0

        # Cleanup also exercises S3 prefix deletion.
        assert (await client.delete(f"/api/v1/workspaces/{ws}/datasets/{dataset_id}")).status_code == 204
    try:
        await worker.close()
    except AttributeError as error:
        # arq's close() signals SIGUSR1, which Windows lacks; workers run on Linux in production.
        if sys.platform != "win32" or "SIGUSR1" not in str(error):
            raise
