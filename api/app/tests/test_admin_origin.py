"""Changes in the admin panel must come from the admin panel's own origin."""
import base64

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.tests.helpers import account_headers, admin_sign_in, new_account

SAFE = {"GET", "HEAD", "OPTIONS"}


@pytest.fixture
def browser(client):
    """The API called with only the headers a test gives, unlike ``client``."""
    return TestClient(app, follow_redirects=False)


@pytest.fixture(scope="module")
def admin(client):
    """Signed in once: sign-ins are limited per address."""
    return admin_sign_in(client, new_account("admin", is_admin=True))


def create_event(browser, admin, headers):
    """One admin change, sent with these headers; returns its status."""
    body = {"event_name": "Origin Event", "players": ["Alice", "Bob"]}
    return browser.post("/admin/create/event", json=body, cookies=admin, headers=headers).status_code


@pytest.mark.parametrize("headers", [
    {},
    {"Origin": "https://evil.test"},
    {"Origin": "null"},
    {"Origin": ""},
    {"Origin": "https://testserver"},
    {"Origin": "http://testserver:8001"},
    {"Origin": "http://testserver.evil.test"},
    {"Origin": "http://evil.test/?http://testserver"},
    {"Origin": "http://[bad"},
    # Referer counts only when there is no Origin
    {"Origin": "https://evil.test", "Referer": "http://testserver/admin/"},
    {"Origin": "null", "Referer": "http://testserver/admin/"},
    {"Referer": "https://evil.test/admin/"},
    {"Referer": "http://testserver.evil.test/"},
    {"Referer": "/admin/"},
])
def test_a_change_from_anywhere_else_is_refused(browser, admin, headers):
    assert create_event(browser, admin, headers) == 403


@pytest.mark.parametrize("headers", [
    {"Origin": "http://testserver"},
    {"Origin": "http://testserver:80"},
    {"Origin": "http://testserver", "Referer": "https://evil.test/"},
    {"Referer": "http://testserver/admin/"},
    {"Host": "TestServer:80", "Origin": "http://testserver"},
    {"Host": "localhost:8001", "Origin": "http://localhost:8001"},
    {"Host": "[::1]:8001", "Origin": "http://[::1]:8001"},
])
def test_a_change_from_the_panel_itself_is_accepted(browser, admin, headers):
    assert create_event(browser, admin, headers) == 200


@pytest.mark.parametrize("host,origin", [
    ("[bad", "http://[bad"),
    ("[bad", "http://testserver"),
    ("", "http://testserver"),
    ("testserver:port", "http://testserver"),
    ("testserver/x", "http://testserver"),
    ("evil@testserver", "http://testserver"),
])
def test_a_malformed_host_is_refused(browser, admin, host, origin):
    assert create_event(browser, admin, {"Host": host, "Origin": origin}) == 403


@pytest.mark.parametrize("origin,status", [
    ("https://scores.test", 200),
    ("https://scores.test:443", 200),
    ("http://scores.test", 403),
])
def test_in_production_the_panel_is_on_https_though_the_proxy_speaks_http(browser, admin, monkeypatch, origin, status):
    monkeypatch.setenv("ENV", "production")
    assert create_event(browser, admin, {"Host": "scores.test", "Origin": origin}) == status


def test_sign_in_from_another_site_is_refused(browser):
    account = new_account("admin", is_admin=True)
    raw = f"{account['name']}:{account['password']}".encode()  # glossary-ok: code name
    response = browser.post("/admin/login", data={"credentials": base64.b64encode(raw).decode()},
                            headers={"Origin": "https://evil.test"})
    assert response.status_code == 403
    assert "set-cookie" not in response.headers


def test_a_refused_delete_deletes_nothing(browser, client, admin):
    account = new_account("kept")
    response = browser.delete(f"/admin/users/{account['user_id']}", cookies=admin,
                              headers={"Origin": "https://evil.test"})
    assert response.status_code == 403
    assert client.get("/auth/user", headers=account_headers(client, account)).status_code == 200


def test_every_admin_route_that_changes_something_is_covered(browser, admin):
    changes = [(method, route.path) for route in app.routes if route.path.startswith("/admin")
               for method in (getattr(route, "methods", None) or set()) - SAFE]
    assert len(changes) > 15
    accepted = [(method, path) for method, path in changes
                if browser.request(method, path, cookies=admin).status_code != 403]
    assert accepted == []


def test_pages_open_without_an_origin(browser, admin):
    assert browser.get("/admin/login").status_code == 200
    assert browser.get("/admin/", cookies=admin).status_code == 200


def test_the_app_api_takes_calls_from_other_origins(browser):
    response = browser.post("/auth/login", json={"credentials": "bm9ib2R5Ong="}, headers={"Origin": "https://app.test"})
    assert response.status_code == 401
