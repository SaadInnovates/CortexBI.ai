"""Outbound connections to user-supplied hosts: public addresses only (SSRF protection).

Without this, a data source or webhook could point the server at itself, at the cloud metadata
service (169.254.169.254) or at machines on its private network. Every host is resolved and each
address checked. HTTP connections are then made to the address that was checked, while TLS still
verifies the real host name, so a DNS answer that changes between the check and the connection
cannot slip through. Database drivers resolve names themselves, so for them the check runs first
and the connected peer is verified afterwards (see ``postgres.py``).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Iterable
from typing import Any

import httpcore
import httpx

from .base import ConnectorError

Address = ipaddress.IPv4Address | ipaddress.IPv6Address


class BlockedAddressError(ConnectorError):
    """The host resolves to a private, local or otherwise non-public address."""


def is_public(address: Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


def parse_address(text: str) -> Address | None:
    try:
        return ipaddress.ip_address(text.strip("[]").split("%", 1)[0])
    except ValueError:
        return None


def _checked(host: str, addresses: list[Address], *, allow_private: bool) -> list[str]:
    if not addresses:
        raise ConnectorError(f"Couldn't find the host {host}. Check the address.")
    if not allow_private and not all(is_public(a) for a in addresses):
        raise BlockedAddressError(
            f"{host} points to a private or local network address. CortexBI only connects to public hosts."
        )
    return [str(a) for a in addresses]


def resolve_sync(host: str, port: int, *, allow_private: bool) -> list[str]:
    """The addresses ``host`` resolves to, after checking that every one of them is allowed."""
    if (literal := parse_address(host)) is not None:
        return _checked(host, [literal], allow_private=allow_private)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise ConnectorError(f"Couldn't find the host {host}. Check the address.") from error
    addresses: list[Address] = []
    for info in infos:
        address = parse_address(str(info[4][0]))
        if address is not None and address not in addresses:
            addresses.append(address)
    return _checked(host, addresses, allow_private=allow_private)


async def resolve(host: str, port: int, *, allow_private: bool) -> list[str]:
    return await asyncio.to_thread(resolve_sync, host, port, allow_private=allow_private)


class PinnedBackend(httpcore.AsyncNetworkBackend):
    """Connects each request to a checked address of its host. TLS still uses the host name, because
    httpcore takes the TLS server name from the request URL, not from the address it connected to."""

    def __init__(self, *, allow_private: bool) -> None:
        self._inner = httpcore.AnyIOBackend()
        self._allow_private = allow_private

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        addresses = await resolve(host, port, allow_private=self._allow_private)
        return await self._inner.connect_tcp(
            addresses[0], port, timeout=timeout, local_address=local_address, socket_options=socket_options
        )

    async def connect_unix_socket(
        self, path: str, timeout: float | None = None, socket_options: Iterable[Any] | None = None
    ) -> httpcore.AsyncNetworkStream:
        raise BlockedAddressError("Connections through local sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def safe_transport(*, allow_private: bool = False) -> httpx.AsyncBaseTransport:
    """An httpx transport whose connections only reach public addresses (unless ``allow_private``)."""
    transport = httpx.AsyncHTTPTransport()
    # httpx has no public hook for the network backend; its pool is the documented httpcore pool.
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=httpx.create_ssl_context(), network_backend=PinnedBackend(allow_private=allow_private)
    )
    return transport


def check_url(url: httpx.URL, *, allow_http: bool) -> None:
    """Reject addresses CortexBI never fetches: plain HTTP (unless allowed) and embedded credentials."""
    if url.scheme != "https" and not (allow_http and url.scheme == "http"):
        raise ConnectorError(f"Only https:// addresses are allowed (got {url.scheme or 'no scheme'}://)")
    if url.userinfo:
        raise ConnectorError("Don't put credentials in the address; use the API key setting")
    if not url.host:
        raise ConnectorError("The address has no host name")
