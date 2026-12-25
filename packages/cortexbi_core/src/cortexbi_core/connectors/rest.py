"""REST API sources: JSON over HTTPS, optionally following "next page" links on the same site.

Every connection goes through :func:`net.safe_transport`, so redirects and next-page links can't
reach private addresses either. Credentials are never sent to another host: a redirect to a
different host drops them, and a next-page link to a different site stops the import.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pandas as pd

from .base import ConnectorError, Limits, RestConfig, RestQuery
from .net import check_url, safe_transport
from .records import extract_records, records_to_frame, value_at

MAX_REDIRECTS = 3
USER_AGENT = "CortexBI (+https://cortexbi.dev)"


def request_url(config: RestConfig, query: RestQuery) -> httpx.URL:
    """The base address plus the query's path and parameters (path parameters after ``?`` too)."""
    base = httpx.URL(config.base_url)
    path, _, inline = query.path.partition("?")
    if path.strip("/"):
        base = base.copy_with(path=base.path.rstrip("/") + "/" + path.strip().lstrip("/"))
    params = [*base.params.multi_items(), *parse_qsl(inline), *query.params.items()]
    return base.copy_with(params=params) if params else base


@dataclass(frozen=True, slots=True)
class _Sign:
    """How requests carry the credential, and the one host it may be sent to."""

    host: str
    headers: dict[str, str]
    auth: httpx.Auth | None = None
    key_params: dict[str, str] = field(default_factory=dict)  # an API key sent in the address
    secret_headers: frozenset[str] = frozenset()

    def without_credentials(self) -> _Sign:
        headers = {k: v for k, v in self.headers.items() if k.lower() not in self.secret_headers}
        return replace(self, headers=headers, auth=None, key_params={})


def _sign(config: RestConfig, secret: str | None, host: str) -> _Sign:
    if config.auth != "none" and not secret:
        raise ConnectorError("Add the API key or password for this source")
    key = secret or ""
    headers = {"Accept": "application/json", **config.headers, "User-Agent": USER_AGENT}
    secret_headers = frozenset({"authorization", (config.auth_header or "").lower()})
    if config.auth == "bearer":
        headers["Authorization"] = f"Bearer {key}"
    elif config.auth == "header" and config.auth_header:
        headers[config.auth_header] = key
    elif config.auth == "query" and config.auth_param:
        return _Sign(host, headers, key_params={config.auth_param: key}, secret_headers=secret_headers)
    elif config.auth == "basic":
        auth = httpx.BasicAuth(config.username or "", key)
        return _Sign(host, headers, auth=auth, secret_headers=secret_headers)
    return _Sign(host, headers, secret_headers=secret_headers)


def _public(url: httpx.URL) -> str:
    """The address without its query string, which may carry keys, for messages."""
    return str(url.copy_with(query=None))


async def _fetch_json(
    client: httpx.AsyncClient,
    url: httpx.URL,
    query: RestQuery,
    sign: _Sign,
    budget: list[int],
    *,
    allow_http: bool,
) -> Any:
    method, body = query.method, query.body
    for _ in range(MAX_REDIRECTS + 1):
        check_url(url, allow_http=allow_http)
        if url.host != sign.host:  # never hand credentials to another host
            sign = sign.without_credentials()
        target = url
        for name, value in sign.key_params.items():
            target = target.copy_set_param(name, value)
        async with client.stream(
            method, target, headers=sign.headers, auth=sign.auth, json=body if method == "POST" else None
        ) as response:
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise ConnectorError("The API redirected without saying where to")
                url = url.join(location)
                if response.status_code not in (307, 308):  # as browsers do: other redirects become GETs
                    method, body = "GET", None
                continue
            if response.status_code >= 400:
                reason = response.reason_phrase or "error"
                raise ConnectorError(
                    f"The API answered HTTP {response.status_code} ({reason}) for {_public(url)}"
                )
            content = bytearray()
            async for chunk in response.aiter_bytes():
                content.extend(chunk)
                budget[0] -= len(chunk)
                if budget[0] < 0:
                    raise ConnectorError("The API sent more data than CortexBI imports at once")
        try:
            return json.loads(content)
        except ValueError as error:
            raise ConnectorError(f"The API didn't return JSON from {_public(url)}") from error
    raise ConnectorError("The API redirected too many times")


async def _pages(
    config: RestConfig,
    secret: str | None,
    query: RestQuery,
    limits: Limits,
    *,
    allow_private: bool,
    allow_http: bool,
    transport: httpx.AsyncBaseTransport | None,
) -> tuple[list[Any], int]:
    """All records (up to the limits) and the number of pages read. Next-page links are fetched
    with the same method and body, and only on the same site."""
    origin = url = request_url(config, query)
    sign = _sign(config, secret, origin.host)
    budget = [limits.max_bytes]
    records: list[Any] = []
    pages = 0
    try:
        async with httpx.AsyncClient(
            transport=transport or safe_transport(allow_private=allow_private),
            timeout=limits.timeout_seconds,
            follow_redirects=False,
        ) as client:
            while pages < limits.max_pages:
                payload = await _fetch_json(client, url, query, sign, budget, allow_http=allow_http)
                pages += 1
                batch = extract_records(payload, query.records_path)
                records.extend(batch)
                link = value_at(payload, query.next_path) if query.next_path else None
                if len(records) >= limits.max_rows or not batch or not isinstance(link, str) or not link:
                    break
                url = url.join(link)
                if (url.scheme, url.host, url.port) != (origin.scheme, origin.host, origin.port):
                    raise ConnectorError(
                        "The next-page link points to a different site, so the import stopped there"
                    )
    except httpx.TimeoutException as error:
        raise ConnectorError(f"The API didn't answer within {limits.timeout_seconds:g} seconds") from error
    except httpx.HTTPError as error:
        raise ConnectorError(f"Couldn't reach {origin.host}: {type(error).__name__}") from error
    return records, pages


async def fetch(
    config: RestConfig,
    secret: str | None,
    query: RestQuery,
    limits: Limits,
    *,
    allow_private: bool,
    allow_http: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> pd.DataFrame:
    records, _ = await _pages(
        config, secret, query, limits, allow_private=allow_private, allow_http=allow_http, transport=transport
    )
    return records_to_frame(records, limits.max_rows)


async def check_connection(
    config: RestConfig,
    secret: str | None,
    limits: Limits,
    *,
    allow_private: bool,
    allow_http: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Fetch the base address once. Many APIs have nothing there, so "not found" still counts as reached."""
    one_page = Limits(
        max_rows=limits.max_rows,
        max_bytes=limits.max_bytes,
        timeout_seconds=limits.timeout_seconds,
        max_pages=1,
    )
    try:
        records, _ = await _pages(
            config,
            secret,
            RestQuery(),
            one_page,
            allow_private=allow_private,
            allow_http=allow_http,
            transport=transport,
        )
    except ConnectorError as error:
        if "HTTP 404" in str(error) or "didn't return JSON" in str(error):
            host = httpx.URL(config.base_url).host
            return f"Reached {host}. Set the path to your data when you import."
        raise
    noun = "record" if len(records) == 1 else "records"
    return f"Connected. The base address returned {len(records):,} {noun}."
