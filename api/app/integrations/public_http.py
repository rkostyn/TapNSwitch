"""HTTP to the URLs Venues enter, which must be https on a public address.

Staff type a booking system's URL, then Test, Sync and the background pull
request it from the server. A private, loopback or link-local address must
never be reached that way.
"""
import asyncio
import ipaddress
import socket

import httpx

_CONNECT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout)


class PublicUrlError(Exception):
    """The URL isn't https, or its host isn't a public address."""


def _blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        # fec0::/10, the old IPv6 private range, which is_private leaves out
        or (ip.version == 6 and ip.is_site_local)
    )


async def _public_addresses(url: httpx.URL) -> list[str]:
    """The addresses of the URL's host. PublicUrlError unless all are public."""
    if url.scheme != "https" or not url.host:
        raise PublicUrlError("The booking API URL must start with https://")
    # The ASCII (IDNA) form of the name, without the brackets of an IPv6 address
    host = url.raw_host.decode("ascii").strip("[]")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise PublicUrlError("The booking API host could not be resolved") from exc
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    if not addresses or any(_blocked(ipaddress.ip_address(address)) for address in addresses):
        raise PublicUrlError("The booking API URL must be a public address")
    return addresses


async def assert_public_https(url: str) -> None:
    """Raise PublicUrlError unless ``url`` is https on a public address."""
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise PublicUrlError("The booking API URL is not a valid URL") from exc
    await _public_addresses(parsed)


class _PublicHttpsTransport(httpx.AsyncBaseTransport):
    """Checks the host on every request, redirects included, and connects to the
    address it checked, so a second DNS answer can't send the request elsewhere."""

    def __init__(self) -> None:
        # No connection is reused: two hosts can share an address, and a
        # connection's certificate was only checked for the first of them.
        self._inner = httpx.AsyncHTTPTransport(limits=httpx.Limits(max_keepalive_connections=0))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        addresses = await _public_addresses(request.url)
        for position, address in enumerate(addresses, start=1):
            pinned = httpx.Request(
                request.method,
                request.url.copy_with(host=address),
                headers=request.headers,  # Host still names the real host
                stream=request.stream,
                # TLS asks for, and checks the certificate against, the real host
                extensions={**request.extensions, "sni_hostname": request.url.raw_host.decode("ascii")},
            )
            try:
                return await self._inner.handle_async_request(pinned)
            except _CONNECT_ERRORS:
                if position == len(addresses):
                    raise
        raise AssertionError("unreachable: a public host has at least one address")

    async def aclose(self) -> None:
        await self._inner.aclose()


async def get_public(url: str, *, system: str, error: type[Exception], **request) -> httpx.Response:
    """GET ``url`` from the booking system named ``system``. ``error`` when its
    host isn't public, or it redirects: its credentials go to no other URL."""
    try:
        async with public_client() as client:
            response = await client.get(url, **request)
    except PublicUrlError as exc:
        raise error(str(exc)) from exc
    if response.is_redirect:
        raise error(f"{system} redirected the request. Check the API URL")
    return response


def public_client() -> httpx.AsyncClient:
    """A client that only reaches public https hosts. PublicUrlError otherwise."""
    return httpx.AsyncClient(transport=_PublicHttpsTransport(), timeout=30.0)
