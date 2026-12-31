"""Unit tests for CheckfrontApiClient HTTP transport, headers, error mapping, and pagination."""
import base64
import logging

import httpx
import pytest

from app.integrations import public_http
from app.integrations.checkfront.client import CheckfrontApiClient, CheckfrontApiError


def _booking_map(start: int, count: int) -> dict[str, dict]:
    return {
        str(i): {"booking_id": i, "code": f"BK-{i}", "status_id": "PAID"}
        for i in range(start, start + count)
    }


def _patch_mock_transport(monkeypatch, handler) -> None:
    monkeypatch.setattr(
        public_http,
        "public_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=30.0),
    )


async def test_checkfront_client_sends_basic_auth_headers_and_paginates(monkeypatch):
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        page = int(request.url.params["page"])
        body = {
            "request": {"status": "OK", "page": page, "pages": 2},
            "booking/index": _booking_map(page * 10, 2),
        }
        return httpx.Response(200, json=body)

    _patch_mock_transport(monkeypatch, handler)
    client = CheckfrontApiClient(
        base_url="https://example.checkfront.com/api/3.0/",
        api_key="key-1",
        api_secret="sec-2",
        client_ip="198.51.100.7",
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


async def test_checkfront_client_falls_back_when_metadata_missing_or_page_size_below_100(monkeypatch, caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        counts = {1: 50, 2: 50, 3: 15}
        count = counts.get(page, 0)
        return httpx.Response(200, json={"booking/index": _booking_map(page * 1000, count)})

    _patch_mock_transport(monkeypatch, handler)
    client = CheckfrontApiClient(
        base_url="https://example.checkfront.com/api/3.0",
        api_key="k",
        api_secret="s",
    )

    with caplog.at_level(logging.WARNING):
        entries = await client.list_bookings()

    assert len(entries) == 115
    assert any("omitted pagination metadata" in r.message for r in caplog.records)


async def test_checkfront_client_remembers_known_pages_when_later_page_omits_pages(monkeypatch, caplog):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        page = int(request.url.params["page"])
        if page == 1:
            return httpx.Response(200, json={
                "request": {"status": "OK", "page": 1, "pages": 3},
                "booking/index": _booking_map(100, 40),
            })
        # Pages 2 and 3 are short (< 100) and omit `pages`
        return httpx.Response(200, json={
            "request": {"status": "OK"},
            "booking/index": _booking_map(page * 100, 25),
        })

    _patch_mock_transport(monkeypatch, handler)
    client = CheckfrontApiClient(
        base_url="https://example.checkfront.com/api/3.0",
        api_key="k",
        api_secret="s",
    )

    with caplog.at_level(logging.WARNING):
        entries = await client.list_bookings()

    assert len(entries) == 90
    assert calls == 3
    assert any("omitted pagination metadata" in r.message for r in caplog.records)


async def test_checkfront_client_stops_fallback_paging_if_endpoint_repeats_or_hits_cap(monkeypatch, caplog):
    repeat_calls = 0

    def repeating_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal repeat_calls
        repeat_calls += 1
        return httpx.Response(200, json={"booking/index": _booking_map(1, 50)})

    _patch_mock_transport(monkeypatch, repeating_handler)
    client = CheckfrontApiClient(
        base_url="https://example.checkfront.com/api/3.0",
        api_key="k",
        api_secret="s",
    )
    entries = await client.list_bookings()
    assert len(entries) == 50
    assert repeat_calls == 2

    def endless_handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        return httpx.Response(200, json={"booking/index": _booking_map(page * 10, 2)})

    _patch_mock_transport(monkeypatch, endless_handler)
    monkeypatch.setattr(CheckfrontApiClient, "MAX_FALLBACK_PAGES", 3)
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        capped = await client.list_bookings()
    assert len(capped) == 6
    assert any("3-page cap" in r.message for r in caplog.records)


async def test_checkfront_client_deduplicates_across_mixed_metadata_and_unkeyed_repeats(monkeypatch):
    def mixed_handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        if page == 1:
            return httpx.Response(200, json={"request": {"status": "OK", "pages": 3}, "booking/index": _booking_map(1, 1)})
        if page == 2:
            # Duplicate of page 1 with missing metadata, while known_pages=3 says page 3 still remains
            return httpx.Response(200, json={"booking/index": _booking_map(1, 1)})
        return httpx.Response(200, json={"request": {"status": "OK", "pages": 3}, "booking/index": _booking_map(1, 3)})

    _patch_mock_transport(monkeypatch, mixed_handler)
    monkeypatch.setattr(CheckfrontApiClient, "MAX_FALLBACK_PAGES", 2)
    client = CheckfrontApiClient(base_url="https://example.checkfront.com/api/3.0", api_key="k", api_secret="s")
    mixed = await client.list_bookings()
    assert [e["code"] for e in mixed] == ["BK-1", "BK-2", "BK-3"]

    unkeyed_calls = 0

    def unkeyed_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal unkeyed_calls
        unkeyed_calls += 1
        return httpx.Response(200, json={"booking/index": {"row": {"customer_name": "Anon"}}})

    _patch_mock_transport(monkeypatch, unkeyed_handler)
    unkeyed = await client.list_bookings()
    assert len(unkeyed) == 1
    assert unkeyed_calls == 2


async def test_checkfront_client_maps_http_redirect_and_envelope_errors_and_retries_by_code(monkeypatch):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/booking/999"):
            return httpx.Response(404, json={"error": "not found"})
        if request.url.path.endswith("/booking/BK-999"):
            return httpx.Response(200, json={"request": {"status": "OK"}, "booking": {"code": "BK-999"}})
        if request.url.path.endswith("/booking/redirect"):
            return httpx.Response(302, headers={"Location": "https://evil.example.com"})
        return httpx.Response(200, json={"request": {"status": "ERROR"}})

    _patch_mock_transport(monkeypatch, handler)
    client = CheckfrontApiClient(
        base_url="https://example.checkfront.com/api/3.0",
        api_key="k",
        api_secret="s",
    )

    fetched = await client.get_booking("999", code="BK-999")
    assert fetched["booking"]["code"] == "BK-999"
    assert calls == ["/api/3.0/booking/999", "/api/3.0/booking/BK-999"]

    with pytest.raises(CheckfrontApiError) as http_err:
        await client.get_booking("999")
    assert http_err.value.status_code == 404

    with pytest.raises(CheckfrontApiError, match="redirected"):
        await client.get_booking("redirect")

    with pytest.raises(CheckfrontApiError, match="ERROR"):
        await client.get_booking("bad-envelope")
