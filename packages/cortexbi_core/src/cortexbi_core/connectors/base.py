"""Shared pieces for data connectors: the error type, limits, and typed source settings and queries.

A *connection* holds where a source lives and how to log in (its settings below, plus one secret: a
password or an API token, stored encrypted by the API). A *query* says which data to read from it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

Kind = Literal["postgres", "mongodb", "rest"]
KINDS: tuple[Kind, ...] = ("postgres", "mongodb", "rest")
KIND_LABELS: dict[str, str] = {"postgres": "PostgreSQL", "mongodb": "MongoDB", "rest": "REST API"}


class ConnectorError(Exception):
    """A problem reaching or reading a source. The message is written for the person who set it up."""


@dataclass(frozen=True, slots=True)
class Limits:
    max_rows: int = 1_000_000
    max_bytes: int = 100 * 1024 * 1024  # the most a REST source may send, all pages together
    timeout_seconds: float = 30.0
    max_pages: int = 20


_HOST = re.compile(r"^[A-Za-z0-9._\-]+$|^\[?[0-9A-Fa-f:.]+\]?$")  # a host name or an IP; no scheme or path
_HEADER_NAME = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")
# Credentials go in the connection's encrypted secret, never in plain headers; the rest are managed by HTTP.
_RESERVED_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "host",
        "content-length",
        "transfer-encoding",
        "connection",
    }
)
MAX_HEADERS = 10
# Names that usually carry a credential: those values belong in the encrypted secret, not in plain settings.
_CREDENTIAL_NAME = re.compile(
    r"key|token|secret|passw|auth|session|signature|credential|cookie", re.IGNORECASE
)
_PARAM_NAME = re.compile(r"^[A-Za-z0-9_.\-\[\]]{1,64}$")


class _Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


def _host(value: str) -> str:
    if not _HOST.match(value):
        raise ValueError("Enter only the host name, like db.example.com (no http:// or path)")
    return value


Host = Annotated[str, Field(min_length=1, max_length=255), AfterValidator(_host)]


def _no_credential_params(names: list[str], where: str) -> None:
    for name in names:
        if _CREDENTIAL_NAME.search(name):
            raise ValueError(
                f"{name} looks like a credential. Remove it from the {where} and choose "
                '"API key in the address" as the sign-in, so the key is stored encrypted'
            )


def _header_name(name: str) -> str:
    if not _HEADER_NAME.match(name):
        raise ValueError(f"{name!r} isn't a valid header name")
    if name.lower() in _RESERVED_HEADERS:
        raise ValueError(f"The {name} header can't be set here; use the API key setting for credentials")
    return name


class PostgresConfig(_Settings):
    kind: Literal["postgres"] = "postgres"
    host: Host
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=128)
    user: str = Field(min_length=1, max_length=128)
    ssl: Literal["prefer", "require", "disable"] = "prefer"


class MongoConfig(_Settings):
    kind: Literal["mongodb"] = "mongodb"
    host: Host
    port: int = Field(default=27017, ge=1, le=65535)
    srv: bool = False  # a mongodb+srv:// cluster address (MongoDB Atlas); the port is then unused
    user: str | None = Field(default=None, max_length=128)
    auth_source: str = Field(default="admin", min_length=1, max_length=64)
    tls: bool = False
    database: str | None = Field(default=None, max_length=64)  # the default database for imports


class RestConfig(_Settings):
    kind: Literal["rest"] = "rest"
    base_url: str = Field(min_length=8, max_length=2000)
    auth: Literal["none", "bearer", "header", "query", "basic"] = "none"
    auth_header: str | None = Field(default=None, max_length=64)  # carries the key when auth is "header"
    auth_param: str | None = Field(default=None, max_length=64)  # carries the key when auth is "query"
    username: str | None = Field(default=None, max_length=128)  # for basic auth; the secret is the password
    headers: dict[str, str] = Field(default_factory=dict)  # extra, non-secret headers such as Accept

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("Enter the full address, starting with https://")
        if parts.username or parts.password:
            raise ValueError("Don't put credentials in the address; use the API key setting")
        _no_credential_params([name for name, _ in parse_qsl(parts.query)], "address")
        return value

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_HEADERS:
            raise ValueError(f"At most {MAX_HEADERS} extra headers")
        for name, header in value.items():
            _header_name(name)
            if _CREDENTIAL_NAME.search(name):
                raise ValueError(
                    f'{name} looks like a credential. Choose "API key in a header" as the sign-in, '
                    "so the key is stored encrypted"
                )
            if len(header) > 500 or "\r" in header or "\n" in header:
                raise ValueError(f"The value of {name} is too long or spans several lines")
        return value

    @model_validator(mode="after")
    def _auth(self) -> RestConfig:
        if self.auth == "header":
            if not self.auth_header:
                raise ValueError("Name the header that carries the API key, for example X-API-Key")
            _header_name(self.auth_header)
        if self.auth == "query" and not (self.auth_param and _PARAM_NAME.match(self.auth_param)):
            raise ValueError("Name the address parameter that carries the API key, for example api_key")
        return self


ConnectionConfig = Annotated[PostgresConfig | MongoConfig | RestConfig, Field(discriminator="kind")]


class PostgresQuery(_Settings):
    kind: Literal["postgres"] = "postgres"
    table: str | None = Field(default=None, max_length=300)  # "schema.table" or "table"
    sql: str | None = Field(default=None, max_length=20_000)  # or one SELECT query

    @model_validator(mode="after")
    def _one_of(self) -> PostgresQuery:
        if bool(self.table) == bool(self.sql):
            raise ValueError("Choose a table or write a query (not both)")
        return self

    def describe(self) -> str:
        return self.table or "custom query"


class MongoQuery(_Settings):
    kind: Literal["mongodb"] = "mongodb"
    database: str | None = Field(default=None, max_length=64)  # defaults to the connection's database
    collection: str = Field(min_length=1, max_length=120)
    filter: dict[str, Any] = Field(default_factory=dict)  # MongoDB Extended JSON, e.g. {"$oid": "..."}
    projection: dict[str, Any] | None = None

    def describe(self) -> str:
        return f"{self.database}.{self.collection}" if self.database else self.collection


class RestQuery(_Settings):
    kind: Literal["rest"] = "rest"
    path: str = Field(default="", max_length=1000)  # added to the base address, e.g. /v1/orders
    params: dict[str, str] = Field(default_factory=dict)
    method: Literal["GET", "POST"] = "GET"
    body: dict[str, Any] | list[Any] | None = None  # JSON sent with POST
    records_path: str = Field(default="", max_length=200)  # where the list of records is, e.g. data.items
    next_path: str = Field(default="", max_length=200)  # where the next page's URL is, e.g. links.next

    @model_validator(mode="after")
    def _request(self) -> RestQuery:
        _no_credential_params(
            [*self.params, *(n for n, _ in parse_qsl(self.path.partition("?")[2]))], "parameters"
        )
        if self.body is not None and self.method != "POST":
            raise ValueError("A request body is only sent with POST")
        return self

    def describe(self) -> str:
        return f"POST {self.path or '/'}" if self.method == "POST" else self.path or "/"


SourceQuery = Annotated[PostgresQuery | MongoQuery | RestQuery, Field(discriminator="kind")]
