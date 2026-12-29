import asyncio

import pytest


def test_startup_check(client):
    response = client.get("/startup-check")
    assert response.status_code == 200
    assert response.json() == {"message": "ok"}


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"message": "ok"}


async def _down() -> bool:
    return False


async def _hangs() -> bool:
    await asyncio.sleep(5)
    return True


@pytest.fixture(params=[_down, _hangs])
def failed_ping(request, monkeypatch):
    """A database's ping while it is down: refused, or never answered."""
    monkeypatch.setattr("app.main.PING_TIMEOUT_SECONDS", 0.01)
    return request.param


def test_healthz_is_503_when_mongodb_is_down(client, mongo_client, monkeypatch, failed_ping):
    monkeypatch.setattr(mongo_client, "ping", failed_ping)
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"detail": "MongoDB unavailable"}


def test_healthz_is_503_when_redis_is_down(client, redis_client, monkeypatch, failed_ping):
    monkeypatch.setattr(redis_client, "ping", failed_ping)
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"detail": "Redis unavailable"}


# ---------------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------------

def test_security_headers_present(client):
    response = client.get("/startup-check")
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "DENY"
    assert response.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


# ---------------------------------------------------------------------------
# X-Request-ID middleware
# ---------------------------------------------------------------------------

def test_request_id_generated_when_absent(client):
    response = client.get("/startup-check")
    rid = response.headers.get("X-Request-ID", "")
    assert len(rid) == 36  # UUID4 format


def test_valid_request_id_echoed_back(client):
    response = client.get("/startup-check", headers={"X-Request-ID": "my-request-123"})
    assert response.headers.get("X-Request-ID") == "my-request-123"


def test_invalid_request_id_replaced(client):
    # Contains characters outside [a-zA-Z0-9\-] — should be replaced
    response = client.get("/startup-check", headers={"X-Request-ID": "bad id with spaces!!"})
    rid = response.headers.get("X-Request-ID", "")
    assert rid != "bad id with spaces!!"
    assert len(rid) == 36  # replaced with a UUID


def test_oversized_request_id_replaced(client):
    response = client.get("/startup-check", headers={"X-Request-ID": "a" * 65})
    rid = response.headers.get("X-Request-ID", "")
    assert rid != "a" * 65
    assert len(rid) == 36
