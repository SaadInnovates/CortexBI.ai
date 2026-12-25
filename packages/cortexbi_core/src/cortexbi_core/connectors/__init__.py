"""Data connectors: read a table from PostgreSQL, MongoDB or a REST API into a DataFrame.

The API stores a connection's settings and encrypted secret, and a dataset's query; the worker calls
:func:`fetch` and ingests the result exactly like an uploaded file. Every connector only reaches
public hosts unless :class:`Network` allows private ones (local development and tests).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx
import pandas as pd
from pydantic import TypeAdapter
from pymongo import MongoClient

from . import mongodb, postgres, rest
from .base import (
    KIND_LABELS,
    KINDS,
    ConnectionConfig,
    ConnectorError,
    Kind,
    Limits,
    MongoConfig,
    MongoQuery,
    PostgresConfig,
    PostgresQuery,
    RestConfig,
    RestQuery,
    SourceQuery,
)
from .net import BlockedAddressError, safe_transport

__all__ = [
    "CONFIG",
    "KINDS",
    "KIND_LABELS",
    "QUERY",
    "BlockedAddressError",
    "ConnectionConfig",
    "ConnectorError",
    "Kind",
    "Limits",
    "MongoConfig",
    "MongoQuery",
    "Network",
    "PostgresConfig",
    "PostgresQuery",
    "RestConfig",
    "RestQuery",
    "SourceQuery",
    "check",
    "fetch",
    "list_sources",
    "safe_transport",
]

CONFIG: TypeAdapter[ConnectionConfig] = TypeAdapter(ConnectionConfig)
QUERY: TypeAdapter[SourceQuery] = TypeAdapter(SourceQuery)


@dataclass(frozen=True, slots=True)
class Network:
    """Where connectors may connect. Production uses the defaults; tests swap in fakes."""

    allow_private: bool = False
    allow_http: bool = False
    transport: httpx.AsyncBaseTransport | None = None  # REST; None means the real network, checked
    mongo_factory: mongodb.ClientFactory = field(default=MongoClient)


async def fetch(
    config: ConnectionConfig, secret: str | None, query: SourceQuery, limits: Limits, network: Network
) -> pd.DataFrame:
    if isinstance(config, PostgresConfig) and isinstance(query, PostgresQuery):
        return await postgres.fetch(config, secret, query, limits, allow_private=network.allow_private)
    if isinstance(config, MongoConfig) and isinstance(query, MongoQuery):
        return await mongodb.fetch(
            config, secret, query, limits, allow_private=network.allow_private, factory=network.mongo_factory
        )
    if isinstance(config, RestConfig) and isinstance(query, RestQuery):
        return await rest.fetch(
            config,
            secret,
            query,
            limits,
            allow_private=network.allow_private,
            allow_http=network.allow_http,
            transport=network.transport,
        )
    raise ConnectorError(
        f"This query is for {KIND_LABELS[query.kind]}, but the source is {KIND_LABELS[config.kind]}"
    )


async def check(config: ConnectionConfig, secret: str | None, limits: Limits, network: Network) -> str:
    """Connect once and describe what was found, or raise :class:`ConnectorError` saying what went wrong."""
    if isinstance(config, PostgresConfig):
        return await postgres.check_connection(config, secret, limits, allow_private=network.allow_private)
    if isinstance(config, MongoConfig):
        return await mongodb.check_connection(
            config, secret, limits, allow_private=network.allow_private, factory=network.mongo_factory
        )
    return await rest.check_connection(
        config,
        secret,
        limits,
        allow_private=network.allow_private,
        allow_http=network.allow_http,
        transport=network.transport,
    )


async def list_sources(
    config: ConnectionConfig, secret: str | None, limits: Limits, network: Network
) -> list[str]:
    """Tables (PostgreSQL) or ``database.collection`` names (MongoDB) to pick from; REST has none."""
    if isinstance(config, PostgresConfig):
        return await postgres.list_tables(config, secret, limits, allow_private=network.allow_private)
    if isinstance(config, MongoConfig):
        return await mongodb.list_collections(
            config, secret, limits, allow_private=network.allow_private, factory=network.mongo_factory
        )
    return []
