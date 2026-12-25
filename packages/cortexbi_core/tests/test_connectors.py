"""Connectors: network safety, record flattening, and each source kind against a real or fake server."""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import os
import socket
from collections.abc import AsyncIterator, Callable
from typing import Any

import asyncpg
import httpx
import mongomock
import pytest
from bson import Decimal128, ObjectId

from cortexbi_core import connectors
from cortexbi_core.connectors import (
    ConnectorError,
    Limits,
    MongoConfig,
    MongoQuery,
    Network,
    PostgresConfig,
    PostgresQuery,
    RestConfig,
    RestQuery,
    mongodb,
    net,
    postgres,
    rest,
)
from cortexbi_core.connectors.records import extract_records, records_to_frame

LIMITS = Limits(max_rows=1000, timeout_seconds=10)
OWNER = "cortexbi"  # the test database's owner; its password is the same


def _fake_dns(monkeypatch: pytest.MonkeyPatch, answers: dict[str, list[str]]) -> None:
    def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
        if host not in answers:
            raise socket.gaierror("not found")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in answers[host]]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


# ----------------------------------------------------------------------------------------- network


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("8.8.8.8", True),
        ("2606:4700:4700::1111", True),
        ("10.0.0.1", False),
        ("127.0.0.1", False),
        ("169.254.169.254", False),  # cloud metadata service
        ("192.168.1.10", False),
        ("100.64.0.1", False),  # carrier-grade NAT
        ("0.0.0.0", False),  # noqa: S104 - an address under test, not a bind
        ("224.0.0.1", False),
        ("::1", False),
        ("fd00::1", False),
        ("fe80::1", False),
        ("::ffff:127.0.0.1", False),  # IPv4-mapped loopback
    ],
)
def test_only_global_addresses_are_public(address: str, public: bool) -> None:
    assert net.is_public(ipaddress.ip_address(address)) is public


def test_hosts_resolving_to_private_addresses_are_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_dns(
        monkeypatch,
        {"db.example.com": ["93.184.216.34"], "sneaky.example.com": ["93.184.216.34", "10.1.2.3"]},
    )
    assert net.resolve_sync("db.example.com", 5432, allow_private=False) == ["93.184.216.34"]
    with pytest.raises(net.BlockedAddressError, match="private or local"):
        net.resolve_sync("sneaky.example.com", 5432, allow_private=False)  # one bad answer is enough
    with pytest.raises(net.BlockedAddressError):
        net.resolve_sync("169.254.169.254", 80, allow_private=False)
    assert net.resolve_sync("10.1.2.3", 80, allow_private=True) == ["10.1.2.3"]
    with pytest.raises(ConnectorError, match="Couldn't find the host"):
        net.resolve_sync("missing.example.com", 80, allow_private=False)


async def test_http_connections_are_pinned_to_the_checked_address(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_dns(monkeypatch, {"api.example.com": ["93.184.216.34"], "inside.example.com": ["192.168.0.5"]})
    backend = net.PinnedBackend(allow_private=False)
    dialled: list[str] = []

    async def connect_tcp(host: str, port: int, **kwargs: Any) -> Any:
        dialled.append(host)
        return "stream"

    monkeypatch.setattr(backend._inner, "connect_tcp", connect_tcp)
    stream: Any = await backend.connect_tcp("api.example.com", 443)
    assert stream == "stream"
    assert dialled == ["93.184.216.34"]  # the checked address, not a fresh lookup
    with pytest.raises(net.BlockedAddressError):
        await backend.connect_tcp("inside.example.com", 443)
    assert dialled == ["93.184.216.34"], "a blocked host is never dialled"
    assert isinstance(net.safe_transport(), httpx.AsyncHTTPTransport)


def test_urls_must_be_https_without_credentials() -> None:
    net.check_url(httpx.URL("https://api.example.com/v1"), allow_http=False)
    with pytest.raises(ConnectorError, match="https://"):
        net.check_url(httpx.URL("http://api.example.com"), allow_http=False)
    net.check_url(httpx.URL("http://localhost:8000"), allow_http=True)
    with pytest.raises(ConnectorError, match="credentials"):
        net.check_url(httpx.URL("https://user:pass@api.example.com"), allow_http=False)


# ----------------------------------------------------------------------------------------- records


def test_records_are_found_and_flattened() -> None:
    payload = {
        "meta": {"total": 2},
        "result": {"items": [{"id": 1, "customer": {"name": "Ada"}, "tags": ["a"]}]},
    }
    assert extract_records(payload, "result.items") == payload["result"]["items"]  # type: ignore[index]
    assert extract_records({"data": [1, 2]}) == [1, 2]  # a well-known key
    assert extract_records({"id": 7}) == [{"id": 7}]  # a single object
    assert extract_records(payload, "result.missing") == []
    frame = records_to_frame(extract_records(payload, "result.items"), max_rows=10)
    assert list(frame.columns) == ["id", "tags", "customer__name"]
    assert frame.loc[0, "tags"] == '["a"]'
    assert records_to_frame([], max_rows=10).empty


# ---------------------------------------------------------------------------------------- postgres


@pytest.mark.parametrize(
    ("sql", "problem"),
    [
        ("WITH gone AS (DELETE FROM orders RETURNING *) SELECT * FROM gone", "DELETE"),
        ("SELECT * INTO copy_of_orders FROM orders", "INTO"),
        ("SELECT * FROM orders FOR UPDATE", "LOCK"),
        ("SELECT 1; SELECT 2", "exactly one"),
        ("SELECT pg_read_file('/etc/passwd')", "pg_read_file"),
        ("SELECT query_to_xml('delete from orders', true, true, '')", "query_to_xml"),
        ("COPY orders TO '/tmp/orders.csv'", "Only SELECT"),
        ("DROP TABLE orders", "Only SELECT"),
        ("SELEC * FRM orders", "Only SELECT"),  # a typo sqlglot reads as an alias: still refused
        ("SELECT * FROM (", "Couldn't read the query"),
    ],
)
def test_only_single_read_only_selects_pass(sql: str, problem: str) -> None:
    with pytest.raises(ConnectorError, match=problem):
        postgres.check_query(sql)


def test_reading_queries_and_tables_pass() -> None:
    sql = "SELECT o.region, sum(o.revenue) FROM sales.orders o GROUP BY 1 UNION ALL SELECT 'x', 0;"
    assert postgres.check_query(sql) == sql.rstrip(";")
    assert postgres.table_query("public.orders") == 'SELECT * FROM "public"."orders"'
    assert postgres.table_query('we"ird') == 'SELECT * FROM "we""ird"'
    with pytest.raises(ConnectorError):
        postgres.table_query("a.b.c")


PG_HOST, _, PG_PORT = os.environ.get("CORTEXBI_TEST_PG", "localhost:5433").partition(":")
PG = PostgresConfig(
    host=PG_HOST, port=int(PG_PORT or 5432), database="cortexbi_test", user="cortexbi", ssl="disable"
)


@pytest.fixture(scope="module")
async def sample_table() -> AsyncIterator[None]:
    try:
        connection = await asyncpg.connect(
            host=PG.host, port=PG.port, user=OWNER, password=OWNER, database="cortexbi_test"
        )
    except OSError as error:  # pragma: no cover - environment guard
        pytest.skip(f"Postgres not reachable at {PG.host}:{PG.port}: {error}")
    await connection.execute(
        """
        DROP SCHEMA IF EXISTS connector_sample CASCADE;
        CREATE SCHEMA connector_sample;
        CREATE SEQUENCE connector_sample.ticket;
        CREATE TABLE connector_sample.orders (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            ordered_on date NOT NULL,
            region text NOT NULL,
            revenue numeric(12, 2) NOT NULL,
            details jsonb
        );
        INSERT INTO connector_sample.orders (ordered_on, region, revenue, details)
        SELECT date '2025-01-01' + i, (ARRAY['North', 'South'])[1 + i % 2], 100 + i * 1.5,
               '{"channel": "web"}'
        FROM generate_series(0, 49) AS i;
        """
    )
    yield
    await connection.execute("DROP SCHEMA connector_sample CASCADE")
    await connection.close()


async def test_postgres_reads_a_table_and_a_query(sample_table: None) -> None:
    frame = await postgres.fetch(
        PG, OWNER, PostgresQuery(table="connector_sample.orders"), LIMITS, allow_private=True
    )
    assert frame.shape == (50, 5)
    assert frame["revenue"].dtype.kind == "f"  # numeric -> float, not Decimal objects
    assert isinstance(frame.loc[0, "id"], str)  # uuid
    assert isinstance(frame.loc[0, "details"], str)  # jsonb

    query = PostgresQuery(
        sql="SELECT region, sum(revenue) AS revenue FROM connector_sample.orders GROUP BY region"
    )
    totals = await postgres.fetch(PG, OWNER, query, LIMITS, allow_private=True)
    assert sorted(totals["region"]) == ["North", "South"]

    capped = await postgres.fetch(
        PG, OWNER, PostgresQuery(table="connector_sample.orders"), Limits(max_rows=7), allow_private=True
    )
    assert len(capped) == 7

    assert "connector_sample.orders" in await postgres.list_tables(PG, OWNER, LIMITS, allow_private=True)
    assert (await postgres.check_connection(PG, OWNER, LIMITS, allow_private=True)).startswith(
        "Connected to PostgreSQL"
    )


async def test_postgres_stays_read_only_and_explains_failures(sample_table: None) -> None:
    async def failure(query: PostgresQuery, *, password: str = OWNER, limits: Limits = LIMITS) -> str:
        with pytest.raises(ConnectorError) as caught:
            await postgres.fetch(PG, password, query, limits, allow_private=True)
        return str(caught.value)

    # Passes the static check, so the read-only transaction is what stops it.
    assert "only reads" in await failure(PostgresQuery(sql="SELECT nextval('connector_sample.ticket')"))
    slow = PostgresQuery(sql="SELECT count(*) FROM generate_series(1, 500000000)")
    assert "took longer than 0.5 seconds" in await failure(slow, limits=Limits(timeout_seconds=0.5))
    assert "user name or password" in await failure(
        PostgresQuery(table="connector_sample.orders"), password=OWNER + "-wrong"
    )
    assert "doesn't exist" in await failure(PostgresQuery(table="connector_sample.nope"))
    with pytest.raises(net.BlockedAddressError):  # refused before any connection is made
        await postgres.fetch(PG, OWNER, PostgresQuery(table="x"), LIMITS, allow_private=False)


# ----------------------------------------------------------------------------------------- mongodb


@pytest.fixture
def mongo() -> Callable[..., Any]:
    client: Any = mongomock.MongoClient()
    client.shop.orders.insert_many(
        [
            {
                "_id": ObjectId("65f000000000000000000001"),
                "customer": {"name": "Ada", "tier": "gold"},
                "items": ["a", "b"],
                "total": Decimal128("19.99"),
                "placed": dt.datetime(2025, 3, 1),
            },
            {
                "_id": ObjectId("65f000000000000000000002"),
                "customer": {"name": "Lin"},
                "total": Decimal128("5.00"),
            },
        ]
    )
    client.shop.events.insert_one({"kind": "visit"})

    def factory(*args: Any, **kwargs: Any) -> Any:
        return client

    return factory


MONGO = MongoConfig(host="localhost", database="shop")


def test_mongodb_reads_and_flattens_documents(mongo: Callable[..., Any]) -> None:
    query = MongoQuery(collection="orders")
    frame = mongodb.fetch_sync(MONGO, None, query, LIMITS, allow_private=True, factory=mongo)
    assert frame.loc[0, "_id"] == "65f000000000000000000001"
    assert frame.loc[0, "customer__name"] == "Ada"
    assert frame.loc[0, "items"] == '["a", "b"]'
    assert frame["total"].tolist() == [19.99, 5.0]

    by_id = MongoQuery(collection="orders", filter={"_id": "65f000000000000000000002"})  # plain id string
    assert mongodb.fetch_sync(MONGO, None, by_id, LIMITS, allow_private=True, factory=mongo)[
        "customer__name"
    ].tolist() == ["Lin"]
    extended = MongoQuery(collection="orders", filter={"_id": {"$oid": "65f000000000000000000001"}})
    assert len(mongodb.fetch_sync(MONGO, None, extended, LIMITS, allow_private=True, factory=mongo)) == 1
    capped = mongodb.fetch_sync(MONGO, None, query, Limits(max_rows=1), allow_private=True, factory=mongo)
    assert len(capped) == 1

    assert mongodb.list_collections_sync(MONGO, None, LIMITS, allow_private=True, factory=mongo) == [
        "shop.events",
        "shop.orders",
    ]
    assert mongodb.check_connection_sync(MONGO, None, LIMITS, allow_private=True, factory=mongo).startswith(
        "Connected to MongoDB"
    )


def test_mongodb_refuses_server_side_code_and_private_hosts(mongo: Callable[..., Any]) -> None:
    for criteria in ({"$where": "sleep(1000)"}, {"$or": [{"a": 1}, {"$where": "true"}]}):
        with pytest.raises(ConnectorError, match="runs code"):
            mongodb.fetch_sync(
                MONGO,
                None,
                MongoQuery(collection="orders", filter=criteria),
                LIMITS,
                allow_private=True,
                factory=mongo,
            )
    with pytest.raises(ConnectorError, match="database"):
        mongodb.fetch_sync(
            MongoConfig(host="localhost"),
            None,
            MongoQuery(collection="orders"),
            LIMITS,
            allow_private=True,
            factory=mongo,
        )
    with pytest.raises(net.BlockedAddressError):
        mongodb.fetch_sync(
            MONGO, None, MongoQuery(collection="orders"), LIMITS, allow_private=False, factory=mongo
        )


# -------------------------------------------------------------------------------------------- rest


class FakeAPI:
    """A tiny API: each path maps to (status, body or a callable, extra headers)."""

    def __init__(self, routes: dict[str, tuple[int, Any, dict[str, str]]]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = f"{request.url.host}{request.url.path}"
        status, body, headers = self.routes.get(key, (404, {"error": "not found"}, {}))
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return httpx.Response(status, content=content, headers=headers)

    def network(self, **kwargs: Any) -> dict[str, Any]:
        return {"allow_private": False, "allow_http": False, "transport": httpx.MockTransport(self), **kwargs}


def test_rest_addresses_combine_base_path_and_parameters() -> None:
    config = RestConfig(base_url="https://api.example.com/v1?format=json")
    url = rest.request_url(config, RestQuery(path="orders?status=paid", params={"limit": "10"}))
    assert str(url) == "https://api.example.com/v1/orders?format=json&status=paid&limit=10"
    assert str(rest.request_url(config, RestQuery())) == "https://api.example.com/v1?format=json"


async def test_rest_follows_next_page_links_on_the_same_site() -> None:
    api = FakeAPI(
        {
            "api.example.com/v1/orders": (
                200,
                {"data": {"items": [{"id": 1}, {"id": 2}]}, "next": "/v1/orders/p2"},
                {},
            ),
            "api.example.com/v1/orders/p2": (200, {"data": {"items": [{"id": 3}]}, "next": None}, {}),
        }
    )
    config = RestConfig(base_url="https://api.example.com/v1", auth="bearer")
    query = RestQuery(path="orders", records_path="data.items", next_path="next")
    frame = await rest.fetch(config, "tok-123", query, LIMITS, **api.network())
    assert frame["id"].tolist() == [1, 2, 3]
    assert all(r.headers["authorization"] == "Bearer tok-123" for r in api.requests)

    api.routes["api.example.com/v1/orders/p2"] = (
        200,
        {"data": {"items": [{"id": 3}]}, "next": "https://evil.example/x"},
        {},
    )
    with pytest.raises(ConnectorError, match="different site"):
        await rest.fetch(config, "tok-123", query, LIMITS, **api.network())
    one_page = await rest.fetch(config, "tok-123", query, Limits(max_pages=1), **api.network())
    assert len(one_page) == 2


async def test_rest_keeps_credentials_private() -> None:
    api = FakeAPI(
        {
            "api.example.com/hop": (302, b"", {"location": "https://other.example.com/data"}),
            "other.example.com/data": (200, [{"id": 1}], {}),
            "api.example.com/secure": (401, {"error": "nope"}, {}),
        }
    )
    config = RestConfig(base_url="https://api.example.com", auth="header", auth_header="X-API-Key")
    frame = await rest.fetch(config, "key-xyz", RestQuery(path="hop"), LIMITS, **api.network())
    assert len(frame) == 1
    first, second = api.requests
    assert first.headers["x-api-key"] == "key-xyz"
    assert "x-api-key" not in second.headers  # not sent across hosts

    with pytest.raises(ConnectorError) as caught:
        await rest.fetch(
            config, "key-xyz", RestQuery(path="secure", params={"account": "in-url"}), LIMITS, **api.network()
        )
    assert "HTTP 401" in str(caught.value)
    assert "in-url" not in str(caught.value)  # no query string in messages
    with pytest.raises(ConnectorError, match="API key or password"):
        await rest.fetch(config, None, RestQuery(path="hop"), LIMITS, **api.network())


async def test_rest_rejects_bad_answers_and_plain_http() -> None:
    api = FakeAPI(
        {
            "api.example.com/html": (200, b"<html>hello</html>", {}),
            "api.example.com/big": (200, [{"blob": "x" * 5000}], {}),
            "api.example.com/loop": (302, b"", {"location": "/loop"}),
        }
    )
    config = RestConfig(base_url="https://api.example.com")
    with pytest.raises(ConnectorError, match="didn't return JSON"):
        await rest.fetch(config, None, RestQuery(path="html"), LIMITS, **api.network())
    with pytest.raises(ConnectorError, match="more data"):
        await rest.fetch(config, None, RestQuery(path="big"), Limits(max_bytes=1000), **api.network())
    with pytest.raises(ConnectorError, match="too many"):
        await rest.fetch(config, None, RestQuery(path="loop"), LIMITS, **api.network())
    plain = RestConfig(base_url="http://api.example.com")
    with pytest.raises(ConnectorError, match="https://"):
        await rest.fetch(plain, None, RestQuery(path="html"), LIMITS, **api.network())


async def test_rest_check_treats_not_found_as_reached() -> None:
    api = FakeAPI({"api.example.com/": (200, {"results": [{"id": 1}, {"id": 2}]}, {})})
    reached = await rest.check_connection(
        RestConfig(base_url="https://api.example.com/v2"), None, LIMITS, **api.network()
    )
    assert reached.startswith("Reached api.example.com")
    found = await rest.check_connection(
        RestConfig(base_url="https://api.example.com/"), None, LIMITS, **api.network()
    )
    assert found == "Connected. The base address returned 2 records."


async def test_dispatch_checks_that_query_and_source_match(mongo: Callable[..., Any]) -> None:
    network = Network(allow_private=True, mongo_factory=mongo)
    frame = await connectors.fetch(MONGO, None, MongoQuery(collection="orders"), LIMITS, network)
    assert len(frame) == 2
    with pytest.raises(ConnectorError, match="for PostgreSQL, but the source is MongoDB"):
        await connectors.fetch(MONGO, None, PostgresQuery(table="x"), LIMITS, network)
    parsed = connectors.QUERY.validate_python({"kind": "rest", "path": "/v1/orders"})
    assert isinstance(parsed, RestQuery)


async def test_rest_sends_an_address_key_only_to_its_own_host_and_supports_post() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/hop":
            return httpx.Response(302, headers={"location": "https://cdn.example.net/data"})
        if request.url.path == "/search":
            assert request.method == "POST"
            return httpx.Response(200, json={"hits": [json.loads(request.content)]})
        return httpx.Response(200, json=[{"ok": True}])

    network: dict[str, Any] = {
        "allow_private": False,
        "allow_http": False,
        "transport": httpx.MockTransport(handler),
    }
    config = RestConfig(base_url="https://api.example.com", auth="query", auth_param="api_key")
    await rest.fetch(config, "k-1", RestQuery(path="hop"), LIMITS, **network)
    assert seen[0].url.params["api_key"] == "k-1"
    assert "api_key" not in seen[1].url.params  # the redirect went to another host

    search = RestQuery(path="search", method="POST", body={"region": "North"}, records_path="hits")
    frame = await rest.fetch(config, "k-1", search, LIMITS, **network)
    assert frame.to_dict("records") == [{"region": "North"}]


@pytest.mark.parametrize(
    ("settings", "problem"),
    [
        ({"base_url": "https://api.example.com/v1?api_key=abc"}, "looks like a credential"),
        (
            {"base_url": "https://api.example.com", "headers": {"X-Api-Token": "abc"}},
            "looks like a credential",
        ),
        ({"base_url": "https://api.example.com", "auth": "query"}, "address parameter"),
    ],
)
def test_rest_settings_keep_credentials_out_of_plain_text(settings: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        RestConfig(**settings)


def test_rest_queries_keep_credentials_out_of_parameters() -> None:
    with pytest.raises(ValueError, match="looks like a credential"):
        RestQuery(path="orders?access_token=abc")
    with pytest.raises(ValueError, match="looks like a credential"):
        RestQuery(params={"apiKey": "abc"})
    with pytest.raises(ValueError, match="only sent with POST"):
        RestQuery(body={"a": 1})
    assert RestQuery(path="/v1/search", method="POST").describe() == "POST /v1/search"
