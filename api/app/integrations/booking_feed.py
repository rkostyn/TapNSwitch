"""Read a booking list from whatever URL a venue entered.

Checkfront and TripWorks have their own clients. Every other system is called
at the API URL staff saved. The response can be a list, or an object that
holds the list under a common name (bookings, reservations, data, and so on).
"""
import ipaddress
import socket
from datetime import datetime
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.integrations.checkfront.models import CheckfrontBooking
from app.integrations.tripworks.manifest import manifest_order_to_booking
from app.logger import get_logger

logger = get_logger(__name__)

_LIST_KEYS = (
    "bookings",
    "reservations",
    "orders",
    "trips",
    "trip_orders",
    "data",
    "results",
    "items",
    "groups",
    "events",
)
_CANCELLED = {"cancelled", "canceled", "deleted", "void", "no-show", "noshow"}
_REDIRECTS = {301, 302, 303, 307, 308}


class BookingFeedError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not getattr(ip, "is_global", True)
    )


def assert_public_https(url: str) -> None:
    """Reject a saved URL that is not https, or that resolves to a private host.

    Staff type this URL, then Test, Sync and the background pull request it.
    A private, loopback or link-local address must never be fetched.
    """
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise BookingFeedError("The booking API URL must start with https://")
    host = parsed.hostname.strip("[]")
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror as exc:
            raise BookingFeedError("The booking API host could not be resolved") from exc
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(info[4][0]))
            except ValueError:
                continue
    if not addresses or any(_blocked(ip) for ip in addresses):
        raise BookingFeedError("The booking API URL must be a public address")


async def _get_public(client: httpx.AsyncClient, url: str, **kwargs) -> httpx.Response:
    for _ in range(5):
        assert_public_https(url)
        response = await client.get(url, follow_redirects=False, **kwargs)
        if response.status_code not in _REDIRECTS:
            return response
        location = response.headers.get("location")
        if not location:
            raise BookingFeedError("The booking API redirected without a new URL")
        url = urljoin(url, location)
    raise BookingFeedError("The booking API redirected too many times")


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    return ""


def find_rows(payload: Any) -> list[dict]:
    """The list of booking objects in a JSON response."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    for key in _LIST_KEYS:
        value = payload.get(key)
        if isinstance(value, list) and any(isinstance(row, dict) for row in value):
            return [row for row in value if isinstance(row, dict)]
    manifest = payload.get("manifest")
    if isinstance(manifest, dict):
        found = find_rows(manifest)
        if found:
            return found
    for value in payload.values():
        if isinstance(value, dict):
            found = find_rows(value)
            if found:
                return found
    if any(key in payload for key in ("id", "booking_id", "confirmation_code", "customer_name", "name")):
        return [payload]
    return []


def _person_name(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, dict):
        return ""
    direct = _text(value.get("name") or value.get("guest_name") or value.get("full_name"))
    if direct:
        return direct
    return " ".join(
        part for part in (_text(value.get("first_name")), _text(value.get("last_name"))) if part
    )


def _names(row: dict, field_keys: list[str] | None) -> list[str]:
    keys = [key for key in (field_keys or []) if key.strip()]
    names: list[str] = []
    for key in keys:
        value = row.get(key)
        if isinstance(value, list):
            names.extend(name for item in value if (name := _person_name(item)))
        elif name := _person_name(value):
            names.append(name)
    if names:
        return names
    for key in ("players", "guests", "participants", "throwers", "names", "bookings"):
        value = row.get(key)
        if not isinstance(value, list):
            continue
        found = [name for item in value if (name := _person_name(item))]
        if found:
            return found
    for key in ("customer_name", "guest_name", "name", "booker"):
        name = _person_name(row.get(key))
        if name and key != "name":
            return [name]
        if name and key == "name" and not row.get("experience_name"):
            return [name]
    customer = row.get("customer")
    lead = _person_name(customer)
    return [lead] if lead else []


def _when(row: dict) -> datetime | None:
    for key in ("start_time", "start", "starts_at", "start_date", "date", "datetime"):
        raw = _text(row.get(key))
        if not raw:
            continue
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            continue
    return None


def row_to_booking(row: dict, field_keys: list[str] | None = None) -> CheckfrontBooking | None:
    """One JSON object becomes one Booking. Cancelled rows are skipped."""
    if not isinstance(row, dict):
        return None
    status = _text(row.get("status") or row.get("state")).casefold()
    if status in _CANCELLED:
        return None
    if row.get("experience_name") or (row.get("confirmation_code") and isinstance(row.get("bookings"), list)):
        parsed = manifest_order_to_booking(row, field_keys)
        if parsed is not None:
            return parsed
    booking_id = _text(
        row.get("id") or row.get("booking_id") or row.get("uuid") or row.get("confirmation_code") or row.get("code")
    )
    if not booking_id:
        return None
    names = _names(row, field_keys)
    code = _text(row.get("confirmation_code") or row.get("code") or row.get("reference")) or booking_id[:8]
    item = _text(row.get("experience_name") or row.get("item") or row.get("product") or row.get("activity"))
    try:
        qty = int(row.get("qty") or row.get("guest_count") or row.get("quantity") or 0)
    except (TypeError, ValueError):
        qty = 0
    return CheckfrontBooking(
        booking_id=booking_id,
        code=code,
        status="PAID",
        customer_name=names[0] if names else "",
        start_date=_when(row),
        item_skus=[item] if item else [],
        qty=qty or len(names) or 1,
        extra_player_names=names[1:],
        summary=item or None,
    )


class BookingFeedClient:
    def __init__(self, *, url: str, api_key: str = "", api_secret: str = ""):
        self._url = url
        self._api_key = api_key
        self._api_secret = api_secret

    @classmethod
    def from_account(cls, account) -> "BookingFeedClient | None":
        if not account or not account.api_url or not (account.api_key or account.api_secret):
            return None
        return cls(url=account.api_url, api_key=account.api_key, api_secret=account.api_secret)

    def _request_kwargs(self) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        auth = None
        if self._api_key and self._api_secret:
            auth = (self._api_key, self._api_secret)
        else:
            token = self._api_secret or self._api_key
            headers["Authorization"] = f"Bearer {token}"
        if self._api_key:
            headers["X-API-Key"] = self._api_key
        return {"headers": headers, "auth": auth}

    async def list_bookings(self) -> list[dict]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await _get_public(client, self._url, **self._request_kwargs())
        if response.status_code in (401, 403):
            raise BookingFeedError("The booking system refused the API key", status_code=response.status_code)
        if response.status_code >= 400:
            logger.warning("Booking feed %s failed: %s", self._url, response.status_code)
            raise BookingFeedError(
                f"Booking API request failed ({response.status_code})",
                status_code=response.status_code,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise BookingFeedError("The booking API did not return JSON") from exc
        return find_rows(payload)
