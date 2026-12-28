"""The IP address a request came from, for rate limits."""
import re
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network

from fastapi import Request

from app.settings import get_settings

# Some proxies write the port too: 203.0.113.1:5000 or [2001:db8::1]:443
_WITH_PORT = re.compile(r"\[(?P<v6>[^\]]+)\](?::\d+)?|(?P<v4>[\d.]+):\d+")


def _address(text: str) -> IPv4Address | IPv6Address | None:
    text = text.strip()
    if match := _WITH_PORT.fullmatch(text):
        text = match["v6"] or match["v4"]
    try:
        address = ip_address(text)
    except ValueError:
        return None
    # An IPv4 peer on an IPv6 socket is ::ffff:a.b.c.d
    return getattr(address, "ipv4_mapped", None) or address


def client_ip(request: Request) -> str:
    """The direct peer or, when it is one of ``TRUSTED_PROXIES``, the client it
    names in ``X-Forwarded-For``.

    Each proxy adds the address it saw on the right, so the client is the first
    one from the right that isn't a trusted proxy; anything further left is only
    that client's claim. An entry that isn't an address ends the walk at the
    proxy that passed it on.
    """
    peer = request.client.host if request.client else "unknown"
    current = _address(peer)
    if current is None:
        return peer
    proxies: list[IPv4Network | IPv6Network] = [
        ip_network(proxy, strict=False) for proxy in get_settings().trusted_proxy_list
    ]
    hops = ",".join(request.headers.getlist("X-Forwarded-For")).split(",")
    while hops and any(current in proxy for proxy in proxies):
        previous = _address(hops.pop())
        if previous is None:
            break
        current = previous
    return str(current)
