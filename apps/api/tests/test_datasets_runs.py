from __future__ import annotations

import io
import json
import uuid
from typing import Any

import httpx
import pytest

from cortexbi_api.routers.runs import stream_events
from cortexbi_api.services import InlineQueue, Services
from cortexbi_core.datasets.synthetic import retail_sales

pytestmark = pytest.mark.integration


def retail_csv(rows: int = 800) -> bytes:
    buffer = io.StringIO()
    retail_sales(rows=rows).frame.to_csv(buffer, index=False)
    return buffer.getvalue().encode()


async def upload_ready(
    client: httpx.AsyncClient, queue: InlineQueue, ws: str, content: bytes, filename: str = "retail.csv"
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/datasets", files={"file": (filename, content)}, data={"name": "Retail"}
    )
    assert response.status_code == 202, response.text
    assert response.json()["latest_version"]["status"] == "pending"
    await queue.drain()
    detail = await client.get(f"/api/v1/workspaces/{ws}/datasets/{response.json()['id']}")
    body: dict[str, Any] = detail.json()
    return body


async def test_upload_ingest_preview_and_semantic_model(
    client: httpx.AsyncClient, queue: InlineQueue, register: Any, first_workspace: Any
) -> None:
    await register(client, "ds@example.com")
    ws = await first_workspace(client)
    dataset = await upload_ready(client, queue, ws, retail_csv())

    version = dataset["latest_version"]
    assert version["status"] == "ready", version["error"]
    assert version["row_count"] == 800
    model = version["semantic_model"]
    assert model["time_column"] == "order_date"
    assert "revenue" in {m["column"] for m in model["metrics"]}

    preview = await client.get(f"/api/v1/workspaces/{ws}/datasets/{dataset['id']}/preview?limit=5")
    assert preview.status_code == 200
    assert len(preview.json()["rows"]) == 5

    model["dimensions"] = [*model["dimensions"], "not_a_column"]
    rejected = await client.put(
        f"/api/v1/workspaces/{ws}/datasets/{dataset['id']}/semantic-model", json=model
    )
    assert rejected.status_code == 422  # invalid roles are a validation problem, listed one by one
    assert rejected.json()["type"].endswith("/invalid_semantic_model")
    assert any("not_a_column" in p for p in rejected.json()["problems"])


async def test_upload_validation(client: httpx.AsyncClient, register: Any, first_workspace: Any) -> None:
    await register(client, "val@example.com")
    ws = await first_workspace(client)
    url = f"/api/v1/workspaces/{ws}/datasets"

    exe = await client.post(url, files={"file": ("evil.exe", b"MZ\x90\x00")})
    assert exe.status_code == 415
    disguised = await client.post(url, files={"file": ("data.parquet", b"definitely not parquet")})
    assert disguised.status_code == 415
    binary_csv = await client.post(url, files={"file": ("data.csv", b"a,b\n\x00\x01\x02")})
    assert binary_csv.status_code == 415
    empty = await client.post(url, files={"file": ("data.csv", b"")})
    assert empty.status_code == 409


async def test_upload_size_limit(
    client: httpx.AsyncClient, services: Services, register: Any, first_workspace: Any
) -> None:
    await register(client, "big@example.com")
    ws = await first_workspace(client)
    services.settings.max_upload_bytes = 1024
    response = await client.post(
        f"/api/v1/workspaces/{ws}/datasets", files={"file": ("big.csv", b"a,b\n" + b"1,2\n" * 1000)}
    )
    assert response.status_code == 413


async def test_unparseable_file_marks_version_failed(
    client: httpx.AsyncClient, queue: InlineQueue, register: Any, first_workspace: Any
) -> None:
    await register(client, "bad@example.com")
    ws = await first_workspace(client)
    dataset = await upload_ready(client, queue, ws, b'[{"a": 1}, oops', filename="broken.json")
    assert dataset["latest_version"]["status"] == "failed"
    assert dataset["latest_version"]["error"]


async def test_a_failed_new_version_keeps_the_last_good_one_in_use(
    client: httpx.AsyncClient, queue: InlineQueue, register: Any, first_workspace: Any
) -> None:
    await register(client, "keep-good@example.com")
    ws = await first_workspace(client)
    dataset = await upload_ready(client, queue, ws, b"region,revenue\nNorth,10\nSouth,20\n")
    url = f"/api/v1/workspaces/{ws}/datasets/{dataset['id']}"
    second = await client.post(f"{url}/versions", files={"file": ("broken.json", b'[{"a": 1}, oops')})
    assert second.status_code == 202
    reading = (await client.get(url)).json()
    assert reading["latest_version"]["version"] == 1
    assert reading["newer_version"]["status"] == "pending"
    await queue.drain()
    after = (await client.get(url)).json()
    assert (after["latest_version"]["version"], after["latest_version"]["status"]) == (1, "ready")
    assert (after["newer_version"]["version"], after["newer_version"]["status"]) == (2, "failed")
    assert (await client.get(f"{url}/preview")).status_code == 200


async def test_run_lifecycle_with_events_and_sse_replay(
    client: httpx.AsyncClient, queue: InlineQueue, services: Services, register: Any, first_workspace: Any
) -> None:
    await register(client, "run@example.com")
    ws = await first_workspace(client)
    dataset = await upload_ready(client, queue, ws, retail_csv())

    created = await client.post(
        f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": dataset["id"], "targets": {"revenue": 100000}}
    )
    assert created.status_code == 202, created.text
    assert created.json()["status"] == "queued"
    run_id = created.json()["id"]
    await queue.drain()

    run = (await client.get(f"/api/v1/workspaces/{ws}/runs/{run_id}")).json()
    assert run["status"] == "succeeded", run["error"]
    assert run["result"]["facts"]
    assert run["result"]["kpis"]
    # No LLM configured: a template narrative, still fully cited.
    assert run["result"]["narrative"]["source"] == "template"
    assert run["llm_usage"]["calls"] == 0

    # Replay over the real SSE route returns the whole timeline, ending with "completed".
    response = await client.get(f"/api/v1/workspaces/{ws}/runs/{run_id}/events")
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "no-transform" in response.headers["cache-control"]  # never compressed and buffered
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    types = [e["type"] for e in events]
    assert types[0] == "started"
    assert types[-1] == "completed"
    stages = [e["data"]["stage"] for e in events if e["type"] == "progress"]
    assert stages == ["profile", "kpis", "timeseries", "anomalies", "drivers", "alerts", "narrative"]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))

    # Last-Event-ID resumes after the given sequence number.
    resumed = [
        chunk
        async for chunk in stream_events(services, uuid.UUID(ws), uuid.UUID(run_id), after=len(events) - 1)
    ]
    assert len(resumed) == 1
    assert "event: completed" in resumed[0]


async def test_run_requires_ready_dataset(
    client: httpx.AsyncClient, register: Any, first_workspace: Any
) -> None:
    await register(client, "nr@example.com")
    ws = await first_workspace(client)
    upload = await client.post(
        f"/api/v1/workspaces/{ws}/datasets", files={"file": ("r.csv", retail_csv(50))}
    )  # not drained: still pending
    response = await client.post(f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": upload.json()["id"]})
    assert response.status_code == 409


async def test_delete_dataset_removes_files(
    client: httpx.AsyncClient, queue: InlineQueue, services: Services, register: Any, first_workspace: Any
) -> None:
    await register(client, "del@example.com")
    ws = await first_workspace(client)
    dataset = await upload_ready(client, queue, ws, retail_csv(100))
    root = services.settings.local_storage_path
    prefix = f"{root}/workspaces/{ws}/datasets/{dataset['id']}"

    import pathlib  # noqa: PLC0415 - local to keep the helper obvious

    assert pathlib.Path(prefix).exists()
    assert (await client.delete(f"/api/v1/workspaces/{ws}/datasets/{dataset['id']}")).status_code == 204
    assert not pathlib.Path(prefix).exists()
    assert (await client.get(f"/api/v1/workspaces/{ws}/datasets/{dataset['id']}")).status_code == 404
