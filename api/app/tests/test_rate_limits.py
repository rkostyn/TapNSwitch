"""Rate limits: who is counted, on both ways to sign in, and behind a proxy."""
import base64
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.settings import get_settings
from app.tests.conftest import OWN_ORIGIN, _fake_redis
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
    return lambda ip: TestClient(app, client=(ip, 50000), headers=OWN_ORIGIN, follow_redirects=False)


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


@pytest.mark.parametrize("host", ["x/{n}", "x/{n}?", "x/{n}#", "[bad"])
def test_a_made_up_host_header_does_not_dodge_the_address_limit(at, host):
    http = at("203.0.113.1")
    replies = [
        http.post("/auth/login", json={"credentials": base64.b64encode(f"{new_name()}:wrong".encode()).decode()},
                  headers={"Host": host.format(n=n)}).status_code
        for n in range(11)
    ]
    assert replies == [401] * 10 + [429]


# ---------------------------------------------------------------------------
# Behind a proxy: TRUSTED_PROXIES
# ---------------------------------------------------------------------------

def limited_together(http_1, forwarded_1, http_2, forwarded_2) -> bool:
    """Whether a second caller is refused once the first has used up the limit."""
    def attempt(http, forwarded):
        # A new name each time, so only the per-IP limit can refuse it
        raw = base64.b64encode(f"{new_name()}:wrong-password".encode()).decode()
        sent = [("X-Forwarded-For", value) for value in forwarded]
        return http.post("/auth/login", json={"credentials": raw}, headers=sent).status_code
    assert [attempt(http_1, forwarded_1) for _ in range(11)] == [401] * 10 + [429]
    return attempt(http_2, forwarded_2) == 429


def new_name() -> str:
    return f"guess-{uuid.uuid4().hex}"


@pytest.mark.parametrize("trusted", ["", "10.0.0.9", "10.1.0.0/16"])
def test_a_forwarding_header_from_an_unlisted_peer_is_ignored(at, monkeypatch, trusted):
    monkeypatch.setenv("TRUSTED_PROXIES", trusted)
    assert limited_together(at("10.0.0.1"), ["203.0.113.1"], at("10.0.0.1"), ["203.0.113.2"])


@pytest.mark.parametrize("trusted", ["10.0.0.1", " 192.0.2.7 , 10.0.0.1", "10.0.0.0/24", "10.0.0.7/24"])
def test_clients_behind_a_trusted_proxy_are_limited_apart(at, monkeypatch, trusted):
    monkeypatch.setenv("TRUSTED_PROXIES", trusted)
    assert not limited_together(at("10.0.0.1"), ["203.0.113.1"], at("10.0.0.1"), ["203.0.113.2"])


@pytest.mark.parametrize("first,second", [
    # The proxy adds the address it saw on the right; the rest is the caller's own claim
    (["1.1.1.1, 203.0.113.1"], ["2.2.2.2, 203.0.113.1"]),
    (["1.1.1.1", "203.0.113.1"], ["2.2.2.2", "203.0.113.1"]),
    # Through a second trusted proxy
    (["1.1.1.1, 203.0.113.1, 10.0.0.2"], ["2.2.2.2, 203.0.113.1, 10.0.0.3"]),
    # A claim to be a trusted proxy
    (["10.0.0.4, 203.0.113.1"], ["10.0.0.5, 203.0.113.1"]),
    # The same address, written differently
    (["203.0.113.1:5000"], ["::ffff:203.0.113.1"]),
    (["2001:db8::1"], ["[2001:DB8:0::1]:443"]),
    # Not an address: counted as the proxy itself
    (["nonsense-1"], ["1.1.1.1, nonsense-2"]),
    ([], [""]),
])
def test_a_client_cannot_dodge_the_limit_through_a_trusted_proxy(at, monkeypatch, first, second):
    monkeypatch.setenv("TRUSTED_PROXIES", "10.0.0.0/24")
    assert limited_together(at("10.0.0.1"), first, at("10.0.0.1"), second)


def test_a_trusted_proxy_seen_as_ipv4_over_ipv6_is_still_trusted(at, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXIES", "10.0.0.1")
    peer = "::ffff:10.0.0.1"
    assert not limited_together(at(peer), ["203.0.113.1"], at(peer), ["203.0.113.2"])


@pytest.mark.parametrize("value", ["proxy.example.com", "10.0.0.1, *", "10.0.0.0/33"])
def test_a_trusted_proxy_that_is_not_an_address_is_refused(monkeypatch, value):
    monkeypatch.setenv("TRUSTED_PROXIES", value)
    with pytest.raises(ValidationError, match="TRUSTED_PROXIES"):
        get_settings()
