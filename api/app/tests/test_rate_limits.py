"""Rate limits: who is counted, on both ways to sign in, and behind a proxy."""
import base64

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.tests.conftest import _fake_redis
from app.tests.helpers import login, new_account


@pytest.fixture(autouse=True)
def _no_rate_limits():
    for key in [k for k in _fake_redis._counters if k.startswith("rate_limit:")]:
        del _fake_redis._counters[key]


@pytest.fixture
def clock(redis_client):
    """Moves the counters' time forward; put back afterwards."""
    before = redis_client._skipped
    yield redis_client
    redis_client._skipped = before


@pytest.fixture
def at(client):
    """The API as called from a given address."""
    return lambda ip: TestClient(app, client=(ip, 50000), follow_redirects=False)


def admin_login(http, account, password=None):
    raw = f"{account['name']}:{password or account['password']}".encode()  # glossary-ok: code name
    return http.post("/admin/login", data={"credentials": base64.b64encode(raw).decode()})


def test_app_sign_in_is_limited_per_username_across_addresses(at):
    account = new_account("limited")
    for n in range(10):
        assert login(at(f"203.0.113.{n}"), account, "wrong-password").status_code == 401
    # Even the right password: the reply must not say which guess was right
    assert login(at("203.0.113.99"), account).status_code == 429


def test_an_unknown_username_is_limited_like_a_known_one(at):
    nobody = {"name": "nobody-by-that-name", "password": "wrong-password"}
    replies = [login(at(f"203.0.113.{n}"), nobody).status_code for n in range(11)]
    assert replies == [401] * 10 + [429]


def test_a_limited_username_leaves_others_alone_and_recovers_after_a_minute(at, clock):
    account, other = new_account("limited"), new_account("other")
    for n in range(11):
        login(at(f"203.0.113.{n}"), account, "wrong-password")
    assert login(at("203.0.113.99"), other).status_code == 200
    clock.advance(61)
    assert login(at("203.0.113.99"), account).status_code == 200


def test_admin_sign_in_is_limited_per_address(at):
    http = at("203.0.113.1")
    for n in range(10):
        assert admin_login(http, {"name": f"guess-{n}", "password": "wrong-password"}).status_code == 200
    admin = new_account("admin", is_admin=True)
    refused = admin_login(http, admin)
    assert refused.status_code == 429
    assert "Too many" in refused.text and "<form" in refused.text
    assert admin_login(at("203.0.113.2"), admin).status_code == 302


def test_both_ways_to_sign_in_share_the_username_limit(at):
    admin = new_account("admin", is_admin=True)
    for n in range(5):
        assert login(at(f"203.0.113.{n}"), admin, "wrong-password").status_code == 401
        assert admin_login(at(f"203.0.113.{n}"), admin, "wrong-password").status_code == 200
    assert admin_login(at("203.0.113.99"), admin).status_code == 429
    assert login(at("203.0.113.99"), admin).status_code == 429
