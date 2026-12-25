"""MongoDB sources: one collection, with an optional filter and projection.

Filters are MongoDB Extended JSON (``{"_id": {"$oid": "..."}}``, ``{"$date": "..."}``); a plain
24-character ``_id`` string is treated as an ObjectId, as in the original app. Operators that run
JavaScript on the server (``$where``, ``$function``, ``$accumulator``) are refused. PyMongo is
synchronous, so the async entry points run it in a worker thread.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from collections.abc import Callable
from typing import Any

import dns.exception
import dns.resolver
import pandas as pd
from bson import Decimal128, ObjectId, json_util
from pymongo import MongoClient
from pymongo.errors import (
    ConfigurationError,
    ExecutionTimeout,
    OperationFailure,
    PyMongoError,
    ServerSelectionTimeoutError,
)

from .base import ConnectorError, Limits, MongoConfig, MongoQuery
from .net import resolve_sync
from .records import records_to_frame

ClientFactory = Callable[..., Any]
FORBIDDEN_OPERATORS = frozenset({"$where", "$function", "$accumulator"})
SYSTEM_DATABASES = frozenset({"admin", "local", "config"})
MAX_COLLECTIONS = 500
CONNECT_TIMEOUT_MS = 15_000
_AUTH_FAILED, _UNAUTHORIZED = 18, 13


def _refuse_code(value: Any) -> None:
    if isinstance(value, dict):
        for key, inner in value.items():
            if key in FORBIDDEN_OPERATORS:
                raise ConnectorError(f"{key} isn't allowed: it runs code on the database server")
            _refuse_code(inner)
    elif isinstance(value, list):
        for inner in value:
            _refuse_code(inner)


def parse_filter(document: dict[str, Any]) -> dict[str, Any]:
    _refuse_code(document)
    try:
        parsed: dict[str, Any] = json_util.loads(json.dumps(document))
    except (TypeError, ValueError) as error:
        raise ConnectorError(f"The filter isn't valid MongoDB JSON: {error}") from error
    if isinstance(parsed.get("_id"), str) and ObjectId.is_valid(parsed["_id"]):
        parsed["_id"] = ObjectId(parsed["_id"])
    return parsed


def _plain(value: Any) -> Any:
    """BSON values as plain Python: ObjectIds as text, Decimal128 as float, nested values kept."""
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, Decimal128):
        return float(value.to_decimal())
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, (str, int, float, bool, dt.datetime)) or value is None:
        return value
    return str(value)


def _hosts(config: MongoConfig) -> list[tuple[str, int]]:
    if not config.srv:
        return [(config.host, config.port)]
    try:
        answers = dns.resolver.resolve(f"_mongodb._tcp.{config.host}", "SRV", lifetime=10)
    except dns.exception.DNSException as error:
        raise ConnectorError(f"Couldn't find the cluster {config.host}. Check the address.") from error
    return [(str(a.target).rstrip("."), int(a.port)) for a in answers]


def _client(
    config: MongoConfig, password: str | None, limits: Limits, factory: ClientFactory, *, allow_private: bool
) -> Any:
    for host, port in _hosts(config):
        resolve_sync(host, port, allow_private=allow_private)
    timeout_ms = int(limits.timeout_seconds * 1000)
    options: dict[str, Any] = {
        "username": config.user or None,
        "password": password or None,
        "authSource": config.auth_source,
        "tls": config.tls or config.srv,
        "serverSelectionTimeoutMS": min(timeout_ms, CONNECT_TIMEOUT_MS),
        "connectTimeoutMS": min(timeout_ms, CONNECT_TIMEOUT_MS),
        "socketTimeoutMS": timeout_ms,
        "appname": "cortexbi",
    }
    if config.srv:
        return factory(f"mongodb+srv://{config.host}/", **options)
    return factory(host=config.host, port=config.port, **options)


def _explain(error: BaseException, config: MongoConfig, limits: Limits) -> ConnectorError:  # noqa: PLR0911
    if isinstance(error, ConnectorError):
        return error
    if isinstance(error, OperationFailure) and error.code == _AUTH_FAILED:
        return ConnectorError("MongoDB rejected the user name or password.")
    if isinstance(error, OperationFailure) and error.code == _UNAUTHORIZED:
        return ConnectorError(
            f"The user {config.user} isn't allowed to read that ({error.details or error})."
        )
    if isinstance(error, ExecutionTimeout):
        return ConnectorError(
            f"The query took longer than {limits.timeout_seconds:g} seconds and was stopped."
        )
    if isinstance(error, ServerSelectionTimeoutError):
        return ConnectorError(
            f"Couldn't reach {config.host}. Check the address, and that the server accepts "
            "connections from CortexBI."
        )
    if isinstance(error, ConfigurationError):
        return ConnectorError(f"The connection settings don't work: {error}")
    if isinstance(error, PyMongoError):
        return ConnectorError(f"MongoDB returned an error: {error}")
    return ConnectorError(f"Couldn't read from MongoDB: {error}")


def fetch_sync(
    config: MongoConfig,
    password: str | None,
    query: MongoQuery,
    limits: Limits,
    *,
    allow_private: bool,
    factory: ClientFactory = MongoClient,
) -> pd.DataFrame:
    database = query.database or config.database
    if not database:
        raise ConnectorError("Choose which database the collection is in")
    criteria = parse_filter(query.filter)
    if query.projection:
        _refuse_code(query.projection)
    client = _client(config, password, limits, factory, allow_private=allow_private)
    try:
        cursor = (
            client[database][query.collection].find(criteria, query.projection or None).limit(limits.max_rows)
        )
        if hasattr(cursor, "max_time_ms"):
            cursor = cursor.max_time_ms(int(limits.timeout_seconds * 1000))
        records = [_plain(document) for document in cursor]
    except Exception as error:
        raise _explain(error, config, limits) from error
    finally:
        client.close()
    return records_to_frame(records, limits.max_rows)


def check_connection_sync(
    config: MongoConfig,
    password: str | None,
    limits: Limits,
    *,
    allow_private: bool,
    factory: ClientFactory = MongoClient,
) -> str:
    client = _client(config, password, limits, factory, allow_private=allow_private)
    try:
        client.admin.command("ping")
        version = client.server_info().get("version", "")
    except Exception as error:
        raise _explain(error, config, limits) from error
    finally:
        client.close()
    return f"Connected to MongoDB {version}.".replace(" .", ".")


def list_collections_sync(
    config: MongoConfig,
    password: str | None,
    limits: Limits,
    *,
    allow_private: bool,
    factory: ClientFactory = MongoClient,
) -> list[str]:
    client = _client(config, password, limits, factory, allow_private=allow_private)
    try:
        databases = (
            [config.database]
            if config.database
            else [d for d in client.list_database_names() if d not in SYSTEM_DATABASES]
        )
        names: list[str] = []
        for database in databases:
            names += [f"{database}.{c}" for c in sorted(client[database].list_collection_names())]
            if len(names) >= MAX_COLLECTIONS:
                break
    except Exception as error:
        raise _explain(error, config, limits) from error
    finally:
        client.close()
    return names[:MAX_COLLECTIONS]


async def fetch(
    config: MongoConfig,
    password: str | None,
    query: MongoQuery,
    limits: Limits,
    *,
    allow_private: bool,
    factory: ClientFactory = MongoClient,
) -> pd.DataFrame:
    return await asyncio.to_thread(
        fetch_sync, config, password, query, limits, allow_private=allow_private, factory=factory
    )


async def check_connection(
    config: MongoConfig,
    password: str | None,
    limits: Limits,
    *,
    allow_private: bool,
    factory: ClientFactory = MongoClient,
) -> str:
    return await asyncio.to_thread(
        check_connection_sync, config, password, limits, allow_private=allow_private, factory=factory
    )


async def list_collections(
    config: MongoConfig,
    password: str | None,
    limits: Limits,
    *,
    allow_private: bool,
    factory: ClientFactory = MongoClient,
) -> list[str]:
    return await asyncio.to_thread(
        list_collections_sync, config, password, limits, allow_private=allow_private, factory=factory
    )
