"""Unit tests for CheckfrontApiClient HTTP transport, headers, error mapping, and pagination."""
import base64
import logging

import httpx
import pytest

from app.integrations.checkfront.client import CheckfrontApiClient, CheckfrontApiError


def _booking_map(start: int, count: int) -> dict[str, dict]:
    return {
        str(i): {"booking_id": i, "code": f"BK-{i}", "status_id": "PAID"}
        for i in range(start, start + count)
    }


async def test_checkfront_client_sends_basic_auth_headers_and_paginates():
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        page = int(request.url.params["page"])
        body = {
            "request": {"status": "OK", "page": page, "pages": 2},
            "booking/index": _booking_map(page * 10, 2),
        }
        return httpx.Response(200, json=body)

    client = CheckfrontApiClient(
        base_url="https://example.checkfront.com/api/3.0/",
        api_key="key-1",
        api_secret="sec-2",
        client_ip="198.51.100.7",
        transport=httpx.MockTransport(handler),
    )

    entries = await client.list_bookings(start_date="today", status_id="PAID")

    assert [e["code"] for e in entries] == ["BK-10", "BK-11", "BK-20", "BK-21"]
    assert len(seen_requests) == 2
    first = seen_requests[0]
    expected_basic = base64.b64encode(b"key-1:sec-2").decode()
    assert first.headers["authorization"] == f"Basic {expected_basic}"
    assert first.headers["x-forwarded-for"] == "198.51.100.7"
    assert first.headers["accept"] == "application/json"
    assert first.url.params["status_id"] == "PAID"


async def test_checkfront_client_warns_and_falls_back_when_request_metadata_is_missing(caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        count = 100 if page == 1 else 15
        return httpx.Response(200, json={"booking/index": _booking_map(page * 1000, count)})

    client = CheckfrontApiClient(
        base_url="https://example.checkfront.com/api/3.0",
        api_key="k",
        api_secret="s",
        transport=httpx.MockTransport(handler),
    )

    with caplog.at_level(logging.WARNING):
        entries = await client.list_bookings()

    assert len(entries) == 115
    assert any("omitted pagination metadata" in r.message for r in caplog.records)


async def test_checkfront_client_stops_fallback_paging_if_endpoint_repeats_same_page():
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"booking/index": _booking_map(1, 100)})

    client = CheckfrontApiClient(
        base_url="https://example.checkfront.com/api/3.0",
        api_key="k",
        api_secret="s",
        transport=httpx.MockTransport(handler),
    )

    entries = await client.list_bookings()
    assert len(entries) == 100
    assert calls == 2


async def test_checkfront_client_maps_http_and_envelope_errors_and_retries_by_code():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/booking/999"):
            return httpx.Response(404, json={"error": "not found"})
        if request.url.path.endswith("/booking/BK-999"):
            return httpx.Response(200, json={"request": {"status": "OK"}, "booking": {"code": "BK-999"}})
        return httpx.Response(200, json={"request": {"status": "ERROR"}})

    client = CheckfrontApiClient(
        base_url="https://example.checkfront.com/api/3.0",
        api_key="k",
        api_secret="s",
        transport=httpx.MockTransport(handler),
    )

    fetched = await client.get_booking("999", code="BK-999")
    assert fetched["booking"]["code"] == "BK-999"
    assert calls == ["/api/3.0/booking/999", "/api/3.0/booking/BK-999"]

    with pytest.raises(CheckfrontApiError) as http_err:
        await client.get_booking("999")
    assert http_err.value.status_code == 404

    with pytest.raises(CheckfrontApiError, match="ERROR"):
        await client.get_booking("bad-envelope")
