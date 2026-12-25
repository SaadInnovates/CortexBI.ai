"""Data sources: saved connections, importing and refreshing datasets, schedules, secrets, roles, SSRF."""

from __future__ import annotations

import datetime as dt
import decimal
import json
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from typing import Any

import asyncpg
import httpx
import mongomock
import pytest
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import create_async_engine

from cortexbi_api.alerting import run_due_schedules
from cortexbi_api.db import utcnow
from cortexbi_api.models import AnalysisSchedule
from cortexbi_api.services import InlineQueue, Services
from cortexbi_core.datasets.synthetic import retail_sales

from .conftest import OWNER_URL, PG

pytestmark = pytest.mark.integration

HOST, _, PORT = PG.partition(":")
OWNER = "cortexbi"  # the test database's owner; its password is the same
SCHEMA = "connector_api_sample"
POSTGRES = {
    "kind": "postgres",
    "host": HOST,
    "port": int(PORT or 5432),
    "database": "cortexbi_test",
    "user": OWNER,
}
POSTGRES_NO_SSL = {**POSTGRES, "ssl": "disable"}


async def _owner() -> asyncpg.Connection:
    return await asyncpg.connect(
        host=HOST, port=int(PORT or 5432), user=OWNER, password=OWNER, database="cortexbi_test"
    )


async def _add_orders(connection: asyncpg.Connection, rows: int, start: int = 0) -> None:
    frame = retail_sales(rows=rows, seed=start + 1).frame
    records = [
        (
            f"O-{start + i:06d}",
            dt.date.fromisoformat(r["order_date"]),
            r["region"],
            r["channel"],
            int(r["units"]),
            decimal.Decimal(str(r["revenue"])),
            decimal.Decimal(str(r["cost"])),
        )
        for i, r in enumerate(frame.to_dict("records"))
    ]
    await connection.copy_records_to_table(
        "orders",
        schema_name=SCHEMA,
        records=records,
        columns=["order_id", "order_date", "region", "channel", "units", "revenue", "cost"],
    )


@pytest.fixture
async def source_db(services: Services) -> AsyncIterator[asyncpg.Connection]:
    """A small sales table in the test database, reachable because private hosts are allowed here."""
    services.settings.connector_allow_private_hosts = True
    connection = await _owner()
    await connection.execute(
        f"""
        DROP SCHEMA IF EXISTS {SCHEMA} CASCADE;
        CREATE SCHEMA {SCHEMA};
        CREATE TABLE {SCHEMA}.orders (
            order_id text PRIMARY KEY, order_date date NOT NULL, region text NOT NULL, channel text NOT NULL,
            units integer NOT NULL, revenue numeric(12, 2) NOT NULL, cost numeric(12, 2) NOT NULL
        );
        """
    )
    await _add_orders(connection, 300)
    yield connection
    await connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    await connection.close()


async def _workspace(client: httpx.AsyncClient, register: Any, first_workspace: Any, email: str) -> str:
    await register(client, email)
    workspace: str = await first_workspace(client)
    return workspace


async def _create(client: httpx.AsyncClient, ws: str, **body: Any) -> dict[str, Any]:
    response = await client.post(f"/api/v1/workspaces/{ws}/connections", json=body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def test_postgres_import_refresh_and_delete(  # noqa: PLR0915 - one end-to-end journey
    client: httpx.AsyncClient,
    queue: InlineQueue,
    source_db: asyncpg.Connection,
    register: Any,
    first_workspace: Any,
) -> None:
    ws = await _workspace(client, register, first_workspace, "pg-owner@example.com")
    base = f"/api/v1/workspaces/{ws}"
    connection = await _create(client, ws, name="Warehouse", config=POSTGRES_NO_SSL, secret=OWNER)
    assert connection["has_secret"] is True
    assert connection["config"]["host"] == HOST
    assert "secret" not in connection

    check = (await client.post(f"{base}/connections/{connection['id']}/check")).json()
    assert check["ok"] is True, check
    assert check["message"].startswith("Connected to PostgreSQL")
    listed = (await client.get(f"{base}/connections")).json()
    assert listed[0]["last_checked_at"] is not None
    assert listed[0]["last_error"] is None

    tables = (await client.get(f"{base}/connections/{connection['id']}/sources")).json()["items"]
    assert f"{SCHEMA}.orders" in tables
    table_query = {"kind": "postgres", "table": f"{SCHEMA}.orders"}
    preview = (
        await client.post(f"{base}/connections/{connection['id']}/preview", json={"query": table_query})
    ).json()
    assert len(preview["rows"]) == 50
    assert preview["columns"][:2] == ["order_id", "order_date"]
    assert isinstance(preview["rows"][0]["revenue"], float)

    bad = await client.post(
        f"{base}/connections/{connection['id']}/preview",
        json={"query": {"kind": "postgres", "sql": f"DELETE FROM {SCHEMA}.orders"}},  # noqa: S608 - refused
    )
    assert bad.status_code == 422
    assert bad.json()["type"].endswith("/source_error")
    assert "Only SELECT" in bad.json()["detail"]

    sql = f"SELECT order_date, region, channel, units, revenue, cost FROM {SCHEMA}.orders WHERE units > 0"  # noqa: S608
    imported = await client.post(
        f"{base}/datasets/connected",
        json={"connection_id": connection["id"], "query": {"kind": "postgres", "sql": sql}, "name": "Orders"},
    )
    assert imported.status_code == 202, imported.text
    assert imported.json()["source"]["connection_name"] == "Warehouse"
    dataset_id = imported.json()["id"]
    await queue.drain()
    dataset = (await client.get(f"{base}/datasets/{dataset_id}")).json()
    version = dataset["latest_version"]
    assert version["status"] == "ready", version
    assert version["row_count"] == 300
    assert version["source_format"] == "postgres"
    assert version["source_filename"] == "custom query"
    assert version["size_bytes"] > 0
    assert dataset["source"]["kind"] == "postgres"
    assert dataset["source"]["query"]["sql"] == sql
    assert "revenue" in {m["column"] for m in version["semantic_model"]["metrics"]}

    # New rows in the source arrive with a refresh, as a new version.
    await _add_orders(source_db, 40, start=300)
    refreshed = await client.post(f"{base}/datasets/{dataset_id}/refresh")
    assert refreshed.status_code == 202, refreshed.text
    assert refreshed.json()["version"] == 2
    again = await client.post(f"{base}/datasets/{dataset_id}/refresh")
    assert again.status_code == 409, "one refresh at a time"
    await queue.drain()
    version = (await client.get(f"{base}/datasets/{dataset_id}")).json()["latest_version"]
    assert (version["version"], version["status"], version["row_count"]) == (2, "ready", 340)

    upload = await client.post(
        f"{base}/datasets/{dataset_id}/versions", files={"file": ("x.csv", b"a,b\n1,2\n")}
    )
    assert upload.status_code == 409

    # A source that breaks fails the refresh with a readable reason; the last good data stays in use.
    await source_db.execute(f"DROP TABLE {SCHEMA}.orders")
    await client.post(f"{base}/datasets/{dataset_id}/refresh")
    await queue.drain()
    dataset = (await client.get(f"{base}/datasets/{dataset_id}")).json()
    assert (dataset["latest_version"]["version"], dataset["latest_version"]["status"]) == (2, "ready")
    assert dataset["newer_version"]["status"] == "failed"
    assert "doesn't exist" in dataset["newer_version"]["error"]
    listed = next(d for d in (await client.get(f"{base}/datasets")).json() if d["id"] == dataset_id)
    assert (listed["latest_version"]["version"], listed["newer_version"]["version"]) == (2, 3)
    run = await client.post(f"{base}/runs", json={"dataset_id": dataset_id})
    assert run.status_code == 202, "analyses keep working on the last good data"
    assert run.json()["dataset_version_id"] == dataset["latest_version"]["id"]

    # Deleting the connection keeps the dataset, which can then no longer refresh.
    assert (await client.delete(f"{base}/connections/{connection['id']}")).status_code == 204
    dataset = (await client.get(f"{base}/datasets/{dataset_id}")).json()
    assert dataset["source"]["connection_id"] is None
    assert dataset["source"]["description"] == "custom query"
    gone = await client.post(f"{base}/datasets/{dataset_id}/refresh")
    assert gone.status_code == 409
    assert "deleted" in gone.json()["detail"]


async def test_secrets_are_encrypted_and_never_returned(
    client: httpx.AsyncClient, source_db: asyncpg.Connection, register: Any, first_workspace: Any
) -> None:
    ws = await _workspace(client, register, first_workspace, "pg-secrets@example.com")
    base = f"/api/v1/workspaces/{ws}/connections"
    wrong = (await client.post(f"{base}/check", json={"config": POSTGRES_NO_SSL, "secret": "nope"})).json()
    assert wrong == {"ok": False, "message": "The database rejected the user name or password for cortexbi."}

    connection = await _create(client, ws, name="Warehouse", config=POSTGRES_NO_SSL, secret=OWNER)
    engine = create_async_engine(OWNER_URL)
    async with engine.connect() as db:
        stored = (await db.execute(text("SELECT secret, config::text FROM connections"))).one()
    await engine.dispose()
    assert stored.secret != OWNER
    assert OWNER not in stored.secret
    assert "secret" not in json.loads(stored.config)

    # Trying edited settings without retyping the password uses the saved one.
    saved = {"config": POSTGRES_NO_SSL, "connection_id": connection["id"]}
    assert (await client.post(f"{base}/check", json=saved)).json()["ok"] is True

    renamed = (await client.patch(f"{base}/{connection['id']}", json={"name": "Main warehouse"})).json()
    assert (renamed["name"], renamed["has_secret"]) == ("Main warehouse", True)

    # The edit form always sends the settings: unchanged ones keep the last check, changed ones clear it.
    assert (await client.post(f"{base}/{connection['id']}/check")).json()["ok"] is True
    same = {"name": "Warehouse", "config": POSTGRES_NO_SSL}
    assert (await client.patch(f"{base}/{connection['id']}", json=same)).json()["last_checked_at"] is not None
    moved = {"config": {**POSTGRES_NO_SSL, "database": "elsewhere"}}
    assert (await client.patch(f"{base}/{connection['id']}", json=moved)).json()["last_checked_at"] is None
    mongo = {"kind": "mongodb", "host": "db.example.com"}
    other_kind = await client.patch(f"{base}/{connection['id']}", json={"config": mongo})
    assert other_kind.status_code == 422
    assert other_kind.json()["type"].endswith("/invalid_connection")

    # Settings that don't sign in keep no secret, even if one is sent.
    rest = await _create(
        client,
        ws,
        name="Open data",
        config={"kind": "rest", "base_url": "https://api.example.com"},
        secret="unused",  # noqa: S106 - a placeholder that must be dropped
    )
    assert rest["has_secret"] is False
    leaky = {"kind": "rest", "base_url": "https://api.example.com/v1?api_key=abc"}
    refused = await client.post(base, json={"name": "Leaky", "config": leaky})
    assert refused.status_code == 422
    assert "looks like a credential" in refused.text


async def test_private_and_metadata_addresses_are_refused_by_default(
    client: httpx.AsyncClient, services: Services, register: Any, first_workspace: Any
) -> None:
    assert services.settings.connector_allow_private_hosts is False
    ws = await _workspace(client, register, first_workspace, "ssrf@example.com")
    base = f"/api/v1/workspaces/{ws}/connections"
    probes = [
        {"config": POSTGRES_NO_SSL, "secret": OWNER},  # localhost
        {"config": {**POSTGRES_NO_SSL, "host": "169.254.169.254"}, "secret": OWNER},
        {"config": {"kind": "mongodb", "host": "127.0.0.1"}},
        {"config": {"kind": "rest", "base_url": "https://169.254.169.254/latest/meta-data"}},
        {"config": {"kind": "rest", "base_url": "https://localhost:8000"}},
    ]
    for probe in probes:
        answer = (await client.post(f"{base}/check", json=probe)).json()
        assert answer["ok"] is False, probe
        assert "private or local network" in answer["message"], answer
    plain_http = {"config": {"kind": "rest", "base_url": "http://api.example.com"}}
    assert "https://" in (await client.post(f"{base}/check", json=plain_http)).json()["message"]


async def test_scheduled_runs_refresh_connected_datasets_first(
    client: httpx.AsyncClient,
    queue: InlineQueue,
    services: Services,
    source_db: asyncpg.Connection,
    register: Any,
    first_workspace: Any,
) -> None:
    ws = await _workspace(client, register, first_workspace, "pg-schedule@example.com")
    base = f"/api/v1/workspaces/{ws}"
    connection = await _create(client, ws, name="Warehouse", config=POSTGRES_NO_SSL, secret=OWNER)
    imported = await client.post(
        f"{base}/datasets/connected",
        json={
            "connection_id": connection["id"],
            "query": {"kind": "postgres", "table": f"{SCHEMA}.orders"},
            "name": "Orders",
        },
    )
    dataset_id = imported.json()["id"]
    await queue.drain()
    await client.put(f"{base}/datasets/{dataset_id}/schedule", json={"frequency": "daily"})

    async def make_due() -> None:
        async with services.sessions() as session:
            await session.execute(
                update(AnalysisSchedule).values(next_run_at=utcnow() - timedelta(minutes=1))
            )
            await session.commit()

    await _add_orders(source_db, 25, start=300)
    await make_due()
    assert await run_due_schedules(services) == 1
    await queue.drain()
    dataset = (await client.get(f"{base}/datasets/{dataset_id}")).json()
    assert (dataset["latest_version"]["version"], dataset["latest_version"]["row_count"]) == (2, 325)
    runs = (await client.get(f"{base}/runs")).json()
    assert len(runs) == 1
    assert runs[0]["status"] == "succeeded"
    assert runs[0]["dataset_version_id"] == dataset["latest_version"]["id"], (
        "the analysis used the fresh pull"
    )

    # If the pull fails, the run is skipped and an alert says why.
    await source_db.execute(f"ALTER TABLE {SCHEMA}.orders RENAME TO orders_old")
    await make_due()
    assert await run_due_schedules(services) == 1
    await queue.drain()
    assert len((await client.get(f"{base}/runs")).json()) == 1
    alerts = (await client.get(f"{base}/alerts")).json()["items"]
    system = [a for a in alerts if a["kind"] == "system"]
    assert len(system) == 1
    assert "couldn't refresh" in system[0]["title"]
    assert "doesn't exist" in system[0]["body"]
    await source_db.execute(f"ALTER TABLE {SCHEMA}.orders_old RENAME TO orders")


async def test_mongodb_and_rest_sources_import(
    client: httpx.AsyncClient, queue: InlineQueue, services: Services, register: Any, first_workspace: Any
) -> None:
    services.settings.connector_allow_private_hosts = True
    mongo: Any = mongomock.MongoClient()
    frame = retail_sales(rows=120).frame
    mongo.shop.orders.insert_many(frame.to_dict("records"))
    services.mongo_factory = lambda *args, **kwargs: mongo

    calls: list[httpx.Request] = []

    def api(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        page = int(request.url.params.get("page", "1"))
        rows = frame.iloc[(page - 1) * 60 : page * 60].to_dict("records")
        following = f"/v1/orders?page={page + 1}" if page < 2 else None
        return httpx.Response(200, json={"data": rows, "links": {"next": following}})

    services.http_transport = httpx.MockTransport(api)

    ws = await _workspace(client, register, first_workspace, "nosql@example.com")
    base = f"/api/v1/workspaces/{ws}"
    shop = await _create(
        client, ws, name="Shop", config={"kind": "mongodb", "host": "localhost", "database": "shop"}
    )
    assert (await client.get(f"{base}/connections/{shop['id']}/sources")).json()["items"] == ["shop.orders"]
    rest = await _create(
        client,
        ws,
        name="Orders API",
        config={"kind": "rest", "base_url": "https://api.example.com", "auth": "bearer"},
        secret="tok-secret-123",  # noqa: S106 - a fake API's token
    )
    queries = [
        (shop["id"], {"kind": "mongodb", "collection": "orders", "filter": {"region": "North"}}),
        (
            rest["id"],
            {"kind": "rest", "path": "/v1/orders", "records_path": "data", "next_path": "links.next"},
        ),
    ]
    for connection_id, query in queries:
        imported = await client.post(
            f"{base}/datasets/connected",
            json={"connection_id": connection_id, "query": query, "name": "Orders"},
        )
        assert imported.status_code == 202, imported.text
    await queue.drain()
    datasets = {d["source"]["kind"]: d for d in (await client.get(f"{base}/datasets")).json()}
    north = int((frame["region"] == "North").sum())
    assert datasets["mongodb"]["latest_version"]["row_count"] == north
    assert datasets["rest"]["latest_version"]["row_count"] == 120
    assert datasets["rest"]["latest_version"]["status"] == "ready"
    assert all(c.headers["authorization"] == "Bearer tok-secret-123" for c in calls)
    assert len(calls) == 2, "followed one next-page link"
    listed = await client.get(f"{base}/connections")
    assert "tok-secret-123" not in listed.text

    wrong_kind = await client.post(
        f"{base}/datasets/connected",
        json={"connection_id": shop["id"], "query": {"kind": "rest", "path": "/x"}, "name": "Mixed"},
    )
    assert wrong_kind.status_code == 422
    assert "for REST API, but the data source is MongoDB" in wrong_kind.json()["detail"]


async def test_roles_and_tenancy(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    services: Services,
    register: Any,
    first_workspace: Any,
) -> None:
    ws = await _workspace(client, register, first_workspace, "owner-sources@example.com")
    base = f"/api/v1/workspaces/{ws}/connections"
    connection = await _create(
        client, ws, name="API", config={"kind": "rest", "base_url": "https://api.example.com"}
    )
    services.http_transport = httpx.MockTransport(lambda request: httpx.Response(200, json=[{"a": 1}]))

    viewer, editor = make_client(), make_client()
    await register(viewer, "viewer-sources@example.com")
    await register(editor, "editor-sources@example.com")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "viewer-sources@example.com"})
    await client.post(
        f"/api/v1/workspaces/{ws}/members", json={"email": "editor-sources@example.com", "role": "editor"}
    )
    assert (await viewer.get(base)).status_code == 403
    assert (await editor.get(base)).status_code == 200
    preview = await editor.post(f"{base}/{connection['id']}/preview", json={"query": {"kind": "rest"}})
    assert preview.status_code == 200, preview.text
    assert (await editor.post(f"{base}/{connection['id']}/check")).json()["ok"] is True
    new = {"name": "Mine", "config": {"kind": "rest", "base_url": "https://api.example.com"}}
    assert (await editor.post(base, json=new)).status_code == 403
    assert (await editor.patch(f"{base}/{connection['id']}", json={"name": "x"})).status_code == 403
    assert (await editor.delete(f"{base}/{connection['id']}")).status_code == 403
    assert (await editor.post(f"{base}/check", json={"config": new["config"]})).status_code == 403

    outsider = make_client()
    await register(outsider, "outsider-sources@example.com")
    other = await first_workspace(outsider)
    assert (await outsider.get(base)).status_code == 404
    assert (await outsider.get(f"/api/v1/workspaces/{other}/connections")).json() == []
    foreign = await outsider.post(
        f"/api/v1/workspaces/{other}/datasets/connected",
        json={"connection_id": connection["id"], "query": {"kind": "rest"}, "name": "Stolen"},
    )
    assert foreign.status_code == 404
    assert (
        await outsider.post(f"/api/v1/workspaces/{other}/connections/{connection['id']}/check")
    ).status_code == 404
